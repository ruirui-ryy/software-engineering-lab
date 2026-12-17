"""Lab 4 Integration Test: bottom-up 5-module end-to-end verification.

Modules integrated (>= 5):
1. ticketing.database  - SQLite WAL schema initialization, foreign keys & PBKDF2 password hashing
2. ticketing.seed      - Demo account, event, session, ticket, grant & admin approval seeding
3. ticketing.service   - TicketService business transactions (auth, register, waitlist, cancel/promote,
                         checkin, notification delivery, roster/export, statistics, audit logs, maintain)
4. ticketing.server    - Loopback ThreadingHTTPServer, cookie auth, CSRF/Host guard & static routing
5. run + web           - Entry-point wiring (ticketing.seed + TicketService + create_server + maintain)
                         and static web UI asset serving (index.html, app.js, style.css)
"""

import http.client
import json
import threading
import time
from contextlib import closing

from ticketing.database import connect, initialize
from ticketing.seed import DEMO_PASSWORD, seed_demo
from ticketing.server import create_server
from ticketing.service import TicketService


def _http_call(port, action=None, data=None, cookie=None, method="POST", path="/api"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"X-Ticketing-Client": "local-ui"}
    body = None
    if method == "POST":
        headers["Content-Type"] = "application/json"
        body = json.dumps({"action": action, "data": data or {}})
    if cookie:
        headers["Cookie"] = cookie
    conn.request(method, path, body, headers)
    resp = conn.getresponse()
    raw = resp.read()
    hdrs = dict(resp.getheaders())
    conn.close()
    return resp.status, hdrs, raw


def _login_cookie(port, account, password=DEMO_PASSWORD):
    status, hdrs, raw = _http_call(
        port, "login", {"account": account, "password": password}
    )
    assert status == 200, raw
    return hdrs["Set-Cookie"].split(";")[0], json.loads(raw)


def test_five_module_end_to_end_lifecycle(tmp_path):
    """Integrate database -> seed -> service -> server -> web/maintain in one full workflow."""
    db_path = tmp_path / "integration.db"

    # Module 1: database initialization
    initialize(db_path)
    with closing(connect(db_path)) as db:
        journal = db.execute("PRAGMA journal_mode").fetchone()[0]
        assert journal.lower() == "wal"

    # Module 2: seed_demo populates accounts, published event, session, ticket & checker grant
    seed_demo(db_path)

    # Module 3 & 4: TicketService + create_server HTTP adapter with controllable clock
    now = [int(time.time())]
    service = TicketService(db_path, clock=lambda: now[0])
    server = create_server(service, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port

    try:
        # Module 5 (web static assets served by server)
        for asset, expected_ct in (
            ("/", "text/html"),
            ("/app.js", "text/javascript"),
            ("/style.css", "text/css"),
        ):
            st, hdrs, body = _http_call(port, method="GET", path=asset)
            assert st == 200 and expected_ct in hdrs["Content-Type"] and len(body) > 0

        # Participants alice, bob, carol log in over HTTP cookies
        alice_ck, alice_info = _login_cookie(port, "alice")
        bob_ck, _ = _login_cookie(port, "bob")
        carol_ck, _ = _login_cookie(port, "carol")
        checker_ck, _ = _login_cookie(port, "checker")
        org_ck, _ = _login_cookie(port, "organizer")
        admin_ck, _ = _login_cookie(port, "admin")
        assert alice_info["user"]["role"] == "participant"

        # Discover seeded event and ticket (capacity = 2)
        st, _, raw = _http_call(port, "events", {}, cookie=alice_ck)
        assert st == 200
        events = json.loads(raw)["events"]
        assert len(events) == 1
        event = events[0]
        session = event["sessions"][0]
        ticket_id = session["tickets"][0]["id"]

        # alice & bob register -> registered; carol registers -> waiting
        r_alice = json.loads(
            _http_call(
                port,
                "register",
                {"ticket_id": ticket_id, "request_key": "int-a", "waitlist": True},
                cookie=alice_ck,
            )[2]
        )
        r_bob = json.loads(
            _http_call(
                port,
                "register",
                {"ticket_id": ticket_id, "request_key": "int-b", "waitlist": True},
                cookie=bob_ck,
            )[2]
        )
        r_carol = json.loads(
            _http_call(
                port,
                "register",
                {"ticket_id": ticket_id, "request_key": "int-c", "waitlist": True},
                cookie=carol_ck,
            )[2]
        )
        assert r_alice["registration"]["status"] == "registered"
        assert r_bob["registration"]["status"] == "registered"
        assert r_carol["registration"]["status"] == "waiting"

        # alice cancels -> carol automatically promoted to registered + receives notification
        st, _, raw = _http_call(
            port,
            "cancel_registration",
            {"id": r_alice["registration"]["id"]},
            cookie=alice_ck,
        )
        assert st == 200 and json.loads(raw)["ok"]

        carol_regs = json.loads(_http_call(port, "registrations", {}, cookie=carol_ck)[2])[
            "registrations"
        ]
        assert carol_regs[0]["status"] == "registered"
        carol_notes = json.loads(_http_call(port, "notifications", {}, cookie=carol_ck)[2])[
            "notifications"
        ]
        assert any("递补成功" in n["message"] for n in carol_notes)
        deliver = json.loads(
            _http_call(port, "deliver", {"id": carol_notes[0]["id"]}, cookie=carol_ck)[2]
        )
        assert deliver["ok"] and deliver["delivery_status"] == "delivered"

        # Advance clock into check-in window (+25h; sessions expire after 8h so re-login)
        now[0] = session["starts"] + 60
        checker_ck, _ = _login_cookie(port, "checker")
        checkin_res = json.loads(
            _http_call(
                port,
                "checkin",
                {"credential": carol_regs[0]["credential"]},
                cookie=checker_ck,
            )[2]
        )
        assert checkin_res["ok"] and checkin_res["counted"] is True

        # Module 5 (background maintain lifecycle): advance past session ends
        now[0] = session["ends"] + 10
        service.maintain()
        org_ck, _ = _login_cookie(port, "organizer")
        admin_ck, _ = _login_cookie(port, "admin")

        # Organizer verifies statistics (1 checked, 1 absent -> 50% attendance) & CSV export
        stats = json.loads(
            _http_call(port, "statistics", {"event_id": event["id"]}, cookie=org_ck)[2]
        )
        assert stats["ok"]
        t_stat = stats["tickets"][0]
        assert t_stat["counts"].get("checked") == 1
        assert t_stat["counts"].get("absent") == 1
        assert t_stat["attendance"] == 0.5

        exported = json.loads(
            _http_call(port, "export", {"event_id": event["id"]}, cookie=org_ck)[2]
        )
        assert exported["ok"] and exported["count"] == 3

        # Admin verifies global summary & audit logs
        summary = json.loads(_http_call(port, "summary", {}, cookie=admin_ck)[2])
        assert summary["ok"] and summary["events"] == 1 and summary["checkins"] == 1
        logs = json.loads(_http_call(port, "logs", {"operation": "promote"}, cookie=admin_ck)[2])
        assert logs["ok"] and len(logs["logs"]) >= 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
