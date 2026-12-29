"""构建 Yuzhou Agent 原生 Windows 桌面端封装产物（零第三方依赖）。

生成内容：
1. yuzhou_agent/assets/yuzhou_agent.ico（多分辨率轨道图标，纯标准库生成）
2. dist/Yuzhou Agent.exe（无控制台窗口原生 Windows 启动器，由系统 csc.exe 编译）
3. Windows 桌面快捷方式：Desktop\\Yuzhou Agent.lnk
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import zlib

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = PROJECT_ROOT / "yuzhou_agent" / "assets"
ICON_PATH = ASSETS_DIR / "yuzhou_agent.ico"
DIST_DIR = PROJECT_ROOT / "dist"
EXE_PATH = DIST_DIR / "Yuzhou Agent.exe"
CS_PATH = Path(__file__).resolve().parent / "YuzhouLauncher.cs"


def _signed_round_rect(px: float, py: float, half: float, radius: float) -> float:
    qx = abs(px) - (half - radius)
    qy = abs(py) - (half - radius)
    return math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - radius


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _render_icon_png(size: int) -> bytes:
    """Yuzhou orbital mark."""
    bg_rgb = (9, 107, 87)
    fg_rgb = (241, 255, 249)
    half, radius, aa = size * .47, size * .27, 1.
    co, si = math.cos(.646), math.sin(.646)

    raw_rows = bytearray()
    center = (size - 1) / 2.0
    for y in range(size):
        raw_rows.append(0)  # PNG filter type 0
        py = y - center
        for x in range(size):
            px = x - center
            d_rect = _signed_round_rect(px, py, half, radius)
            alpha = max(0.0, min(1.0, 0.5 - d_rect / aa))
            if alpha <= 0.0:
                raw_rows.extend((0, 0, 0, 0))
                continue

            u, v = abs(px), abs(py)
            d_glyph = math.hypot(px, py) - .055 * size
            for sign in (1, -1):
                a = (u*co + sign*v*si) / (.34 * size)
                b = (v*co - sign*u*si) / (.14 * size)
                slope = math.hypot(a/.34, b/.14)
                edge = abs(a*a+b*b-1) / max(2*slope, .01)
                d_glyph = min(d_glyph, (edge-.024)*size)
            fg_mix = max(0.0, min(1.0, 0.5 - d_glyph / aa))

            r = int(round(bg_rgb[0] * (1.0 - fg_mix) + fg_rgb[0] * fg_mix))
            g = int(round(bg_rgb[1] * (1.0 - fg_mix) + fg_rgb[1] * fg_mix))
            b = int(round(bg_rgb[2] * (1.0 - fg_mix) + fg_rgb[2] * fg_mix))
            a = int(round(alpha * 255))
            raw_rows.extend((r, g, b, a))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=9)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def build_ico(output_path: Path) -> Path:
    sizes = [16, 32, 48, 256]
    pngs = [_render_icon_png(s) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = bytearray()
    for s, blob in zip(sizes, pngs):
        w = 0 if s >= 256 else s
        h = 0 if s >= 256 else s
        entries.extend(struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(blob), offset))
        offset += len(blob)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(header + bytes(entries) + b"".join(pngs))
    return output_path


def _find_csc() -> Path:
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    candidates = [
        windir / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe",
        windir / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe",
    ]
    for c in candidates:
        if c.is_file():
            return c
    raise RuntimeError("未找到系统 .NET csc.exe 编译器")


def _generate_launcher_cs() -> str:
    return f"""using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

