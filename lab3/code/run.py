"""Start the local course application: python run.py --demo."""

import argparse
import sqlite3
import threading
from pathlib import Path

from ticketing.seed import seed_demo
from ticketing.server import create_server
from ticketing.service import TicketService


def main():
    parser = argparse.ArgumentParser(description="活动票务与报名系统（本机）")
    parser.add_argument("--port", type=int, default=8083)
    parser.add_argument("--db", type=Path, default=Path(__file__).parent / "data" / "ticketing.db")
    parser.add_argument(
        "--demo", action="store_true", help="显式初始化演示账号和活动，不覆盖已有数据"
    )
    args = parser.parse_args()
    if args.demo:
        seed_demo(args.db)
    service = TicketService(args.db)
    server = create_server(service, args.port)
    stop = threading.Event()

    def maintain():
        while not stop.wait(30):
            try:
                service.maintain()
            except (OSError, sqlite3.Error) as error:
                print(f"维护任务失败：{error}", flush=True)

    worker = threading.Thread(target=maintain, daemon=True)
    worker.start()
    print(f"活动票务与报名系统：http://127.0.0.1:{server.server_port}", flush=True)
    print(f"数据库：{args.db.resolve()}；按 Ctrl+C 停止。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止，数据已保存。")
    finally:
        stop.set()
        worker.join(timeout=2)
        server.server_close()


if __name__ == "__main__":
    main()
