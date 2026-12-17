"""Lab 4 Unit Tests: boundary & branch coverage for core sub-features and defect regressions."""

import http.client
import json
import threading
from pathlib import Path

import pytest

from ticketing.database import connect, initialize, password_hash, password_matches
from ticketing.server import create_server
from ticketing.service import BusinessError, TicketService, require


@pytest.fixture()
def env(tmp_path):
    """Create an isolated TicketService with seeded organizer, admin, checker and participants."""
    db_path = tmp_path / "unit.db"
    now = [1000]
    svc = TicketService(db_path, clock=lambda: now[0])
    encoded = password_hash("UnitPass-2026")
    tokens = {}
    with connect(db_path) as db:
        for account, role in [
            ("org1", "organizer"),
            ("admin1", "admin"),
            ("checker1", "checker"),
            ("u1", "participant"),
            ("u2", "participant"),
            ("u3", "participant"),
        ]:
            uid = db.execute(
                "INSERT INTO users(account,password,role) VALUES(?,?,?)",
                (account, encoded, role),
            ).lastrowid
            tok = f"tok-{account}"
            db.execute("INSERT INTO auth_sessions VALUES(?,?,?)", (tok, uid, 100000))
            tokens[account] = tok
    # Create & publish a standard event/session/ticket (capacity=1)
    ev = svc.call(
        tokens["org1"],
        "save_event",
        {"title": "单元测试峰会", "city": "南京", "category": "技术", "description": "边界测试"},
    )["id"]
    sess = svc.call(
        tokens["org1"],
        "save_session",
        {
            "event_id": ev,
            "name": "主会场",
            "opens": 900,
            "closes": 1100,
            "starts": 1200,
            "ends": 1300,
        },
    )["id"]
    tkt = svc.call(
        tokens["org1"],
        "save_ticket",
        {"session_id": sess, "name": "标准票", "capacity": 1},
    )["id"]
    svc.call(tokens["org1"], "submit", {"id": ev})
    svc.call(
        tokens["admin1"], "review", {"id": ev, "decision": "approve", "reason": "通过"}
    )
    svc.call(tokens["org1"], "grant", {"session_id": sess, "account": "checker1"})
    return {
        "svc": svc,
        "tokens": tokens,
        "now": now,
        "event_id": ev,
        "session_id": sess,
        "ticket_id": tkt,
        "db_path": db_path,
    }


def test_unit_01_require_helper_passes_and_raises():
    require(True, "should not raise", 400)
    with pytest.raises(BusinessError) as exc:
        require(False, "invalid input", 400)
    assert exc.value.status == 400
    assert "invalid input" in str(exc.value)


def test_unit_02_password_hash_unique_salts_and_verify():
    h1 = password_hash("Secret#2026")
    h2 = password_hash("Secret#2026")
    assert h1 != h2
    assert password_matches("Secret#2026", h1) is True
    assert password_matches("Wrong#2026", h1) is False


def test_unit_03_password_matches_malformed_hash_safe():
    """Defect #2 regression: malformed stored hash must return False, not raise ValueError."""
    assert password_matches("any", "no-colon-here") is False
    assert password_matches("any", "a:b:c") is False
    assert password_matches("any", "") is False


def test_unit_04_register_exact_open_and_close_boundaries(env):
    svc, tok, tkt, now = env["svc"], env["tokens"], env["ticket_id"], env["now"]
    now[0] = 899  # 1s before opens
    r_before = svc.call(
        tok["u1"], "register", {"ticket_id": tkt, "request_key": "k-before", "waitlist": False}
    )
    assert not r_before["ok"] and r_before["status"] == 409

    now[0] = 900  # exact opens
    r_open = svc.call(
        tok["u1"], "register", {"ticket_id": tkt, "request_key": "k-open", "waitlist": False}
    )
    assert r_open["ok"] and r_open["registration"]["status"] == "registered"

    now[0] = 1100  # exact closes (half-open [opens, closes))
    r_close = svc.call(
        tok["u2"], "register", {"ticket_id": tkt, "request_key": "k-close", "waitlist": True}
    )
    assert not r_close["ok"]


