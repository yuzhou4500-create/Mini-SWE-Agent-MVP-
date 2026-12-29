"""Scoped SQLite source of truth. All mutating operations are atomic."""

import math
import re
import sqlite3
import time
import unicodedata
from contextlib import contextmanager

APP_ID = 1296254286
KINDS = ("fact", "preference", "decision", "event")
SCHEMA = [
    "CREATE TABLE msg(id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, session TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('user','assistant')), text TEXT NOT NULL, ts REAL NOT NULL)",
    "CREATE INDEX recent_msg ON msg(scope,session,id DESC)",
    """CREATE TABLE mem(id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
        value TEXT NOT NULL, rev INTEGER NOT NULL, head INTEGER NOT NULL CHECK(head IN (0,1)),
        ts REAL NOT NULL, expires REAL, importance REAL NOT NULL,
        UNIQUE(scope,kind,key,rev), UNIQUE(scope,id))""",
    "CREATE UNIQUE INDEX mem_head ON mem(scope,kind,key) WHERE head=1",
    """CREATE TABLE postings(scope TEXT NOT NULL, term TEXT NOT NULL, mid INTEGER NOT NULL,
        PRIMARY KEY(scope,term,mid), FOREIGN KEY(scope,mid) REFERENCES mem(scope,id) ON DELETE CASCADE) WITHOUT ROWID""",
    "CREATE INDEX posting_record ON postings(scope,mid)",
]


def string(x, name, n, trim=False):
    if not isinstance(x, str) or not x.strip() or len(x) > n or "\x00" in x:
        raise ValueError(f"invalid {name}: non-empty string, max {n} characters, no NUL")
    return x.strip() if trim else x


def label(s):
    return string(s, "scope/session", 200, True)


def identity(kind, key):
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    return kind, unicodedata.normalize("NFKC", string(key, "key", 200, True)).casefold().strip()


def number(v):
    if isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v):
        raise ValueError("expected a finite number")
    return float(v)


def limit_int(n, hi):
    if type(n) is not int or not 0 <= n <= hi:
        raise ValueError(f"expected integer in 0..{hi}")
    return n


def terms(s):
    """Word tokens + adjacent CJK bigrams. No model, stemming or external segmenter."""
    result = set()
    for part in re.findall(
        r"[\u3400-\u9fff]+|[^\W_]+",
        unicodedata.normalize("NFKC", s).casefold().replace("_", " "),
        re.UNICODE,
    ):
        # Mixed-script words separated even if the initial regex consumed both.
        for word in re.findall(r"[\u3400-\u9fff]+|[^\W_\u3400-\u9fff]+", part):
            if "\u3400" <= word[0] <= "\u9fff":
                result.update(word[i : i + 2] for i in range(max(1, len(word) - 1)))
            else:
                result.add(word)
    return result


