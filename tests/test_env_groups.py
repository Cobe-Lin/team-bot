"""Bulk-imported env vars and whole groups bound to bots and group members."""

from helpers import make_bot, open_dm, send, settle
from test_projects import make_group, make_project

DB = [
    {"name": "DB_HOST", "value": "10.0.0.5"},
    {"name": "DB_PORT", "value": "3306"},
    {"name": "DB_PASSWORD", "value": "hunter2-long"},
]


def bulk(client, headers, items, **kw):
    return client.post("/api/env-vars/bulk", json={"items": items, **kw}, headers=headers)


def test_bulk_import_skip_or_overwrite(client, alice):
    resp = bulk(client, alice, DB, group=" 订单库   生产 ")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [v["name"] for v in body["created"]] == ["DB_HOST", "DB_PORT", "DB_PASSWORD"]
    assert {v["group"] for v in body["created"]} == {"订单库 生产"}
    sensitive = {v["name"]: v["sensitive"] for v in body["created"]}
    assert sensitive == {"DB_HOST": False, "DB_PORT": False, "DB_PASSWORD": True}
    assert "hunter2" not in resp.text

    again = [{"name": "DB_PORT", "value": "3307"}, {"name": "DB_NAME", "value": "orders"}]
    body = bulk(client, alice, again, group="订单库 生产").json()
    assert body["skipped"] == ["DB_PORT"] and [v["name"] for v in body["created"]] == ["DB_NAME"]
    body = bulk(client, alice, again, group="订单库 生产", overwrite=True).json()
    assert [v["name"] for v in body["updated"]] == ["DB_PORT", "DB_NAME"]
    assert body["updated"][0]["masked_value"] == "••••••"  # short values stay hidden

    dup = [{"name": "A", "value": "1"}, {"name": "A", "value": "2"}]
    assert bulk(client, alice, dup).json()["detail"] == "env_var_duplicate"
    assert bulk(client, alice, [{"name": "1X", "value": "1"}]).status_code == 422
    assert len(client.get("/api/env-vars", headers=alice).json()) == 4

    var = client.get("/api/env-vars", headers=alice).json()[0]
    patched = client.patch(f"/api/env-vars/{var['id']}", json={"group": ""}, headers=alice)
    assert patched.json()["group"] == ""


def test_bot_binds_a_group_that_follows_new_members(client, alice, bob, fake):
    bulk(client, alice, DB, group="orders")
    bulk(client, bob, [{"name": "BOB_ONLY", "value": "x"}], group="bobs")
    bot = make_bot(client, alice, env_groups=["orders"])
    assert bot["env_groups"] == ["orders"]
    bad = client.patch(f"/api/bots/{bot['id']}", json={"env_groups": ["bobs"]}, headers=alice)
    assert bad.json()["detail"] == "env_group_not_found"

    # A variable added to the group later is picked up without rebinding.
    bulk(client, alice, [{"name": "DB_NAME", "value": "orders"}], group="orders")
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "go")
    settle(client)
    req = fake.calls[0]
    assert (req.env["DB_HOST"], req.env["DB_PORT"], req.env["DB_NAME"]) == (
        "10.0.0.5",
        "3306",
        "orders",
    )
    assert "DB_PASSWORD" not in req.env and "DB_PASSWORD" in req.system_prompt

    # Others see a public bot but not which groups its owner bound.
    client.patch(f"/api/bots/{bot['id']}", json={"visibility": "public"}, headers=alice)
    assert client.get(f"/api/bots/{bot['id']}", headers=bob).json()["env_groups"] is None

    # Emptying a bound group doesn't block saving the bot: it stays bound.
    for v in client.get("/api/env-vars", headers=alice).json():
        if v["group"] == "orders":
            client.delete(f"/api/env-vars/{v['id']}", headers=alice)
    resp = client.patch(f"/api/bots/{bot['id']}", json={"env_groups": ["orders"]}, headers=alice)
    assert resp.status_code == 200, resp.text
    assert resp.json()["env_groups"] == ["orders"]


def test_group_member_binds_project_groups(client, alice, bob, fake):
    project = make_project(client, alice)
    pid = project["id"]
    bulk(client, alice, DB, group="staging-db", project_id=pid)
    bulk(client, alice, [{"name": "GLOBAL", "value": "g"}], group="staging-db")
    coder = make_bot(client, alice, name="Coder")
    group = make_group(client, alice, pid, bot_ids=[coder["id"]], emails=["bob@x.com"])
    member = next(m for m in group["members"] if m["bot_id"] == coder["id"])
    url = f"/api/chats/{group['id']}/members/{member['id']}/binding"
    ref = {"owner_id": member["added_by"], "name": "staging-db"}

    resp = client.put(url, json={"env_groups": [ref]}, headers=alice)
    assert resp.status_code == 200, resp.text
    bound = next(m for m in resp.json()["members"] if m["bot_id"] == coder["id"])
    assert bound["env_groups"] == [ref]

    # Bob keeps Alice's binding when saving, but cannot add groups in her name.
    keep = client.put(url, json={"env_groups": [ref]}, headers=bob)
    assert keep.status_code == 200
    fake_ref = {"owner_id": member["added_by"], "name": "other"}
    assert client.put(url, json={"env_groups": [ref, fake_ref]}, headers=bob).status_code == 404
    missing = {"owner_id": member["added_by"], "name": "nope"}
    assert client.put(url, json={"env_groups": [missing]}, headers=alice).status_code == 404

    send(client, alice, group["id"], "@Coder 连数据库")
    settle(client)
    env = fake.calls[0].env
    assert env["DB_HOST"] == "10.0.0.5"
    assert "GLOBAL" not in env  # the user-scope group of the same name is separate
