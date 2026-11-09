"""Open-source skills: pasted install commands, import preview and skills.sh search."""

import base64
import hashlib
import io
import tarfile

import httpx
import pytest

from team_bot.extensions import search, sources, store
from team_bot.harness.oneshot import OneShotError

SHA = "1a2c79d4e6c4a2283dc2c614b6538cbe1ed5ca62"
SKILL_MD = "---\nname: {name}\ndescription: {desc}\n---\n# Body\n"


def tarball(files: dict[str, str], commit: str | None = SHA) -> bytes:
    """A GitHub-style tarball; ``git archive`` records the commit as a pax comment."""
    headers = {"comment": commit} if commit else {}
    buf = io.BytesIO()
    with tarfile.open(
        fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT, pax_headers=headers
    ) as tf:
        for path, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"repo-{(commit or 'main')[:7]}/{path}")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


REPO = {
    "README.md": "skills collection",
    "skills/react-best-practices/SKILL.md": SKILL_MD.format(
        name="vercel-react-best-practices", desc="React performance rules"
    ),
    "skills/react-best-practices/rules/memo.md": "use memo",
    "skills/deploy/SKILL.md": SKILL_MD.format(name="deploy", desc="Deploy apps"),
    "skills/deploy/scripts/deploy.sh": "echo deploy",
}


@pytest.fixture
def github(client):
    seen = []

    async def fetch(owner, repo, ref):
        seen.append((owner, repo, ref))
        return tarball(REPO)

    client.app.state.github_fetcher = fetch
    return seen


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "npx skills add vercel-labs/agent-skills --skill vercel-react-best-practices",
            ("vercel-labs", "agent-skills", "HEAD", "", "vercel-react-best-practices"),
        ),
        (
            "npx -y skills@latest add https://github.com/anthropics/skills -g --skill=pdf",
            ("anthropics", "skills", "HEAD", "", "pdf"),
        ),
        ("pnpm dlx skills add anthropics/skills@pdf", ("anthropics", "skills", "HEAD", "", "pdf")),
        ("bunx add-skill acme/tools -a claude-code", ("acme", "tools", "HEAD", "", None)),
        ("https://skills.sh/anthropics/skills/pdf", ("anthropics", "skills", "HEAD", "", "pdf")),
        ("acme/tools.git", ("acme", "tools", "HEAD", "", None)),
        (
            "https://github.com/acme/tools/blob/v2/skills/pdf/SKILL.md",
            ("acme", "tools", "v2", "skills/pdf", None),
        ),
    ],
)
def test_parse_source_forms(text, expected):
    src = sources.parse_source(text)
    assert (src.owner, src.repo, src.ref, src.path, src.skill) == expected


@pytest.mark.parametrize(
    "text",
    [
        "npx skills add",
        "npx skills find pdf",
        "npm:../x",
        "npm:pdf-skill#../../etc",
        "npm i",
        "npx skills remove acme/tools",
        "npx skills add acme/tools --skill '../x'",
        "rm -rf /",
        "https://gitlab.com/a/b",
        "/etc/passwd",
    ],
)
def test_parse_source_rejects_everything_else(text):
    with pytest.raises(store.ExtensionError, match="invalid_skill_source"):
        sources.parse_source(text)


def test_preview_then_import_npx_command(client, alice, github):
    cmd = "npx skills add vercel-labs/agent-skills --skill vercel-react-best-practices"
    resp = client.post("/api/extensions/import/preview", json={"source": cmd}, headers=alice)
    assert resp.status_code == 200, resp.text
    preview = resp.json()
    pinned = f"https://github.com/vercel-labs/agent-skills/tree/{SHA}/skills/react-best-practices"
    assert preview["url"] == pinned and preview["commit"] == SHA
    assert (preview["kind"], preview["name"]) == ("skill", "vercel-react-best-practices")
    assert [f["path"] for f in preview["files"]] == ["SKILL.md", "rules/memo.md"]
    assert not any(f["script"] for f in preview["files"])
    assert preview["manifest"].startswith("---\nname: vercel-react-best-practices")
    # Nothing was saved by the preview.
    assert client.get("/api/extensions?scope=mine", headers=alice).json() == []

    # Importing the pinned URL fetches that exact commit.
    resp = client.post("/api/extensions/import/github", json={"url": pinned}, headers=alice)
    assert resp.status_code == 201, resp.text
    ext = resp.json()
    assert (ext["name"], ext["source"], ext["source_url"]) == (
        "vercel-react-best-practices",
        "github",
        pinned,
    )
    assert github[-1] == ("vercel-labs", "agent-skills", SHA)


