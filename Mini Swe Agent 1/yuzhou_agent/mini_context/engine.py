"""Transactional turn capture and snapshot-based context preparation."""

import json
import time
from collections import OrderedDict
from datetime import datetime, timezone
from hashlib import sha256

from . import archive
from .context import estimate
from .packing import MissingMemory, pack
from .store import Store, identity, label, limit_int, number, string


class Engine(Store):
    """Single connection per worker. Open once and reuse across requests."""

    _prefer_term_pk = True

    def __init__(self, path=":memory:", *, clock=time.time, counter=None, cache_size=32):
        self.counter = estimate if counter is None else counter
        self.cache_size = limit_int(cache_size, 256)
        self._cache = OrderedDict()
        self._stamp = None
        super().__init__(path, clock=clock)
        try:
            with self.tx(True) as c:
                for stmt in archive.SCHEMA:
                    c.execute(stmt)
        except BaseException:
            super().close()
            raise

    def clear_cache(self):
        self._cache.clear()
        self._stamp = None

    def _purge_caches(self):
        self.clear_cache()
        clear = getattr(self.counter, "clear_mini_context_cache", None)
        if clear is not None:
            clear()

    def close(self):
        self._purge_caches()
        super().close()

    def forget(self, scope, kind, key):
        self._purge_caches()
        return super().forget(scope, kind, key)

    def erase(self, scope):
        self._purge_caches()
        return super().erase(scope)

    def drop_session(self, scope, session):
        """Remove raw turns, postings and retry receipts. Confirmed facts are independent."""
        self._purge_caches()
        with self.tx(True) as c:
            return c.execute(
                "DELETE FROM msg WHERE scope=? AND session=?", (label(scope), label(session))
            ).rowcount

    def ingest(self, scope, rows):
        """Bulk index authorized (session, role, text, ISO day or '') rows atomically."""
        scope = label(scope)
        now = number(self.clock())
        with self.tx(True) as c:
            return [
                archive.insert(c, scope, label(session), role, text, now, True, day)
                for session, role, text, day in rows
            ]

    def record(
        self, scope, session, question, reply, *, remember=(), request_id=None, index=True
    ):
        """Commit a completed turn and explicit confirmed facts in a single transaction."""
        scope, session = label(scope), label(session)
        now = number(self.clock())
        day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        changes = list(remember)
        if type(index) is not bool:
            raise ValueError("index must be bool")
        if request_id is not None:
            request_id = label(request_id)
            raw = json.dumps(
                [question, reply, changes, index],
                sort_keys=True,
                ensure_ascii=False,
                allow_nan=False,
            )
            digest = sha256(raw.encode()).hexdigest()
        with self.tx(True) as c:
            if request_id is not None:
                prev = c.execute(
                    """SELECT * FROM receipt WHERE scope=? AND session=? AND request_id=?""",
                    (scope, session, request_id),
                ).fetchone()
                if prev:
                    if prev["fingerprint"] != digest:
                        raise ValueError("request_id already used with different content")
                    return (prev["uid"], prev["aid"])
            uid = archive.insert(c, scope, session, "user", question, now, index, day)
            aid = archive.insert(c, scope, session, "assistant", reply, now, index, day)
            for item in changes:
                self._put(c, scope, **item)
            if request_id is not None:
                c.execute(
                    "INSERT INTO receipt VALUES(?,?,?,?,?,?)",
                    (scope, session, request_id, digest, uid, aid),
                )
        return uid, aid

    def _snapshot(
        self,
        scope,
        session,
        query,
        history,
        recent_turns,
        facts,
        passages,
        required,
        dense,
        neighbors,
    ):
        """Cache evidence only. Always repack against the current system, question and budget."""
        key = (
            scope,
            session,
            query,
            history,
            recent_turns,
            facts,
            passages,
            required,
            dense,
            neighbors,
        )
        with self.tx() as c:
            # Establish the read snapshot before checking for commits from other connections.
            c.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            stamp = (c.total_changes, c.execute("PRAGMA data_version").fetchone()[0])
            now = number(self.clock())
            if stamp != self._stamp:
                self.clear_cache()
                self._stamp = stamp
            cached = self._cache.get(key)
            if cached and cached[0] <= now < cached[1]:
                self._cache.move_to_end(key)
                return cached[2], True
            must = []
            for kind, k in required:
                r = c.execute(
                    """SELECT * FROM mem WHERE scope=? AND kind=? AND key=? AND head=1
                    AND (expires IS NULL OR expires>?)""",
                    (scope, kind, k, now),
                ).fetchone()
                if not r:
                    raise MissingMemory(f"missing or expired {kind}/{k}")
                must.append(dict(r))
            matches = (
                self.search(scope, query, min(64, facts + len(must) + 4), now=now)
                if facts
                else []
            )
            recent = (
                self.recent(scope, session, 2 * recent_turns)
                if recent_turns and history != "off"
                else []
            )
            raw = []
            if passages and history in ("session", "scope"):
                raw = archive.rank(
                    c, scope, session if history == "session" else None, query, dense, neighbors
                )
        evidence = (must, matches, recent, raw)
        # Limit staleness of freshness scores; never cache beyond a selected expiry.
        until = min(
            [now + 15] + [m["expires"] for m in must + matches if m["expires"] is not None]
        )
        size = len(query) + sum(
            len(m.get("value", m.get("text", ""))) for section in evidence for m in section
        )
        if self.cache_size and size <= 32768:
            self._cache[key] = (now, until, evidence)
            self._cache.move_to_end(key)
            if len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)
        return evidence, False

    def prepare(
        self,
        scope,
        session,
        system,
        query,
        *,
        window=4096,
        reserve=1024,
        history="session",
        recent_turns=1,
        facts=4,
        passages=3,
        required=(),
        semantic_scores=None,
        neighbors=None,
    ):
        """Return chat messages and a local trace. No model call. Budget is window - reserve."""
        start = time.perf_counter_ns()
        scope, session = label(scope), label(session)
        system = string(system, "system", 100000)
        query = string(query, "query", 100000)
        if type(window) is not int or type(reserve) is not int or not 0 <= reserve < window:
            raise ValueError("require integer 0 <= reserve < window")
        if history not in ("off", "recent", "session", "scope"):
            raise ValueError("history must be off, recent, session or scope")
        # In a known chat the immediate answer often completes a question. Mixed
        # archives require explicit opt-in because turn adjacency can be misleading.
        if neighbors is None:
            neighbors = history == "session"
        if type(neighbors) is not bool:
            raise ValueError("neighbors must be bool")
        limit_int(recent_turns, 12)
        limit_int(facts, 32)
        limit_int(passages, 24)
        required = tuple(dict.fromkeys(identity(*k) for k in required))
        limit_int(len(required), 16)
        dense = archive.check_dense(semantic_scores)
        data, hit = self._snapshot(
            scope,
            session,
            query,
            history,
            recent_turns,
            facts,
            passages,
            required,
            dense,
            neighbors,
        )
        split = time.perf_counter_ns()
        result = pack(system, query, data, window - reserve, self.counter, facts, passages)
        end = time.perf_counter_ns()
        result["trace"].update(
            history=history,
            window=window,
            reserve=reserve,
            cache_hit=hit,
            lookup_ms=round((split - start) / 1e6, 4),
            packing_ms=round((end - split) / 1e6, 4),
        )
        result["trace"]["neighbors"] = (
            neighbors and history in ("scope", "session") and bool(passages)
        )
        return result
