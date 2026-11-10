#!/usr/bin/env bash
# One-command setup for team-bot from a checkout of this repository.
#
#   ./scripts/install.sh
#
# Installs uv if missing, puts the `team-bot` command on your PATH, builds the
# web UI and checks which agent CLIs (harnesses) are available. Safe to rerun.
set -euo pipefail

cd "$(dirname "$0")/.."
say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*"; }

if ! command -v uv >/dev/null 2>&1; then
  say "安装 uv（Python 包管理器，https://docs.astral.sh/uv/）"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

if ! command -v node >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    say "安装 Node.js（brew install node）"
    brew install node
  else
    warn "没有找到 Node.js。请先安装 Node.js 20+：https://nodejs.org ，再重新运行本脚本。"
    exit 1
  fi
fi

say "安装 team-bot 命令"
uv tool install --editable . --force --quiet
uv tool update-shell >/dev/null 2>&1 || true

say "构建 Web 界面"
uv run --quiet python -c \
  'from team_bot.config import get_settings; from team_bot.webbuild import build; build(get_settings().web_dist)'

say "检查环境"
uv run --quiet team-bot doctor || true

cat <<'DONE'

安装完成。启动：

  team-bot start              # 本机打开 http://127.0.0.1:8765
  team-bot start --tailscale  # 手机也要访问时

第一个注册的账号是管理员。缺少的 Harness 可以在「系统设置」页一键安装。
（如果提示找不到 team-bot 命令，重开一个终端窗口即可。）
DONE
