"""Optional, local token counters. Exact model wrappers can supply their own callable."""

from functools import lru_cache


def bpe_counter(encoding="o200k_base", per_message=4, prefix=3):
    """Counts role + content tokens plus *assumed* framing. Not a billing API."""
    if any(type(n) is not int or n < 0 for n in (prefix, per_message)):
        raise ValueError("framing must be a nonnegative integer")
    import tiktoken

    enc = tiktoken.get_encoding(encoding)

    @lru_cache(maxsize=256)
    def small(text):
        return len(enc.encode_ordinary(text))

    def tokens(text):
        return small(text) if len(text) < 4096 else len(enc.encode_ordinary(text))

    def count(messages):
        return prefix + sum(
            per_message + tokens(m["role"]) + tokens(m["content"]) for m in messages
        )

    count.unit = f"{encoding} + assumed framing ({per_message}/message, {prefix} prefix)"
    count.clear = small.cache_clear
    count.clear_mini_context_cache = small.cache_clear
    return count
