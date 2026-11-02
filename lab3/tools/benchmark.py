"""Reproducible local HTTP query benchmark; not a formal acceptance claim."""

import http.client
import json
import os
import platform
import sqlite3
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from ticketing.database import connect, password_hash
from ticketing.server import create_server
from ticketing.service import TicketService


def main():
    root = Path(__file__).resolve().parents[1]
    temp_root = root / "code" / "data"
    temp_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temp_root) as temporary:
        path = Path(temporary) / "benchmark.db"
        service = TicketService(path)
        now = int(time.time())
        with closing(connect(path)) as db:
            db.execute("BEGIN IMMEDIATE")
            encoded = password_hash("benchmark-only")
            db.execute("INSERT INTO users VALUES(1,'owner',?,'organizer')", (encoded,))
            for index in range(20):
                db.execute(
                    "INSERT INTO users VALUES(?,?,?,'participant')",
                    (index + 2, f"user{index}", encoded),
                )
                db.execute(
                    "INSERT INTO auth_sessions VALUES(?,?,?)",
                    (f"benchmark-{index}", index + 2, now + 3600),
                )
            for index in range(10000):
                identifier = index + 1
                db.execute(
                    "INSERT INTO events VALUES(?,1,?,?,?,?, 'published')",
                    (
                        identifier,
                        f"校园活动{index}",
                        ["南京", "北京", "上海", "杭州"][index % 4],
                        ["技术", "文化", "运动"][index % 3],
                        "基准合成数据",
                    ),
                )
                db.execute(
                    "INSERT INTO sessions VALUES(?,?,?, ?,?,?,?)",
                    (
                        identifier,
                        identifier,
                        "主场",
                        now - 3600,
                        now + 3600,
                        now + 7200,
                        now + 10800,
                    ),
                )
                db.execute(
                    "INSERT INTO tickets VALUES(?,?,?,30)", (identifier, identifier, "普通席")
                )
            db.commit()
        server = create_server(service, 0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        barrier = threading.Barrier(20)

        def query(index):
            if index < 20:
                barrier.wait()
            data = {
                "keyword": "校园活动",
                "city": ["南京", "北京", "上海", "杭州"][index % 4],
                "category": ["技术", "文化", "运动"][index % 3],
                "from": now,
                "to": now + 20000,
            }
            payload = json.dumps({"action": "events", "data": data})
            started = time.perf_counter()
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=30)
            try:
                connection.request(
                    "POST",
                    "/api",
                    payload,
                    {
                        "Content-Type": "application/json",
                        "X-Ticketing-Client": "local-ui",
                        "Cookie": f"session=benchmark-{index % 20}",
                    },
                )
                response = connection.getresponse()
                result = json.loads(response.read())
                success = response.status == 200 and result["ok"] and len(result["events"]) == 100
            except (OSError, ValueError):
                success = False
            finally:
                connection.close()
            elapsed = time.perf_counter() - started
            return {
                "request": index + 1,
                "success": success,
                "seconds": round(elapsed, 6),
                "within_one_second": success and elapsed <= 1,
            }

        try:
            with ThreadPoolExecutor(max_workers=20) as pool:
                results = list(pool.map(query, range(100)))
        finally:
            server.shutdown()
            server.server_close()
            worker.join()
        ordered = sorted(item["seconds"] for item in results)
        report = {
            "purpose": "本地开发基准；甲方尚未确认环境、分布与计时口径，非正式性能验收",
            "environment": {
                "os": platform.platform(),
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "cpu": platform.processor(),
                "logical_cpus": os.cpu_count(),
            },
            "data": "10000个已发布活动，每个1场次1票种，4城市×3类别均匀分布，无历史报名；返回上限100",
            "concurrency": 20,
            "requests": 100,
            "timing": "同机HTTP客户端开始连接至完整接收并解析JSON，含服务端认证/事务/筛选/序列化；不含浏览器绘制，未预热",
            "success": sum(item["success"] for item in results),
            "success_within_one_second": sum(item["within_one_second"] for item in results),
            "p95_seconds": ordered[94],
            "max_seconds": ordered[-1],
            "results": results,
        }
        (root / "checks").mkdir(exist_ok=True)
        (root / "checks" / "benchmark.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(
            json.dumps(
                {key: value for key, value in report.items() if key != "results"},
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
