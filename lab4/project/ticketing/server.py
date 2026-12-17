"""Loopback HTTP adapter. The domain remains independent of the web interface."""

import json
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1] / "web"
STATIC_FILES = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}


class LocalServer(ThreadingHTTPServer):
    """Accept a classroom-sized concurrent burst without TCP retry delays."""

    request_queue_size = 128


def create_server(service, port=8083):
    """Bind only to loopback; reject cross-origin JSON and DNS rebinding hosts."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "CampusTicket/1.0"

        def _send(self, status, body, content_type="application/json", cookie=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self'; "
                "script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            )
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status, value, cookie=None):
            self._send(status, json.dumps(value, ensure_ascii=False).encode(), cookie=cookie)

        def _valid_host(self):
            actual_port = self.server.server_port
            return self.headers.get("Host") in (
                f"127.0.0.1:{actual_port}",
                f"localhost:{actual_port}",
            )

        def do_GET(self):
            if not self._valid_host():
                self._json(403, {"ok": False, "error": "不允许的访问主机"})
                return
            resource = STATIC_FILES.get(self.path)
            if not resource:
                self._json(404, {"ok": False, "error": "页面不存在"})
                return
            filename, content_type = resource
            self._send(200, (WEB_ROOT / filename).read_bytes(), content_type)

        def do_POST(self):
            origin = self.headers.get("Origin")
            if (
                not self._valid_host()
                or self.headers.get("X-Ticketing-Client") != "local-ui"
                or (origin and origin != "http://" + self.headers.get("Host", ""))
            ):
                self._json(403, {"ok": False, "error": "拒绝跨站请求"})
                return
            if self.path != "/api":
                self._json(404, {"ok": False, "error": "接口不存在"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 32768 or self.headers.get_content_type() != "application/json":
                    raise ValueError("请求必须为32KB以内的JSON")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict) or not isinstance(payload.get("action"), str):
                    raise ValueError("请求格式无效")
                data = payload.get("data", {})
                if not isinstance(data, dict) or any(
                    not isinstance(key, str) or not isinstance(value, (str, int, bool, type(None)))
                    for key, value in data.items()
                ):
                    raise ValueError("参数必须为简单JSON对象")
            except (ValueError, UnicodeDecodeError):
                self._json(400, {"ok": False, "error": "请求格式无效"})
                return
            cookies = SimpleCookie()
            try:
                cookies.load(self.headers.get("Cookie", ""))
            except CookieError:
                cookies = SimpleCookie()
            token = cookies["session"].value if "session" in cookies else None
            result = service.call(token, payload["action"], data)
            cookie = None
            if payload["action"] == "login" and result["ok"]:
                token = result.pop("token")
                cookie = f"session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800"
            elif payload["action"] == "logout" and result["ok"]:
                cookie = "session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
            self._json(200 if result["ok"] else result.get("status", 400), result, cookie)

    return LocalServer(("127.0.0.1", port), Handler)
