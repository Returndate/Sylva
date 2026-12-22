#!/bin/bash
# 一次性：给 App 执行权限、去掉隔离标记、准备数据目录
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
APP="$HERE/DeepSeek Server.app"
SUP="$HOME/Library/Application Support/DeepSeekServer"

echo "==> 1/3 检查 python3"
if ! command -v python3 >/dev/null 2>&1; then
  echo "    缺少 python3，请先运行： xcode-select --install"
  read -p "按回车退出"
  exit 1
fi
python3 -V

echo "==> 2/3 给 App 和 cloudflared 授权"
chmod +x "$APP/Contents/MacOS/DeepSeekServer"
[ -f "$APP/Contents/Resources/cloudflared" ] && chmod +x "$APP/Contents/Resources/cloudflared"
xattr -cr "$APP" 2>/dev/null || true
xattr -d com.apple.quarantine "$APP/Contents/Resources/cloudflared" 2>/dev/null || true
mkdir -p "$SUP"

echo "==> 3/3 生成图标（可选）"
ICONSET=/tmp/dsicon.iconset
rm -rf "$ICONSET"; mkdir -p "$ICONSET"
if [ -f "$APP/Contents/Resources/logo.png" ] && command -v sips >/dev/null 2>&1; then
  for s in 16 32 64 128 256 512; do
    sips -z $s $s "$APP/Contents/Resources/logo.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null 2>&1 || true
    d=$((s*2)); sips -z $d $d "$APP/Contents/Resources/logo.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null 2>&1 || true
  done
  if command -v iconutil >/dev/null 2>&1; then
    iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns" 2>/dev/null && \
    { /usr/libexec/PlistBuddy -c "Add :CFBundleIconFile string AppIcon" "$APP/Contents/Info.plist" 2>/dev/null || \
      /usr/libexec/PlistBuddy -c "Set :CFBundleIconFile AppIcon" "$APP/Contents/Info.plist" 2>/dev/null; } || true
  fi
fi
touch "$APP"

echo
echo "完成。正在打开 App…"
open "$APP"
