"""Background skill-creator jobs: describe a need, review the drafted skill."""

import asyncio
import shutil
import time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from team_bot.auth.deps import CurrentUser, SessionDep
from team_bot.db import utcnow
from team_bot.extensions import store
from team_bot.extensions.routes import (
    ExtensionOut,
    FileContent,
    FileEntry,
    FileIn,
    MetaIn,
    create_from_dir,
    ext_out,
)
from team_bot.extensions.service import preset_dir
from team_bot.harness.base import (
    TextDelta,
    ToolRequest,
    ToolStarted,
    TurnControl,
    TurnDone,
    TurnError,
    TurnRequest,
    Usage,
)
from team_bot.harness.oneshot import OneShotError, tool_runtime
from team_bot.models import SkillJob, User
from team_bot.usage.service import record_usage

router = APIRouter(prefix="/api/skill-jobs", tags=["skill-jobs"])

SKILL_CREATOR = "skill-creator"
MAX_LOG = 20_000
CONCURRENCY = 2
INTERRUPTED = "服务重启中断"

_SYSTEM = """你在 team-bot 平台的后台任务中运行，没有用户可以回答问题，必须一次性独立完成。

任务：按用户的需求创建一个 Agent Skill。
1. 先阅读 skill-creator 的说明：{guide}（同目录下的 references/ 可按需查阅）。
2. 按其中“编写 SKILL.md”的要求起草 Skill：在当前工作目录下新建一个以 Skill 名命名的文件夹
   （小写字母、数字和连字符），写入 SKILL.md（必须有 name 与 description 的 YAML frontmatter），
   需要时再加 scripts/、references/、assets/ 中的文件。
3. 不要提问，不要运行测试用例、评测或打包脚本，也不要执行 shell 命令；需求不明确时做合理假设，
   并在 SKILL.md 中写明。
4. 只在当前工作目录内写文件。完成后用中文简要说明 Skill 的用途与文件结构。"""


class JobIn(BaseModel):
    """A skill request in natural language."""

    prompt: str = Field(min_length=1, max_length=5000)


class JobOut(BaseModel):
    """A skill job as listed."""

    id: int
    prompt: str
    status: str
    error: str | None
    extension_id: int | None
    created_at: datetime
    finished_at: datetime | None


class JobDetail(JobOut):
    """A job with its log and drafted files."""

    log: str
    files: list[FileEntry]


def job_dir(home: Path, job_id: int) -> Path:
    """Working directory of a job."""
    return home / "skill-jobs" / str(job_id)


def _draft_root(home: Path, job: SkillJob) -> Path | None:
    return job_dir(home, job.id) / job.draft_dir if job.draft_dir else None


def find_skill(workdir: Path) -> Path | None:
    """The first folder (depth <= 2) holding a SKILL.md, preferring shallow ones."""
    for pattern in ("SKILL.md", "*/SKILL.md", "*/*/SKILL.md"):
        for hit in sorted(workdir.glob(pattern)):
            if hit.is_file():
                return hit.parent
    return None


def _inside(path: str, roots: list[Path], cwd: Path) -> bool:
    p = Path(path)
    p = (p if p.is_absolute() else cwd / p).resolve()
    return any(p == r or p.is_relative_to(r) for r in roots)


def job_approver(workdir: Path, creator: Path):
    """Approves reads of the job and skill-creator folders and writes to the job folder.

    Shell commands and MCP tools are denied: the job has no human to approve them.
    """
    workdir, creator = workdir.resolve(), creator.resolve()

    async def approve(req: ToolRequest) -> bool:
        if req.kind in ("shell", "mcp"):
            return False
        if req.kind == "write":
            return bool(req.paths) and all(_inside(p, [workdir], workdir) for p in req.paths)
        return all(_inside(p, [workdir, creator], workdir) for p in req.paths)

    return approve


