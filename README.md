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

## Development

```sh
uv run pytest && uv run ruff check . && uv run ruff format --check .
pnpm -C web test
```

Code follows the Google style guides (Python docstrings enforced by ruff's `pydocstyle`).

## License

Apache-2.0
