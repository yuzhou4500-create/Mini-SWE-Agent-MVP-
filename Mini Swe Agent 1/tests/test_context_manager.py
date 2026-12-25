from contextlib import contextmanager
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import uuid

from yuzhou_agent.agent import AgentSession, SessionManager, SYSTEM_PROMPT
from yuzhou_agent.context_manager import ContextManager, estimate_tokens, message_tokens, PROTOCOL_RESERVE
from yuzhou_agent.memory_store import MemoryStore


@contextmanager
def database_path():
    root = Path(__file__).resolve().parent / f"_context_test_{uuid.uuid4().hex}"
    root.mkdir()
    try:
        yield root / "context.sqlite3"
    finally:
        for name in ("context.sqlite3", "context.sqlite3-wal", "context.sqlite3-shm"):
            (root / name).unlink(missing_ok=True)
        root.rmdir()


class TestContextManager(unittest.TestCase):
    def test_threshold_archives_old_turns_and_recall_preserves_originals(self):
        store = MemoryStore()
        self.addCleanup(store.close)
        class Hub:
            def get_llm_tools(self):
                return []

        session = AgentSession(Hub(), memory_store=store)
        response = "决定采用蓝色标签。" + "决" * 180
        window = 1800

        def answer(messages, model, tools):
            cost = sum(map(message_tokens, messages)) + (estimate_tokens(json.dumps(tools, ensure_ascii=False, separators=(",", ":"))) if tools else 0)
            self.assertLessEqual(cost + PROTOCOL_RESERVE + ContextManager.output_reserve(window), window)
            return {"role": "assistant", "content": response}

        profile = {"id": "local", "model": "test", "context_budget": window}
        with patch("yuzhou_agent.agent.get_provider_config", return_value=profile):
            first = "alpha-legacy " + "甲" * 130
            self.assertEqual(session.run_turn(first, llm_fn=answer)["status"], "completed")
            self.assertEqual(store.recent_capsules(session.session_id), [])
            for index in range(5):
                self.assertEqual(session.run_turn(f"topic-{index} " + "乙" * 130, llm_fn=answer)["status"], "completed")
            self.assertTrue(store.recent_capsules(session.session_id))
            store.set_preference("alpha-legacy", "使用日期前缀")
            store.set_preference("unrelated", "另一项偏好")

            def recall(messages, model, tools):
                merged = "\n".join(msg["content"] or "" for msg in messages)
                self.assertIn("决定采用蓝色标签", merged)
                self.assertIn("使用日期前缀", merged)
                self.assertNotIn("另一项偏好", merged)
                self.assertNotIn(first, merged)
                return answer(messages, model, tools)

            result = session.run_turn("alpha-legacy", llm_fn=recall)
            self.assertEqual(result["status"], "completed", result["reply"])
        self.assertEqual(session.history[0]["content"], first)
        self.assertEqual(session.history[1]["content"], response)
        self.assertTrue(session.context.search_memory("agent", "alpha-legacy"))
        first_id = session.history[0]["id"]
        self.assertEqual(store.read_turn(session.session_id, first_id, "user")["text"], first)
        self.assertEqual(store.read_turn(session.session_id, first_id, "assistant")["text"], response)
        self.assertIsNone(store.read_turn(session.session_id, first_id, "assistant", mode="chat"))

    def test_full_tool_result_is_paged_and_scoped_to_the_session(self):
        raw_result = json.dumps([f"文件-{n:04}.txt" for n in range(500)], ensure_ascii=False)

        class Hub:
            def get_llm_tools(self):
                return [{"type": "function", "function": {"name": "scan", "parameters": {"type": "object"}}}]

            def call_tool(self, name, args):
                if name != "scan":
                    raise AssertionError(name)
                return {"name": name, "args": {}, "is_error": False, "result": raw_result, "duration_ms": 0}

        def call(name, args):
            return {"role": "assistant", "content": "", "tool_calls": [
                {"id": name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
            ]}

        with database_path() as path:
            sessions = SessionManager(Hub(), memory_path=path)
            session = sessions.create()
            requests = []

            def llm(messages, model, tools):
                requests.append(messages)
                if len(requests) == 1:
                    return call("scan", {})
                last = messages[-1]
                self.assertEqual(last["role"], "tool")
                self.assertEqual(messages[-2]["tool_calls"][0]["id"], last["tool_call_id"])
                if len(requests) == 2:
                    self.assertIn("500 项", last["content"])
                    self.assertNotIn("文件-0499", last["content"])
                    ref = session.memory.task_results(session.history[-1]["id"])[0]["ref"]
                    return call("read_tool_result", {"ref": ref, "offset": len(raw_result) - 24})
                self.assertIn("文件-0499", last["content"])
                return {"content": "整理方案已就绪"}

            try:
                result = session.run_turn("检查工作区全部文件", llm_fn=llm)
                self.assertEqual(result["status"], "completed", result["reply"])
                ref = result["steps"][0]["result_ref"]
                sid = session.session_id
            finally:
                sessions.close()

            restored = SessionManager(Hub(), memory_path=path)
            try:
                self.assertEqual(restored.get(sid).history[-1]["content"], "整理方案已就绪")
                offset, parts = 0, []
                while offset is not None:
                    page = restored.memory.read_result(sid, ref, offset)
                    parts.append(page["text"])
                    offset = page["next_offset"]
                self.assertEqual("".join(parts), raw_result)
                self.assertIsNone(restored.memory.read_result("default", ref))
                restored.get(sid).clear()
                self.assertEqual(restored.get(sid).history, [])
                self.assertIsNone(restored.memory.read_result(sid, ref))
            finally:
                restored.close()

    def test_interrupted_task_is_durable_and_separate_from_daily_chat(self):
        with database_path() as path:
            store = MemoryStore(path)
            session = AgentSession(object(), session_id="test", memory_store=store)
            store.start_turn(session._metadata(), {"id": "interrupted", "mode": "agent", "content": "previous task"})
            store.update_progress("interrupted", {"step": 2, "name": "write_file", "phase": "running"})
            store.close()

            store = MemoryStore(path)
            try:
                session = AgentSession(object(), metadata=store.sessions()[0], memory_store=store)
                task = session.to_dict()["latest_task"]
                self.assertEqual((task["status"], task["step"], task["phase"]), ("running", 2, "running"))
                context = session.context.agent_messages(SYSTEM_PROMPT, "继续", "next", [], [], 8192)
                self.assertIn("上次任务未正常完成", context[1]["content"])
                self.assertEqual([msg["content"] for msg in session.context.chat_messages("chat", "你好")],
                                 ["chat", "你好"])
            finally:
                store.close()
