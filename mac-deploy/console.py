#!/usr/bin/env python3
# 本机控制台：只依赖 python3 标准库，界面用浏览器打开
# 职责：拉起/守护 server.py · 一键外网隧道 · 应用更新 · 系统开关与读数
import json, os, re, shutil, socket, subprocess, sys, threading, time, ast, hashlib, secrets
import urllib.request, urllib.error
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

VER = 14
RES = os.path.dirname(os.path.abspath(__file__))
IS_MAC = sys.platform == "darwin"
SUPPORT = (os.path.expanduser("~/Library/Application Support/DeepSeekServer") if IS_MAC
           else os.path.join(os.environ.get("TEMP", "/tmp"), "DeepSeekServer"))
CFG = os.path.join(SUPPORT, "config.json")
UI_PORT = int(os.environ.get("UI_PORT", "8899"))
FILES = ("console.py", "dashboard.html", "server.py", "sylva.html", "index.html", "logo.png", "bclm", "cloudflared", ".sync_token")
BAK_DIR = os.path.join(SUPPORT, "_update_bak")
MAX_DL = 60 * 1024 * 1024


def sh(cmd, timeout=20):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, timeout=timeout).stdout.decode("utf-8", "ignore").strip()
    except subprocess.TimeoutExpired:
        return "__timeout__"
    except Exception:
        return ""


# ---------------- 系统读数 ----------------
def parse_vm_stat(text, total):
    free, page = 0, 4096
    m = re.search(r"page size of (\d+) bytes", text)
    if m:
        page = int(m.group(1))
    for line in text.splitlines():
        k, _, v = line.partition(":")
        if not v:
            continue
        n = re.sub(r"[^0-9]", "", v.split("(")[0])
        if not n:
            continue
        if k.strip().startswith(("Pages free", "Pages inactive", "Pages speculative")):
            free += int(n)
    return max(total - free * page, 0), free * page


def mem_total():
    try:
        return int(sh("sysctl -n hw.memsize"))
    except Exception:
        return 0


def cpu_pct():
    if not IS_MAC:
        return None
    vals = []
    for line in sh("ps -A -o %cpu").splitlines()[1:]:
        try:
            vals.append(float(line.strip()))
        except Exception:
            pass
    if not vals:
        return None
    c = sh("sysctl -n hw.ncpu")
    cores = max(1, int(c)) if c.isdigit() else 1
    return min(100.0, sum(vals) / cores)


def gpu_pct():
    if not IS_MAC:
        return None
    vals = [int(x) for x in re.findall(r'"Device Utilization %"=([0-9]+)', sh("ioreg -r -c IOAccelerator -d 1"))]
    return max(vals) if vals else None


def lan_ip():
    if not IS_MAC:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except Exception:
            return "127.0.0.1"
    for dev in ("en0", "en1", "en2"):
        ip = sh("ipconfig getifaddr %s" % dev)
        if ip:
            return ip
    return "127.0.0.1"


# ---------------- 配置 ----------------
def load_cfg():
    try:
        return json.load(open(CFG, encoding="utf-8"))
    except Exception:
        return {}


