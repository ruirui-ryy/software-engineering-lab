"""SQLite schema, connection and password primitives."""

import hashlib
import hmac
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY, account TEXT NOT NULL UNIQUE COLLATE NOCASE,
 password TEXT NOT NULL, role TEXT NOT NULL
 CHECK(role IN ('participant','organizer','checker','admin'))
);
CREATE TABLE IF NOT EXISTS auth_sessions (
 token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY, organizer_id INTEGER NOT NULL REFERENCES users(id),
 title TEXT NOT NULL, city TEXT NOT NULL, category TEXT NOT NULL,
 description TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft'
 CHECK(status IN ('draft','pending','rejected','published','cancelled','ended'))
);
CREATE TABLE IF NOT EXISTS sessions (
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
 name TEXT NOT NULL, opens INTEGER NOT NULL, closes INTEGER NOT NULL,
 starts INTEGER NOT NULL, ends INTEGER NOT NULL,
 CHECK(opens < closes AND closes <= starts AND starts < ends)
);
CREATE TABLE IF NOT EXISTS tickets (
 id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id),
 name TEXT NOT NULL, capacity INTEGER NOT NULL CHECK(capacity > 0),
 UNIQUE(id, session_id)
);
CREATE TABLE IF NOT EXISTS grants (
 user_id INTEGER NOT NULL REFERENCES users(id),
 session_id INTEGER NOT NULL REFERENCES sessions(id),
 PRIMARY KEY(user_id,session_id)
);
CREATE TABLE IF NOT EXISTS registrations (
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id),
 session_id INTEGER NOT NULL REFERENCES sessions(id), ticket_id INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN
 ('registered','waiting','cancelled','checked','absent','event_cancelled','expired')),
 credential TEXT NOT NULL UNIQUE, created INTEGER NOT NULL,
 FOREIGN KEY(ticket_id,session_id) REFERENCES tickets(id,session_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_registration
 ON registrations(user_id,session_id)
 WHERE status IN ('registered','waiting','checked');
CREATE INDEX IF NOT EXISTS registration_queue ON registrations(ticket_id,status,id);
CREATE TABLE IF NOT EXISTS checkins (
 registration_id INTEGER PRIMARY KEY REFERENCES registrations(id),
 operator_id INTEGER NOT NULL REFERENCES users(id), checked_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
 id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
 reviewer_id INTEGER NOT NULL REFERENCES users(id), decision TEXT NOT NULL,
 reason TEXT NOT NULL, created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 registration_id INTEGER NOT NULL REFERENCES registrations(id),
 message TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 attempts INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS audit_logs (
 id INTEGER PRIMARY KEY, actor_id INTEGER REFERENCES users(id),
 operation TEXT NOT NULL, object_ref TEXT NOT NULL, result TEXT NOT NULL,
 created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS idempotency (
 user_id INTEGER NOT NULL REFERENCES users(id), request_key TEXT NOT NULL,
 fingerprint TEXT NOT NULL, response TEXT NOT NULL,
 PRIMARY KEY(user_id,request_key)
);
CREATE INDEX IF NOT EXISTS event_search ON events(status,city,category,id);
CREATE INDEX IF NOT EXISTS session_event ON sessions(event_id);
"""


def password_hash(password):
    """Use an independent random salt for every account."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 300_000)
    return f"{salt}:{digest.hex()}"


def password_matches(password, encoded):
    """Verify password against salted PBKDF2 digest; reject malformed encodings safely."""
    if not isinstance(encoded, str) or encoded.count(":") != 1:
        return False
    salt, expected = encoded.split(":", 1)
    if not salt or not expected:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 300_000)
    return hmac.compare_digest(actual.hex(), expected)


def connect(path):
    connection = sqlite3.connect(path, timeout=30, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=30000")
    return connection


def initialize(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.executescript(SCHEMA)
