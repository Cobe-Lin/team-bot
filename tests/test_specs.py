from fastapi.testclient import TestClient

from team_bot.app import create_app


def test_presets_seeded_on_startup(settings, mailer, alice):
    with TestClient(create_app(settings, mailer=mailer)) as client:
        specs = client.get("/api/specs?scope=market", headers=alice).json()
        presets = [s for s in specs if s["is_preset"]]
        assert {s["category"] for s in presets} >= {"需求文档", "数据分析报告", "编程"}
        with TestClient(create_app(settings, mailer=mailer)):
            pass  # seeding twice is idempotent
        again = client.get("/api/specs?scope=market", headers=alice).json()
        assert len([s for s in again if s["is_preset"]]) == len(presets)


def test_crud_and_visibility(client, alice, bob):
    body = {"title": " PRD ", "category": "需求文档", "content": "# hi"}
    spec = client.post("/api/specs", json=body, headers=alice).json()
    assert spec["title"] == "PRD" and spec["visibility"] == "private"
    assert spec["owner_name"] == "Alice"

    assert client.get(f"/api/specs/{spec['id']}", headers=bob).status_code == 404
    assert client.get("/api/specs?scope=mine", headers=bob).json() == []

    resp = client.patch(f"/api/specs/{spec['id']}", json={"visibility": "public"}, headers=alice)
    assert resp.json()["visibility"] == "public"
    assert client.get(f"/api/specs/{spec['id']}", headers=bob).status_code == 200
    assert (
        client.patch(f"/api/specs/{spec['id']}", json={"title": "x"}, headers=bob).status_code
        == 403
    )
    assert client.delete(f"/api/specs/{spec['id']}", headers=bob).status_code == 403

    found = client.get("/api/specs?q=PR&category=需求文档", headers=bob).json()
    assert [s["id"] for s in found] == [spec["id"]]

    assert client.delete(f"/api/specs/{spec['id']}", headers=alice).status_code == 204
    assert client.get(f"/api/specs/{spec['id']}", headers=alice).status_code == 404


def test_fork_creates_private_copy(client, alice, bob):
    spec = client.post(
        "/api/specs",
        json={"title": "T", "category": "编程", "content": "c", "visibility": "public"},
        headers=alice,
    ).json()
    fork = client.post(f"/api/specs/{spec['id']}/fork", headers=bob).json()
    assert fork["owner_id"] != spec["owner_id"]
    assert fork["forked_from_id"] == spec["id"]
    assert fork["visibility"] == "private"


def test_validation(client, alice):
    resp = client.post(
        "/api/specs", json={"title": "  ", "category": "x", "content": "c"}, headers=alice
    )
    assert resp.status_code == 422
    assert "编程" in client.get("/api/specs/categories", headers=alice).json()


def test_requires_auth(client):
    assert client.get("/api/specs").status_code == 401


def test_admin_edits_preset_and_resets(client, alice, bob):
    from team_bot.specs.presets import seed_spec_presets

    presets = [s for s in client.get("/api/specs", headers=alice).json() if s["is_preset"]]
    spec = presets[0]
    assert spec["can_edit"] is True
    url = f"/api/specs/{spec['id']}"
    assert client.get(url, headers=bob).json()["can_edit"] is False
    assert client.patch(url, json={"title": "x"}, headers=bob).status_code == 403
    out = client.patch(url, json={"content": "改过", "visibility": "private"}, headers=alice)
    assert out.status_code == 200 and out.json()["content"] == "改过"
    assert out.json()["visibility"] == "public"
    assert client.delete(url, headers=alice).status_code == 403

    with client.app.state.session_factory() as session:
        seed_spec_presets(session)
    assert client.get(url, headers=bob).json()["content"] == "改过"
    reset = client.post(f"{url}/reset", headers=alice).json()
    assert reset["content"] == spec["content"]
    assert client.post(url + "/reset", headers=bob).status_code == 403
