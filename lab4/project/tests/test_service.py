"""Behavioral tests using isolated real SQLite databases and concurrent calls."""

import csv
import io
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from ticketing.database import connect, password_hash
from ticketing.service import TicketService


class ServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.encoded = password_hash("test-pass-2026")

    def setUp(self):
        test_root = Path(__file__).resolve().parents[1] / "data"
        test_root.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=test_root)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "test.db"
        self.now = 1000
        self.service = TicketService(self.path, lambda: self.now)
        self.tokens = {}
        with closing(connect(self.path)) as db:
            for name, role in [
                ("org", "organizer"),
                ("other", "organizer"),
                ("admin", "admin"),
                ("check", "checker"),
                ("check2", "checker"),
            ]:
                self.tokens[name] = self.add_user(db, name, role)
            for index in range(25):
                name = f"p{index}"
                self.tokens[name] = self.add_user(db, name, "participant")
        self.event, self.session, self.ticket = self.new_event()

    def add_user(self, db, name, role):
        identifier = db.execute(
            "INSERT INTO users(account,password,role) VALUES(?,?,?)", (name, self.encoded, role)
        ).lastrowid
        token = f"token-{name}"
        db.execute("INSERT INTO auth_sessions VALUES(?,?,?)", (token, identifier, 100000))
        return token

    def call(self, actor_name, action, **data):
        return self.service.call(self.tokens.get(actor_name), action, data)

    def success(self, result):
        self.assertTrue(result["ok"], result)
        return result

    def new_event(self, capacity=1, owner="org"):
        event = self.success(
            self.call(
                owner,
                "save_event",
                title="测试活动",
                city="南京",
                category="技术",
                description="测试说明",
            )
        )["id"]
        session = self.success(
            self.call(
                owner,
                "save_session",
                event_id=event,
                name="第一场",
                opens=900,
                closes=1100,
                starts=1200,
                ends=1300,
            )
        )["id"]
        ticket = self.success(
            self.call(owner, "save_ticket", session_id=session, name="普通票", capacity=capacity)
        )["id"]
        self.success(self.call(owner, "submit", id=event))
        self.success(self.call("admin", "review", id=event, decision="approve", reason="通过"))
        self.success(self.call(owner, "grant", session_id=session, account="check"))
        return event, session, ticket

    def register(self, user="p0", key="request", ticket=None, waitlist=True):
        return self.call(
            user, "register", ticket_id=ticket or self.ticket, request_key=key, waitlist=waitlist
        )

    def scalar(self, sql, params=()):
        with closing(connect(self.path)) as db:
            return db.execute(sql, params).fetchone()[0]

    def test_twenty_people_compete_for_last_place(self):
        with ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(lambda i: self.register(f"p{i}", str(i)), range(20)))
        self.assertTrue(all(result["ok"] for result in results), results)
        self.assertEqual(
            self.scalar("SELECT count(*) FROM registrations WHERE status='registered'"), 1
        )
        self.assertEqual(
            self.scalar("SELECT count(*) FROM registrations WHERE status='waiting'"), 19
        )

    def test_same_person_concurrent_distinct_keys(self):
        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(lambda i: self.register(key=str(i)), range(10)))
        self.assertEqual(sum(result["ok"] for result in results), 1)
        self.assertEqual(self.scalar("SELECT count(*) FROM registrations"), 1)

    def test_idempotency_and_changed_payload(self):
        original = self.success(self.register())
        self.assertEqual(self.register(), original)
        self.assertFalse(self.register(waitlist=False)["ok"])
        self.assertEqual(self.scalar("SELECT count(*) FROM registrations"), 1)
        self.success(self.call("p0", "cancel_registration", id=original["registration"]["id"]))
        self.assertEqual(self.register(), original)  # first response, not current state
        self.success(self.register(key="new-request"))

    def test_rejected_request_is_cached(self):
        self.now = 899
        rejected = self.register()
        self.assertFalse(rejected["ok"])
        self.now = 1000
        self.assertEqual(self.register(), rejected)
        self.success(self.register(key="new"))

    def test_fifo_promotion_and_deadline(self):
        first = self.success(self.register())["registration"]
        second = self.success(self.register("p1"))["registration"]
        third = self.success(self.register("p2"))["registration"]
        self.success(self.call("p0", "cancel_registration", id=first["id"]))
        self.assertEqual(
            self.scalar("SELECT status FROM registrations WHERE id=?", (second["id"],)),
            "registered",
        )
        self.now = 1100
        self.success(self.call("p1", "cancel_registration", id=second["id"]))
        self.assertEqual(
            self.scalar("SELECT status FROM registrations WHERE id=?", (third["id"],)), "expired"
        )
        self.assertFalse(self.register("p3")["ok"])
        self.assertEqual(
            self.scalar("SELECT count(*) FROM registrations WHERE status='registered'"), 0
        )

    def test_just_before_and_exact_open_and_close(self):
        self.now = 899
        self.assertFalse(self.register(key="early")["ok"])
        self.now = 900
        self.success(self.register(key="open"))
        self.now = 1099
        self.success(self.register("p1"))
        self.now = 1100
        self.assertFalse(self.register("p2")["ok"])

    def test_checkin_permissions_window_and_idempotency(self):
        registration = self.success(self.register())["registration"]
        self.assertFalse(
            self.call("check2", "checkin", credential=registration["credential"])["ok"]
        )
        self.assertFalse(self.call("check", "checkin", credential=registration["credential"])["ok"])
        self.now = 1200
        self.assertTrue(
            self.success(self.call("check", "checkin", credential=registration["credential"]))[
                "counted"
            ]
        )
        self.assertFalse(
            self.success(self.call("check", "checkin", credential=registration["credential"]))[
                "counted"
            ]
        )
        self.assertEqual(self.scalar("SELECT count(*) FROM checkins"), 1)
        self.assertFalse(self.call("p0", "cancel_registration", id=registration["id"])["ok"])

    def test_invalid_registration_states_cannot_checkin(self):
        registered = self.success(self.register())["registration"]
        waiting = self.success(self.register("p1"))["registration"]
        self.success(self.call("p0", "cancel_registration", id=registered["id"]))
        self.now = 1200
        self.assertFalse(self.call("check", "checkin", credential=registered["credential"])["ok"])
        self.success(self.call("check", "checkin", credential=waiting["credential"]))

    def test_absence_and_attendance(self):
        event, _, ticket = self.new_event(capacity=2)
        first = self.success(self.register(ticket=ticket))["registration"]
        self.success(self.register("p1", ticket=ticket))
        self.now = 1200
        self.success(self.call("check", "checkin", credential=first["credential"]))
        self.now = 1300
        stats = self.success(self.call("org", "statistics", event_id=event))["tickets"][0]
        self.assertEqual(stats["counts"], {"absent": 1, "checked": 1})
        self.assertEqual(stats["attendance"], 0.5)
        self.assertFalse(self.register("p2", ticket=ticket)["ok"])

    def test_cancel_event_preserves_checkin(self):
        event, _, ticket = self.new_event(capacity=2)
        checked = self.success(self.register(ticket=ticket))["registration"]
        registered = self.success(self.register("p1", ticket=ticket))["registration"]
        self.success(self.register("p2", ticket=ticket))
        self.now = 1200
        self.success(self.call("check", "checkin", credential=checked["credential"]))
        self.success(self.call("admin", "cancel_event", id=event))
        self.assertEqual(
            self.scalar("SELECT status FROM registrations WHERE id=?", (checked["id"],)), "checked"
        )
        self.assertEqual(
            self.scalar("SELECT status FROM registrations WHERE id=?", (registered["id"],)),
            "event_cancelled",
        )
        self.assertFalse(self.call("check", "checkin", credential=checked["credential"])["ok"])

    def test_cancel_event_races_registration(self):
        with ThreadPoolExecutor(max_workers=20) as pool:
            futures = [pool.submit(self.register, f"p{i}", str(i)) for i in range(19)]
            futures.append(pool.submit(self.call, "admin", "cancel_event", id=self.event))
            results = [future.result() for future in futures]
        self.assertTrue(results[-1]["ok"])
        self.assertEqual(
            self.scalar(
                "SELECT count(*) FROM registrations WHERE status IN ('registered','waiting')"
            ),
            0,
        )
        self.assertFalse(self.register("p20")["ok"])

    def test_ownership_and_role_checks(self):
        self.assertEqual(
            self.call(
                "other",
                "save_event",
                id=self.event,
                title="x",
                city="x",
                category="x",
                description="x",
            )["status"],
            403,
        )
        for action, data in [
            ("export", {"event_id": self.event}),
            ("statistics", {"event_id": self.event}),
            ("cancel_event", {"id": self.event}),
            ("roster", {"event_id": self.event}),
        ]:
            self.assertEqual(self.call("other", action, **data)["status"], 403)
        self.assertEqual(self.call("p0", "export", event_id=self.event)["status"], 403)
        self.assertEqual(self.call("p0", "summary")["status"], 403)
        self.assertEqual(self.call("org", "logs")["status"], 403)
        registration = self.success(self.register())["registration"]
        self.assertEqual(
            self.call("p1", "cancel_registration", id=registration["id"])["status"], 403
        )

    def test_review_rejection_reapproval_and_pause(self):
        self.success(
            self.call(
                "org",
                "save_event",
                id=self.event,
                title="新标题",
                city="南京",
                category="技术",
                description="修改",
            )
        )
        self.assertFalse(self.register()["ok"])
        self.success(
            self.call("admin", "review", id=self.event, decision="reject", reason="补充信息")
        )
        self.success(self.call("org", "submit", id=self.event))
        self.success(self.call("admin", "review", id=self.event, decision="approve", reason="通过"))
        self.success(self.register(key="after-review"))

    def test_capacity_floor_and_new_places_promote_on_review(self):
        self.success(self.register())
        self.success(self.register("p1"))
        self.assertFalse(
            self.call(
                "org",
                "save_ticket",
                id=self.ticket,
                session_id=self.session,
                name="普通",
                capacity=0,
            )["ok"]
        )
        self.success(
            self.call(
                "org",
                "save_ticket",
                id=self.ticket,
                session_id=self.session,
                name="普通",
                capacity=2,
            )
        )
        self.success(self.call("admin", "review", id=self.event, decision="approve", reason="扩容"))
        self.assertEqual(
            self.scalar("SELECT count(*) FROM registrations WHERE status='registered'"), 2
        )
        self.assertFalse(
            self.call(
                "org",
                "save_ticket",
                id=self.ticket,
                session_id=self.session,
                name="普通",
                capacity=1,
            )["ok"]
        )

    def test_notification_failure_does_not_rollback_registration(self):
        registration = self.success(self.register())["registration"]
        notice = self.success(self.call("p0", "notifications"))["notifications"][0]
        self.assertEqual(
            self.success(self.call("p0", "deliver", id=notice["id"], simulate_failure=True))[
                "delivery_status"
            ],
            "failed",
        )
        self.assertEqual(
            self.scalar("SELECT status FROM registrations WHERE id=?", (registration["id"],)),
            "registered",
        )
        self.assertEqual(self.call("p1", "deliver", id=notice["id"])["status"], 403)
        self.assertEqual(
            self.success(self.call("p0", "deliver", id=notice["id"]))["delivery_status"],
            "delivered",
        )

    def test_filtered_csv_and_export_failure(self):
        self.success(self.register())
        self.success(self.register("p1"))
        result = self.success(self.call("org", "export", event_id=self.event, status="waiting"))
        parsed = list(csv.reader(io.StringIO(result["csv"].lstrip("\ufeff"))))
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[1][1], "p1")
        self.service.fault_hook = self.fail_at("export.after_build")
        failed = self.call("org", "export", event_id=self.event)
        self.assertFalse(failed["ok"])
        self.assertNotIn("csv", failed)
        self.assertEqual(
            self.scalar(
                "SELECT count(*) FROM audit_logs WHERE operation='export' AND result LIKE '技术失败%'"
            ),
            1,
        )

    @staticmethod
    def fail_at(point):
        def hook(current):
            if current == point:
                raise RuntimeError("injected write failure")

        return hook

    def test_registration_fault_rolls_back_and_retry_succeeds(self):
        self.service.fault_hook = self.fail_at("register.after_record")
        self.assertEqual(self.register()["status"], 500)
        for table in ("registrations", "notifications", "idempotency"):
            self.assertEqual(self.scalar(f"SELECT count(*) FROM {table}"), 0)
        self.service.fault_hook = lambda _: None
        self.success(self.register())

    def test_cancel_and_promotion_faults_rollback_together(self):
        first = self.success(self.register())["registration"]
        self.success(self.register("p1"))
        for point in ("cancel.after_record", "promote.after_record"):
            with self.subTest(point=point):
                self.service.fault_hook = self.fail_at(point)
                self.assertEqual(
                    self.call("p0", "cancel_registration", id=first["id"])["status"], 500
                )
                self.assertEqual(
                    self.scalar("SELECT status FROM registrations WHERE id=?", (first["id"],)),
                    "registered",
                )
                self.assertEqual(
                    self.scalar("SELECT count(*) FROM registrations WHERE status='waiting'"), 1
                )

    def test_checkin_fault_rolls_back_both_records(self):
        registration = self.success(self.register())["registration"]
        self.now = 1200
        self.service.fault_hook = self.fail_at("checkin.after_record")
        self.assertEqual(
            self.call("check", "checkin", credential=registration["credential"])["status"], 500
        )
        self.assertEqual(self.scalar("SELECT count(*) FROM checkins"), 0)
        self.assertEqual(self.scalar("SELECT status FROM registrations"), "registered")

    def test_event_cancel_fault_rolls_back(self):
        self.success(self.register())
        self.service.fault_hook = self.fail_at("cancel_event.after_records")
        self.assertEqual(self.call("admin", "cancel_event", id=self.event)["status"], 500)
        self.assertEqual(
            self.scalar("SELECT status FROM events WHERE id=?", (self.event,)), "published"
        )
        self.assertEqual(self.scalar("SELECT status FROM registrations"), "registered")

    def test_login_signup_expiry_logout_and_restart(self):
        self.assertFalse(
            self.service.call(None, "login", {"account": "p0", "password": "wrong"})["ok"]
        )
        self.success(
            self.service.call(
                None, "signup", {"account": "New", "password": "long-password", "role": "admin"}
            )
        )
        self.assertFalse(
            self.service.call(None, "signup", {"account": "NEW", "password": "long-password"})["ok"]
        )
        login = self.success(
            self.service.call(None, "login", {"account": "new", "password": "long-password"})
        )
        self.assertEqual(login["user"]["role"], "participant")
        self.success(self.register())
        restarted = TicketService(self.path, lambda: self.now)
        self.assertEqual(
            len(restarted.call(self.tokens["p0"], "registrations")["registrations"]), 1
        )
        self.success(restarted.call(login["token"], "logout"))
        self.assertEqual(restarted.call(login["token"], "me")["status"], 401)
        self.now = 100001
        self.assertEqual(self.call("p0", "me")["status"], 401)

    def test_search_combination_and_unknown_action(self):
        self.assertEqual(
            len(
                self.success(
                    self.call(
                        "p0",
                        "events",
                        keyword="测试",
                        city="南京",
                        category="技术",
                        **{"from": 1200, "to": 1200},
                    )
                )["events"]
            ),
            1,
        )
        self.assertEqual(self.success(self.call("p0", "events", city="北京"))["events"], [])
        self.assertEqual(self.call("p0", "__dict__")["status"], 404)

    def test_discovery_hides_finished_events_before_maintenance(self):
        self.now = 1300
        self.assertEqual(self.success(self.call("p0", "events"))["events"], [])
        # A read must not need the expiry writer to prevent expired discovery.
        self.assertEqual(
            self.scalar("SELECT status FROM events WHERE id=?", (self.event,)), "published"
        )
        self.service.maintain()
        self.assertEqual(
            self.scalar("SELECT status FROM events WHERE id=?", (self.event,)), "ended"
        )

    def test_same_request_concurrent_retries(self):
        with ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(lambda _: self.register(), range(20)))
        self.assertTrue(all(result == results[0] for result in results))
        self.assertEqual(self.scalar("SELECT count(*) FROM registrations"), 1)
        self.assertEqual(self.scalar("SELECT count(*) FROM notifications"), 1)

    def test_cancel_event_races_checkin(self):
        registration = self.success(self.register())["registration"]
        self.now = 1200
        with ThreadPoolExecutor(max_workers=2) as pool:
            check = pool.submit(
                self.call, "check", "checkin", credential=registration["credential"]
            )
            cancel = pool.submit(self.call, "admin", "cancel_event", id=self.event)
            checked, cancelled = check.result(), cancel.result()
        self.success(cancelled)
        status = self.scalar("SELECT status FROM registrations")
        self.assertIn(status, ("checked", "event_cancelled"))
        self.assertEqual(self.scalar("SELECT count(*) FROM checkins"), int(checked["ok"]))
        self.assertFalse(self.call("check", "checkin", credential=registration["credential"])["ok"])

    def test_cancel_event_races_release_and_promotion(self):
        registration = self.success(self.register())["registration"]
        self.success(self.register("p1"))
        with ThreadPoolExecutor(max_workers=2) as pool:
            release = pool.submit(self.call, "p0", "cancel_registration", id=registration["id"])
            cancel = pool.submit(self.call, "admin", "cancel_event", id=self.event)
            release.result()
            self.success(cancel.result())
        self.assertEqual(
            self.scalar(
                "SELECT count(*) FROM registrations WHERE status IN ('waiting','registered')"
            ),
            0,
        )

    def test_database_abort_rolls_back_registration(self):
        with closing(connect(self.path)) as db:
            db.execute(
                "CREATE TRIGGER fail_notice BEFORE INSERT ON notifications "
                "BEGIN SELECT RAISE(ABORT,'simulated disk write failure'); END"
            )
        self.assertEqual(self.register()["status"], 500)
        self.assertEqual(self.scalar("SELECT count(*) FROM registrations"), 0)
        self.assertEqual(self.scalar("SELECT count(*) FROM idempotency"), 0)

    def test_database_abort_rolls_back_cancel_promotion_and_checkin(self):
        registered = self.success(self.register())["registration"]
        waiting = self.success(self.register("p1"))["registration"]
        for blocked_status in ("cancelled", "registered", "checked"):
            with self.subTest(blocked_status=blocked_status):
                with closing(connect(self.path)) as db:
                    db.execute("DROP TRIGGER IF EXISTS fail_update")
                    db.execute(
                        f"CREATE TRIGGER fail_update BEFORE UPDATE ON registrations "
                        f"WHEN NEW.status='{blocked_status}' "
                        "BEGIN SELECT RAISE(ABORT,'simulated write failure'); END"
                    )
                if blocked_status == "checked":
                    self.now = 1200
                    result = self.call("check", "checkin", credential=registered["credential"])
                else:
                    result = self.call("p0", "cancel_registration", id=registered["id"])
                self.assertEqual(result["status"], 500)
                self.assertEqual(
                    self.scalar("SELECT status FROM registrations WHERE id=?", (registered["id"],)),
                    "registered",
                )
                self.assertEqual(
                    self.scalar("SELECT status FROM registrations WHERE id=?", (waiting["id"],)),
                    "waiting",  # technical rollback restores the entire pre-call snapshot
                )
                self.assertEqual(self.scalar("SELECT count(*) FROM checkins"), 0)

    def test_database_rejects_ticket_session_mismatch(self):
        _, second_session, _ = self.new_event()
        with closing(connect(self.path)) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "INSERT INTO registrations(user_id,session_id,ticket_id,status,credential,created) "
                    "VALUES(1,?,?,'registered','bad-ref',1000)",
                    (second_session, self.ticket),
                )


if __name__ == "__main__":
    unittest.main()
