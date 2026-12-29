"""Server SSH public-key lookup, generation and host-auth probing for Git clones.

Only the public key and SHA256 fingerprint are ever returned to the API; private
keys stay on disk with mode 0600 and are never read into API responses.
"""

import asyncio
import base64
import hashlib
import re
import shutil
import socket
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

_DEFAULT_KEYS = ("id_ed25519", "id_ecdsa", "id_rsa")
"""Standard OpenSSH client key names checked in preference order."""

_SCP_HOST_RE = re.compile(r"^[A-Za-z0-9._-]+@(?P<host>[A-Za-z0-9.-]+):(?P<path>[^\s:][^\s]*)$")
_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

_TEST_TIMEOUT = 15
_keygen_lock = asyncio.Lock()

_FAILURE_MARKERS = (
    "permission denied",
    "could not resolve hostname",
    "name or service not known",
    "nodename nor servname",
    "connection refused",
    "connection timed out",
    "operation timed out",
    "no route to host",
    "host key verification failed",
    "connection closed by",
    "network is unreachable",
)
_SUCCESS_MARKERS = (
    "successfully authenticated",
    "welcome to gitlab",
    "authenticated via ssh",
    "does not provide shell access",
    "shell access is disabled",
    "you can use git",
)


@dataclass(frozen=True)
class SshKeyInfo:
    """Public metadata for the server's default SSH key (never includes the private key)."""

    exists: bool
    key_type: str | None = None
    public_key: str | None = None
    fingerprint: str | None = None


def ssh_dir(base: Path | None = None) -> Path:
    """The SSH directory on the server (``~/.ssh`` unless overridden for tests)."""
    return base if base is not None else Path.home() / ".ssh"


def _fingerprint(pub_line: str) -> tuple[str | None, str | None]:
    """Returns ``(key_type, 'SHA256:...')`` parsed from an OpenSSH ``.pub`` line."""
    parts = pub_line.split()
    if len(parts) < 2:
        return None, None
    key_type = parts[0]
    try:
        raw = base64.b64decode(parts[1], validate=True)
    except Exception:  # noqa: BLE001
        return key_type, None
    digest = base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii").rstrip("=")
    return key_type, f"SHA256:{digest}"


def read_ssh_key(base: Path | None = None) -> SshKeyInfo:
    """Returns the server's first available default SSH public key, if any."""
    root = ssh_dir(base)
    for name in _DEFAULT_KEYS:
        priv = root / name
        pub = root / f"{name}.pub"
        if not (priv.is_file() and pub.is_file()):
            continue
        try:
            text = pub.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        if not line:
            continue
        key_type, fp = _fingerprint(line)
        return SshKeyInfo(exists=True, key_type=key_type, public_key=line, fingerprint=fp)
    return SshKeyInfo(exists=False)


async def ensure_ssh_key(base: Path | None = None) -> SshKeyInfo:
    """Returns the default SSH public key, generating ``id_ed25519`` when missing.

    Never overwrites an existing default keypair.

    Raises:
        RuntimeError: ``ssh-keygen`` is unavailable or failed.
    """
    async with _keygen_lock:
        existing = read_ssh_key(base)
        if existing.exists:
            return existing
        keygen = shutil.which("ssh-keygen")
        if keygen is None:
            raise RuntimeError("服务器上没有安装 ssh-keygen（openssh-client）")
        root = ssh_dir(base)
        root.mkdir(parents=True, exist_ok=True)
        root.chmod(0o700)
        target = root / "id_ed25519"
        if target.exists():
            # Private key exists without a .pub companion; refuse to overwrite it.
            raise RuntimeError(f"{target} 已存在但缺少对应 .pub 文件，请在服务器检查 ~/.ssh")
        comment = f"team-bot@{socket.gethostname()}"
        proc = await asyncio.create_subprocess_exec(
            keygen,
            "-t",
            "ed25519",
            "-N",
            "",
            "-C",
            comment,
            "-f",
            str(target),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), 15)
        if proc.returncode != 0:
            detail = out.decode(errors="replace").strip()
            raise RuntimeError(detail or f"ssh-keygen 退出码 {proc.returncode}")
        target.chmod(0o600)
        pub = target.with_suffix(".pub")
        if pub.is_file():
            pub.chmod(0o644)
        return read_ssh_key(base)


def parse_ssh_host(raw: str) -> tuple[str, int | None]:
    """Extracts and validates a Git SSH hostname (and optional port).

    Accepts a bare hostname (``gitee.com``, ``git.example.com:2222``) or a full
    Git URL (``git@gitee.com:org/repo.git``, ``ssh://git@host:2222/org/repo``).

    Raises:
        ValueError: ``invalid_ssh_host``.
    """
    s = raw.strip()
    if not s or any(c.isspace() for c in s):
        raise ValueError("invalid_ssh_host")
    host: str | None = None
    port: int | None = None
    if "://" in s:
        parts = urlsplit(s)
        host = parts.hostname
        try:
            port = parts.port
        except ValueError as exc:
            raise ValueError("invalid_ssh_host") from exc
    elif (m := _SCP_HOST_RE.match(s)) and not m["path"].isdigit():
        host = m["host"]
    else:
        if "@" in s:
            _, s = s.rsplit("@", 1)
        if ":" in s:
            h, p = s.rsplit(":", 1)
            if not p.isdigit():
                raise ValueError("invalid_ssh_host")
            port = int(p)
            host = h
        else:
            host = s
    if not host or not _HOST_RE.match(host):
        raise ValueError("invalid_ssh_host")
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("invalid_ssh_host")
    return host.lower(), port


def _classify_ssh_output(code: int, output: str) -> tuple[bool, str]:
    clean = _ANSI_RE.sub("", output)
    lines = [ln.strip() for ln in clean.splitlines() if ln.strip()]
    # Drop the benign first-connect host-key warning when another line has the result.
    meaningful = [ln for ln in lines if not ln.startswith("Warning: Permanently added ")]
    summary = "\n".join((meaningful or lines)[-3:])[:500]
    lower = summary.lower()
    if any(m in lower for m in _FAILURE_MARKERS):
        return False, summary or "SSH 鉴权失败"
    if code == 0 or any(m in lower for m in _SUCCESS_MARKERS):
        return True, summary or "SSH 连接认证成功"
    return False, summary or f"ssh 退出码 {code}"


async def test_ssh_host(raw_host: str) -> tuple[bool, str, str]:
    """Probes ``ssh -T git@<host>`` to verify the server's key is accepted.

    Returns:
        ``(ok, normalized_host, message)``.

    Raises:
        ValueError: ``raw_host`` is not a valid hostname or Git URL.
    """
    host, port = parse_ssh_host(raw_host)
    display_host = f"{host}:{port}" if port else host
    ssh = shutil.which("ssh")
    if ssh is None:
        return False, display_host, "服务器上没有安装 ssh 客户端"
    argv = [
        ssh,
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "ConnectTimeout=10",
        "-T",
    ]
    if port is not None:
        argv += ["-p", str(port)]
    argv += ["--", f"git@{host}"]
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), _TEST_TIMEOUT)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return False, display_host, f"连接 {display_host} 超时（{_TEST_TIMEOUT} 秒）"
    ok, msg = _classify_ssh_output(proc.returncode or 0, out.decode(errors="replace"))
    return ok, display_host, msg
