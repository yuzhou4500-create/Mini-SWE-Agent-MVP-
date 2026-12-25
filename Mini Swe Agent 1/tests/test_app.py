"""Yuzhou Agent 自动化测试套件（沙箱安全 / MCP stdio 协议 / Agent 核心 / HTTP + SSE + MCP API）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import io
import shutil
import sys
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import uuid

os.environ["QUIET_SERVER"] = "1"
_TEST_DESKTOP_DATA = Path(__file__).resolve().parent / f"_test_desktop_data_{uuid.uuid4().hex[:8]}"
os.environ["YUZHOU_DESKTOP_DATA_DIR"] = str(_TEST_DESKTOP_DATA)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from yuzhou_agent import (
    APP_NAME,
    VERSION,
    MCPServerConfig,
    MCPStdioClient,
    MCPToolHub,
    YuzhouAgent,
)
from yuzhou_agent.config import SAFE_ROOT, get_default_mcp_servers
from yuzhou_agent.desktop_manager import (
    DesktopManager,
    DesktopPermissionError,
    PlanStateError,
    detect_windows_desktop,
    sanitize_folder_name,
)
from yuzhou_agent.mcp_server import YuzhouMCPServer
from yuzhou_agent import safe_fs, security
from yuzhou_agent.server import create_server


def tearDownModule() -> None:
    if _TEST_DESKTOP_DATA.exists():
        shutil.rmtree(_TEST_DESKTOP_DATA, ignore_errors=True)


class TestSandboxSecurity(unittest.TestCase):
    def test_security_blocks_invalid_and_outside_paths(self) -> None:
        blocked = [
            "../outside.txt",
            r"D:\Windows\System32\drivers\etc\hosts",
            r"C:\Windows\win.ini",
            r"D:relative\secret.txt",
            r"\root_escape.txt",
            "sub/../README.md",
            "outside_link/secret.txt",
        ]
        for p in blocked:
            with self.subTest(path=p):
                with self.assertRaises(PermissionError):
                    security.resolve_safe_path(p)

        with self.assertRaises(ValueError):
            security.resolve_safe_path("")
        with self.assertRaises(ValueError):
            security.resolve_safe_path("abc\x00def")

    def test_safe_list_entries_marks_outside_link_unsafe(self) -> None:
        entries = safe_fs.safe_list_entries(".")
        outside = [e for e in entries if e["name"] == "outside_link"]
        if outside:
            self.assertFalse(outside[0]["safe"])


class TestMCPProtocolLayer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_rel = f"_mcp_test_{uuid.uuid4().hex[:8]}"
        self.tmp_dir = SAFE_ROOT / self.tmp_rel
        self.tmp_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        if self.tmp_dir.exists():
            shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_mcp_server_protocol_spec_unit(self) -> None:
        srv = YuzhouMCPServer()
        init_resp = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        })
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "yuzhou-fs")
        self.assertIsNone(srv.handle_message({
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        }))
        self.assertTrue(srv.initialized)

        # 未知工具应返回 JSON-RPC -32602
        bad_tool = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "no_such_tool", "arguments": {}},
        })
        self.assertEqual(bad_tool["error"]["code"], -32602)

        # 未知方法应返回 JSON-RPC -32601
        bad_method = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "foo/bar",
        })
        self.assertEqual(bad_method["error"]["code"], -32601)

    def test_mcp_stdio_roundtrip_and_sandbox(self) -> None:
        cfg = MCPServerConfig.from_dict(get_default_mcp_servers()[0])
        with MCPStdioClient(cfg) as client:
            self.assertTrue(client.connected)
            self.assertTrue(client.ping())

            tools = client.list_tools()
            names = [t["name"] for t in tools]
            self.assertEqual(
                sorted(names),
                [
                    "desktop_history",
                    "desktop_plan",
                    "desktop_scan",
                    "desktop_status",
                    "desktop_undo",
                    "list_files",
                    "move_file",
                    "read_file",
                    "write_file",
                ],
            )
            self.assertNotIn("desktop_execute", names)
            for t in tools:
                self.assertIn("inputSchema", t)

            # write_file -> read_file -> list_files -> move_file
            file_rel = f"{self.tmp_rel}/note.txt"
            moved_rel = f"{self.tmp_rel}/nested/note_moved.txt"

            w_res = client.call_tool("write_file", {"file_path": file_rel, "content": "mcp-hello"})
            self.assertFalse(w_res["isError"])
            self.assertIn("成功写入文件", w_res["content"][0]["text"])

            r_res = client.call_tool("read_file", {"file_path": file_rel})
            self.assertFalse(r_res["isError"])
            self.assertEqual(r_res["content"][0]["text"], "mcp-hello")

            l_res = client.call_tool("list_files", {"dir_path": self.tmp_rel})
            self.assertFalse(l_res["isError"])
            self.assertIn("note.txt", l_res["content"][0]["text"])

            m_res = client.call_tool("move_file", {"src_path": file_rel, "dst_path": moved_rel})
            self.assertFalse(m_res["isError"])
            self.assertIn("文件移动成功", m_res["content"][0]["text"])

            # 越权访问必须返回 isError=True
            err_res = client.call_tool("read_file", {"file_path": "outside_link/secret.txt"})
            self.assertTrue(err_res["isError"])
            self.assertIn("错误：", err_res["content"][0]["text"])

    def test_yuzhou_agent_discovers_and_calls_mcp_tools(self) -> None:
        target = f"{self.tmp_rel}/yz_demo.txt"
        captured_tools = []
        calls = {"n": 0}

        def fake_llm(messages, model, tool_defs):
            captured_tools.append(tool_defs)
            calls["n"] += 1
            if calls["n"] == 1:
                return {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "tc_1",
                            "type": "function",
                            "function": {
                                "name": "write_file",
                                "arguments": json.dumps({"file_path": target, "content": "yuzhou-ok"}),
                            },
                        }
                    ],
                }
            if calls["n"] == 2:
                return {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "tc_2",
                            "type": "function",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps({"file_path": target}),
                            },
                        }
                    ],
                }
            return {
                "role": "assistant",
                "content": f"状态：已完成\n操作明细：\n- [MCP] {target}：内容={messages[-1]['content']}",
            }

        with YuzhouAgent() as yz:
            res = yz.ask("创建并读取 yz_demo.txt", llm_fn=fake_llm)

        self.assertEqual(res["status"], "completed")
        self.assertEqual(res["protocol"], "mcp")
        self.assertTrue(res["mutated_files"])
        self.assertEqual(len(res["steps"]), 2)
        self.assertEqual(res["steps"][0]["server"], "yuzhou-fs")
        self.assertEqual(res["steps"][1]["result"], "yuzhou-ok")
        # 确认传给 LLM 的 tool_defs 来自 MCP 动态发现
        discovered_names = sorted(t["function"]["name"] for t in captured_tools[0])
        self.assertIn("list_files", discovered_names)
        self.assertIn("desktop_plan", discovered_names)
        self.assertNotIn("desktop_execute", discovered_names)


class TestBackendServerAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_rel = f"_api_test_{uuid.uuid4().hex[:8]}"
        cls.tmp_dir = SAFE_ROOT / cls.tmp_rel
        cls.tmp_dir.mkdir(parents=True, exist_ok=True)
        (cls.tmp_dir / "hello.txt").write_text("hello from yuzhou api", encoding="utf-8")

        def mock_llm(messages, model, tool_defs):
            if not tool_defs:
                return {"role": "assistant", "content": "你好！"}
            if messages[-1]["role"] == "user":
                return {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_read",
                            "type": "function",
                            "function": {
                                "name": "read_file",
                                "arguments": json.dumps({"file_path": f"{cls.tmp_rel}/hello.txt"}),
                            },
                        }
                    ],
                }
            return {
                "role": "assistant",
                "content": f"状态：已完成\n内容为：{messages[-1]['content']}",
            }

        cls.server = create_server(host="127.0.0.1", port=0, llm_fn=mock_llm, eager_mcp_connect=True)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        if cls.tmp_dir.exists():
            shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def _req(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                return res.status, dict(res.headers), res.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read().decode("utf-8")

    def test_health_mcp_endpoints_and_static_assets(self) -> None:
        status, _, body = self._req("GET", "/api/health")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["app_name"], APP_NAME)
        self.assertEqual(data["version"], VERSION)
        self.assertTrue(data["mcp"]["connected"])
        self.assertEqual(data["mcp"]["tool_count"], 9)

        status, _, body = self._req("GET", "/api/mcp/tools")
        self.assertEqual(status, 200)
        tools = json.loads(body)["tools"]
        self.assertEqual(len(tools), 9)
        self.assertTrue(all(t["server"] == "yuzhou-fs" for t in tools))

        status, _, body = self._req("POST", "/api/mcp/reload")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["status"]["connected"])

        for asset, needle in [
            ("/", "Yuzhou Agent"),
            ("/styles.css", ".mcp-pill"),
            ("/app.js", "/api/mcp/tools"),
        ]:
            s, _, b = self._req("GET", asset)
            self.assertEqual(s, 200, asset)
            self.assertIn(needle, b)

    def test_files_and_sandbox_security(self) -> None:
        status, _, body = self._req("GET", f"/api/files?path={self.tmp_rel}")
        self.assertEqual(status, 200)
        self.assertEqual([e["name"] for e in json.loads(body)["entries"]], ["hello.txt"])

        for forbidden in ["../README.md", "outside_link/secret.txt"]:
            s, _, _ = self._req("GET", f"/api/file?path={forbidden}")
            self.assertEqual(s, 403, forbidden)

    def test_sessions_and_sse_streaming_via_mcp(self) -> None:
        status, _, body = self._req("POST", "/api/sessions", {"model": "qwen4-max", "max_steps": 5})
        self.assertEqual(status, 201)
        sid = json.loads(body)["session_id"]

        status, headers, raw_sse = self._req("POST", "/api/chat/stream", {
            "session_id": sid,
            "message": "读取 hello.txt",
        })
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", headers.get("Content-Type", ""))

        events = []
        for block in raw_sse.strip().split("\n\n"):
            evt = None
            data = None
            for line in block.splitlines():
                if line.startswith("event:"):
                    evt = line[6:].strip()
                elif line.startswith("data:"):
                    data = json.loads(line[5:].strip())
            if evt:
                events.append((evt, data))

        event_names = [e[0] for e in events]
        self.assertIn("tool_call", event_names)
        self.assertIn("tool_result", event_names)
        self.assertIn("assistant", event_names)
        self.assertEqual(event_names[-1], "done")

        tool_res_evt = next(d for name, d in events if name == "tool_result")
        self.assertEqual(tool_res_evt["protocol"], "mcp")
        self.assertEqual(tool_res_evt["server"], "yuzhou-fs")
        self.assertEqual(tool_res_evt["result"], "hello from yuzhou api")

        status, _, _ = self._req("POST", f"/api/sessions/{sid}/clear")
        self.assertEqual(status, 200)
        status, _, _ = self._req("DELETE", f"/api/sessions/{sid}")
        self.assertEqual(status, 200)


    def test_chat_mode_routes_desktop_prompt_to_chat_on_both_endpoints(self) -> None:
        status, _, body = self._req("POST", "/api/sessions", {"mode": "chat"})
        self.assertEqual(status, 201)
        sid = json.loads(body)["session_id"]
        try:
            status, _, body = self._req("POST", "/api/chat", {
                "session_id": sid, "message": "帮我整理一下桌面。",
            })
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual((data["mode"], data["reply"], data["steps"]), ("chat", "你好！", []))
            self.assertFalse(data["mutated_files"])

            status, _, raw_sse = self._req("POST", "/api/chat/stream", {
                "session_id": sid, "message": "撤销上一次桌面整理。", "mode": "chat",
            })
            self.assertEqual(status, 200)
            events = [line for line in raw_sse.splitlines() if line.startswith("event:")]
            self.assertEqual(events, ["event: start", "event: step_start", "event: assistant", "event: done"])
        finally:
            self._req("DELETE", f"/api/sessions/{sid}")


class TestDesktopPackaging(unittest.TestCase):
    def test_icon_and_exe_artifacts_exist(self) -> None:
        from yuzhou_agent.config import ICON_PATH, PROJECT_ROOT

        self.assertTrue(ICON_PATH.is_file())
        self.assertGreater(ICON_PATH.stat().st_size, 500)
        self.assertEqual(ICON_PATH.read_bytes()[:4], b"\x00\x00\x01\x00")

        exe_path = PROJECT_ROOT / "dist" / "Yuzhou Agent.exe"
        self.assertTrue(exe_path.is_file())
        self.assertGreater(exe_path.stat().st_size, 1024)
        self.assertEqual(exe_path.read_bytes()[:2], b"MZ")

    def test_favicon_served(self) -> None:
        srv = create_server(host="127.0.0.1", port=0, eager_mcp_connect=False)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/favicon.ico", timeout=5) as res:
                self.assertEqual(res.status, 200)
                self.assertIn("icon", res.headers.get("Content-Type", ""))
                data = res.read()
                self.assertEqual(data[:4], b"\x00\x00\x01\x00")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_desktop_runner_lifecycle_and_mcp_ready(self) -> None:
        from yuzhou_agent import desktop

        observed = {}

        def fake_browser(url: str, profile_dir: Path) -> int:
            observed["url"] = url
            observed["profile_exists"] = profile_dir.is_dir()
            with urllib.request.urlopen(f"{url}api/health", timeout=5) as res:
                health = json.loads(res.read().decode("utf-8"))
                observed["health"] = health
            return 0

        tmp_data = Path(__file__).resolve().parent / f"_desktop_tmp_{uuid.uuid4().hex[:6]}"
        try:
            rc = desktop.run_desktop(
                port=0,
                data_dir=tmp_data,
                browser_launcher=fake_browser,
            )
            self.assertEqual(rc, 0)
            self.assertTrue(observed["profile_exists"])
            self.assertEqual(observed["health"]["status"], "ok")
            self.assertTrue(observed["health"]["mcp"]["connected"])
            self.assertEqual(observed["health"]["mcp"]["tool_count"], 9)
            # 退出后应已清理 runtime.json
            self.assertFalse((tmp_data / "runtime.json").exists())
        finally:
            if tmp_data.exists():
                shutil.rmtree(tmp_data, ignore_errors=True)


class TestDesktopManagerMockSuite(unittest.TestCase):
    """在模拟桌面目录中全面验证桌面感知、语义分类、授权门禁、冲突避让、部分失败恢复与撤销。"""

    def setUp(self) -> None:
        self.root_dir = SAFE_ROOT / f"_mock_desktop_{uuid.uuid4().hex[:8]}"
        self.data_dir = SAFE_ROOT / f"_mock_dm_data_{uuid.uuid4().hex[:8]}"
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)

        # 创建模拟桌面样本
        (self.root_dir / "高等数学.pdf").write_bytes(b"%PDF-1.4 math notes")
        (self.root_dir / "agent.py").write_text("print('hello agent')\n", encoding="utf-8")
        (self.root_dir / "storyboard.json").write_text('{"shots": []}', encoding="utf-8")
        (self.root_dir / "实验报告.docx").write_bytes(b"PK-mock-docx")
        (self.root_dir / "mystery_123.bin").write_bytes(b"\x01\x02\x03")
        (self.root_dir / "App.lnk").write_bytes(b"shortcut")
        (self.root_dir / "desktop.ini").write_text("[ShellClassInfo]", encoding="utf-8")

        # 模拟受保护的项目目录
        proj = self.root_dir / "my_py_project"
        proj.mkdir()
        (proj / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
        (proj / "main.py").write_text("pass\n", encoding="utf-8")

        self.dm = DesktopManager(data_dir=self.data_dir)

    def tearDown(self) -> None:
        for d in (self.root_dir, self.data_dir):
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)

    def test_detect_desktop_and_sanitize_folder(self) -> None:
        detected = detect_windows_desktop()
        self.assertIsInstance(detected, Path)
        self.assertEqual(sanitize_folder_name("学习资料"), "学习资料")
        with self.assertRaises(PermissionError):
            sanitize_folder_name("../escape")
        with self.assertRaises(PermissionError):
            sanitize_folder_name("C:bad")

    def test_permission_gate_blocks_unauthorized_access(self) -> None:
        with self.assertRaises(DesktopPermissionError):
            self.dm.scan_desktop()
        with self.assertRaises(DesktopPermissionError):
            self.dm.create_plan("帮我整理桌面")

    def test_scan_skips_system_shortcuts_and_protects_projects(self) -> None:
        self.dm.set_authorization(authorized=True, mode="mock", mock_root=str(self.root_dir), allow_content_preview=False)
        scan = self.dm.scan_desktop()
        visible_names = {i["name"] for i in scan["items"]}
        self.assertIn("高等数学.pdf", visible_names)
        self.assertIn("agent.py", visible_names)
        self.assertIn("my_py_project", visible_names)
        self.assertNotIn("App.lnk", visible_names)
        self.assertNotIn("desktop.ini", visible_names)
        # 默认不读取任何文件内容摘录
        for it in scan["items"]:
            self.assertNotIn("snippet", it)
        # 项目目录标记为受保护
        proj_names = {p["name"] for p in scan["projects"]}
        self.assertIn("my_py_project", proj_names)

        # 开启内容预览后应包含不可信摘录
        self.dm.set_authorization(authorized=True, mode="mock", mock_root=str(self.root_dir), allow_content_preview=True)
        scan2 = self.dm.scan_desktop()
        agent_item = next(i for i in scan2["items"] if i["name"] == "agent.py")
        self.assertIn("hello agent", agent_item.get("snippet", ""))

    def test_semantic_plan_validation_confirmation_conflict_and_undo(self) -> None:
        self.dm.set_authorization(authorized=True, mode="mock", mock_root=str(self.root_dir))

        # 预先制造同名冲突
        conflict_dir = self.root_dir / "学习资料"
        conflict_dir.mkdir()
        (conflict_dir / "高等数学.pdf").write_bytes(b"ORIGINAL_EXISTING")

        # 模拟 LLM 返回正常分类 + 待确认项 + 恶意越权/拆分项目项（验证 Python 拦截）
        def mock_llm(messages):
            return {
                "role": "assistant",
                "content": json.dumps({
                    "summary": "按用途分为学习资料、开发项目、AIGC 创作素材与课程作业",
                    "categories": ["学习资料", "开发项目", "AIGC 创作素材", "课程作业"],
                    "moves": [
                        {"rel_path": "高等数学.pdf", "target_folder": "学习资料", "reason": "数学教材"},
                        {"rel_path": "agent.py", "target_folder": "开发项目", "reason": "Agent 源码"},
                        {"rel_path": "storyboard.json", "target_folder": "AIGC 创作素材", "reason": "分镜数据"},
                        {"rel_path": "实验报告.docx", "target_folder": "课程作业", "reason": "实验作业"},
                        {"rel_path": "my_py_project", "target_folder": "开发项目", "reason": "尝试移动项目目录"},
                        {"rel_path": "../escape.txt", "target_folder": "越权", "reason": "尝试路径穿越"},
                    ],
                    "needs_review": [
                        {"rel_path": "mystery_123.bin", "reason": "无法准确判断用途"},
                    ],
                    "matched_files": [],
                }, ensure_ascii=False),
            }

        plan = self.dm.create_plan("帮我整理一下桌面", llm_fn=mock_llm)
        self.assertEqual(plan["status"], "pending_confirmation")
        planned_names = {m["name"] for m in plan["moves"]}
        # 验证项目目录与越权路径被确定性拦截
        self.assertEqual(planned_names, {"高等数学.pdf", "agent.py", "storyboard.json", "实验报告.docx"})
        self.assertEqual([n["name"] for n in plan["needs_review"]], ["mystery_123.bin"])

        # 未经确认严禁执行
        with self.assertRaises(PlanStateError):
            self.dm.execute_plan(plan["plan_id"], confirmed=False)
        self.assertTrue((self.root_dir / "agent.py").exists())

        # 修改一条目标分类
        agent_move = next(m for m in plan["moves"] if m["name"] == "agent.py")
        updated = self.dm.update_plan(plan["plan_id"], [{"id": agent_move["id"], "target_folder": "AI 开发"}])
        self.assertIn("AI 开发", updated["categories"])

        # 确认执行
        batch = self.dm.execute_plan(plan["plan_id"], confirmed=True)
        self.assertEqual(batch["status"], "completed")
        self.assertEqual(batch["stats"]["moved"], 4)
        self.assertEqual(batch["stats"]["renamed"], 1)
        # 同名原文件绝不能被覆盖
        self.assertEqual((conflict_dir / "高等数学.pdf").read_bytes(), b"ORIGINAL_EXISTING")
        self.assertTrue((conflict_dir / "高等数学 (1).pdf").exists())
        self.assertTrue((self.root_dir / "AI 开发" / "agent.py").exists())
        self.assertTrue((self.root_dir / "mystery_123.bin").exists())
        self.assertTrue(Path(batch["report_path"]).is_file())

        # 一键撤销并校验空目录清理
        undo_res = self.dm.undo_batch(batch["batch_id"])
        self.assertEqual(undo_res["status"], "undone")
        self.assertEqual(undo_res["restored"], 4)
        self.assertTrue((self.root_dir / "高等数学.pdf").exists())
        self.assertTrue((self.root_dir / "agent.py").exists())
        self.assertEqual((conflict_dir / "高等数学.pdf").read_bytes(), b"ORIGINAL_EXISTING")
        self.assertFalse((self.root_dir / "AI 开发").exists())

    def test_partial_failure_recovery_and_toctou_check(self) -> None:
        self.dm.set_authorization(authorized=True, mode="mock", mock_root=str(self.root_dir))

        def mock_llm(messages):
            return {
                "role": "assistant",
                "content": json.dumps({
                    "summary": "模拟整理计划",
                    "categories": ["学习资料", "开发项目", "AIGC 创作素材"],
                    "moves": [
                        {"rel_path": "高等数学.pdf", "target_folder": "学习资料", "reason": "学习"},
                        {"rel_path": "agent.py", "target_folder": "开发项目", "reason": "代码"},
                        {"rel_path": "storyboard.json", "target_folder": "AIGC 创作素材", "reason": "分镜"},
                    ],
                    "needs_review": [],
                    "matched_files": [],
                }, ensure_ascii=False),
            }

        plan = self.dm.create_plan("帮我整理桌面", llm_fn=mock_llm)
        self.assertGreaterEqual(len(plan["moves"]), 3)

        # 修改第一个源文件，模拟规划后文件发生变化
        first_mv = plan["moves"][0]
        target_file = self.root_dir / first_mv["rel_path"]
        target_file.write_bytes(target_file.read_bytes() + b"_MODIFIED")

        # 模拟第 2 步后异常中断
        batch = self.dm.execute_plan(plan["plan_id"], confirmed=True, fail_after=2)
        self.assertEqual(batch["stats"]["skipped"], 1)
        self.assertGreaterEqual(batch["stats"]["failed"], 1)
        # 持久化日志仍保留已成功的操作记录
        self.assertGreaterEqual(len(self.dm.list_history()), 1)

        if batch["stats"]["moved"] > 0:
            self.assertEqual(batch["status"], "partial")
            undo_res = self.dm.undo_batch(batch["batch_id"])
            self.assertEqual(undo_res["restored"], batch["stats"]["moved"])

    def test_desktop_api_requires_confirmation_and_nl_intent(self) -> None:
        def pdf_only_llm(messages, model, tool_defs):
            return {
                "role": "assistant",
                "content": json.dumps({
                    "summary": "仅整理桌面 PDF 文件",
                    "categories": ["学习资料"],
                    "moves": [
                        {"rel_path": "高等数学.pdf", "target_folder": "学习资料", "reason": "PDF 学习资料"},
                    ],
                    "needs_review": [],
                    "matched_files": [],
                }, ensure_ascii=False),
            }

        srv = create_server(host="127.0.0.1", port=0, llm_fn=pdf_only_llm, eager_mcp_connect=False)
        srv.app_state.desktop = self.dm
        port = srv.server_address[1]
        base = f"http://127.0.0.1:{port}"
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            def req(method, path, body=None):
                data = json.dumps(body).encode("utf-8") if body is not None else None
                headers = {"Content-Type": "application/json"} if data else {}
                r = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
                try:
                    with urllib.request.urlopen(r, timeout=5) as res:
                        return res.status, res.read().decode("utf-8")
                except urllib.error.HTTPError as e:
                    return e.code, e.read().decode("utf-8")

            # 未授权时扫描必须返回 403
            st, _ = req("POST", "/api/desktop/scan", {})
            self.assertEqual(st, 403)

            # 授权模拟桌面
            st, _ = req("POST", "/api/desktop/authorize", {
                "authorized": True,
                "mode": "mock",
                "mock_root": str(self.root_dir),
            })
            self.assertEqual(st, 200)

            # 创建计划
            st, body = req("POST", "/api/desktop/plan", {"instruction": "只整理 PDF 文件"})
            self.assertEqual(st, 201)
            plan = json.loads(body)
            self.assertEqual([m["name"] for m in plan["moves"]], ["高等数学.pdf"])

            # confirmed=false 必须返回 403
            st, _ = req("POST", f"/api/desktop/plans/{plan['plan_id']}/execute/stream", {"confirmed": False})
            self.assertEqual(st, 403)
            self.assertTrue((self.root_dir / "高等数学.pdf").exists())

            # confirmed=true 执行并验证 SSE 进度事件
            st, raw_sse = req("POST", f"/api/desktop/plans/{plan['plan_id']}/execute/stream", {"confirmed": True})
            self.assertEqual(st, 200)
            self.assertIn("event: item_done", raw_sse)
            self.assertIn("event: done", raw_sse)
            self.assertFalse((self.root_dir / "高等数学.pdf").exists())

            # 撤销 API
            st, body = req("POST", "/api/desktop/undo", {})
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(body)["restored"], 1)
            self.assertTrue((self.root_dir / "高等数学.pdf").exists())
        finally:
            srv.shutdown()
            srv.server_close()


class TestOllamaProviderAndAdapters(unittest.TestCase):
    def test_chat_request_sets_provider_thinking_control_and_output_cap(self) -> None:
        from yuzhou_agent.agent import CHAT_SYSTEM_PROMPT, AgentSession
        from yuzhou_agent.config import CHAT_MAX_OUTPUT_TOKENS

        for provider, field, value in (("local", "reasoning_effort", "none"), ("cloud", "enable_thinking", False)):
            with self.subTest(provider=provider), patch("yuzhou_agent.agent.urllib.request.build_opener") as opener:
                response = {"choices": [{"message": {"content": "你好！", "reasoning": "思考"}}]}
                opener.return_value.open.return_value = io.BytesIO(json.dumps(response).encode("utf-8"))
                with patch("yuzhou_agent.agent.get_api_key", return_value="test-key"):
                    session = AgentSession(MCPToolHub(), provider=provider, mode="chat")
                    self.assertEqual(session.run_turn("你好")["reply"], "你好！")

                opener.return_value.open.assert_called_once()
                request = opener.return_value.open.call_args.args[0]
                body = json.loads(request.data)
                self.assertEqual(body[field], value)
                self.assertEqual(body["max_tokens"], CHAT_MAX_OUTPUT_TOKENS)
                self.assertNotIn("tools", body)
                self.assertEqual(body["messages"], [
                    {"role": "system", "content": CHAT_SYSTEM_PROMPT},
                    {"role": "user", "content": "你好"},
                ])

    def test_chat_history_preserves_complete_turns_and_rejects_oversized_input(self) -> None:
        from yuzhou_agent.agent import AgentSession, _estimate_message_tokens
        from yuzhou_agent.config import CHAT_CONTEXT_BUDGET, CHAT_MAX_OUTPUT_TOKENS

        session = AgentSession(MCPToolHub(), mode="chat")
        requests = []

        def llm(messages, model, tools):
            self.assertEqual(tools, [])
            requests.append(messages)
            return {"content": "<think>推理</think>" + "答" * 300}

        old_messages = [f"问题{i}" + "问" * 350 for i in range(4)]
        for message in old_messages:
            self.assertEqual(session.run_turn(message, llm_fn=llm)["reply"], "答" * 300)

        rejected = session.run_turn("长" * CHAT_CONTEXT_BUDGET, llm_fn=llm)
        self.assertEqual(rejected["status"], "error")
        self.assertEqual(len(requests), 4)

        session.run_turn("继续", llm_fn=llm)
        sent = requests[-1]
        self.assertEqual([msg["role"] for msg in sent], ["system", "user", "assistant", "user", "assistant", "user"])
        self.assertEqual([msg["content"] for msg in sent if msg["role"] == "user"], [*old_messages[-2:], "继续"])
        self.assertLessEqual(sum(map(_estimate_message_tokens, sent)) + CHAT_MAX_OUTPUT_TOKENS, CHAT_CONTEXT_BUDGET)

    def test_context_budget_trimming_and_reasoning_strip(self) -> None:
        from yuzhou_agent.agent import trim_messages_to_budget

        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "旧问题 " * 400},
            {"role": "assistant", "content": "旧回答 " * 400, "reasoning": "很长的思考 " * 600},
            {
                "role": "assistant",
                "content": "",
                "reasoning": "调用工具",
                "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "list_files", "arguments": '{"dir_path":"."}'}}],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "README.md"},
            {"role": "user", "content": "最新问题"},
        ]
        trimmed = trim_messages_to_budget(messages, budget_tokens=2048, reserve_output_tokens=512)
        self.assertEqual(trimmed[0]["role"], "system")
        self.assertEqual(trimmed[-1]["content"], "最新问题")
        for m in trimmed:
            self.assertNotIn("reasoning", m)
        # 若保留 tool 消息，前一条必须为对应 assistant tool_calls
        for idx, m in enumerate(trimmed):
            if m["role"] == "tool":
                self.assertGreater(idx, 0)
                self.assertEqual(trimmed[idx - 1]["role"], "assistant")

    def test_small_model_tool_call_adapters(self) -> None:
        from yuzhou_agent.agent import normalize_assistant_message

        # 1. dict arguments 转为 JSON 字符串
        m1 = normalize_assistant_message({
            "role": "assistant",
            "tool_calls": [{"function": {"name": "list_files", "arguments": {"dir_path": "."}}}],
        })
        self.assertEqual(m1["tool_calls"][0]["function"]["arguments"], '{"dir_path": "."}')

        # 2. <tool_call> XML 标签提取
        m2 = normalize_assistant_message(
            {
                "role": "assistant",
                "content": '<think>先看看目录</think>\n<tool_call>{"name":"read_file","arguments":{"file_path":"README.md"}}</tool_call>',
            },
            allowed_tool_names={"list_files", "read_file"},
        )
        self.assertEqual(m2["tool_calls"][0]["function"]["name"], "read_file")
        self.assertEqual(m2["content"], "")

        # 3. 未知工具名不应被从文本中误提取
        m3 = normalize_assistant_message(
            {"role": "assistant", "content": '<tool_call>{"name":"delete_everything","arguments":{}}</tool_call>'},
            allowed_tool_names={"list_files", "read_file"},
        )
        self.assertFalse(m3.get("tool_calls"))

    def test_providers_endpoint(self) -> None:
        srv = create_server(host="127.0.0.1", port=0, eager_mcp_connect=False)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/providers", timeout=5) as res:
                self.assertEqual(res.status, 200)
                data = json.loads(res.read().decode("utf-8"))
                by_id = {p["id"]: p for p in data["providers"]}
                self.assertEqual(by_id["local"]["model"], "qwen3.5:4b-q8_0")
                self.assertEqual(by_id["local"]["context_budget"], 8192)
                self.assertEqual(by_id["cloud"]["model"], "qwen4-max")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
