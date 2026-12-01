"""Meeting registration, the minutes poll state machine and the API."""

import json
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from helpers import last_reply, make_bot, messages, open_dm, send, settle
from sqlalchemy import select

from team_bot.instance.settings import set_setting
from team_bot.meetings import service as meeting_service
from team_bot.meetings.feishu import FeishuClient
from team_bot.meetings.service import check_meeting, parse_invite, parse_start
from team_bot.models import Attachment, AuditLog, Meeting

FEISHU_JOIN = "https://vc.feishu.cn/j/123456789?pwd=abc"
ZOOM_JOIN = "https://zoom.us/j/987654321?pwd=x"
MINUTES_LINK = "https://example.feishu.cn/minutes/obcnq3b9jl72l83w"


def meeting_id_of(text: str) -> int:
    return int(re.search(r"id=(\d+)", text).group(1))


def test_parse_invite_classifies_links():
    assert parse_invite(FEISHU_JOIN) == ("feishu", "123456789", "")
    assert parse_invite(MINUTES_LINK) == ("feishu", "", "obcnq3b9jl72l83w")
    assert parse_invite("https://vc.feishu.cn/a/meeting") == ("feishu", "", "")
    assert parse_invite(ZOOM_JOIN) == ("zoom", "987654321", "")
    assert parse_invite("https://meet.google.com/abc-defg-hij") == ("google", "", "")
    assert parse_invite("https://example.com/j/123") == ("unknown", "", "")
    assert parse_invite("not a link") == ("unknown", "", "")


def test_parse_start_accepts_common_formats():
    expected = datetime(2026, 11, 15, 7, 0, tzinfo=UTC)  # 15:00 Asia/Shanghai
    assert parse_start("2026-11-15 15:00") == expected
    assert parse_start("2026-11-15T15:00:00+08:00") == expected
    assert parse_start("2026-11-15T07:00:00Z") == expected
    assert parse_start("2026/11/15 15:00") == expected
    with pytest.raises(ValueError):
        parse_start("明天下午")


def mcp(client, headers, chat_id, tool, args):
    send(client, headers, chat_id, f"!mcp {tool} {json.dumps(args)}")
    settle(client)
    return last_reply(client, headers, chat_id)["content"]


def set_feishu_creds(client):
    state = client.app.state
    with state.session_factory() as session:
        set_setting(session, state.cipher, "feishu_app_id", "cli_test")
        set_setting(session, state.cipher, "feishu_app_secret", "secret")
        session.commit()


class FakeClient(FeishuClient):
    """Stands in for FeishuClient; each instance shares the class-level script."""

    # Tests overwrite these per scenario.
    meeting: dict = {}
    detail: dict = {}
    artifacts: dict = {}
    transcript: str | None = None

    def __init__(self, app_id: str, app_secret: str) -> None:
        """Skips the real client's setup; no requests are made."""

    async def find_meeting(self, meeting_no: str) -> dict | None:
        return self.meeting or None

    async def meeting_detail(self, meeting_id: str) -> dict:
        return self.detail

    async def minutes_artifacts(self, minute_token: str) -> dict:
        return self.artifacts

    async def minutes_transcript(self, minute_token: str) -> str | None:
        return self.transcript


def ended_detail(**extra) -> dict:
    now = str(int(time.time()) - 600)
    return {
        "topic": "项目周会",
        "start_time": str(int(time.time()) - 4200),
        "end_time": now,
        "minute_token": "obctoken123",
        **extra,
    }


def register(client, headers, chat_id, url=FEISHU_JOIN, duration=30, note="", starts_at=""):
    args = {"invite_url": url, "duration_minutes": duration, "note": note}
    if starts_at:
        args["starts_at"] = starts_at
    return mcp(client, headers, chat_id, "register_meeting", args)