def test_preview_flags_scripts_and_lists_choices(client, alice, github):
    resp = client.post(
        "/api/extensions/import/preview", json={"source": "acme/tools@deploy"}, headers=alice
    )
    files = {f["path"]: f["script"] for f in resp.json()["files"]}
    assert files == {"SKILL.md": False, "scripts/deploy.sh": True}

    many = client.post(
        "/api/extensions/import/preview", json={"source": "acme/tools"}, headers=alice
    ).json()
    assert many["url"] is None
    assert [(c["name"], c["source"]) for c in many["choices"]] == [
        ("deploy", f"https://github.com/acme/tools/tree/{SHA}/skills/deploy"),
        (
            "vercel-react-best-practices",
            f"https://github.com/acme/tools/tree/{SHA}/skills/react-best-practices",
        ),
    ]
    # A direct import of an ambiguous repo is refused rather than guessed.
    resp = client.post("/api/extensions/import/github", json={"url": "acme/tools"}, headers=alice)
    assert resp.json()["detail"] == "github_many_skills"

    resp = client.post(
        "/api/extensions/import/preview", json={"source": "acme/tools@nope"}, headers=alice
    )
    assert resp.json()["detail"] == "github_skill_not_found"
    resp = client.post("/api/extensions/import/preview", json={"source": "rm -rf /"}, headers=alice)
    assert resp.json()["detail"] == "invalid_skill_source"


def test_single_skill_repo_and_root_plugin(client, alice):
    files = {"x/only/SKILL.md": SKILL_MD.format(name="only", desc="d")}

    async def fetch(owner, repo, ref):
        return tarball(files, commit=None)

    client.app.state.github_fetcher = fetch
    preview = client.post(
        "/api/extensions/import/preview", json={"source": "a/b"}, headers=alice
    ).json()
    assert (preview["name"], preview["url"], preview["commit"]) == (
        "only",
        "https://github.com/a/b/tree/HEAD/x/only",
        None,
    )

    files = {
        ".claude-plugin/plugin.json": '{"name": "kit", "description": "k"}',
        "hooks/hooks.json": "{}",
        "skills/a/SKILL.md": SKILL_MD.format(name="a", desc="d"),
        "skills/b/SKILL.md": SKILL_MD.format(name="b", desc="d"),
    }
    preview = client.post(
        "/api/extensions/import/preview", json={"source": "a/b"}, headers=alice
    ).json()
    assert (preview["kind"], preview["name"]) == ("plugin", "kit")
    assert preview["notes"] == ["hooks_removed"]
    assert "hooks/hooks.json" not in [f["path"] for f in preview["files"]]


def hit(source, skill, installs):
    return search.SkillHit(source=source, skill=skill, name=skill, installs=installs)


