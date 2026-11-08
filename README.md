# team-bot

Human-like bots that join your team's daily work: chat with them one-on-one or in project
group chats, and let them work directly in your repos using the agent CLIs you already have
(`claude`, `codex`, and ACP-compatible agents).

> Status: early development. See [docs/design.md](docs/design.md) for the v1 design.

## Quick start (development)

Requirements: [uv](https://docs.astral.sh/uv/), Node 24+, pnpm.

```sh
uv sync                      # backend dependencies
pnpm -C web install          # frontend dependencies
pnpm -C web build            # build the UI served by the backend
uv run team-bot start        # http://127.0.0.1:8765
```

Frontend hot reload: run `uv run team-bot start` and `pnpm -C web dev` (http://127.0.0.1:5173,
proxies `/api` to the backend).

## Configuration

Settings are read from environment variables (or `.env`) with the `TEAM_BOT_` prefix:

| Variable | Default | Meaning |
|---|---|---|
| `TEAM_BOT_HOME` | `~/.team-bot` | Local state directory |
| `TEAM_BOT_DATABASE_URL` | SQLite in `TEAM_BOT_HOME` | SQLAlchemy URL; use Postgres for cloud deployments |
| `TEAM_BOT_HOST` / `TEAM_BOT_PORT` | `127.0.0.1` / `8765` | Server bind address |
| `TEAM_BOT_PUBLIC_URL` | `http://HOST:PORT` | External URL used in emailed links; `https://` enables secure cookies |
| `TEAM_BOT_SECRET_KEY` | generated into `TEAM_BOT_HOME/secret.key` | JWT signing key |
| `TEAM_BOT_SMTP_HOST` / `_PORT` / `_USER` / `_PASSWORD` / `_FROM` | unset / `587` | Instance SMTP; when unset, emails are printed to the server console |
| `TEAM_BOT_SMTP_STARTTLS` / `TEAM_BOT_SMTP_SSL` | `true` / `false` | SMTP transport security |
| `TEAM_BOT_ENCRYPTION_KEY` | generated into `TEAM_BOT_HOME/keyfile` | 32-byte urlsafe-base64 key encrypting API keys, env vars and SMTP passwords |
| `TEAM_BOT_PROJECTS_ROOT` | `~/.team-bot/projects` (under `TEAM_BOT_HOME`) | Where quick-created projects live |
| `TEAM_BOT_WEB_DIST` | `web/dist` | Built frontend served at `/` |
| `TEAM_BOT_IMAGE_API_BASE` / `_KEY` / `_MODEL` | unset | OpenAI-compatible images API for AI avatars; the admin settings page overrides these |
| `TEAM_BOT_LOGIN_RATE_LIMIT` | `10` | Failed logins allowed per email + IP every 15 minutes (0 disables) |
| `TEAM_BOT_FAKE_HARNESS` | `false` | Registers a scripted `fake` agent, for UI work without real CLIs |

Never commit API keys. Put them in `.env` (gitignored) or set them on the admin settings page.

### Accounts

The first account registered becomes the admin and needs no email verification. Later
accounts must verify their email. Without SMTP, the verification link is printed to the
server console, or an admin can approve the account under **用户管理** (user management) or with `team-bot verify-user EMAIL`.

### Notifications and installing the app

The UI is an installable PWA. Click the bell next to your name to get browser notifications
for approval requests, bot drafts and `@` mentions in group chats. Web Push needs HTTPS (or
`localhost`); the VAPID key is generated into `TEAM_BOT_HOME/vapid.pem` on first start.

### Reaching a local server from your phone

Both options below are only for a server running on your own computer; a cloud
deployment already has its own address and needs neither.

**Tailscale (recommended)** — a fixed `https://<computer>.<tailnet>.ts.net` address that
only your own devices can reach:

```sh
uv run team-bot start --tailscale
```

Install [Tailscale](https://tailscale.com/download) on the computer and the phone and log
in to the same account (on macOS `brew install --cask tailscale-app`). The first time,
team-bot prints a link to enable Tailscale Serve for your tailnet; open it once and the
address starts working. Open it on the phone and "Add to Home Screen" to install the PWA
with push notifications. The serve configuration is removed when team-bot stops. The
computer itself can keep using `http://127.0.0.1:<port>`. If another program on the
computer already listens on port 443 (Rancher Desktop or Docker's ingress, for example),
the address moves to `https://<computer>.<tailnet>.ts.net:8443`; team-bot prints it.

**Cloudflare quick tunnel** — a public URL, without installing anything on the phone:

```sh
uv run team-bot start --tunnel
```

starts a [Cloudflare quick tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/)
and prints a public `https://….trycloudflare.com` URL (used for emailed links unless
`TEAM_BOT_PUBLIC_URL` is set). Install `cloudflared` first, e.g. `brew install cloudflared`.
The URL changes on every start.

## Docker

```sh
cp .env.example .env          # set POSTGRES_PASSWORD, keys, SMTP …
docker compose up -d --build  # http://localhost:8765
```

The image bundles the web UI, Postgres support and the `claude` and `codex` CLIs (skip them
with `--build-arg AGENT_CLIS=""`). Bots inside the container can only reach repos under the
`/projects` volume; log the CLIs in with `docker compose exec app claude` / `codex login`, or
pass `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` through `.env`. To let bots work on your own
machine's checkouts, run team-bot directly on the host instead.

## Development

```sh
uv run pytest && uv run ruff check . && uv run ruff format --check .
pnpm -C web test
```

Code follows the Google style guides (Python docstrings enforced by ruff's `pydocstyle`).

## License

Apache-2.0