def save_cfg(d):
    try:
        os.makedirs(SUPPORT, exist_ok=True)
        json.dump(d, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    except Exception:
        pass


def port_free(p):
    s = socket.socket()
    s.settimeout(0.3)
    try:
        s.connect(("127.0.0.1", p))
        return False
    except Exception:
        return True
    finally:
        s.close()


def ensure_port(pref):
    p = int(pref)
    for _ in range(40):
        if port_free(p):
            return p
        p += 1
    return int(pref)


def prepare():
    """把包里的文件铺到运行目录。规则：只有包里的版本比磁盘上的新才覆盖，
    这样在服务台里更新过的文件不会被重启时打回旧版。"""
    os.makedirs(SUPPORT, exist_ok=True)
    for f in FILES:
        src, dst = os.path.join(RES, f), os.path.join(SUPPORT, f)
        if not os.path.exists(src):
            continue
        try:
            if f == ".sync_token" and os.path.exists(dst):
                continue
            if os.path.exists(dst) and os.path.getmtime(dst) >= os.path.getmtime(src):
                continue
            shutil.copy2(src, dst)
            if f == "cloudflared":
                try:
                    os.chmod(dst, 0o755)
                except Exception:
                    pass
        except Exception:
            pass
    # 包里自带的 cloudflared：老副本可能丢了执行位，补一下
    p = os.path.join(SUPPORT, "cloudflared")
    if os.path.exists(p) and not os.access(p, os.X_OK):
        try:
            os.chmod(p, 0o755)
        except Exception:
            pass
    return SUPPORT


def token():
    try:
        return open(os.path.join(SUPPORT, ".sync_token"), encoding="utf-8").read().strip()
    except Exception:
        return ""


ACCESS_FILE = os.path.join(SUPPORT, "access.json")


def access_key():
    """与 server.py 共用 access.json：网页端所有接口都要带这个密钥。"""
    try:
        with open(ACCESS_FILE, encoding="utf-8") as f:
            k = str(json.load(f).get("key") or "").strip()
        if k:
            return k
    except Exception:
        pass
    k = secrets.token_urlsafe(24)
    try:
        os.makedirs(SUPPORT, exist_ok=True)
        tmp = ACCESS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"key": k, "created": int(time.time())}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, ACCESS_FILE)
    except Exception:
        pass
    return k


def rotate_access_key():
    k = secrets.token_urlsafe(24)
    os.makedirs(SUPPORT, exist_ok=True)
    tmp = ACCESS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"key": k, "created": int(time.time())}, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, ACCESS_FILE)
    return k


# ---------------- 服务器进程 ----------------
class Server(object):
    proc = None
    stopping = False

    @classmethod
    def start(cls):
        cls.stop()
        cfg = load_cfg()
        port = ensure_port(cfg.get("port") or 8123)
        cfg["port"] = port
        save_cfg(cfg)
        d = prepare()
        logf = os.path.join(SUPPORT, "srv.log")
        try:
            if os.path.getsize(logf) > 2 * 1024 * 1024:
                os.replace(logf, logf + ".old")
        except Exception:
            pass
        # Mac 端默认同时监听局域网（0.0.0.0）；只想本机用可在 config.json 里写 "host": "127.0.0.1"
        env = dict(os.environ, PORT=str(port), PYTHONUNBUFFERED="1",
                   HOST=str(cfg.get("host") or "0.0.0.0"))
        mt = mem_total()
        if mt and mt < 4 * 1024 ** 3:
            env["DS_LOWMEM"] = "1"
        cls.proc = subprocess.Popen([sys.executable, "server.py"], cwd=d, env=env,
                                    stdout=open(logf, "a"), stderr=subprocess.STDOUT)
        for _ in range(40):
            if not port_free(port):
                break
            time.sleep(0.25)
        return port

    @classmethod
    def stop(cls):
        cls.stopping = True
        try:
            Tunnel.stop()
            if cls.proc and cls.proc.poll() is None:
                cls.proc.terminate()
                try:
                    cls.proc.wait(timeout=5)
                except Exception:
                    cls.proc.kill()
            cls.proc = None
            if IS_MAC:
                sh("pkill -f 'server.py' >/dev/null 2>&1")
                time.sleep(0.6)
                if not port_free(cls.port()):
                    sh("lsof -ti tcp:%d | xargs kill -9 >/dev/null 2>&1" % cls.port())
                    time.sleep(0.4)
        finally:
            cls.stopping = False

    @classmethod
    def port(cls):
        return int(load_cfg().get("port") or 8123)

    @classmethod
    def running(cls):
        if cls.proc and cls.proc.poll() is None:
            return True
        return not port_free(cls.port())

    @classmethod
    def info(cls):
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/version" % cls.port(), timeout=2) as r:
                return json.load(r)
        except Exception:
            return {}

    @classmethod
    def api(cls, path, timeout=3):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (cls.port(), path),
                                     headers={"X-Sync-Token": token(), "X-Sylva-Key": access_key()})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)

    @classmethod
    def post(cls, path, payload, timeout=30):
        data = json.dumps(payload or {}).encode()
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (cls.port(), path), data=data, method="POST",
                                     headers={"Content-Type": "application/json", "X-Sync-Token": token(),
                                              "X-Sylva-Key": access_key()})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)


