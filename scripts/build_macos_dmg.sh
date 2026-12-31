#!/usr/bin/env bash
# Builds a self-contained macOS "Team Bot.app" bundle and redistributable .dmg
# installer (bundling a relocatable Python 3.12 runtime, team-bot backend, and
# pre-built web UI so recipients on Apple Silicon Macs can double-click to run
# without installing Python, uv, or Node.js).
#
# Usage:
#   ./scripts/build_macos_dmg.sh
#   ./scripts/build_macos_dmg.sh --install   # also copies Team Bot.app to /Applications
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT_DIR="$(pwd)"
INSTALL_TO_APPLICATIONS=false
if [[ "${1:-}" == "--install" ]]; then
  INSTALL_TO_APPLICATIONS=true
fi

say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*"; }

if [[ "$(uname -s)" != "Darwin" ]]; then
  warn "此脚本仅支持在 macOS 上构建。"
  exit 1
fi

ARCH="$(uname -m)"
TARGET_TRIPLE="${ARCH}-apple-macos13.0"

if ! command -v uv >/dev/null 2>&1; then
  export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"
fi
if ! command -v uv >/dev/null 2>&1; then
  warn "未找到 uv，请先运行 ./scripts/install.sh 或安装 uv。"
  exit 1
fi

VERSION="$(python3 -c '
import re
from pathlib import Path
text = Path("pyproject.toml").read_text(encoding="utf-8")
m = re.search(r"^version\s*=\s*\"([^\"]+)\"", text, re.M)
print(m.group(1) if m else "0.1.0")
')"

BUILD_ROOT="$ROOT_DIR/macos/build"
DIST_DIR="$ROOT_DIR/dist"
APP_NAME="Team Bot.app"
APP_DIR="$DIST_DIR/$APP_NAME"
DMG_STAGE="$BUILD_ROOT/dmg-stage"
DMG_NAME="Team-Bot-${VERSION}-${ARCH}.dmg"
DMG_PATH="$DIST_DIR/$DMG_NAME"

rm -rf "$BUILD_ROOT" "$APP_DIR" "$DMG_PATH"
mkdir -p "$BUILD_ROOT" "$DIST_DIR"

say "1/7 确保前端 Web 界面已构建 (web/dist)"
uv run python -c 'from team_bot.config import get_settings; from team_bot.webbuild import ensure_built; ensure_built(get_settings().web_dist)'

say "2/7 生成高清 macOS 应用图标 (AppIcon.icns)"
ICONSET_DIR="$BUILD_ROOT/AppIcon.iconset"
SRC_ICON="$BUILD_ROOT/AppIcon-1024.png"
mkdir -p "$ICONSET_DIR"
swift "$ROOT_DIR/macos/generate_icon.swift" "$SRC_ICON"
for size in 16 32 128 256 512; do
  sips -z "$size" "$size" "$SRC_ICON" --out "$ICONSET_DIR/icon_${size}x${size}.png" >/dev/null
  double=$((size * 2))
  sips -z "$double" "$double" "$SRC_ICON" --out "$ICONSET_DIR/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET_DIR" -o "$BUILD_ROOT/AppIcon.icns"

