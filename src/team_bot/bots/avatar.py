"""Bot avatars: AI generation via an images API, with an identicon fallback."""

import base64
import hashlib
import io
from pathlib import Path

import httpx
from PIL import Image, ImageChops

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
        "A friendly, minimal flat-style avatar for a team assistant bot. "
        "Close-up head-and-shoulders portrait: the character fills about 80% of the "
        "square frame, edge to edge, little empty space, soft solid background, no text. "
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


AVATAR_SIZE = 512
"""Side length of generated avatars after trimming, in pixels."""


def fit_subject(data: bytes, margin: float = 0.1) -> bytes:
    """Crops a generated image to its subject so it fills the avatar.

    Image models often draw a small figure in the middle of a large empty
    canvas, which looks tiny once shrunk to an avatar. The background colour
    is taken from the corners; the crop is a square around everything that
    differs from it, plus ``margin`` on each side.

    Args:
        data: Encoded image bytes.
        margin: Padding around the subject, as a fraction of its size.

    Returns:
        A ``AVATAR_SIZE`` square PNG, or ``data`` unchanged if it cannot be decoded.
    """
    try:
        img = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:  # noqa: BLE001 - keep the original on any decoding problem
        return data
    w, h = img.size
    corners = [img.getpixel(xy) for xy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    bg = tuple(sorted(c[i] for c in corners)[1] for i in range(3))
    diff = ImageChops.difference(img, Image.new("RGB", img.size, bg)).convert("L")
    box = diff.point(lambda v: 255 if v > 28 else 0).getbbox()
    if box is None:
        box = (0, 0, w, h)
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    side = max(box[2] - box[0], box[3] - box[1]) * (1 + 2 * margin)
    side = max(min(side, max(w, h)), min(w, h) * 0.25)
    left, top = round(cx - side / 2), round(cy - side / 2)
    canvas = Image.new("RGB", (round(side), round(side)), bg)
    canvas.paste(img, (-left, -top))
    out = io.BytesIO()
    canvas.resize((AVATAR_SIZE, AVATAR_SIZE), Image.Resampling.LANCZOS).save(
        out, "PNG", optimize=True
    )
    return out.getvalue()


def pending_path(home: Path, bot_id: int) -> Path:
    """Where a generated avatar waits until the user accepts it."""
    return home / "avatars" / "pending" / f"bot-{bot_id}"


def save_avatar(home: Path, bot_id: int, data: bytes, ext: str) -> str:
    """Writes avatar bytes under ``home/avatars`` and returns the filename."""
    folder = home / "avatars"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob(f"bot-{bot_id}.*"):
        old.unlink()
    name = f"bot-{bot_id}.{ext}"
    (folder / name).write_bytes(data)
    return name
