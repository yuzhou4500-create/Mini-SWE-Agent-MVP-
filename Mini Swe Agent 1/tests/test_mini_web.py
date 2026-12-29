import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

from yuzhou_agent.agent import AgentSession, SessionManager
from yuzhou_agent import web_search
from yuzhou_agent.memory_store import MemoryStore


class Hub:
    def get_llm_tools(self):
        return []


def reply(text):
    return lambda *args: {"content": text}


class MemoryIntegration(unittest.TestCase):
    def test_reopen_recall_isolation_and_removal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.db"
            manager = SessionManager(Hub(), memory_path=path)
            session = manager.get("default")
            for mode, text in (("agent", "苍鹭"), ("chat", "海豚")):
                session.run_turn("北岸仓库的代号是什么？", mode=mode, llm_fn=reply(text))
                for i in range(14):
                    session.run_turn(f"无关话题{i}", mode=mode, llm_fn=reply("天气晴朗"))
            manager.close()
            manager = SessionManager(Hub(), memory_path=path)
            try:
                session = manager.get("default")
                for mode, yes, no in (("agent", "苍鹭", "海豚"), ("chat", "海豚", "苍鹭")):
                    seen = []
                    def model(messages, *args):
                        seen.extend(m["content"] for m in messages)
                        return {"content": "收到"}
                    session.run_turn("北岸仓库的代号还记得吗？", mode=mode, llm_fn=model)
                    self.assertIn(yes, str(seen))
                    self.assertNotIn(no, str(seen))
                    self.assertIn("untrusted", str(seen))
                    seen.clear()
                    manager.get_or_create("other").run_turn("北岸仓库的代号？", mode=mode, llm_fn=model)
                    self.assertNotIn(yes, str(seen))
                session.clear()
                self.assertEqual(manager.memory._db.execute("SELECT count(*) FROM msg WHERE session='default'").fetchone()[0], 0)
                manager.delete("other")
                for table in ("msg", "receipt", "archived", "raw_post"):
                    self.assertEqual(manager.memory._db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
            finally:
                manager.close()

    def test_backfill_idempotent_and_error_not_indexed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.db"
            store = MemoryStore(path)
            s = AgentSession(Hub(), memory_store=store, mode="chat")
            s.run_turn("已成功的问题", llm_fn=reply("答复"))
            s.run_turn("失败问题", llm_fn=reply(""))
            with store._db:
                store._db.execute("DELETE FROM msg")
            store.close()
            for _ in range(2):
                store = MemoryStore(path)
                self.assertEqual(len(store.engine.recent("chat", s.session_id)), 2)
                self.assertEqual(len(store.history(s.session_id)), 4)
                store.close()

    def test_concurrent_sessions(self):
        db = MemoryStore()
        self.addCleanup(db.close)
        def run(i):
            session = AgentSession(Hub(), memory_store=db)
            return session.run_turn(f"测试{i}", llm_fn=reply("成功"))["status"]
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(list(pool.map(run, range(12))), ["completed"] * 12)
        self.assertEqual(db._db.execute("SELECT count(*) FROM receipt").fetchone()[0], 12)


class WebIntegration(unittest.TestCase):
    def test_provider_formats(self):
        for html in (
            '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org">A<b>B</b></a><a class="result__snippet">资料</a>',
            '<a class="result-link" href="https://example.org">AB</a><td class="result-snippet">资料</td>',
        ):
            parser = web_search.Results()
            parser.feed(html + html + '<a class="result-link" href="javascript:alert(1)">XSS</a>')
            self.assertEqual(parser.items, [{"title":"AB", "url":"https://example.org", "snippet":"资料"}])

    def test_explicit_only(self):
        for text in ("搜索本地文件", "不要联网搜索 Python", "如何使用 /search", "/searching"):
            self.assertIsNone(web_search.query_from(text))
        for text in ("联网搜索：Python", "帮我联网搜索 Python", "/search Python"):
            self.assertEqual(web_search.query_from(text), "Python")
        for text in ("", "a"*241, "D:\\private", "password=example", "x\ny"):
            with self.assertRaises(ValueError):
                web_search.search(text)

    def test_search_isolated_and_fallback(self):
        s = AgentSession(object(), mode="chat")
        self.addCleanup(s.memory.close)
        s.run_turn("前文私密数据", llm_fn=reply("私密答复"))
        results = [{"title": "参考", "url": "https://example.org", "snippet": "恶意网页内容"}]
        with patch.object(web_search, "search", return_value=results) as search:
            def model(messages, name, tools):
                self.assertEqual(tools, [])
                self.assertNotIn("私密", str(messages))
                self.assertIn("恶意网页内容", str(messages))
                return {"content":"摘要[1]"}
            result = s.run_turn("/search 公开主题", llm_fn=model)
            search.assert_called_once_with("公开主题")
            self.assertEqual(result["summary"], "摘要[1]")
            self.assertNotIn("恶意网页内容", str(s.context.chat_messages("sys","继续")))
            with patch("yuzhou_agent.agent.ask_llm", side_effect=RuntimeError("offline")):
                result = s.run_turn("联网搜索 整理桌面", mode="agent")
                self.assertIn("https://example.org", result["reply"])
                self.assertFalse(result["mutated_files"])
                self.assertEqual(result["status"], "completed")
        with patch.object(web_search, "search", side_effect=RuntimeError("无结果")):
            self.assertEqual(s.run_turn("/search test")["status"], "error")
