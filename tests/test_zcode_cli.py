"""Unpacking the ZCode CLI from the official Linux package."""

import base64
import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from team_bot.harness import zcode_cli

PAGE = """
<a href="https://cdn-zcode.z.ai/zcode/electron/releases/3.9.0/linux-x64/ZCode.deb">
<a href="https://cdn-zcode.z.ai/zcode/electron/releases/3.17.2/linux-x64/ZCode.deb">
<a href="https://cdn-zcode.z.ai/zcode/electron/releases/3.18.0/linux-arm64/ZCode.deb">
"""

MANIFEST = """version: 3.17.2
files:
  - url: ZCode-3.17.2-linux-x64.AppImage
    sha512: AAAA
    size: 1
  - url: ZCode-3.17.2-linux-x64.deb
    sha512: QkJCQg==
    size: 2
"""


def test_latest_version_compares_numerically_per_arch():
    assert zcode_cli.latest_version(PAGE, "x64") == "3.17.2"
    assert zcode_cli.latest_version(PAGE, "arm64") == "3.18.0"
    assert zcode_cli.latest_version("nothing", "x64") is None


def test_manifest_gives_the_hash_of_the_named_file():
    assert zcode_cli.parse_manifest(MANIFEST, "ZCode-3.17.2-linux-x64.deb") == "QkJCQg=="
    assert zcode_cli.parse_manifest(MANIFEST, "ZCode-3.17.2-linux-x64.rpm") is None


