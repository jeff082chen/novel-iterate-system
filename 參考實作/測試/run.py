"""平行執行全部控制流程測試。"""
import os, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
D = Path(__file__).parent
names = re.findall(r"def (test_\w+)", (D / "test_nov.py").read_text())
if len(sys.argv) > 1: i, n = map(int, sys.argv[1].split("/")); names = names[i - 1::n]      # 分批：run.py 1/3
# 先跑一份完整的範本，多數測試從它的複本開始，不必各自從零跑完
import shutil, tempfile
T = Path(os.environ.get("NOV_TPL") or tempfile.mkdtemp(prefix="nov範本")); own = not os.environ.get("NOV_TPL")
if own: subprocess.run([sys.executable, "-c", f"import test_nov as t, shutil, pathlib\nx = t.T(); x.setUp(); x.tick(200); d = pathlib.Path({str(T)!r}); shutil.copytree(x.w, d / 'ws'); shutil.copy(x.log, d / 'calls'); x.tearDown()"], cwd=D, check=True, env={k: v for k, v in os.environ.items() if k != "NOV_TPL"})
os.environ["NOV_TPL"] = str(T)
def r(n):
    p = subprocess.run([sys.executable, "-m", "unittest", f"test_nov.T.{n}"], cwd=D, capture_output=True, text=True); return n, p.returncode, p.stderr
with ThreadPoolExecutor(max(6, 2 * (os.cpu_count() or 4))) as ex: res = list(ex.map(r, names))
if own: shutil.rmtree(T)
for n, c, e in res: print("OK  " if not c else "FAIL", n, "" if not c else e[-1200:])
print(f"{sum(not c for _, c, _ in res)}/{len(res)} 通過"); sys.exit(any(c for _, c, _ in res))