class Store:
    """Use as a context manager; create a separate connection per thread."""

    _prefer_term_pk = False  # Keep Store/assemble as the v1 comparison path.

    def __init__(self, path=":memory:", clock=time.time):
        self.clock = clock
        self.conn = sqlite3.connect(path, timeout=5, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        try:
            with self.tx(True) as c:
                version = c.execute("PRAGMA user_version").fetchone()[0]
                app = c.execute("PRAGMA application_id").fetchone()[0]
                if (
                    version == 0
                    and app == 0
                    and not c.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                ):
                    for stmt in SCHEMA:
                        c.execute(stmt)
                    c.execute(f"PRAGMA application_id={APP_ID}")
                    c.execute("PRAGMA user_version=1")
                elif (app, version) != (APP_ID, 1):
                    raise ValueError("not a supported Mini Context database; refusing to modify")
        except BaseException:
            self.conn.close()
            raise

    def close(self):
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @contextmanager
    def tx(self, write=False):
        self.conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield self.conn
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def add(self, scope, session, role, text):
        if role not in ("user", "assistant"):
            raise ValueError("role must be user or assistant")
        values = (
            label(scope),
            label(session),
            role,
            string(text, "text", 100000),
            number(self.clock()),
        )
        with self.tx(True) as c:
            return c.execute(
                "INSERT INTO msg(scope,session,role,text,ts) VALUES(?,?,?,?,?)", values
            ).lastrowid

    def recent(self, scope, session, limit=20):
        hits = self.conn.execute(
            "SELECT * FROM msg WHERE scope=? AND session=? ORDER BY id DESC LIMIT ?",
            (label(scope), label(session), limit_int(limit, 200)),
        )
        return [dict(r) for r in hits][::-1]

    def put(self, scope, kind, key, value, importance=0.5, expires=None):
        with self.tx(True) as c:
            return self._put(c, scope, kind, key, value, importance, expires)

    def _put(self, c, scope, kind, key, value, importance=0.5, expires=None):
        scope = label(scope)
        kind, key = identity(kind, key)
        value = string(value, "value", 4096)
        importance = number(importance)
        now = number(self.clock())
        if not 0 <= importance <= 1:
            raise ValueError("importance must be 0..1")
        if expires is not None:
            expires = number(expires)
        row = c.execute(
            "SELECT * FROM mem WHERE scope=? AND kind=? AND key=? AND head=1",
            (scope, kind, key),
        ).fetchone()
        if row and (row["value"], row["importance"], row["expires"]) == (
            value,
            importance,
            expires,
        ):
            return dict(row)
        rev = 1
        if row:
            rev = row["rev"] + 1
            c.execute("UPDATE mem SET head=0 WHERE id=?", (row["id"],))
            c.execute("DELETE FROM postings WHERE scope=? AND mid=?", (scope, row["id"]))
        mid = c.execute(
            "INSERT INTO mem(scope,kind,key,value,rev,head,ts,expires,importance) VALUES(?,?,?,?,?,1,?,?,?)",
            (scope, kind, key, value, rev, now, expires, importance),
        ).lastrowid
        c.executemany(
            "INSERT INTO postings VALUES(?,?,?)",
            ((scope, t, mid) for t in terms(key + " " + value)),
        )
        return dict(c.execute("SELECT * FROM mem WHERE id=?", (mid,)).fetchone())

    def search(self, scope, query, limit=8, *, now=None):
        scope = label(scope)
        limit = limit_int(limit, 64)
        if not isinstance(query, str) or len(query) > 100000:
            raise ValueError("invalid query")
        tokens = sorted(terms(query))[:256]
        if not tokens or not limit:
            return []
        now = number(self.clock() if now is None else now)
        placeholders = ",".join("?" for _ in tokens)
        # Rank inside SQLite; unchanged all-matches scoring but only top-k payloads cross to Python.
        # WITHOUT ROWID: NOT INDEXED excludes the secondary (scope,mid) index.
        # This leaves the table's own (scope,term,mid) key available for point lookups.
        hint = "NOT INDEXED" if self._prefer_term_pk else ""
        sql = f"""WITH candidates AS (
            SELECT p.mid, count(*) AS overlaps FROM postings p {hint}
            WHERE p.scope=? AND p.term IN ({placeholders}) GROUP BY p.mid
        ), metrics AS (
            SELECT m.*, c.overlaps, c.overlaps*1.0/? AS relevance,
                   1.0/(1.0+max(0.0,?-m.ts)/2592000.0) AS freshness
            FROM candidates c CROSS JOIN mem m ON m.id=c.mid
            WHERE m.scope=? AND m.head=1 AND (m.expires IS NULL OR m.expires>?)
        )
        SELECT *, .8*relevance+.1*freshness+.1*importance AS score FROM metrics
        ORDER BY score DESC, ts DESC, id ASC LIMIT ?"""
        return [
            dict(r)
            for r in self.conn.execute(sql, [scope, *tokens, len(tokens), now, scope, now, limit])
        ]

    def forget(self, scope, kind, key):
        kind, key = identity(kind, key)
        with self.tx(True) as c:
            return c.execute(
                "DELETE FROM mem WHERE scope=? AND kind=? AND key=?",
                (label(scope), kind, key),
            ).rowcount

    def erase(self, scope):
        scope = label(scope)
        with self.tx(True) as c:
            return {
                table: c.execute("DELETE FROM " + table + " WHERE scope=?", (scope,)).rowcount
                for table in ("msg", "mem")
            }

    def export(self, scope):
        scope = label(scope)
        with self.tx() as c:
            return {
                "schema": 1,
                "scope": scope,
                **{
                    name: [
                        dict(r)
                        for r in c.execute(
                            "SELECT * FROM " + table + " WHERE scope=? ORDER BY id",
                            (scope,),
                        )
                    ]
                    for name, table in [("messages", "msg"), ("memories", "mem")]
                },
            }
