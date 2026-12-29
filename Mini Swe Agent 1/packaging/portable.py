"""Bundle the matching Windows desktop runtime without user site-packages or settings."""
from pathlib import Path
import shutil
import sys
import zipfile

root=Path(__file__).resolve().parents[1]
home=Path(sys.base_prefix)
rt=root/"runtime"
if sys.platform!="win32" or sys.version_info[:2]!=(3,15) or sys.maxsize<2**32:
    sys.exit("Build with Windows CPython 3.15 x64")
rt.mkdir(exist_ok=True)
for name in ("python.exe","pythonw.exe","python315.dll","python3.dll","vcruntime140.dll","vcruntime140_1.dll","LICENSE.txt"):
    shutil.copy2(home/name,rt/name)
for f in (home/"DLLs").iterdir():
    if f.suffix in (".dll",".pyd") and not f.name.startswith(("_tkinter","tcl","_remote_debugging")):
        shutil.copy2(f,rt/f.name)
with zipfile.ZipFile(rt/"python315.zip","w",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
    for f in (home/"Lib").rglob("*.py"):
        rel=f.relative_to(home/"Lib")
        if rel.parts[0] not in {"site-packages","test","ensurepip","idlelib","tkinter","turtledemo","venv","__phello__"}:
            z.write(f,rel.as_posix())
(rt/"python315._pth").write_text("python315.zip\n.\n..\n",encoding="ascii")
print('Runtime ready')
