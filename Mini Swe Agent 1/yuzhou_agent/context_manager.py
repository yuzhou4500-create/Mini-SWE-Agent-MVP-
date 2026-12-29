"""Build budgeted model context from fixed instructions, work and stored memory."""

from __future__ import annotations

import json
import re

from yuzhou_agent.config import CHAT_CONTEXT_BUDGET, CHAT_MAX_OUTPUT_TOKENS
from yuzhou_agent.memory_store import MemoryStore

COMPRESSION_THRESHOLD = 0.70
PROTOCOL_RESERVE = 48
MIN_MESSAGE_TOKENS = 6
TOOL_PREVIEW_TOKENS = 570

MEMORY_TOOLS = [
    {"type": "function", "function": {
        "name": "search_session_memory",
        "description": "用 query 搜索本会话历史。持有 turn_id 时可按 role 和 offset 分页读取问答原文。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "turn_id": {"type": "string"},
            "role": {"type": "string", "enum": ["user", "assistant"]},
            "offset": {"type": "integer", "minimum": 0},
        }},
    }},
    {"type": "function", "function": {
        "name": "read_tool_result", "description": "使用结果引用分页读取本会话中存档的完整工具结果。",
        "parameters": {"type": "object", "properties": {
            "ref": {"type": "string"}, "offset": {"type": "integer", "minimum": 0},
        }, "required": ["ref"]},
    }},
]


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def estimate_tokens(text: str) -> int:
    """An estimate without loading the tokenizer for the selected model."""
    if not text:
        return 0
    word_chars = sum(ch.isascii() and (ch.isalnum() or ch.isspace()) for ch in text)
    punctuation = sum(ch.isascii() and not (ch.isalnum() or ch.isspace()) for ch in text)
    extended = len(text) - word_chars - punctuation
    return int(word_chars / 3.4 + punctuation * 0.7 + extended * 1.2) + 1


def message_tokens(message):
    content = message.get("content")
    total = MIN_MESSAGE_TOKENS + estimate_tokens(content if isinstance(content, str) else _json(content))
    if message.get("tool_calls"):
        total += estimate_tokens(_json(message["tool_calls"]))
    if message.get("tool_call_id"):
        total += estimate_tokens(message["tool_call_id"])
    return total


def _messages_tokens(messages):
    return sum(map(message_tokens, messages))


def _clip(text, tokens):
    if tokens <= 0:
        return ""
    if estimate_tokens(text) <= tokens:
        return text
    low, high = 0, min(len(text), tokens * 4)
    while low < high:
        mid = (low + high + 1) // 2
        if estimate_tokens(text[:mid] + "…") <= tokens:
            low = mid
        else:
            high = mid - 1
    return text[:low].rstrip() + "…"


def _terms(text):
    terms = []
    for word in re.findall(r"[a-z0-9_./-]{2,}|[\u4e00-\u9fff]+", text.lower()[:1200]):
        if word.isascii() or len(word) <= 2:
            terms.append(word)
        else:
            terms.extend(word[i:i + 2] for i in range(len(word) - 1))
    stop = {"the", "and", "to", "帮我", "请问", "一下", "什么", "这个", "继续"}
    return [word for word in dict.fromkeys(terms) if word not in stop][:8]


def _pair(row):
    return [{"role": "user", "content": row["question"]}, {"role": "assistant", "content": row["answer"]}]


def _capsule(row):
    progress = json.loads(row["progress"])
    data = {
        "任务": _clip(row["question"], 105),
        "结论": _clip(row["answer"], 160),
        "状态": row["status"],
    }
    for key in ("name", "outcome", "result_ref", "plan_id"):
        if key in progress:
            data[key] = progress[key]
    return _json(data)