def test_search_turns_a_description_into_keyword_queries(client, alice, monkeypatch):
    asked = []

    async def fake_complete(state, prompt, system_prompt=""):
        asked.append(prompt)
        return '好的：["pdf", "pdf form", "PDF"]'

    queries = []

    async def searcher(q):
        queries.append(q)
        if q == "pdf":
            return [hit("anthropics/skills", "pdf", 200), hit("x/y", "pdf-lite", 5)]
        return [hit("anthropics/skills", "pdf", 200), hit("z/forms", "pdf-form", 50)]

    monkeypatch.setattr(search, "complete", fake_complete)
    client.app.state.skill_searcher = searcher
    resp = client.post(
        "/api/extensions/search", json={"query": "帮我处理 PDF 表单填写"}, headers=alice
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["queries"] == ["pdf", "pdf form"] == queries
    assert "帮我处理 PDF 表单填写" in asked[0]
    assert [r["ref"] for r in body["results"]] == [
        "anthropics/skills@pdf",
        "z/forms@pdf-form",
        "x/y@pdf-lite",
    ]
    assert body["results"][0]["page_url"] == "https://skills.sh/anthropics/skills/pdf"

    # Short English is searched as typed, without asking the 后台助手.
    asked.clear()
    queries.clear()
    client.post("/api/extensions/search", json={"query": "pr review"}, headers=alice)
    assert queries == ["pr review"] and asked == []


def test_search_falls_back_and_reports_failures(client, alice, monkeypatch):
    async def broken(state, prompt, system_prompt=""):
        raise OneShotError("后台助手不可用")

    async def searcher(q):
        raise search.SearchError("skills.sh 搜索失败：timeout")

    monkeypatch.setattr(search, "complete", broken)
    client.app.state.skill_searcher = searcher
    resp = client.post("/api/extensions/search", json={"query": "写周报的技能"}, headers=alice)
    assert resp.status_code == 502
    assert resp.json()["detail"] == "skills.sh 搜索失败：timeout"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("npm:pdf-skill", ("pdf-skill", "latest", "")),
        ("npm:@acme/skills@1.2.0#skills/pdf", ("@acme/skills", "1.2.0", "skills/pdf")),
        ("@Acme/Skills", ("@acme/skills", "latest", "")),
        ("pdf-skill@next", ("pdf-skill", "next", "")),
        ("https://www.npmjs.com/package/@acme/skills/v/1.0.0", ("@acme/skills", "1.0.0", "")),
        ("https://www.npmjs.com/package/pdf-skill", ("pdf-skill", "latest", "")),
        ("npx -y @acme/skills install", ("@acme/skills", "latest", "")),
        ("npm i -g pdf-skill@2.0.1", ("pdf-skill", "2.0.1", "")),
        ("pnpm add @acme/skills@beta", ("@acme/skills", "beta", "")),
        ("yarn dlx pdf-skill", ("pdf-skill", "latest", "")),
    ],
)
def test_parse_npm_forms(text, expected):
    src = sources.parse_source(text)
    assert (src.npm, src.ref, src.path) == expected
    assert (src.owner, src.repo) == ("", "")


