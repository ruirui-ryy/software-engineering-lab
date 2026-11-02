"""Isolated UI-test server with a file-controlled clock; not a product endpoint."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from ticketing.seed import seed_demo
from ticketing.server import create_server
from ticketing.service import TicketService

root = Path(sys.argv[1])
root.mkdir(parents=True, exist_ok=True)
clock_file = root / "clock.txt"
if not clock_file.exists():
    clock_file.write_text(str(int(time.time())), encoding="utf-8")
seed_demo(root / "ui.db")
service = TicketService(root / "ui.db", lambda: int(clock_file.read_text(encoding="utf-8")))
server = create_server(service, int(sys.argv[2]) if len(sys.argv) > 2 else 8084)
print(f"UI test fixture ready at http://127.0.0.1:{server.server_port}", flush=True)
try:
    server.serve_forever()
except KeyboardInterrupt:
    pass
finally:
    server.server_close()
