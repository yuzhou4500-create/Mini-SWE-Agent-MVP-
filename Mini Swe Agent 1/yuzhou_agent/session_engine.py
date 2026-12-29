"""Run the bundled Mini Context v2 in the same transaction as Yuzhou turns."""
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime
import json
import time

from .mini_context import Engine, archive, estimate, store


class SessionEngine(Engine):
    """MemoryStore owns and serializes the connection. Never change its application_id."""

    def __init__(self, connection):
        self.conn = connection
        self.clock = time.time
        self.counter = estimate  # Set by prepare_context while holding the store lock.
        self.cache_size = 32
        self._cache = OrderedDict()
        self._stamp = None
        with self.tx(True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS yuzhou_mini_schema(version INTEGER PRIMARY KEY)")
            version = db.execute("SELECT version FROM yuzhou_mini_schema").fetchone()
            if version is None:
                for statement in (*store.SCHEMA, *archive.SCHEMA):
                    db.execute(statement)
                db.execute("INSERT INTO yuzhou_mini_schema VALUES (2)")
                db.execute("""
                    CREATE TRIGGER yuzhou_drop_memory AFTER DELETE ON turns BEGIN
                        DELETE FROM msg WHERE id IN (
                            SELECT uid FROM receipt WHERE scope=OLD.mode AND session=OLD.session_id
                                AND request_id=OLD.id
                            UNION ALL
                            SELECT aid FROM receipt WHERE scope=OLD.mode AND session=OLD.session_id
                                AND request_id=OLD.id
                        );
                    END
                """)
            elif version[0] != 2:
                raise ValueError("不支持的 Yuzhou 记忆索引版本")
            # Backfill only completed, missing turns, including ones from older clients.
            for row in db.execute("""
                SELECT t.* FROM turns t LEFT JOIN receipt r
                  ON r.scope=t.mode AND r.session=t.session_id AND r.request_id=t.id
                WHERE t.status='completed' AND r.uid IS NULL ORDER BY t.seq
            """):
                self.capture(row)

    @contextmanager
    def tx(self, write=False):
        # Nested inside the original SQLite write, so a failed write cannot leave orphaned memory.
        self.conn.execute("SAVEPOINT yuzhou_mini")
        try:
            yield self.conn
        except BaseException:
            self.conn.execute("ROLLBACK TO yuzhou_mini")
            self.clear_cache()
            raise
        finally:
            self.conn.execute("RELEASE yuzhou_mini")

    def capture(self, row):
        if row is None or row["status"] != "completed":
            return
        question, answer = row["question"], row["answer"]
        # Keep source cards in the display log. Do not replay raw web snippets as assistant instructions.
        entry = json.loads(row["assistant_entry"])
        if entry.get("protocol") == "web" and entry.get("sources"):
            answer = "联网检索摘要（仅供参考）：" + entry.get("summary", "")
        # Preserve unindexable payloads intact in the original turns table.
        if any(not s.strip() or len(s) > 100000 or "\0" in s for s in (question, answer)):
            return
        if not 0 < len(row["session_id"]) <= 200 or row["session_id"].strip() != row["session_id"]:
            return
        stamp = json.loads(row["user_entry"]).get("created_at")
        try:
            when = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() if stamp else time.time()
        except (ValueError, OverflowError, OSError):
            when = time.time()
        self.clock = lambda: when
        try:
            self.record(row["mode"], row["session_id"], question, answer, request_id=row["id"])
        finally:
            self.clock = time.time
