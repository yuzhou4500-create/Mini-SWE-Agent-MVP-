"""Local-only PCM16 transport. No microphone access, filesystem audio or cloud fallback."""
from pathlib import Path
import re
import struct
import subprocess
import sys
import threading

RATE = 16000
LIMIT = 90 * RATE * 2


class Dictation:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = self.timer = self.key = None

    def _stop(self):
        if self.timer:
            self.timer.cancel()
        if self.proc:
            p = self.proc
            self.proc = self.key = None
            if p.poll() is None:
                p.kill()
            p.wait(timeout=3)
            p.stdin.close()
            p.stdout.close()

    def close(self, expected=None):
        with self.lock:
            if expected is None or expected is self.timer:
                self._stop()

    def chunk(self, key, seq, action, data):
        with self.lock:
            if action == "cancel":
                if key == self.key:
                    self._stop()
                return ""
            if self.proc and self.key != key:
                raise ValueError("另一个窗口正在听写，请先结束录音")
            if not self.proc:
                if seq != 0:
                    raise ValueError("录音已超时，请重新开始")
                if sys.version_info[:2] != (3, 15) or sys.platform != "win32":
                    raise ValueError("此离线包需要 Windows x64 和 Python 3.15")
                self.proc = subprocess.Popen(
                    [sys.executable, "-I", "-B", "-u", str(Path(__file__).with_name("worker.py"))],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                self.key, self.seq, self.total = key, 0, 0
            if seq != self.seq or self.total + len(data) > LIMIT:
                self._stop()
                raise ValueError("录音分段异常或超过 90 秒，请重试")
            if self.timer:
                self.timer.cancel()
            self.timer = None
            p = self.proc
            final = action == "finish"
            watchdog = threading.Timer(12, p.kill)
            watchdog.daemon = True
            watchdog.start()
            try:
                p.stdin.write(struct.pack("<IB", len(data), final) + data)
                p.stdin.flush()
                line = p.stdout.readline(65536)
                if not line.endswith(b"\n"):
                    raise OSError("worker unavailable")
                self.seq += 1
                self.total += len(data)
                if final:
                    self._stop()
                else:
                    timer = threading.Timer(12, lambda: self.close(timer))
                    timer.daemon = True
                    self.timer = timer
                    timer.start()
                return line.decode("utf-8").strip()
            except Exception:
                self._stop()
                raise
            finally:
                watchdog.cancel()


def handle(request, voice):
    """Only the exact loopback origin of this Yuzhou instance may submit audio."""
    h = request.headers
    port = request.server.server_address[1]
    host = h.get("Host")
    request.close_connection = True
    if (request.client_address[0] != "127.0.0.1"
            or host not in (f"127.0.0.1:{port}", f"localhost:{port}")
            or h.get("Origin") != f"http://{host}"):
        return request.reject_post(403, "语音输入仅限本机同源窗口")
    key = h.get("X-Murmur-Id", "")
    action = h.get("X-Murmur-Action")
    seq = h.get("X-Murmur-Seq", "")
    size = h.get("Content-Length", "")
    if (not re.fullmatch("[0-9a-f]{32}", key) or action not in ("feed", "finish", "cancel")
            or not re.fullmatch("[0-9]{1,4}", seq) or not re.fullmatch("[0-9]{1,5}", size)
            or h.get("Content-Type") != "application/octet-stream" or h.get("Transfer-Encoding")
            or int(size) > 32000 or int(size) % 2 or (action == "feed" and not int(size))):
        return request.reject_post(400, "语音分段格式错误")
    try:
        request.connection.settimeout(6)
        data = request.rfile.read(int(size))
        if len(data) != int(size):
            raise ValueError("录音不完整")
        text = voice.chunk(key, int(seq), action, data)
    except ValueError as exc:
        return request._send_json(400, {"error": str(exc)})
    except (OSError, subprocess.SubprocessError):
        return request._send_json(503, {"error": "离线识别器启动失败，请检查本地模型与运行库"})
    request._send_json(200, {"text": text})
