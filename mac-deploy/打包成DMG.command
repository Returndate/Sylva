#!/bin/bash
# 在本机把 App 打成 dmg（DMG 只能在 macOS 上用 hdiutil 生成）
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
APP="$HERE/DeepSeek Server.app"
OUT="${HOME}/Desktop/DeepSeek Server.dmg"
STAGE=$(mktemp -d)

echo "==> 准备内容"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"

echo "==> 生成 dmg"
rm -f "$OUT"
hdiutil create -volname "DeepSeek Server" -srcfolder "$STAGE" -ov -format UDZO "$OUT" >/dev/null
rm -rf "$STAGE"

echo "==> 完成：$OUT"
open -R "$OUT"
