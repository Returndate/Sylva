# Mac 部署说明

这个目录是「松笺」在 Mac 上的服务台和启动器。

## 文件

- `sylva-h.app` —— 双击打开服务台的 App（资源目录里已放好 `server.py`、`sylva.html`、`console.py`、`dashboard.html`、`logo.png`）
- `首次安装.command` —— 第一次用，给它执行权限、去掉隔离标记、打开 App
- `启动服务.command` —— 不开 App，直接在终端里前台运行 server.py
- `打包成DMG.command` —— 把 App 打成 DMG
- `server.py` / `sylva.html` / `console.py` / `dashboard.html` / `logo.png` —— 源码副本，方便直接修改后同步进 App

## 第一次使用

1. 系统需要 `python3`（终端运行 `xcode-select --install`，或从 python.org 安装）。
2. 终端进入本目录，执行：

```bash
bash 首次安装.command
```

它会授权 App、去掉「来自身份不明的开发者」拦截、生成图标并打开 App。
3. 浏览器打开服务台：`http://127.0.0.1:8899`。
4. 服务台会显示「访问密钥」。点网址旁的「复制」会复制带 `#k=密钥` 的局域网地址；发给手机/朋友，对方打开就是登录页，注册即可。
5. 电脑/手机在同一 Wi-Fi 下即可用局域网地址。Mac 控制台会让服务监听 `0.0.0.0:8123`，所以「局域网地址」可用；只想本机用，可在 `~/Library/Application Support/DeepSeekServer/config.json` 里写 `"host": "127.0.0.1"` 后重启服务。

日常再打开时双击 `sylva-h.app`。服务台里可以启停服务、查看账号数据、管理缓存内存、查看访问密钥、开外网隧道。

## 外网访问（可选）

需要在 App 的 `Contents/Resources/cloudflared` 放一个可执行文件（从 Cloudflare 官方下载 macOS 版，或 `brew install cloudflared` 后由服务台从 PATH 找到）。然后在服务台「外网访问」点「开启外网」，会得到 `https://xxxx.trycloudflare.com` 地址。

- 临时隧道每次重启会换地址；429 Too Many Requests 是 Cloudflare 免费隧道限流，等几分钟或换网络再试。
- 长期稳定建议用 Cloudflare 命名隧道（要有自己的域名），或自建 HTTPS 反向代理。
- 打开外网后一定用带 `#k=` 的链接，导出密钥给别人时只给对方需要的链接。

## 数据位置

`~/Library/Application Support/DeepSeekServer/`（目录名沿用旧版，避免升级后老账号数据丢失；应用显示名称是 sylva-h）

包括 `server.py`、`sylva.html`、账号库 `users.json`、各账号的 `users_data/`、`access.json`、`secret.key`、`config.json`、日志与 `_update_bak`。**备份时一定要连 `secret.key` 一起备份**，少了它加密数据解不开。

## 更新

服务台「更新」框粘贴 zip 链接即可（白名单：`server.py`、`sylva.html`、`dashboard.html`、`console.py`、`logo.png`）。更新改了 `console.py` 时，更新完成后在终端执行一次：

```bash
pkill -f "server.py"; pkill -f "console.py"; sleep 1; open -a "sylva-h"
```

只由一个进程监听 `*:8123`：

```bash
lsof -nP -iTCP:8123 -sTCP:LISTEN
```