def test_unit_05_register_full_without_waitlist_rejected_and_with_waitlist_queued(env):
    svc, tok, tkt = env["svc"], env["tokens"], env["ticket_id"]
    r1 = svc.call(
        tok["u1"], "register", {"ticket_id": tkt, "request_key": "k1", "waitlist": False}
    )
    assert r1["ok"] and r1["registration"]["status"] == "registered"

    r2_no = svc.call(
        tok["u2"], "register", {"ticket_id": tkt, "request_key": "k2-no", "waitlist": False}
    )
    assert not r2_no["ok"] and "候补" in r2_no["error"]

    r2_yes = svc.call(
        tok["u2"], "register", {"ticket_id": tkt, "request_key": "k2-yes", "waitlist": True}
    )
    assert r2_yes["ok"] and r2_yes["registration"]["status"] == "waiting"


def test_unit_06_cancel_triggers_fifo_waitlist_promotion(env):
    svc, tok, tkt = env["svc"], env["tokens"], env["ticket_id"]
    r1 = svc.call(tok["u1"], "register", {"ticket_id": tkt, "request_key": "c1", "waitlist": True})
    r2 = svc.call(tok["u2"], "register", {"ticket_id": tkt, "request_key": "c2", "waitlist": True})
    r3 = svc.call(tok["u3"], "register", {"ticket_id": tkt, "request_key": "c3", "waitlist": True})
    assert r2["registration"]["status"] == "waiting"
    assert r3["registration"]["status"] == "waiting"

    cancel = svc.call(tok["u1"], "cancel_registration", {"id": r1["registration"]["id"]})
    assert cancel["ok"]

    u2_regs = svc.call(tok["u2"], "registrations")["registrations"]
    u3_regs = svc.call(tok["u3"], "registrations")["registrations"]
    assert u2_regs[0]["status"] == "registered"
    assert u3_regs[0]["status"] == "waiting"


def test_unit_07_waitlist_invalid_type_and_negative_ticket_id(env):
    svc, tok = env["svc"], env["tokens"]
    r_bool = svc.call(
        tok["u1"], "register", {"ticket_id": env["ticket_id"], "request_key": "t1", "waitlist": 1}
    )
    assert not r_bool["ok"] and r_bool["status"] == 400

    r_neg = svc.call(
        tok["u1"], "register", {"ticket_id": 0, "request_key": "t2", "waitlist": False}
    )
    assert not r_neg["ok"] and r_neg["status"] == 400


def test_unit_08_whitespace_request_key_not_cached_in_idempotency(env):
    """Defect #4 regression: whitespace-only request_key must not be persisted in idempotency."""
    svc, tok, tkt, db_path = env["svc"], env["tokens"], env["ticket_id"], env["db_path"]
    res = svc.call(
        tok["u1"], "register", {"ticket_id": tkt, "request_key": "   ", "waitlist": False}
    )
    assert not res["ok"] and res["status"] == 400
    with connect(db_path) as db:
        cnt = db.execute("SELECT count(*) FROM idempotency WHERE request_key='   '").fetchone()[0]
    assert cnt == 0


def test_unit_09_save_event_falsy_zero_id_rejected(env):
    """Defect #3 regression: passing id=0 to save_event must be rejected (400), not insert new row."""
    svc, tok, db_path = env["svc"], env["tokens"], env["db_path"]
    with connect(db_path) as db:
        before = db.execute("SELECT count(*) FROM events").fetchone()[0]
    res = svc.call(
        tok["org1"],
        "save_event",
        {"id": 0, "title": "不应新建", "city": "南京", "category": "技术", "description": "x"},
    )
    assert not res["ok"] and res["status"] == 400
    with connect(db_path) as db:
        after = db.execute("SELECT count(*) FROM events").fetchone()[0]
    assert after == before


def test_unit_10_save_session_and_ticket_falsy_zero_id_rejected(env):
    """Defect #3 regression: passing id=0 to save_session / save_ticket must return 400."""
    svc, tok = env["svc"], env["tokens"]
    r_sess = svc.call(
        tok["org1"],
        "save_session",
        {
            "id": 0,
            "event_id": env["event_id"],
            "name": "错误场次",
            "opens": 900,
            "closes": 1100,
            "starts": 1200,
            "ends": 1300,
        },
    )
    assert not r_sess["ok"] and r_sess["status"] == 400

    r_tkt = svc.call(
        tok["org1"],
        "save_ticket",
        {"id": 0, "session_id": env["session_id"], "name": "错误票", "capacity": 5},
    )
    assert not r_tkt["ok"] and r_tkt["status"] == 400


