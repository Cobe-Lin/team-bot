"""Feishu Open API client for meeting lookups and 妙记 (minutes) artifacts.

Everything here runs with the app's own tenant access token, so only app
credentials are needed. Event subscriptions (``minutes.minute.generated_v1``)
would additionally require a user access token and are deliberately not used;
``service.check_meeting`` polls instead.

Response shapes are parsed defensively: the official docs describe the fields
but not always the exact nesting, and a tolerant reader keeps the poll loop
working across small API revisions.
"""

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

BASE_URL = "https://open.feishu.cn"
_TIMEOUT = httpx.Timeout(15)


class FeishuError(Exception):
    """A Feishu API call failed; ``msg`` is safe to show to users."""

    def __init__(self, code: int | str, msg: str) -> None:
        """Keeps the API ``code`` next to the user-safe ``msg``."""
        super().__init__(f"Feishu API {code}: {msg}")
        self.code = code
        self.msg = msg


def _dig(data: Any, *paths: tuple[str, ...]) -> Any:
    """Returns the first ``paths`` key chain found in nested dicts, else None."""
    for path in paths:
        node = data
        for key in path:
            if not isinstance(node, dict):
                node = None
                break
            node = node.get(key)
        if node is not None:
            return node
    return None


def _parse_time(value: Any) -> datetime | None:
    """Reads a Feishu timestamp (unix seconds or formatted datetime string) as UTC."""
    if value in (None, "", 0, "0"):
        return None
    try:
        return datetime.fromtimestamp(int(value), tz=UTC)
    except (TypeError, ValueError, OSError):
        pass
    raw = str(value).strip()
    if not raw:
        return None
    local_tz = datetime.now().astimezone().tzinfo or UTC
    for candidate in (raw, raw.replace(" ", "T")):
        try:
            dt = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=local_tz)
        return dt.astimezone(UTC)
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=local_tz).astimezone(UTC)
        except ValueError:
            continue
    return None


class FeishuClient:
    """Thin async client over the handful of endpoints the meetings feature uses."""

    def __init__(self, app_id: str, app_secret: str, base_url: str = BASE_URL) -> None:
        """Credentials are read once; the token is fetched lazily and cached."""
        self._app_id = app_id
        self._app_secret = app_secret
        self._base_url = base_url.rstrip("/")
        self._token: str | None = None
        self._token_expires = 0.0

    async def _get_token(self, client: httpx.AsyncClient) -> str:
        """Fetches and caches the tenant access token."""
        if self._token and time.monotonic() < self._token_expires:
            return self._token
        resp = await client.post(
            f"{self._base_url}/open-apis/auth/v3/tenant_access_token/internal",
            json={"app_id": self._app_id, "app_secret": self._app_secret},
        )
        data = self._json(resp)
        token = data.get("tenant_access_token")
        if not token:
            raise FeishuError(data.get("code", resp.status_code), data.get("msg") or "未返回 token")
        # Refresh a minute before the reported expiry.
        self._token = token
        self._token_expires = time.monotonic() + max(int(data.get("expire", 0)) - 60, 60)
        return token

    @staticmethod
    def _json(resp: httpx.Response) -> dict:
        """Decodes a response, raising :class:`FeishuError` on any failure."""
        try:
            data = resp.json()
        except ValueError as exc:
            http = f"HTTP {resp.status_code}"
            raise FeishuError(resp.status_code, f"响应不是 JSON（{http}）") from exc
        code = data.get("code")
        if code not in (0, None) or resp.status_code != 200:
            api_code = code if code not in (0, None) else resp.status_code
            raise FeishuError(api_code, data.get("msg") or f"HTTP {resp.status_code}")
        return data

    async def _call(
        self, method: str, path: str, params: dict | None = None, json: dict | None = None
    ) -> dict:
        """Runs one authorized API call and returns its ``data`` payload."""
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            token = await self._get_token(client)
            resp = await client.request(
                method,
                f"{self._base_url}{path}",
                params=params,
                json=json,
                headers={"Authorization": f"Bearer {token}"},
            )
            return self._json(resp).get("data") or {}

    async def test(self) -> dict:
        """Verifies the credentials; returns the raw token response for display."""
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(
                f"{self._base_url}/open-apis/auth/v3/tenant_access_token/internal",
                json={"app_id": self._app_id, "app_secret": self._app_secret},
            )
            return self._json(resp)

    async def find_meeting(self, meeting_no: str) -> dict | None:
        """Looks up a meeting by its number via ``vc/v1/meetings/list_by_no``.

        Returns the raw meeting dict (``meeting_id``/``status``/times) or None.
        """
        data = await self._call(
            "GET",
            "/open-apis/vc/v1/meetings/list_by_no",
            params={"meeting_no": meeting_no, "page_size": 10},
        )
        meetings = _dig(data, ("meetings",), ("meeting_list",), ("data", "meetings"))
        if not isinstance(meetings, list):
            return None
        for meeting in meetings:
            if isinstance(meeting, dict) and str(meeting.get("meeting_no")) == str(meeting_no):
                return meeting
        return meetings[0] if meetings else None

    async def meeting_detail(self, meeting_id: str) -> dict:
        """Fetches one meeting's detail, including its 妙记 token if any."""
        data = await self._call("GET", f"/open-apis/vc/v1/meetings/{meeting_id}")
        return _dig(data, ("meeting",), ("data", "meeting")) or data or {}

    async def minutes_artifacts(self, minute_token: str) -> dict:
        """Fetches the AI artifacts (summary/todos/chapters/keywords) of a 妙记.

        Returns ``{}``-ish values until 妙记 finishes generating; callers treat
        "no summary and no todos" as not ready yet.
        """
        data = await self._call("GET", f"/open-apis/minutes/v1/minutes/{minute_token}/artifacts")
        return _dig(data, ("artifacts",), ("data", "artifacts")) or {}

    async def minutes_transcript(self, minute_token: str) -> str | None:
        """Downloads the 妙记 transcript text, or None if unavailable."""
        data = await self._call(
            "GET",
            f"/open-apis/minutes/v1/minutes/{minute_token}/transcript",
            params={"need_speaker": "true"},
        )
        text = _dig(data, ("transcript",), ("data", "transcript"))
        if isinstance(text, str) and text.strip():
            return text
        url = _dig(data, ("transcript_url",), ("url",), ("data", "transcript_url"))
        if isinstance(url, str) and url.startswith("http"):
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                resp = await client.get(url)
                if resp.status_code == 200 and resp.text.strip():
                    return resp.text
        return None

    @staticmethod
    def minute_token_of(detail: dict) -> str:
        """Reads the 妙记 token out of a meeting detail dict."""
        token = detail.get("minute_token")
        if isinstance(token, str) and token:
            return token
        tokens = detail.get("minute_token_list") or detail.get("minute_tokens")
        if isinstance(tokens, list):
            for item in tokens:
                if isinstance(item, str) and item:
                    return item
                if isinstance(item, dict):
                    value = item.get("minute_token") or item.get("token")
                    if isinstance(value, str) and value:
                        return value
        return ""

    @staticmethod
    def ended_at_of(detail: dict) -> datetime | None:
        """Reads the actual end time out of a meeting dict."""
        return _parse_time(
            _dig(detail, ("end_time",), ("end_time_stamp",), ("meeting", "end_time"))
        )

    @staticmethod
    def started_at_of(detail: dict) -> datetime | None:
        """Reads the actual start time out of a meeting dict."""
        return _parse_time(
            _dig(detail, ("start_time",), ("start_time_stamp",), ("meeting", "start_time"))
        )


