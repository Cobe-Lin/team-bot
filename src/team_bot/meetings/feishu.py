"""Feishu Open API client for meeting lookups and 妙记 (minutes) artifacts.

Everything here runs with the app's own tenant access token, so only app
credentials are needed. Event subscriptions (``minutes.minute.generated_v1``)
would additionally require a user access token and are deliberately not used;
``service.check_meeting`` polls instead.

Response shapes are parsed defensively: the official docs describe the fields
but not always the exact nesting, and a tolerant reader keeps the poll loop
working across small API revisions.
"""

import logging
import time
from datetime import UTC, datetime
from typing import Any

import httpx

logger = logging.getLogger(__name__)

BASE_URL = "https://open.feishu.cn"
_TIMEOUT = httpx.Timeout(15)


class FeishuError(Exception):
    """A Feishu API call failed; ``msg`` is safe to show to users."""

    def __init__(self, code: int | str, msg: str) -> None:
        """Keeps the API ``code`` next to the user-safe ``msg``."""
        super().__init__(f"Feishu API {code}: {msg}")
        self.code = code
        self.msg = msg


def _dig(data: Any, *paths: tuple[str, ...]) -> Any:
    """Returns the first ``paths`` key chain found in nested dicts, else None."""
    for path in paths:
        node = data
        for key in path:
            if not isinstance(node, dict):
                node = None
                break
            node = node.get(key)
        if node is not None:
            return node
    return None


def _parse_time(value: Any) -> datetime | None:
    """Reads a Feishu timestamp (unix seconds, str or int) as a UTC datetime."""
    if value in (None, "", 0, "0"):
        return None
    try:
        return datetime.fromtimestamp(int(value), tz=UTC)
    except (TypeError, ValueError, OSError):
        return None


class FeishuClient:
    """Thin async client over the handful of endpoints the meetings feature uses."""

    def __init__(self, app_id: str, app_secret: str, base_url: str = BASE_URL) -> None:
        """Credentials are read once; the token is fetched lazily and cached."""
        self._app_id = app_id
        self._app_secret = app_secret
        self._base_url = base_url.rstrip("/")
        self._token: str | None = None
        self._token_expires = 0.0

    async def _get_token(self, client: httpx.AsyncClient) -> str:
        """Fetches and caches the tenant access token."""
        if self._token and time.monotonic() < self._token_expires:
            return self._token
        resp = await client.post(
            f"{self._base_url}/open-apis/auth/v3/tenant_access_token/internal",
            json={"app_id": self._app_id, "app_secret": self._app_secret},
        )
        data = self._json(resp)
        token = data.get("tenant_access_token")
        if not token:
            raise FeishuError(data.get("code", resp.status_code), data.get("msg") or "未返回 token")
        # Refresh a minute before the reported expiry.
        self._token = token
        self._token_expires = time.monotonic() + max(int(data.get("expire", 0)) - 60, 60)
        return token

    @staticmethod
    def _json(resp: httpx.Response) -> dict:
        """Decodes a response, raising :class:`FeishuError` on any failure."""
        try:
            data = resp.json()
        except ValueError as exc:
            http = f"HTTP {resp.status_code}"
            raise FeishuError(resp.status_code, f"响应不是 JSON（{http}）") from exc
        code = data.get("code")
        if code not in (0, None) or resp.status_code != 200:
            api_code = code if code not in (0, None) else resp.status_code
            raise FeishuError(api_code, data.get("msg") or f"HTTP {resp.status_code}")
        return data

    async def _call(
        self, method: str, path: str, params: dict | None = None, json: dict | None = None
    ) -> dict:
        """Runs one authorized API call and returns its ``data`` payload."""
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            token = await self._get_token(client)
            resp = await client.request(
                method,
                f"{self._base_url}{path}",
                params=params,
                json=json,
                headers={"Authorization": f"Bearer {token}"},
            )
            return self._json(resp).get("data") or {}

    async def test(self) -> dict:
        """Verifies the credentials; returns the raw token response for display."""
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(
                f"{self._base_url}/open-apis/auth/v3/tenant_access_token/internal",
                json={"app_id": self._app_id, "app_secret": self._app_secret},
            )
            return self._json(resp)

    async def find_meeting(self, meeting_no: str) -> dict | None:
        """Looks up a meeting by its number via ``vc/v1/meetings/list_by_no``.

        Returns the raw meeting dict (``meeting_id``/``status``/times) or None.
        """
        data = await self._call(
            "GET",
            "/open-apis/vc/v1/meetings/list_by_no",
            params={"meeting_no": meeting_no, "page_size": 10},
        )
        meetings = _dig(data, ("meetings",), ("meeting_list",), ("data", "meetings"))
        if not isinstance(meetings, list):
            return None
        for meeting in meetings:
            if isinstance(meeting, dict) and str(meeting.get("meeting_no")) == str(meeting_no):
                return meeting
        return meetings[0] if meetings else None

    async def meeting_detail(self, meeting_id: str) -> dict:
        """Fetches one meeting's detail, including its 妙记 token if any."""
        data = await self._call("GET", f"/open-apis/vc/v1/meetings/{meeting_id}")
        return _dig(data, ("meeting",), ("data", "meeting")) or data or {}

    async def minutes_artifacts(self, minute_token: str) -> dict:
        """Fetches the AI artifacts (summary/todos/chapters/keywords) of a 妙记.

        Returns ``{}``-ish values until 妙记 finishes generating; callers treat
        "no summary and no todos" as not ready yet.
        """
        data = await self._call("GET", f"/open-apis/minutes/v1/minutes/{minute_token}/artifacts")
        return _dig(data, ("artifacts",), ("data", "artifacts")) or {}

    async def minutes_transcript(self, minute_token: str) -> str | None:
        """Downloads the 妙记 transcript text, or None if unavailable."""
        data = await self._call(
            "GET",
            f"/open-apis/minutes/v1/minutes/{minute_token}/transcript",
            params={"need_speaker": "true"},
        )
        text = _dig(data, ("transcript",), ("data", "transcript"))
        if isinstance(text, str) and text.strip():
            return text
        url = _dig(data, ("transcript_url",), ("url",), ("data", "transcript_url"))
        if isinstance(url, str) and url.startswith("http"):
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                resp = await client.get(url)
                if resp.status_code == 200 and resp.text.strip():
                    return resp.text
        return None

    @staticmethod
    def minute_token_of(detail: dict) -> str:
        """Reads the 妙记 token out of a meeting detail dict."""
        token = detail.get("minute_token")
        if isinstance(token, str) and token:
            return token
        tokens = detail.get("minute_token_list") or detail.get("minute_tokens")
        if isinstance(tokens, list):
            for item in tokens:
                if isinstance(item, str) and item:
                    return item
                if isinstance(item, dict):
                    value = item.get("minute_token") or item.get("token")
                    if isinstance(value, str) and value:
                        return value
        return ""

    @staticmethod
    def ended_at_of(detail: dict) -> datetime | None:
        """Reads the actual end time out of a meeting dict."""
        return _parse_time(
            _dig(detail, ("end_time",), ("end_time_stamp",), ("meeting", "end_time"))
        )

    @staticmethod
    def started_at_of(detail: dict) -> datetime | None:
        """Reads the actual start time out of a meeting dict."""
        return _parse_time(
            _dig(detail, ("start_time",), ("start_time_stamp",), ("meeting", "start_time"))
        )
