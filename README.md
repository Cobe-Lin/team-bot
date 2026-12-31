# team-bot

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.12%2B-3776AB.svg)](pyproject.toml)
[![Node.js](https://img.shields.io/badge/node-20%2B-339933.svg)](web/package.json)

English | [简体中文](README.zh-CN.md)

Human-like AI teammates that join your team's daily work: chat with them 1-on-1 or in project group chats, and let them work directly inside your repositories using the agent CLIs you already have (`claude`, `codex`, and ACP-compatible agents).

![Project group chat with multiple bots and tool run trace](docs/screenshots/chat.png)

| Bot market across multiple agent CLIs | Shared project memory |
| :---: | :---: |
| ![Bot market](docs/screenshots/bots.png) | ![Project memory](docs/screenshots/memory.png) |

## Features

- **True multi-human, multi-AI collaboration** — Chat 1-on-1 or in group chats bound to projects and repositories. Teammates and multiple specialized bots share the same conversation context: whenever a task needs another person's input or decision, they jump straight into the group chat and interact with the bots together — no more working in single-player silos.
- **Automatic context lookup in group chats** — Bots automatically pull in the context they need across the group thread (teammates' messages, other bots' replies, bound repos, and project memory), with optional per-bot `git worktree` isolation, expandable thinking and tool-call traces, quoting, search, recall, compaction, and shareable links.
- **Per-bot & project-level tooling** — Bind repositories, encrypted user/project environment variables (single or grouped), skills and Claude Code plugins, and natural-language scheduled tasks to each bot. Includes built-in **Skill Assistant** and **Bot Creator** bots, plus imports from local agent folders, GitHub, npm, skills.sh, or uploads.
- **Multi-harness, multi-model & multi-account — with seamless handoff** — Configure 10 agent CLIs, model/effort presets, and multiple shared harness accounts under one UI (with one-click CLI install). Switch a bot's harness mid-chat and its conversation context is handed over automatically.
- **Project & personal long-term memory** — Shared project memories for group chats and private per-user memories for DMs. Bots can save key facts via MCP, a background extractor distills and merges entries automatically, and everything stays editable in the UI.
- **Intelligent UI, report visualization & meetings** — Bots render interactive charts, tables, and rich UI blocks directly in replies via `openui-lang` ([OpenUI](https://github.com/thesysdev/openui)); paste Feishu meeting or 妙记 links to auto-fetch minutes and transcripts in the built-in Calendar.
- **Pure web app — local-first, mobile PWA via Tailscale** — Runs straight on your personal computer (or a cloud server) with no native client to install; expose it safely via `--tailscale` and add it to your phone's home screen to use it like a native app with Web Push alerts.
- **Safety approvals, encrypted secrets & audit log** — High-risk commands pause for an in-chat approval card with customizable project/bot danger rules and a full audit trail; credentials are encrypted at rest and redacted from logs.

## Supported Harnesses

| Harness | CLI / Protocol | Harness | CLI / Protocol |
|---|---|---|---|
| **Claude Code** | `claude` (SDK) | **OpenCode** | `opencode acp` |
| **Codex** | `codex` (App Server) | **Kimi Code** | `kimi acp` |
| **Gemini CLI** | `gemini --experimental-acp` | **DeepSeek Harness** | `dsh acp` |
| **Antigravity** | `agy acp` | **CodeBuddy Code** | `codebuddy --acp` |
| **Qwen Code** | `qwen --acp` | **ZCode** | `zcode-acp-server` |

At least one harness is needed. Admins can install any missing CLI from **系统设置 → Harness** (or directly in the bot editor): click **安装** to run its `npm install -g …` with live logs, then finish its one-time sign-in step (such as running `claude` once or setting `DEEPSEEK_API_KEY`). If npm cannot write its global directory, the UI explains how to fix it.

## Quick Start

Requirements: **macOS or Linux**, **Node.js 20+** (the installer adds it via Homebrew on macOS when missing). Everything else is installed automatically.

```sh
git clone https://github.com/Cobe-Lin/team-bot.git && cd team-bot
./scripts/install.sh         # installs uv if needed, the `team-bot` command, and builds the UI
team-bot start               # http://127.0.0.1:8765 — the first registered account becomes admin
```

- `team-bot start` automatically rebuilds the web UI whenever it is missing or older than its sources (pass `--no-build` to skip), so after `git pull` you can simply start it again.
- `team-bot doctor` checks Python, Node.js, the UI build, and every harness, showing how to fix anything missing.

## Mobile Access & PWA

The UI is an installable PWA. Click the bell icon next to your name to enable browser notifications for approval requests, bot drafts, and `@` mentions in group chats. Web Push requires HTTPS (or `localhost`); the VAPID key is generated into `TEAM_BOT_HOME/vapid.pem` on first start.

When running locally on your own computer (cloud deployments already have their own address), two built-in options expose the server to your phone:

**Tailscale (recommended)** — fixed `https://<computer>.<tailnet>.ts.net` address reachable only from your own devices:

```sh
uv run team-bot start --tailscale
```

Install [Tailscale](https://tailscale.com/download) on both computer and phone and sign in to the same account (on macOS: `brew install --cask tailscale-app`). On first run, team-bot prints a one-time link to enable Tailscale Serve; open it once, then open the URL on your phone and **Add to Home Screen** for the PWA with push notifications. The serve config is cleaned up automatically when team-bot stops, while the computer can keep using `http://127.0.0.1:<port>`. If port 443 is already in use locally (e.g. Rancher Desktop or Docker ingress), team-bot falls back to `:8443` and prints the address.

**Cloudflare Quick Tunnel** — public URL without installing anything on your phone:

```sh
uv run team-bot start --tunnel
```

Starts a [Cloudflare Quick Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/) and prints a temporary `https://….trycloudflare.com` URL (also used for emailed links unless `TEAM_BOT_PUBLIC_URL` is set). Requires `cloudflared` (`brew install cloudflared`); the URL changes on each restart.

## macOS Desktop App

On macOS 13+, you can also package `team-bot` into a native Swift + WebKit desktop app (`Team Bot.app`) and a self-contained `.dmg` installer bundling a relocatable Python 3.12 runtime, backend dependencies, and pre-built web UI — recipients can drag it to `/Applications` and launch without installing Python, `uv`, or Node.js:

```sh
./scripts/build_macos_dmg.sh            # builds dist/Team Bot.app and dist/Team-Bot-<version>-<arch>.dmg
./scripts/build_macos_dmg.sh --install  # also installs Team Bot.app into /Applications
```

Highlights (details in [macos/README.md](macos/README.md)):

- **Zero-conflict local backend supervision** — Connects to an existing local `127.0.0.1:8765` instance if running, or automatically spawns and manages the bundled backend.
- **Instant multi-server switching** — Switch between your local instance and shared LAN/cloud team servers in `0ms` (`⌘1`–`⌘9`) with live background WebSocket sessions and cross-server unread/running pills.
- **Menu bar resident & LAN notifications** — Closing the window (`⌘W`) keeps sessions alive in the background with a 3-state menu bar badge (red unread count, green running dot, or idle), Dock unread badge, native `UNUserNotificationCenter` banners (even over plain HTTP LAN servers), and resizable 3-pane splitters with an icon-only sidebar mode (`⌘\`).

## Docker

```sh
cp .env.example .env          # set POSTGRES_PASSWORD, keys, SMTP, etc.
docker compose up -d --build  # http://localhost:8765
```

The image bundles the web UI, Postgres support, and the `claude` and `codex` CLIs (skip them with `--build-arg AGENT_CLIS=""`). Bots inside the container can only access repos under the `/projects` volume; authenticate CLIs via `docker compose exec app claude` / `codex login`, or pass `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` in `.env`. To let bots work directly on your machine's local checkouts, run `team-bot` on the host instead.

## Configuration & Accounts

Settings are read from environment variables (or `.env`) with the `TEAM_BOT_` prefix. Never commit API keys — place them in `.env` (gitignored) or configure them on the admin settings page.

<details>
<summary>All environment variables</summary>

| Variable | Default | Description |
|---|---|---|
| `TEAM_BOT_HOME` | `~/.team-bot` | Local state directory (DB, keys, uploads, logs) |
| `TEAM_BOT_DATABASE_URL` | SQLite in `TEAM_BOT_HOME` | SQLAlchemy URL; use Postgres for cloud deployments |
| `TEAM_BOT_HOST` / `TEAM_BOT_PORT` | `127.0.0.1` / `8765` | Server bind host and port |
| `TEAM_BOT_PUBLIC_URL` | `http://HOST:PORT` | External base URL for emailed links; `https://` enables secure cookies |
| `TEAM_BOT_SECRET_KEY` | generated into `TEAM_BOT_HOME/secret.key` | JWT signing key |
| `TEAM_BOT_ENCRYPTION_KEY` | generated into `TEAM_BOT_HOME/keyfile` | 32-byte urlsafe-base64 key encrypting API keys, env vars, and SMTP passwords |
| `TEAM_BOT_SMTP_HOST` / `_PORT` / `_USER` / `_PASSWORD` / `_FROM` | unset / `587` | Instance SMTP; when unset, emails print to the server console |
| `TEAM_BOT_SMTP_STARTTLS` / `TEAM_BOT_SMTP_SSL` | `true` / `false` | SMTP transport security |
| `TEAM_BOT_PROJECTS_ROOT` | `~/.team-bot/projects` | Default root directory for quick-created projects |
| `TEAM_BOT_WEB_DIST` | `web/dist` | Built frontend directory served at `/` |
| `TEAM_BOT_IMAGE_API_BASE` / `_KEY` / `_MODEL` | unset | OpenAI-compatible images API for AI avatars (overridden by admin settings) |
| `TEAM_BOT_LOGIN_RATE_LIMIT` | `10` | Failed logins allowed per email + IP every 15 minutes (`0` disables) |
| `TEAM_BOT_MAX_TURNS` | `8` | Max concurrent bot turns across the server (`0` disables) |
| `TEAM_BOT_FAKE_HARNESS` | `false` | Registers a scripted `fake` agent for UI work without real CLIs |

</details>

**Accounts & email verification:** The first registered account becomes the admin without email verification. Subsequent accounts verify by email; without SMTP, the verification link prints to the server console, or an admin can approve users under **用户管理** or run `team-bot verify-user EMAIL`.

## Development

```sh
# Install dependencies & run with hot reload
uv sync && pnpm -C web install
uv run team-bot start        # backend on :8765
pnpm -C web dev              # frontend on :5173 (proxies /api to backend)

# Lint, format & tests
uv run pytest && uv run ruff check . && uv run ruff format --check .
pnpm -C web lint && pnpm -C web test
```

- **Tech stack:** FastAPI + SQLAlchemy / Alembic (SQLite or PostgreSQL) + APScheduler + MCP Proxy on the backend; React 19 + TypeScript + Vite + Tailwind CSS + WebSocket on the frontend.
- **Conventions:** Code follows the Google style guides (Python docstrings enforced by ruff's `pydocstyle`). See [docs/design.md](docs/design.md) for architecture notes.
- **Charts (OpenUI):** Fenced `openui-lang` blocks render via [OpenUI](https://github.com/thesysdev/openui). After upgrading `@openuidev/*`, regenerate the syntax prompt with `node web/scripts/gen-openui-prompt.mjs`.

## License

Apache-2.0
