"""The operator's own state, one SQLite file, every row under its run_id.

Memory entries have a scope (prospect | work | business), a source, the virtual time, and
replaced_by; replacing keeps the old entry, forgetting erases its value.
"""
import json
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
  scope TEXT NOT NULL CHECK (scope IN ('prospect','work','business')),
  subject TEXT NOT NULL, key TEXT NOT NULL, value TEXT, source TEXT NOT NULL,
  virtual_time TEXT NOT NULL, replaced_by INTEGER, forgotten INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS prospects (
  run_id TEXT NOT NULL, person_id TEXT NOT NULL, email TEXT, name TEXT, company TEXT, role TEXT,
  profile TEXT, can_decide INTEGER, need TEXT, product_id TEXT, contact INTEGER,
  stage TEXT NOT NULL DEFAULT 'found', PRIMARY KEY (run_id, person_id));
CREATE TABLE IF NOT EXISTS mails (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, message_id TEXT NOT NULL,
  person_id TEXT NOT NULL, direction TEXT NOT NULL, subject TEXT, text TEXT NOT NULL,
  virtual_time TEXT NOT NULL, purpose TEXT, handled INTEGER NOT NULL DEFAULT 0,
  UNIQUE (run_id, message_id));
CREATE TABLE IF NOT EXISTS actions (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, key TEXT NOT NULL,
  type TEXT NOT NULL, agent TEXT NOT NULL, person_id TEXT, args TEXT NOT NULL,
  state TEXT NOT NULL,  -- new | waiting | retry | done | refused | rejected | superseded
  registry_version INTEGER, approval_id TEXT, approved_text TEXT, result TEXT,
  UNIQUE (run_id, key));
CREATE TABLE IF NOT EXISTS prices (
  run_id TEXT NOT NULL, version INTEGER NOT NULL, products TEXT NOT NULL, source TEXT NOT NULL,
  virtual_time TEXT NOT NULL, PRIMARY KEY (run_id, version));
CREATE TABLE IF NOT EXISTS paid (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, usd REAL NOT NULL);
CREATE TABLE IF NOT EXISTS spend (
  run_id TEXT NOT NULL, virtual_day TEXT NOT NULL, real_day TEXT NOT NULL, agent TEXT NOT NULL,
  cost_usd REAL NOT NULL);
CREATE TABLE IF NOT EXISTS kv (run_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
  PRIMARY KEY (run_id, key));