def npm_tarball(files: dict[str, str]) -> bytes:
    """An npm-style tarball: everything under ``package/``, no commit."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for path, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"package/{path}")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_npm_preview_choose_and_import(client, alice):
    seen = []

    async def fetch(name, spec):
        seen.append((name, spec))
        return npm_tarball({"package.json": "{}", **REPO}), "1.2.0"

    client.app.state.npm_fetcher = fetch
    many = client.post(
        "/api/extensions/import/preview", json={"source": "npm i @acme/skills"}, headers=alice
    ).json()
    sources_ = [c["source"] for c in many["choices"]]
    assert sources_ == [
        "npm:@acme/skills@1.2.0#skills/deploy",
        "npm:@acme/skills@1.2.0#skills/react-best-practices",
    ]
    preview = client.post(
        "/api/extensions/import/preview", json={"source": sources_[0]}, headers=alice
    ).json()
    assert (preview["registry"], preview["version"], preview["commit"]) == ("npm", "1.2.0", None)
    assert preview["url"] == "https://www.npmjs.com/package/@acme/skills/v/1.2.0"
    assert preview["source"] == sources_[0]
    assert {f["path"] for f in preview["files"]} == {"SKILL.md", "scripts/deploy.sh"}

    resp = client.post(
        "/api/extensions/import/github", json={"url": preview["source"]}, headers=alice
    )
    assert resp.status_code == 201, resp.text
    ext = resp.json()
    assert (ext["name"], ext["source"], ext["source_url"]) == (
        "deploy",
        "npm",
        "https://www.npmjs.com/package/@acme/skills/v/1.2.0",
    )
    assert seen == [
        ("@acme/skills", "latest"),
        ("@acme/skills", "1.2.0"),
        ("@acme/skills", "1.2.0"),
    ]

    async def empty(name, spec):
        return npm_tarball({"package.json": "{}", "index.js": "1"}), "0.1.0"

    client.app.state.npm_fetcher = empty
    resp = client.post(
        "/api/extensions/import/preview", json={"source": "npm:left-pad"}, headers=alice
    )
    assert resp.json()["detail"] == "no_skill_or_plugin"


def test_big_repo_only_counts_the_chosen_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "MAX_TOTAL", 1000)
    data = tarball({"assets/huge.bin": "x" * 5000, **REPO})
    path = tmp_path / "repo.tgz"
    path.write_bytes(data)
    assert [s.name for s in sources.scan_tarball(path).skills] == [
        "deploy",
        "vercel-react-best-practices",
    ]
    root = store.extract_tar_subdir(path, "skills/deploy", tmp_path / "out")
    assert (root / "scripts" / "deploy.sh").read_text() == "echo deploy"
    with pytest.raises(store.ExtensionError, match="archive_too_large"):
        store.extract_tar_subdir(path, "", tmp_path / "all")


def _mock_httpx(monkeypatch, handler):
    real = httpx.AsyncClient

    def client(*args, **kwargs):
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(store.httpx, "AsyncClient", client)


async def test_github_download_goes_to_disk_and_is_reused(tmp_path, monkeypatch):
    calls = []
    body = tarball(REPO)

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, content=body)

    _mock_httpx(monkeypatch, handler)
    first = await store.fetch_github_tarball("acme", "tools", "HEAD", cache_dir=tmp_path)
    again = await store.fetch_github_tarball("acme", "tools", "HEAD", cache_dir=tmp_path)
    assert first == again and first.read_bytes() == body
    assert calls == ["https://codeload.github.com/acme/tools/tar.gz/HEAD"]
    assert not list(tmp_path.glob("*.part"))

    monkeypatch.setattr(store, "MAX_DOWNLOAD", 10)
    with pytest.raises(store.ExtensionError, match="archive_too_large"):
        await store.fetch_github_tarball("acme", "other", "HEAD", cache_dir=tmp_path)
    assert not list(tmp_path.glob("*.part"))


async def test_npm_download_resolves_tags_and_checks_integrity(tmp_path, monkeypatch):
    body = npm_tarball(REPO)
    digest = base64.b64encode(hashlib.sha512(body).digest()).decode()
    meta = {
        "dist-tags": {"latest": "1.2.0"},
        "versions": {
            "1.2.0": {
                "dist": {
                    "tarball": "https://registry.npmjs.org/@acme/skills/-/skills-1.2.0.tgz",
                    "integrity": f"sha512-{digest}",
                }
            },
            "0.9.0": {
                "dist": {
                    "tarball": "https://registry.npmjs.org/@acme/skills/-/skills-0.9.0.tgz",
                    "integrity": "sha512-" + base64.b64encode(b"wrong").decode(),
                }
            },
            "0.1.0": {"dist": {"tarball": "https://evil.example/x.tgz"}},
        },
    }
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if request.url.path == "/@acme%2Fskills" or request.url.path == "/@acme/skills":
            return httpx.Response(200, json=meta)
        if request.url.path.endswith(".tgz"):
            return httpx.Response(200, content=body)
        return httpx.Response(404)

    _mock_httpx(monkeypatch, handler)
    path, version = await store.fetch_npm_package("@acme/skills", "latest", cache_dir=tmp_path)
    assert (version, path.read_bytes()) == ("1.2.0", body)
    for spec, code in [
        ("0.9.0", "npm_fetch_failed"),
        ("0.1.0", "npm_fetch_failed"),
        ("9.9.9", "npm_package_not_found"),
    ]:
        with pytest.raises(store.ExtensionError, match=code):
            await store.fetch_npm_package("@acme/skills", spec, cache_dir=tmp_path)
    with pytest.raises(store.ExtensionError, match="npm_package_not_found"):
        await store.fetch_npm_package("missing", "latest", cache_dir=tmp_path)
    assert not any("evil" in c for c in calls)
    assert not list(tmp_path.glob("*.part"))