class SkillJobRunner:
    """Runs skill-creator jobs in the server loop, a few at a time."""

    def __init__(self, state) -> None:
        """Binds the runner to the application state."""
        self._state = state
        self._sem: asyncio.Semaphore | None = None
        self._tasks: dict[int, asyncio.Task] = {}
        self._controls: dict[int, TurnControl] = {}

    def recover(self, session: Session) -> None:
        """Fails jobs left queued or running by a previous process."""
        stale = select(SkillJob).where(SkillJob.status.in_(("queued", "running")))
        for job in session.scalars(stale):
            job.status, job.error, job.finished_at = "failed", INTERRUPTED, utcnow()
        session.commit()

    def submit(self, job_id: int) -> None:
        """Schedules a queued job."""
        if self._sem is None:
            self._sem = asyncio.Semaphore(CONCURRENCY)
        task = asyncio.get_running_loop().create_task(self._run(job_id))
        self._tasks[job_id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(job_id, None))

    def cancel(self, job_id: int) -> None:
        """Interrupts a running job, or drops it from the queue."""
        if control := self._controls.get(job_id):
            control.interrupted.set()
        elif task := self._tasks.get(job_id):
            task.cancel()

    async def wait(self, job_id: int) -> None:
        """Waits for a job's task to end (tests)."""
        if task := self._tasks.get(job_id):
            await asyncio.gather(task, return_exceptions=True)

    async def shutdown(self) -> None:
        """Interrupts all jobs."""
        for job_id in list(self._tasks):
            self.cancel(job_id)
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    def _update(self, job_id: int, **fields) -> None:
        with self._state.session_factory() as session:
            job = session.get(SkillJob, job_id)
            if job is None:
                return
            log = fields.pop("append", None)
            if log:
                job.log = (job.log + log)[-MAX_LOG:]
            for k, v in fields.items():
                setattr(job, k, v)
            session.commit()

    async def _run(self, job_id: int) -> None:
        assert self._sem is not None
        async with self._sem:
            try:
                await self._execute(job_id)
            except asyncio.CancelledError:
                self._update(job_id, status="failed", error="已取消", finished_at=utcnow())
            except Exception as exc:  # noqa: BLE001 - surfaced on the job
                self._update(job_id, status="failed", error=str(exc)[:500], finished_at=utcnow())
            finally:
                self._controls.pop(job_id, None)

    async def _execute(self, job_id: int) -> None:
        state = self._state
        home: Path = state.settings.home
        with state.session_factory() as session:
            job = session.get(SkillJob, job_id)
            if job is None or job.status != "queued":
                return
            prompt = job.prompt
            owner_id = job.owner_id
            try:
                rt = tool_runtime(session, state.cipher, home)
            except OneShotError as exc:
                raise RuntimeError(str(exc)) from exc
            creator = preset_dir(home, session, SKILL_CREATOR)
        driver = state.harnesses.get(rt.harness)
        if driver is None:
            raise RuntimeError(f"后台助手的 Harness {rt.harness} 不可用")
        if creator is None or not creator.is_dir():
            raise RuntimeError("skill-creator 未安装")
        guide = creator / "skills" / SKILL_CREATOR / "SKILL.md"
        workdir = job_dir(home, job_id)
        shutil.rmtree(workdir, ignore_errors=True)
        workdir.mkdir(parents=True)
        self._update(job_id, status="running", append="开始创建…\n")
        req = TurnRequest(
            prompt=f"需求：\n{prompt}",
            cwd=str(workdir),
            system_prompt=_SYSTEM.format(guide=guide),
            model=rt.model,
            effort=rt.effort,
            env=rt.env,
            plugins=[str(creator)] if driver.name == "claude" else [],
        )
        control = TurnControl()
        self._controls[job_id] = control
        final = ""
        usage: dict = {}
        started = time.monotonic()
        run_status = "done"
        try:
            async for event in driver.run(req, job_approver(workdir, creator), control):
                if isinstance(event, ToolStarted):
                    line = event.summary or event.name
                    if not line.startswith(event.name):
                        line = f"{event.name} {line}"
                    self._update(job_id, append=f"· {line}"[:300] + "\n")
                elif isinstance(event, Usage):
                    for name in (
                        "context_tokens",
                        "context_window",
                        "input_tokens",
                        "output_tokens",
                        "cache_read_tokens",
                        "cache_creation_tokens",
                        "cost_usd",
                    ):
                        if (val := getattr(event, name)) is not None:
                            usage[name] = val
                elif isinstance(event, TextDelta):
                    final += event.text
                elif isinstance(event, TurnDone):
                    final = event.text or final
                elif isinstance(event, TurnError):
                    run_status = "interrupted" if event.interrupted else "error"
                    error = "已取消" if event.interrupted else event.message
                    self._update(job_id, status="failed", error=error[:500], finished_at=utcnow())
                    return
        finally:
            elapsed = int((time.monotonic() - started) * 1000)
            with state.session_factory() as session:
                record_usage(
                    session,
                    user_id=owner_id,
                    bot_id=rt.bot_id,
                    source="skill_job",
                    harness=rt.harness,
                    model=rt.model,
                    usage=usage,
                    duration_ms=elapsed,
                    status=run_status,
                )
                session.commit()
        found = find_skill(workdir)
        tail = f"\n{final.strip()}\n" if final.strip() else ""
        if found is None:
            self._update(
                job_id,
                status="failed",
                error="没有生成 SKILL.md" + (f"：{final.strip()[:300]}" if final.strip() else ""),
                append=tail,
                finished_at=utcnow(),
            )
            return
        try:
            store.read_manifest(found)
        except store.ExtensionError as exc:
            note = f"SKILL.md 校验未通过（{exc}），请在草稿中修改后再保存。\n"
            tail += note
        rel = found.relative_to(workdir).as_posix()
        self._update(job_id, status="done", draft_dir=rel, append=tail, finished_at=utcnow())


