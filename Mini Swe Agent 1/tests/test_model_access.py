"""Model selection, credential isolation and transport. No provider network calls."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error

from yuzhou_agent import agent, model_access
from yuzhou_agent.server import create_server


class ModelAccessTests(unittest.TestCase):
    def test_provider_profiles_do_not_publish_credentials(self):
        with patch("yuzhou_agent.config.OLLAMA_API_KEY","private-test-token"):
            self.assertNotIn("private-test-token",json.dumps(model_access.public_profiles()))

    def test_concurrent_requests(self):
        barrier = threading.Barrier(2)
        def call(value):
            token = model_access.credential.set(("cloud",value))
            try:
                barrier.wait(timeout=4)
                self.assertIsNone(model_access.inline_key("local"))
                return agent.get_api_key()
            finally:
                model_access.credential.reset(token)
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(list(pool.map(call, ["alpha","beta"])), ["alpha","beta"])
        self.assertIsNone(model_access.inline_key("cloud"))

    def test_rejected_key_not_in_errors(self):
        with patch("urllib.request.build_opener") as opener:
            opener.return_value.open.side_effect = urllib.error.HTTPError(
                "https://example.org",401,"No",{},io.BytesIO(b"test-secret"))
            with self.assertRaisesRegex(RuntimeError, "401") as caught:
                agent.ask_llm([],provider="cloud",api_key="test-secret")
            self.assertNotIn("test-secret",str(caught.exception))

    def test_persistence_and_bad_names(self):
        with tempfile.TemporaryDirectory() as d:
            saved = model_access.ModelChoices(Path(d)/"db")
            saved.save("local","llama:4b")
            saved.save("cloud","lab/model-X")
            self.assertEqual(model_access.ModelChoices(Path(d)/"db").read(),
                             {"local":"llama:4b","cloud":"lab/model-X"})
            for bad in ["", "sk-key", "line\nbreak", "a"*161, None]:
                with self.assertRaises(ValueError):
                    saved.save("cloud",bad)

    def test_sse_and_origin(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"DASHSCOPE_API_KEY":""}):
            srv = create_server(host="127.0.0.1",port=0,eager_mcp_connect=False,memory_path=Path(d)/"test.db")
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            try:
                port = srv.server_port
                for origin, status in [("https://example.org",403),(f"http://127.0.0.1:{port}",200)]:
                    with patch("urllib.request.build_opener") as opener:
                        opener.return_value.open.return_value = io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')
                        c = HTTPConnection("127.0.0.1",port,timeout=5)
                        c.request("POST","/api/chat/stream",json.dumps(
                            {"provider":"cloud","model":"demo","message":"hi","mode":"chat"}),
                            {"Content-Type":"application/json","Origin":origin,
                             "X-Yuzhou-Key":"temp-credential","X-Yuzhou-Provider":"cloud"})
                        with c.getresponse() as response:
                            self.assertEqual(response.status,status)
                            self.assertNotIn(b"temp-credential",response.read())
                        c.close()
                        if status==200:
                            req = opener.return_value.open.call_args.args[0]
                            self.assertEqual(req.get_header("Authorization"),"Bearer temp-credential")
                            self.assertEqual(json.loads(req.data)["model"],"demo")
                        else:
                            opener.return_value.open.assert_not_called()
            finally:
                srv.shutdown()
                srv.server_close()
            self.assertNotIn(b"temp-credential",(Path(d)/"test.db").read_bytes())
