"""Minimal streaming adapter for a synchronous, text-only chat client."""


def stream_turn(
    engine,
    scope,
    session,
    system,
    query,
    generate,
    *,
    request_id=None,
    remember=(),
    index=True,
    **options,
):
    """Yield fragments immediately. Commit only when the upstream iterator ends normally.

    generate(messages) must raise on error or incomplete output. The caller configures
    output length, timeouts and authentication on that client. No automatic API retry.
    """
    payload = engine.prepare(scope, session, system, query, **options)
    parts = []
    size = 0
    for piece in generate(payload["messages"]):
        if not isinstance(piece, str):
            raise TypeError("expected a text fragment")
        if not piece:
            continue
        size += len(piece)
        if size > 100000 or "\0" in piece:
            raise ValueError("reply exceeds local message constraints")
        parts.append(piece)
        yield piece
    engine.record(
        scope,
        session,
        query,
        "".join(parts),
        remember=remember,
        request_id=request_id,
        index=index,
    )
