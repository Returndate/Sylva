#!/usr/bin/env python3
# DeepSeek Web 私有服务 —— 账号 / 同步 / 文件 / 资料 / 服务台数据
#
# 设计要点：
#   · 每个账号一套独立目录，会话、表情、上传文件、个人资料都分开
#   · 页面只放行白名单静态文件，数据文件、账号库、日志、脚本永不外露
#   · 所有写操作原子替换（tmp → bak → replace），掉电也不会写出半个文件
#   · 服务台接口（/admin/*）只接受本机回环地址，防止有人在外网借链接操作数据
#   · 不带任何"更新"逻辑：更新由本机控制台 console.py 负责，避免远程改代码
import os, sys, json, hmac, secrets, mimetypes, posixpath, time, hashlib, re, socket
import smtplib, ssl, base64, threading
from email.message import EmailMessage
from email.utils import formataddr
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote, quote

VER = "2.5"
BUILT = "2026-12-20"

ROOT = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("PORT", "8123"))
DATA = os.path.join(ROOT, "chats.json")
BAK = os.path.join(ROOT, "chats.bak.json")
TOKF = os.path.join(ROOT, ".sync_token")
UP = os.path.join(ROOT, "files")
UP_ST = os.path.join(UP, "stickers")
TRASH = os.path.join(ROOT, "_trash")
TRASH_ST = os.path.join(TRASH, "stickers")
ACCTS = os.path.join(ROOT, "users.json")
SESS = os.path.join(ROOT, ".sessions.json")
UDATA = os.path.join(ROOT, "users_data")

MAX_UP = 200 * 1024 * 1024          # 单个上传
MAX_TOTAL = 2 * 1024 * 1024 * 1024  # 单账号普通文件总量
MAX_FILES = 2000
MAX_ST = 512 * 1024 * 1024
MAX_STFILES = 3000
MAX_SYNC = 24 * 1024 * 1024
MAX_PROFILE = 1 * 1024 * 1024
IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
SHARED = "shared"                  # 旧全局口令对应的身份，老设备不用重新登录
PBK = 120000
SESSION_DAYS = 30
USER_RE = re.compile(r"^[A-Za-z0-9_\-\u4e00-\u9fa5]{2,24}$")
LOGIN_FAIL_LIMIT = 10
LOGIN_FAIL_WIN = 600
REG_MAX = 30                       # 一台机器最多几个账号，防止链接被乱注册塞满磁盘

# ---------------- 邮箱登录 ----------------
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]{1,63}(?:\.[A-Za-z0-9\-]{1,63}){1,3}$")
MAILF = os.path.join(ROOT, "mail.json")
CODE_TTL = 600          # 验证码 10 分钟
CODE_GAP = 60           # 同一邮箱 60 秒一条
CODE_HOUR = 5           # 同一邮箱 1 小时最多 5 条
CODES = {}              # email -> {"code","exp","last","times":[...]}
CODES_LK = threading.Lock()
# 常见邮箱域名 → SMTP；其余按 smtp.<域名>:465 试
SMTP_MAP = {
    "qq.com": ("smtp.qq.com", 465, True),
    "foxmail.com": ("smtp.qq.com", 465, True),
    "vip.qq.com": ("smtp.qq.com", 465, True),
    "163.com": ("smtp.163.com", 465, True),
    "126.com": ("smtp.126.com", 465, True),
    "yeah.net": ("smtp.yeah.net", 465, True),
    "sina.com": ("smtp.sina.com", 465, True),
    "sina.cn": ("smtp.sina.cn", 465, True),
    "sohu.com": ("smtp.sohu.com", 465, True),
    "aliyun.com": ("smtp.aliyun.com", 465, True),
    "139.com": ("smtp.139.com", 465, True),
    "189.cn": ("smtp.189.cn", 465, True),
    "gmail.com": ("smtp.gmail.com", 465, True),
    "googlemail.com": ("smtp.gmail.com", 465, True),
    "outlook.com": ("smtp-mail.outlook.com", 587, False),
    "hotmail.com": ("smtp-mail.outlook.com", 587, False),
    "live.com": ("smtp-mail.outlook.com", 587, False),
    "msn.com": ("smtp-mail.outlook.com", 587, False),
    "icloud.com": ("smtp.mail.me.com", 587, False),
    "me.com": ("smtp.mail.me.com", 587, False),
    "yahoo.com": ("smtp.mail.yahoo.com", 465, True),
    "protonmail.com": ("smtp.protonmail.com", 587, False),
    "proton.me": ("smtp.protonmail.com", 587, False),
    "yandex.com": ("smtp.yandex.com", 465, True),
    "gmx.de": ("smtp.gmx.de", 465, True),
    "naver.com": ("smtp.naver.com", 587, False),
    "daum.net": ("smtp.daum.net", 465, True),
}

FAILS = {}          # ip -> [count, reset_ts]


# ---------------------------------------------------------------- 基础工具
def safe_name(n):
    n = os.path.basename(str(n).replace("\\", "/"))
    n = "".join(ch for ch in n if ch.isalnum() or ch in " ._-()[]{}#+&'")
    n = " ".join(n.split()).strip()[:120]
    return n or "file.bin"