say "3/7 编译原生 Swift + WebKit 客户端 ($TARGET_TRIPLE)"
mkdir -p "$APP_DIR/Contents/MacOS" "$APP_DIR/Contents/Resources"
swiftc -O -parse-as-library \
  -target "$TARGET_TRIPLE" \
  "$ROOT_DIR"/macos/Sources/*.swift \
  -framework Cocoa \
  -framework WebKit \
  -framework UserNotifications \
  -o "$APP_DIR/Contents/MacOS/TeamBot"

sed "s/<string>0.1.0<\/string>/<string>${VERSION}<\/string>/g" \
  "$ROOT_DIR/macos/Info.plist" > "$APP_DIR/Contents/Info.plist"
cp "$BUILD_ROOT/AppIcon.icns" "$APP_DIR/Contents/Resources/AppIcon.icns"

say "4/7 嵌入独立可重定位 Python 3.12 运行时与 team-bot 后端"
uv python install 3.12 >/dev/null
RAW_MANAGED_PY="$(uv python find --no-project --system --managed-python 3.12)"
MANAGED_PY_BIN="$(python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$RAW_MANAGED_PY")"
MANAGED_PY_ROOT="$(cd "$(dirname "$MANAGED_PY_BIN")/.." && pwd)"

BUNDLED_PY="$APP_DIR/Contents/Resources/python"
ditto "$MANAGED_PY_ROOT" "$BUNDLED_PY"
chmod -R u+w "$BUNDLED_PY"
rm -f "$BUNDLED_PY/lib/python3.12/EXTERNALLY-MANAGED"

# Install team-bot wheel (non-editable) + all runtime dependencies into bundled site-packages
uv pip install --python "$BUNDLED_PY/bin/python3" --link-mode=copy --reinstall-package team-bot "$ROOT_DIR"

# Fix libpython install_name ID so zero build-host paths remain in Mach-O headers
if [[ -f "$BUNDLED_PY/lib/libpython3.12.dylib" ]]; then
  install_name_tool -id "@rpath/libpython3.12.dylib" "$BUNDLED_PY/lib/libpython3.12.dylib"
fi

# Trim unused stdlib/static-archive bloat & remove build-machine metadata paths
rm -rf \
  "$BUNDLED_PY/include" \
  "$BUNDLED_PY/share" \
  "$BUNDLED_PY"/lib/libtcl* \
  "$BUNDLED_PY"/lib/libtk* \
  "$BUNDLED_PY"/lib/tcl* \
  "$BUNDLED_PY"/lib/tk* \
  "$BUNDLED_PY"/lib/itcl* \
  "$BUNDLED_PY"/lib/thread* \
  "$BUNDLED_PY"/lib/pkgconfig \
  "$BUNDLED_PY"/lib/python3.12/config-*-darwin \
  "$BUNDLED_PY"/lib/python3.12/lib-dynload/_tkinter* \
  "$BUNDLED_PY/lib/python3.12/test" \
  "$BUNDLED_PY/lib/python3.12/idlelib" \
  "$BUNDLED_PY/lib/python3.12/tkinter" \
  "$BUNDLED_PY/lib/python3.12/turtledemo" \
  "$BUNDLED_PY/lib/python3.12/ensurepip" \
  "$BUNDLED_PY"/bin/pip* \
  "$BUNDLED_PY"/bin/idle* \
  "$BUNDLED_PY"/bin/2to3* \
  "$BUNDLED_PY"/bin/pydoc* \
  "$BUNDLED_PY"/bin/python*-config

find "$BUNDLED_PY/lib/python3.12/site-packages" -name "direct_url.json" -delete
find "$BUNDLED_PY" -name "__pycache__" -prune -exec rm -rf {} +

# Normalize any absolute shebangs (including space-safe /bin/sh polyglot wrappers)
# and sanitize sysconfig build-host paths so zero personal paths remain
python3 - "$BUNDLED_PY" "$MANAGED_PY_ROOT" "$HOME" <<'PY'
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
managed_root = sys.argv[2]
home_str = sys.argv[3]

POLYGLOT_HEADER = (
    b"#!/bin/sh\n"
    b"'''exec' \"$(dirname \"$0\")/python3\" \"$0\" \"$@\"\n"
    b"' '''\n"
)

bin_dir = root / "bin"
for p in bin_dir.iterdir():
    if p.is_symlink() or not p.is_file():
        continue
    data = p.read_bytes()
    if not data.startswith(b"#!"):
        continue
    lines = data.splitlines(keepends=True)
    if b"python" in lines[0]:
        lines[0] = b"#!/usr/bin/env python3\n"
        p.write_bytes(b"".join(lines))
    elif lines[0].strip() == b"#!/bin/sh" and len(lines) >= 3 and b"'''exec'" in lines[1]:
        p.write_bytes(POLYGLOT_HEADER + b"".join(lines[3:]))

for cfg in (root / "lib" / "python3.12").glob("_sysconfigdata_*.py"):
    txt = cfg.read_text(encoding="utf-8", errors="replace")
    txt = txt.replace(managed_root, "/install")
    txt = re.sub(re.escape(home_str) + r"[^\s\"']*", "/install", txt)
    cfg.write_text(txt, encoding="utf-8")
PY

"$BUNDLED_PY/bin/python3" -m compileall -q -f -s "$BUNDLED_PY/lib/python3.12" "$BUNDLED_PY/lib/python3.12" >/dev/null || true

# Copy pre-built frontend assets
ditto "$ROOT_DIR/web/dist" "$APP_DIR/Contents/Resources/web_dist"

say "5/7 校验动态库可移植性（确保无宿主机 /opt/homebrew 或个人目录依赖）"
python3 - "$APP_DIR" "$HOME" <<'PY'
import os
import subprocess
import sys
from pathlib import Path

app_dir = Path(sys.argv[1])
home_str = sys.argv[2]
errors = []

py_root = app_dir / "Contents" / "Resources" / "python"
if (py_root / "pyvenv.cfg").exists():
    errors.append("Bundled python is a virtualenv instead of a standalone runtime")
py_bin = py_root / "bin" / "python3.12"
if not py_bin.is_file() or py_bin.is_symlink():
    errors.append(f"Expected real standalone interpreter binary at {py_bin}")

for p in app_dir.rglob("*"):
    if p.is_symlink():
        target = os.readlink(p)
        if target.startswith("/"):
            errors.append(f"non-portable absolute symlink: {p} -> {target}")
        continue
    if not p.is_file():
        continue
    if p.suffix in {".dylib", ".so"} or p.parent.name in {"MacOS", "bin"}:
        out = subprocess.run(["otool", "-L", str(p)], capture_output=True, text=True)
        if out.returncode != 0:
            continue
        for line in out.stdout.splitlines():
            if not line.startswith("\t"):
                continue
            dep = line.strip().split(" (", 1)[0]
            if dep.startswith(("/opt/homebrew", "/usr/local", home_str)):
                errors.append(f"non-portable dylib link in {p} -> {dep}")

home_bytes = home_str.encode("utf-8")
for p in app_dir.rglob("*"):
    if p.is_symlink() or not p.is_file():
        continue
    if home_bytes in p.read_bytes():
        errors.append(f"build-host home path leaked in {p}")

if errors:
    for err in errors:
        print(f"ERROR: {err}", file=sys.stderr)
    sys.exit(1)
PY

say "6/7 对所有原生二进制与 App Bundle 进行 macOS Ad-hoc 签名"
xattr -cr "$APP_DIR" || true
find "$APP_DIR/Contents/Resources" -type f \( -name "*.dylib" -o -name "*.so" \) -print0 | \
  xargs -0 -n 1 codesign --force --sign - >/dev/null 2>&1
codesign --force --sign - "$BUNDLED_PY/bin/python3.12" >/dev/null 2>&1
codesign --force --sign - "$APP_DIR/Contents/MacOS/TeamBot"
codesign --force --sign - "$APP_DIR"
codesign --verify --strict "$APP_DIR"

say "7/7 打包可分发磁盘镜像 ($DMG_PATH)"
mkdir -p "$DMG_STAGE"
ditto "$APP_DIR" "$DMG_STAGE/$APP_NAME"
ln -s /Applications "$DMG_STAGE/Applications"
cat > "$DMG_STAGE/安装说明.txt" <<'TXT'
Team Bot macOS 桌面客户端安装说明
================================

1. 将「Team Bot.app」拖入右侧「Applications」文件夹。
2. 在「应用程序」中双击打开「Team Bot」：
   - 默认连接本机服务（127.0.0.1:8765）；若本机尚未运行服务，App 会使用内置的独立环境自动启动后台（无需手动安装 Python 或 Node.js）。
   - 如需连接团队共享服务器，在窗口右上角服务器下拉框（或顶部菜单栏图标）点击「添加服务器…」输入地址即可一键秒切。
3. 若通过飞书/浏览器下载后首次打开提示「无法验证开发者」，可在终端执行一次：
   xattr -cr "/Applications/Team Bot.app"
   或在「访达 → 应用程序」中右键点击「Team Bot」选择「打开」。
TXT

hdiutil create \
  -volname "Team Bot" \
  -srcfolder "$DMG_STAGE" \
  -ov \
  -format UDZO \
  "$DMG_PATH" >/dev/null

rm -rf "$BUILD_ROOT"

if [[ "$INSTALL_TO_APPLICATIONS" == "true" ]]; then
  say "安装到 /Applications/$APP_NAME"
  rm -rf "/Applications/$APP_NAME"
  ditto "$APP_DIR" "/Applications/$APP_NAME"
fi

APP_SIZE="$(du -sh "$APP_DIR" | awk '{print $1}')"
DMG_SIZE="$(du -sh "$DMG_PATH" | awk '{print $1}')"

cat <<DONE

构建成功！
  App 路径: $APP_DIR ($APP_SIZE)
  DMG 路径: $DMG_PATH ($DMG_SIZE)
DONE
