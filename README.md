# 松笺 Sylva

自建的 DeepSeek 网页客户端：单文件前端 + Python 标准库服务端 + Mac 一键服务 App（内置 cloudflared）。界面采用 **iOS 18 + Apple.com 风格**（系统侧栏、分组设置、大标题、单一 CTA 蓝），账号数据完全隔离，会话/表情/头像/API Key 跟随账号跨设备同步。

- 前端：`sylva.html`（单文件；旧名 `index.html` 仍作为兼容兜底）
- 服务端：`server.py`（VER 2.5，纯 Python 标准库）
- DSH 桥接：`dsh-bridge/dsh-bridge.js`
- 接口说明：`docs/DSH-AGENT-API.md`
- 更新记录：`CHANGELOG.md`

## 快速启动

```bash
python3 server.py
```

首次启动会在同目录生成 `access.json`（访问密钥）和 `secret.key`（数据加密主密钥），权限均为 600。浏览器打开 `http://127.0.0.1:8123/`，在登录页展开「服务器地址」填访问密钥（或直接打开 `http://127.0.0.1:8123/#k=<访问密钥>`），再注册 / 登录账号即可。Mac 一键服务 App、cloudflared 隧道、服务台更新等沿用原部署包。

## 缓存与内存

Mac 服务台「缓存与内存」卡片实时显示服务端 RSS、线程数、活跃连接、运行缓存、临时文件、回收站和日志大小，并提供释放内存、清理缓存记录、清理临时文件、清空回收站、清空日志、一键清理。内存超过软上限（默认 512 MB）自动清缓存，超过硬上限（默认 1024 MB）退出并由控制台自动拉起；两个上限都能在卡片里改，填 0 关闭。清理不会动聊天记录、表情、附件、账号或密钥。

## 安全与自部署

- **访问密钥**：除首页静态资源、`/version`、`/ping` 外，所有接口必须带 `X-Sylva-Key`；前端自动附带，DSH 桥接用 `--key`。Mac 服务台可查看、复制带 `#k=` 的链接、一键轮换。
- **应用层防护**：按 IP 分桶限速、并发连接上限、慢连接超时、错误密钥封锁、登录失败退避、注册限速、CORS 白名单、CSP / HSTS 等安全头。
- **数据加密**：聊天记录、API Key、DSH 镜像、账号库、SMTP 授权码、登录令牌与上传文件落盘加密（`SYLVAC1`）。
- **自部署配置**：复制 `config.example.json` 为 `config.json`，可设 `host`、`port`、`allowed_origins`、`force_https`、`max_concurrent` 等；默认只监听 `127.0.0.1`。
- **大流量 DDoS** 交给 Cloudflare Tunnel / 反向代理，详见 [docs/SECURITY.md](docs/SECURITY.md)。

## v2.5 新增

### 时间只做背景，不抢话
模型仍然知道当前时间，但只在用户问起时回答；不再每次回复带「现在是几点」，也不会因为深夜主动劝睡。自动「该睡了」提醒已移除。

### DSH 会话镜像与 Agent 进度
在 DSH 所在机器运行桥接脚本：

```bash
ELECTRON_RUN_AS_NODE=1 "/Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness" \
  dsh-bridge/dsh-bridge.js --server http://127.0.0.1:8123 --token <松笺账号令牌>
```

登录松笺后，DSH 会话自动出现在原有的「未分组」会话列表里，点开即可阅读；运行中的 Agent 会在对话末尾显示当前轮次、步骤和工具。没有新按钮、新面板，原有界面结构保持不变。详细说明见 `dsh-bridge/README.md`。

服务端接口：
- `GET /dsh/sync`
- `GET /dsh/agents`
- `POST /dsh/ingest`

### 视口边缘模糊
消息文字滚到可视区域边缘时按距离逐渐模糊变淡，完全离开后恢复；不改变布局。

## 数据与安全

- 账号隔离：每个账号的数据存放在 `users_data/<账号>/`，令牌由登录接口下发。
- 本地缓存：登录时清空本机，退出时清空并回到登录页；DSH 镜像只存在内存里，登录后重新拉取。
- 仓库不包含任何账号数据、API Key、SMTP 口令、`cloudflared` 二进制或 `.sync_token`。
- 服务台 `/admin/*` 只允许本机回环地址访问。

## 原项目约定（保留）

- 用户名 + 邮箱 + 密码（+验证码）注册；用户名是身份，邮箱可用于登录。
- 两个表情入口：上传收藏、上传表情组。
- 合并同步（`/sync`）与 rev 自增；删除用墓碑压制。
- 更新走 Mac 服务台「更新」框，支持 `server.py` / `sylva.html` / `index.html` / `dashboard.html` / `console.py` / `logo.png` 单文件替换；GitHub 链接握手失败会自动尝试 jsDelivr / 反代镜像。