def token_value():
    if os.path.exists(TOKF):
        try:
            with open(TOKF, "r", encoding="utf-8") as f:
                t = f.read().strip()
            if t:
                return t
        except Exception:
            pass
    t = secrets.token_urlsafe(18)
    try:
        with open(TOKF, "w", encoding="utf-8") as f:
            f.write(t)
        os.chmod(TOKF, 0o600)
    except Exception:
        pass
    return t


TOKEN = token_value()


def jload(path, dflt):
    try:
        with open(path, "r", encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, dict) else dflt
    except Exception:
        return dflt


def jsave(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    try:
        os.chmod(tmp, 0o600)
    except Exception:
        pass
    os.replace(tmp, path)


def hash_pw(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, PBK).hex()


def dir_bytes(d, limit=10 ** 9):
    total, count = 0, 0
    try:
        for fn in os.listdir(d):
            fp = os.path.join(d, fn)
            if os.path.isfile(fp):
                total += os.path.getsize(fp)
                count += 1
                if total > limit:
                    break
    except Exception:
        pass
    return total, count


# ---------------------------------------------------------------- 账号目录
def is_email(s):
    return bool(EMAIL_RE.match(str(s or "").strip()))


def norm_key(s):
    """账号身份：邮箱统一小写；老用户名原样。（同一邮箱大小写不同也是同一个号）"""
    s = str(s or "").strip()
    return s.lower() if "@" in s else s


def slug_of(key):
    """身份 → 磁盘目录名。邮箱里 @ 和点不能当路径，做一层可读的替换 + 短哈希防撞。"""
    if "@" not in key:
        return key
    local, _, dom = key.partition("@")
    safe = re.sub(r"[^A-Za-z0-9_\-]", "_", local)[:24] or "u"
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
    return "%s_at_%s_%s" % (safe, re.sub(r"[^A-Za-z0-9]", "_", dom)[:20], h)


def account_dir(u):
    """每个账号一套独立目录；旧口令 shared 继续用根目录。"""
    if u == SHARED:
        return None
    d = os.path.join(UDATA, slug_of(u))
    for sub in ("", "files", "files/stickers", "_trash/stickers"):
        os.makedirs(os.path.join(d, sub) if sub else d, exist_ok=True)
    return d


def paths_for(u):
    d = account_dir(u)
    if d is None:
        return {"dir": ROOT, "chat": DATA, "bak": BAK, "up": UP, "st": UP_ST,
                "prof": os.path.join(ROOT, "profile.json"),
                "trash": TRASH_ST}
    return {"dir": d,
            "chat": os.path.join(d, "chats.json"),
            "bak": os.path.join(d, "chats.bak.json"),
            "up": os.path.join(d, "files"),
            "st": os.path.join(d, "files", "stickers"),
            "prof": os.path.join(d, "profile.json"),
            "trash": os.path.join(d, "_trash", "stickers")}


PROFILE_FIELDS = ("userName", "userAvatar", "key")


def clean_profile(p):
    """服务端保存账号名、头像和 API Key，其余本机设置一概不收。"""
    if not isinstance(p, dict):
        return {}
    out = {}
    for k in PROFILE_FIELDS:
        v = p.get(k)
        if isinstance(v, str):
            out[k] = v[:60000] if k == "userAvatar" else v[:400 if k == "userName" else 800]
    out["t"] = int(p.get("t") or time.time() * 1000)
    return out


def load_profile(u):
    return clean_profile(jload(paths_for(u)["prof"], {}))


def save_profile(u, p):
    """按字段合并写入，只带一部分字段时不会把其他字段冲掉"""
    cur = clean_profile(jload(paths_for(u)["prof"], {}))
    add = clean_profile(p)
    if not add:
        return cur
    cur.update(add)
    jsave(paths_for(u)["prof"], cur)
    return cur


# ---------------------------------------------------------------- DSH 会话镜像
# 由 dsh-bridge.js 扫描 DSH 的会话日志后推送过来；这里只负责按账号保存、
# 校验结构与自增 rev，前端和后续 App 都以 /dsh/sync、/dsh/agents 为准。
DSH_MAX_SESSIONS = 500
DSH_MAX_MSGS = 400
DSH_MAX_TEXT = 200000


def dsh_path(u):
    d = account_dir(u)
    return os.path.join(d if d else ROOT, "dsh.json")


def clean_dsh_session(s):
    if not isinstance(s, dict):
        return None
    sid = str(s.get("id") or "").strip()[:160]
    if not sid:
        return None
    msgs = []
    raw_msgs = s.get("msgs") if isinstance(s.get("msgs"), list) else []
    for m in raw_msgs[-DSH_MAX_MSGS:]:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        text = m.get("text")
        if role not in ("user", "ai") or not isinstance(text, str) or not text:
            continue
        try:
            t = int(m.get("t") or 0)
        except Exception:
            t = 0
        msgs.append({"role": role, "text": text[:DSH_MAX_TEXT], "t": t})
    prog = {}
    raw_prog = s.get("progress") if isinstance(s.get("progress"), dict) else {}
    for k in ("turn", "step", "since"):
        try:
            if raw_prog.get(k) is not None:
                prog[k] = int(raw_prog.get(k))
        except Exception:
            pass
    for k in ("phase", "tool", "label", "detail"):
        if raw_prog.get(k) is not None:
            prog[k] = str(raw_prog.get(k))[:300]
    model = {}
    raw_model = s.get("model") if isinstance(s.get("model"), dict) else {}
    for k in ("provider", "model", "reasoningEffort"):
        if raw_model.get(k):
            model[k] = str(raw_model.get(k))[:80]
    try:
        created = int(s.get("createdAt") or 0)
        updated = int(s.get("updatedAt") or 0)
    except Exception:
        created = updated = 0
    return {
        "id": sid,
        "title": str(s.get("title") or "DSH 会话")[:200],
        "cwd": str(s.get("cwd") or "")[:300],
        "createdAt": created,
        "updatedAt": updated,
        "status": str(s.get("status") or "idle")[:20],
        "progress": prog,
        "model": model,
        "msgs": msgs,
    }


def load_dsh(u):
    d = jload(dsh_path(u), {})
    if not isinstance(d, dict):
        d = {}
    if not isinstance(d.get("sessions"), list):
        d["sessions"] = []
    d.setdefault("rev", 0)
    d.setdefault("updated", 0)
    return d


def merge_dsh(u, incoming):
    cur = load_dsh(u)
    by = {}
    for s in cur["sessions"]:
        if isinstance(s, dict) and s.get("id"):
            by[s["id"]] = s
    accepted = 0
    for raw in incoming if isinstance(incoming, list) else []:
        s = clean_dsh_session(raw)
        if not s:
            continue
        old = by.get(s["id"])
        if old and int(old.get("updatedAt") or 0) > s["updatedAt"] and s["updatedAt"]:
            continue
        by[s["id"]] = s
        accepted += 1
    cur["sessions"] = sorted(
        by.values(),
        key=lambda x: int(x.get("updatedAt") or x.get("createdAt") or 0),
        reverse=True)[:DSH_MAX_SESSIONS]
    cur["updated"] = int(time.time() * 1000)
    cur["rev"] = int(cur.get("rev") or 0) + 1
    jsave(dsh_path(u), cur)
    return cur, accepted


# ---------------------------------------------------------------- 发信
def mail_cfg():
    """服务台里配的发信邮箱：{addr, pass, host, port, ssl}。文件在本机，不对外暴露。"""
    c = jload(MAILF, {})
    return c if isinstance(c, dict) else {}


def mail_ready():
    c = mail_cfg()
    return bool(c.get("addr") and c.get("pass") and c.get("host"))


def smtp_of(addr):
    dom = str(addr).partition("@")[2].lower()
    if dom in SMTP_MAP:
        return SMTP_MAP[dom]
    return ("smtp." + dom, 465, True)


def send_mail(to, subject, body):
    c = mail_cfg()
    if not mail_ready():
        return False, "服务台里还没配发信邮箱"
    host = c.get("host") or smtp_of(c["addr"])[0]
    port = int(c.get("port") or smtp_of(c["addr"])[1])
    use_ssl = bool(c.get("ssl", smtp_of(c["addr"])[2]))
    msg = EmailMessage()
    msg["From"] = formataddr(("DeepSeek 服务", c["addr"]))
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        if use_ssl:
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, port, context=ctx, timeout=20) as s:
                s.login(c["addr"], c["pass"])
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as s:
                s.ehlo()
                if s.has_extn("starttls"):
                    s.starttls(context=ssl.create_default_context())
                    s.ehlo()
                s.login(c["addr"], c["pass"])
                s.send_message(msg)
        return True, "ok"
    except Exception as e:
        return False, "发信失败：%s" % e