class Watchdog(threading.Thread):
    """服务意外退出（含内存硬上限）时自动拉起；手动停止不会触发。"""
    daemon = True

    def run(self):
        while True:
            time.sleep(10)
            try:
                p = Server.proc
                if p is not None and p.poll() is not None and not Server.stopping:
                    was_tun = bool((Tunnel.state() or {}).get("on"))
                    Server.start()
                    if was_tun:
                        threading.Thread(target=Tunnel.start, daemon=True).start()
                    time.sleep(2)
            except Exception:
                pass


# ---------------- 一键外网隧道 ----------------
class Tunnel(object):
    proc = None
    url = ""
    since = 0
    err = ""
    lock = threading.Lock()
    reader = None

    @classmethod
    def find(cls):
        for p in (os.path.join(SUPPORT, "cloudflared"), os.path.join(RES, "cloudflared"),
                  os.path.expanduser("~/cloudflared"),
                  "/usr/local/bin/cloudflared", "/opt/homebrew/bin/cloudflared",
                  os.path.expanduser("~/.local/bin/cloudflared"),
                  os.path.expanduser("~/Downloads/cloudflared")):
            if os.path.exists(p) and os.access(p, os.X_OK):
                return p
        w = shutil.which("cloudflared")
        return w or ""

    @classmethod
    def running(cls):
        return bool(cls.proc and cls.proc.poll() is None)

    @classmethod
    def start(cls):
        cls.stop()
        exe = cls.find()
        if not exe:
            return "没找到 cloudflared：把它放到 ~/cloudflared，或 brew install cloudflared 后重启服务台"
        if not Server.running():
            return "先把服务启动起来，隧道要指向它"
        cls.err = ""
        cls.url = ""
        env = dict(os.environ)
        # 走 http2（TCP），避开部分家用路由器 UDP 会话表吃紧影响同网游戏
        cmd = [exe, "tunnel", "--url", "http://127.0.0.1:%d" % Server.port(),
               "--no-autoupdate", "--protocol", "http2"]
        try:
            cls.proc = subprocess.Popen(cmd, cwd=SUPPORT, env=env,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except Exception as e:
            return "启动失败：%s" % e
        cls.since = int(time.time())
        cls.reader = threading.Thread(target=cls._pump, daemon=True)
        cls.reader.start()
        for _ in range(60):          # 最多等 20 秒拿地址
            if cls.url or (cls.proc.poll() is not None):
                break
            time.sleep(0.33)
        if cls.url:
            cfg = load_cfg()
            cfg["tunnel_url"] = cls.url
            save_cfg(cfg)
            return "ok"
        return cls.err or "隧道没起来，看看日志"

    @classmethod
    def _pump(cls):
        urlre = re.compile(r"https://[a-z0-9][a-z0-9-]*\.trycloudflare\.com")
        buf = []
        try:
            for raw in iter(cls.proc.stdout.readline, b""):
                line = raw.decode("utf-8", "ignore").replace("\r", "").strip()
                if not line:
                    continue
                buf.append(line)
                if len(buf) > 40:
                    buf.pop(0)
                m = urlre.search(line)
                if m and not cls.url:
                    cls.url = m.group(0)
                if "ERR" in line or "error" in line.lower():
                    cls.err = re.sub(r"\x1b\[[0-9;]*m", "", line)[:300]
        except Exception as e:
            cls.err = str(e)

    @classmethod
    def stop(cls):
        p = cls.proc
        cls.proc = None
        if p and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=4)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        if IS_MAC:
            sh("pkill -f 'cloudflared tunnel --url' >/dev/null 2>&1")
        cls.url = ""
        cls.since = 0

    @classmethod
    def state(cls):
        on = cls.running()
        return {"on": on, "url": cls.url or (load_cfg().get("tunnel_url") if not on else ""),
                "since": cls.since, "err": cls.err, "hasBin": bool(cls.find()),
                "auto": bool(load_cfg().get("auto_tunnel", True))}


