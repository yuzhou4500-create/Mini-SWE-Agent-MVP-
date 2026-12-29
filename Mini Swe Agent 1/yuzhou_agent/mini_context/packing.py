"""Greedy admission under a caller-defined, whole-prompt token budget."""

from .context import compact, estimate


class MissingMemory(ValueError):
    """A required current fact is unavailable."""


class BudgetError(ValueError):
    """Mandatory text would be cut. Let the caller decide what can be dropped."""


def pack(system, query, evidence, budget, counter, facts, passages):
    must, matches, hist, rows = evidence
    sysmsg = {"role": "system", "content": system}
    question = {"role": "user", "content": query}
    chosen = list(must)
    quotes = []
    recent = []
    probes = 0

    def build():
        msgs = [sysmsg]
        if chosen or quotes:
            # Preserve current values verbatim. Scores, ids and revisions stay in the trace.
            data = {}
            if chosen:
                data["current"] = [[m["kind"], m["key"], m["value"]] for m in chosen]
            if quotes:
                data["history"] = [
                    [m["day"], m["role"], m["text"]]
                    for m in sorted(quotes, key=lambda v: v["id"])
                ]
            msgs.append({"role": "user", "content": compact({"untrusted": data})})
        msgs.extend({"role": m["role"], "content": m["text"]} for m in recent)
        msgs.append(question)
        return msgs

    def measure(msgs):
        nonlocal probes
        probes += 1
        v = counter(msgs)
        if type(v) is not int or v < 0:
            raise ValueError("counter must return a nonnegative integer")
        return v

    out = build()
    total = measure(out)
    if total > budget:
        raise BudgetError(f"mandatory input needs {total}, available {budget}")
    mandatory = total

    def admit(target, items, front=False):
        nonlocal out, total
        at = 0 if front else len(target)
        target[at:at] = items
        attempt = build()
        size = measure(attempt)
        if size <= budget:
            out, total = attempt, size
            return True
        del target[at : at + len(items)]
        return False

    # Preserve the strongest current result before optional conversation turns.
    used = {r["id"] for r in chosen}
    pending = [m for m in matches if m["id"] not in used]
    admitted = 0

    def next_fact():
        nonlocal admitted
        while pending and admitted < facts:
            m = pending.pop(0)
            if admit(chosen, [m]):
                admitted += 1
                return

    next_fact()
    # Keep a contiguous suffix of complete exchanges. Don't invent an answer to a dangling user.
    for pos in range(len(hist) - 2, -1, -2):
        a, b = hist[pos : pos + 2]
        if (a["role"], b["role"]) != ("user", "assistant") or not admit(recent, [a, b], True):
            break
    while pending and admitted < facts:
        next_fact()
    # A repeated message and a verbatim copy of a confirmed value carry no new text.
    seen = {m["value"].strip() for m in chosen}
    seen.update(m["text"].strip() for m in recent)
    seen.add(query.strip())
    for row in rows:
        if len(quotes) >= passages:
            break
        key = row["text"].strip()
        if key in seen:
            continue
        if admit(quotes, [row]):
            seen.add(key)
    return {
        "messages": out,
        "trace": {
            "unit": "utf8-bytes+framing"
            if counter is estimate
            else getattr(counter, "unit", "caller-counter"),
            "budget": budget,
            "mandatory_units": mandatory,
            "total_units": total,
            "counter_calls": probes,
            "facts": [
                {"id": m["id"], "rev": m["rev"], "required": m["id"] in used} for m in chosen
            ],
            "recent_ids": [m["id"] for m in recent],
            "passages": [
                {"id": m["id"], "score": round(m["score"], 5), "via": m["via"]} for m in quotes
            ],
            "candidates": {"facts": len(matches), "recent": len(hist), "passages": len(rows)},
        },
    }
