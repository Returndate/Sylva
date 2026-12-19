# DSH 桥接（dsh-bridge.js）

把 DeepSeek Harness（DSH）的聊天会话和 Agent 运行状态同步进松笺服务器，松笺前端以只读会话的形式展示，不需要改 DSH。

## 它做什么

- 扫描 `~/.dsh/sessions/<项目>/session-*/session.v*.jsonl.zstd`（也兼容未压缩的 `.jsonl`）。
- 解析 DSH v4 会话事件：用户消息、助手文本、标题、模型、轮次/步骤、工具调用、等待确认、结束状态。
- 把每个会话说成松笺的只读镜像，推送到 `POST /dsh/ingest`。
- 每 2 秒检查一次会话文件；只解析有变化的文件，其余走缓存。
- 运行中的 Agent 会带上进度（第几轮、第几步、正在调用的工具），松笺客户端轮询 `/dsh/sync` 即可实时显示。

## 用法

需要 Node 22.15+ 或 24（内置 `zlib.zstdDecompressSync`）。如果系统没有 Node，可以用 DSH 自带的 Electron 运行时：

```bash
# macOS / Linux（应用路径以实际安装为准）
ELECTRON_RUN_AS_NODE=1 "/Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness" \
  dsh-bridge.js --server http://127.0.0.1:8123 --key <访问密钥> --token <松笺账号令牌>
```

```powershell
# Windows
$env:ELECTRON_RUN_AS_NODE = '1'
& $env:DSH_NODE_EXECUTABLE dsh-bridge.js --server http://127.0.0.1:8123 --token <松笺账号令牌>
```

也可以把地址和令牌写进 `~/.sylva-bridge.json`：

```json
{ "server": "http://127.0.0.1:8123", "key": "服务台里的访问密钥", "token": "登录松笺后得到的令牌" }
```

参数：

| 参数 | 说明 |
|---|---|
| `--server` | 松笺服务地址，如 `http://127.0.0.1:8123` |
| `--token` | 松笺账号令牌（`login` 返回的 `token`） |
| `--key` | 访问密钥（服务台的「访问密钥」，也可用 `SYLVA_KEY`） |
| `--root` | DSH 会话根目录，默认 `~/.dsh/sessions` |
| `--interval` | 轮询毫秒数，默认 2000 |
| `--once` | 只跑一轮 |
| `--dry-run` | 只解析并打印摘要，不推送、不写正式缓存 |

环境变量：`SYLVA_URL`、`SYLVA_TOKEN`、`SYLVA_KEY`、`DSH_SESSIONS`。服务端启用访问密钥时必须提供 `--key`。

## 注意

- 桥接脚本跑在 **DSH 所在的那台机器** 上，因为要读它的会话目录；松笺服务端可以在同机，也可以在别的机器。
- 服务端按账号隔离，令牌属于哪个账号，会话就写进哪个账号的 `dsh.json`。
- 会话删除不会回传：DSH 删除文件后，服务端保留上一次的镜像。
- 会话是中转镜像，不参与松笺原有的 `/sync` 合并，也不会被松笺客户端重新上传。
- 日志里不会打印令牌；缓存文件 `~/.sylva-bridge-cache.json` 仅含解析后的会话。