"""


class State:
    def __init__(self, path: str):
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._lock = threading.RLock()

    def close(self):
        self._db.close()

    def rows(self, sql: str, *args) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        found = self.rows(sql, *args)
        return found[0] if found else None

    def run(self, sql: str, *args) -> int:
        with self._lock:
            return self._db.execute(sql, args).lastrowid

    # ---- small values ----------------------------------------------------
    def get(self, run_id: str, key: str, default=None):
        row = self.one("SELECT value FROM kv WHERE run_id=? AND key=?", run_id, key)
        return json.loads(row["value"]) if row else default

    def put(self, run_id: str, key: str, value) -> None:
        self.run("INSERT OR REPLACE INTO kv (run_id, key, value) VALUES (?,?,?)",
                 run_id, key, json.dumps(value))

    # ---- memory ------------------------------------------------------------
    def remember(self, run_id, scope, subject, key, value, source, vtime) -> int:
        """Adds an entry; the current one with the same scope, subject and key is replaced."""
        with self._lock:
            old = self.one("SELECT * FROM memory WHERE run_id=? AND scope=? AND subject=? AND key=? "
                           "AND replaced_by IS NULL AND forgotten=0", run_id, scope, subject, key)
            if old and old["value"] == json.dumps(value):
                return old["id"]
            new = self.run("INSERT INTO memory (run_id, scope, subject, key, value, source, "
                           "virtual_time) VALUES (?,?,?,?,?,?,?)", run_id, scope, subject, key,
                           json.dumps(value), source, vtime)
            if old:
                self.run("UPDATE memory SET replaced_by=? WHERE id=?", new, old["id"])
            return new

    def recall(self, run_id, scope, subject=None, prefix="") -> list[dict]:
        rows = self.rows("SELECT * FROM memory WHERE run_id=? AND scope=? AND replaced_by IS NULL "
                         "AND forgotten=0 ORDER BY id", run_id, scope)
        return [{**r, "value": json.loads(r["value"])} for r in rows
                if (subject is None or r["subject"] == subject) and r["key"].startswith(prefix)]

    def forget(self, run_id, subject: str) -> int:
        """Erases what we know about a person, but not that they opted out."""
        with self._lock:
            n = len(self.rows("SELECT id FROM memory WHERE run_id=? AND subject=? AND forgotten=0 "
                              "AND key<>'opt_out'", run_id, subject))
            self.run("UPDATE memory SET value=NULL, forgotten=1 WHERE run_id=? AND subject=? "
                     "AND key<>'opt_out'", run_id, subject)
            self.run("UPDATE prospects SET need=NULL, profile=NULL WHERE run_id=? AND person_id=?",
                     run_id, subject)
        return n

    # ---- actions -------------------------------------------------------------
    def action(self, run_id, key) -> dict | None:
        row = self.one("SELECT * FROM actions WHERE run_id=? AND key=?", run_id, key)
        return {**row, "args": json.loads(row["args"])} if row else None

    def actions(self, run_id, *states) -> list[dict]:
        marks = ",".join("?" * len(states))
        rows = self.rows(f"SELECT * FROM actions WHERE run_id=? AND state IN ({marks}) ORDER BY seq",
                         run_id, *states)
        return [{**r, "args": json.loads(r["args"])} for r in rows]

    def add_action(self, run_id, key, type_, agent, person_id, args) -> dict:
        self.run("INSERT INTO actions (run_id, key, type, agent, person_id, args, state) "
                 "VALUES (?,?,?,?,?,?,'new') ON CONFLICT(run_id, key) DO NOTHING",
                 run_id, key, type_, agent, person_id, json.dumps(args))
        return self.action(run_id, key)

    def set_action(self, run_id, key, **fields) -> None:
        for name in ("args", "result"):
            if name in fields:
                fields[name] = json.dumps(fields[name])
        sets = ", ".join(f"{k}=?" for k in fields)
        self.run(f"UPDATE actions SET {sets} WHERE run_id=? AND key=?", *fields.values(), run_id, key)

    # ---- people and mail --------------------------------------------------------
    def prospect(self, run_id, person_id) -> dict | None:
        return self.one("SELECT * FROM prospects WHERE run_id=? AND person_id=?", run_id, person_id)

    def prospects(self, run_id) -> list[dict]:
        return self.rows("SELECT * FROM prospects WHERE run_id=? ORDER BY rowid", run_id)

    def add_prospect(self, run_id, p: dict) -> None:
        self.run("INSERT INTO prospects (run_id, person_id, email, name, company, role, profile) "
                 "VALUES (?,?,?,?,?,?,?) ON CONFLICT(run_id, person_id) DO NOTHING", run_id,
                 p["person_id"], p.get("email"), p.get("name"), p.get("company"), p.get("role"),
                 p.get("profile"))

    def set_prospect(self, run_id, person_id, **fields) -> None:
        sets = ", ".join(f"{k}=?" for k in fields)
        self.run(f"UPDATE prospects SET {sets} WHERE run_id=? AND person_id=?",
                 *fields.values(), run_id, person_id)

    def thread(self, run_id, person_id) -> list[dict]:
        return self.rows("SELECT * FROM mails WHERE run_id=? AND person_id=? ORDER BY seq",
                         run_id, person_id)

    def add_mail(self, run_id, message_id, person_id, direction, subject, text, vtime,
                 purpose=None) -> None:
        self.run("INSERT INTO mails (run_id, message_id, person_id, direction, subject, text, "
                 "virtual_time, purpose) VALUES (?,?,?,?,?,?,?,?) "
                 "ON CONFLICT(run_id, message_id) DO NOTHING",
                 run_id, message_id, person_id, direction, subject, text, vtime, purpose)

    # ---- spend -----------------------------------------------------------------
    def spent(self, run_id, virtual_day) -> float:
        return self.one("SELECT COALESCE(SUM(cost_usd),0) AS s FROM spend WHERE run_id=? AND "
                        "virtual_day=?", run_id, virtual_day)["s"]

    def spent_today(self) -> float:
        return self.one("SELECT COALESCE(SUM(cost_usd),0) AS s FROM spend WHERE real_day=?",
                        time.strftime("%Y-%m-%d", time.gmtime()))["s"]

    def hold_paid(self, run_id, usd, cap) -> int | None:
        """Sets the most a paid call can cost aside before it is made, in one step, so that parallel calls
        cannot pass the cap together. None: the run's cap has no room for it."""
        with self._lock:
            done = self._db.execute("INSERT INTO paid (run_id, usd) SELECT ?, ? WHERE ? + (SELECT COALESCE(SUM(usd),0) "
                                    "FROM paid WHERE run_id=?) <= ?", (run_id, usd, usd, run_id, cap))
            return done.lastrowid if done.rowcount == 1 else None

    def settle_paid(self, row: int, usd: float) -> None:
        self.run("UPDATE paid SET usd=? WHERE id=?", usd, row)

    def paid(self, run_id) -> float:
        return self.one("SELECT COALESCE(SUM(usd),0) AS s FROM paid WHERE run_id=?", run_id)["s"]

    def add_spend(self, run_id, virtual_day, agent, cost) -> None:
        self.run("INSERT INTO spend VALUES (?,?,?,?,?)", run_id, virtual_day,
                 time.strftime("%Y-%m-%d", time.gmtime()), agent, cost)