def _ar(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    out.write(b"!<arch>\n")
    for name, data in members.items():
        header = f"{name + '/':<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(data):<10}`\n"
        out.write(header.encode())
        out.write(data + (b"\n" if len(data) % 2 else b""))
    return out.getvalue()


def _deb(tmp_path, files: dict[str, bytes], links: dict[str, str] | None = None):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type, info.linkname = tarfile.SYMTYPE, target
            tar.addfile(info)
    deb = tmp_path / "zcode.deb"
    deb.write_bytes(
        _ar({"debian-binary": b"2.0\n", "control.tar.xz": b"x", "data.tar.xz": buf.getvalue()})
    )
    return deb


def test_unpack_keeps_only_the_cli_parts_and_links_the_provider_config(tmp_path):
    res = "./opt/ZCode/resources/"
    deb = _deb(
        tmp_path,
        {
            res + "glm/zcode.cjs": b"cli",
            res + "config/provider/zcode-builtin.json": b"{}",
            res + "tools/rg": b"bin",
            res + "app.asar": b"desktop",
            "./usr/bin/zcode": b"desktop launcher",
        },
    )
    dest = tmp_path / "share" / "zcode"
    zcode_cli.unpack(deb, dest)
    assert zcode_cli.cli_path(dest).read_bytes() == b"cli"
    assert (dest / "glm" / "provider" / "zcode-builtin.json").read_bytes() == b"{}"
    assert sorted(p.name for p in dest.iterdir()) == ["config", "glm", "tools"]

    # Reinstalling replaces the old copy.
    zcode_cli.unpack(deb, dest)
    assert zcode_cli.cli_path(dest).is_file()
    assert not dest.with_name("zcode.old").exists()


def test_unpack_refuses_packages_without_the_cli_or_with_escaping_links(tmp_path):
    dest = tmp_path / "zcode"
    with pytest.raises(ValueError, match="zcode.cjs"):
        zcode_cli.unpack(_deb(tmp_path, {"./opt/ZCode/resources/tools/rg": b""}), dest)
    escaping = _deb(
        tmp_path,
        {"./opt/ZCode/resources/glm/zcode.cjs": b"cli"},
        {"./opt/ZCode/resources/glm/evil": "/etc/passwd"},
    )
    with pytest.raises(tarfile.TarError):
        zcode_cli.unpack(escaping, dest)
    assert not dest.exists()
    with pytest.raises(ValueError):
        (tmp_path / "bad.deb").write_bytes(b"not an archive")
        zcode_cli.unpack(tmp_path / "bad.deb", dest)


def test_launcher_is_written_once(tmp_path):
    cli = tmp_path / "zcode.cjs"
    launcher = zcode_cli.write_launcher(cli, tmp_path / "bin")
    assert launcher and f'node "{cli}"' in launcher.read_text()
    assert zcode_cli.write_launcher(cli, tmp_path / "bin") is None


async def test_install_rejects_a_package_with_the_wrong_hash(tmp_path, monkeypatch):
    import httpx

    deb = b"package bytes"
    good = base64.b64encode(hashlib.sha512(deb).digest()).decode()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("latest.yml"):
            sha = good if "3.17.2" in request.url.path else "wrong"
            return httpx.Response(200, text=f"- url: ZCode-3.17.2-linux-x64.deb\n  sha512: {sha}\n")
        if request.url.path.endswith(".deb"):
            return httpx.Response(200, content=deb)
        return httpx.Response(200, text=PAGE.replace("3.17.2", "3.17.3"))

    real = httpx.AsyncClient
    monkeypatch.setattr(
        zcode_cli.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    monkeypatch.setattr(zcode_cli, "arch", lambda: "x64")
    with pytest.raises(RuntimeError, match="sha512|发布清单"):
        await zcode_cli.install(lambda _: None, tmp_path / "zcode", tmp_path / "bin")
    assert not (tmp_path / "zcode").exists()


def _app(tmp_path: Path) -> Path:
    """A ZCode.app 3.18 layout: provider config under config/, not glm/."""
    res = tmp_path / "Resources"
    (res / "glm" / "packages").mkdir(parents=True)
    (res / "config" / "provider").mkdir(parents=True)
    (res / "config" / "provider" / "zcode-builtin.json").write_text("{}")
    (res / "tools").mkdir()
    cli = res / "glm" / "zcode.cjs"
    cli.write_text("v1")
    return cli


def test_app_cli_lays_out_provider_next_to_a_copy(tmp_path: Path) -> None:
    cli = _app(tmp_path)
    dest = tmp_path / "shim"
    out = zcode_cli.app_cli(cli, dest)
    assert out == dest / "glm" / "zcode.cjs"
    assert not out.is_symlink() and out.read_text() == "v1"
    assert (dest / "glm" / "provider" / "zcode-builtin.json").is_file()
    assert (dest / "glm" / "packages").resolve() == (cli.parent / "packages").resolve()
    assert (dest / "tools").is_symlink()

    cli.write_text("v2-longer")
    assert zcode_cli.app_cli(cli, dest).read_text() == "v2-longer"


def test_app_cli_leaves_a_complete_layout_alone(tmp_path: Path) -> None:
    cli = _app(tmp_path)
    (cli.parent / "provider").symlink_to(tmp_path / "Resources" / "config" / "provider")
    assert zcode_cli.app_cli(cli, tmp_path / "shim") == cli
    assert not (tmp_path / "shim").exists()


def test_zcode_home_has_a_private_credential_secret(tmp_path: Path) -> None:
    from team_bot.accounts.service import zcode_home

    secret = zcode_home(tmp_path, 1) / "v2" / "credential-secret"
    first = secret.read_text()
    assert 32 <= len(first.encode()) <= 4096
    assert secret.stat().st_mode & 0o077 == 0
    zcode_home(tmp_path, 1)
    assert secret.read_text() == first


def _builtin_json(revision: int, models: list[str]) -> str:
    import json

    return json.dumps(
        {
            "revision": revision,
            "config": {
                "providerConfigRules": {
                    "providerRules": [
                        {
                            "providerId": "account:zai-individual-coding-plan",
                            "config": {"builtinModelIds": models},
                        }
                    ]
                }
            },
        }
    )


def test_app_cli_migrates_symlink_provider_to_writable_copy(tmp_path: Path) -> None:
    cli = _app(tmp_path)
    dest = tmp_path / "shim"
    # Simulate an older shim where glm/provider was a symlink to the read-only bundle.
    (dest / "glm").mkdir(parents=True)
    import shutil

    shutil.copy2(cli, dest / "glm" / "zcode.cjs")
    (dest / "glm" / "provider").symlink_to(tmp_path / "Resources" / "config" / "provider")

    out = zcode_cli.app_cli(cli, dest)
    assert out == dest / "glm" / "zcode.cjs"
    provider_dir = dest / "glm" / "provider"
    assert provider_dir.is_dir() and not provider_dir.is_symlink()
    assert (provider_dir / "zcode-builtin.json").is_file()


def test_sync_from_runtime_cache_applies_higher_revision(tmp_path: Path) -> None:
    target = tmp_path / "zcode-builtin.json"
    target.write_text(_builtin_json(44, ["GLM-5.3"]))
    cache = tmp_path / "runtime" / "darwin-aarch64" / "3.19.1" / "endpoint-abc"
    cache.mkdir(parents=True)
    (cache / "zcode-builtin.json").write_text(_builtin_json(47, ["GLM-5.4", "GLM-5.3"]))

    assert zcode_cli.sync_from_runtime_cache(target, runtime_root=tmp_path / "runtime") == 47
    assert "GLM-5.4" in target.read_text()
    # A second run with the same revision is a no-op.
    assert zcode_cli.sync_from_runtime_cache(target, runtime_root=tmp_path / "runtime") is None


async def test_refresh_builtin_config_fetches_newer_cdn_release(
    tmp_path: Path, monkeypatch
) -> None:
    import httpx

    home = tmp_path / "zcode"
    (home / "glm").mkdir(parents=True)
    (home / "config" / "provider").mkdir(parents=True)
    cli = home / "glm" / "zcode.cjs"
    cli.write_text("cli")
    target = home / "config" / "provider" / "zcode-builtin.json"
    target.write_text(_builtin_json(44, ["GLM-5.3"]))
    (home / ".app-version").write_text("3.19.1\n")

    remote_body = _builtin_json(47, ["GLM-5.4", "GLM-5.3"])
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/api/v1/client/configs":
            assert request.url.params["app_version"] == "3.19.1"
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "configs": {
                            "builtin_provider_config_json": (
                                "https://cdn-zcode.z.ai/zcode/config/zcode-builtin-production-23131.json"
                            )
                        }
                    },
                },
            )
        return httpx.Response(200, text=remote_body)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        zcode_cli.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    zcode_cli._LAST_REFRESH.clear()
    logs: list[str] = []
    updated = await zcode_cli.refresh_builtin_config(
        cli, log_fn=logs.append, force=True, runtime_root=tmp_path / "empty-runtime"
    )
    assert updated is True
    assert "GLM-5.4" in target.read_text()
    assert any("44 → 47" in line for line in logs)
    assert len(calls) == 2

    # Throttled when called again without force.
    assert (
        await zcode_cli.refresh_builtin_config(cli, runtime_root=tmp_path / "empty-runtime")
        is False
    )
    assert len(calls) == 2
