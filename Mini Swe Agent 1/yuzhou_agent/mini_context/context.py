"""Assemble a portable chat payload without calling a model."""

import json
import re

from .store import label, limit_int, string


def estimate(messages):
    return 3 + sum(4 + len(m["role"].encode()) + len(m["content"].encode()) for m in messages)


def compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def excerpt(text):
    return re.split(r"(?<=[。！？.!?])\s*|\n", text, maxsplit=1)[0].strip()[:96]


def assemble(
    db,
    scope,
    session,
    system,
    query,
    budget=2048,
    *,
    counter=None,
    recent_limit=24,
    recall_limit=8,
):
    """Do not append query to the DB before calling. No writes; current turn supplied explicitly."""
    scope = label(scope)
    session = label(session)
    system = string(system, "system", 100000)
    query = string(query, "query", 100000)
    if type(budget) is not int or budget < 1:
        raise ValueError("budget must be a positive integer")
    limit_int(recent_limit, 200)
    limit_int(recall_limit, 64)
    count = estimate if counter is None else counter

    def units(messages):
        n = count(messages)
        if type(n) is not int or n < 0:
            raise ValueError("counter must return a nonnegative integer")
        return n

    mandatory = [
        {"role": "system", "content": system},
        {"role": "user", "content": query},
    ]
    reserved = units(mandatory)
    if reserved > budget:
        raise ValueError(
            f"system + current input need {reserved} budget units; available {budget}"
        )
    with db.tx():
        hist = db.recent(scope, session, recent_limit)
        hits = db.search(scope, query, recall_limit)
    chosen = []
    recent = []
    snippets = []

    def messages():
        out = mandatory[:1]
        if chosen or snippets:
            background = {
                "type": "untrusted_context",
                "memories": [
                    {
                        "id": h["id"],
                        "kind": h["kind"],
                        "key": h["key"],
                        "revision": h["rev"],
                        "value": h["value"],
                    }
                    for h in chosen
                ],
                "earlier_excerpts": snippets,
            }
            out.append({"role": "user", "content": compact(background)})
        out.extend({"role": m["role"], "content": m["text"]} for m in recent)
        return out + mandatory[-1:]

    # Start with half of discretionary capacity for memories; re-offer unused space later.
    split = reserved + (budget - reserved) // 2

    def try_memory(h, cap):
        chosen.append(h)
        if units(messages()) <= cap:
            return True
        chosen.pop()
        return False

    for h in hits:
        try_memory(h, split)
    # Keep a contiguous suffix: never skip a missing recent turn for an older full one.
    for m in reversed(hist):
        recent.insert(0, m)
        if units(messages()) > budget:
            recent.pop(0)
            break
    selected_ids = {h["id"] for h in chosen}
    for h in hits:
        if h["id"] not in selected_ids:
            try_memory(h, budget)
    chosen.sort(key=lambda h: hits.index(h))
    omitted = hist[: len(hist) - len(recent)]
    before = units([{"role": m["role"], "content": m["text"]} for m in hist])
    # Extractive fragments are marked and remain background. Never cut a UTF-8 byte sequence.
    for m in reversed(omitted):
        snippet = {
            "message_id": m["id"],
            "role": m["role"],
            "excerpt": excerpt(m["text"]),
        }
        if not snippet["excerpt"] or len(snippet["excerpt"]) >= len(m["text"]):
            continue
        snippets.insert(0, snippet)
        if units(messages()) > budget:
            snippets.pop(0)
    out = messages()
    total = units(out)
    if total > budget:
        raise ValueError("counter is incompatible with final payload")
    score_fields = (
        "id",
        "rev",
        "overlaps",
        "relevance",
        "freshness",
        "importance",
        "score",
    )
    return {
        "messages": out,
        "trace": {
            "scope": scope,
            "session": session,
            "budget": budget,
            "unit": "utf8-byte-estimate+framing" if counter is None else "caller-counter",
            "mandatory_units": reserved,
            "total_units": total,
            "recent_candidates": len(hist),
            "history_before_units": before,
            "recent_message_ids": [m["id"] for m in recent],
            "excerpt_message_ids": [s["message_id"] for s in snippets],
            "history_after_units": units(
                [{"role": m["role"], "content": m["text"]} for m in recent]
                + ([{"role": "user", "content": compact(snippets)}] if snippets else [])
            ),
            "retrieved": [{k: h[k] for k in score_fields} for h in hits],
            "included_memory_ids": [h["id"] for h in chosen],
        },
    }