def test_register_meeting_from_chat(client, alice, fake, inproc_mcp):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    future = (datetime.now(UTC) + timedelta(days=7)).replace(
        hour=7, minute=0, second=0, microsecond=0
    )
    reply = register(
        client,
        alice,
        chat["id"],
        note="留意和 bot 有关的排期",
        starts_at=f"{future:%Y-%m-%d} 15:00",
    )

    meeting_id = meeting_id_of(reply)
    assert "已登记飞书会议" in reply and "123456789" in reply
    assert f"时间 {future:%m-%d} 15:00 ~ {future:%m-%d} 15:30" in reply
    with client.app.state.session_factory() as session:
        meeting = session.get(Meeting, meeting_id)
        assert meeting.status == "pending"
        assert meeting.owner_id and meeting.project_id is None
        assert meeting.note == "留意和 bot 有关的排期"
        assert meeting.starts_at == future
        assert session.scalars(
            select(AuditLog).where(AuditLog.action == "meeting.registered")
        ).all()
    assert client.app.state.meeting_scheduler.job_ids() == [f"meeting:{meeting_id}"]
    assert "123456789" in mcp(client, alice, chat["id"], "list_meetings", {})
    assert any(
        "登记了会议" in m["content"] and m["kind"] == "system"
        for m in messages(client, alice, chat["id"])
    )


def test_register_meeting_unsupported_and_invalid(client, alice, fake, inproc_mcp):
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    reply = register(client, alice, chat["id"], url=ZOOM_JOIN)
    assert "暂不支持自动拉取" in reply
    meeting_id = meeting_id_of(reply)
    with client.app.state.session_factory() as session:
        assert session.get(Meeting, meeting_id).status == "unsupported"
    assert client.app.state.meeting_scheduler.job_ids() == []

    assert "无法识别" in register(client, alice, chat["id"], url="https://example.com/x")
    assert "没有会议号" in register(client, alice, chat["id"], url="https://vc.feishu.cn/a/room")


def test_minutes_link_delivers_without_meeting_lookup(client, alice, fake, inproc_mcp, monkeypatch):
    """A 妙记 link already has its token, so no meeting resolution happens."""
    FakeClient.meeting = {}
    FakeClient.detail = {}
    FakeClient.artifacts = {"summary": "直接从妙记链接拉到的总结"}
    FakeClient.transcript = None
    monkeypatch.setattr(meeting_service, "FeishuClient", FakeClient)
    set_feishu_creds(client)

    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    reply = register(client, alice, chat["id"], url=MINUTES_LINK)
    meeting_id = meeting_id_of(reply)
    assert "妙记链接" in reply

    result = client.portal.call(check_meeting, client.app.state, meeting_id)
    assert "纪要已生成" in result
    settle(client)
    with client.app.state.session_factory() as session:
        meeting = session.get(Meeting, meeting_id)
        assert meeting.status == "done"
        assert meeting.minute_token == "obcnq3b9jl72l83w"
        assert meeting.meeting_id == ""  # the lookup was skipped entirely


def test_check_meeting_delivers_minutes(client, alice, fake, inproc_mcp, monkeypatch):
    FakeClient.meeting = {"meeting_id": "7011111111111111111", "meeting_no": "123456789"}
    FakeClient.detail = ended_detail()
    FakeClient.artifacts = {
        "summary": "讨论了 v1 排期",
        "todos": [{"content": "整理会议纪要"}, {"content": "更新排期表"}],
        "keywords": [{"keyword": "排期"}],
    }
    FakeClient.transcript = "张三: 我们先过排期。"
    monkeypatch.setattr(meeting_service, "FeishuClient", FakeClient)
    set_feishu_creds(client)

    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    reply = register(client, alice, chat["id"])
    meeting_id = meeting_id_of(reply)

    result = client.portal.call(check_meeting, client.app.state, meeting_id)
    assert "纪要已生成" in result
    settle(client)

    with client.app.state.session_factory() as session:
        meeting = session.get(Meeting, meeting_id)
        assert meeting.status == "done"
        assert meeting.topic == "项目周会"
        assert meeting.minute_token == "obctoken123"
    assert client.app.state.meeting_scheduler.job_ids() == []

    delivered = [
        m
        for m in messages(client, alice, chat["id"])
        if m["kind"] == "text" and m["meta"].get("meeting_id") == meeting_id
    ][0]
    names = [a["filename"] for a in delivered["meta"]["attachments"]]
    assert any("纪要.md" in n for n in names) and any("逐字稿.txt" in n for n in names)
    markdown = next(
        p for p in delivered["meta"]["attachments"] if p["filename"].endswith("纪要.md")
    )
    with client.app.state.session_factory() as session:
        path = Path(session.get(Attachment, markdown["id"]).path)
    assert "讨论了 v1 排期" in path.read_text(encoding="utf-8")


