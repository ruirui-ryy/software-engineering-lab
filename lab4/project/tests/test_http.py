"""Exercise the actual HTTP boundary, cookies and request rejection."""

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from ticketing.server import create_server
from ticketing.service import TicketService


class HttpTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / "data"
        root.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=root)
        self.service = TicketService(Path(self.temp.name) / "http.db")
        self.server = create_server(self.service, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, path="/api", payload=None, extra=None, method="POST"):
        connection = http.client.HTTPConnection("127.0.0.1", self.port)
        headers = {"Content-Type": "application/json", "X-Ticketing-Client": "local-ui"}
        headers.update(extra or {})
        connection.request(method, path, json.dumps(payload or {}), headers)
        response = connection.getresponse()
        status, header_items, body = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return status, header_items, body

    def test_cookie_login_logout_and_server_authorization(self):
        data = {"account": "student", "password": "test-password", "role": "admin"}
        self.assertEqual(self.request(payload={"action": "signup", "data": data})[0], 200)
        status, headers, body = self.request(payload={"action": "login", "data": data})
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertNotIn("token", result)
        self.assertEqual(result["user"]["role"], "participant")
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertEqual(self.request(payload={"action": "me"}, extra={"Cookie": cookie})[0], 200)
        self.assertEqual(
            self.request(payload={"action": "summary"}, extra={"Cookie": cookie})[0], 403
        )
        self.assertEqual(
            self.request(payload={"action": "logout"}, extra={"Cookie": cookie})[0], 200
        )
        self.assertEqual(self.request(payload={"action": "me"}, extra={"Cookie": cookie})[0], 401)

    def test_csrf_host_malformed_and_static_allowlist(self):
        self.assertEqual(
            self.request(payload={"action": "me"}, extra={"Origin": "https://evil.example"})[0], 403
        )
        self.assertEqual(
            self.request(payload={"action": "me"}, extra={"Host": "evil.example"})[0], 403
        )
        self.assertEqual(
            self.request(payload={"action": "me"}, extra={"X-Ticketing-Client": ""})[0], 403
        )
        self.assertEqual(self.request(payload={"action": "login", "data": []})[0], 400)
        self.assertEqual(self.request(payload={"action": "login", "data": {"account": {}}})[0], 400)
        self.assertEqual(self.request(path="/../ticketing/database.py", method="GET")[0], 404)
        status, headers, body = self.request(path="/", method="GET")
        self.assertEqual(status, 200)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertIn("集会".encode(), body)


if __name__ == "__main__":
    unittest.main()