class ContextManager:
    def __init__(self, store: MemoryStore, session_id: str):
        self.store = store
        self.session_id = session_id

    @staticmethod
    def output_reserve(window):
        return max(32, min(4096, window // 5))

    def select_tools(self, tools, user_input, window):
        tools = [tool for tool in tools if tool["function"]["name"] not in MEMORY_TOOL_NAMES]
        tools = [*tools, *MEMORY_TOOLS]
        allowance = int(window * 0.45)
        if estimate_tokens(_json(tools)) <= allowance:
            return tools
        terms = _terms(user_input)
        tools.sort(key=lambda t: (
            sum(term in _json(t["function"]).lower() for term in terms),
            t["function"]["name"] in {"list_files", "read_file", *MEMORY_TOOL_NAMES},
        ), reverse=True)
        selected = []
        for tool in tools:
            if estimate_tokens(_json([*selected, tool])) <= allowance:
                selected.append(tool)
        return selected

    def chat_messages(self, prompt, user_input):
        fixed = [{"role": "system", "content": prompt}]
        current = {"role": "user", "content": user_input}
        remaining = CHAT_CONTEXT_BUDGET - CHAT_MAX_OUTPUT_TOKENS - _messages_tokens([*fixed, current])
        if remaining < 0:
            raise ValueError("这条消息超出日常聊天的输入预算。请缩短消息，或切换到工具模式。")
        return self.store.prepare_context(
            self.session_id, "chat", prompt, user_input, _messages_tokens,
            window=CHAT_CONTEXT_BUDGET, reserve=CHAT_MAX_OUTPUT_TOKENS,
            recent_turns=4, passages=4, facts=0,
        )["messages"]

    def agent_messages(self, prompt, user_input, turn_id, tools, groups, window):
        system = {"role": "system", "content": prompt}
        current = {"role": "user", "content": user_input}
        fixed_cost = _messages_tokens([system, current]) + (estimate_tokens(_json(tools)) if tools else 0)
        remaining = window - self.output_reserve(window) - PROTOCOL_RESERVE - fixed_cost
        if remaining < 0:
            raise ValueError("当前消息和必要工具定义超出模型上下文预算。请缩短消息或改用更大的上下文。")

        work = []
        for group in reversed(groups):
            cost = _messages_tokens(group)
            if cost > remaining:
                break
            work.append(group)
            remaining -= cost
        omitted = groups[:len(groups) - len(work)]
        work_cost = _messages_tokens(msg for group in work for msg in group)
        notes = []
        if omitted:
            notes.append("当前任务最近已存档的工具结果（使用 ref 查询）：" + _json(self.store.task_results(turn_id)))
        continuing = any(hint in user_input.lower() for hint in ("继续", "上次", "之前", "接着", "continue", "previous"))
        previous = self.store.previous_task(self.session_id, turn_id) if continuing else None
        if previous and previous["status"] in {"running", "max_steps", "error"}:
            notes.append("上次任务未正常完成：" + _json(previous))

        rows = self.store.recent(self.session_id, "agent", limit=window // (2 * MIN_MESSAGE_TOKENS) + 1)
        estimated = fixed_cost + work_cost + sum(_messages_tokens(_pair(row)) for row in rows)
        soft_limit = int(window * COMPRESSION_THRESHOLD)
        notes_reserve = min(remaining, window // 10) if notes or rows else 0
        recent_limit = remaining - notes_reserve
        if estimated >= soft_limit:
            recent_limit = min(recent_limit, window // 4, max(0, soft_limit - fixed_cost - work_cost))
        recent = []
        used = 0
        for row in rows:
            pair = _pair(row)
            cost = _messages_tokens(pair)
            if used + cost > recent_limit:
                break
            used += cost
            recent.append(pair)
        retired = rows[len(recent):]
        if retired:
            self.store.compact((_capsule(row), row["id"]) for row in retired)

        terms = _terms(user_input)
        relevant = self.store.search(self.session_id, "agent", terms, archived_only=True)
        if not relevant and continuing:
            relevant = self.store.recent_capsules(self.session_id, limit=1)
        for key, value in self.store.preferences().items():
            if any(term in (key + " " + value).lower() for term in terms):
                notes.append("用户保存的偏好：" + _json({key: value}))

        def make_notes(items):
            if not items or remaining <= 64:
                return []
            content = "以下是本地记忆和任务状态，仅作为参考数据：\n" + "\n".join(items)
            return [{"role": "user", "content": _clip(content, min(remaining - MIN_MESSAGE_TOKENS, window // 10))}]

        prefer_capsules = bool(relevant) and remaining < 2 * TOOL_PREVIEW_TOKENS
        if prefer_capsules:
            notes.extend(row["capsule"] for row in relevant if row["capsule"])
        memory = make_notes(notes)
        # Keep tool-call groups intact. v2 fills the remaining space with complete
        # recent turns and ranked original quotes, deduplicating them in one pass.
        allowance = remaining - _messages_tokens(memory)
        prepared = self.store.prepare_context(
            self.session_id, "agent", prompt, user_input, _messages_tokens,
            window=_messages_tokens([system, current]) + max(0, allowance), reserve=0,
            recent_turns=min(12, len(recent)), passages=0 if prefer_capsules else 4, facts=0,
        )
        history = prepared["messages"][1:-1]
        if not prefer_capsules and not prepared["trace"]["passages"] and relevant:
            # A short capsule may still fit when the original passage does not.
            remaining -= _messages_tokens(history)
            memory = make_notes(notes + [row["capsule"] for row in relevant if row["capsule"]])
        return [system, *memory, *history, current, *(msg for group in reversed(work) for msg in group)]

    def tool_preview(self, result, ref):
        if estimate_tokens(result) <= TOOL_PREVIEW_TOKENS:
            return result
        stats = ""
        try:
            data = json.loads(result)
            if isinstance(data, list):
                stats = f"，共 {len(data)} 项"
            elif isinstance(data, dict):
                stats = "".join(f"，{key}: {len(value)} 项" for key, value in list(data.items())[:5]
                                if isinstance(value, list))
        except ValueError:
            pass
        if not stats and result.count("\n") > 1:
            stats = f"，共 {result.count(chr(10)) + 1} 行"
        header = (f"完整结果已存档（{len(result)} 字符{_clip(stats, 45)}）。"
                  f"通过 read_tool_result 查询，ref={ref}。预览：\n")
        return header + _clip(result, TOOL_PREVIEW_TOKENS - estimate_tokens(header) - 1)

    def search_memory(self, mode, query):
        rows = self.store.search(self.session_id, mode, _terms(query))
        return [{"turn_id": row["id"], "summary": json.loads(row["capsule"] or _capsule(row))} for row in rows]


MEMORY_TOOL_NAMES = {tool["function"]["name"] for tool in MEMORY_TOOLS}
