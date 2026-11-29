# team-bot

[English](README.md) | 简体中文

像真人同事一样加入团队日常协作的 AI Bot：支持单聊和项目群聊，并直接调用你本机或服务器上已有的 Agent CLI（`claude`、`codex` 以及各类 ACP 兼容 Agent）在代码仓库中干活。

> 当前状态：早期开发阶段。v1 设计文档见 [docs/design.md](docs/design.md)。

![项目群聊多 Bot 协作与工具调用轨迹](docs/screenshots/chat.png)

| 多 Agent CLI 的 Bot 市场 | 项目级共享长期记忆 |
| :---: | :---: |
| ![Bot 市场](docs/screenshots/bots.png) | ![项目记忆](docs/screenshots/memory.png) |

## 快速开始

环境要求：macOS 或 Linux，Node.js 20+（缺失时安装脚本会通过 Homebrew 自动安装），其余依赖均自动装好。

```sh
git clone <this repo> team-bot && cd team-bot
./scripts/install.sh         # 按需安装 uv、配置 `team-bot` 命令并构建前端界面
team-bot start               # 启动在 http://127.0.0.1:8765；首个注册账号自动成为管理员
```

只要前端构建产物不存在或源码有更新，`team-bot start` 会自动重新构建 Web 界面（传入 `--no-build` 可跳过），所以 `git pull` 之后直接重新启动即可。运行 `team-bot doctor` 可以检查 Python、Node.js、前端构建以及所有 Harness 的就绪状态，并给出缺失项的修复提示。

### 安装 Harness（Agent CLI）

Bot 基于服务器上安装的 Agent CLI（称为 Harness）运行，支持 Claude Code、Codex、Gemini CLI、Antigravity（`agy`）、Qwen Code、OpenCode、Kimi Code、DeepSeek Harness（`dsh`）、CodeBuddy Code 和 ZCode，至少安装其中一个即可。

管理员可以在 **系统设置 → Harness** 页面一键安装缺失的 CLI：点击「安装」后，team-bot 会在服务端执行对应的 `npm install -g …` 并实时展示日志，安装完成后提示剩余的登录步骤（例如运行一次 `claude` 登录，或配置 `DEEPSEEK_API_KEY`）。在 Bot 编辑页选中尚未安装的 Harness 时，也会直接提供安装按钮。如果 npm 无法写入全局目录，页面会给出具体修复指引。

### 本地开发

```sh
uv sync && pnpm -C web install
uv run team-bot start        # 后端监听 :8765
pnpm -C web dev              # 前端热更新监听 :5173，自动将 /api 代理到后端
```

## 配置项

所有配置通过带 `TEAM_BOT_` 前缀的环境变量（或 `.env` 文件）读取：

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `TEAM_BOT_HOME` | `~/.team-bot` | 本地数据与状态目录 |
| `TEAM_BOT_DATABASE_URL` | `TEAM_BOT_HOME` 下的 SQLite | SQLAlchemy 数据库连接串；云端部署建议使用 Postgres |
| `TEAM_BOT_HOST` / `TEAM_BOT_PORT` | `127.0.0.1` / `8765` | 服务端监听地址与端口 |
| `TEAM_BOT_PUBLIC_URL` | `http://HOST:PORT` | 邮件链接使用的外部访问地址；以 `https://` 开头时启用安全 Cookie |
| `TEAM_BOT_SECRET_KEY` | 自动生成至 `TEAM_BOT_HOME/secret.key` | JWT 签名密钥 |
| `TEAM_BOT_SMTP_HOST` / `_PORT` / `_USER` / `_PASSWORD` / `_FROM` | 未设置 / `587` | 实例 SMTP 配置；未配置时邮件内容直接打印到服务端控制台 |
| `TEAM_BOT_SMTP_STARTTLS` / `TEAM_BOT_SMTP_SSL` | `true` / `false` | SMTP 传输加密方式 |
| `TEAM_BOT_ENCRYPTION_KEY` | 自动生成至 `TEAM_BOT_HOME/keyfile` | 32 字节 urlsafe-base64 密钥，用于加密 API Key、环境变量和 SMTP 密码 |
| `TEAM_BOT_PROJECTS_ROOT` | `~/.team-bot/projects`（位于 `TEAM_BOT_HOME` 下） | 快速创建项目的默认根目录 |
| `TEAM_BOT_WEB_DIST` | `web/dist` | 挂载在 `/` 的前端构建目录 |
| `TEAM_BOT_IMAGE_API_BASE` / `_KEY` / `_MODEL` | 未设置 | 生成 AI 头像的 OpenAI 兼容图像 API；管理员设置页中的配置优先级更高 |
| `TEAM_BOT_LOGIN_RATE_LIMIT` | `10` | 同一邮箱 + IP 每 15 分钟允许的登录失败次数（设为 `0` 关闭限流） |
| `TEAM_BOT_FAKE_HARNESS` | `false` | 注册脚本化的 `fake` Agent，便于在无真实 CLI 时做界面联调 |