def issue_code(email):
    """生成验证码并发送。返回 (ok, msg, code_or_empty)。"""
    if not mail_ready():
        return False, "没配发信邮箱", ""
    now = time.time()
    with CODES_LK:
        rec = CODES.get(email) or {"times": []}
        if now - (rec.get("last") or 0) < CODE_GAP:
            return False, "刚发过，%d 秒后再试" % int(CODE_GAP - (now - rec["last"])) + "吧", ""
        times = [t for t in rec.get("times", []) if now - t < 3600]
        if len(times) >= CODE_HOUR:
            return False, "这个邮箱一小时内发太多了，等会儿再试", ""
        code = "%06d" % secrets.randbelow(1000000)
        rec.update({"code": code, "exp": now + CODE_TTL, "last": now, "times": times + [now]})
        CODES[email] = rec
    ok, why = send_mail(email, "DeepSeek 服务 · 验证码",
                        "你的验证码是 %s，10 分钟内有效。\n\n如果这不是你本人操作，忽略这封邮件即可。\n" % code)
    if not ok:
        with CODES_LK:
            CODES.pop(email, None)
        return False, why, ""
    return True, "ok", code


def check_code(email, code):
    code = str(code or "").strip()
    with CODES_LK:
        rec = CODES.get(email)
        if not rec or time.time() > rec.get("exp", 0):
            return False, "验证码过期了，重新发一条"
        if str(rec.get("code")) != code:
            return False, "验证码不对"
        CODES.pop(email, None)
    return True, "ok"


