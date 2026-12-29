"""An optional index over raw messages. No generated summaries or model calls."""

import re
import unicodedata
from collections import Counter
from datetime import date

from .store import number, string

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS archived(
        mid INTEGER PRIMARY KEY REFERENCES msg(id) ON DELETE CASCADE,
        n INTEGER NOT NULL, day TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS raw_post(
        scope TEXT NOT NULL, term TEXT NOT NULL, mid INTEGER NOT NULL
        REFERENCES archived(mid) ON DELETE CASCADE, tf INTEGER NOT NULL,
        PRIMARY KEY(scope,term,mid)) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS raw_by_mid ON raw_post(mid)",
    """CREATE TABLE IF NOT EXISTS receipt(
        scope TEXT NOT NULL, session TEXT NOT NULL, request_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL, uid INTEGER NOT NULL REFERENCES msg(id) ON DELETE CASCADE,
        aid INTEGER NOT NULL REFERENCES msg(id) ON DELETE CASCADE,
        PRIMARY KEY(scope,session,request_id)) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS receipt_user ON receipt(uid)",
    "CREATE INDEX IF NOT EXISTS receipt_assistant ON receipt(aid)",
)
WORDS = re.compile(r"[\u3400-\u9fff]+|[^\W_\u3400-\u9fff]+")
STOP = set(
    """the a an did do does is am are was were be been being would will can could should
you your me my we our i who when what where how why which that this it they their them at
of to as for about in on by from with and or so have had has there any please give tell
怎么 什么 多少 请问 一下 那个 这个 来着 可以 是否 的是 了吗 吗 呢 的 了""".split()
)


def features(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    for w in WORDS.findall(normalized):
        if "\u3400" <= w[0] <= "\u9fff":
            for i in range(max(1, len(w) - 1)):
                pair = w[i : i + 2]
                if pair not in STOP:
                    yield pair
        elif w not in STOP and 1 < len(w) <= 80:
            yield w


def insert(c, scope, session, role, text, ts, index, day=""):
    if role not in ("user", "assistant"):
        raise ValueError("invalid role")
    text = string(text, "message", 100000)
    if day:
        day = date.fromisoformat(day.replace("/", "-")).isoformat()
    if type(index) is not bool:
        raise ValueError("index must be bool")
    mid = c.execute(
        "INSERT INTO msg(scope,session,role,text,ts) VALUES(?,?,?,?,?)",
        (scope, session, role, text, ts),
    ).lastrowid
    if index:
        freq = Counter(features(text))
        c.execute("INSERT INTO archived VALUES(?,?,?)", (mid, sum(freq.values()), day))
        c.executemany(
            "INSERT INTO raw_post VALUES(?,?,?,?)", ((scope, k, mid, v) for k, v in freq.items())
        )
    return mid


def check_dense(mapping):
    """Cosine scores must refer to message IDs, never to unscoped text."""
    if mapping is None:
        return ()
    if len(mapping) > 64:
        raise ValueError("pass only the top 64 semantic scores")
    pairs = []
    for mid, score in mapping.items():
        if type(mid) is not int or not 0 < mid < 2**63 or not -1 <= number(score) <= 1:
            raise ValueError("invalid message id or cosine")
        if score > 0:
            pairs.append((mid, float(score)))
    return tuple(sorted(pairs))


def rank(c, scope, session, query, dense, neighbors, limit=24):
    """Bounded sparse shortlist + optional external semantic shortlist."""
    tokens = list(dict.fromkeys(features(query)))[:32]
    args = [scope]
    constraint = "m.scope=?"
    if session is not None:
        args.append(session)
        constraint += " AND m.session=?"
    sparse = {}
    if tokens:
        marks = ",".join("?" for _ in tokens)
        # Downweight common terms and very long turns. df is local to the requested scope/session.
        sql = f"""WITH hits AS (
            SELECT p.mid,p.tf,a.n,COUNT(*) OVER(PARTITION BY p.term) df
            FROM raw_post p JOIN archived a ON a.mid=p.mid JOIN msg m ON m.id=p.mid
            WHERE p.scope=? AND p.term IN ({marks}) AND {constraint}
        )
        SELECT mid,sum((tf*1.0/(tf+0.45+n/60.0))/(1.0+df*0.12)) AS s
        FROM hits GROUP BY mid ORDER BY s DESC,mid DESC LIMIT 48"""
        sparse = dict(c.execute(sql, [scope, *tokens, *args]))
    semantic = dict(dense)
    candidates = sorted(set(sparse) | set(semantic))
    if not candidates:
        return []
    marks = ",".join("?" for _ in candidates)
    # Check both the scope and the opt-in bit even for externally supplied IDs.
    valid = {
        r[0]
        for r in c.execute(
            f"""SELECT m.id FROM msg m JOIN archived a ON a.mid=m.id
            WHERE m.id IN ({marks}) AND {constraint}""",
            candidates + args,
        )
    }
    scale = max(sparse.values(), default=1.0)
    weight = 0.58 if valid.intersection(semantic) else 0.0
    score = {
        i: (1 - weight) * sparse.get(i, 0.0) / scale + weight * semantic.get(i, 0.0)
        for i in valid
    }
    if not score:
        return []
    ranked = sorted(score, key=lambda i: (-score[i], -i))[:limit]
    select = "SELECT m.*,a.day FROM msg m JOIN archived a ON a.mid=m.id WHERE "
    rows = {
        r["id"]: dict(r)
        for r in c.execute(
            select + constraint + " AND m.id IN (" + ",".join("?" for _ in ranked) + ")",
            args + ranked,
        )
    }
    expanded = {}
    if neighbors:
        # Only the immediate next turn, within the same session. No jumping over a private turn.
        for mid in ranked[:3]:
            seed = rows[mid]
            if not seed["text"].rstrip().endswith(("?", "？")):
                continue
            follow = c.execute(
                select
                + """m.id=(
                SELECT id FROM msg WHERE scope=? AND session=? AND id>? ORDER BY id LIMIT 1)
                AND m.scope=? AND m.session=?""",
                (scope, seed["session"], mid, scope, seed["session"]),
            ).fetchone()
            if follow and not follow["text"].rstrip().endswith(("?", "？")):
                fid = follow["id"]
                bonus = 0.98 * score[mid]
                if bonus > score.get(fid, 0):
                    score[fid] = bonus
                    expanded[fid] = mid
                    rows[fid] = dict(follow)
    return [
        dict(rows[i], score=score[i], via=expanded.get(i))
        for i in sorted(rows, key=lambda i: (-score[i], -i))[:limit]
    ]
