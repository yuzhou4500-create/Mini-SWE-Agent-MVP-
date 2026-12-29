"""SQLite storage for complete sessions, task progress and tool results."""

from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import threading
import uuid

from .session_engine import SessionEngine


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class MemoryStore:
    def __init__(self, path: Path | None = None):
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path) if path is not None else ":memory:", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        if path is not None:
            self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                metadata TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS turns (
                seq INTEGER PRIMARY KEY,
                id TEXT NOT NULL UNIQUE,
                session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                mode TEXT NOT NULL,
                user_entry TEXT NOT NULL,
                assistant_entry TEXT,
                question TEXT NOT NULL,
                answer TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'running',
                progress TEXT NOT NULL DEFAULT '{}',
                capsule TEXT
            );
            CREATE INDEX IF NOT EXISTS turns_session_mode ON turns(session_id, mode, seq);
            CREATE TABLE IF NOT EXISTS model_replies (
                turn_id TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
                step INTEGER NOT NULL,
                response TEXT NOT NULL,
                PRIMARY KEY (turn_id, step)
            );
            CREATE TABLE IF NOT EXISTS tool_results (
                ref TEXT PRIMARY KEY,
                turn_id TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
                step INTEGER NOT NULL,
                name TEXT NOT NULL,
                args TEXT NOT NULL,
                result TEXT NOT NULL,
                is_error INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS results_turn ON tool_results(turn_id, step);
            CREATE TABLE IF NOT EXISTS preferences (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
        """)

        self.engine = SessionEngine(self._db)

    def prepare_context(self, session_id, mode, prompt, question, counter, **kwargs):
        with self._lock:
            self.engine.counter = counter
            return self.engine.prepare(mode, session_id, prompt, question, **kwargs)

    @contextmanager
    def _transaction(self):
        with self._lock, self._db:
            yield self._db

    def close(self):
        with self._lock:
            self.engine.clear_cache()
            self._db.close()

    def sessions(self):
        with self._transaction() as db:
            return [json.loads(row["metadata"]) for row in db.execute("SELECT metadata FROM sessions")]

    def add_session(self, metadata):
        with self._transaction() as db:
            db.execute("INSERT OR IGNORE INTO sessions VALUES (?, ?)",
                       (metadata["session_id"], _encode(metadata)))

    def clear_session(self, session_id, metadata=None):
        with self._transaction() as db:
            self.engine.clear_cache()
            if metadata is None:
                db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            else:
                db.execute("DELETE FROM turns WHERE session_id = ?", (session_id,))
                db.execute("UPDATE sessions SET metadata = ? WHERE id = ?", (_encode(metadata), session_id))

    def start_turn(self, metadata, entry):
        with self._transaction() as db:
            db.execute("UPDATE sessions SET metadata = ? WHERE id = ?",
                       (_encode(metadata), metadata["session_id"]))
            db.execute("""
                INSERT INTO turns(id, session_id, mode, user_entry, question) VALUES (?, ?, ?, ?, ?)
            """, (entry["id"], metadata["session_id"], entry["mode"], _encode(entry), entry["content"]))

    def finish_turn(self, turn_id, metadata, entry):
        with self._transaction() as db:
            db.execute("""
                UPDATE turns SET assistant_entry = ?, answer = ?, status = ? WHERE id = ?
            """, (_encode(entry), entry["content"], entry["status"], turn_id))
            db.execute("UPDATE sessions SET metadata = ? WHERE id = ?",
                       (_encode(metadata), metadata["session_id"]))

            self.engine.capture(db.execute("SELECT * FROM turns WHERE id=?", (turn_id,)).fetchone())

    def record_model(self, turn_id, step, response):
        with self._transaction() as db:
            db.execute("INSERT INTO model_replies VALUES (?, ?, ?)", (turn_id, step, _encode(response)))

    def update_progress(self, turn_id, progress):
        with self._transaction() as db:
            db.execute("UPDATE turns SET progress = ? WHERE id = ?", (_encode(progress), turn_id))

    def record_result(self, turn_id, step, name, args, result, is_error, progress):
        ref = uuid.uuid4().hex[:16]
        with self._transaction() as db:
            db.execute("INSERT INTO tool_results VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (ref, turn_id, step, name, _encode(args), result, bool(is_error)))
            db.execute("UPDATE turns SET progress = ? WHERE id = ?", (_encode({**progress, "result_ref": ref}), turn_id))
        return ref

    def history(self, session_id):
        with self._transaction() as db:
            rows = db.execute("""
                SELECT user_entry, assistant_entry FROM turns WHERE session_id = ? ORDER BY seq
            """, (session_id,))
            return [json.loads(entry) for row in rows for entry in row if entry is not None]

    def message_count(self, session_id):
        with self._transaction() as db:
            return db.execute("""
                SELECT COUNT(*) + COUNT(assistant_entry) FROM turns WHERE session_id = ?
            """, (session_id,)).fetchone()[0]

    def recent(self, session_id, mode, *, limit=32):
        with self._transaction() as db:
            return db.execute("""
                SELECT id, question, answer, status, progress FROM turns
                WHERE session_id = ? AND mode = ? AND assistant_entry IS NOT NULL AND capsule IS NULL
                ORDER BY seq DESC LIMIT ?
            """, (session_id, mode, limit)).fetchall()

    def compact(self, items):
        with self._transaction() as db:
            db.executemany("UPDATE turns SET capsule = ? WHERE id = ? AND capsule IS NULL", items)

    def search(self, session_id, mode, terms, limit=4, *, archived_only=False):
        terms = tuple(terms)[:8]
        if not terms:
            return []
        matches = " + ".join("(instr(lower(question || ' ' || answer), ?) > 0)" for _ in terms)
        archive_filter = "AND capsule IS NOT NULL AND status='completed'" if archived_only else ""
        with self._transaction() as db:
            return db.execute(f"""
                SELECT id, substr(question, 1, 460) AS question, substr(answer, 1, 640) AS answer,
                       status, progress, capsule, {matches} AS relevance
                FROM turns WHERE session_id = ? AND mode = ? AND assistant_entry IS NOT NULL
                {archive_filter} AND relevance > 0
                ORDER BY relevance DESC, seq DESC LIMIT ?
            """, (*terms, session_id, mode, limit)).fetchall()

    def recent_capsules(self, session_id, limit=2):
        with self._transaction() as db:
            return db.execute("""
                SELECT id, capsule FROM turns WHERE session_id = ? AND mode = 'agent'
                AND status = 'completed' AND capsule IS NOT NULL ORDER BY seq DESC LIMIT ?
            """, (session_id, limit)).fetchall()

    def previous_task(self, session_id, current_id):
        with self._transaction() as db:
            row = db.execute("""
                SELECT id, status, progress FROM turns WHERE session_id = ? AND mode = 'agent' AND id <> ?
                ORDER BY seq DESC LIMIT 1
            """, (session_id, current_id)).fetchone()
            if row is None:
                return None
            return {"turn_id": row["id"], "status": row["status"], **json.loads(row["progress"])}

    def task_results(self, turn_id):
        with self._transaction() as db:
            rows = db.execute("""
                SELECT ref, step, name, is_error FROM tool_results
                WHERE turn_id = ? ORDER BY rowid DESC LIMIT 8
            """, (turn_id,))
            return [dict(row) for row in rows]

    def read_result(self, session_id, ref, offset=0, limit=480):
        with self._transaction() as db:
            row = db.execute("""
                SELECT name, is_error, length(result) AS total_chars, substr(result, ?, ?) AS text
                FROM tool_results JOIN turns ON turns.id = tool_results.turn_id
                WHERE turns.session_id = ? AND ref = ?
            """, (offset + 1, limit, session_id, ref)).fetchone()
            if row is None:
                return None
            next_offset = offset + len(row["text"])
            return {**dict(row), "ref": ref, "offset": offset,
                    "next_offset": next_offset if next_offset < row["total_chars"] else None}

    def read_turn(self, session_id, turn_id, role, offset=0, limit=480, *, mode=None):
        if role not in {"user", "assistant"}:
            raise ValueError("role 必须是 user 或 assistant")
        field = "question" if role == "user" else "answer"
        with self._transaction() as db:
            row = db.execute(f"""
                SELECT status, length({field}) AS total_chars, substr({field}, ?, ?) AS text
                FROM turns WHERE session_id = ? AND id = ? AND (? IS NULL OR mode = ?)
            """, (offset + 1, limit, session_id, turn_id, mode, mode)).fetchone()
            if row is None:
                return None
            next_offset = offset + len(row["text"])
            return {**dict(row), "turn_id": turn_id, "role": role, "offset": offset,
                    "next_offset": next_offset if next_offset < row["total_chars"] else None}

    def preferences(self):
        with self._transaction() as db:
            return dict(db.execute("SELECT key, value FROM preferences ORDER BY key").fetchall())

    def set_preference(self, key, value):
        with self._transaction() as db:
            if value:
                db.execute("INSERT OR REPLACE INTO preferences VALUES (?, ?)", (key, value))
            else:
                db.execute("DELETE FROM preferences WHERE key = ?", (key,))
