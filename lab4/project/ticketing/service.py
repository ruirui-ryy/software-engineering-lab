"""Application services: authorization and state changes share a transaction."""

import csv
import io
import json
import secrets
import sqlite3
import time
from contextlib import closing

from .database import connect, initialize, password_hash, password_matches


class BusinessError(Exception):
    """A user-visible rejection; no partial business changes are committed."""

    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def require(condition, message, status=409):
    if not condition:
        raise BusinessError(message, status)


def rows(cursor):
    return [dict(row) for row in cursor.fetchall()]


class TicketService:
    """One connection per call; BEGIN IMMEDIATE coordinates all writers.

    fault_hook is an in-process test seam, never exposed by the HTTP adapter.
    clock is injectable so tests can reproduce exact deadline boundaries.
    """

    def __init__(self, path, clock=None, fault_hook=None):
        self.path = str(path)
        self.clock = clock or (lambda: int(time.time()))
        self.fault_hook = fault_hook or (lambda _point: None)
        initialize(self.path)

    def _audit(self, db, actor, operation, ref, result):
        db.execute(
            "INSERT INTO audit_logs(actor_id,operation,object_ref,result,created) "
            "VALUES(?,?,?,?,?)",
            (actor, operation, str(ref), result, self.clock()),
        )

    @staticmethod
    def _role(actor, role):
        require(actor["role"] == role, "当前角色无权执行此操作", 403)

    @staticmethod
    def _get(db, table, identifier):
        # Table names are internal constants, never supplied by HTTP input.
        result = db.execute(f"SELECT * FROM {table} WHERE id=?", (identifier,)).fetchone()
        require(result is not None, "对象不存在", 404)
        return dict(result)

    def _owned(self, db, actor, event_id):
        self._role(actor, "organizer")
        event = self._get(db, "events", event_id)
        require(event["organizer_id"] == actor["id"], "不能管理他人的活动", 403)
        return event

    @staticmethod
    def _text(data, key, limit=200):
        value = data.get(key)
        require(
            isinstance(value, str) and 0 < len(value.strip()) <= limit,
            f"{key}不能为空且长度不能超过{limit}",
            400,
        )
        return value.strip()

    @staticmethod
    def _integer(data, key, minimum=1):
        value = data.get(key)
        require(
            isinstance(value, int) and not isinstance(value, bool) and value >= minimum,
            f"{key}必须是大于等于{minimum}的整数",
            400,
        )
        return value

    def _actor(self, db, token):
        actor = db.execute(
            "SELECT u.id,u.account,u.role FROM users u JOIN auth_sessions a "
            "ON a.user_id=u.id WHERE a.token=? AND a.expires>?",
            (token, self.clock()),
        ).fetchone()
        require(actor is not None, "请登录或重新登录", 401)
        return dict(actor)

    def _expire(self, db):
        """Entry points enforce time themselves; no delayed job extends opening."""
        db.execute(
            "UPDATE registrations SET status='expired' WHERE status='waiting' "
            "AND session_id IN (SELECT id FROM sessions WHERE closes<=?)",
            (self.clock(),),
        )
        db.execute(
            "UPDATE registrations SET status='absent' WHERE status='registered' "
            "AND session_id IN (SELECT id FROM sessions WHERE ends<=?)",
            (self.clock(),),
        )
        db.execute(
            "UPDATE events SET status='ended' WHERE status='published' "
            "AND EXISTS (SELECT 1 FROM sessions s WHERE s.event_id=events.id) "
            "AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.event_id=events.id AND s.ends>?)",
            (self.clock(),),
        )

    def call(self, token, action, data=None):
        """Dispatch a whitelisted command and return a JSON-compatible result."""
        data = data or {}
        actor = None
        db = connect(self.path)
        try:
            # Activity discovery is a read snapshot, not a global expiry writer.
            db.execute("BEGIN" if action == "events" else "BEGIN IMMEDIATE")
            if action == "login":
                result = self._login(db, data)
            elif action == "signup":
                result = self._signup(db, data)
            else:
                actor = self._actor(db, token)
                actions = {
                    "me": self._me,
                    "logout": self._logout,
                    "events": self._events,
                    "save_event": self._save_event,
                    "save_session": self._save_session,
                    "save_ticket": self._save_ticket,
                    "submit": self._submit,
                    "review": self._review,
                    "cancel_event": self._cancel_event,
                    "grant": self._grant,
                    "register": self._register,
                    "registrations": self._registrations,
                    "cancel_registration": self._cancel_registration,
                    "checkin": self._checkin,
                    "roster": self._roster,
                    "export": self._export,
                    "statistics": self._statistics,
                    "summary": self._summary,
                    "logs": self._logs,
                    "notifications": self._notifications,
                    "deliver": self._deliver,
                }
                require(action in actions, "未知操作", 404)
                if action != "events":
                    self._expire(db)
                # Expiration survives a rejected business command.
                db.execute("SAVEPOINT business")
                try:
                    result = actions[action](db, actor, {**data, "_token": token})
                except BusinessError as error:
                    db.execute("ROLLBACK TO business")
                    result = {"ok": False, "error": str(error), "status": error.status}
                    self._audit(db, actor["id"], action, data.get("id", ""), str(error))
                    self._cache_rejection(db, actor, action, data, result)
            db.commit()
            return result
        except BusinessError as error:
            db.rollback()
            self._record_failure(actor, action, data, str(error))
            return {"ok": False, "error": str(error), "status": error.status}
        except (sqlite3.Error, OSError, RuntimeError) as error:
            db.rollback()
            self._record_failure(actor, action, data, f"技术失败: {type(error).__name__}")
            return {"ok": False, "error": "处理失败，事务已回滚，请重试", "status": 500}
        finally:
            db.close()

    def _record_failure(self, actor, action, data, message):
        # This audit must not follow the failed business transaction's rollback.
        with closing(connect(self.path)) as db:
            self._audit(db, actor["id"] if actor else None, action, data.get("id", ""), message)

    def maintain(self):
        """Expire waiting entries and close finished sessions while the server runs."""
        with closing(connect(self.path)) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                self._expire(db)
                db.commit()
            except sqlite3.Error:
                db.rollback()
                raise

    def _login(self, db, data):
        account = self._text(data, "account", 64)
        password = self._text(data, "password", 128)
        user = db.execute("SELECT * FROM users WHERE account=?", (account,)).fetchone()
        require(
            user is not None and password_matches(password, user["password"]), "账号或密码错误", 401
        )
        token = secrets.token_urlsafe(32)
        db.execute(
            "INSERT INTO auth_sessions VALUES(?,?,?)", (token, user["id"], self.clock() + 8 * 3600)
        )
        self._audit(db, user["id"], "login", user["id"], "success")
        return {
            "ok": True,
            "token": token,
            "user": {key: user[key] for key in ("id", "account", "role")},
        }

    def _signup(self, db, data):
        account = self._text(data, "account", 64)
        password = self._text(data, "password", 128)
        require(len(password) >= 8, "密码至少8位", 400)
        require(
            not db.execute("SELECT 1 FROM users WHERE account=?", (account,)).fetchone(),
            "账号已存在",
        )
        identifier = db.execute(
            "INSERT INTO users(account,password,role) VALUES(?,?,'participant')",
            (account, password_hash(password)),
        ).lastrowid
        self._audit(db, identifier, "signup", identifier, "success")
        return {"ok": True, "id": identifier}

    def _me(self, db, actor, data):
        return {
            "ok": True,
            "user": actor,
            "server_time": self.clock(),
            "grants": rows(
                db.execute("SELECT session_id FROM grants WHERE user_id=?", (actor["id"],))
            ),
        }

    @staticmethod
    def _logout(db, actor, data):
        db.execute("DELETE FROM auth_sessions WHERE token=?", (data["_token"],))
        return {"ok": True}

    def _events(self, db, actor, data):
        clauses, values = [], []
        if actor["role"] in ("participant", "checker"):
            clauses.append("e.status='published'")
            clauses.append("EXISTS (SELECT 1 FROM sessions s WHERE s.event_id=e.id AND s.ends>?)")
            values.append(self.clock())
        elif actor["role"] == "organizer":
            clauses.append("e.organizer_id=?")
            values.append(actor["id"])
        for key in ("city", "category"):
            if data.get(key):
                clauses.append(f"e.{key}=?")
                values.append(self._text(data, key))
        if data.get("keyword"):
            clauses.append("instr(e.title,?)>0")
            values.append(self._text(data, "keyword"))
        for key, operator, field in (("from", ">=", "starts"), ("to", "<=", "starts")):
            if data.get(key) is not None:
                clauses.append(
                    f"EXISTS (SELECT 1 FROM sessions s WHERE s.event_id=e.id AND s.{field}{operator}?)"
                )
                values.append(self._integer(data, key, 0))
        where = " AND ".join(clauses) or "1=1"
        events = rows(
            db.execute(f"SELECT e.* FROM events e WHERE {where} ORDER BY id DESC LIMIT 100", values)
        )
        for event in events:
            event["sessions"] = rows(
                db.execute("SELECT * FROM sessions WHERE event_id=? ORDER BY id", (event["id"],))
            )
            for session in event["sessions"]:
                session["tickets"] = rows(
                    db.execute(
                        "SELECT t.*, (SELECT count(*) FROM registrations r WHERE r.ticket_id=t.id "
                        "AND r.status IN ('registered','checked')) AS occupied FROM tickets t "
                        "WHERE session_id=? ORDER BY id",
                        (session["id"],),
                    )
                )
        return {"ok": True, "events": events, "limit": 100}

    def _editable(self, db, actor, event_id):
        event = self._owned(db, actor, event_id)
        require(event["status"] in ("draft", "rejected", "published", "pending"), "活动不可编辑")
        if event["status"] in ("published", "pending"):
            db.execute("UPDATE events SET status='pending' WHERE id=?", (event_id,))
        return event

    def _save_event(self, db, actor, data):
        self._role(actor, "organizer")
        fields = [
            self._text(data, key, 2000 if key == "description" else 200)
            for key in ("title", "city", "category", "description")
        ]
        if data.get("id") is not None:
            event_id = self._integer(data, "id")
            self._editable(db, actor, event_id)
            db.execute(
                "UPDATE events SET title=?,city=?,category=?,description=? WHERE id=?",
                (*fields, event_id),
            )
            identifier = event_id
        else:
            identifier = db.execute(
                "INSERT INTO events(organizer_id,title,city,category,description) VALUES(?,?,?,?,?)",
                (actor["id"], *fields),
            ).lastrowid
        self._audit(db, actor["id"], "save_event", identifier, "success")
        return {"ok": True, "id": identifier}

    def _save_session(self, db, actor, data):
        self._editable(db, actor, data.get("event_id"))
        name = self._text(data, "name")
        dates = [self._integer(data, key, 0) for key in ("opens", "closes", "starts", "ends")]
        require(dates[0] < dates[1] <= dates[2] < dates[3], "需满足开放<截止≤开始<结束", 400)
        if data.get("id") is not None:
            session_id = self._integer(data, "id")
            session = self._get(db, "sessions", session_id)
            require(session["event_id"] == data["event_id"], "场次不属于此活动", 403)
            require(
                not db.execute(
                    "SELECT 1 FROM registrations WHERE session_id=?", (session_id,)
                ).fetchone(),
                "已有报名的场次暂不允许改时间，请新建场次",
            )
            db.execute(
                "UPDATE sessions SET name=?,opens=?,closes=?,starts=?,ends=? WHERE id=?",
                (name, *dates, session_id),
            )
            identifier = session_id
        else:
            identifier = db.execute(
                "INSERT INTO sessions(event_id,name,opens,closes,starts,ends) VALUES(?,?,?,?,?,?)",
                (data["event_id"], name, *dates),
            ).lastrowid
        self._audit(db, actor["id"], "save_session", identifier, "success")
        return {"ok": True, "id": identifier}

    def _save_ticket(self, db, actor, data):
        session = self._get(db, "sessions", data.get("session_id"))
        self._editable(db, actor, session["event_id"])
        name, capacity = self._text(data, "name"), self._integer(data, "capacity")
        if data.get("id") is not None:
            ticket_id = self._integer(data, "id")
            ticket = self._get(db, "tickets", ticket_id)
            require(ticket["session_id"] == session["id"], "票种不属于此场次", 403)
            occupied = db.execute(
                "SELECT count(*) FROM registrations WHERE ticket_id=? "
                "AND status IN ('registered','checked')",
                (ticket["id"],),
            ).fetchone()[0]
            require(capacity >= occupied, "容量不得低于已占用名额")
            db.execute(
                "UPDATE tickets SET name=?,capacity=? WHERE id=?", (name, capacity, ticket["id"])
            )
            identifier = ticket["id"]
        else:
            identifier = db.execute(
                "INSERT INTO tickets(session_id,name,capacity) VALUES(?,?,?)",
                (session["id"], name, capacity),
            ).lastrowid
        self._audit(db, actor["id"], "save_ticket", identifier, "success")
        return {"ok": True, "id": identifier}

    def _submit(self, db, actor, data):
        event = self._owned(db, actor, data.get("id"))
        require(event["status"] in ("draft", "rejected"), "当前状态不能提交")
        self._validate_publish(db, event["id"])
        db.execute("UPDATE events SET status='pending' WHERE id=?", (event["id"],))
        self._audit(db, actor["id"], "submit", event["id"], "success")
        return {"ok": True}

    def _validate_publish(self, db, event_id):
        sessions = rows(db.execute("SELECT * FROM sessions WHERE event_id=?", (event_id,)))
        require(sessions, "请至少添加一个场次")
        for session in sessions:
            require(session["ends"] > self.clock(), "场次已经结束")
            require(
                db.execute("SELECT 1 FROM tickets WHERE session_id=?", (session["id"],)).fetchone(),
                "每个场次至少需要一个票种",
            )

    def _review(self, db, actor, data):
        self._role(actor, "admin")
        event = self._get(db, "events", data.get("id"))
        require(event["status"] == "pending", "只能审核待审核活动")
        decision = self._text(data, "decision")
        require(decision in ("approve", "reject"), "无效审核结果", 400)
        reason = self._text(data, "reason", 1000)
        if decision == "approve":
            self._validate_publish(db, event["id"])
        db.execute(
            "UPDATE events SET status=? WHERE id=?",
            ("published" if decision == "approve" else "rejected", event["id"]),
        )
        db.execute(
            "INSERT INTO reviews(event_id,reviewer_id,decision,reason,created) VALUES(?,?,?,?,?)",
            (event["id"], actor["id"], decision, reason, self.clock()),
        )
        self._audit(db, actor["id"], "review", event["id"], decision)
        if decision == "approve":
            for ticket in rows(
                db.execute(
                    "SELECT t.id FROM tickets t JOIN sessions s ON s.id=t.session_id "
                    "WHERE s.event_id=?",
                    (event["id"],),
                )
            ):
                self._promote(db, ticket["id"])
        return {"ok": True}

    def _cancel_event(self, db, actor, data):
        event = self._get(db, "events", data.get("id"))
        if actor["role"] != "admin":
            self._owned(db, actor, event["id"])
        require(event["status"] not in ("cancelled", "ended"), "活动已取消或结束")
        db.execute("UPDATE events SET status='cancelled' WHERE id=?", (event["id"],))
        db.execute(
            "UPDATE registrations SET status='event_cancelled' "
            "WHERE status IN ('registered','waiting') AND session_id IN "
            "(SELECT id FROM sessions WHERE event_id=?)",
            (event["id"],),
        )
        self.fault_hook("cancel_event.after_records")
        self._audit(db, actor["id"], "cancel_event", event["id"], "success")
        return {"ok": True}

    def _grant(self, db, actor, data):
        session = self._get(db, "sessions", data.get("session_id"))
        self._owned(db, actor, session["event_id"])
        account = self._text(data, "account", 64)
        checker = db.execute(
            "SELECT id FROM users WHERE account=? AND role='checker'", (account,)
        ).fetchone()
        require(checker is not None, "检票账号不存在", 404)
        if data.get("revoke"):
            db.execute(
                "DELETE FROM grants WHERE user_id=? AND session_id=?",
                (checker["id"], session["id"]),
            )
        else:
            db.execute("INSERT OR IGNORE INTO grants VALUES(?,?)", (checker["id"], session["id"]))
        self._audit(
            db, actor["id"], "grant", session["id"], "revoke" if data.get("revoke") else "success"
        )
        return {"ok": True}

    @staticmethod
    def _fingerprint(data):
        return json.dumps({key: data.get(key) for key in ("ticket_id", "waitlist")}, sort_keys=True)

    def _cache_rejection(self, db, actor, action, data, response):
        key = data.get("request_key")
        if (
            action == "register"
            and actor["role"] == "participant"
            and isinstance(key, str)
            and 1 <= len(key.strip()) <= 100
        ):
            db.execute(
                "INSERT OR IGNORE INTO idempotency VALUES(?,?,?,?)",
                (actor["id"], key.strip(), self._fingerprint(data), json.dumps(response)),
            )

    @staticmethod
    def _ticket_context(db, ticket_id):
        context = db.execute(
            "SELECT t.*,s.event_id,s.opens,s.closes,e.status AS event_status "
            "FROM tickets t JOIN sessions s ON s.id=t.session_id JOIN events e ON e.id=s.event_id WHERE t.id=?",
            (ticket_id,),
        ).fetchone()
        require(context is not None, "票种不存在", 404)
        return dict(context)

    @staticmethod
    def _occupancy(db, ticket_id):
        return db.execute(
            "SELECT count(*) FROM registrations WHERE ticket_id=? "
            "AND status IN ('registered','checked')",
            (ticket_id,),
        ).fetchone()[0]

    def _notice(self, db, registration_id, message):
        registration = self._get(db, "registrations", registration_id)
        db.execute(
            "INSERT INTO notifications(user_id,registration_id,message) VALUES(?,?,?)",
            (registration["user_id"], registration_id, message),
        )

    def _register(self, db, actor, data):
        self._role(actor, "participant")
        key = self._text(data, "request_key", 100)
        ticket_id = self._integer(data, "ticket_id")
        require(isinstance(data.get("waitlist"), bool), "waitlist必须为布尔值", 400)
        fingerprint = self._fingerprint(data)
        cached = db.execute(
            "SELECT * FROM idempotency WHERE user_id=? AND request_key=?", (actor["id"], key)
        ).fetchone()
        if cached:
            require(cached["fingerprint"] == fingerprint, "同一请求键不能更改参数")
            return json.loads(cached["response"])
        ticket = self._ticket_context(db, ticket_id)
        require(ticket["event_status"] == "published", "活动未开放报名")
        require(ticket["opens"] <= self.clock() < ticket["closes"], "不在报名开放期")
        require(
            not db.execute(
                "SELECT 1 FROM registrations WHERE user_id=? AND session_id=? "
                "AND status IN ('registered','waiting','checked')",
                (actor["id"], ticket["session_id"]),
            ).fetchone(),
            "同场次已有有效报名或候补",
        )
        # Fill older eligible waiting entries before allocating a newly added place.
        self._promote(db, ticket_id)
        full = self._occupancy(db, ticket_id) >= ticket["capacity"]
        require(not full or data["waitlist"], "名额已满，可选择候补")
        status = "waiting" if full else "registered"
        identifier = db.execute(
            "INSERT INTO registrations(user_id,session_id,ticket_id,status,credential,created) VALUES(?,?,?,?,?,?)",
            (
                actor["id"],
                ticket["session_id"],
                ticket_id,
                status,
                secrets.token_urlsafe(18),
                self.clock(),
            ),
        ).lastrowid
        self.fault_hook("register.after_record")
        self._notice(db, identifier, "候补登记成功" if full else "报名成功，请在凭证页查看检票码")
        result = {"ok": True, "registration": self._get(db, "registrations", identifier)}
        db.execute(
            "INSERT INTO idempotency VALUES(?,?,?,?)",
            (actor["id"], key, fingerprint, json.dumps(result)),
        )
        self._audit(db, actor["id"], "register", identifier, status)
        return result

    def _promote(self, db, ticket_id):
        ticket = self._ticket_context(db, ticket_id)
        if (
            ticket["event_status"] != "published"
            or not ticket["opens"] <= self.clock() < ticket["closes"]
        ):
            return
        available = ticket["capacity"] - self._occupancy(db, ticket_id)
        waiting = rows(
            db.execute(
                "SELECT id FROM registrations WHERE ticket_id=? AND status='waiting' "
                "ORDER BY id LIMIT ?",
                (ticket_id, max(0, available)),
            )
        )
        for registration in waiting:
            db.execute(
                "UPDATE registrations SET status='registered' WHERE id=?", (registration["id"],)
            )
            self.fault_hook("promote.after_record")
            self._notice(db, registration["id"], "已按候补顺序递补成功")
            self._audit(db, None, "promote", registration["id"], "success")

    def _registrations(self, db, actor, data):
        self._role(actor, "participant")
        result = rows(
            db.execute(
                "SELECT r.*,e.title,s.name AS session_name,t.name AS ticket_name,s.starts,s.ends "
                "FROM registrations r JOIN sessions s ON s.id=r.session_id JOIN events e ON e.id=s.event_id "
                "JOIN tickets t ON t.id=r.ticket_id WHERE r.user_id=? ORDER BY r.id DESC",
                (actor["id"],),
            )
        )
        return {"ok": True, "registrations": result}

    def _cancel_registration(self, db, actor, data):
        self._role(actor, "participant")
        registration = self._get(db, "registrations", data.get("id"))
        require(registration["user_id"] == actor["id"], "不能取消他人报名", 403)
        require(registration["status"] == "registered", "仅已报名记录可取消")
        db.execute("UPDATE registrations SET status='cancelled' WHERE id=?", (registration["id"],))
        self.fault_hook("cancel.after_record")
        self._promote(db, registration["ticket_id"])
        self._audit(db, actor["id"], "cancel_registration", registration["id"], "success")
        return {"ok": True}

    def _checkin(self, db, actor, data):
        self._role(actor, "checker")
        credential = self._text(data, "credential", 100)
        registration = db.execute(
            "SELECT * FROM registrations WHERE credential=?", (credential,)
        ).fetchone()
        require(registration is not None, "无效凭证", 404)
        require(
            db.execute(
                "SELECT 1 FROM grants WHERE user_id=? AND session_id=?",
                (actor["id"], registration["session_id"]),
            ).fetchone(),
            "未获此场次检票授权",
            403,
        )
        session = self._get(db, "sessions", registration["session_id"])
        event = self._get(db, "events", session["event_id"])
        require(event["status"] == "published", "活动当前不能检票")
        if registration["status"] == "checked":
            self._audit(db, actor["id"], "checkin", registration["id"], "already_checked")
            return {"ok": True, "message": "已签到", "counted": False}
        require(session["starts"] <= self.clock() < session["ends"], "不在检票时间窗口")
        require(registration["status"] == "registered", "此报名状态不能检票")
        db.execute("UPDATE registrations SET status='checked' WHERE id=?", (registration["id"],))
        self.fault_hook("checkin.after_record")
        db.execute(
            "INSERT INTO checkins VALUES(?,?,?)", (registration["id"], actor["id"], self.clock())
        )
        self._audit(db, actor["id"], "checkin", registration["id"], "success")
        return {"ok": True, "message": "签到成功", "counted": True}

    def _roster_rows(self, db, actor, data):
        event = self._owned(db, actor, data.get("event_id"))
        clauses, values = ["s.event_id=?"], [event["id"]]
        for key in ("session_id", "ticket_id", "status"):
            if data.get(key) is not None and data[key] != "":
                clauses.append(f"r.{key}=?")
                values.append(data[key])
        return rows(
            db.execute(
                "SELECT r.id,u.account,s.name AS session_name,t.name AS ticket_name,r.status,r.created "
                "FROM registrations r JOIN users u ON u.id=r.user_id JOIN sessions s ON s.id=r.session_id "
                "JOIN tickets t ON t.id=r.ticket_id WHERE "
                + " AND ".join(clauses)
                + " ORDER BY r.id",
                values,
            )
        )

    def _roster(self, db, actor, data):
        return {"ok": True, "registrations": self._roster_rows(db, actor, data)}

    def _export(self, db, actor, data):
        result = self._roster_rows(db, actor, data)
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["报名编号", "账号", "场次", "票种", "状态", "报名时间戳"])
        for row in result:
            # Prevent spreadsheet formula execution when opening exported CSV.
            writer.writerow(
                [
                    ("'" + value if isinstance(value, str) and value[:1] in "=+-@\t\r" else value)
                    for value in row.values()
                ]
            )
        self.fault_hook("export.after_build")
        self._audit(db, actor["id"], "export", data["event_id"], f"success:{len(result)}")
        return {"ok": True, "csv": "\ufeff" + output.getvalue(), "count": len(result)}

    def _statistics(self, db, actor, data):
        event = self._owned(db, actor, data.get("event_id"))
        tickets = rows(
            db.execute(
                "SELECT t.*,s.name AS session_name FROM tickets t JOIN sessions s "
                "ON s.id=t.session_id WHERE s.event_id=?",
                (event["id"],),
            )
        )
        for ticket in tickets:
            counts = dict(
                db.execute(
                    "SELECT status,count(*) FROM registrations WHERE ticket_id=? GROUP BY status",
                    (ticket["id"],),
                ).fetchall()
            )
            ticket["counts"] = counts
            ticket["occupied"] = counts.get("registered", 0) + counts.get("checked", 0)
            ticket["remaining"] = ticket["capacity"] - ticket["occupied"]
            denominator = counts.get("checked", 0) + counts.get("absent", 0)
            ticket["attendance"] = (
                counts.get("checked", 0) / denominator
                if denominator and event["status"] == "ended"
                else None
            )
        return {"ok": True, "tickets": tickets}

    def _summary(self, db, actor, data):
        self._role(actor, "admin")
        return {
            "ok": True,
            "events": db.execute("SELECT count(*) FROM events").fetchone()[0],
            "registrations": db.execute("SELECT count(*) FROM registrations").fetchone()[0],
            "checkins": db.execute("SELECT count(*) FROM checkins").fetchone()[0],
        }

    def _logs(self, db, actor, data):
        self._role(actor, "admin")
        clauses, values = [], []
        for key in ("actor_id", "operation", "object_ref"):
            if data.get(key) is not None and data[key] != "":
                clauses.append(f"{key}=?")
                values.append(data[key])
        where = " AND ".join(clauses) or "1=1"
        return {
            "ok": True,
            "logs": rows(
                db.execute(
                    f"SELECT * FROM audit_logs WHERE {where} ORDER BY id DESC LIMIT 200", values
                )
            ),
            "limit": 200,
        }

    def _notifications(self, db, actor, data):
        self._role(actor, "participant")
        return {
            "ok": True,
            "notifications": rows(
                db.execute(
                    "SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC", (actor["id"],)
                )
            ),
        }

    def _deliver(self, db, actor, data):
        self._role(actor, "participant")
        notice = self._get(db, "notifications", data.get("id"))
        require(notice["user_id"] == actor["id"], "不能操作他人通知", 403)
        if notice["status"] == "delivered":
            return {"ok": True, "message": "已投递，无需重复发送"}
        simulate_failure = data.get("simulate_failure") is True
        status = "failed" if simulate_failure else "delivered"
        db.execute(
            "UPDATE notifications SET status=?,attempts=attempts+1,error=? WHERE id=?",
            (status, "模拟站内投递失败" if simulate_failure else "", notice["id"]),
        )
        self._audit(db, actor["id"], "deliver", notice["id"], status)
        return {"ok": True, "delivery_status": status}
