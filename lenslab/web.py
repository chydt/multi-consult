"""Loopback-only dashboard. The web process can only launch synthetic jobs."""
import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import common as c, jobs

gate = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, mime="application/json", code=200):
        if not isinstance(body, bytes):
            body = c.encode(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; "
                         "base-uri 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        host = f"127.0.0.1:{self.server.server_port}"
        return self.headers.get("Host") == host and self.headers.get("Origin") in (None, "http://"+host)

    def do_GET(self):
        if not self.allowed():
            return self.send({"error": "仅支持本机访问"}, code=403)
        path = urlsplit(self.path).path
        assets = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                  "/app.css": ("app.css", "text/css")}
        try:
            if path in assets:
                name, mime = assets[path]
                return self.send((c.ROOT/"static"/name).read_bytes(), mime)
            if path == "/api/status":
                return self.send({"system": self.server.doctor(), "runs": c.history()})
            if path.startswith("/api/run/"):
                return self.send(jobs.detail(path[9:]))
            if path.startswith("/csv/"):
                key = path[5:]
                if c.get(key)["status"] != "done":
                    raise ValueError("尚未验收")
                jobs.checked_summary(key)
                return self.send((c.folder(key)/"scenes.csv").read_bytes(), "text/csv")
        except (ValueError, OSError, LookupError):
            return self.send({"error": "未找到结果或完整性校验失败"}, code=409)
        return self.send({"error": "not found"}, code=404)

    def do_POST(self):
        if not self.allowed() or self.path not in ("/api/demo", "/api/plan", "/api/reply", "/api/freeze") or self.headers.get("X-Multi-Consult") != "local":
            return self.send({"error": "拒绝请求"}, code=403)
        if not gate.acquire(blocking=False):
            return self.send({"error": "已有一个任务正在运行"}, code=409)
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n < 1 or n > 100000:
                raise ValueError("无效请求长度")
            params = json.loads(self.rfile.read(n))
            if not isinstance(params, dict):
                raise ValueError("需要对象格式")
            from . import relay
            if self.path == "/api/plan":
                return self.send({"id": relay.start(params.get("brief"), params.get("scope"))})
            if self.path == "/api/freeze":
                from . import registration
                key = params.get("id")
                if params.get("approve") is not True or c.verified(key)["mode"] != "manual":
                    raise ValueError("只允许明确确认当前手动评议")
                registration.freeze(key, params.get("choice"), params.get("reason", ""))
                return self.send({"id": key})
            if self.path == "/api/reply":
                key = relay.submit(params.get("id"), params.get("hash"), params.get("text"))
                return self.send({"id": key})
            if set(params) != {"seed", "k"}:
                raise ValueError("演示只接受随机种子与正则系数")
            key = jobs.demo(params["seed"], float(params["k"]))
            jobs.run(key)
            return self.send({"id": key})
        except (RuntimeError, ValueError, TypeError, OSError) as exc:
            return self.send({"error": str(exc)[:150]}, code=400)
        finally:
            gate.release()


def serve(port, open_tab, doctor):
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.doctor = doctor
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if open_tab:
            webbrowser.open(url)
        server.serve_forever()