async def run_lark_cli(*args: str, timeout: float = 20.0) -> dict:
    """Runs ``lark-cli`` and returns its parsed JSON payload, raising FeishuError on failure."""
    binary = shutil.which("lark-cli")
    if not binary:
        raise FeishuError("no_cli", "主机未安装 lark-cli")
    env = {
        **os.environ,
        "LARKSUITE_CLI_NO_UPDATE_NOTIFIER": "1",
        "LARKSUITE_CLI_NO_SKILLS_NOTIFIER": "1",
    }
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError as exc:
        raise FeishuError("timeout", "lark-cli 调用超时") from exc
    except OSError as exc:
        raise FeishuError("os_error", f"无法启动 lark-cli：{exc}") from exc

    text = stdout.decode("utf-8", errors="replace")
    start = text.find("{")
    payload: dict | None = None
    if start >= 0:
        try:
            parsed = json.loads(text[start:])
            if isinstance(parsed, dict):
                payload = parsed
        except ValueError:
            payload = None

    if proc.returncode != 0 or not payload or not payload.get("ok"):
        err_msg = ""
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                err_msg = str(err.get("message") or err.get("msg") or "")
            elif isinstance(err, str):
                err_msg = err
            if not err_msg:
                err_msg = str(payload.get("msg") or payload.get("message") or "")
        if not err_msg:
            err_msg = stderr.decode("utf-8", errors="replace").strip() or f"exit {proc.returncode}"
        raise FeishuError("cli_error", err_msg[:240])
    return payload


