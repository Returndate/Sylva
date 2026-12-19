# 安全机制与自部署

松笺默认按“外网只能经过隧道或反向代理进来”的方式收紧。所有保护都在 `server.py` 内实现，不依赖第三方库。

## 一、访问密钥（网关密钥）

- 首次启动自动生成 `access.json`（权限 600），内容为 `{"key": "…"}`；控制台「访问密钥」卡片可查看、复制、重新生成。
- 除首页静态文件、`/version`、`/ping` 外，所有接口都必须带：
  - 请求头 `X-Sylva-Key: <密钥>`，或
  - 查询参数 `?k=<密钥>`（仅用于无法设置请求头的图片 / 文件下载）。
- Web 端把密钥保存在本机 `settings.sync.key`，所有发往松笺服务端的请求自动附带；登录页和设置页都有「访问密钥」输入框。
- 控制台「复制网址」会复制 `https://xxx.trycloudflare.com/#k=<密钥>`。网页打开时读取 `#k=`、保存到本机，并从地址栏移除，不会随 HTTP 请求发给服务器。
- 密钥错误：返回 `403 {"code":"gateway_key_required"}`；同一 IP 10 分钟内错 8 次封锁 15 分钟。
- 轮换：控制台点「重新生成」，新密钥立刻生效，旧设备需要重新打开带密钥的链接或手填。
- DSH 桥接脚本用 `--key`（或 `SYLVA_KEY`、`~/.sylva-bridge.json` 的 `key`）携带。

> 这是“网络门禁”，不是账号身份。账号仍然使用登录令牌 `X-Sync-Token`，两者同时校验。

## 二、抗滥用 / 抗 DDoS（应用层）

| 机制 | 默认值 | 位置 |
|---|---|---|
| 每 IP 令牌桶（静态 / API / 登录 / 上传 / 注册分桶） | 900/300、300/120、30/12、30/8、8/4（每分钟/突发） | `RATE_BUCKETS`，`config.json` 可改前先看代码 |
| 同时连接数上限 | 80（`max_concurrent`） | `BoundedSemaphore`，超限返回 503 |
| 连接读写超时 | 25 秒 | `H.timeout`，防慢速连接 |
| 登录失败 IP 锁定 | 10 次 / 10 分钟 | 原有 `FAILS` |
| 账号维度退避 | 连续 6 次失败后 30 秒起、最高 15 分钟 | `ACCT_FAILS` |
| 注册限速 | 每 IP 每分钟 8 次、突发 4 次 | `reg` 桶 |
| 请求体上限 | 24 MB（同步）；单文件 200 MB | `MAX_SYNC` / `MAX_UP` |
| 请求行上限 | 4096 字节 | 各 `do_*` 入口 |
| CORS | 默认不发跨域头，仅 `allowed_origins` 白名单 | `cors()` |
| 日志脱敏 | 不记录查询串（避免 token / k 进日志） | `log_request()` |

这些能挡住扫描器、暴力登录、单机刷接口、慢速连接和小体积应用层洪泛。**大流量 DDoS 必须在上游处理**：优先使用 Cloudflare Tunnel（cloudflared 已内置）或 Cloudflare 代理 + 限速规则 / Bot 防护；不要把 8123 直接暴露到公网。

## 三、传输安全

- 外网访问一律走 HTTPS：cloudflared 隧道，或自建 Caddy / nginx 反向代理并配置证书。
- `force_https: true`：非本机请求要求 `X-Forwarded-Proto: https`，否则返回 403。
- 通过 HTTPS 访问时自动加 `Strict-Transport-Security`。
- 响应带 `X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy`、`Permissions-Policy`、`Cross-Origin-Opener-Policy`，HTML 页面带 CSP（限制脚本只来自自身或内联，挡住外部注入脚本）。
- 默认只监听 `127.0.0.1`，由隧道/反向代理接入；局域网直连需要在 `config.json` 写 `"host":"0.0.0.0"`（不推荐）。
- 反向代理请正确设置 `CF-Connecting-IP` / `X-Real-IP`，服务端只信任来自回环地址的这些头（`trust_proxy_ip`）。

## 四、数据静止加密

这些文件落盘时自动加密为 `SYLVAC1` 封装（SHAKE256 密钥流 + HMAC-SHA256 认证，先加密后认证）：

- 每个账号的 `chats.json`、`chats.bak.json`、`profile.json`（含 DeepSeek API Key / 头像）、`dsh.json`（DSH 会话镜像）
- `users.json`（密码哈希、邮箱）、`mail.json`（SMTP 授权码）、`.sessions.json`（登录令牌）
- 上传文件与表情图片（在 `/files/…` 下载时透明解密）
- 旧版本遗留的明文文件在启动时自动迁移为密文

主密钥：

- 默认生成 `secret.key`（权限 600），与数据在同一目录。
- 可用环境变量 `SYLVA_SECRET` 注入更强的外部密钥；更换密钥后旧密文无法读取，更换前先备份。
- 这层保护针对“备份 / 同步盘 / 文件被拷走”的泄露场景。能登录同一系统用户并读到 `secret.key` 的攻击者仍可解密；建议同时开启 FileVault / 磁盘加密，并限制 `~/Library/Application Support/DeepSeekServer` 的访问权限。

`access.json` 是网络访问密钥，保持明文（服务台需要展示与轮换）；`.sync_token` 是旧的兼容口令，保持 600 权限。

## 五、账号与密码

- 密码 PBKDF2-SHA256 120000 轮，随机盐；Cookie 不参与认证，令牌走 `X-Sync-Token` 头（不受 CSRF 影响）。
- 登录令牌 30 天过期，过期后 `who()` 直接判定无效。
- 服务台 `/admin/*` 只接受回环地址；控制台只绑定 `127.0.0.1:8899`。

## 六、自部署清单

1. 服务器装 Python 3.9+，把 `server.py`、`sylva.html`（旧名 `index.html` 也可）、`logo.png` 放到同一目录。
2. 复制 `config.example.json` 为 `config.json`，按需修改端口、`host`、`allowed_origins`、`force_https`。
3. 启动 `python3 server.py`，记下自动生成的 `access.json` 里的密钥。
4. 前面挂 HTTPS：Caddy / nginx 反向代理，或 `cloudflared tunnel --url http://127.0.0.1:8123`。
5. 把带 `#k=<密钥>` 的地址发给使用者；他们打开后注册 / 登录。
6. 设置 `SYLVA_SECRET`（可选）、开启磁盘加密、定期备份 `secret.key` 与数据目录（没有密钥备份无法恢复）。
7. 运行 DSH 桥接时带上同一个账号令牌和访问密钥。
8. 公网部署再加一层 Cloudflare / WAF 限速；不要把 `config.json` 设成 `host: 0.0.0.0` 且无 TLS 直接暴露。

## 七、能力边界

- 没有 TLS 终止、验证码、IP 信誉库和大流量清洗，这些交给 Cloudflare / 反向代理。
- 单文件前端的内联脚本需要 CSP 允许 `'unsafe-inline'`，因此重点靠输入转义与同源限制；页面不加载外部脚本。
- API Key 会随账号同步到服务器（这是原项目需求），服务器落盘加密、传输走 HTTPS；不提供端到端零知识存储。
- 管理员接口只能本机调用，但没有把“服务器物理控制者”列为防御对象。