切勿将 API Key 提交到代码仓库，请放在 `.env`（已加入 `.gitignore`）或在管理员设置页中配置。

### 账号与验证

首个注册的账号自动成为管理员，无需邮箱验证。后续注册的账号需要验证邮箱；如果未配置 SMTP，验证链接会打印在服务端控制台，管理员也可以在 **用户管理** 页面手动通过，或执行 `team-bot verify-user EMAIL` 完成验证。

### 通知与安装为 App（PWA）

Web 界面支持作为 PWA 安装到桌面或手机主屏幕。点击侧边栏用户名旁的小铃铛即可开启浏览器推送，在收到审批请求、Bot 草稿确认或群聊 `@` 提及时提醒。Web Push 需要 HTTPS（或 `localhost`）环境，首次启动时会自动在 `TEAM_BOT_HOME/vapid.pem` 生成 VAPID 密钥。

### 用手机访问本机服务

以下两种方式仅用于服务跑在自己电脑上的场景；云端部署本身已有固定访问地址，无需额外配置。

**Tailscale（推荐）**—— 提供固定的 `https://<computer>.<tailnet>.ts.net` 地址，仅限你自己的设备访问：

```sh
uv run team-bot start --tailscale
```

在电脑和手机上安装 [Tailscale](https://tailscale.com/download) 并登录同一账号（macOS 可执行 `brew install --cask tailscale-app`）。首次运行时，team-bot 会打印启用 Tailscale Serve 的授权链接，在浏览器打开一次后即可生效。在手机浏览器打开该地址并选择「添加到主屏幕」，即可安装带推送通知的 PWA；停止 team-bot 时会自动清理 Serve 配置，本机仍可继续使用 `http://127.0.0.1:<port>`。如果本机 443 端口已被其他程序占用（如 Rancher Desktop 或 Docker ingress），地址会自动切换至 `https://<computer>.<tailnet>.ts.net:8443` 并在启动时打印。

**Cloudflare Quick Tunnel**—— 无需在手机安装任何客户端，直接获得公网临时地址：

```sh
uv run team-bot start --tunnel
```

启动 [Cloudflare Quick Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/) 并打印公网 `https://….trycloudflare.com` 链接（未设置 `TEAM_BOT_PUBLIC_URL` 时，邮件链接也会使用该地址）。需提前安装 `cloudflared`（如 `brew install cloudflared`）。每次重启后域名会变化。

## Docker 部署

```sh
cp .env.example .env          # 填写 POSTGRES_PASSWORD、密钥、SMTP 等配置
docker compose up -d --build  # 访问 http://localhost:8765
```

镜像内置 Web 界面、Postgres 支持以及 `claude`、`codex` CLI（传入 `--build-arg AGENT_CLIS=""` 可跳过 CLI 安装）。容器内的 Bot 只能访问挂载在 `/projects` 卷下的仓库；可通过 `docker compose exec app claude` / `codex login` 登录 CLI，或在 `.env` 中传入 `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`。如果希望 Bot 直接操作你宿主机上的代码目录，建议直接在宿主机运行 team-bot。

## 开发与测试

```sh
uv run pytest && uv run ruff check . && uv run ruff format --check .
pnpm -C web test
```

代码遵循 Google 风格规范（Python docstring 由 ruff 的 `pydocstyle` 检查）。

Bot 支持直接回复可视化图表：回复中的 `openui-lang` 代码块会通过 [OpenUI](https://github.com/thesysdev/openui) 渲染。升级 `@openuidev/*` 后，运行 `node web/scripts/gen-openui-prompt.mjs` 重新生成提供给 Bot 的语法说明。

## 开源协议

Apache-2.0
