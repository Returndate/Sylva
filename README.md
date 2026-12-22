# 松笺 Sylva

自建的 DeepSeek 网页客户端：单文件前端 + Python 标准库服务端 + Mac 一键服务 App（可选 cloudflared 外网隧道）。界面是原来的 DeepSeek 风格；账号数据按账号隔离，会话、表情、头像和 API Key 随账号跨设备同步。

这是**可以自己部署的完整项目**：不需要数据库、不需要第三方 Python 包，只用系统自带的 Python 3。

## 目录

- `server.py` —— 服务端（HTTP / 账号 / 同步 / 文件 / 安全 / 运维接口）
- `sylva.html` —— 前端单文件（页面、登录、聊天、设置、表情）
- `logo.png` —— 图标
- `sylva-h/` —— Mac 服务台、Mac App 启动器和部署脚本
- `dsh-bridge/` —— 把 DSH 会话和 Agent 进度同步进来的桥接脚本（可选）
- `docs/SECURITY.md` —— 安全机制说明
- `docs/DSH-AGENT-API.md` —— DSH 接口说明
- `config.example.json` —— 配置示例
- `dist/sylva-3.1-full.zip` —— 一键下载的完整部署包（推荐给普通使用者）
- `CHANGELOG.md` —— 更新记录

## 方式一：直接跑（macOS / Linux / Windows，最简单）

需要 Python 3.9 或更新版本，只用标准库。

```bash
# 解压 sylva-3.1-full.zip，或 git clone 后进入目录
cd sylva-3.1
python3 server.py
```

首次启动会在同目录生成：

- `access.json` —— 访问密钥（服务器门禁）
- `secret.key` —— 数据加密主密钥（**务必备份，丢了旧数据解不开**）

查看访问密钥：

```bash
cat access.json
```

浏览器打开：

```
http://127.0.0.1:8123/
```

在登录页展开「服务器地址（留空用当前地址）」，把访问密钥填到「访问密钥」框里，然后注册账号并登录。也可以直接打开带密钥的地址（网页会自动保存密钥）：

```
http://127.0.0.1:8123/#k=<把 access.json 里的 key 原样贴在这里>
```

默认只监听 `127.0.0.1`（只允许本机）。要让同一 Wi-Fi 下的手机/电脑访问，在目录里新建 `config.json`（可复制 `config.example.json`）并写：

```json
{ "host": "0.0.0.0", "port": 8123 }
```

再启动服务，手机打开 `http://<这台电脑的局域网IP>:8123/#k=<访问密钥>`。

Windows 上把 `python3` 换成 `python` 或 `py -3`，其余相同。

## 方式二：Mac 服务台 App（推荐 Mac 用户）

`sylva-h/` 里是现成的 Mac 控制台：

- `sylva-h.app` —— 双击启动的 App（不含 cloudflared 可执行文件；需要外网时自行补上）
- `首次安装.command` —— 授权、去隔离标记、生成图标并打开 App
- `启动服务.command` —— 不开 App、直接前台启动服务和网页
- `打包成DMG.command` —— 把 App 打成 DMG
- 详细的 Mac 部署说明见 `sylva-h/README.md`

快速步骤：

```bash
cd sylva-h
bash 首次安装.command
```

然后浏览器会打开服务台 `http://127.0.0.1:8899`。打开 App 会自动启动后端服务；在「访问密钥」卡片点「复制网址」，把带 `#k=` 的链接发到手机，手机打开就是登录页。

Mac 控制台默认让服务监听局域网的 `0.0.0.0:8123`（这样服务台显示的「局域网地址」能用）。如果只想本机用，在 `~/Library/Application Support/DeepSeekServer/config.json` 里写 `"host": "127.0.0.1"` 后重启服务。数据目录沿用旧名 `DeepSeekServer`，这样老用户升级后账号和数据不会丢；应用和仓库里显示的 Mac 端名称为 **sylva-h**。

### 外网访问

服务台「外网访问」一键开启 cloudflared 临时隧道，会得到一个 `https://xxx.trycloudflare.com` 地址（每次重开会变）。使用方法：

- 把 `cloudflared` 可执行文件放到 `sylva-h/sylva-h.app/Contents/Resources/cloudflared`（并保持可执行），或
- 在 Mac 上运行 `brew install cloudflared`（服务台会自动找到 PATH 里的 cloudflared）。

免费临时隧道偶尔会被 Cloudflare 限流（日志里出现 `429 Too Many Requests`），等几分钟或换出口网络再点「开启外网」即可。长期稳定使用建议在 Cloudflare 控制台配命名隧道（自带域名），或用其它 HTTPS 反向代理。

## 让别人也能用：需要设置的几件事

