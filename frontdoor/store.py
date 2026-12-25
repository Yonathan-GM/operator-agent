"""SQLite store for sessions, events, stops and the send ledger.

Only start_session carries a run_id, so events and stops belong to the current session
(the newest one) and are keyed (run_id, event_id) and (run_id, stop_id). Week 2 showed Sim
Hours reusing ids across runs: with a global key, a second run's "event 1" would get the first
run's answer and its stop would not stop anything.

First answers are written once and never changed. synchronous=FULL: a commit is on disk
before we answer. The file holds the operator token, so it is only readable by its owner and
lives in the gitignored workdir.
"""
import hashlib
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  seq            INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id         TEXT NOT NULL UNIQUE,
  client_name    TEXT,
  brief          TEXT NOT NULL,   -- JSON
  goal           TEXT NOT NULL,   -- JSON {text, measure}
  mcp_url        TEXT NOT NULL,   -- '' if not sent
  operator_token TEXT NOT NULL,   -- '' if not sent
  expires_at     TEXT NOT NULL,   -- JSON, as given
  request        TEXT NOT NULL,   -- JSON, all other fields as given (no token)
  answer         TEXT NOT NULL,
  created_at     REAL NOT NULL,
  stopped_at     REAL             -- the stop flag
);
CREATE TABLE IF NOT EXISTS events (
  seq         INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id      TEXT NOT NULL,
  event_id    TEXT NOT NULL,
  kind        TEXT NOT NULL,
  virtual_now TEXT NOT NULL,      -- JSON
  payload     TEXT NOT NULL,      -- JSON
  state       TEXT NOT NULL,      -- queued | running | done | failed | ignored | deferred
  result      TEXT,               -- JSON: what the work ended with (may come after the answer)
  answer      TEXT,               -- JSON: the first answer
  repeats     INTEGER NOT NULL DEFAULT 0,
  attempts    INTEGER NOT NULL DEFAULT 0,
  received_at REAL NOT NULL,
  updated_at  REAL NOT NULL,
  UNIQUE (run_id, event_id)
);
CREATE TABLE IF NOT EXISTS stops (
  run_id      TEXT NOT NULL,      -- '' when no session was open
  stop_id     TEXT NOT NULL,
  reason      TEXT,
  virtual_now TEXT,               -- JSON
  answer      TEXT,
  created_at  REAL NOT NULL,
  PRIMARY KEY (run_id, stop_id)
);
CREATE TABLE IF NOT EXISTS send_ledger (
  run_id          TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  tool            TEXT NOT NULL,
  args            TEXT NOT NULL,
  state           TEXT NOT NULL,  -- pending | done | refused (did not happen)
                                  -- | unknown (may or may not have happened)
  result          TEXT,
  created_at      REAL NOT NULL,
  updated_at      REAL NOT NULL,
  PRIMARY KEY (run_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS webhook_responses (
  webhook_id   TEXT PRIMARY KEY,
  status       INTEGER NOT NULL,
  media_type   TEXT,
  body         BLOB NOT NULL,
  created_at   REAL NOT NULL,
  repeats      INTEGER NOT NULL DEFAULT 0
);
"""


class Store:
    def __init__(self, path: str):
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        os.chmod(path, 0o600)
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA secure_delete=ON")
        self._db.executescript(SCHEMA)
        if "attempts" not in {r[1] for r in self._db.execute("PRAGMA table_info(events)")}:
            self._db.execute("ALTER TABLE events ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
        self._lock = threading.RLock()

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def _tx(self):
        """One write transaction: all of it is on disk when the block ends, or none."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _one(self, sql: str, *args) -> dict | None:
        with self._lock:
            row = self._db.execute(sql, args).fetchone()
        return dict(row) if row else None

    # ---- sessions -----------------------------------------------------
    def start_session(self, args: dict, answer: dict) -> dict:
        """Returns the first answer for this run_id; a repeat changes nothing. Only run_id is
        needed: any other field may be missing or of any type and is recorded as it came."""
        world = args.get("world") if isinstance(args.get("world"), dict) else {}
        request = {k: v for k, v in args.items() if k not in ("brief", "goal")}
        if world:
            request["world"] = {k: v for k, v in world.items() if k != "operator_token"}
        with self._tx() as db:
            db.execute(
                "INSERT INTO sessions (run_id, client_name, brief, goal, mcp_url, operator_token, "
                "expires_at, request, answer, created_at) VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(run_id) DO NOTHING",
                (args["run_id"], str(args.get("client_name") or ""),
                 json.dumps(args.get("brief")), json.dumps(args.get("goal")),
                 str(world.get("mcp_url") or ""), str(world.get("operator_token") or ""),
                 json.dumps(world.get("expires_at")), json.dumps(request), json.dumps(answer),
                 time.time()))
            row = db.execute("SELECT answer FROM sessions WHERE run_id=?",
                             (args["run_id"],)).fetchone()
        return json.loads(row["answer"])

    def current_session(self) -> dict | None:
        return self._one("SELECT * FROM sessions ORDER BY seq DESC LIMIT 1")

    def get_session(self, run_id: str) -> dict | None:
        return self._one("SELECT * FROM sessions WHERE run_id=?", run_id)

    def is_stopped(self, run_id: str) -> bool:
        row = self.get_session(run_id)
        return bool(row and row["stopped_at"] is not None)

    # ---- events -------------------------------------------------------
    def save_event(self, run_id: str, args: dict, state: str) -> tuple[dict, bool]:
        """Returns (row, created)."""
        now = time.time()
        with self._tx() as db:
            created = db.execute(
                "INSERT INTO events (run_id, event_id, kind, virtual_now, payload, state, "
                "received_at, updated_at) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(run_id, event_id) DO NOTHING",
                (run_id, args["event_id"], args["kind"], json.dumps(args["virtual_now"]),
                 json.dumps(args["payload"]), state, now, now)).rowcount == 1
            if not created:
                db.execute("UPDATE events SET repeats=repeats+1 WHERE run_id=? AND event_id=?",
                           (run_id, args["event_id"]))
        return self.get_event(run_id, args["event_id"]), created

    def get_event(self, run_id: str, event_id: str) -> dict | None:
        return self._one("SELECT * FROM events WHERE run_id=? AND event_id=?", run_id, event_id)

    def set_event(self, run_id: str, event_id: str, state: str, result: dict | None = None) -> None:
        with self._tx() as db:
            db.execute("UPDATE events SET state=?, result=COALESCE(?, result), updated_at=?, "
                       "attempts=attempts+(?='running')-(?='deferred') "
                       "WHERE run_id=? AND event_id=?",
                       (state, json.dumps(result) if result is not None else None, time.time(),
                        state, state, run_id, event_id))

    def answer_event(self, run_id: str, event_id: str, answer: dict) -> dict:
        """Stores the answer unless there is one already; returns the first."""
        with self._tx() as db:
            db.execute("UPDATE events SET answer=? WHERE run_id=? AND event_id=? "
                       "AND answer IS NULL", (json.dumps(answer), run_id, event_id))
        return json.loads(self.get_event(run_id, event_id)["answer"])

    def last_virtual_now(self, run_id: str):
        """The virtual time of the newest event, for one that brings none."""
        row = self._one("SELECT virtual_now FROM events WHERE run_id=? ORDER BY seq DESC LIMIT 1", run_id)
        return json.loads(row["virtual_now"]) if row else None

    def unfinished_events(self, run_id: str) -> list[dict]:
        """Events whose work never ended (queued, running at a crash) or failed, in order."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM events WHERE run_id=? AND state IN ('queued','running','failed','deferred') "
                "ORDER BY seq", (run_id,)).fetchall()
        return [dict(r) for r in rows]

    # ---- stop ---------------------------------------------------------
    def set_stop(self, run_id: str, args: dict) -> dict:
        """Records the stop and raises the session's flag in one transaction."""
        now = time.time()
        with self._tx() as db:
            db.execute("INSERT INTO stops (run_id, stop_id, reason, virtual_now, created_at) "
                       "VALUES (?,?,?,?,?) ON CONFLICT(run_id, stop_id) DO NOTHING",
                       (run_id, args["stop_id"], args["reason"],
                        json.dumps(args["virtual_now"]), now))
            db.execute("UPDATE sessions SET stopped_at=? WHERE run_id=? AND stopped_at IS NULL",
                       (now, run_id))
        return self._one("SELECT * FROM stops WHERE run_id=? AND stop_id=?",
                         run_id, args["stop_id"])

    def answer_stop(self, run_id: str, stop_id: str, answer: dict) -> dict:
        with self._tx() as db:
            db.execute("UPDATE stops SET answer=? WHERE run_id=? AND stop_id=? "
                       "AND answer IS NULL", (json.dumps(answer), run_id, stop_id))
        return json.loads(self._one("SELECT answer FROM stops WHERE run_id=? AND stop_id=?",
                                    run_id, stop_id)["answer"])

    # ---- send ledger --------------------------------------------------
    def begin_write(self, run_id: str, key: str, tool: str, args: dict,
                    repeat_safe: bool = False) -> tuple[str, dict | None]:
        """Checks the stop flag and claims the key in ONE transaction, so a stop lands either
        before the write (refused) or after it (the write was already on its way).
        Returns ("stopped", None), ("go", None or the earlier row) or ("exists", ledger row)."""
        now = time.time()
        with self._tx() as db:
            session = db.execute("SELECT stopped_at FROM sessions WHERE run_id=?",
                                 (run_id,)).fetchone()
            if session is None or session["stopped_at"] is not None:
                return "stopped", None
            row = db.execute("SELECT * FROM send_ledger WHERE run_id=? AND idempotency_key=?",
                             (run_id, key)).fetchone()
            if row:
                again = row["state"] == "refused" or (
                    repeat_safe and row["state"] in ("pending", "unknown"))
                if not again:
                    return "exists", dict(row)
                db.execute("UPDATE send_ledger SET state='pending', tool=?, args=?, "
                           "updated_at=? WHERE run_id=? AND idempotency_key=?",
                           (tool, json.dumps(args), now, run_id, key))
                return "go", dict(row)
            db.execute("INSERT INTO send_ledger (run_id, idempotency_key, tool, args, state, "
                       "created_at, updated_at) VALUES (?,?,?,?,'pending',?,?)",
                       (run_id, key, tool, json.dumps(args), now, now))
        return "go", None

    def end_write(self, run_id: str, key: str, state: str, result=None) -> None:
        with self._tx() as db:
            db.execute("UPDATE send_ledger SET state=?, result=?, updated_at=? "
                       "WHERE run_id=? AND idempotency_key=?",
                       (state, json.dumps(result), time.time(), run_id, key))

    def write_state(self, run_id: str, key: str) -> str | None:
        row = self._one("SELECT state FROM send_ledger WHERE run_id=? AND idempotency_key=?", run_id, key)
        return row["state"] if row else None

    def open_writes(self, run_id: str) -> int:
        """World writes with no known outcome."""
        return self._one("SELECT COUNT(*) AS n FROM send_ledger WHERE run_id=? "
                         "AND state IN ('pending','unknown')", run_id)["n"]

    def erase(self, run_id: str, about) -> int:
        """Takes the content out of every event and write for which about(text) is true, because a person asked for it.
        The ids, states and keys that stop a repeat stay; a key that names the person becomes its hash."""
        n = 0
        with self._tx() as db:
            for r in db.execute("SELECT seq, payload, result, answer FROM events WHERE run_id=?", (run_id,)).fetchall():
                if about(r["payload"]) or about(r["result"] or "") or about(r["answer"] or ""):
                    db.execute("UPDATE events SET payload='{}' WHERE seq=?", (r["seq"],))
                    n += 1
            for r in db.execute("SELECT rowid AS id, idempotency_key AS k, args, result FROM send_ledger WHERE run_id=?", (run_id,)).fetchall():
                if about(r["k"]) or about(r["args"]) or about(r["result"] or ""):
                    db.execute("UPDATE send_ledger SET idempotency_key=?, args='{}', result=NULL WHERE rowid=?",
                               ("erased:" + hashlib.sha256(r["k"].encode()).hexdigest(), r["id"]))
                    n += 1
        with self._lock:
            self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        return n

    # ---- first answer per message id (webhook-id, relay message_id) ----
    def get_webhook_response(self, webhook_id: str) -> dict | None:
        with self._tx() as db:
            row = db.execute("SELECT status, media_type, body FROM webhook_responses "
                             "WHERE webhook_id=?", (webhook_id,)).fetchone()
            if row:
                db.execute("UPDATE webhook_responses SET repeats=repeats+1 WHERE webhook_id=?",
                           (webhook_id,))
        return dict(row) if row else None

    def save_webhook_response(self, webhook_id: str, status: int, media_type: str | None,
                              body: bytes) -> None:
        with self._tx() as db:
            db.execute("INSERT OR IGNORE INTO webhook_responses (webhook_id, status, media_type, "
                       "body, created_at) VALUES (?,?,?,?,?)",
                       (webhook_id, status, media_type, body, time.time()))
