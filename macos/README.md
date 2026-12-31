# Team Bot macOS 桌面客户端

原生 Swift + AppKit + WebKit 构建的 macOS 桌面应用（`Team Bot.app`），支持打包为**自带独立 Python 3.12 运行时、后端依赖与前端构建产物**的可分发 `.dmg` 安装包。接收者无需预先安装 Python、`uv` 或 Node.js，拖入 `/Applications` 双击即可运行。

## 功能特性

- **本机服务自动托管与无冲突复用**：默认连接 `http://127.0.0.1:8765`。若本机已有通过 `launchd` 或命令行启动的 `team-bot`，直接连接复用；若未运行，则自动拉起 App 内置的独立 `team-bot` 后端进程，并在退出 App（`⌘Q`）时优雅回收。
- **多服务器 0ms 秒切与跨服状态提醒**：
  - 窗口工具栏与顶部菜单栏支持添加、编辑（`⇧⌘E`）、移除及一键切换「本机服务」与任意远程/局域网团队服务器（支持 `⌘1` ~ `⌘9` 快捷键，启动即后台预连所有已保存服务器的 WebSocket）。
  - 切走服务器期间后台会话继续正常运行，且自动暂缓隐藏页的已读标记；工具栏跨服胶囊与下拉列表统一按 **`红底新消息数 > 绿色运行圆点 > 无状态隐藏`** 三态展示，点击一键直达对应服务器。
- **菜单栏三态角标与后台保活**：
  - 点击窗口左上角红色关闭按钮或按 `⌘W` 仅隐藏窗口到后台继续运行，点击顶部菜单栏图标或 Dock 图标随时呼出。
  - Dock 角标与顶部菜单栏图标右上角角标仅反映当前所选服务器状态（优先级：**红底白字未读消息数 > 右上角绿色运行圆点 > 正常无角标**），自动剔除尚在 `streaming` 生成中的占位回复。
- **可缩放三栏布局与纯图标导航栏**：
  - 左侧导航栏与中间会话列表栏均支持鼠标拖拽分隔线自由调整宽度（自动持久化记忆）。
  - 左侧导航栏支持向左拖到底、双击分隔线、点击分隔线折叠按钮或按 `⌘\` 收起为 `64px` 纯图标模式。
- **原生通知与文件交互**：
  - 自动桥接 Web `Notification` API 与实时 WebSocket 消息到 macOS 原生通知中心（`UNUserNotificationCenter`，包括非 HTTPS 局域网服务器），点击通知横幅自动切到对应服务器。
  - 支持局域网明文 HTTP 环境下的剪贴板复制桥接（`navigator.clipboard.writeText`）。
  - 原生文件选择上传（`NSOpenPanel`）与文件保存下载（`NSSavePanel` / `WKDownloadDelegate`，含 `blob:` 导出下载）。

## 目录结构

- `macos/Info.plist`：macOS App Bundle 元数据配置（最低支持 macOS 13.0，开启局域网 HTTP 访问支持）。
- `macos/generate_icon.swift`：使用 CoreGraphics 原生矢量绘制 `1024×1024` macOS 圆角超椭圆应用图标。
- `macos/Sources/Models.swift`：服务器列表配置模型与持久化存储（`UserDefaults`）。
- `macos/Sources/BackendSupervisor.swift`：本机 `127.0.0.1:8765` 服务健康探测、内置 Python 后端生命周期托管与登录 Shell `PATH` 环境发现。
- `macos/Sources/WebSessionController.swift`：多服务器 `WKWebView` 实例缓存、WebSocket 实时事件与未读状态同步、原生通知/剪贴板/上传下载桥接。
- `macos/Sources/ResizableLayoutScript.swift`：跨服通用的可拖拽分栏与左侧纯图标折叠导航栏注入脚本。
- `macos/Sources/AppDelegate.swift`：原生窗口、工具栏跨服状态胶囊、菜单栏三态图标绘制与快捷键菜单管理。
- `scripts/build_macos_dmg.sh`：自包含 Python 运行时封装、Mach-O 动态库与路径可移植性校验、Ad-hoc 签名及 `.dmg` 镜像打包脚本。

## 构建 `.app` 与 `.dmg` 安装包

在已安装 Xcode Command Line Tools 与 `uv` 的 macOS 开发机上执行：

```bash
# 构建 dist/Team Bot.app 与 dist/Team-Bot-<version>-<arch>.dmg
./scripts/build_macos_dmg.sh

# 构建并同时安装到本机 /Applications/Team Bot.app
./scripts/build_macos_dmg.sh --install
```

构建脚本会自动校验所有 Mach-O 动态库依赖、符号链接与文件内容，确保零宿主机 `/opt/homebrew`、`/usr/local` 或个人目录硬编码路径泄漏，并对所有原生二进制执行 macOS Ad-hoc 签名校验。

## 分发给其他 Mac 用户

将 `dist/Team-Bot-<version>-<arch>.dmg` 发送给其他 Mac 用户后：
1. 双击挂载 DMG，将 `Team Bot.app` 拖入 `Applications`。
2. 若通过浏览器或聊天软件下载触发 macOS Gatekeeper 隔离提示（“无法验证开发者”），可在「访达 → 应用程序」中右键点击 `Team Bot` 选择「打开」，或在终端执行一次：
   ```bash
   xattr -cr "/Applications/Team Bot.app"
   ```