def test_check_meeting_waits_and_fails(client, alice, fake, inproc_mcp, monkeypatch):
    FakeClient.meeting = {"meeting_id": "7011111111111111111", "meeting_no": "123456789"}
    FakeClient.detail = {"topic": "项目周会", "end_time": None}
    FakeClient.artifacts = {}
    FakeClient.transcript = None
    monkeypatch.setattr(meeting_service, "FeishuClient", FakeClient)
    set_feishu_creds(client)

    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    reply = register(client, alice, chat["id"])
    meeting_id = meeting_id_of(reply)

    result = client.portal.call(check_meeting, client.app.state, meeting_id)
    assert "会议还没结束" in result
    with client.app.state.session_factory() as session:
        assert session.get(Meeting, meeting_id).status == "pending"
    assert client.app.state.meeting_scheduler.job_ids() == [f"meeting:{meeting_id}"]

    # The meeting ended but produced no 妙记: the row fails and the chat is told.
    FakeClient.detail = ended_detail(minute_token="")
    result = client.portal.call(check_meeting, client.app.state, meeting_id)
    assert "没有找到妙记" in result
    settle(client)
    with client.app.state.session_factory() as session:
        assert session.get(Meeting, meeting_id).status == "failed"
    assert client.app.state.meeting_scheduler.job_ids() == []
    assert any("没有拉到" in m["content"] for m in messages(client, alice, chat["id"]))

    # fetch_meeting_minutes retries a failed meeting and now delivers.
    FakeClient.detail = ended_detail()
    FakeClient.artifacts = {"summary": "补发的总结"}
    FakeClient.transcript = None
    retry = mcp(client, alice, chat["id"], "fetch_meeting_minutes", {"meeting_id": meeting_id})
    assert "纪要已生成" in retry
    settle(client)
    with client.app.state.session_factory() as session:
        assert session.get(Meeting, meeting_id).status == "done"


