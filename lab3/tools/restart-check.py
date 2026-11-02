"""Start, stop and restart the product process; verify committed data through HTTP."""

import http.client
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def start(database, demo=False):
    command = [sys.executable, str(ROOT / "code" / "run.py"), "--port", "0", "--db", str(database)]
    if demo:
        command.append("--demo")
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    line = process.stdout.readline()
    if "http://127.0.0.1:" not in line:
        process.terminate()
        raise RuntimeError("product did not start: " + line)
    return process, int(line.strip().rsplit(":", 1)[1])


def stop(process):
    process.terminate()
    process.wait(timeout=10)
    process.stdout.close()


def request(port, action, data=None, cookie=""):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request(
        "POST",
        "/api",
        json.dumps({"action": action, "data": data or {}}),
        {"Content-Type": "application/json", "X-Ticketing-Client": "local-ui", "Cookie": cookie},
    )
    response = connection.getresponse()
    result = json.loads(response.read())
    returned_cookie = response.getheader("Set-Cookie", cookie)
    connection.close()
    if response.status != 200 or not result["ok"]:
        raise AssertionError(result)
    return result, returned_cookie


def main():
    test_root = ROOT / "code" / "data"
    test_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=test_root) as directory:
        path = Path(directory) / "restart.db"
        process, port = start(path, demo=True)
        try:
            request(
                port, "signup", {"account": "restart_student", "password": "restart-test-password"}
            )
            _, cookie = request(
                port, "login", {"account": "restart_student", "password": "restart-test-password"}
            )
            result, _ = request(port, "events", cookie=cookie)
            ticket = result["events"][0]["sessions"][0]["tickets"][0]["id"]
            result, _ = request(
                port,
                "register",
                {"ticket_id": ticket, "waitlist": False, "request_key": "restart-request"},
                cookie,
            )
            original = result["registration"]
        finally:
            stop(process)
        process, port = start(path)
        try:
            result, _ = request(port, "registrations", cookie=cookie)
            assert result["registrations"][0]["credential"] == original["credential"]
            retried, _ = request(
                port,
                "register",
                {"ticket_id": ticket, "waitlist": False, "request_key": "restart-request"},
                cookie,
            )
            assert retried["registration"] == original
            assert len(result["registrations"]) == 1
            report = {
                "passed": True,
                "checks": [
                    "实际产品进程启动",
                    "注册登录及报名",
                    "进程停止后重启",
                    "原会话仍有效",
                    "报名及凭证持久化",
                    "重启后同请求重试返回首次结果且只有一条记录",
                ],
            }
            (ROOT / "checks" / "restart.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(json.dumps(report, ensure_ascii=False))
        finally:
            stop(process)


if __name__ == "__main__":
    main()