# ---------------- 更新 ----------------
def find_cloud_ver(name, data):
    if name.endswith(".py"):
        m = re.search(rb"VER\s*=\s*['\"]([0-9.]+)['\"]", data[:4000])
        return m.group(1).decode() if m else ""
    return ""


def pick_names(url, tempfile_name):
    base = os.path.basename(url.split("?")[0]).lower()
    if base.endswith(".zip"):
        return "zip"
    if base.endswith(".py") or base.endswith(".html") or base.endswith(".png"):
        return "single"
    return "auto"


def _mirrors(url):
    """GitHub raw 在部分网络下会握手超时，自动尝试 jsDelivr 与反代镜像。"""
    out = [url]
    m = re.match(r"https?://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.+)$", url)
    if not m:
        m = re.match(r"https?://github\.com/([^/]+)/([^/]+)/raw/([^/]+)/(.+)$", url)
    if m:
        owner, repo, ref, path = m.groups()
        for host in ("cdn.jsdelivr.net", "fastly.jsdelivr.net", "gcore.jsdelivr.net"):
            u = "https://%s/gh/%s/%s@%s/%s" % (host, owner, repo, ref, path)
            if u not in out:
                out.append(u)
    for pre in ("https://ghproxy.net/", "https://gh-proxy.com/"):
        u = pre + url
        if u not in out:
            out.append(u)
    return out