def test_meetings_api(client, alice, bob, fake, inproc_mcp, monkeypatch):
    FakeClient.meeting = {}
    FakeClient.detail = {"topic": "", "end_time": None}
    monkeypatch.setattr(meeting_service, "FeishuClient", FakeClient)
    set_feishu_creds(client)
    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    reply = register(client, alice, chat["id"])
    meeting_id = meeting_id_of(reply)

    listed = client.get("/api/meetings", headers=alice).json()
    assert [m["id"] for m in listed] == [meeting_id]
    assert listed[0]["platform_label"] == "飞书" and listed[0]["can_manage"]
    # Bob neither owns the bot nor sits in the DM, so he sees nothing…
    assert client.get("/api/meetings", headers=bob).json() == []
    bot_meetings = client.get(f"/api/bots/{bot['id']}/meetings", headers=alice).json()
    assert [m["id"] for m in bot_meetings] == [meeting_id]

    # …but a meeting in a group chat he belongs to shows up in his calendar.
    project = client.post("/api/projects", json={"name": "lab"}, headers=alice).json()
    group = client.post(
        "/api/chats",
        json={
            "kind": "group",
            "project_id": project["id"],
            "bot_ids": [bot["id"]],
            "emails": ["bob@x.com"],
        },
        headers=alice,
    ).json()
    from datetime import timedelta as _td

    from team_bot.db import utcnow as _now
    from team_bot.models import User

    with client.app.state.session_factory() as session:
        alice_id = session.scalar(select(User.id).where(User.email == "alice@x.com"))
        group_meeting = Meeting(
            owner_id=alice_id,
            bot_id=bot["id"],
            chat_id=group["id"],
            platform="feishu",
            invite_url=FEISHU_JOIN,
            meeting_no="123456789",
            starts_at=_now(),
            ends_at=_now() + _td(hours=1),
        )
        session.add(group_meeting)
        session.commit()
        group_id = group_meeting.id
    assert [m["id"] for m in client.get("/api/meetings", headers=bob).json()] == [group_id]

    cancelled = client.patch(
        f"/api/meetings/{meeting_id}", json={"cancelled": True}, headers=alice
    ).json()
    assert cancelled["status"] == "cancelled"
    assert client.app.state.meeting_scheduler.job_ids() == []

    resumed = client.patch(
        f"/api/meetings/{meeting_id}", json={"retry": True}, headers=alice
    ).json()
    assert resumed["status"] == "pending"
    assert client.app.state.meeting_scheduler.job_ids() == [f"meeting:{meeting_id}"]

    assert client.delete(f"/api/meetings/{meeting_id}", headers=alice).status_code == 204
    remaining = client.get("/api/meetings", headers=alice).json()
    assert [m["id"] for m in remaining] == [group_id]


def test_parse_invite_calendar_share_and_markdown_link():
    share = "https://www.feishu.cn/calendar/share?token=d072568e399af0857cae73588fce6552"
    assert parse_invite(share) == ("feishu", "", "")
    assert parse_invite(f"[{share}]({share})") == ("feishu", "", "")
    assert parse_invite(f"[入会]({FEISHU_JOIN})") == ("feishu", "123456789", "")


def test_register_meeting_saves_topic_and_resolves_calendar_share(
    client, alice, fake, inproc_mcp, monkeypatch
):
    async def fake_lark_cli(*args, **kwargs):
        return {
            "ok": True,
            "data": [
                {
                    "summary": "集中办公",
                    "start_time": {"datetime": "2026-12-02T02:00:00Z"},
                    "end_time": {"datetime": "2026-12-02T11:00:00Z"},
                    "vchat": {"meeting_url": "https://vc.feishu.cn/j/104879375"},
                },
                {
                    "summary": "对下 support api 的需求",
                    "start_time": {"datetime": "2026-12-02T02:30:00Z"},
                    "end_time": {"datetime": "2026-12-02T03:00:00Z"},
                    "vchat": {"meeting_url": "https://vc.feishu.cn/j/364755292"},
                },
            ],
        }

    monkeypatch.setattr(meeting_service, "_run_lark_cli", fake_lark_cli)

    bot = make_bot(client, alice)
    chat = open_dm(client, alice, bot["id"])
    share = "https://www.feishu.cn/calendar/share?token=d072568e399af0857cae73588fce6552"
    reply = mcp(
        client,
        alice,
        chat["id"],
        "register_meeting",
        {
            "invite_url": f"[{share}]({share})",
            "topic": "对下 support api 的需求",
            "starts_at": "2026-12-02 10:30",
        },
    )
    meeting_id = meeting_id_of(reply)
    assert "「对下 support api 的需求」" in reply
    assert "364755292" in reply
    with client.app.state.session_factory() as session:
        m = session.get(Meeting, meeting_id)
        assert m.topic == "对下 support api 的需求"
        assert m.meeting_no == "364755292"
        assert m.invite_url == "https://vc.feishu.cn/j/364755292"
        assert int((m.ends_at - m.starts_at).total_seconds() // 60) == 30

    # Owners can also rename a meeting's topic directly via PATCH /api/meetings/{id}.
    patched = client.patch(
        f"/api/meetings/{meeting_id}",
        json={"topic": "Support API 需求评审"},
        headers=alice,
    ).json()
    assert patched["topic"] == "Support API 需求评审"
