"""Authenticated local owner console; actions require explicit mode and confirmation."""
import argparse
from collections import deque
import hashlib
import hmac
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from urllib.parse import urlsplit, parse_qs
from .config import FEATURES, SCOPES, changes, dump, validate
from .store import Conflict, Store

STATIC = Path(__file__).parent / "static"


class Auth:
    def __init__(self, key):
        self.digest = hashlib.sha256(key.encode()).digest()
        self.sessions = {}
        self.failures = deque()
        self.lock = threading.RLock()

    def check(self, key):
        return isinstance(key, str) and hmac.compare_digest(hashlib.sha256(key.encode()).digest(), self.digest)

    def login(self, key):
        with self.lock:
            now = time.time()
            while self.failures and self.failures[0] < now-60:
                self.failures.popleft()
            if len(self.failures) >= 8:
                raise PermissionError("尝试次数较多，请一分钟后再试")
            if not self.check(key):
                self.failures.append(now)
                raise PermissionError("访问密钥不正确")
            self.sessions = {k: v for k, v in self.sessions.items() if v["expires"] > now}
            if len(self.sessions) >= 100:
                raise PermissionError("登录会话已满")
            token = secrets.token_urlsafe(32)
            self.sessions[token] = {"expires": now+28800, "csrf": secrets.token_urlsafe(32)}
            return token, self.sessions[token]

    def session(self, cookie):
        try:
            token = SimpleCookie(cookie or "")["agent_session"].value
        except (KeyError, ValueError, CookieError):
            return None, None
        with self.lock:
            value = self.sessions.get(token)
            if not value or value["expires"] <= time.time():
                self.sessions.pop(token, None)
                return None, None
            return token, dict(value)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, store, auth, public_origin="", local_port=0):
        if address[0] != "127.0.0.1" and not (address[0]=='0.0.0.0' and os.environ.get('AGENT_CONTAINER')=='1'):
            raise ValueError("控制台只监听 127.0.0.1；远程访问请使用 HTTPS 反向代理")
        if type(local_port) is not int or not 0<=local_port<=65535:raise ValueError("本机映射端口不正确")
        self.local_port=local_port
        self.public_origin = public_origin.rstrip("/")
        if self.public_origin:
            url = urlsplit(self.public_origin)
            if url.scheme != "https" or not url.hostname or url.path or url.query or url.fragment or url.username or url.password:
                raise ValueError("远程 origin 必须是精确 HTTPS origin")
            url.port
        self.store, self.auth = store, auth
        self.core_data = None
        self.login_service = None
        self.drafts = {}
        self.draft_lock = threading.RLock()
        super().__init__(address, Handler)

    @property
    def hosts(self):
        port = self.server_address[1]
        ports={port,self.local_port} if self.local_port else {port}
        allowed={f"{host}:{p}" for p in ports for host in ("127.0.0.1","localhost")}
        if self.public_origin:
            allowed.add(urlsplit(self.public_origin).netloc)
        return allowed

    @property
    def origins(self):
        port = self.server_address[1]
        ports={port,self.local_port} if self.local_port else {port}
        return {f"http://{host}:{p}" for p in ports for host in ("127.0.0.1","localhost")} | ({self.public_origin} if self.public_origin else set())


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentWorkbench"

    def log_message(self, *_args):
        pass

    def send(self, status, body, content_type="application/json; charset=utf-8", cookie=None):
        if not isinstance(body, bytes):
            body = dump(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def boundary(self):
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if host not in self.server.hosts or (origin is not None and origin not in self.server.origins):
            self.send(403, {"error": "访问来源不被允许"})
            return False
        return True

    def do_GET(self):
        if not self.boundary():
            return
        path = urlsplit(self.path).path
        if path in {"/", "/app.js", "/style.css", "/studio.mjs", "/studio.css", "/record-view.mjs"}:
            file = STATIC / ("index.html" if path == "/" else path[1:])
            return self.send(200, file.read_bytes(), (mimetypes.guess_type(file)[0] or "application/octet-stream") + "; charset=utf-8")
        token, session = self.server.auth.session(self.headers.get("Cookie"))
        if not session:
            return self.send(401, {"error": "请先登录"})
        store = self.server.store
        routes = {
            "/api/session": lambda: {"csrf": session["csrf"], "features": FEATURES, "scopes": SCOPES},
            "/api/config": store.snapshot, "/api/overview": store.overview,
            "/api/memories": lambda: {"items": store.memories()},
            "/api/interests": lambda: core.interests(),
            "/api/events": lambda: {"items": store.events(parse_qs(urlsplit(self.path).query).get("kind", [""])[0])},
            "/api/audit": lambda: {"items": store.audit()},
            "/api/providers": lambda: store.core_view('providers').get('data') or {'items':[], 'local_only':True},
        }
        from .core_reader import CoreReader
        core=CoreReader(self.server.core_data,store)
        params=parse_qs(urlsplit(self.path).query)
        routes.update({
            '/api/core/emotion':lambda:{**store.core_view('emotion'),'history':store.emotion_history(),'changes':core.emotion_events(),'transitions':core.emotion_transitions()},
            '/api/core/schedule':lambda:store.core_view('schedule'),
            '/api/core/diary':lambda:core.day(params.get('day',[time.strftime('%Y-%m-%d')])[0]),
            '/api/core/growth':core.growth,
            '/api/core/bilibili':core.bilibili,
            '/api/core/research':core.research,
            '/api/core/video':lambda:core.video(params.get('bvid',[''])[0]),
        })
        if path=='/api/core/montage':
            try:return self.send(200,core.montage(params.get('bvid',[''])[0],params.get('index',[''])[0]),'image/jpeg')
            except (ValueError,FileNotFoundError):return self.send(404,{'error':'拼图缓存不存在或已过期'})
        if path=='/api/core/gallery':
            try:return self.send(200,core.gallery(params.get('id',[''])[0]),'image/png')
            except (ValueError,FileNotFoundError,sqlite3.Error,OSError):return self.send(404,{'error':'收藏图片不存在或已停用'})
        if path not in routes:
            return self.send(404, {"error": "接口不存在"})
        try:
            self.send(200, routes[path]())
        except Exception:
            self.send(500, {"error": "读取本地数据失败"})

    def read_json(self):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("请求需要使用 JSON")
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 262144:
            raise ValueError("请求大小不正确")
        value = json.loads(self.rfile.read(size), parse_constant=lambda _: (_ for _ in ()).throw(ValueError("非法数值")))
        if not isinstance(value, dict):
            raise ValueError("请求内容需要是对象")
        return value

    def do_POST(self):
        if not self.boundary():
            return
        path = urlsplit(self.path).path
        try:
            value = self.read_json()
            auth = self.server.auth
            secure = "; Secure" if self.server.public_origin else ""
            if path == "/api/login":
                token, session = auth.login(value.get("key"))
                return self.send(200, {"ok": True, "csrf": session["csrf"]}, cookie=f"agent_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800" + secure)
            token, session = auth.session(self.headers.get("Cookie"))
            if not session:
                return self.send(401, {"error": "请先登录"})
            if not hmac.compare_digest(self.headers.get("X-CSRF-Token", ""), session["csrf"]):
                return self.send(403, {"error": "请求校验失败，请刷新页面"})
            if path == "/api/logout":
                with auth.lock:
                    auth.sessions.pop(token, None)
                with self.server.draft_lock:
                    self.server.drafts = {k: v for k, v in self.server.drafts.items() if v["session"] != token}
                return self.send(200, {"ok": True}, cookie="agent_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0" + secure)
            if path == '/api/bilibili/login':
                action=value.get('action')
                if action=='confirm' and (value.get('confirm') is not True or not auth.check(value.get('key'))):
                    raise PermissionError('保存账号前请确认并重新输入本机访问密钥')
                if self.server.login_service is None:
                    from .bilibili_login import BilibiliLogin
                    self.server.login_service=BilibiliLogin(self.server.core_data,self.server.store)
                return self.send(200,self.server.login_service.request(token,action,value.get('qr_key','')))
            if path == "/api/config/preview":
                candidate = validate(value.get("config"))
                snap = self.server.store.snapshot()
                if type(value.get("revision")) is not int or value["revision"] != snap["revision"]:
                    raise Conflict("配置已更新，请重新加载后再预览")
                with self.server.draft_lock:
                    now = time.time()
                    self.server.drafts = {k: v for k, v in self.server.drafts.items() if v["expires"] > now}
                    if len(self.server.drafts) >= 128:
                        raise ValueError("待确认草稿较多，请稍后再试")
                    draft_id = secrets.token_urlsafe(32)
                    self.server.drafts[draft_id] = {"session": token, "expires": now+300, "revision": snap["revision"], "config": candidate}
                return self.send(200, {"token": draft_id, "changes": changes(snap["config"], candidate), "expires_in": 300})
            if path == "/api/config/commit":
                if value.get("confirm") is not True or not auth.check(value.get("key")):
                    raise PermissionError("请确认修改并重新输入本机访问密钥")
                with self.server.draft_lock:
                    draft_id = value.get("token")
                    draft = self.server.drafts.get(draft_id) if isinstance(draft_id, str) else None
                    if not draft or draft["session"] != token or draft["expires"] <= time.time():
                        raise ValueError("草稿已失效，请重新预览")
                    self.server.drafts.pop(draft_id)
                result = self.server.store.commit(draft["revision"], draft["config"])
                return self.send(200, {"ok": True, **result})
            self.send(404, {"error": "接口不存在"})
        except Conflict as error:
            self.send(409, {"error": str(error)})
        except PermissionError as error:
            self.send(403, {"error": str(error)})
        except (ValueError, TypeError, OverflowError):
            # Only validation errors have user-facing messages; never return raw tracebacks.
            import sys
            error = sys.exception()
            message = str(error) if isinstance(error, ValueError) and not isinstance(error, json.JSONDecodeError) else "请求内容格式不正确"
            self.send(400, {"error": message})
        except Exception:
            self.send(500, {"error": "本地操作失败，未确认的修改不会应用"})


def main():
    parser = argparse.ArgumentParser(description="启动通用 Agent 本地控制台")
    parser.add_argument("--data", default="runtime")
    parser.add_argument("--port", type=int, default=6190)
    parser.add_argument("--bind",default="127.0.0.1")
    parser.add_argument("--core-data",default="")
    parser.add_argument("--local-port",type=int,default=0,help="容器映射到本机的控制台端口")
    parser.add_argument("--public-origin", default="")
    args = parser.parse_args()
    os.umask(0o077)
    store = Store(args.data)
    key_file = store.root / "access-key.txt"
    if not key_file.exists():
        with key_file.open("x", encoding="utf8") as file:
            file.write(secrets.token_urlsafe(32) + "\n")
    key_file.chmod(0o600)
    key = key_file.read_text().strip()
    if len(key) < 32:
        parser.error("访问密钥过短，请在本机生成至少 32 字符的随机密钥")
    server = Server((args.bind, args.port), store, Auth(key), args.public_origin, args.local_port)
    server.core_data=Path(args.core_data).resolve() if args.core_data else None
    print(f"控制台：http://127.0.0.1:{server.server_address[1]}/", flush=True)
    print(f"本机访问密钥文件：{key_file}（请在本机查看）", flush=True)
    print("使用独立本地数据库；尚未连接的运行端会显示为未连接。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if server.login_service:server.login_service.close()
        server.server_close()


if __name__ == "__main__":
    main()
