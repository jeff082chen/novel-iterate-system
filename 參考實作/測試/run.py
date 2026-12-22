"""平行執行全部控制流程測試。"""
import os, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
D = Path(__file__).parent
names = re.findall(r"def (test_\w+)", (D / "test_nov.py").read_text())
if len(sys.argv) > 1: i, n = map(int, sys.argv[1].split("/")); names = names[i - 1::n]      # 分批：run.py 1/3
def r(n):
    p = subprocess.run([sys.executable, "-m", "unittest", f"test_nov.T.{n}"], cwd=D, capture_output=True, text=True); return n, p.returncode, p.stderr
with ThreadPoolExecutor(max(6, 2 * (os.cpu_count() or 4))) as ex: res = list(ex.map(r, names))
for n, c, e in res: print("OK  " if not c else "FAIL", n, "" if not c else e[-1200:])
print(f"{sum(not c for _, c, _ in res)}/{len(res)} 通過"); sys.exit(any(c for _, c, _ in res))
