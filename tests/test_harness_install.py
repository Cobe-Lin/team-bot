"""Installing harness CLIs from the web UI."""

import sys
import time

from team_bot.harness import install as install_module
from team_bot.harness.base import DriverStatus
from team_bot.harness.fake import FakeDriver
from team_bot.harness.install import Installer, Recipe
from team_bot.harness.registry import HarnessRegistry


class _Missing(FakeDriver):
    """A fake harness that shows up as installed once ``installed`` is set."""

    name = "fake"
    installed = False

    async def detect(self) -> DriverStatus:
        return DriverStatus(self.installed, "1.0" if self.installed else None, "")


def _setup(client, argv, driver=None):
    driver = driver or _Missing()
    client.app.state.harnesses = HarnessRegistry([driver])
    client.app.state.installer = Installer({"fake": Recipe(tuple(argv), "运行 fake login")})
    return driver


def _wait(client, headers):
    for _ in range(200):
        job = client.get("/api/harnesses/fake/install", headers=headers).json()
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("install never finished")


def test_admin_installs_a_missing_harness(client, alice):
    driver = _Missing()
    script = "import sys; print('added 1 package'); sys.stdout.flush()"
    _setup(client, [sys.executable, "-c", script], driver)
    listed = client.get("/api/harnesses", headers=alice).json()[0]
    assert not listed["available"] and listed["install"] is None
    assert listed["login_hint"] == "运行 fake login"
    assert listed["install_command"].startswith(f"{sys.executable} -c ")

    driver.installed = True  # what the command did, as the next probe sees it
    resp = client.post("/api/harnesses/fake/install", headers=alice)
    assert resp.status_code == 202 and resp.json()["status"] == "running"
    job = _wait(client, alice)
    assert job["status"] == "succeeded", job
    assert "added 1 package" in job["log"]
    assert job["log"][0].startswith("$ ")
    # The registry was re-probed, so the list shows it installed right away.
    listed = client.get("/api/harnesses", headers=alice).json()[0]
    assert listed["available"] and listed["install"]["status"] == "succeeded"


def test_failed_install_explains_why(client, alice):
    _setup(client, [sys.executable, "-c", "print('npm ERR! code EACCES'); raise SystemExit(243)"])
    client.post("/api/harnesses/fake/install", headers=alice)
    job = _wait(client, alice)
    assert job["status"] == "failed" and "npm config set prefix" in job["error"]

    _setup(client, [sys.executable, "-c", "raise SystemExit(3)"])
    client.post("/api/harnesses/fake/install", headers=alice)
    assert "退出码 3" in _wait(client, alice)["error"]

    # Exit 0 but the CLI is still not found: likely a PATH problem.
    _setup(client, [sys.executable, "-c", "pass"])
    client.post("/api/harnesses/fake/install", headers=alice)
    assert "PATH" in _wait(client, alice)["error"]

    # A recipe that knows the real reason (a desktop app it needs) says that instead.
    client.app.state.installer = Installer(
        {"fake": Recipe((sys.executable, "-c", "pass"), "login", "还需要桌面端")}
    )
    client.post("/api/harnesses/fake/install", headers=alice)
    assert _wait(client, alice)["error"] == "还需要桌面端"


def test_post_install_step_runs_and_can_fail(client, alice):
    driver = _Missing()
    _setup(client, [sys.executable, "-c", "pass"], driver)

    async def fetch(job, registry):
        job.add("fetched the extra CLI")
        driver.installed = True
        registry.replace(driver)

    client.app.state.installer = Installer(
        {"fake": Recipe((sys.executable, "-c", "pass"), "login", then=fetch)}
    )
    client.post("/api/harnesses/fake/install", headers=alice)
    job = _wait(client, alice)
    assert job["status"] == "succeeded" and "fetched the extra CLI" in job["log"]

    async def broken(job, registry):
        raise RuntimeError("下载 ZCode 失败：offline")

    client.app.state.installer = Installer(
        {"fake": Recipe((sys.executable, "-c", "pass"), "login", then=broken)}
    )
    client.post("/api/harnesses/fake/install", headers=alice)
    assert _wait(client, alice)["error"] == "下载 ZCode 失败：offline"


def test_zcode_recipe_fetches_its_cli():
    assert install_module.RECIPES["zcode"].then is not None
    assert "zcode login" in install_module.RECIPES["zcode"].login


def test_missing_npm_asks_for_node(client, alice, monkeypatch):
    _setup(client, ["npm", "install", "-g", "x"])
    monkeypatch.setattr(install_module.shutil, "which", lambda _: None)
    client.post("/api/harnesses/fake/install", headers=alice)
    job = _wait(client, alice)
    assert job["status"] == "failed" and "Node.js" in job["error"]


def test_install_is_admin_only_and_recipe_bound(client, alice, bob):
    _setup(client, [sys.executable, "-c", "pass"])
    assert client.post("/api/harnesses/fake/install", headers=bob).status_code == 403
    assert client.get("/api/harnesses/fake/install", headers=bob).status_code == 403
    assert client.post("/api/harnesses/nope/install", headers=alice).status_code == 404
    assert client.get("/api/harnesses/fake/install", headers=alice).status_code == 404


def test_every_builtin_harness_has_a_fixed_recipe():
    from team_bot.harness.registry import default_registry

    names = default_registry().names()
    assert set(install_module.RECIPES) == set(names)
    for name, recipe in install_module.RECIPES.items():
        if name == "antigravity":
            assert (
                recipe.argv[:2] == ("bash", "-c")
                and "antigravity.google/cli/install.sh" in recipe.argv[2]
            )
            assert recipe.command == "curl -fsSL https://antigravity.google/cli/install.sh | bash"
        else:
            assert recipe.argv[:3] == ("npm", "install", "-g") and len(recipe.argv) == 4
        assert recipe.login


def test_broken_cli_is_not_offered_for_install(client, alice):
    class _Broken(_Missing):
        async def detect(self) -> DriverStatus:
            return DriverStatus(False, detail="找到了 /x/fake，但没有响应", found=True)

    _setup(client, ["true"], _Broken())
    listed = client.get("/api/harnesses", headers=alice).json()[0]
    assert listed["found"] and not listed["available"]
    assert listed["install_command"] is None and listed["login_hint"]


async def test_probe_kills_a_hanging_cli_and_reports_it_found(tmp_path, monkeypatch):
    from team_bot.harness.probe import probe_cli

    hang = tmp_path / "hang"
    hang.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n")
    hang.chmod(0o755)
    fail = tmp_path / "fail"
    fail.write_text(f"#!{sys.executable}\nimport sys\nprint('v9')\nsys.exit(3)\n")
    fail.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    started = time.monotonic()
    status = await probe_cli("hang", "--version", timeout=0.5)
    assert time.monotonic() - started < 5
    assert status.found and not status.available and "没有响应" in status.detail
    status = await probe_cli("fail", "--version")
    assert status.found and not status.available and "退出码 3" in status.detail
    status = await probe_cli("absent", "--version")
    assert not status.found and not status.available