namespace YuzhouAgentLauncher
{{
    static class Program
    {{
        private static string ResolveProjectRoot()
        {{
            string exeDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
            if (Directory.Exists(Path.Combine(exeDir, "yuzhou_agent")))
                return exeDir;
            DirectoryInfo parent = Directory.GetParent(exeDir);
            if (parent != null && Directory.Exists(Path.Combine(parent.FullName, "yuzhou_agent")))
                return parent.FullName;
            return null;
        }}

        private static string ResolvePythonW()
        {{
            string root = ResolveProjectRoot();
            string bundled = Path.Combine(root, "runtime", "pythonw.exe");
            if (File.Exists(bundled)) return bundled;
            string system = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Python", "pythoncore-3.15-64", "pythonw.exe");
            if (File.Exists(system)) return system;
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string part in pathEnv.Split(Path.PathSeparator))
            {{
                string dir = part.Trim();
                if (dir.Length == 0) continue;
                string candidate = Path.Combine(dir, "pythonw.exe");
                if (File.Exists(candidate)) return candidate;
                string pyw = Path.Combine(dir, "pyw.exe");
                if (File.Exists(pyw)) return pyw;
            }}
            return null;
        }}

        [STAThread]
        static int Main(string[] args)
        {{
            try
            {{
                string root = ResolveProjectRoot();
                if (root == null)
                {{
                    MessageBox.Show(
                        "未找到 yuzhou_agent 包目录，请确认程序位于项目目录或 dist 子目录中。",
                        "Yuzhou Agent 启动失败",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error
                    );
                    return 1;
                }}

                string pythonw = ResolvePythonW();
                if (pythonw == null)
                {{
                    MessageBox.Show(
                        "未检测到 pythonw.exe，请先安装 Python 并加入 PATH 环境变量。",
                        "Yuzhou Agent 启动失败",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error
                    );
                    return 1;
                }}

                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = pythonw;
                psi.Arguments = "-B -X utf8 -m yuzhou_agent desktop";
                psi.WorkingDirectory = root;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                if (String.IsNullOrEmpty(Environment.GetEnvironmentVariable("YUZHOU_SAFE_ROOT"))
                    && !Directory.Exists(@"D:\\FileOrganizerTest"))
                {{
                    string workspace = Path.Combine(root, "Workspace");
                    Directory.CreateDirectory(workspace);
                    psi.EnvironmentVariables["YUZHOU_SAFE_ROOT"] = workspace;
                }}
                if (args.Length == 1 && args[0] == "--self-test")
                {{
                    string temp = Path.Combine(Path.GetTempPath(), "YuzhouCheck-" + Guid.NewGuid().ToString("N"));
                    psi.EnvironmentVariables["LOCALAPPDATA"] = temp;
                    psi.EnvironmentVariables["YUZHOU_DESKTOP_DATA_DIR"] = temp;
                    psi.EnvironmentVariables["YUZHOU_CONTEXT_DB"] = Path.Combine(temp, "test.sqlite3");
                    psi.Arguments += " --no-browser";
                    using (Process check = Process.Start(psi))
                    {{
                        check.WaitForExit();
                        return check.ExitCode;
                    }}
                }}

                Process.Start(psi);
                return 0;
            }}
            catch (Exception ex)
            {{
                MessageBox.Show(
                    "启动 Yuzhou Agent 时发生异常：\\n" + ex.Message,
                    "Yuzhou Agent 启动失败",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }}
        }}
    }}
}}
"""


def build_exe() -> Path:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    CS_PATH.write_text(_generate_launcher_cs(), encoding="utf-8")
    csc = _find_csc()
    cmd = [
        str(csc),
        "/nologo",
        "/target:winexe",
        "/optimize+",
        f"/out:{EXE_PATH}",
        f"/win32icon:{ICON_PATH}",
        "/r:System.Windows.Forms.dll",
        str(CS_PATH),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        raise RuntimeError(f"编译失败:\n{res.stdout}\n{res.stderr}")
    return EXE_PATH


def create_desktop_shortcut(target_exe: Path, icon_path: Path) -> Path:
    desktop = Path(os.environ["USERPROFILE"]) / "Desktop"
    lnk_path = desktop / "Yuzhou Agent.lnk"
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{str(lnk_path).replace(chr(39), chr(39)*2)}'); "
        f"$sc.TargetPath = '{str(target_exe).replace(chr(39), chr(39)*2)}'; "
        f"$sc.WorkingDirectory = '{str(target_exe.parent).replace(chr(39), chr(39)*2)}'; "
        f"$sc.IconLocation = '{str(icon_path).replace(chr(39), chr(39)*2)},0'; "
        "$sc.Description = 'Yuzhou Agent (MCP Desktop)'; "
        "$sc.Save()"
    )
    res = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"创建桌面快捷方式失败：{res.stderr}")
    return lnk_path


def main() -> None:
    skip_shortcut = "--no-shortcut" in sys.argv
    ico = build_ico(ICON_PATH)
    print(f"已生成图标：{ico} ({ico.stat().st_size} bytes)")
    exe = build_exe()
    print(f"已编译桌面启动器：{exe} ({exe.stat().st_size} bytes)")
    if not skip_shortcut and os.name == "nt":
        lnk = create_desktop_shortcut(exe, ico)
        print(f"已创建桌面快捷方式：{lnk}")


if __name__ == "__main__":
    main()