class LarkCliFeishuClient:
    """Feishu VC / Minutes adapter backed by the host's authenticated ``lark-cli``."""

    def __init__(
        self,
        *,
        topic: str = "",
        starts_at: datetime | None = None,
        ends_at: datetime | None = None,
        identity: str = "user",
    ) -> None:
        """Accepts meeting hints to keep ``vc +search`` time windows tight."""
        self._topic = topic.strip()
        self._starts_at = starts_at
        self._ends_at = ends_at
        self._identity = identity
        self._transcripts: dict[str, str | None] = {}
        self._note_info: dict[str, tuple[str, str, str]] = {}

    @staticmethod
    def has_binary() -> bool:
        """Returns True when ``lark-cli`` is installed on PATH."""
        return bool(shutil.which("lark-cli"))

    @staticmethod
    def minute_token_of(detail: dict) -> str:
        """Reads ``minute_token`` from a VC detail dict, falling back to ``note:<note_id>``."""
        token = FeishuClient.minute_token_of(detail)
        if token:
            return token
        note_id = detail.get("note_id")
        if isinstance(note_id, str) and note_id.strip():
            return f"note:{note_id.strip()}"
        return ""

    @staticmethod
    def _matches_meeting_no(item: dict, meeting_no: str) -> bool:
        target = re.sub(r"\s+", "", meeting_no)
        if not target:
            return False
        blobs = [
            str(item.get("meeting_no") or ""),
            str(item.get("display_info") or ""),
            str(_dig(item, ("meta_data", "description")) or ""),
        ]
        for blob in blobs:
            # ``vc +search --query`` wraps matched substrings in ``<h>...</h>`` tags.
            cleaned = re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", blob))
            if target in cleaned:
                return True
        return False

    @classmethod
    def _pick_meeting(cls, payload: dict, meeting_no: str) -> dict | None:
        items = _dig(payload, ("data", "items")) or []
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and cls._matches_meeting_no(item, meeting_no):
                    mid = str(item.get("id") or item.get("meeting_id") or "")
                    if mid:
                        return {"meeting_id": mid, "meeting_no": meeting_no}
        return None

    async def find_meeting(self, meeting_no: str) -> dict | None:
        """Looks up an ended meeting record via ``lark-cli vc +search``."""
        now = datetime.now(UTC)
        anchor = self._starts_at or now
        # Stay within 2 hours before the expected start so recurring rooms do
        # not accidentally match yesterday's ended session.
        win_start = (anchor - timedelta(hours=2)).isoformat()
        win_end = (max(self._ends_at or anchor, now) + timedelta(hours=12)).isoformat()

        queries: list[tuple[str, ...]] = [
            (
                "vc",
                "+search",
                "--query",
                meeting_no,
                "--start",
                win_start,
                "--end",
                win_end,
                "--page-size",
                "30",
                "--format",
                "json",
                "--as",
                self._identity,
            ),
            (
                "vc",
                "+search",
                "--start",
                win_start,
                "--end",
                win_end,
                "--page-size",
                "30",
                "--format",
                "json",
                "--as",
                self._identity,
            ),
        ]
        if self._topic:
            queries.append(
                (
                    "vc",
                    "+search",
                    "--query",
                    self._topic,
                    "--start",
                    win_start,
                    "--end",
                    win_end,
                    "--page-size",
                    "15",
                    "--format",
                    "json",
                    "--as",
                    self._identity,
                )
            )
        for cmd in queries:
            payload = await run_lark_cli(*cmd)
            hit = self._pick_meeting(payload, meeting_no)
            if hit is not None:
                return hit
        return None

    async def meeting_detail(self, meeting_id: str) -> dict:
        """Fetches meeting metadata (times, topic, minute_token/note_id) via ``vc +detail``."""
        payload = await run_lark_cli(
            "vc",
            "+detail",
            "--meeting-ids",
            meeting_id,
            "--as",
            self._identity,
        )
        meetings = _dig(payload, ("data", "meetings")) or []
        if isinstance(meetings, list):
            for item in meetings:
                if isinstance(item, dict) and str(item.get("meeting_id") or "") == str(meeting_id):
                    return item
            if meetings and isinstance(meetings[0], dict):
                return meetings[0]
        return {}

    async def _fetch_doc_markdown(self, doc_token: str) -> str:
        payload = await run_lark_cli(
            "docs",
            "+fetch",
            "--doc",
            doc_token,
            "--doc-format",
            "markdown",
            "--as",
            self._identity,
            timeout=30.0,
        )
        content = _dig(
            payload,
            ("data", "document", "content"),
            ("data", "content"),
            ("data", "markdown"),
        )
        return str(content or "").strip()

    async def _note_artifacts(self, note_id: str, *, cache_key: str) -> dict:
        payload = await run_lark_cli(
            "note",
            "+detail",
            "--note-id",
            note_id,
            "--as",
            self._identity,
        )
        note = _dig(payload, ("data", "note"), ("data",)) or {}
        if not isinstance(note, dict):
            return {}
        display_type = str(note.get("note_display_type") or "").strip().lower()
        note_doc_token = str(note.get("note_doc_token") or "").strip()
        verbatim_doc_token = str(note.get("verbatim_doc_token") or "").strip()
        self._note_info[cache_key] = (note_id, display_type, verbatim_doc_token)
        if not note_doc_token:
            return {}
        markdown = await self._fetch_doc_markdown(note_doc_token)
        if not markdown:
            return {}
        return {"summary": markdown, "markdown_body": markdown}

    async def minutes_artifacts(self, minute_token: str) -> dict:
        """Fetches 妙记 AI artifacts or 智能纪要 (``note:<id>``) Markdown."""
        if minute_token.startswith("note:"):
            return await self._note_artifacts(
                minute_token.removeprefix("note:"), cache_key=minute_token
            )

        with tempfile.TemporaryDirectory(prefix="team-bot-minutes-") as tmp:
            payload = await run_lark_cli(
                "minutes",
                "+detail",
                "--minute-tokens",
                minute_token,
                "--summary",
                "--todo",
                "--chapter",
                "--keyword",
                "--transcript",
                "--overwrite",
                "--output-dir",
                tmp,
                "--as",
                self._identity,
                timeout=30.0,
            )
            minutes = _dig(payload, ("data", "minutes")) or []
            entry = minutes[0] if isinstance(minutes, list) and minutes else {}
            artifacts = entry.get("artifacts") if isinstance(entry, dict) else {}
            if not isinstance(artifacts, dict):
                artifacts = {}
            transcript_text: str | None = None
            tfile = artifacts.get("transcript_file")
            if isinstance(tfile, str) and tfile:
                path = Path(tfile)
                if path.is_file():
                    content = path.read_text(encoding="utf-8", errors="replace").strip()
                    if content:
                        transcript_text = content
            self._transcripts[minute_token] = transcript_text
            if (
                not str(artifacts.get("summary") or "").strip()
                and not (artifacts.get("todos") or [])
                and isinstance(entry, dict)
                and entry.get("note_id")
            ):
                note_artifacts = await self._note_artifacts(
                    str(entry["note_id"]), cache_key=minute_token
                )
                if note_artifacts:
                    artifacts = {**artifacts, **note_artifacts}
            if isinstance(entry, dict) and entry.get("title") and "title" not in artifacts:
                artifacts = {**artifacts, "title": entry["title"]}
            return artifacts

    async def minutes_transcript(self, minute_token: str) -> str | None:
        """Returns the cached transcript or downloads it via ``lark-cli``."""
        if minute_token in self._transcripts and self._transcripts[minute_token]:
            return self._transcripts[minute_token]
        if minute_token.startswith("note:") or minute_token in self._note_info:
            info = self._note_info.get(minute_token)
            if info is None:
                note_id = minute_token.removeprefix("note:")
                payload = await run_lark_cli(
                    "note",
                    "+detail",
                    "--note-id",
                    note_id,
                    "--as",
                    self._identity,
                )
                note = _dig(payload, ("data", "note"), ("data",)) or {}
                info = (
                    note_id,
                    str(note.get("note_display_type") or "").strip().lower(),
                    str(note.get("verbatim_doc_token") or "").strip(),
                )
                self._note_info[minute_token] = info
            note_id, display_type, verbatim_doc_token = info
            if display_type == "unified" and self._identity == "user":
                with tempfile.TemporaryDirectory(prefix="team-bot-note-") as tmp:
                    out_path = Path(tmp) / "transcript.txt"
                    await run_lark_cli(
                        "note",
                        "+transcript",
                        "--note-id",
                        note_id,
                        "--transcript-format",
                        "plain_text",
                        "--output",
                        str(out_path),
                        "--overwrite",
                        "--as",
                        "user",
                        timeout=30.0,
                    )
                    if out_path.is_file():
                        content = out_path.read_text(encoding="utf-8", errors="replace").strip()
                        if content:
                            self._transcripts[minute_token] = content
                            return content
            elif verbatim_doc_token:
                content = await self._fetch_doc_markdown(verbatim_doc_token)
                if content:
                    self._transcripts[minute_token] = content
                    return content
            return None

        if minute_token in self._transcripts:
            return self._transcripts[minute_token]
        with tempfile.TemporaryDirectory(prefix="team-bot-minutes-") as tmp:
            payload = await run_lark_cli(
                "minutes",
                "+detail",
                "--minute-tokens",
                minute_token,
                "--transcript",
                "--overwrite",
                "--output-dir",
                tmp,
                "--as",
                self._identity,
                timeout=30.0,
            )
            minutes = _dig(payload, ("data", "minutes")) or []
            entry = minutes[0] if isinstance(minutes, list) and minutes else {}
            tfile = _dig(entry, ("artifacts", "transcript_file"))
            if isinstance(tfile, str) and tfile:
                path = Path(tfile)
                if path.is_file():
                    content = path.read_text(encoding="utf-8", errors="replace").strip()
                    if content:
                        self._transcripts[minute_token] = content
                        return content
        return None
