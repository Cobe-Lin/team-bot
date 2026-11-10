"""Sends Web Push notifications for approval cards, drafts and @mentions."""

import base64
import json
import logging
import re
import threading
from collections.abc import Callable
from pathlib import Path

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid
from pywebpush import WebPushException, webpush
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from team_bot.chats.service import member_user_ids, sender_name
from team_bot.models import Chat, ChatMember, Message, PushSubscription, User

logger = logging.getLogger(__name__)

Payload = dict[str, str]
Target = tuple[int, str, str, str]  # (subscription id, endpoint, p256dh, auth)


def load_vapid(home: Path) -> Vapid:
    """Loads the instance VAPID key from ``home/vapid.pem``, creating it once."""
    path = home / "vapid.pem"
    if not path.is_file():
        vapid = Vapid()
        vapid.generate_keys()
        vapid.save_key(str(path))
        path.chmod(0o600)
    return Vapid.from_file(str(path))


def notification_for(session: Session, msg: Message) -> tuple[set[int], Payload] | None:
    """Decides who gets a push for a new message, and what it says.

    Approval and draft cards go to every human in the chat. Human messages in
    group chats go to members named with ``@display name``.
    """
    chat = session.get(Chat, msg.chat_id)
    if chat is None:
        return None
    url = f"/chats/{chat.id}"
    who = sender_name(session, msg)
    title = chat.title if chat.kind == "group" else who
    if msg.kind == "approval":
        body = f"{who} 请求审批：{msg.meta.get('summary') or msg.content}"
        return set(member_user_ids(session, chat.id)), _payload(title, body, url, msg)
    if msg.kind == "draft":
        body = f"{who} 生成了草稿，等待确认：{msg.content}"
        return set(member_user_ids(session, chat.id)), _payload(title, body, url, msg)
    if msg.kind == "text" and msg.user_id and chat.kind == "group" and "@" in msg.content:
        humans = session.execute(
            select(User.id, User.display_name)
            .join(ChatMember, ChatMember.user_id == User.id)
            .where(ChatMember.chat_id == chat.id, User.id != msg.user_id)
        )
        named = {uid for uid, name in humans if name and _mentions(msg.content, name)}
        if named:
            return named, _payload(title, f"{who} 提到了你：{msg.content}", url, msg)
    return None


def _mentions(content: str, name: str) -> bool:
    return re.search(rf"@{re.escape(name)}(?![\w])", content) is not None


def _payload(title: str, body: str, url: str, msg: Message) -> Payload:
    return {"title": title, "body": body[:200], "url": url, "tag": f"msg-{msg.id}"}


class Pusher:
    """Delivers notifications to users' registered browsers.

    Delivery happens on a background thread so request handlers never wait on
    push services. Expired subscriptions (404/410) are deleted.
    """

    def __init__(self, state) -> None:
        """Binds to app state and loads (or creates) the VAPID key."""
        self._state = state
        self._vapid = load_vapid(state.settings.home)
        self.deliver: Callable[[Target, str], bool] = self._webpush
        self.background = True

    @property
    def public_key(self) -> str:
        """The VAPID application server key, base64url without padding."""
        raw = self._vapid.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    def on_message(self, session: Session, msg: Message) -> None:
        """Hub listener: queues pushes for a newly created message."""
        decided = notification_for(session, msg)
        if decided is None:
            return
        user_ids, payload = decided
        rows = session.execute(
            select(
                PushSubscription.id,
                PushSubscription.endpoint,
                PushSubscription.p256dh,
                PushSubscription.auth,
            ).where(PushSubscription.user_id.in_(user_ids))
        ).all()
        if not rows:
            return
        targets = [tuple(r) for r in rows]
        data = json.dumps(payload, ensure_ascii=False)
        if self.background:
            threading.Thread(target=self._send_all, args=(targets, data), daemon=True).start()
        else:
            self._send_all(targets, data)

    def _send_all(self, targets: list[Target], data: str) -> None:
        expired = [t[0] for t in targets if not self.deliver(t, data)]
        if expired:
            with self._state.session_factory() as session:
                session.execute(delete(PushSubscription).where(PushSubscription.id.in_(expired)))
                session.commit()

    def _webpush(self, target: Target, data: str) -> bool:
        """Sends one push; returns ``False`` when the subscription is gone."""
        _, endpoint, p256dh, auth = target
        claims = {"sub": f"mailto:{self._state.settings.smtp_from or 'admin@team-bot.local'}"}
        try:
            webpush(
                {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
                data,
                vapid_private_key=self._vapid,
                vapid_claims=claims,
                ttl=3600,
                timeout=10,
            )
        except WebPushException as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (404, 410):
                return False
            logger.warning("Web push failed: %s", exc)
        except Exception:  # noqa: BLE001 - never break the sender thread
            logger.exception("Web push failed")
        return True
