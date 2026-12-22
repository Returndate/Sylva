#!/bin/bash
# DeepSeek 本地服务：双击即可启动（macOS）
cd "$(dirname "$0")" || exit 1

PY=""
for c in python3 /usr/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  echo "没找到 python3。请先装一次命令行工具：在终端运行  xcode-select --install  装完再双击本文件。"
  echo
  read -n 1 -s -r -p "按任意键关闭…"
  exit 1
fi

IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "127.0.0.1")

echo "======================================"
echo " DeepSeek 本地服务"
echo " 本机打开： http://127.0.0.1:8123/"
echo " 手机/其他设备： http://$IP:8123/"
echo
echo " 同步口令（首次启动自动生成）："
cat .sync_token 2>/dev/null || echo "（启动后生成，见 terminal 输出或 .sync_token 文件）"
echo "======================================"
echo " 关掉这个窗口服务就停了；想后台常驻见 说明.txt"
echo

"$PY" server.py
