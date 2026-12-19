# 松笺 DSH 会话 / Agent 进度接口

给以后的 APK、IPA 或其它外部客户端接入用。所有接口都在松笺服务端（`server.py` v2.5）上，数据按松笺账号隔离。

## 身份

登录走原有接口：

```
POST /auth/login
Content-Type: application/json

{ "user": "用户名或邮箱", "pass": "密码" }
→ { "ok": true, "user": "用户名", "token": "…", "profile": {…} }
```

之后每个请求带上：

```
X-Sync-Token: <token>
X-Sylva-Key: <服务台里的访问密钥>
```

`/dsh/*` 不接受未登录访问；自 v2.6 起所有接口还必须携带网关访问密钥（首页静态资源、`/version`、`/ping` 除外），否则返回 `403 {"code":"gateway_key_required"}`。令牌失效时返回 `401`。访问密钥在 Mac 服务台「访问密钥」卡片查看、复制或轮换。

## 数据模型

```jsonc
{
  "id": "session-xxxx",              // DSH 会话 id
  "title": "会话标题",
  "cwd": "/Users/me/project",
  "createdAt": 1797716000000,         // 毫秒
  "updatedAt": 1797716344354,
  "status": "idle | running | error",
  "progress": {                       // 仅运行时有意义
    "turn": 2,                        // 第几轮
    "step": 3,                        // 第几步
    "phase": "thinking | tool | approval",
    "tool": "pwsh",                   // phase=tool/approval 时
    "label": "命令或确认原因摘要",
    "since": 1797716344000            // 本阶段开始时间（毫秒）
  },
  "model": { "provider": "deepseek-official", "model": "deepseek-flash", "reasoningEffort": "low" },
  "msgs": [
    { "role": "user", "text": "…", "t": 1797716001234 },
    { "role": "ai",   "text": "…", "t": 1797716002234 }
  ]
}
```

消息只保留用户与助手的可见文本；工具调用、思考过程不进入 `msgs`，当前工具调用在 `progress` 里。

## 拉取会话

```
GET /dsh/sync            → { ok, rev, updated, sessions: [...] }
GET /dsh/sync?meta=1     → { ok, rev, updated, count, running }
```

- `rev` 在每次成功 ingest 后自增；客户端比较 `rev` 决定是否重新拉取。
- 一轮数据量可能较大（依赖会话数量），做进度轮询时用 `/dsh/agents` 更省。
- 运行中的会话建议 2 秒拉一次，全部空闲时 15 秒即可。

## 只拉 Agent 进度

```
GET /dsh/agents
→ {
  "ok": true, "rev": 12, "updated": 1797716344354,
  "agents": [
    { "id": "session-xxxx", "title": "…", "status": "running",
      "progress": { "turn": 2, "step": 3, "phase": "tool", "tool": "pwsh", "label": "…", "since": 1797716344000 },
      "updatedAt": 1797716344354 }
  ]
}
```

`agents` 里包含所有会话，客户端按 `status === "running"` 过滤即可。

## 写入（桥接用）

```
POST /dsh/ingest
X-Sync-Token: <token>
X-Sylva-Key: <访问密钥>
Content-Type: application/json

{ "sessions": [ <上面的数据模型，可只带变化的会话> ] }
→ { "ok": true, "rev": 13, "accepted": 1, "count": 31 }
```

- 服务端按 `id` 合并，保留 `updatedAt` 更新的一方，最多 500 个会话、每个 400 条消息、每条 20 万字符。
- 请求体上限 24 MB（同 `/sync`）。
- `sessions` 里的字段会做白名单清洗，未知字段丢弃。

## 给 APK / IPA 的建议

1. 登录拿令牌，存到系统安全存储。
2. 首屏用 `/dsh/sync` 拿全量，之后用 `/dsh/sync?meta=1` 判断 `rev`，变了再拉全量。
3. 有 `status === "running"` 时用 `/dsh/agents` 每 2 秒刷新进度，全部空闲后降频到 15 秒。
4. 以后要在手机上直接驱动 DSH，继续沿用同一账号令牌，在服务端增加动作型接口（发消息 / 批准 / 中断），输入输出模型与这里保持一致。