# ---------------------------------------------------------------- HTTP
SAFE_EXT = {".html", ".htm", ".css", ".js", ".mjs", ".png", ".jpg", ".jpeg", ".gif",
            ".svg", ".ico", ".webp", ".woff2", ".ttf", ".otf", ".txt", ".md"}


class H(BaseHTTPRequestHandler):
    server_version = "DSWeb/" + VER
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    # ---------- 输出 ----------
    def cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers",
                         "content-type, x-sync-token, x-file-name, x-kind, ngrok-skip-browser-warning")
        self.send_header("Access-Control-Max-Age", "86400")

    def send(self, code, data, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(data, (dict, list)):
            data = json.dumps(data).encode()
        elif isinstance(data, str):
            data = data.encode()
        self.send_response(code)
        self.cors()
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except Exception:
                pass

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def json_body(self, cap=MAX_SYNC):
        raw = self.body()
        if len(raw) > cap:
            return None, "too large"
        try:
            d = json.loads(raw.decode("utf-8") or "{}")
            return (d if isinstance(d, dict) else {}), None
        except Exception:
            return None, "not json"

    # ---------- 身份 ----------
    def tok(self, q):
        return (self.headers.get("X-Sync-Token") or (q.get("t") or [""])[0] or "").strip()

    def who(self, q):
        """返回身份名；旧全局口令映射成 shared，其余走登录会话表。"""
        got = self.tok(q)
        if not got:
            return None
        if TOKEN and hmac.compare_digest(got, TOKEN):
            return SHARED
        s = jload(SESS, {"tokens": {}}).get("tokens", {})
        rec = s.get(got)
        if not rec:
            return None
        return rec.get("u")

    def local_only(self):
        """服务台类接口只认本机：别人拿到外网地址也调不动。"""
        ip = self.client_address[0] if self.client_address else ""
        return ip in ("127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1")

    def do_OPTIONS(self):
        self.send_response(204)
        self.cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):
        self.do_GET()

    # ------------------------------------------------------------ GET
    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        path = u.path

        if path == "/":
            path = "/index.html"
        if path == "/version":
            return self.send(200, {"app": "deepseek-web", "ver": VER, "built": BUILT, "pid": os.getpid()})
        if path == "/ping":
            return self.send(200, {"ok": True, "pid": os.getpid(), "ver": VER})
        if path == "/auth/mail":
            c = mail_cfg()
            a = str(c.get("addr") or "")
            masked = (a[:2] + "***" + a[a.find("@"):]) if "@" in a and len(a) > 3 else ""
            return self.send(200, {"ready": mail_ready(), "from": masked, "ver": VER})

        if path == "/sync":
            me = self.who(q)
            if not me:
                return self.send(401, {"error": "没登录，或登录已失效"})
            p = paths_for(me)
            if not os.path.exists(p["chat"]):
                if q.get("meta"):
                    return self.send(200, {"meta": True, "rev": 0, "sessions": 0, "stickers": 0})
                return self.send(200, {"version": 0, "sessions": [], "groups": [], "user": me,
                                       "profile": load_profile(me)})
            try:
                with open(p["chat"], "rb") as f:
                    raw = f.read()
                if q.get("meta"):
                    try:
                        d = json.loads(raw.decode("utf-8"))
                    except Exception:
                        d = {}
                    return self.send(200, {"meta": True,
                                           "rev": int(d.get("rev") or d.get("version") or 0),
                                           "sessions": len(d.get("sessions") or []),
                                           "stickers": len(d.get("stickers") or [])})
                return self.send(200, raw, "application/json; charset=utf-8")
            except Exception as e:
                return self.send(500, {"error": str(e)})

        if path == "/auth/me":
            me = self.who(q)
            if not me:
                return self.send(401, {"error": "未登录"})
            return self.send(200, {"ok": True, "user": me, "legacy": me == SHARED})

        if path == "/profile":
            me = self.who(q)
            if not me:
                return self.send(401, {"error": "没登录"})
            return self.send(200, dict(load_profile(me), user=me))

        if path == "/files":
            me = self.who(q)
            if not me:
                return self.send(401, {"error": "需要登录"})
            p = paths_for(me)
            items = []
            if os.path.isdir(p["up"]):
                for fn in sorted(os.listdir(p["up"])):
                    fp = os.path.join(p["up"], fn)
                    if os.path.isfile(fp):
                        items.append({"name": fn, "size": os.path.getsize(fp),
                                      "url": "/files/" + quote(fn)})
            return self.send(200, {"files": items})

        if path == "/stickers":
            me = self.who(q)
            if not me:
                return self.send(401, {"error": "需要登录"})
            p = paths_for(me)
            out = []
            if os.path.isdir(p["st"]):
                for fn in sorted(os.listdir(p["st"])):
                    fp = os.path.join(p["st"], fn)
                    if os.path.isfile(fp) and os.path.splitext(fn)[1].lower() in IMG_EXT:
                        out.append({"name": fn, "size": os.path.getsize(fp),
                                    "url": "/files/stickers/" + quote(fn)})
            return self.send(200, {"stickers": out})

        if path == "/dsh/sync" or path == "/dsh/agents":
            me = self.who(q)
            if not me:
                return self.send(401, {"error": "需要登录"})
            d = load_dsh(me)
            if path == "/dsh/agents":
                agents = []
                for s in d["sessions"]:
                    agents.append({"id": s.get("id"), "title": s.get("title"),
                                   "status": s.get("status"), "progress": s.get("progress") or {},
                                   "updatedAt": s.get("updatedAt") or 0})
                return self.send(200, {"ok": True, "rev": d["rev"], "updated": d["updated"],
                                       "agents": agents})
            if q.get("meta"):
                running = sum(1 for s in d["sessions"] if s.get("status") == "running")
                return self.send(200, {"ok": True, "rev": d["rev"], "updated": d["updated"],
                                       "count": len(d["sessions"]), "running": running})
            return self.send(200, {"ok": True, "rev": d["rev"], "updated": d["updated"],
                                   "sessions": d["sessions"]})

        if path.startswith("/files/stickers/") or path.startswith("/files/"):
            me = self.who(q)
            if not me:
                return self.send(401, {"error": "需要登录"})
            p = paths_for(me)
            stick = path.startswith("/files/stickers/")
            base = p["st"] if stick else p["up"]
            rest = path[len("/files/stickers/"):] if stick else path[len("/files/"):]
            fn = safe_name(unquote(rest))
            full = os.path.realpath(os.path.join(base, fn))
            if not full.startswith(os.path.realpath(base) + os.sep) or not os.path.isfile(full):
                return self.send(404, {"error": "not found"})
            try:
                with open(full, "rb") as f:
                    data = f.read()
            except Exception as e:
                return self.send(500, {"error": str(e)})
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            extra = None
            if not stick:
                ascii_name = fn.encode("ascii", "ignore").decode() or "download"
                extra = {"Content-Disposition":
                         'attachment; filename="%s"; filename*=UTF-8\'\'%s' % (ascii_name, quote(fn))}
            return self.send(200, data, ctype, extra)

        # ---------- 服务台：只本机可读 ----------
        if path == "/admin/stats":
            if not self.local_only():
                return self.send(403, {"error": "服务台只在本机可用"})
            me = self.who(q) or ("local" if self.local_only() else None)
            return self.send(200, self.admin_stats(me))

        if path == "/admin/accounts":
            if not self.local_only():
                return self.send(403, {"error": "服务台只在本机可用"})
            return self.send(200, {"accounts": self.account_rows()})

        if path == "/admin/log":
            if not self.local_only():
                return self.send(403, {"error": "服务台只在本机可用"})
            return self.send(200, {"log": tail_log(2000)})

        if path == "/admin/mail":
            if not self.local_only():
                return self.send(403, {"error": "服务台只在本机可用"})
            c = mail_cfg()
            a = str(c.get("addr") or "")
            return self.send(200, {"ready": mail_ready(), "addr": a,
                                   "host": c.get("host") or "", "port": c.get("port") or 0,
                                   "ssl": c.get("ssl"), "masked": (a[:2] + "***" + a[a.find("@"):]) if "@" in a else ""})

        # ---------- 静态白名单 ----------
        rel = posixpath.normpath(path).lstrip("/")
        if "/" in rel or any(seg.startswith(".") or seg.startswith("_") for seg in rel.split("/")):
            return self.send(404, {"error": "not found"})
        if posixpath.splitext(rel)[1].lower() not in SAFE_EXT:
            return self.send(404, {"error": "not found"})
        full = os.path.realpath(os.path.join(ROOT, rel))
        if not full.startswith(os.path.realpath(ROOT) + os.sep) or not os.path.isfile(full):
            return self.send(404, {"error": "not found"})
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        try:
            with open(full, "rb") as f:
                data = f.read()
        except Exception as e:
            return self.send(500, {"error": str(e)})
        self.send(200, data, ctype)

    # ------------------------------------------------------------ 服务台数据
    def account_rows(self):
        db = jload(ACCTS, {"users": {}, "owner": ""})
        rows = []
        for name, rec in (db.get("users") or {}).items():
            p = paths_for(name)
            up_bytes, up_count = dir_bytes(p["up"])
            st_bytes, st_count = dir_bytes(p["st"])
            prof = load_profile(name)
            data = jload(p["chat"], {})
            rows.append({
                "user": name,
                "email": rec.get("email") or "",
                "verified": bool(rec.get("verified")),
                "created": rec.get("created") or 0,
                "owner": name == (db.get("owner") or ""),
                "sessions": len(data.get("sessions") or []),
                "stickers": len(data.get("stickers") or []),
                "files": up_count,
                "stFiles": st_count,
                "bytes": up_bytes + st_bytes,
                "hasKey": bool(prof.get("key")),
                "keyName": prof.get("userName") or "",
                "profileAt": prof.get("t") or 0,
                "lastRev": int(data.get("rev") or 0),
            })
        # 旧口令身份也列出来，免得数据看不见
        if os.path.exists(DATA):
            data = jload(DATA, {})
            prof = load_profile(SHARED)
            up_bytes, up_count = dir_bytes(UP)
            st_bytes, st_count = dir_bytes(UP_ST)
            rows.append({"user": SHARED, "created": 0, "owner": False,
                         "sessions": len(data.get("sessions") or []),
                         "stickers": len(data.get("stickers") or []),
                         "files": up_count, "stFiles": st_count,
                         "bytes": up_bytes + st_bytes,
                         "hasKey": bool(prof.get("key")), "keyName": prof.get("userName") or "",
                         "profileAt": prof.get("t") or 0,
                         "lastRev": int(data.get("rev") or 0)})
        rows.sort(key=lambda r: (not r["owner"], -r["profileAt"], r["user"]))
        return rows

    def admin_stats(self, me):
        rows = self.account_rows()
        total_st = 0
        for r in rows:
            total_st += r["bytes"]
        try:
            du = __import__("shutil").disk_usage(ROOT)
            disk = {"free": du.free, "total": du.total}
        except Exception:
            disk = {"free": 0, "total": 0}
        return {"ver": VER, "built": BUILT, "port": PORT, "pid": os.getpid(),
                "me": me, "accounts": len(rows), "sessions": sum(r["sessions"] for r in rows),
                "stickers": sum(r["stickers"] for r in rows),
                "bytes": total_st, "disk": disk, "rows": rows,
                "sharedExists": os.path.exists(DATA)}

    # ------------------------------------------------------------ DELETE
    def do_DELETE(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        me = self.who(q)
        if not me:
            return self.send(401, {"error": "需要登录"})
        if u.path.startswith("/stickers/"):
            p = paths_for(me)
            fn = safe_name(unquote(u.path[len("/stickers/"):]))
            full = os.path.realpath(os.path.join(p["st"], fn))
            if not full.startswith(os.path.realpath(p["st"]) + os.sep) or not os.path.isfile(full):
                return self.send(404, {"error": "not found"})
            os.makedirs(p["trash"], exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            dest = os.path.join(p["trash"], stamp + "-" + fn)
            k = 1
            while os.path.exists(dest):
                k += 1
                dest = os.path.join(p["trash"], stamp + "-" + str(k) + "-" + fn)
            try:
                os.replace(full, dest)
            except Exception as e:
                return self.send(500, {"error": str(e)})
            return self.send(200, {"ok": True, "trashed": os.path.basename(dest)})
        return self.send(404, {"error": "not found"})

    # ------------------------------------------------------------ PUT
    def do_PUT(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/profile":
            me = self.who(q)
            if not me:
                return self.send(401, {"error": "没登录"})
            d, err = self.json_body(MAX_PROFILE)
            if err:
                return self.send(400, {"error": err})
            return self.send(200, {"ok": True, "profile": save_profile(me, d)})
        if u.path != "/sync":
            return self.send(404, {"error": "not found"})
        me = self.who(q)
        if not me:
            return self.send(401, {"error": "没登录，或登录已失效"})
        d, err = self.json_body()
        if err:
            return self.send(400, {"error": err})
        if not isinstance(d.get("sessions", []), list):
            return self.send(400, {"error": "bad payload"})
        p = paths_for(me)
        tmp = p["chat"] + ".tmp"
        # 每次上传都自增版本号，客户端据此判断要不要拉整份
        try:
            old = 0
            if os.path.exists(p["chat"]):
                try:
                    with open(p["chat"], "r", encoding="utf-8") as f:
                        old = int((json.load(f) or {}).get("rev") or 0)
                except Exception:
                    old = 0
            d["rev"] = old + 1
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            if os.path.exists(p["chat"]):
                os.replace(p["chat"], p["bak"])
            os.replace(tmp, p["chat"])
        except Exception as e:
            return self.send(500, {"error": str(e)})
        # 旧客户端可能还带 profile 上来，只留账号名，Key 和头像一律丢弃
        if isinstance(d.get("profile"), dict):
            try:
                save_profile(me, {"userName": d["profile"].get("userName") or me})
            except Exception:
                pass
        return self.send(200, {"ok": True, "rev": d.get("rev", 0), "sessions": len(d.get("sessions", [])), "user": me})

    # ------------------------------------------------------------ POST
    def do_POST(self):
        u = urlparse(self.path)
        path = u.path
        if path in ("/auth/register", "/auth/login", "/auth/logout", "/auth/code"):
            return self.auth_route(path)
        if path == "/dsh/ingest":
            q = parse_qs(u.query)
            me = self.who(q)
            if not me:
                return self.send(401, {"error": "需要登录"})
            d, err = self.json_body(MAX_SYNC)
            if err:
                return self.send(400, {"error": err})
            sessions = d.get("sessions")
            if not isinstance(sessions, list):
                return self.send(400, {"error": "bad payload"})
            cur, accepted = merge_dsh(me, sessions)
            return self.send(200, {"ok": True, "rev": cur["rev"], "accepted": accepted,
                                   "count": len(cur["sessions"])})
        if path == "/admin/restart":
            if not self.local_only():
                return self.send(403, {"error": "服务台只在本机可用"})
            _exit_soon()
            return self.send(200, {"ok": True, "msg": "服务正在退出，控制台会重新拉起"})

        if path == "/admin/mail":
            if not self.local_only():
                return self.send(403, {"error": "服务台只在本机可用"})
            d, err = self.json_body(MAX_PROFILE)
            if err:
                return self.send(400, {"error": err})
            addr = str(d.get("addr") or "").strip()
            pw = str(d.get("pass") or "").strip()
            if addr and not is_email(addr):
                return self.send(400, {"error": "发信邮箱格式不对"})
            if not addr:
                try:
                    os.remove(MAILF)
                except Exception:
                    pass
                return self.send(200, {"ok": True, "ready": False, "msg": "已关掉邮箱验证"})
            old = mail_cfg()
            if not pw:
                pw = str(old.get("pass") or "")
            if not pw:
                return self.send(400, {"error": "还要填邮箱的授权码（不是登录密码）"})
            host, port, use_ssl = smtp_of(addr)
            cfg = {"addr": addr, "pass": pw, "host": host, "port": port, "ssl": use_ssl}
            jsave(MAILF, cfg)
            try:
                os.chmod(MAILF, 0o600)
            except Exception:
                pass
            if d.get("test"):
                ok, why = send_mail(addr, "DeepSeek 服务 · 测试信",
                                    "能收到这封信，说明发信配置是对的。\n以后注册新账号会用它发验证码。\n")
                return self.send(200, {"ok": True, "ready": mail_ready(),
                                       "msg": ("已保存，测试邮件发到 %s" % addr) if ok else ("已保存，但" + why),
                                       "sent": ok})
            return self.send(200, {"ok": True, "ready": mail_ready(),
                                   "msg": "已保存：%s 走 %s:%d%s" % (addr, host, port, " 加密" if use_ssl else "")})
        if path != "/upload":
            return self.send(404, {"error": "not found"})
        return self.upload(u)

    def upload(self, u):
        q = parse_qs(u.query)
        me = self.who(q)
        if not me:
            return self.send(401, {"error": "需要登录：设置 → 跨设备同步 里先登录"})
        p = paths_for(me)
        name = safe_name(unquote(self.headers.get("X-File-Name") or ""))
        sticker = (self.headers.get("X-Kind") or "").lower() == "sticker"
        target = p["st"] if sticker else p["up"]
        cap_bytes = MAX_ST if sticker else MAX_TOTAL
        cap_files = MAX_STFILES if sticker else MAX_FILES
        ext = os.path.splitext(name)[1].lower()
        if sticker and ext not in IMG_EXT:
            return self.send(400, {"error": "表情只能是 png / jpg / gif / webp"})
        if not sticker and ext in (".py", ".sh", ".command", ".plist"):
            return self.send(403, {"error": "这种文件不允许上传"})
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return self.send(400, {"error": "empty body"})
        if n > MAX_UP:
            return self.send(413, {"error": "文件太大（上限 %d MB）" % (MAX_UP // (1024 * 1024))})
        try:
            os.makedirs(target, exist_ok=True)
        except Exception as e:
            return self.send(500, {"error": str(e)})
        sizes = []
        try:
            for fn in os.listdir(target):
                fp = os.path.join(target, fn)
                if os.path.isfile(fp):
                    sizes.append(os.path.getsize(fp))
        except Exception:
            pass
        if len(sizes) >= cap_files:
            return self.send(507, {"error": "已存 %d 个文件，到上限了，先删一些" % cap_files})
        if sum(sizes) + n > cap_bytes:
            return self.send(507, {"error": "目录空间到上限（%d MB），先删一些" % (cap_bytes // (1024 * 1024))})
        base, ext2 = os.path.splitext(name)
        final, k = name, 1
        while os.path.exists(os.path.join(target, final)):
            final = "%s-%d%s" % (base, k, ext2)
            k += 1
        tmp = os.path.join(target, ".uploading.part")
        got = 0
        try:
            with open(tmp, "wb") as f:
                while got < n:
                    chunk = self.rfile.read(min(1 << 20, n - got))
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
            os.replace(tmp, os.path.join(target, final))
        except Exception as e:
            try:
                os.remove(tmp)
            except Exception:
                pass
            return self.send(500, {"error": str(e)})
        rel = ("/files/stickers/" if sticker else "/files/") + quote(final)
        return self.send(200, {"ok": True, "name": final, "size": got, "url": rel})

    # ------------------------------------------------------------ 账号
    def auth_route(self, path):
        ip = self.address_string()
        d, err = self.json_body(MAX_PROFILE)
        if err:
            return self.send(400, {"error": err})
        tok = self.tok({})
        if path == "/auth/logout":
            s = jload(SESS, {"tokens": {}})
            s.get("tokens", {}).pop(tok, None)
            jsave(SESS, s)
            return self.send(200, {"ok": True})

        if path == "/auth/code":
            em = norm_key(d.get("user") or d.get("email") or "")
            if not is_email(em):
                return self.send(400, {"error": "先填一个邮箱地址"})
            if not mail_ready():
                return self.send(200, {"sent": False, "ready": False,
                                       "msg": "服务台里还没配发信邮箱，这次注册先不验证邮箱"})
            ok, why, _c = issue_code(em)
            if not ok:
                return self.send(429 if "秒" in why or "太多" in why else 400, {"error": why})
            return self.send(200, {"sent": True, "ready": True,
                                   "msg": "验证码已发到 %s，10 分钟内有效" % em})

        name = str(d.get("user") or "").strip()
        email = str(d.get("email") or "").strip().lower()
        pw = str(d.get("pass") or "")
        if path == "/auth/register":
            if not name:
                return self.send(400, {"error": "先填用户名"})
            if not USER_RE.match(name):
                return self.send(400, {"error": "用户名 2-24 位，只能用中文、字母、数字、_ 和 -"})
            if not is_email(email):
                return self.send(400, {"error": "再填一个邮箱地址，比如 you@qq.com"})
        elif not name:
            return self.send(400, {"error": "先填用户名或邮箱"})
        if len(pw) < 6 or len(pw) > 64:
            return self.send(400, {"error": "密码 6-64 位"})

        rec = FAILS.get(ip)
        if path == "/auth/login" and rec and rec[0] >= LOGIN_FAIL_LIMIT and time.time() < rec[1]:
            return self.send(429, {"error": "试太多次了，隔十分钟再来"})

        db = jload(ACCTS, {"users": {}, "owner": ""})
        users = db.setdefault("users", {})

        if path == "/auth/register":
            if len(users) >= REG_MAX:
                return self.send(429, {"error": "这台机器上的账号已满 %d 个" % REG_MAX})
            if name in users:
                return self.send(409, {"error": "这个用户名已经有人用了"})
            for k, v in users.items():
                if str(v.get("email") or "").lower() == email:
                    return self.send(409, {"error": "这个邮箱已经绑过账号了"})
            verified = False
            if mail_ready():
                ok, why = check_code(email, d.get("code"))
                if not ok:
                    return self.send(400, {"error": why})
                verified = True
            salt = secrets.token_bytes(16)
            users[name] = {"salt": salt.hex(), "hash": hash_pw(pw, salt),
                           "created": int(time.time()), "email": email, "verified": verified}
            if not db.get("owner"):
                db["owner"] = name
            jsave(ACCTS, db)
            account_dir(name)
            save_profile(name, {"userName": name})
        else:
            key = name
            if "@" in key:                       # 用邮箱也能登，转成对应账号名
                for k, v in users.items():
                    if str(v.get("email") or "").lower() == key.lower():
                        name = k
                        break
            u0 = users.get(name)
            if not u0:
                FAILS[ip] = [(rec[0] + 1 if rec else 1), time.time() + LOGIN_FAIL_WIN]
                return self.send(401, {"error": "用户名或密码不对"})
            if not hmac.compare_digest(hash_pw(pw, bytes.fromhex(u0["salt"])), u0["hash"]):
                FAILS[ip] = [(rec[0] + 1 if rec else 1), time.time() + LOGIN_FAIL_WIN]
                return self.send(401, {"error": "用户名或密码不对"})
            FAILS.pop(ip, None)

        s = jload(SESS, {"tokens": {}})
        t = s.setdefault("tokens", {})
        now = time.time()
        for k2 in [k for k, v in list(t.items()) if now - (v.get("t") or 0) > SESSION_DAYS * 86400]:
            t.pop(k2, None)
        nt = secrets.token_urlsafe(24)
        t[nt] = {"u": name, "t": int(now), "ip": ip}
        jsave(SESS, s)
        return self.send(200, {"ok": True, "user": name, "token": nt,
                               "chats": os.path.exists(paths_for(name)["chat"]),
                               "profile": load_profile(name)})


def tail_log(lines=2000):
    for f in ("srv.log", "server.log", "console.log"):
        p = os.path.join(ROOT, f)
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8", errors="ignore") as fh:
                    data = fh.read()
                return "\n".join(data.splitlines()[-lines:])
            except Exception:
                pass
    return ""


def _exit_soon():
    import threading
    def bye():
        time.sleep(0.6)
        os._exit(0)
    threading.Thread(target=bye, daemon=True).start()


class Srv(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    os.makedirs(UDATA, exist_ok=True)
    os.makedirs(UP_ST, exist_ok=True)
    print("DeepSeek Web 服务 %s 已启动" % VER)
    print("  本机:   http://127.0.0.1:%d/" % PORT)
    print("  账号:   设置里注册/登录；旧口令仍可用（身份 shared）")
    srv = Srv(("0.0.0.0", PORT), H)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
