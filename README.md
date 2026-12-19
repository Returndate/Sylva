# 松笺 Sylva

自建的 DeepSeek 网页客户端：单文件前端 + Python 标准库服务端 + Mac 一键服务 App（内置 cloudflared）。界面采用 **iOS 18 + Apple.com 风格**（系统侧栏、分组设置、大标题、单一 CTA 蓝），账号数据完全隔离，会话/表情/头像/API Key 跟随账号跨设备同步。

- 前端：`index.html`（单文件）
- 服务端：`server.py`（VER 2.5，纯 Python 标准库）
- DSH 桥接：`dsh-bridge/dsh-bridge.js`
- 接口说明：`docs/DSH-AGENT-API.md`
- 更新记录：`CHANGELOG.md`

## 快速启动

```bash
PORT=8123 python3 server.py
```

浏览器打开 `http://127.0.0.1:8123/`，注册/登录账号即可。Mac 一键服务 App、cloudflared 隧道、服务台更新等沿用原部署包（不在本仓库内，见备份中的 `DeepSeek Server (Mac).zip`）。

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
- 更新走 Mac 服务台「更新」框，支持 `server.py` / `index.html` / `dashboard.html` / `console.py` / `logo.png` 单文件替换。
