"""Explicit demo initialization; never overwrite an existing account or event."""

import time
from contextlib import closing

from .database import connect, password_hash
from .service import TicketService

DEMO_PASSWORD = "Lab3-demo-2026"
DEMO_ACCOUNTS = {
    "alice": "participant",
    "bob": "participant",
    "carol": "participant",
    "organizer": "organizer",
    "other_org": "organizer",
    "checker": "checker",
    "other_checker": "checker",
    "admin": "admin",
}


def seed_demo(path):
    service = TicketService(path)
    with closing(connect(path)) as db:
        for account, role in DEMO_ACCOUNTS.items():
            if not db.execute("SELECT 1 FROM users WHERE account=?", (account,)).fetchone():
                db.execute(
                    "INSERT INTO users(account,password,role) VALUES(?,?,?)",
                    (account, password_hash(DEMO_PASSWORD), role),
                )
        if db.execute("SELECT 1 FROM events").fetchone():
            return
    now = int(time.time())
    organizer = service.call(None, "login", {"account": "organizer", "password": DEMO_PASSWORD})[
        "token"
    ]
    admin = service.call(None, "login", {"account": "admin", "password": DEMO_PASSWORD})["token"]
    event = service.call(
        organizer,
        "save_event",
        {
            "title": "校园创意交流夜",
            "city": "南京",
            "category": "文化交流",
            "description": "分享项目、认识伙伴。免费报名，满额可候补。演示数据可直接操作。",
        },
    )["id"]
    session = service.call(
        organizer,
        "save_session",
        {
            "event_id": event,
            "name": "主会场",
            "opens": now - 3600,
            "closes": now + 86400,
            "starts": now + 90000,
            "ends": now + 97200,
        },
    )["id"]
    service.call(organizer, "save_ticket", {"session_id": session, "name": "普通席", "capacity": 2})
    service.call(organizer, "grant", {"session_id": session, "account": "checker"})
    service.call(organizer, "submit", {"id": event})
    service.call(
        admin, "review", {"id": event, "decision": "approve", "reason": "演示活动审核通过"}
    )
    for token in (organizer, admin):
        service.call(token, "logout")