1. **至少改掉默认密码**：注册第一个账号后，把注册/登录地址只发给信任的人；项目默认限制单机最多 30 个账号（`REG_MAX`）。
2. **发带 `#k=` 的链接**：别人拿到链接即可保存访问密钥；也可以把访问密钥单独告诉对方，让对方在登录页手动填写。
3. **设置邮箱验证（可选）**：服务台「邮箱验证」填发信邮箱和 SMTP 授权码即可让新账号验邮箱；不配也能注册。
4. **建议走 HTTPS**：cloudflared 隧道或 Caddy / nginx 反向代理。`config.json` 可设 `"force_https": true`，要求非本机流量必须走 HTTPS。
5. **定期备份**：备份 `secret.key` 和数据目录（各账号的 `chats.json`、`profile.json`、`dsh.json`、上传文件）以及 `users.json`。没有 `secret.key`，加密的数据恢复不了。
6. **不要把真实密钥提交到仓库**：`access.json`、`secret.key`、`users.json`、`.sessions.json`、`mail.json`、`config.json`、`.sync_token`、`chats.json`、`dsh.json` 都属于本地运行数据，已在 `.gitignore` 里。

## 已包含的功能

### DSH 会话镜像与 Agent 进度（只读）
在 DSH 所在机器运行桥接脚本：

```bash
ELECTRON_RUN_AS_NODE=1 "/Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness" \
  dsh-bridge/dsh-bridge.js --server http://127.0.0.1:8123 \
  --key <访问密钥> --token <松笺账号令牌>
```

登录松笺后，DSH 会话出现在侧栏「未分组」，点开只读查看；运行中的 Agent 显示当前轮次、步骤和工具。服务端接口：`GET /dsh/sync`、`GET /dsh/agents`、`POST /dsh/ingest`。详见 `dsh-bridge/README.md` 和 `docs/DSH-AGENT-API.md`。

### Mac 服务器缓存与内存
服务台「缓存与内存」卡片显示服务端 RSS、线程数、活跃连接、运行缓存、临时文件、回收站和日志大小；可一键释放内存、清理缓存记录、清理临时文件、清空回收站、清空日志。软上限默认 512 MB 自动清缓存，硬上限 1024 MB 自动退出并由控制台拉起；两个上限都能在卡片里改，填 0 关闭。

### 网络安全与用户数据安全
- **访问密钥**：除首页静态资源、`/version`、`/ping` 外，所有接口必须带 `X-Sylva-Key`；网页自动携带；DSH 桥接用 `--key`。服务台可查看、复制带 `#k=` 的链接、一键轮换。
- **应用层防护**：按 IP 分桶限速、并发连接上限、慢连接超时、错误密钥封锁、登录失败退避、注册限速、CORS 白名单、CSP / HSTS 等安全头。
- **数据加密**：聊天记录、API Key、DSH 镜像、账号库、SMTP 授权码、登录令牌和上传文件都以 `SYLVAC1`（SHAKE256 + HMAC-SHA256）加密落盘；旧的明文数据会在启动时自动迁移。
- **账号体系**：PBKDF2-SHA256 密码哈希、30 天登录令牌、登录后按账号隔离数据；退出登录清空本机。
- 详细威胁模型和自部署清单见 `docs/SECURITY.md`。

### 原来的功能（保留）
- 用户名 + 邮箱 + 密码（+验证码）注册；用户名是身份，邮箱可用于登录。
- 本地不留数据：登录先清空本机再整份拉取；退出清空并回登录页。
- 两个表情入口：上传收藏、上传表情组。
- 合并同步（`/sync`）与 rev 自增；删除用墓碑压制。
- Mac 服务台更新框：支持 `server.py` / `sylva.html` / `dashboard.html` / `console.py` / `logo.png`；GitHub 链接握手失败时会自动尝试 jsDelivr 和反代镜像。

## 更新

已有部署在 Mac 服务台「更新」框粘贴新的 zip 链接，点更新即可。更新包只接受上面五个文件名，旧文件会备份到 `_update_bak`。改了 `console.py` 时更新完需要在终端执行一次：

```bash
pkill -f "server.py"; pkill -f "console.py"; sleep 1; open -a "sylva-h"
```

## 常见问题

- **打开网页停在登录页**：这是正常行为。用访问密钥链接打开，或在登录页地址下方填访问密钥后再登录。
- **登录后侧栏显示未登录/名字不对**：旧版本缓存问题，强刷一次页面；或 `8123` 端口被旧服务占用，见下一条。
- **局域网打开是很老的界面**：同一台 Mac 可能同时跑着旧版服务。执行 `lsof -nP -iTCP:8123 -sTCP:LISTEN`，如果 `127.0.0.1:8123` 和 `*:8123` 各有一个进程，说明旧进程还在；执行 `pkill -f "server.py"; pkill -f "console.py"; sleep 1; open -a "sylva-h"` 后只应剩一行监听 `*:8123`。
- **`secret.key` 丢了**：加密数据无法解密。只能从备份恢复 `secret.key`，或放弃旧数据重建。
- **浏览器画面旧**：`Cmd + Shift + R` 强制刷新 / 无痕窗口。
- **外网地址打不开**：临时隧道重启会换地址，去服务台复制新的；`429` 是 Cloudflare 限流，等几分钟或换网络。
