"""建構文件與程式是否一致。文件是唯一的交付物，程式改了文件沒改就算錯。
用法：對照文件.py 文件路徑 [--寫入]
--寫入：把附錄 A（提示）、B（輸出格式）、C（參數）、E（開工指引）從程式抄進文件。
檢查：上述附錄逐字相同；程式裡每一句「這次要交的」都在文件裡；程式用到的中文欄位、狀態與路徑，文件都提過；提示裡沒有重複的句子。"""
import ast, difflib, re, sys
from pathlib import Path

H = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(H))
import yaml
import author, bible, cast, deep, density, nov, people

FLAT = lambda t: re.sub(r"\s+|<br>|\\n|\|", "", t)
SCHEMAS = {"同模": cast.SAME, **nov.SCHEMA, **bible.BIBLE_SCHEMA, **people.PEOPLE_SCHEMA, **density.DENSITY_SCHEMA, **author.AUTHOR_SCHEMA, **deep.DEEP_SCHEMA}
# 只在程式內部流動、換個名字也不影響行為的
INNER = {"深化考據", "取得字數", "-說明.md", "系統.md", "輸入.md", "已排", "沒有排進去的", "對照數", "-對標書目.yaml", "對標-*.yaml", ".旁註.md", "-試筆/說明.md", "-大綱.md`、`審閱/", "-設定集.md`、`審閱/", "可讀檔"}


def shape(x):
    if x["type"] == "object": return "{" + ", ".join(f"{k}: {shape(v)}" for k, v in x["properties"].items()) + "}"
    if x["type"] == "array": return "[" + shape(x["items"]) + "]"
    return {"boolean": "是否", "integer": "整數"}.get(x["type"]) or ("|".join(x["enum"]) if "enum" in x else "文字")


def appendix(s):
    """回傳附錄 A、B、C、E 應有的樣子。標題與說明文字沿用文件裡的。"""
    a, b = s.index("## 附錄 A"), s.index("## 附錄 B"); part = s[a:b]
    order = re.findall(r"(?m)^### A\.\d+ (\S+)$", part); have = [f.stem for f in (H / "提示").glob("*.md")]; order = [x for x in order if x in have] + sorted(set(have) - set(order))
    s = s[:a] + part[:part.index("### A.1 ")] + "".join(f"### A.{i} {n}\n\n````text\n{(H / '提示' / (n + '.md')).read_text().strip()}\n````\n\n" for i, n in enumerate(order, 1)) + s[b:]
    i = s.index("```text\n", s.index("## 附錄 B")); j = s.index("\n```", i); who = dict(re.findall(r"(?m)^(\S+?)（(.*)）$", s[i:j]))
    s = s[:i] + "```text\n" + "\n\n".join(f"{k}（{who.get(k, '？')}）\n  {shape(SCHEMAS[k])}" for k in [*[k for k in who if k in SCHEMAS], *[k for k in SCHEMAS if k not in who]]) + s[j:]
    i = s.index("```yaml\n月上限_USD"); j = s.index("\n```", i); s = s[:i] + "```yaml\n" + yaml.safe_dump(nov.DEFAULT_CONFIG, allow_unicode=True, sort_keys=False).strip() + s[j:]
    i = s.index("````text\n", s.index("## 附錄 E")) + 9; return s[:i] + (H / "開工指引.md").read_text().strip() + s[s.index("\n````", i):]


def pieces(n):
    """一個字串運算式裡固定的文字片段。"""
    if isinstance(n, ast.Constant): return [n.value] if isinstance(n.value, str) else []
    if isinstance(n, ast.FormattedValue): return []
    if isinstance(n, ast.JoinedStr): return [p for v in n.values for p in pieces(v)]
    return [p for c in ast.iter_child_nodes(n) for p in pieces(c)]


def check(s):
    out = []; flat = FLAT(s)
    for a, b in ((s, appendix(s)),):
        if a != b: out.append("附錄和程式不同：" + "；".join(l[:60] for l in difflib.unified_diff(a.split("\n"), b.split("\n"), n=0, lineterm="") if l[:1] in "+-" and l[:3] not in ("+++", "---"))[:600])
    names = {}
    for f in sorted(H.glob("*.py")):
        for n in ast.walk(ast.parse(f.read_text())):
            at = f"{f.stem}:{getattr(n, 'lineno', 0)}"
            if isinstance(n, ast.Tuple) and len(n.elts) == 2 and isinstance(n.elts[0], ast.Constant) and n.elts[0].value == "這次要交的":
                for p in pieces(n.elts[1]):
                    for q in re.split(r"\n", p):
                        if len(FLAT(q)) >= 10 and FLAT(q) not in flat: out.append(f"文件少了交辦文字（{at}）：{q[:70]}")
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id.startswith("ASK") for t in n.targets):
                for p in pieces(n.value):
                    for q in re.split(r"\n|\{\w+\}", p):
                        if len(FLAT(q)) >= 10 and FLAT(q) not in flat: out.append(f"文件少了交辦文字（{at}）：{q[:70]}")
            if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant): names.setdefault(n.slice.value, at)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("get", "pop", "setdefault") and n.args and isinstance(n.args[0], ast.Constant): names.setdefault(n.args[0].value, at)
            if isinstance(n, ast.Dict): [names.setdefault(k.value, at) for k in n.keys if isinstance(k, ast.Constant)]
    out += [f"文件沒提到「{k}」（{at}）" for k, at in names.items() if isinstance(k, str) and re.search(r"[\u4e00-\u9fff]", k) and k.strip("/") not in s and k not in INNER]
    for f in (H / "提示").glob("*.md"):
        L = [l for l in f.read_text().split("\n") if len(l) > 25]
        out += [f"提示重複（{f.stem}）：{a[:40]}" for i, a in enumerate(L) if any(difflib.SequenceMatcher(None, a, b).ratio() > .8 for b in L[i + 1:])]
    return out


if __name__ == "__main__":
    p = Path(sys.argv[1]); s = p.read_text()
    if "--寫入" in sys.argv: s = appendix(s); p.write_text(s)
    r = check(s); print("\n".join(r) or "文件與程式一致"); sys.exit(bool(r))
