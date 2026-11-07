"""Web Push subscriptions, notification targeting and login throttling."""

import json

from helpers import make_bot, open_dm, pending_card, send, settle, wait_for
from test_projects import make_group, make_project

from team_bot.models import PushSubscription


def subscribe(client, headers, endpoint):
    resp = client.post(
        "/api/push/subscribe",
        json={"endpoint": endpoint, "keys": {"p256dh": "pk", "auth": "au"}},
        headers=headers,
    )
    assert resp.status_code == 204, resp.text


def capture(client, gone=()):
    pusher = client.app.state.pusher
    pusher.background = False
    sent = []

    def deliver(target, data):
        sent.append((target[1], json.loads(data)))
        return target[1] not in gone

    pusher.deliver = deliver
    return sent


def test_key_and_subscription_lifecycle(client, alice, bob):
    key = client.get("/api/push/key", headers=alice).json()["key"]
    assert len(key) == 87 and "=" not in key
    assert client.get("/api/push/key").status_code == 401
    bad = client.post(
        "/api/push/subscribe",
        json={"endpoint": "http://x", "keys": {"p256dh": "a", "auth": "b"}},
        headers=alice,
    )
    assert bad.status_code == 422
    subscribe(client, alice, "https://push.test/a")
    # Re-subscribing the same browser as another user moves it.
    subscribe(client, bob, "https://push.test/a")
    with client.app.state.session_factory() as session:
        subs = session.query(PushSubscription).all()
        assert [(s.endpoint, s.user_id) for s in subs] == [("https://push.test/a", 2)]
    client.post("/api/push/unsubscribe", json={"endpoint": "https://push.test/a"}, headers=alice)
    with client.app.state.session_factory() as session:
        assert session.query(PushSubscription).count() == 1
    client.post("/api/push/unsubscribe", json={"endpoint": "https://push.test/a"}, headers=bob)
    with client.app.state.session_factory() as session:
        assert session.query(PushSubscription).count() == 0


def test_mentions_notify_named_humans_only(client, alice, bob, fake):
    sent = capture(client)
    subscribe(client, alice, "https://push.test/alice")
    subscribe(client, bob, "https://push.test/bob")
    project = make_project(client, alice)
    coder = make_bot(client, alice, name="Coder")
    gid = make_group(client, alice, project["id"], bot_ids=[coder["id"]], emails=["bob@x.com"])[
        "id"
    ]
    send(client, alice, gid, "大家好")
    assert sent == []
    send(client, alice, gid, "@Bob 看下首页 @Alice")
    settle(client)
    assert [e for e, _ in sent] == ["https://push.test/bob"]
    payload = sent[0][1]
    assert payload["url"] == f"/chats/{gid}" and "Alice 提到了你" in payload["body"]


def test_approval_card_pushes_and_expired_subscription_is_dropped(client, alice, fake):
    sent = capture(client, gone={"https://push.test/old"})
    subscribe(client, alice, "https://push.test/new")
    subscribe(client, alice, "https://push.test/old")
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    send(client, alice, chat["id"], "!sh rm -rf build")
    card = pending_card(client, alice, chat["id"])
    wait_for(lambda: len(sent) == 2)
    assert all("请求审批" in p["body"] for _, p in sent)
    with client.app.state.session_factory() as session:
        left = [s.endpoint for s in session.query(PushSubscription)]
    assert left == ["https://push.test/new"]
    client.post(
        f"/api/approvals/{card['meta']['approval_id']}", json={"approve": False}, headers=alice
    )
    settle(client)


def test_login_rate_limit(client, alice):
    client.app.state.login_limiter.limit = 3
    bad = {"email": "alice@x.com", "password": "wrong-password"}
    codes = [client.post("/api/auth/login", json=bad).status_code for _ in range(4)]
    assert codes == [401, 401, 401, 429]
    good = client.post("/api/auth/login", json={**bad, "password": "password1"})
    assert good.status_code == 429 and good.json()["detail"] == "too_many_attempts"
    client.app.state.login_limiter.reset("alice@x.com|testclient")
    good = client.post("/api/auth/login", json={**bad, "password": "password1"})
    assert good.status_code == 200
