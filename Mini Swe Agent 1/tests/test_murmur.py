"""Local voice integration checks. No actual mic or network required."""
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
import unittest
import uuid
from yuzhou_agent.murmur import Dictation
from yuzhou_agent.murmur.worker import join_pieces
from yuzhou_agent.server import create_server


class VoiceTests(unittest.TestCase):
    def setUp(self):
        self.voice = Dictation()
        self.addCleanup(self.voice.close)
        self.key = uuid.uuid4().hex

    def test_joins(self):
        self.assertEqual(join_pieces([("第一句。", .9), ("第二句", 0)]), "第一句，第二句")
        self.assertEqual(join_pieces([("保留[1]   A", 1), ("B", 0)]), "保留[1] A B")

    def test_silence_and_exit(self):
        for i in range(4):
            self.assertEqual(self.voice.chunk(self.key, i, "feed", bytes(12800)), "")
        self.assertEqual(self.voice.chunk(self.key, 4, "finish", b""), "")
        self.assertIsNone(self.voice.proc)

    def test_cancel_and_isolation(self):
        self.voice.chunk(self.key, 0, "feed", bytes(12800))
        with self.assertRaises(ValueError):
            self.voice.chunk("a"*32, 0, "feed", bytes(12800))
        self.voice.chunk(self.key, 1, "cancel", b"")
        self.assertIsNone(self.voice.proc)
        with self.assertRaises(ValueError):
            self.voice.chunk(self.key, 1, "finish", b"")

    def test_no_session_on_invalid_requests(self):
        server = create_server(host="127.0.0.1", port=0, eager_mcp_connect=False,
                               memory_path=Path(":memory:"))
        self.addCleanup(server.server_close)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        port = server.server_port
        for origin, expected in [("https://example.org", 403), (f"http://127.0.0.1:{port}", 400)]:
            c = HTTPConnection("127.0.0.1", port, timeout=5)
            self.addCleanup(c.close)
            c.request("POST", "/api/murmur", body=b"1", headers={
                "Origin": origin, "Content-Type": "application/octet-stream",
                "X-Murmur-Id": self.key, "X-Murmur-Action": "feed", "X-Murmur-Seq": "0"})
            with c.getresponse() as res:
                self.assertEqual(res.status, expected)
            self.assertIsNone(server.app_state.voice.proc)
