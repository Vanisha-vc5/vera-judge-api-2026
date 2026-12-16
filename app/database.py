import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

from .dataset import SOURCES, load
from .schemas import Ack, Context

SCHEMA = """
CREATE TABLE IF NOT EXISTS contexts(
 scope TEXT, id TEXT, version INTEGER, payload TEXT, delivered TEXT, ack TEXT, stored TEXT,
 PRIMARY KEY(scope,id));
CREATE TABLE IF NOT EXISTS context_extras(
 scope TEXT, id TEXT, fields TEXT, PRIMARY KEY(scope,id),
 FOREIGN KEY(scope,id) REFERENCES contexts(scope,id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS conversations(
 id TEXT PRIMARY KEY, merchant TEXT NOT NULL, customer TEXT, trigger_id TEXT,
 state TEXT, updated REAL, blocked_until REAL);
CREATE INDEX IF NOT EXISTS recipient ON conversations(merchant,customer);
CREATE TABLE IF NOT EXISTS messages(
 conversation TEXT REFERENCES conversations(id) ON DELETE CASCADE,
 turn INTEGER, role TEXT, ts TEXT, event TEXT, PRIMARY KEY(conversation,turn,role));
CREATE TABLE IF NOT EXISTS suppressions(
 merchant TEXT, customer TEXT, token TEXT, PRIMARY KEY(merchant,customer,token));
CREATE TABLE IF NOT EXISTS deliveries(
 conversation TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
 token TEXT, fact TEXT, topic TEXT, sent REAL);
CREATE TABLE IF NOT EXISTS initialization(done INTEGER PRIMARY KEY);
"""


@contextmanager
def transaction(path, write=True):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        with db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()


def initialize(path, preload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with transaction(path, False) as db:
        db.executescript(SCHEMA)
    with transaction(path) as db:
        if db.execute("SELECT 1 FROM initialization").fetchone():
            return
        if preload:
            now = datetime.now(UTC)
            for scope, key, payload in load():
                store(db, Context(scope=scope, context_id=key, version=1,
                                  delivered_at=now, payload=payload))
        db.execute("INSERT INTO initialization VALUES (1)")


def store(db, item):
    key = item.scope, item.context_id
    old = db.execute("SELECT * FROM contexts WHERE scope=? AND id=?", key).fetchone()
    if old and old["version"] > item.version:
        return old["version"]
    if old and old["version"] == item.version:
        return Ack(ack_id=old["ack"], stored_at=old["stored"])
    ack = Ack(ack_id="ack_" + uuid4().hex, stored_at=datetime.now(UTC))
    db.execute("INSERT OR REPLACE INTO contexts VALUES(?,?,?,?,?,?,?)",
               (*key, item.version, json.dumps(item.payload, allow_nan=False),
                item.delivered_at.isoformat(), ack.ack_id, ack.stored_at.isoformat()))
    if item.model_extra:
        db.execute("INSERT INTO context_extras VALUES(?,?,?)",
                   (*key, json.dumps(item.model_extra, allow_nan=False)))
    return ack


def fetch(db, scope, key):
    if not isinstance(key, str) or not key.strip():
        return None
    row = db.execute("SELECT payload FROM contexts WHERE scope=? AND id=?", (scope, key)).fetchone()
    if row:
        payload = json.loads(row[0])
        field = SOURCES[scope][1]
        if payload.setdefault(field, key) == key:
            return payload


def counts(db):
    return dict.fromkeys(SOURCES, 0) | dict(db.execute("SELECT scope,count(*) FROM contexts GROUP BY scope"))


def wipe(db):
    # The initialization marker prevents re-seeding after a restart.
    db.execute("DELETE FROM conversations")
    db.execute("DELETE FROM suppressions")
    db.execute("DELETE FROM contexts")


def log_event(db, conversation, turn, role, when, event):
    db.execute("INSERT INTO messages VALUES(?,?,?,?,?)",
               (conversation, turn, role, when.isoformat(), event.model_dump_json()))


def blocked(db, merchant, customer, now):
    return db.execute("""SELECT 1 FROM conversations WHERE merchant=? AND customer IS ?
                         AND (state='optout' OR blocked_until>?) LIMIT 1""",
                      (merchant, customer, now.timestamp())).fetchone() is not None