def download(url):
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("只认 http/https 链接")
    last = None
    for try_url in _mirrors(url):
        req = urllib.request.Request(try_url, headers={"User-Agent": "DeepSeekServer/update"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read(MAX_DL + 1)
        except Exception as e:
            last = e
            continue
        if len(data) > MAX_DL:
            raise ValueError("文件超过 60MB")
        return data
    raise ValueError("下载失败（原链接和镜像都连不上）：%s" % last)


ALLOW = {"server.py", "sylva.html", "index.html", "dashboard.html", "console.py", "logo.png"}


def update_apply(url):
    """下载并落地；只认白名单文件，.py 先过语法检查，旧文件备份到 _update_bak。"""
    data = download(url)
    os.makedirs(BAK_DIR, exist_ok=True)
    touched, skipped = [], []
    kind = pick_names(url, "")
    items = []
    if data[:2] == b"PK" or kind == "zip":
        import zipfile, io
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except Exception as e:
            raise ValueError("压缩包打不开：%s" % e)
        for name in z.namelist():
            base = os.path.basename(name)
            if base in ALLOW and not name.endswith("/"):
                items.append((base, z.read(name)))
    else:
        base = os.path.basename(url.split("?")[0])
        if base not in ALLOW:
            # 链接没有文件名时按内容猜：py 看语法、html 看开头
            text = data[:64].lstrip()
            if text.startswith(b"<!DOCTYPE") or text.startswith(b"<html") or text.startswith(b"<meta"):
                base = "sylva.html"
                skipped.append("猜成 sylva.html（链接没有文件名）")
            elif text.startswith(b"#!") or b"import " in data[:200] or b"def " in data[:200]:
                base = "server.py"
                skipped.append("猜成 server.py（链接没有文件名）")
            else:
                raise ValueError("认不出这是什么文件，链接里最好带文件名")
        items.append((base, data))

    if not items:
        raise ValueError("链接里没有能更新的文件（只认 server.py / sylva.html / index.html / dashboard.html / console.py / logo.png）")

    # 先全部校验，再统一落盘，避免改一半
    staged = []
    for name, blob in items:
        if name.endswith(".py"):
            try:
                ast.parse(blob.decode("utf-8"))
            except Exception as e:
                raise ValueError("%s 语法不对：%s" % (name, e))
        if name in ("sylva.html", "index.html") and len(blob) < 20000:
            raise ValueError("%s 看起来不完整（%d 字节）" % (name, len(blob)))
        staged.append((name, blob))

    stamp = time.strftime("%Y%m%d-%H%M%S")
    for name, blob in staged:
        dst = os.path.join(SUPPORT, name)
        if os.path.exists(dst):
            try:
                shutil.copy2(dst, os.path.join(BAK_DIR, "%s.%s" % (stamp, name)))
            except Exception:
                pass
        tmp = dst + ".new"
        with open(tmp, "wb") as f:
            f.write(blob)
        os.replace(tmp, dst)
        touched.append({"name": name, "size": len(blob), "ver": find_cloud_ver(name, blob)})

    need_console = any(t["name"] == "console.py" for t in touched)
    Server.stop()
    Server.start()
    return {"ok": True, "files": touched, "notes": skipped,
            "needConsoleRestart": need_console,
            "server": Server.running()}


# ---------------- 开关 ----------------
LA = os.path.expanduser("~/Library/LaunchAgents/com.deepseek.server.plist") if IS_MAC else ""
BCLM = "/usr/local/bin/bclm"
BCLM_SRC = os.path.join(RES, "bclm")


def run_priv(inner, title):
    p = os.path.join(SUPPORT, "do.sh")
    body = "#!/bin/bash\nclear\necho \"%s\"\necho\nsudo -k\nsudo sh -c '%s'\n" \
           "echo\necho \"完成，窗口 2 秒后自动关闭\"\nsleep 2\nexit 0\n" % (title, inner.replace("'", "'\\''"))
    os.makedirs(SUPPORT, exist_ok=True)
    with open(p, "w") as f:
        f.write(body)
    os.chmod(p, 0o755)
    subprocess.Popen(["/usr/bin/open", "-a", "Terminal", p])
    return "已打开终端窗口，输入密码后生效"


def lid_awake():
    return bool(IS_MAC and re.search(r"SleepDisabled\s+1", sh("pmset -g")))


def battery_on():
    if not (IS_MAC and os.path.exists(BCLM)):
        return False
    m = re.search(r"\d+", sh(BCLM + " read"))
    return bool(m) and int(m.group(0)) < 100


PEND = {}


def pend(name, val):
    PEND[name] = [val, time.time() + 180]


def pending_on(name, real):
    p = PEND.get(name)
    if not p:
        return real
    if real == p[0] or time.time() > p[1]:
        PEND.pop(name, None)
        return real
    return p[0]


def switch_state():
    return {"lid": pending_on("lid", lid_awake()),
            "battery": pending_on("battery", battery_on()),
            "auto": os.path.exists(LA) if LA else False,
            "bclm": os.path.exists(BCLM) if IS_MAC else False,
            "pending": [k for k, v in PEND.items() if time.time() <= v[1]]}


def set_lid(on):
    if not IS_MAC:
        return "这台机器不支持"
    pend("lid", on)
    return run_priv("pmset -a disablesleep %d" % (1 if on else 0),
                    "关闭合盖休眠" if on else "恢复正常休眠")


def set_battery(on):
    if not IS_MAC:
        return "这台机器不支持"
    if not os.path.exists(BCLM):
        inner = ("mkdir -p /usr/local/bin && cp '%s' /usr/local/bin/bclm && "
                 "chmod +x /usr/local/bin/bclm && "
                 "xattr -d com.apple.quarantine /usr/local/bin/bclm 2>/dev/null; " % BCLM_SRC)
    else:
        inner = ""
    inner += ("/usr/local/bin/bclm write 80; /usr/local/bin/bclm persist") if on \
        else "/usr/local/bin/bclm unpersist; /usr/local/bin/bclm delete"
    pend("battery", on)
    return run_priv(inner, "限制充电到 80%" if on else "恢复满充")


def set_auto(on):
    if not LA:
        return "这台机器不支持"
    if on:
        plist = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.deepseek.server</string>
<key>ProgramArguments</key><array><string>%s</string><string>%s</string></array>
<key>WorkingDirectory</key><string>%s</string>
<key>EnvironmentVariables</key><dict><key>UI_PORT</key><string>%d</string></dict>
<key>KeepAlive</key><true/>
<key>RunAtLoad</key><true/>
<key>StandardOutPath</key><string>%s</string>
<key>StandardErrorPath</key><string>%s</string>
</dict></plist>
""" % (sys.executable, os.path.join(SUPPORT, "console.py"), SUPPORT, UI_PORT,
       os.path.join(SUPPORT, "boot.log"), os.path.join(SUPPORT, "boot.log"))
        os.makedirs(os.path.dirname(LA), exist_ok=True)
        open(LA, "w").write(plist)
        sh("launchctl unload '%s' 2>/dev/null; launchctl load '%s'" % (LA, LA))
    else:
        sh("launchctl unload '%s' 2>/dev/null" % LA)
        try:
            os.remove(LA)
        except Exception:
            pass
    return "ok"


# ---------------- HTTP ----------------
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def is_local(self):
        ip = self.client_address[0] if self.client_address else ""
        return ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def status(self):
        mt = mem_total()
        mu = 0
        if IS_MAC and mt:
            mu, _ = parse_vm_stat(sh("vm_stat"), mt)
        try:
            du = shutil.disk_usage(SUPPORT)
            disk = [du.free, du.total]
        except Exception:
            disk = [0, 0]
        srv = Server.info()
        return {
            "ver": VER, "server": Server.running(), "port": Server.port(),
            "serverVer": srv.get("ver") or "", "serverPid": srv.get("pid") or 0,
            "lan": lan_ip(), "hasToken": bool(token()),
            "cpu": cpu_pct(), "mem": [mu, mt], "gpu": gpu_pct(), "disk": disk,
            "switches": switch_state(), "tunnel": Tunnel.state(),
            "support": SUPPORT,
        }

    def do_GET(self):
        u = self.path.split("?")[0]
        if u == "/":
            for p in (os.path.join(RES, "dashboard.html"), os.path.join(SUPPORT, "dashboard.html")):
                if os.path.exists(p):
                    try:
                        with open(p, "rb") as f:
                            return self.send(200, f.read(), "text/html; charset=utf-8")
                    except Exception as e:
                        return self.send(500, str(e), "text/plain; charset=utf-8")
            return self.send(404, b"dashboard.html missing", "text/plain; charset=utf-8")
        if u == "/health":
            return self.send(200, b"ok", "text/plain")
        if u == "/api/status":
            return self.send(200, self.status())
        if u == "/api/accounts":
            try:
                return self.send(200, Server.api("/admin/accounts"))
            except Exception as e:
                return self.send(200, {"accounts": [], "error": "服务没起来：%s" % e})
        if u == "/api/access":
            if not self.is_local():
                return self.send(403, {"error": "仅本机"})
            return self.send(200, {"key": access_key()})
        if u == "/api/maintenance":
            if not self.is_local():
                return self.send(403, {"error": "仅本机"})
            try:
                return self.send(200, Server.api("/admin/maintenance"))
            except Exception as e:
                return self.send(200, {"ok": False, "error": "服务没起来：%s" % e})
        if u == "/api/mail":
            try:
                return self.send(200, Server.api("/admin/mail"))
            except Exception as e:
                return self.send(200, {"ready": False, "error": "服务没起来：%s" % e})
        if u == "/api/log":
            txt = ""
            for f in ("srv.log", "server.log"):
                p = os.path.join(SUPPORT, f)
                if os.path.exists(p):
                    try:
                        with open(p, "rb") as fh:
                            fh.seek(0, 2)
                            size = fh.tell()
                            fh.seek(max(0, size - 6000))
                            txt = re.sub(r"\x1b\[[0-9;]*m", "", fh.read().decode("utf-8", "ignore"))
                    except Exception:
                        pass
                    break
            return self.send(200, {"log": txt})
        return self.send(404, {})

    def do_POST(self):
        u = self.path.split("?")[0]
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            body = {}
        # 控制类动作只允许本机发起：外网/局域网拿到控制台地址也动不了
        if not self.is_local() and not u.startswith("/api/status"):
            return self.send(403, {"msg": "控制台只接受本机操作", "status": self.status()})

        if u == "/api/server":
            act = body.get("action")
            if act in ("start", "restart"):
                if act == "restart":
                    Server.stop()
                msg = "已经在运行" if (Server.running() and not act == "restart") else ("已启动" if Server.start() else "启动失败")
            else:
                Server.stop()
                msg = "已停止"
            return self.send(200, {"msg": msg, "status": self.status()})

        if u == "/api/tunnel":
            act = body.get("action")
            if act == "auto":
                cfg = load_cfg()
                cfg["auto_tunnel"] = bool(body.get("on"))
                save_cfg(cfg)
                return self.send(200, {"msg": "打开 App 就自动开外网" if cfg["auto_tunnel"] else "不再自动开外网",
                                       "status": self.status()})
            if act == "start":
                if not Server.running():        # 没起服务就先把服务带起来，少点一次
                    Server.start()
                    time.sleep(1)
                msg = Tunnel.start()
            else:
                msg = "已关闭"
                Tunnel.stop()
            out = {"msg": ("隧道已开" if msg == "ok" else msg), "status": self.status()}
            return self.send(200, out)

        if u == "/api/access":
            try:
                k = rotate_access_key() if body.get("action") == "rotate" else access_key()
                return self.send(200, {"ok": True, "key": k})
            except Exception as e:
                return self.send(500, {"ok": False, "msg": str(e)})

        if u == "/api/maintenance":
            try:
                r = Server.post("/admin/maintenance", body)
            except Exception as e:
                r = {"ok": False, "msg": "服务没起来：%s" % e}
            return self.send(200, r)

        if u == "/api/memory":
            try:
                soft = int(body.get("soft") or 0)
                hard = int(body.get("hard") or 0)
                if soft < 0 or hard < 0 or soft > 65536 or hard > 65536:
                    raise ValueError("范围 0 - 65536 MB")
                if soft and hard and hard < soft:
                    raise ValueError("硬上限不能小于软上限")
                cfg = load_cfg()
                cfg["memory_soft_mb"] = soft
                cfg["memory_hard_mb"] = hard
                save_cfg(cfg)
                return self.send(200, {"ok": True, "msg": "已保存：软上限 %d MB，硬上限 %d MB（0 为关闭）" % (soft, hard)})
            except Exception as e:
                return self.send(200, {"ok": False, "msg": str(e)})

        if u == "/api/mail":
            try:
                r = Server.post("/admin/mail", body)
            except Exception as e:
                r = {"ok": False, "ready": False, "msg": "服务没起来：%s" % e}
            return self.send(200, r)

        if u == "/api/switch":
            name, on = body.get("name"), bool(body.get("on"))
            fn = {"lid": set_lid, "battery": set_battery, "auto": set_auto}.get(name)
            msg = fn(on) if fn else "未知开关"
            return self.send(200, {"msg": msg, "status": self.status()})

        if u == "/api/update":
            url = str(body.get("url") or "").strip()
            if not url:
                return self.send(400, {"msg": "先粘一个更新链接", "status": self.status()})
            try:
                r = update_apply(url)
                r["msg"] = "更新完成，服务已重启" + ("；控制台要重开 App 才生效" if r.get("needConsoleRestart") else "")
            except Exception as e:
                r = {"ok": False, "msg": str(e)}
            r["status"] = self.status()
            return self.send(200, r)

        return self.send(404, {})


def main():
    prepare()
    for _ in range(20):
        if port_free(UI_PORT):
            break
        time.sleep(1)
    if not Server.running():
        Server.start()
    # 打开 App 就把外网一起开好：不用再点一次、也不用等下载
    if load_cfg().get("auto_tunnel", True) and Tunnel.find() and Server.running():
        threading.Thread(target=Tunnel.start, daemon=True).start()
    print("控制台已启动: http://127.0.0.1:%d/" % UI_PORT)
    try:
        Watchdog().start()
    except Exception:
        pass
    ThreadingHTTPServer(("127.0.0.1", UI_PORT), H).serve_forever()


if __name__ == "__main__":
    main()