def _job_out(job: SkillJob) -> JobOut:
    return JobOut(
        id=job.id,
        prompt=job.prompt,
        status=job.status,
        error=job.error,
        extension_id=job.extension_id,
        created_at=job.created_at,
        finished_at=job.finished_at,
    )


def _get_job(session: Session, job_id: int, user: User) -> SkillJob:
    job = session.get(SkillJob, job_id)
    if job is None or job.owner_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="job_not_found")
    return job


def _draft(request: Request, job: SkillJob) -> Path:
    root = _draft_root(request.app.state.settings.home, job)
    if job.status != "done" or root is None or not root.is_dir():
        raise HTTPException(status.HTTP_409_CONFLICT, detail="draft_not_ready")
    return root


@router.post("", response_model=JobOut, status_code=status.HTTP_201_CREATED)
async def create_job(
    body: JobIn, request: Request, session: SessionDep, user: CurrentUser
) -> JobOut:
    """Queues a skill-creator run for the described need."""
    job = SkillJob(owner_id=user.id, prompt=body.prompt.strip())
    session.add(job)
    session.commit()
    request.app.state.skill_jobs.submit(job.id)
    return _job_out(job)


@router.get("", response_model=list[JobOut])
def list_jobs(session: SessionDep, user: CurrentUser) -> list[JobOut]:
    """The user's jobs, newest first."""
    stmt = (
        select(SkillJob)
        .where(SkillJob.owner_id == user.id)
        .order_by(SkillJob.created_at.desc(), SkillJob.id.desc())
    )
    return [_job_out(j) for j in session.scalars(stmt)]


@router.get("/{job_id}", response_model=JobDetail)
def get_job(job_id: int, request: Request, session: SessionDep, user: CurrentUser) -> JobDetail:
    """A job with its log and, once done, the drafted files."""
    job = _get_job(session, job_id, user)
    root = _draft_root(request.app.state.settings.home, job)
    files = store.file_tree(root) if job.status == "done" and root and root.is_dir() else []
    return JobDetail(**_job_out(job).model_dump(), log=job.log, files=files)


@router.get("/{job_id}/files/{path:path}", response_model=FileContent)
def read_draft_file(
    job_id: int, path: str, request: Request, session: SessionDep, user: CurrentUser
) -> FileContent:
    """Returns a drafted file's text."""
    root = _draft(request, _get_job(session, job_id, user))
    try:
        target = store.resolve_file(root, path)
    except store.ExtensionError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    if not target.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="file_not_found")
    return FileContent(path=path, content=store.read_text(target))


@router.put("/{job_id}/files/{path:path}", response_model=FileContent)
def write_draft_file(
    job_id: int,
    path: str,
    body: FileIn,
    request: Request,
    session: SessionDep,
    user: CurrentUser,
) -> FileContent:
    """Edits or adds a drafted file before saving."""
    root = _draft(request, _get_job(session, job_id, user))
    try:
        target = store.resolve_file(root, path)
    except store.ExtensionError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body.content, encoding="utf-8")
    return FileContent(path=path, content=body.content)


@router.post("/{job_id}/accept", response_model=ExtensionOut, status_code=status.HTTP_201_CREATED)
def accept_job(
    job_id: int, body: MetaIn, request: Request, session: SessionDep, user: CurrentUser
) -> ExtensionOut:
    """Saves the draft as a new skill owned by the user."""
    job = _get_job(session, job_id, user)
    root = _draft(request, job)
    home = request.app.state.settings.home
    ext, notes = create_from_dir(session, home, root, user, body, "created", kind="skill")
    job.status, job.extension_id = "accepted", ext.id
    session.commit()
    shutil.rmtree(job_dir(home, job.id), ignore_errors=True)
    return ext_out(session, ext, user, notes)


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_job(job_id: int, request: Request, session: SessionDep, user: CurrentUser) -> None:
    """Cancels a running job or discards a finished one."""
    job = _get_job(session, job_id, user)
    request.app.state.skill_jobs.cancel(job.id)
    session.delete(job)
    session.commit()
    shutil.rmtree(job_dir(request.app.state.settings.home, job_id), ignore_errors=True)
