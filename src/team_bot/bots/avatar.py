"""Bot avatars: AI generation via an images API, with an identicon fallback."""

import base64
import hashlib
from pathlib import Path

import httpx

_PALETTE = ["#4f46e5", "#0891b2", "#059669", "#d97706", "#db2777", "#7c3aed", "#2563eb", "#dc2626"]
MAX_UPLOAD = 2 * 1024 * 1024
IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}


def identicon_svg(seed: str) -> bytes:
    """Renders a symmetric 5x5 identicon for ``seed`` as SVG."""
    digest = hashlib.sha256(seed.encode()).digest()
    color = _PALETTE[digest[0] % len(_PALETTE)]
    cells = []
    for row in range(5):
        for col in range(3):
            if digest[1 + row * 3 + col] % 2:
                for c in {col, 4 - col}:
                    cells.append(
                        f'<rect x="{10 + c * 16}" y="{10 + row * 16}" width="16" height="16"/>'
                    )
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        f'<rect width="100" height="100" rx="20" fill="#f1f5f9"/>'
        f'<g fill="{color}">{"".join(cells)}</g></svg>'
    )
    return svg.encode()


def sniff_ext(data: bytes) -> str | None:
    """Returns a file extension from image magic bytes, or ``None``."""
    if data.startswith(b"\x89PNG"):
        return "png"
    if data.startswith(b"\xff\xd8"):
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:3] == b"GIF":
        return "gif"
    return None


def avatar_prompt(name: str, description: str) -> str:
    """Builds the image prompt for a bot."""
    return (
        "A friendly, minimal flat-style avatar icon for a team assistant bot, "
        "centered character on a soft solid background, no text. "
        f"Bot name: {name}. Role: {description[:300]}"
    )


async def generate_image(base_url: str, api_key: str, model: str | None, prompt: str) -> bytes:
    """Generates an image with an OpenAI-compatible ``/images/generations`` API.

    Args:
        base_url: API base, e.g. ``https://api.example.com/v1``.
        api_key: Bearer key.
        model: Image model name.
        prompt: Text prompt.

    Returns:
        Raw image bytes.

    Raises:
        RuntimeError: The API failed or returned no usable image.
    """
    body: dict = {"prompt": prompt, "n": 1}
    if model:
        body["model"] = model
    url = base_url.rstrip("/") + "/images/generations"
    async with httpx.AsyncClient(timeout=120) as client:
        try:
            resp = await client.post(url, json=body, headers={"Authorization": f"Bearer {api_key}"})
        except httpx.TimeoutException as exc:
            raise RuntimeError(f"请求 {url} 超时") from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"连不上 {url}：{exc}") from exc
        if resp.status_code >= 400:
            detail = resp.text.strip()[:200]
            raise RuntimeError(
                f"{url} 返回 HTTP {resp.status_code}" + (f"：{detail}" if detail else "")
            )
        try:
            data = (resp.json().get("data") or [{}])[0]
        except (ValueError, AttributeError) as exc:
            raise RuntimeError(
                f"{url} 返回的不是 images 接口的 JSON（HTTP {resp.status_code}）"
            ) from exc
        if data.get("b64_json"):
            return base64.b64decode(data["b64_json"])
        if data.get("url"):
            try:
                img = await client.get(data["url"])
                img.raise_for_status()
            except httpx.HTTPError as exc:
                raise RuntimeError(f"下载生成的图片失败：{exc}") from exc
            return img.content
    raise RuntimeError("接口没有返回图片（data 里既没有 b64_json 也没有 url）")


def save_avatar(home: Path, bot_id: int, data: bytes, ext: str) -> str:
    """Writes avatar bytes under ``home/avatars`` and returns the filename."""
    folder = home / "avatars"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob(f"bot-{bot_id}.*"):
        old.unlink()
    name = f"bot-{bot_id}.{ext}"
    (folder / name).write_bytes(data)
    return name
