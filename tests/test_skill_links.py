"""Global skill links in the harnesses' user-level skill folders."""

import os
from pathlib import Path

from test_extensions import SKILL_MD, make_zip, upload

from team_bot.extensions import links, store


def linked(home: Path) -> dict[str, dict[str, str]]:
    out = {}
    for rel in links.SKILL_DIRS:
        folder = home / rel
        out[str(rel)] = (
            {p.name: os.path.realpath(p) for p in folder.iterdir()} if folder.is_dir() else {}
        )
    return out


def test_skills_are_linked_on_install_and_unlinked_on_delete(client, alice, tmp_path):
    user_home = tmp_path / "user-home"
    resp = upload(client, alice, make_zip({"SKILL.md": SKILL_MD.format(name="pdf")}))
    assert resp.status_code == 201, resp.text
    ext = resp.json()
    folder = os.path.realpath(store.extension_dir(client.app.state.settings.home, ext["id"]))
    for found in linked(user_home).values():
        assert found["pdf"] == folder

    resp = client.delete(f"/api/extensions/{ext['id']}", headers=alice)
    assert resp.status_code in (200, 204), resp.text
    for found in linked(user_home).values():
        assert "pdf" not in found


def test_sync_leaves_foreign_entries_alone_and_lowest_id_wins(tmp_path):
    home, user_home = tmp_path / "data", tmp_path / "u"
    for ext_id, desc in ((3, "later"), (2, "first")):
        src = tmp_path / f"src{ext_id}"
        src.mkdir()
        (src / "SKILL.md").write_text(SKILL_MD.format(name="dup").replace("does things", desc))
        store.install(src, home, ext_id)
    own = tmp_path / "own"
    own.mkdir()
    (user_home / ".claude" / "skills").mkdir(parents=True)
    (user_home / ".claude" / "skills" / "dup").symlink_to(own)
    (user_home / ".agents" / "skills" / "mine").mkdir(parents=True)

    links.sync(home, user_home)
    found = linked(user_home)
    assert found[".claude/skills"]["dup"] == os.path.realpath(own)
    assert found[".agents/skills"]["dup"] == os.path.realpath(store.extension_dir(home, 2))
    assert (user_home / ".agents" / "skills" / "mine").is_dir()

    store.remove(home, 2)
    links.sync(home, user_home)
    found = linked(user_home)
    assert found[".agents/skills"]["dup"] == os.path.realpath(store.extension_dir(home, 3))
    assert found[".claude/skills"]["dup"] == os.path.realpath(own)


def test_linking_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.setenv(links.LINK_HOME_ENV, "off")
    src = tmp_path / "s"
    src.mkdir()
    (src / "SKILL.md").write_text(SKILL_MD.format(name="x"))
    store.install(src, tmp_path / "data", 1)
    assert links.link_home() is None
    assert not (tmp_path / "user-home" / ".agents").exists()