def test_unit_11_checkin_window_and_idempotent_recheck(env):
    svc, tok, tkt, now = env["svc"], env["tokens"], env["ticket_id"], env["now"]
    reg = svc.call(tok["u1"], "register", {"ticket_id": tkt, "request_key": "ck1", "waitlist": False})
    cred = reg["registration"]["credential"]

    now[0] = 1199  # before starts
    early = svc.call(tok["checker1"], "checkin", {"credential": cred})
    assert not early["ok"]

    now[0] = 1200  # exact starts
    ok = svc.call(tok["checker1"], "checkin", {"credential": cred})
    assert ok["ok"] and ok["counted"] is True

    again = svc.call(tok["checker1"], "checkin", {"credential": cred})
    assert again["ok"] and again["counted"] is False


def test_unit_12_checkin_invalid_credential_and_ungranted_checker(env):
    svc, tok, tkt, now = env["svc"], env["tokens"], env["ticket_id"], env["now"]
    reg = svc.call(tok["u1"], "register", {"ticket_id": tkt, "request_key": "ck2", "waitlist": False})
    cred = reg["registration"]["credential"]

    missing = svc.call(tok["checker1"], "checkin", {"credential": "non-existent-cred"})
    assert not missing["ok"] and missing["status"] == 404

    svc.call(
        tok["org1"],
        "grant",
        {"session_id": env["session_id"], "account": "checker1", "revoke": True},
    )
    now[0] = 1205
    denied = svc.call(tok["checker1"], "checkin", {"credential": cred})
    assert not denied["ok"] and denied["status"] == 403


def test_unit_13_maintain_expires_waiting_absent_and_ends_event(env):
    svc, tok, tkt, now = env["svc"], env["tokens"], env["ticket_id"], env["now"]
    svc.call(tok["u1"], "register", {"ticket_id": tkt, "request_key": "m1", "waitlist": True})
    svc.call(tok["u2"], "register", {"ticket_id": tkt, "request_key": "m2", "waitlist": True})

    now[0] = 1100  # closes reached -> u2 waiting expires
    svc.maintain()
    assert svc.call(tok["u2"], "registrations")["registrations"][0]["status"] == "expired"

    now[0] = 1300  # ends reached -> u1 registered becomes absent, event becomes ended
    svc.maintain()
    assert svc.call(tok["u1"], "registrations")["registrations"][0]["status"] == "absent"
    stats = svc.call(tok["org1"], "statistics", {"event_id": env["event_id"]})
    assert stats["ok"] and stats["tickets"][0]["attendance"] == 0.0


def test_unit_14_deliver_notification_retry_and_idempotency(env):
    svc, tok, tkt = env["svc"], env["tokens"], env["ticket_id"]
    svc.call(tok["u1"], "register", {"ticket_id": tkt, "request_key": "n1", "waitlist": False})
    nid = svc.call(tok["u1"], "notifications")["notifications"][0]["id"]

    fail = svc.call(tok["u1"], "deliver", {"id": nid, "simulate_failure": True})
    assert fail["ok"] and fail["delivery_status"] == "failed"

    ok = svc.call(tok["u1"], "deliver", {"id": nid, "simulate_failure": False})
    assert ok["ok"] and ok["delivery_status"] == "delivered"

    repeat = svc.call(tok["u1"], "deliver", {"id": nid})
    assert repeat["ok"] and "无需重复" in repeat["message"]


def test_unit_15_malformed_cookie_header_handled_gracefully(tmp_path):
    """Defect #1 regression: malformed Cookie header must not crash HTTP handler."""
    svc = TicketService(tmp_path / "cookie.db")
    server = create_server(svc, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        headers = {
            "Content-Type": "application/json",
            "X-Ticketing-Client": "local-ui",
            "Cookie": "bad[cookie]=1; ;;;",
        }
        conn.request("POST", "/api", json.dumps({"action": "me", "data": {}}), headers)
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
        conn.close()
        assert resp.status == 401
        assert body["ok"] is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_unit_16_export_csv_formula_injection_neutralized(env):
    svc, tok, tkt, db_path = env["svc"], env["tokens"], env["ticket_id"], env["db_path"]
    with connect(db_path) as db:
        db.execute("UPDATE users SET account='=CMD()' WHERE account='u1'")
    svc.call(tok["u1"], "register", {"ticket_id": tkt, "request_key": "csv1", "waitlist": False})
    exported = svc.call(tok["org1"], "export", {"event_id": env["event_id"]})
    assert exported["ok"] and exported["count"] == 1
    assert "'=CMD()" in exported["csv"]
