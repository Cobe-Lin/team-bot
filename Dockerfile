# syntax=docker/dockerfile:1

# ---- Frontend -------------------------------------------------------------
FROM node:24-slim AS web
WORKDIR /src/web
RUN corepack enable
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
RUN pnpm build

# ---- Server ---------------------------------------------------------------
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv

# git for project repos; Node so agent CLIs (claude, codex) can be installed.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates curl nodejs npm \
    && rm -rf /var/lib/apt/lists/*

# Agent CLIs are optional; build with --build-arg AGENT_CLIS="" to skip them.
ARG AGENT_CLIS="@anthropic-ai/claude-code @openai/codex"
RUN if [ -n "$AGENT_CLIS" ]; then npm install -g $AGENT_CLIS && npm cache clean --force; fi

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --extra postgres --no-install-project
COPY src/ src/
RUN uv sync --frozen --no-dev --extra postgres
COPY --from=web /src/web/dist /app/web/dist

RUN useradd --create-home --uid 1000 teambot \
    && mkdir -p /data /projects && chown teambot:teambot /data /projects
USER teambot

ENV PATH="/app/.venv/bin:$PATH" \
    TEAM_BOT_HOME=/data \
    TEAM_BOT_PROJECTS_ROOT=/projects \
    TEAM_BOT_WEB_DIST=/app/web/dist \
    TEAM_BOT_HOST=0.0.0.0 \
    TEAM_BOT_PORT=8765
VOLUME ["/data", "/projects"]
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD curl -fsS http://127.0.0.1:8765/api/health || exit 1
CMD ["team-bot", "start"]
