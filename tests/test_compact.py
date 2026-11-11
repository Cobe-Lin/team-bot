"""Per-bot context compaction: summary first, then a fresh session from it."""

from helpers import make_bot, messages, open_dm, send, settle
from test_projects import make_group, make_project


def test_compaction_summarises_then_starts_afresh_from_the_summary(client, alice, fake):
    bot = make_bot(client, alice)
    cid = open_dm(client, alice, bot["id"])["id"]
    send(client, alice, cid, "first")
    settle(client)

    resp = client.post(f"/api/chats/{cid}/compact", json={}, headers=alice)
    assert resp.status_code == 202, resp.text
    settle(client)
    assert "压缩上下文" in fake.calls[-1].prompt
    summary, note = messages(client, alice, cid)[-2:]
    assert summary["meta"]["compact"] and summary["status"] == "done"
    assert note["kind"] == "system" and note["meta"]["reset"]

    send(client, alice, cid, "next")
    settle(client)
    req = fake.calls[-1]
    assert req.resume is None and req.prompt == "next"
    assert "此前的对话已压缩" in req.history and summary["content"].strip() in req.history
    # The handoff starts at the summary; the turns before it are gone.
    assert req.history.split("<history>\n", 1)[1].startswith("你: ")


def test_compaction_targets_one_bot_in_a_group(client, alice, fake):
    one = make_bot(client, alice)
    two = make_bot(client, alice, name="Two")
    project = make_project(client, alice)
    cid = make_group(client, alice, project["id"], bot_ids=[one["id"], two["id"]])["id"]
    send(client, alice, cid, "hi all", mentions=[one["id"], two["id"]])
    settle(client)
    calls = len(fake.calls)
    resp = client.post(f"/api/chats/{cid}/compact", json={"bot_id": two["id"]}, headers=alice)
    assert resp.json() == {"bot_ids": [two["id"]]}
    settle(client)
    assert len(fake.calls) == calls + 1
    summary = messages(client, alice, cid)[-2]
    assert summary["bot_id"] == two["id"] and summary["meta"]["compact"]


def test_nothing_to_compact_before_the_bot_has_replied(client, alice, fake):
    bot = make_bot(client, alice)
    cid = open_dm(client, alice, bot["id"])["id"]
    resp = client.post(f"/api/chats/{cid}/compact", json={}, headers=alice)
    assert resp.status_code == 409 and "nothing_to_compact" in resp.text
