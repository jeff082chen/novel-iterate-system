#!/usr/bin/env python3
"""小說迭代工作區的參考實作。規格以《系統環境建構文件》為準。

用法：nov.py <工作區> init | new <專案ID> <構想檔> | tick [--tasks N] | next | say <文字> | ask <問題> | status | doctor | report
設計：檔案就是狀態；一次 git commit 就是一次交易；付費呼叫以輸入雜湊快取，重跑不重複付費。
"""
import sys, os, re, json, pickle, hashlib, subprocess, fcntl, datetime, threading, shutil, collections, difflib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import unicodedata
import yaml
from deep import Deep, DEEP_CONFIG, DEEP_SCHEMA, LENS
from bible import Bible, BIBLE_CONFIG, ENTRY
from revisit import Revisit
from people import People, PEOPLE_SCHEMA
from cast import KINDS, person, brief, set_field, same_mold, same_arcs, SAME, SAME_Q
from density import Density, DENSITY_SCHEMA
from author import Author, AUTHOR_SCHEMA, bare, heading

HERE = Path(__file__).resolve().parent
TZ = datetime.timezone(datetime.timedelta(hours=8))
now = lambda: datetime.datetime.now(TZ)
stamp = lambda: now().strftime("%Y-%m-%d %H:%M:%S")
sha = lambda s: hashlib.sha256(s.encode()).hexdigest()[:16]


class Stop(Exception):
    """可預期的停止（額度、等待作者、技術故障）。訊息會寫進狀況檔。"""


_L, _B = getattr(yaml, "CSafeLoader", yaml.SafeLoader), getattr(yaml, "CSafeDumper", yaml.SafeDumper)      # 有 C 版就用，快十倍


class _D(_B):
    pass


_D.add_representer(str, lambda d, s: d.represent_scalar(
    "tag:yaml.org,2002:str", s, style="|" if "\n" in s else None))
dump = lambda o: yaml.dump(o, Dumper=_D, allow_unicode=True, sort_keys=False, width=1000)

DEFAULT_CONFIG = {
    "月上限_USD": 30.0, "輸入單價_每百萬": 8.0, "輸出單價_每百萬": 20.0, "單次輸出上限_tokens": 16000,
    "呼叫逾時_秒": 900, "同一問題改稿輪數": 2, "未核准篇後可先寫場數": 3, "平行數": 4,
    "每篇考據上限": 4, "前文原文上限_字": 15000, "帳本上限_字": 6000, "模型": {"預設": ""}, "推理強度": {"預設": "medium", "研究員": "low", "逐段讀者": "low"},
    "自動推送": False, **DEEP_CONFIG, **BIBLE_CONFIG,
}

S = lambda **p: {"type": "object", "properties": p, "required": list(p), "additionalProperties": False}
T = {"type": "string"}
B = {"type": "boolean"}
L = lambda x: {"type": "array", "items": x}
E = lambda *v: {"type": "string", "enum": list(v)}

CARD = dict(chapter=T, title=T, when=T, where=T, present=L(T), pov=T, happens=T, wants=T,
            must_not_reveal=T, end_state=T, depends_on=L(T), length=T, continues=B)
PERSON = S(name=T, nature=T, basics=T, want=T, traits=L(S(kind=E(*KINDS), what=T)), speech=T, speech_samples=L(T))
SCHEMA = {
    "開案": S(given=L(T), suggested=L(S(item=T, choice=T, why=T)), free=L(T), ask=L(S(question=T, why=T, default=T)),
            directions=L(S(name=T, premise=T, setting=T, people=T, opening=T, differs=T)), pick={"type": "integer"}, pick_why=T, avoid=L(T)),
    "定位": S(title=T, genre=T, premise=T, setting=T, timespan=T,
            voices=L(S(name=T, pov=T, distance=T, how=T)),
            characters=L(PERSON),
            relations=L(S(a=T, b=T, a_to_b=T, b_to_a=T)),
            decisions=L(S(claim=T, why=T, alternative=T, high_cost=B))),
    "篇章": S(parts=L(S(title=T, span=T, happens=T, start_state=T, end_state=T, chapters=L(S(title=T, happens=T)))),
            arcs=L(S(who=T, change=T, steps=L(T)))),
    "場景": S(scenes=L(S(**CARD)), decisions=L(S(claim=T, why=T, alternative=T, high_cost=B))),
    "校準": S(updates=L(S(scene=T, field=E(*CARD), value=T, reason=T)), note=T),
    "章前校準": S(updates=L(S(scene=T, field=E(*CARD), value=T, reason=T)), later=L(T), new_scenes=L(S(after=T, **CARD)), note=T),
    "查核": S(issues=L(S(kind=E("規則", "設定", "時間", "物件", "認知", "承接", "計畫"), severity=E("必改", "建議"),
                       quote=T, basis=T, basis_source=T, note=T, maybe_intentional=B))),
    "冷讀": S(one_line=T, keep_reading=E("會", "勉強", "不會"), keep=L(T),
            issues=L(S(severity=E("必改", "建議"), quote=T, effect=T, direction=T))),
    "評比": S(better=E("甲", "乙", "平手"), reason=T, solved_a=E("已解決", "部分", "未解決", "不適用"),
            solved_b=E("已解決", "部分", "未解決", "不適用"), flaws_a=L(S(quote=T, note=T)), flaws_b=L(S(quote=T, note=T))),
    "記錄": S(summary=T, end_state=T, entries=L(S(kind=E("事實", "說法", "認知", "物件", "承諾", "異狀"),
                                              who=L(T), content=T, known_by=L(T), quote=T))),
    "改規劃": S(renames=L(S(old=T, new=T)), setting_updates=L(S(field=E("premise", "setting", "timespan", "title"), value=T)), new_characters=L(PERSON),
             relation_updates=L(S(a=T, b=T, a_to_b=T, b_to_a=T)),
             character_updates=L(S(name=T, field=E("nature", "basics", "want", "traits", "speech"), value=T)),
             origin_updates=PEOPLE_SCHEMA["角色起點"]["properties"]["people"], part_titles=L(S(id=T, title=T)), bible_updates=L(S(**ENTRY)), arc_updates=L(S(who=T, change=T, steps=L(T))),
             card_updates=L(S(scene=T, field=E(*CARD), value=T)),
             rewrite=L(S(scene=T, goal=T, keep=T)),
             new_chapters=L(S(id=T, after=T, title=T, happens=T)), new_scenes=L(S(after=T, **CARD)), remove_scenes=L(T), move_scenes=L(S(scene=T, after=T, chapter=T)), kept=T, reason=T),
    "驗收": S(verdict=E("達成", "部分達成", "未達成"), missing=T, evidence=L(T), side_effects=T),
    "考據": S(verdict=E("支持", "不支持", "部分", "查無"), answer=T, valid_for=T, sources=L(S(url=T, title=T, quote=T)), method=T, fails_when=T),
    "學習": S(items=L(S(rule=T, scope=E("作品", "類型", "全域"), when=T, not_when=T, evidence=T))),
}


# 風格可以調的參數。額度、逾時、模型、平行數與核准相關的一律不在內
STYLE_KEYS = {"篇幅容許倍數", "考據增幅上限", "每場考據最多輪數", "每場每輪考據題數", "全書重讀間隔_採用數", "幾次採用後檢查漂移", "連續空手幾次就收斂", "同一單位最多巡幾次", "對標長度_字", "附加紀錄上限_字", "鏡頭比重", "設定考據題數", "設定集上限_字", "每章加深上限_項", "角色檔上限_字"}


SCHEMA.update(AUTHOR_SCHEMA)


REPLAN_ASK = ("依作者要求更新書名、前提或時空（setting_updates，整欄重寫）、人名（renames，全名一筆，只叫名字時的叫法另一筆，程式會把所有資料和正文一起換掉，不必為了換名字列 rewrite 或重寫別的欄位；只有諧音或拿名字開的玩笑會說不通的場才列進 rewrite）、人物設定（character_updates；traits 的 value 寫成「種類：內容」，一次改一樣，內容空白就是拿掉）、故事開場前某個人記得、相信、怎麼看別人的事（origin_updates，那個人整份重寫；新人物也要有一份；開場之後才有的，改那一場的正文）、篇名（part_titles，id 填 A01 這種編號）、人物關係（relation_updates，整筆重寫）、設定集（bible_updates，整條重寫，沒有受影響的內容照抄；新增條目也用它）、人物弧線（arc_updates，整條重寫）、場景卡（改章名時，選該章任一場，field 填 chapter，value 填新章名），需要新人物才用 new_characters，並列出已寫正文中必須改的場景（rewrite）與各自的修改目標。"
            "只動真的受影響的地方，kept 說明可以完整保留的部分。未寫的場景只更新場景卡，不列入 rewrite。需要新的一章用 new_chapters，id 填「新章1」這種暫時代號，after 填前一章的編號，第一章之前填空字串；放進那一章的場景，chapter 填同一個代號。需要新增場景才用 new_scenes，after 填前一場編號，chapter 填章編號。作者明說要刪、要移走或要調換順序才用 remove_scenes、move_scenes；move_scenes 的 chapter 填移過去之後屬於哪一章。把一部分事件往後移時，原來的場列進 rewrite，寫清楚拿掉什麼、空出來的篇幅寫什麼，移走的事件寫進新場景或後面的場景卡。刪場後若後文會接不上，把要補的事寫進相關場景。reason 只寫這份輸出真的改到的事與會因此消失的線索，不要宣稱做了欄位裡沒有的動作。")
GROW = ("這不是作者的要求，是系統從頭重讀全書之後自己的整理。照「回訪結論」與「全書追蹤表」做兩件事，沒有值得動的就全部交空清單。\n"
        "一、砍。為情節準備卻一直沒用到、後面的卡片也不需要的設定條目（物品、任務、伏筆、用語、人物）：bible_updates 填原來的 name，body 留空（正文已經寫到的拿不掉；世界的各個面向是底，沒用到也不砍）。沒有作用的未寫場景：remove_scenes（已經寫出來的場不能刪）。後面用不到的弧線步驟：arc_updates。\n"
        "二、長。正文已經把人與世界寫得比資料具體的地方，把資料補上；後面要用而現在太薄的地方先長出來；追蹤表「世界的各個面向」裡一條都沒有或只有一條的面向，也補上，寫到這個世界的人說得出那一面大概是什麼樣子就好。設定集（bible_updates，整條重寫，原有內容照抄再往下加；新條目也用它）、人物設定與關係（character_updates、relation_updates、new_characters）、弧線還沒走到的步驟（arc_updates，已經走到的照抄）、還沒寫的場景卡（card_updates）、需要的新場與新章（new_scenes、new_chapters）。長出來的東西要從已經寫出來的人、事、地方接出去，具體到可以直接用在場面裡，不要只加形容；砍掉的和長出來的一起看，不要每條線都補齊。\n"
        "不可以推翻已經寫出來的正文，不可以更動作者規則與作者確認過的決定。已寫的正文要跟著改才說得通的，列進 rewrite（會先和原稿匿名比較，沒有比較好就不採用）。會改變全書走向或結局的，不要自己動，列進 decisions 交給作者；只是讓全書變長的不算，故事需要就加（new_scenes 可以接在已經寫完的場後面）。renames、setting_updates、part_titles、origin_updates、move_scenes 交空清單。reason 只寫這份輸出真的改到的事。")


class WS(Author, Deep, Bible, People, Density, Revisit):
    SCHEMA = SCHEMA; stamp = staticmethod(stamp)
    dump = staticmethod(dump)
    stamp = staticmethod(stamp)
    side = {}        # 這一步新增與移除的場景，寫進指令檔，撤回時要用
    work = None      # 這一步屬於哪一部作品
    saw = None       # 這一步讀過哪些檔案、當時的內容；寫回之前要再對一次
    keep, late_rules, mine = [], [], set()
    sha = staticmethod(sha)
    today = staticmethod(lambda: stamp()[:10])

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.tl = threading.Lock(); self.memo = {}
        self.log_lines = []

    # ---------- 檔案與交易 ----------
    def p(self, *a): return self.root.joinpath(*a)
    def rd(self, *a):
        f = self.p(*a); t = f.read_text() if f.exists() else ""
        if self.saw is not None: self.saw.setdefault(f, sha(t))
        return t
    def y(self, *a):
        """讀 YAML。同一份檔案沒變就用上次解析的結果（每次給新的一份，改了不會影響別人）。"""
        f = self.p(*a)
        try: z = f.stat(); k = (z.st_mtime_ns, z.st_size, z.st_ino)
        except OSError: return {}
        if self.saw is not None and f not in self.saw: self.saw[f] = sha(f.read_text())
        hit = self.memo.get(f)
        if not hit or hit[0] != k: hit = self.memo[f] = (k, pickle.dumps(yaml.load(f.read_text() or "null", _L) or {}))
        return pickle.loads(hit[1])

    def wr(self, path, text):
        f = self.p(path); f.parent.mkdir(parents=True, exist_ok=True)
        if (self.saw or {}).get(f) not in (None, sha(f.read_text() if f.exists() else "")):      # 這一步讀過之後，作者又改了同一份檔案
            self.keep = [*self.keep, str(f.relative_to(self.root))]; raise Stop(f"執行期間前提被改動：你剛改了 {f.name}，這份結果不採用，下一輪以新內容重做")
        if str(path).startswith("小說/"):      # 先記下系統要寫什麼：中斷後才分得出是寫一半，還是作者改的
            with open(self.p("系統/執行/寫過.txt"), "a") as g: g.write(sha(text) + "\n")
        t = f.with_name(f.name + ".tmp"); t.write_text(text); os.replace(t, f)
        if self.saw is not None: self.saw[f] = sha(text); self.mine.add(str(f.relative_to(self.root)))

    def wy(self, path, obj): self.wr(path, dump(obj))

    def git(self, *a, check=True):
        r = subprocess.run(["git", "-c", "core.quotepath=false", "-c", "user.name=novel", "-c", "user.email=novel@localhost",
                            "-c", "commit.gpgsign=false", *a], cwd=self.root, capture_output=True, text=True)
        if check and r.returncode: raise RuntimeError(f"git {a}: {r.stderr}")
        return r.stdout.strip()

    def dirty(self):
        r = subprocess.run(["git", "-c", "core.quotepath=false", "status", "--porcelain", "-uall"], cwd=self.root, capture_output=True, text=True, check=True)
        return r.stdout.rstrip("\n")   # 不可 strip：每行前兩格是狀態碼

    AUTHOR = re.compile(r"作者/(收件匣\.md|規則/|構想)")   # 只有作者會改的位置；任何回滾都不得碰

    def touched(self, only=""):
        """系統只新增正文檔，從不修改既有的；既有正文檔有變動，一定是作者改的。最新正文檔有變動而不是這一步寫的，也是。"""
        g = [l[3:].strip('"') for l in self.dirty().splitlines() if "M" in l[:2]]
        return [x for x in g if x.startswith(only) and (re.match(r"作品/P\d+/正文/S\d+/v\d+\.md$", x) or x.startswith("小說/") and x not in self.mine and sha(self.rd(x)) not in self.rd("系統/執行/寫過.txt"))]

    def rollback(self):
        """退回上次提交，但保住作者在執行期間寫下的東西。"""
        mine = [l[3:].strip('"') for l in self.dirty().splitlines() if self.AUTHOR.match(l[3:].strip('"'))] + self.touched() + self.keep
        self.keep = []; keep = {a: self.rd(a) for a in mine if self.p(a).is_file()}
        self.git("reset", "-q", "--hard", "HEAD"); self.git("clean", "-fdq")
        for a, t in keep.items(): self.wr(a, t)

    def commit(self, msg):
        self.git("add", "-A"); own = self.touched()
        if own: self.git("reset", "-q", "HEAD", "--", *own)      # 執行期間作者改了正文：不混進這次提交，下一輪開工時照「作者親改」納入
        if self.git("diff", "--cached", "--name-only"): self.git("commit", "-qm", msg)
        self.p("系統/執行/寫過.txt").unlink(missing_ok=True); self.log(msg)

    def log(self, msg):
        line = f"{stamp()} {msg}"; print(line, flush=True)
        with open(self.p("系統/執行/日誌.txt"), "a") as f: f.write(line + "\n")

    def lock(self):
        self.p("系統/執行/呼叫").mkdir(parents=True, exist_ok=True)      # 不進版本庫，重新下載的工作區沒有這個資料夾
        f = open(self.p("系統/執行/鎖"), "w")
        try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: print("另一個工作輪正在執行，本次不做事"); sys.exit(0)
        self._lock = f

    def init(self):
        for d in ("作者/規則/類型", "作者/回覆", "作者/審閱", "共用/參考作品", "共用/考據", "共用/技法", "共用/自有範例",
                  "共用/點子", "作品", "系統/提示", "系統/執行/呼叫", "系統/救援", "系統/指令"):
            self.p(d).mkdir(parents=True, exist_ok=True)
        for f in (HERE / "提示").glob("*.md"): shutil.copy(f, self.p("系統/提示", f.name))
        self.wr(".gitignore", "系統/執行/\n系統/救援/\n共用/參考作品/原文/\n*.tmp\n__pycache__/\n")
        self.wr("作者/規則/全域.md", "# 全域規則\n\n一行一條。你可以直接改這個檔案；系統只會在末尾附上你說過的原句。\n\n")
        self.wr("作者/收件匣.md", "")
        self.wy("共用/偏好.yaml", {"偏好": []})
        self.wy("系統/設定.yaml", DEFAULT_CONFIG)
        self.wy("系統/狀態.yaml", {"作用專案": None, "模式": "運作"})
        self.wr("系統/執行/費用.jsonl", "")
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.root)
        self.commit("建立工作區")

    @property
    def cfg(self):
        own = {}
        for l in reversed(self.layers(self.work)):      # 排在前面的風格優先
            for k, v in self.y(self.lp(self.work, l), "參數.yaml").items():
                if k in STYLE_KEYS: own[k] = {**own.get(k, {}), **v} if isinstance(v, dict) else v
        return {**DEFAULT_CONFIG, **self.y("系統/設定.yaml"), **own}

    # ---------- 作品風格層：只在「作品/P編號/風格/<風格名>/」存在時作用，不存在時所有輸入與原本逐字相同 ----------
    @staticmethod
    def lp(pid, layer): return f"作品/{pid}/風格/{layer}"

    def layers(self, pid):
        """這部作品裝了哪些風格，依 順序.yaml 排列；沒列到的排最後。"""
        d = self.p(f"作品/{pid}/風格") if pid else None
        if not d or not d.is_dir(): return []
        have = sorted(x.name for x in d.iterdir() if (x / "DLC.md").exists() or (x / "提示").is_dir()); o = [x for x in (self.y(f"作品/{pid}/風格/順序.yaml").get("順序") or []) if x in have]
        return o + [x for x in have if x not in o]

    def styled(self, role, system, only=None):
        """把各份風格給這個角色的附加指示接在原提示後面。"""
        own = [(l, t) for l in ([only] if only else self.layers(self.work)) if (t := self.rd(self.lp(self.work, l), f"提示/{role}.md").strip())] if self.work else []
        if not own: return system
        head = "【本作風格】\n以下只適用於這部作品。與上面的一般原則不同時照這裡；與作者規則或作者指示牴觸時，照作者的。輸出格式不變。\n"
        if len(own) == 1: body = own[0][1]
        else:
            head += "這部作品疊加了幾份風格，各管各的範圍。某一份沒有提到的事，不表示不可以。兩份對同一件事的要求不同時，看那件事屬於誰的範圍；都屬於時，照排在前面的。\n"
            body = "\n\n".join(f"〔{l}〕管：{self.rd(self.lp(self.work, l), '範圍.txt').strip()}\n{t}" for l, t in own)
        return f"{system.strip()}\n\n{head}{body}\n".lstrip()

    # 附加紀錄：每場定稿後抽一次，依「分組」排成一行一行
    def note_def(self, pid, layer): return self.y(self.lp(pid, layer), "紀錄.yaml")

    def unnoted(self, pid, st):
        for l in self.layers(pid):
            if not self.note_def(pid, l): continue
            for s in st["順序"]:
                if st["場"][s]["狀態"] == "完成" and not st["場"][s].get("待重驗") and self.y(self.lp(pid, l), f"紀錄/{s}.yaml").get("依據版本") != st["場"][s]["版"]: return s, l
        return None

    def notes(self, pid, layer, st, ids, names=None):
        """同一組的紀錄依閱讀順序排成一行；每組留最早一筆與最近四筆，讓讀的人看得出起點與走向。"""
        d = self.note_def(pid, layer); g = collections.OrderedDict()
        for s in ids:
            for e in self.y(self.lp(pid, layer), f"紀錄/{s}.yaml").get("items", []):
                if names is None or e["who"] == d.get("共通") or any(n in e["who"] or e["who"] in n for n in names): g.setdefault(tuple(e[k] for k in d["分組"]), []).append((s, e))
        a, *rest = d["顯示"]; rows = []
        for k, v in g.items():
            v = v if len(v) <= 5 else v[:1] + v[-4:]
            rows.append((v[-1][0], "｜".join(k) + "：" + " → ".join(f"[{s}] {e[a]}" + "".join(f"（{e[r]}）" for r in rest if e[r]) for s, e in v), len(v)))
        cap = self.y(self.lp(pid, layer), "參數.yaml").get("附加紀錄上限_字", 4000); o = st["順序"]; drop = 0
        while rows and sum(len(r[1]) for r in rows) > cap: rows.remove(min(rows, key=lambda r: (r[2] > 1, o.index(r[0])))); drop += 1
        return "\n".join(r[1] for r in rows) + (f"\n（另有 {drop} 組較久沒出現或只有一筆的未列）" if drop else "")

    def extra(self, role, pid, st, sid=None):
        out = []; o = st["順序"]
        for l in self.layers(pid):
            d = self.note_def(pid, l); how = d.get("給", {}).get(role)
            if not how: continue
            t = self.notes(pid, l, st, o if how == "全部" or not sid else o[:o.index(sid) + (how == "到這一場")], None if how == "全部" or not sid else self.card(pid, sid)["present"])
            if t: out.append((d["名稱"], t))
        return out

    def do_note(self, pid, sid, layer):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); d = self.note_def(pid, layer); text = self.text(pid, st, sid); pick = d.get("選項", {}); f = self.lp(pid, layer) + "/紀錄/"
        tags = list(dict.fromkeys("｜".join(e[k] for k in d["分組"]) for s in st["順序"] if s != sid for e in self.y(f + f"{s}.yaml").get("items", [])))
        v, _ = self.call("附加紀錄", [("主要人物名單", "、".join(c["name"] for c in self.y(P + "設定.yaml")["characters"])), ("已有的標籤", "\n".join(tags)), ("正文", text)],
                         S(items=L(S(**{k: E(*pick[k]) if k in pick else T for k in d["欄位"]}))), sid, only=layer)
        ok, bad = self.verify_quotes(v["items"], text); self.wy(f + f"{sid}.yaml", {"依據版本": st["場"][sid]["版"], "items": ok, "剔除": bad})
        self.wr(f"作者/審閱/{pid}-{d['名稱']}.md", f"# {d['名稱']}（到 {sid} 為止有更新）\n\n" + "\n".join("- " + l for l in self.notes(pid, layer, st, st["順序"]).splitlines()) + "\n")

    # ---------- 開工檢查：分辨「上次中斷的殘留」與「作者親手改的檔案」 ----------
    def recover(self):
        """開工時先處理中斷，再納入作者的改動。"""
        u = self.y("系統/本月用量.yaml")      # 執行目錄不進版本庫；換了一台機器，本月已經花的錢要接著算
        if u.get("月") == now().strftime("%Y-%m") and not self.p("系統/執行/費用.jsonl").exists(): self.money(ev="結算", id="承接", usd=u["已用"], role="承接", tag="換機器前已用", key="", tin=0, tout=0, sec=0)
        mark = self.p("系統/執行/進行中.txt"); d = self.dirty()
        if mark.exists():
            if d:
                r = self.p("系統/救援", now().strftime("%m%d-%H%M%S")); r.mkdir(parents=True)
                (r / "差異.patch").write_text(self.git("diff", "HEAD")); (r / "說明.txt").write_text(mark.read_text() + "\n" + d)
                for l in d.splitlines():      # 還沒進版本庫的新檔，差異裡看不到，另外抄一份
                    if l.startswith("??") and (q := self.p(l[3:].strip('"'))).is_file(): (r / "新檔" / l[3:].strip('"')).parent.mkdir(parents=True, exist_ok=True); shutil.copy(q, r / "新檔" / l[3:].strip('"'))
                self.rollback()
            self.log(f"上次中斷於「{mark.read_text()}」，已退回最後一次完整提交，殘留存入救援")
            mark.unlink()
        self.intake()

    def intake(self):
        """每一步之前都跑一次：作者隨時可能正在改檔案。"""
        for l in self.git("-c", "core.quotepath=off", "status", "--porcelain", "--", "小說").splitlines():
            path = l.strip()[1:].strip().strip('"')
            if "M" in l[:2]:
                new = self.rd(path); self.git("checkout", "--", path); t = self.edited_novel(path, self.rd(path), new); self.log(f"作者改了 {path}" + ("：" + t if t else "")); self.wy("系統/狀態.yaml", {**self.y("系統/狀態.yaml"), "提醒": t})
        for l in self.dirty().splitlines():
            path = l[3:].strip('"'); m = re.match(r"作品/(P\d+)/正文/(S\d+)/v(\d+)\.md$", path)
            if m and l[:2].strip() == "M":   # 作者直接改了正文：另存為新版本，原版還原
                pid, sid, n = m.groups(); text = self.rd(path); self.git("checkout", "--", path)
                st = self.y(f"作品/{pid}/進度.yaml"); sc = st["場"].get(sid)
                if not sc: continue
                sc["末版"] += 1; v = sc["末版"]
                self.wr(f"作品/{pid}/正文/{sid}/v{v}.md", text)
                if int(n) != sc["版"]:           # 改的是舊版：採用它會丟掉後面的改動，先存著等作者說
                    sc.setdefault("殘留", []).append(f"你改了 {sid} 的舊版 v{n}（現行是 v{sc['版']}），已存成 v{v} 但沒有採用。要採用哪些改動請在收件匣說明"); self.wy(f"作品/{pid}/進度.yaml", st); self.log(f"作者改了 {sid} 的舊版 v{n}，存為 v{v}，未採用"); continue
                was = self.norm(self.text(pid, st, sid)); mine = [x.strip() for x in re.split(r"(?<=[。！？」\n])", text) if len(self.norm(x)) >= 4 and self.norm(x) not in was]
                sc["作者句"] = [x for x in sc.get("作者句", []) if self.norm(x) in self.norm(text)] + mine
                sc.setdefault("版史", []).append({"版": v, "時": stamp(), "因": "你親手改的", "採用": True}); sc.update(版=v, 狀態="待複核", 作者親改=True, 需漣漪=True, 基準版=v, 未驗漂移=0, 可讀版=v); self.reopen(st, sid); self.wy(f"作品/{pid}/進度.yaml", st)      # 作者改完馬上看得到自己的字，不等查核
                self.log(f"作者親改 {sid}，存為 v{v}")
            elif path.endswith(".yaml") and self.p(path).is_file():
                try: ok = isinstance(yaml.load(self.rd(path), _L), (dict, list, type(None)))
                except yaml.YAMLError: ok = False
                if not ok:                       # 格式壞掉的設定檔會讓每一輪都當機：另存後還原，並告訴作者
                    r = self.p("系統/救援", now().strftime("%m%d-%H%M%S")); r.mkdir(parents=True, exist_ok=True); (r / Path(path).name).write_text(self.rd(path))
                    self.git("checkout", "--", path) if "?" not in l[:2] else self.p(path).unlink(); self.log(f"{path} 不是有效的 YAML，已還原；你改的版本存在 {r.relative_to(self.root)}")
        rules = [m for m in re.findall(r"作者/規則/([^\s\"]+)\.md", self.dirty() + "\n" + "\n".join(self.late_rules))]; self.late_rules = []
        for pid in {self.y("系統/狀態.yaml").get("作用專案")} if any(not re.fullmatch(r"P\d+", r) for r in rules) else {r for r in rules}:      # 作者直接改規則檔，和下指示一樣要重新看過
            st = pid and self.y(f"作品/{pid}/進度.yaml")
            if st and st.get("巡迴"): self.revive(st); self.wy(f"作品/{pid}/進度.yaml", st)
        self.tidied()
        if self.dirty(): self.commit("納入作者的變更")

    def step(self, name):
        """每一步：先立標記，結束時一次提交，再撤標記。"""
        ws = self

        class Ctx:
            def __enter__(s): ws.p("系統/執行/進行中.txt").write_text(name); ws.saw = {}; ws.mine = set()
            def __exit__(s, t, e, tb):
                ws.saw = None
                if t is None:
                    ws.late_rules = [r for r in re.findall(r"作者/規則/[^\s\"]+\.md", ws.dirty()) if r not in ws.mine]      # 作者趁這一步在跑時改的，下一步開頭才處理
                    if os.environ.get("NOV_CRASH") == "before_commit": os._exit(9)
                    ws.render(name); ws.wy("系統/本月用量.yaml", {"月": now().strftime("%Y-%m"), "已用": round(sum(ws.ledger()), 4)}); ws.commit(name)
                elif issubclass(t, Stop) and ws.dirty(): ws.rollback()
                ws.p("系統/執行/進行中.txt").unlink(missing_ok=True)
        return Ctx()

    # ---------- 費用與模型呼叫 ----------
    def ledger(self, detail=False):
        month = now().strftime("%Y-%m"); spent = held = 0.0; open_ = {}
        for l in self.rd("系統/執行/費用.jsonl").splitlines():
            r = json.loads(l)
            if not r["at"].startswith(month): continue
            if r["ev"] == "預留": open_[r["id"]] = r["usd"]
            else: open_.pop(r["id"], None); spent += r["usd"]
        return open_ if detail else (spent, sum(open_.values()))

    def spent_today(self):
        return sum(r["usd"] for r in map(json.loads, self.rd("系統/執行/費用.jsonl").splitlines()) if r["ev"] == "結算" and r["at"][:10] == stamp()[:10])

    def money(self, **r):
        with open(self.p("系統/執行/費用.jsonl"), "a") as f:
            f.write(json.dumps({"at": stamp(), **r}, ensure_ascii=False) + "\n"); f.flush(); os.fsync(f.fileno())

    @classmethod
    def scene_ids(cls, v):
        """模型常把場景欄寫成「S005 涵洞」或「S004、S005 的段尾」。只留編號；一項指到多場就拆開，原本的說明併進目標。只供閱讀的欄位（評論者的 curve）不動。"""
        if isinstance(v, list):
            out = []
            for x in v:
                ids = list(dict.fromkeys(re.findall(r"S\d{3,}", x["scene"]))) if isinstance(x, dict) and isinstance(x.get("scene"), str) and "pull" not in x else []
                if ids and x["scene"].strip() != ids[0]:
                    x = {**x, **({"goal": f"〔{x['scene'].strip()}〕{x['goal']}"} if "goal" in x else {})}
                    out += [cls.scene_ids({**x, "scene": i}) for i in (ids if "goal" in x else ids[:1])]
                else: out.append(cls.scene_ids(x))
            return out
        if isinstance(v, dict): return {k: re.search(r"S\d{3,}", y)[0] if k == "after" and isinstance(y, str) and re.search(r"S\d{3,}", y) else [(re.findall(r"S\d{3,}", z) or [z])[0] for z in y] if k in ("scenes", "remove_scenes") and y and isinstance(y[0], str) else cls.scene_ids(y) for k, y in v.items()}
        return v

    def call(self, role, blocks, schema=None, tag="", sample=0, tools="", cap=0, only=None):
        c = self.cfg; system = self.styled(role, self.rd(f"系統/提示/{role}.md"), only)
        user = "\n\n".join(f"【{t}】\n{b.strip()}" for t, b in blocks if b and b.strip())
        eff = c["推理強度"].get(role, c["推理強度"]["預設"])
        model = c["模型"] if isinstance(c["模型"], str) else c["模型"].get(role, c["模型"].get("預設", ""))
        key = sha(json.dumps([system, user, schema, model, eff, sample], ensure_ascii=False))
        d = self.p("系統/執行/呼叫", key); out = d / "輸出.json"
        if out.exists():
            self.log(f"  ↺ {role} {tag} 沿用已付費結果 {key}"); return self.scene_ids(json.loads(out.read_text())["value"]), key
        est = len(system + user) * 1.5 / 1e6 * c["輸入單價_每百萬"] + c["單次輸出上限_tokens"] / 1e6 * c["輸出單價_每百萬"]
        if tools: est = max(est, cap or c["研究員單次上限_USD"])      # 會自己多次搜尋的呼叫，以單次上限預留
        with self.tl:
            spent, held = self.ledger()
            if spent + held + est > c["月上限_USD"]:
                raise Stop(f"本月額度不足：已用 {spent:.2f}、預留 {held:.2f}、這次需預留 {est:.2f}、上限 {c['月上限_USD']:.2f} USD")
            rid = f"{key}-{now().strftime('%H%M%S%f')}"; self.money(ev="預留", id=rid, usd=round(est, 4))
        d.mkdir(parents=True, exist_ok=True); (d / "系統.md").write_text(system); (d / "輸入.md").write_text(user)
        cmd = ["claude", "-p", "--tools", tools, *(["--allowedTools", tools] if tools else []), "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
               "--no-session-persistence", "--output-format", "json", "--effort", eff, "--system-prompt", system]
        if model: cmd += ["--model", model]
        if tools: cmd += ["--max-budget-usd", str(cap or c["研究員單次上限_USD"])]
        if schema: cmd += ["--json-schema", json.dumps(schema, ensure_ascii=False)]
        empty = self.p("系統/執行/空目錄"); empty.mkdir(exist_ok=True); t0 = now(); err = ""
        try:
            r = subprocess.run(cmd, input=user, capture_output=True, text=True, cwd=empty, timeout=c["呼叫逾時_秒"])
            (d / "原始.json").write_text(r.stdout or r.stderr); j = json.loads(r.stdout)
        except (subprocess.TimeoutExpired, json.JSONDecodeError) as e:
            raise Stop(f"模型呼叫沒有可用回應（{role} {tag}）：{type(e).__name__}，預留金額保留待查")
        self.money(ev="結算", id=rid, usd=round(j.get("total_cost_usd", 0), 5), role=role, tag=tag, key=key,
                   tin=sum(j["usage"].get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
                   tout=j["usage"]["output_tokens"], sec=round((now() - t0).total_seconds()))
        val = j.get("structured_output") if schema else j.get("result")
        if tools and "budget" in str(j.get("subtype")):      # 查證超出單次預算：當作查無，不能讓整個流程卡在同一題
            blank = lambda x: ("查無" if "查無" in x["enum"] else x["enum"][-1]) if "enum" in x else {k: blank(v) for k, v in x["properties"].items()} if x["type"] == "object" else [] if x["type"] == "array" else ""
            val = blank(schema)
        elif j.get("is_error") or not val: raise Stop(f"模型回報錯誤（{role} {tag}）：{str(j.get('result'))[:200]}")
        if not schema and "<正文>" in system and not re.search("<正文>.*</正文>", val, re.S): raise Stop(f"輸出缺少正文標籤（{role} {tag}），原始回應已保留，下一輪重新呼叫")
        out.write_text(json.dumps({"value": val}, ensure_ascii=False, indent=1))      # 只有合格的輸出才能重用，否則會永遠取回同一份壞結果
        self.log(f"  · {role} {tag} {j['total_cost_usd']:.3f} USD {round((now()-t0).total_seconds())}s")
        if os.environ.get("NOV_CRASH") == "after_call": os._exit(9)
        return self.scene_ids(val), key

    def quoted(self, role, blocks, schema, tag, rows, good):
        """要附原句的抽取。原句對不上的超過兩成（且不只兩筆）就重抽一次，取對得上比較多的那份。回傳 (結果, 對不上的筆數)。"""
        best = None
        for n in range(2):
            v, _ = self.call(role, blocks, schema, tag, sample=n); r = rows(v); bad = sum(not good(x) for x in r)
            if best is None or bad / max(1, len(r)) < best[1] / max(1, best[2]): best = (v, bad, len(r))
            if bad <= max(2, len(r) * 0.2): break
            self.log(f"  ！{role} {tag} 有 {bad}/{len(r)} 筆原句對不上正文" + ("，重抽一次" if not n else ""))
        return best[0], best[1]

    # ---------- 讀取專案 ----------
    def world(self, pid): s = self.y(f"作品/{pid}/設定.yaml"); return f"{s.get('setting', '')}\n{s.get('timespan', '')}".strip()

    def rules(self, pid):
        meta = self.y(f"作品/{pid}/作品.yaml"); out = []
        for name, f in (("全域", "作者/規則/全域.md"), *((f"類型：{t}", f"作者/規則/類型/{t}.md") for t in meta.get("類型", [])),
                        ("本作", f"作者/規則/{pid}.md")):
            body = [l.strip() for l in self.rd(f).splitlines() if l.strip().startswith("- ")]
            if body: out.append(f"{name}\n" + "\n".join(body))
        return "\n".join(out) or "（作者尚未設定規則）"

    def prefs(self, pid):
        return "\n".join(f"- {x['rule']}（適用：{x['when']}；不適用：{x['not_when']}）" for x in self.y("共用/偏好.yaml").get("偏好", [])
                         if x.get("有效", True) and (x["scope"] != "作品" or x["作品"] == pid))

    def text(self, pid, st, sid, v=None): return self.rd(f"作品/{pid}/正文/{sid}/v{v or st['場'][sid]['版']}.md").strip()
    def card(self, pid, sid): return self.y(f"作品/{pid}/規劃/場景/{sid}.yaml")
    def before(self, st, sid): o = st["順序"]; return o[:o.index(sid)]

    def card_text(self, pid, sid):
        c = self.card(pid, sid); n = dict(title="場名", when="時間", where="地點", present="在場", pov="視角", happens="發生的事",
                                          wants="各人此刻想要的", must_not_reveal="此時不能說破", end_state="結束時的狀態", length="篇幅")
        t = "\n".join(f"{z}：{'、'.join(c[k]) if isinstance(c[k], list) else c[k]}" for k, z in n.items() if c.get(k))
        return t + self.joint(pid, sid) + ("\n作者對這一場的要求：" + "；".join(c["作者要求"]) if c.get("作者要求") else "") + ("\n編輯提醒（自然地做到，做不到就在旁註說明）：" + "；".join(c["編輯提醒"]) if c.get("編輯提醒") else "")

    def joined(self, pid, st, sid):
        """這一場是不是接著上一場寫下去：同一章、卡片標了 continues。這種邊界只是分開寫，不是場景切換。"""
        o = st["順序"]; i = o.index(sid); return bool(i and st["場"][o[i - 1]]["章"] == st["場"][sid]["章"] and self.card(pid, sid).get("continues"))

    def joint(self, pid, sid):
        """卡片後面由程式加的話：接著上一場寫，或下一場會接著這一場寫。"""
        st = self.y(f"作品/{pid}/進度.yaml"); o = st.get("順序", []); out = ""
        if sid not in o: return out
        if self.joined(pid, st, sid): out += "\n接著上一場寫：時間、地點、在場的人都沒變，中間沒有跳過任何事。從上一場最後一句接下去，不要重新開場，不要重新交代場地、人和剛講定的事。"
        nxt = o[o.index(sid) + 1:][:1]
        if nxt and self.joined(pid, st, nxt[0]): out += "\n下一場會從這一場的最後一句直接接下去：這一場不要收尾，停在事情進行到一半也可以。"
        return out

    def alike(self, cs, arcs, tag):
        """欄位比不出意思上的雷同，請查核員看整組人。有弧線時只問弧線。"""
        if len(cs) < 3: return []
        q = SAME_Q + ("人物已經定了，這次只列弧線的問題。" if arcs else ""); v, _ = self.call("查核員", [("人物", "\n\n".join(person(c) for c in cs)), ("弧線", "\n".join(f"{a['who']}：{a['change']}" for a in arcs) or "（還沒有，不用看）"), ("這次要交的", q)], SAME, tag + "同模")
        return [f"{'、'.join(x['who'])}：{x['what']}改法：{x['change']}" for x in v["items"][:3]]

    def vary(self, v, bad, blocks, sch, tag):
        """整組人太像時請規劃師重交一次。只重交一次，沒改好也照用，不為此卡住。"""
        return self.call("規劃師", blocks, SCHEMA[sch], tag + "差異")[0] if bad else v

    def cast(self, pid, names=None):
        s = self.y(f"作品/{pid}/設定.yaml"); out = []
        for c in s.get("characters", []):
            if names and not any(c["name"] in n or n in c["name"] for n in names): continue
            out.append(person(c))
        here = [c["name"] for c in s.get("characters", []) if not names or any(c["name"] in n or n in c["name"] for n in names)]
        out += [f"{r['a']}對{r['b']}：{r['a_to_b']}　{r['b']}對{r['a']}：{r['b_to_a']}" for r in s.get("relations", []) if r["a"] in here and r["b"] in here]
        return "\n".join(out)

    def prev_text(self, pid, st, sid):
        """往回取完整前文，直到字數上限；更早的只給摘要，但場景卡指明依賴的舊場給原文。回傳 (摘要, 原文)。"""
        full, summ, used = [], [], 0; dep = self.card(pid, sid).get("depends_on", []); cap = self.cfg["前文原文上限_字"]
        for s in reversed([x for x in self.before(st, sid) if st["場"][x]["版"] and st["場"][x]["狀態"] != "待寫"]):
            t = self.text(pid, st, s)
            if not summ and (used + len(t) <= cap or not full): full.append(t); used += len(t)
            else: summ.append(f"{s}：{self.y(f'作品/{pid}/帳本/{s}.yaml').get('summary', '')}" + (f"\n（這一場必須對得上，附原文）\n{t}\n（原文結束）" if s in dep else ""))
        return "\n".join(reversed(summ)), "\n\n＊\n\n".join(reversed(full))

    def facts(self, pid, st, sid, names):
        rows = []; here = self.places(pid, st, sid)
        for s in self.before(st, sid):
            for e in self.y(f"作品/{pid}/帳本/{s}.yaml").get("entries", []):
                near = any(n in w or w in n for n in names for w in e["who"] + e["known_by"])
                if near or e["kind"] in ("承諾", "異狀") or (s in here and e["kind"] in ("事實", "物件")):      # 回到去過的地方，那裡發生過的事也要帶上
                    rows.append((2 if e["kind"] in ("承諾", "異狀", "認知") else 1 if near else 0, f"[{s} {e['kind']}] {e['content']}（知道的人：{'、'.join(e['known_by'])}；原句：「{e['quote']}」）"))
        cap = self.cfg["帳本上限_字"]; drop = 0
        while sum(len(r[1]) for r in rows) > cap:
            i = min(range(len(rows)), key=lambda i: rows[i][0]); rows.pop(i); drop += 1
        return "\n".join(r[1] for r in rows) + (f"\n（另有 {drop} 筆較舊的細節因篇幅未列）" if drop else "")

    # ---------- 上下文包：每個角色能看到什麼，全部集中在這裡 ----------
    def pack(self, role, pid, st, sid, **k):
        c = self.card(pid, sid); summ, prev = self.prev_text(pid, st, sid); R = ("作者規則", self.rules(pid)); W = ("時空", self.world(pid))
        fx = ("帳本：已成立的事", self.facts(pid, st, sid, c["present"]))
        voice = ("敘述聲音", self.rd(f"作品/{pid}/聲音.md") if not k.get("voice") else k["voice"])
        bib = lambda: self.bible(pid, st, sid); mind = lambda: self.minds(pid, st, sid, c["present"])
        if role == "寫手":
            return [W, bib(), ("在場人物", self.cast(pid, c["present"])), voice, ("可參考的偏好（不是命令）", self.prefs(pid)),
                    ("更早的情節摘要", summ), fx, mind(), *self.extra("寫手", pid, st, sid), ("前文", prev or "（這是全書第一場）"), R, self.density_block(pid, st, sid), self.reader_now(pid, st, sid), ("場景卡", self.card_text(pid, sid))]
        if role == "冷讀者":
            return [("前文的最後一段", prev[-3000:]), ("這一場", k["text"])]
        if role == "查核員":
            return [R, W, bib(), ("人物設定", self.cast(pid, c["present"])), fx, mind(), *self.extra("查核員", pid, st, sid), ("更早的情節摘要", summ), ("前文", prev), ("場景卡（計畫）", self.card_text(pid, sid)),
                    ("待查正文", k["text"])]
        if role == "改稿者":
            return [W, bib(), voice, ("在場人物", self.cast(pid, c["present"])), fx, mind(), *self.extra("改稿者", pid, st, sid), ("前文的最後一段", prev[-3000:]), R,
                    ("先前的版本（作者要從這裡取回一部分）", self.text(pid, st, sid, v) if (v := st["場"][sid].get("參考版")) and "先前的版本" in k["goals"] else ""),
                    ("此時不能說破", c.get("must_not_reveal", "")), ("原稿", k["text"]), ("必須保留", k["keep"]), ("要解決的問題", k["goals"])]
        if role == "評比者":
            return [("前文的最後一段", prev[-2000:]), ("甲", k["a"]), ("乙", k["b"]), ("待解決問題", k["goals"])]
        raise KeyError(role)

    # ---------- 決定下一步（純程式，不花錢） ----------
    FIXED = re.compile(r"暫停深化|恢復深化|暫停創作|全部暫停|(?:可以)?(?:恢復|繼續)(?:寫|工作|創作)?(?:了|吧)?|切換專案\s*P\d+|P\d+\s*改?用試筆\s*[123]|確認\s*(P\d+\s*)?D\d+|核准\s*P\d+\s*A\d+\s*v\d+|還原\s*(P\d+\s*)?X\d+|(P\d+\s*)?X\d+\s*改回去")

    FIXED = re.compile(FIXED.pattern + "|" + Author.MORE_FIXED.pattern)
    @staticmethod
    def canon(t): return unicodedata.normalize("NFKC", t).strip().rstrip("。.!！ ")

    def easy(self, new):
        """切換專案不能越過前面的自然語言，否則那段話會被算到別的作品；排在切換之後、又沒寫明作品的指令也要跟著等。"""
        plain = held = False
        for x in new:
            c = self.canon(x[1])
            if not self.FIXED.fullmatch(c): plain = True; continue
            if c.startswith("切換專案") and plain: held = True; continue
            if held and not re.search(r"P\d+|停|恢復|繼續", c): continue
            return x
        return None

    def next(self):
        t = self.step_of()
        if t[0] not in ("校準", "設定加深", "送審"): return t      # 設定集在這兩步之前要跟上改過的正文
        st = self.y(f"作品/{t[1]}/進度.yaml"); o = list(st["章"]); ch = self.upkeep_due(t[1], st, o[:o.index(t[2])] if t[0] in ("校準", "設定加深") else [c for c in o if st["章"][c]["篇"] == t[2]] if t[0] == "送審" else o)
        return ("設定維護", t[1], ch) if ch else t

    def step_of(self):
        s = self.y("系統/狀態.yaml"); new = self.unread(); self.work = s["作用專案"]
        easy = self.easy(new)      # 固定格式不必等前面的自然語言，額度用盡時才不會被擋住
        if easy: return ("指令", easy)
        if new and s["模式"] != "全部暫停": return ("指令", new[0])
        if s["模式"] != "運作": return ("等待", f"作者設定為「{s['模式']}」")
        pid = s["作用專案"]
        if not pid: return ("等待", "沒有作用中的專案")
        st = self.y(f"作品/{pid}/進度.yaml")
        if x := next((x for x in st.get("試寫", []) if x["狀態"] == "待寫"), None): return ("試寫", pid, x["編號"])
        if self.no_bible(pid) and "設定集" not in st["規劃待辦"][1:]: return ("規劃", pid, "設定集")
        if self.no_minds(pid) and "角色起點" not in st["規劃待辦"]: return ("規劃", pid, "角色起點")
        if n := self.unnoted(pid, st): return ("附加紀錄", pid, *n)
        if s_ := self.mind_due(pid, st): return ("角色", pid, s_)
        if s_ := self.read_due(pid, st): return ("逐段", pid, s_)      # 寫下一場之前先讓逐段讀者讀過：規劃師和寫手才知道讀者留住了什麼
        if k := self.split_due(pid, st): return ("拆場", pid, k)
        if ch := self.upkeep_due(pid, st): return ("設定維護", pid, ch)
        if ch := self.audit_due(pid, st): return ("對帳", pid, ch)
        if s_ := self.rule_due(st): return ("規則驗證", pid, s_)
        if ch := self.density_due(pid, st): return ("密度", pid, ch)
        if why := self.gate(pid, st, None): return ("等待", why)
        if st["規劃待辦"]: return ("規劃", pid, st["規劃待辦"][0])
        late = self.late(st)
        if late and s.get("深化", True) is False: return ("複核", pid, late)      # 暫停時還有排隊中的改動：已採用的先複核入帳，不讓帳本停在舊版
        for iid in self.open_instr(pid):
            ins = self.y(f"系統/指令/{iid}.yaml")
            if not ins["場"] and not self.p(f"作品/{pid}/審核/{iid}-設定變更.yaml").exists(): continue      # 只等試寫或新規則的，沒有東西可以驗收
            if ins["狀態"] == "執行中" and all(st["場"][x]["狀態"] in ("完成", "待寫") for x in ins["場"] if x in st["場"]) and all(st["場"][x]["狀態"] == "完成" for x in ins.get("新場", []) if x in st["場"]): return ("驗收", pid, iid)      # 拆場：拆出來的場也寫好才驗收
        ahead = 0; blocked = None
        for aid, a in st["篇"].items():
            order = [x for x in st["順序"] if st["場"][x]["篇"] == aid]
            for sid in order:
                z = st["場"][sid]["狀態"]
                if z == "完成": ahead += blocked is not None; continue
                if z == "待寫":
                    if blocked and ahead >= self.cfg["未核准篇後可先寫場數"]:
                        return self.iterate(pid, st, f"{blocked} 尚未核准，後續試寫已達 {ahead} 場上限；")
                    if why := self.gate(pid, st, sid): return self.iterate(pid, st, why + "；")
                    if late: return ("複核", pid, late)      # 寫新稿之前，舊稿的帳本要先跟上正文
                    ch = st["場"][sid]["章"]
                    if st.get("待生長"): return ("生長", pid, st["待生長"]["號"])
                    if self.before(st, sid) and ch not in st["已校準章"] and (u := self.revisit_due(pid, st)): return ("巡迴", pid, "重讀", u)      # 寫了很久沒有從頭讀過：換章時先回訪
                    if self.before(st, sid) and ch not in st["已校準章"]: return ("校準" if ch in st.get("已加深章", []) or ch == st["場"][st["順序"][0]]["章"] or not self.p(self.bp(pid)).exists() else "設定加深", pid, ch)
                return ({"待寫": "寫", "待檢": "檢", "待改": "改", "待複核": "複核", "待入帳": "入帳"}[z], pid, sid)
            q = next((i for i, x in enumerate(st.get("待查", [])) if x["場"] in order and "結果" not in x), None)
            if a["狀態"] == "寫作中" and q is not None and a.get("考據數", 0) < self.cfg["每篇考據上限"]: return ("考據", pid, q)
            if a["狀態"] == "寫作中": return self.next_deep(pid, st, first=True) or ("送審", pid, aid)
            if a["狀態"] == "待作者審閱" and not a.get("核准版"): blocked = blocked or f"{pid}-{aid}-v{a['送審版']}"
        return self.iterate(pid, st, (f"{blocked} 等作者審閱；" if blocked else ""))

    def must_read(self, pid, st, sid):
        """寫 sid 之前，作者要先看到哪一場。"""
        o = st["順序"]; g = self.layout(st)[st["場"][sid]["章"]]; k = self.y(f"作品/{pid}/作品.yaml").get("參與", "放手")
        return None if k not in ("逐章", "逐場") else o[o.index(sid) - 1] if k == "逐場" else o[o.index(g[0]) - 1] if o.index(g[0]) else None

    def gate(self, pid, st, sid):
        """作者要的參與程度。sid 是準備開寫的場；None 是規劃階段。回傳要等什麼，不必等就 None。"""
        m = self.y(f"作品/{pid}/作品.yaml"); k = m.get("參與", "放手"); todo = st["規劃待辦"]
        if sid is None:
            if k == "放手" or not todo: return None
            if todo[0] == "定位" and m.get("開案") and not m["開案"].get("作者選"): return f"開案摘要寫好了（審閱/{pid}-開案摘要.md），等你選方向：「{pid} 用方向 1」"
            wait = [d["編號"] for d in st["決策"] if d["狀態"] == "系統暫定" and d["high_cost"]]
            return f"開寫前有 {len(wait)} 項影響全書的決定等你點頭：說「確認 {wait[0]}」或直接講要改成什麼（{'、'.join(wait)}，內容在 意見與決策.md）" if wait and todo[0] == "試筆" and not m.get("先往下寫") else None
        if k not in ("逐章", "逐場") or not self.before(st, sid): return None
        o = st["順序"]; need = self.must_read(pid, st, sid)
        if need and (m.get("讀到") not in o or o.index(m["讀到"]) < o.index(need)): return f"{self.spot(st, need)}寫好了，照你的設定停下來等你看。看完說「讀到 {self.spot(st, need) if k == '逐場' else self.spot(st, need).split('章')[0] + '章'}」，或直接說意見"
        return None

    @staticmethod
    def late(st): return next((x for x in st["順序"] if st["場"][x].get("待重驗") and st["場"][x]["狀態"] == "完成"), None)

    def iterate(self, pid, st, why):
        """沒有新稿可寫時：持續迭代既有稿子。累積夠多採用、或已經收斂，就出一份新的送審版。"""
        d = self.next_deep(pid, st); big = self.cfg["累積幾項採用就出新版"]
        if not d and self.late(st): return ("複核", pid, self.late(st))
        for aid, a in st["篇"].items():
            if a.get("未送採用", 0) >= (big if d else 1) and a["送審版"] and all(st["場"][s]["狀態"] == "完成" and not st["場"][s].get("待重驗") for s in st["順序"] if st["場"][s]["篇"] == aid): return ("送審", pid, aid)
        return d or ("等待", why + "作者已暫停深化" if self.y("系統/狀態.yaml").get("深化", True) is False else why + "各鏡頭都已連續空手，稿子目前收斂；有新指示、新材料或新場景才會再開工")

    def tick(self, n):
        self.lock(); self.recover(); why = ""
        for _ in range(n):
            self.intake(); t = self.next(); f = self.p("系統/執行/失敗.json"); bad = json.loads(f.read_text()) if f.exists() else {}
            if t[0] == "等待": why = t[1]; break
            if bad.get("步") == str(t) and bad["次"] >= 3 and now().timestamp() - bad["時"] < 6 * 3600:
                why = f"「{t[0]}」連續失敗 {bad['次']} 次，六小時後再試；最近一次：{bad['因']}"; break
            try:
                with self.step("　".join(map(str, t[:1] + tuple(x[0] if isinstance(x, tuple) else str(x) for x in t[1:])))):
                    getattr(self, "do_" + {"指令": "instr", "規劃": "plan", "校準": "calib", "寫": "write", "檢": "review", "改": "revise", "複核": "recheck",
                                           "入帳": "record", "送審": "package", "驗收": "accept", "考據": "research", "巡迴": "lens", "生長": "grow", "逐段": "read", "拆場": "split", "考據規劃": "planresearch", "深化": "deep", "深化考據": "deepresearch", "漂移": "drift", "找對標": "findbench", "附加紀錄": "note", "設定維護": "upkeep", "對帳": "audit", "設定加深": "deepen", "角色": "mind", "密度": "density", "試寫": "trial", "規則驗證": "rule"}[t[0]])(*t[1:])
                if bad.get("步") == str(t): f.unlink(missing_ok=True)      # 別的步驟成功，不代表這一步好了
            except Stop as e:
                why = str(e); self.log("停止：" + why)
                if "額度" not in why and "前提" not in why: f.write_text(json.dumps({"步": str(t), "次": bad.get("次", 0) % 3 + 1 if bad.get("步") == str(t) else 1, "時": now().timestamp(), "因": why[:200]}, ensure_ascii=False))
                break
        self.render(wait=why)
        if self.dirty(): self.commit("更新狀況")
        if self.cfg["自動推送"] and "origin" in self.git("remote").split():      # 只存在這台機器上的進度，機器沒了就沒了
            r = subprocess.run(["git", "push", "-q", "origin", "HEAD"], cwd=self.root, capture_output=True, text=True, timeout=300); self.log("已推送" if not r.returncode else "推送失敗，進度只在本機：" + r.stderr.strip()[-200:])
        print("本輪結束：" + (why or "達到本輪任務數"))

    # ---------- 規劃 ----------
    def new(self, pid, idea):
        if not re.fullmatch(r"P\d{2,}", pid) or self.p("作品", pid).exists(): sys.exit(f"{pid} 已存在或編號格式不對，沒有建立")
        lang = re.findall(r"^[\s\-*]*((?:語言|人稱)\s*[：:]\s*\S.*?)\s*$", idea, re.M)
        if not any(x.startswith("語言") for x in lang): sys.exit("構想裡沒有「語言：」一行，沒有建立。先問作者敘述與對白各用什麼語言、方言與外語能不能用、用到什麼程度，寫進構想再建立。")
        self.lock(); self.recover()
        self.wy(f"作品/{pid}/作品.yaml", {"ID": pid, "類型": [], "構想原文": idea.strip()})
        self.wr(f"作者/規則/{pid}.md", f"# {pid} 專屬規則\n\n" + "".join(f"- {x}\n" for x in lang))
        self.wy(f"作品/{pid}/進度.yaml", {"規劃待辦": ["開案", "定位", "設定集", "角色起點", "篇章"], "篇": {}, "章": {}, "順序": [], "場": {}, "已校準章": [], "決策": []})
        s = self.y("系統/狀態.yaml"); s["作用專案"] = s["作用專案"] or pid; self.wy("系統/狀態.yaml", s); self.commit(f"建立 {pid}")

    @staticmethod
    def decide(st, ds):
        top = max([int(x["編號"][1:]) for x in st["決策"]] or [0])      # 先算好再加，編號才不會跳號或重複
        st["決策"].extend([{"編號": f"D{top+i:02d}", "狀態": "系統暫定", **d} for i, d in enumerate(ds, 1)])

    def do_plan(self, pid, what):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); meta = self.y(P + "作品.yaml")
        base = [("作者的構想", meta["構想原文"]), ("作者規則", self.rules(pid)), ("可參考的偏好", self.prefs(pid)), self.bible(pid, st, full=True)]; todo = st["規劃待辦"]
        cur = self.rd(P + "設定.yaml"); k = meta.get("開案")
        if k and what in ("定位", "設定集", "篇章"): d = k["directions"][k["pick"] - 1]; base = base + [("採用的方向", f"{d['name']}\n前提：{d['premise']}\n時空：{d['setting']}\n人物：{d['people']}\n開頭：{d['opening']}")]
        if what in ("開案", "定位"): base = base + [("其他作品已經用過的（人物的職業、性情組合、習慣、祕密、常看錯的事、面對難處的方式、帶動劇情的手法都要避開，換個名字或換個東西也算重複）", self.elsewhere(pid))]
        dec = lambda ds: self.decide(st, ds)
        if what == "開案":
            v, _ = self.call("規劃師", base + [("這次要交的", "開案摘要。given：構想裡作者已經講定的事，逐條，不要加料。suggested：作者沒講、你建議怎麼定的事（主角人數、篇幅、時間長短、敘述角度、幽默或緊張的來源、世界的規則），各附理由。free：留給寫作過程自由發展的事。ask：答案會讓整本書不一樣、而從構想猜不出來的問題，最多三題，default 寫作者沒回答時你會怎麼做；猜得出來就不要問。directions：二到三個差異明顯的初始方向，都要符合作者的構想；opening 用三到五句寫開頭實際發生的事，differs 寫和其他方向差在哪一個根本的選擇。pick 填你最推薦的是第幾個，從 1 起算。avoid：和其他作品可能撞在一起、這次要避開的寫法，沒有就空。")], SCHEMA["開案"], what)
            v["pick"] = min(max(1, v["pick"]), len(v["directions"])); meta["開案"] = v; self.wy(P + "作品.yaml", meta); self.brief_page(pid, v)
        elif what == "角色起點": self.do_origin(pid, st, base, cur)
        elif what == "定位":
            v, _ = self.call("規劃師", base + [("這次要交的", "書名、類型（genre：一句話寫明題材、讀者群與語言，供尋找同類作品，不得透露本作情節或人名）、前提、時空（setting：年代、地方與每一場都用得到的幾條規則，六百字以內；細節接下來會寫進設定集，這裡不要先寫）、三種敘述聲音（voices：第一種是你最推薦的完整組合；第二、第三種各只改其中一項，例如只改敘述的距離、只改好笑的來源、只改句子長短，其餘逐字照第一種，name 寫明改了哪一項，作者才比得出差別）、主要人物、雙向關係、高影響決策。主要人物的 traits 從種類裡挑，每人二到四樣，各人挑的不一樣；同一種最多一半的人有。想不到就少寫，不要湊。want 沒有特別想要什麼就留空。")], SCHEMA["定位"], what)
            bad = same_mold(v["characters"]) + self.alike(v["characters"], [], what); v = self.vary(v, bad, base + [("已定的內容", dump(v)), ("人物太像同一個模子", "\n".join("- " + x for x in bad)), ("這次要交的", "整份重交。上面點到的人照指的方向改，改到換掉名字也認得出是誰；沒點到的人與其他內容照抄，跟著受影響的關係一起改。特徵勉強的拿掉，不要為了補數量另外編，也不要改完又跟別人一樣。")], "定位", what)
            meta.setdefault("對標類型", v.pop("genre")); self.wy(P + "作品.yaml", meta); dec(v.pop("decisions")); self.wy(P + "設定.yaml", v)
        elif what == "篇章":
            v, _ = self.call("規劃師", base + [("已定設定", cur), ("這次要交的", "全書篇與章的配置，以及人物弧線。每一篇、每一章都要有名字，title 只寫名字，不寫「第幾篇」「第幾章」。篇幅與篇章數先照作者構想估。構想裡的篇幅是估計，不是限制：故事要說得完整，每一章要讓第一次讀的人跟得上，照構想的數字裝不下就多排幾章，不要為了湊數把事情擠在一起或拿掉。弧線只寫真的會變的人，沒有變的人不寫；變的方向各不相同，有人變好、有人變得更糟或更固執、有人只是跟某個人的關係變了，不要每個人都是「從不肯講變成肯講」。各章起頭、走法、收法也不要一樣：有的出事，有的順利做完，有的只是待著，有的從別人的事情被捲進去。")], SCHEMA["篇章"], what)
            c = self.y(P + "設定.yaml")["characters"]; bad = same_arcs(v["arcs"], c) + self.alike(c, v["arcs"], what); v = self.vary(v, bad, base + [("已定設定", cur), ("已定的內容", dump(v)), ("人物太像同一個模子", "\n".join("- " + x for x in bad)), ("這次要交的", "整份重交。只改上面點到的弧線，以及跟著要改的那幾章，其餘照抄。人物設定已經定了，這裡不改人物；可以讓某個人沒有弧線。")], "篇章", what)
            for a in v["parts"]:      # 名字裡不帶「第一章」，編號由程式加
                a["title"] = bare(a["title"], "篇"); [x.update(title=bare(x["title"], "章")) for x in a["chapters"]]
            self.wy(P + "規劃/全書.yaml", v); n = 0
            for i, a in enumerate(v["parts"], 1):
                st["篇"][f"A{i:02d}"] = {"名": a["title"], "狀態": "寫作中", "送審版": 0}
                for c in a["chapters"]: n += 1; st["章"][f"C{n:02d}"] = {"名": c["title"], "篇": f"A{i:02d}"}
            todo.extend(f"場景:{a}" for a in st["篇"]); todo += ["覆蓋檢查", "試筆", "聲音對齊"]
        elif what.startswith("場景:"):
            aid = what[3:]; ch = {k: c["名"] for k, c in st["章"].items() if c["篇"] == aid}
            done = "\n\n".join(f"{s}\n{self.card_text(pid, s)}" for s in st["順序"])
            v, _ = self.call("規劃師", base + [("已定設定", cur), ("全書規劃", self.rd(P + "規劃/全書.yaml")), ("前面各篇的場景卡", done), self.density_block(pid, st), self.reader_block(pid, st), ("這次要交的",
                f"第 {aid} 篇〈{st['篇'][aid]['名']}〉每一章的場景卡，依閱讀順序。chapter 欄只能填：{'、'.join(f'{k}（{n}）' for k, n in ch.items())} 的編號。"
                "length 用阿拉伯數字寫這一場的字數，例如 2000-2500，不加逗號。一場只放第一次讀的人一次吃得下的份量：新登場的人、新名詞和要記住的事一多，就分成兩場；場數和篇幅是結果，不必照構想或全書規劃裡的數字，不要為了湊數把事情擠進同一場或拿掉。happens 用三到六句寫實際發生的事，相鄰幾場的起因、走法和收法不要一樣，不必每一場都有人出錯、誤會或瞞著什麼；wants 只寫對這一場有影響的人，其他在場的人不用寫；must_not_reveal 沒有就空；end_state 寫可觀察的狀態；present 只填人名；depends_on 只填真的要對得上的前面場景：已有編號的用 S001 這種編號，這一批裡的用「章編號-該章第幾場」，例如 C01-02；沒有就空。")], SCHEMA["場景"], what)
            dec(v["decisions"])
            for c in v["scenes"]:
                c["chapter"] = re.search(r"C\d+", c["chapter"]).group(); self.add_scene(pid, st, c)
        elif what == "覆蓋檢查":
            for n in range(3):
                self.fix_refs(pid, st); bad = self.coverage(pid, st)
                if not bad: break
                if n == 2: raise Stop("全書規劃有缺漏，自動修補兩次仍未通過，未進入正文：" + "；".join(bad))
                v, _ = self.call("規劃師", base + [("已定設定", cur), ("全部場景卡", "\n\n".join(f"{s}\n{self.card_text(pid, s)}" for s in st["順序"])), ("缺漏", "\n".join(bad)),
                    ("這次要交的", "只補上列缺漏，不改其他內容。present 用頓號分隔。")], SCHEMA["校準"], f"補缺漏{n+1}")
                for u in v["updates"]:
                    if u["scene"] in st["場"]: self.patch_card(pid, u["scene"], u["field"], u["value"], "覆蓋檢查")
        elif what == "試筆":
            self.audition(pid, st)
        elif what == "聲音對齊":
            rest = [s for s in st["順序"] if st["場"][s]["狀態"] == "待寫" or s == st["順序"][0]]
            v, _ = self.call("規劃師", base + [("人物", self.cast(pid)), ("採用的敘述聲音", self.rd(P + "聲音.md")), ("場景卡", "\n\n".join(f"{s}\n{self.card_text(pid, s)}" for s in rest)),
                ("這次要交的", "敘述聲音剛選定。找出和它不相容的場景卡欄位並更新，通常是 pov、must_not_reveal 與敘述者不可能知道的內容；若敘述者不在場，寫明消息從誰而來。事件本身不改。沒有不相容就交空清單。")], SCHEMA["校準"], what)
            for u in v["updates"]:
                if u["scene"] in rest: self.patch_card(pid, u["scene"], u["field"], u["value"], "聲音對齊：" + u["reason"])
        elif what == "設定集": self.make_bible(pid, st, base, cur, dec)
        elif what == "風格對齊":
            rest = [s for s in st["順序"] if st["場"][s]["狀態"] == "待寫"]; done = "\n".join(f"{s}：{self.y(P + f'帳本/{s}.yaml').get('summary', '')}" for s in st["順序"] if s not in rest and st["場"][s]["版"])
            v, _ = self.call("規劃師", base + [("人物", self.cast(pid)), ("全書規劃", self.rd(P + "規劃/全書.yaml")), ("已寫出的情節", done), *self.extra("規劃師", pid, st), ("還沒寫的場景卡", "\n\n".join(f"{s}\n{self.card_text(pid, s)}" for s in rest)),
                ("這次要交的", "本作剛套用新的風格要求（見系統提示末尾）。逐場檢查還沒寫的場景卡，只更新與風格要求不合、或藉既有事件就能做到卻還沒安排的欄位，每處改動都要小。作者構想、篇章結構、已寫的場景與主要事件不改。present 用頓號分隔。沒有需要改的就交空清單。")], SCHEMA["校準"], what)
            for u in v["updates"]:
                if u["scene"] in rest: self.patch_card(pid, u["scene"], u["field"], u["value"], "風格對齊：" + u["reason"])
        if todo and todo[0] == what: todo.pop(0)
        self.wy(P + "進度.yaml", st)

    def elsewhere(self, pid):
        o = []
        for d in sorted(self.p("作品").glob("P*")):
            se = self.y("作品", d.name, "設定.yaml")
            if d.name != pid and se.get("characters"): o.append(f"《{se.get('title', d.name)}》{se.get('premise', '')[:160]}\n" + "\n".join(brief(c) for c in se["characters"]))
        return "\n".join(o)

    def brief_page(self, pid, v):
        b = lambda xs: "\n".join("- " + x for x in xs) or "無"
        self.wr(f"作者/審閱/{pid}-開案摘要.md", f"# {pid} 開案摘要\n\n## 你已經決定的\n\n{b(v['given'])}\n\n## 系統建議這樣定\n\n" + b(f"{x['item']}：{x['choice']}（{x['why']}）" for x in v["suggested"]) + f"\n\n## 邊寫邊發展的\n\n{b(v['free'])}\n\n## 想先問你的\n\n"
                + b(f"{x['question']}（{x['why']}）你沒說的話：{x['default']}" for x in v["ask"]) + "\n\n## 可以走的方向\n\n" + "\n\n".join(f"### 方向 {i}　{d['name']}{'　← 系統會用這個' if i == v['pick'] else ''}\n\n{d['premise']}\n\n- 時空：{d['setting']}\n- 人物：{d['people']}\n- 開頭：{d['opening']}\n- 差在哪裡：{d['differs']}" for i, d in enumerate(v["directions"], 1))
                + f"\n\n推薦理由：{v['pick_why']}\n\n要換方向，說「{pid} 用方向 2」；要改其他的直接講。" + ("\n\n## 這次刻意避開的\n\n" + b(v["avoid"]) if v["avoid"] else "") + "\n")

    def add_scene(self, pid, st, c, after=None):
        sid = f"S{max([int(x[1:]) for x in [*st['場'], *st.get('已移除', {})]] or [0]) + 1:03d}"
        i = len(st["順序"]) if after is None else st["順序"].index(after) + 1
        st["順序"].insert(i, sid); st["場"][sid] = {"篇": st["章"][c["chapter"]]["篇"], "章": c["chapter"], "狀態": "待寫", "版": 0, "末版": 0, "改輪": 0, "目標": []}
        self.wy(f"作品/{pid}/規劃/場景/{sid}.yaml", {"id": sid, **c}); return sid

    def fix_refs(self, pid, st):
        """把「C01-02」這種批內代號換成正式編號。"""
        by = collections.defaultdict(list)
        for s in st["順序"]: by[st["場"][s]["章"]].append(s)
        for s in st["順序"]:
            c = self.card(pid, s); new = []
            for d in c.get("depends_on", []):
                m = re.search(r"(C\d+)-(\d+)", d); o = by.get(m[1], []) if m else []
                new.append(o[int(m[2]) - 1] if m and 0 < int(m[2]) <= len(o) else (re.search(r"S\d{3}", d) or [d])[0])
            if new != c.get("depends_on"): c["depends_on"] = new; self.wy(f"作品/{pid}/規劃/場景/{s}.yaml", c)

    def coverage(self, pid, st):
        names = [c["name"] for c in self.y(f"作品/{pid}/設定.yaml")["characters"]]; bad = []
        for k in st["章"]:
            if not any(s["章"] == k for s in st["場"].values()): bad.append(f"{k} 沒有場景")
        for s in st["順序"]:
            c = self.card(pid, s)
            bad += [f"{s} 缺 {f}" for f in ("when", "where", "present", "pov", "happens", "end_state") if not c.get(f)]
            if c.get("pov") and not any(n in c["pov"] or c["pov"] in n for n in names) and "全知" not in c["pov"]: bad.append(f"{s} 視角人物不在設定中：{c['pov']}")
            bad += [f"{s} 依賴不存在或在後面的 {d}" for d in c.get("depends_on", []) if d not in self.before(st, s)]
        return bad

    def audition(self, pid, st):
        """第一場用三種聲音各寫一次，先暫選一種並公開三份，讓作者最早就能否決聲音。"""
        sid = st["順序"][0]; vs = self.y(f"作品/{pid}/設定.yaml")["voices"][:3]
        vt = [f"{v['name']}\n視角：{v['pov']}\n距離：{v['distance']}\n做法：{v['how']}" for v in vs]
        with ThreadPoolExecutor(3) as ex:
            res = list(ex.map(lambda i: self.call("寫手", self.pack("寫手", pid, st, sid, voice=vt[i]), None, f"試筆{i+1}")[0], range(len(vt))))
        txt = [self.tagged(r, "正文") for r in res]; win = 0; notes = []
        for ch in range(1, len(txt)):
            w, why, _ = self.duel(pid, st, sid, txt[win], txt[ch], "")
            notes.append(f"試筆{win+1} 對 試筆{ch+1}：{ {'新': f'試筆{ch+1}', '舊': f'試筆{win+1}', '平手': '平手，留前者'}[w] }。{why}")
            if w == "新": win = ch
        for i, t in enumerate(txt): self.wr(f"作者/審閱/{pid}-試筆/{i+1}-{vs[i]['name'].replace('/', '／')}.md", t + "\n")
        self.wr(f"作者/審閱/{pid}-試筆/說明.md", f"系統暫用試筆 {win+1}。要換就在收件匣寫「{pid} 改用試筆 N」，或直接說想要什麼聲音。\n\n" + "\n".join(notes) + "\n")
        self.wr(f"作品/{pid}/聲音.md", vt[win] + "\n\n（第一場的正文是目前的聲音樣本。）\n")
        self.save_version(pid, st, sid, txt[win], self.tagged(res[win], "旁註"), "待檢", why="試筆"); self.ask(st, sid, res[win])

    def do_calib(self, pid, ch):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); todo = [s for s in st["順序"] if st["場"][s]["章"] == ch and st["場"][s]["狀態"] == "待寫"]
        first = todo[0]; done = "\n".join(f"{s}：{self.y(P + f'帳本/{s}.yaml').get('summary', '')}" for s in self.before(st, first))
        everyone = [c["name"] for c in self.y(P + "設定.yaml")["characters"]]; room = 0 if ch in st.get("校準加過", []) else self.cfg["一次加場上限"]      # 一章只在第一次校準時加場：讀者再嫌重只能在現有的場之間調，否則每校準一次就多幾場
        for n in range(2):      # 疏密第一次沒有調到位，再調一次
            load, off = self.plan_load(pid, st, todo)
            if n and not off: break
            v, _ = self.call("規劃師", [("作者規則", self.rules(pid)), self.bible(pid, st, full=True), ("人物", self.cast(pid)), self.arcs(pid, st), self.minds(pid, st, first, cap=8000), self.density_block(pid, st), self.reader_block(pid, st), ("已寫出的情節", done), ("帳本", self.facts(pid, st, first, everyone)), *self.extra("規劃師", pid, st),
                ("即將開寫的場景卡", "\n\n".join(f"{s}\n{self.card_text(pid, s)}" for s in todo)), ("每張卡片裝了多少事", load),
                ("這次要交的", "比對實際寫出的內容、設定集與即將開寫的場景卡。只有在卡片和已寫內容或設定集牴觸、或已寫內容讓某個安排不再合理時才更新，地點與移動時間、人物弧線走到哪裡、每個人知道什麼與相信什麼（角色檔）也要對得上；不需要改就交空清單。present 用頓號分隔。\n「每張卡片裝了多少事」標「超出」的場要把事情分開，不是刪掉。重寫 happens：留下對這一場最重要的幾件，件數照作者要的，空出來的篇幅寫反應、閒聊和手上正在做的事。其餘的事，這一章後面的場裝得下就移過去；裝不下就排成新的場景卡放進 new_scenes，after 填接在這一章哪一場後面，chapter 填這一章的編號，每一場照同樣的步調。篇幅和場數是結果，不是限制：故事要收得住的事（結局、每個主要人物弧線的最後一步、前面埋下而讀者在等的）一件都不能少，也不可以把一場改成停在半路。只有你判斷拿掉以後故事更好的事才不排，列進 later，一件一句，說明為什麼不需要。標「不足」的，先把 length 縮短到裝得下這些事就好，仍不夠再加進從既有的人物、線與設定長出來的事，不要另開新的大事件，也不要為了件數把一件事拆成幾件。")], SCHEMA["章前校準"], ch, sample=n)
            for u in v["updates"]:
                if u["scene"] in todo: self.patch_card(pid, u["scene"], u["field"], u["value"], u["reason"])
            later = [x.strip() for x in v["later"] if x.strip()] if "　超出" in load else []; new = []
            for c in ([c for c in v.get("new_scenes", []) if c["happens"].strip()][:room] if "　超出" in load else []):      # 裝不下的排成新場：接在指定的那一場後面，同一處的照列出的順序
                here = [s for s in st["順序"] if st["場"][s]["章"] == ch]; a = c.pop("after", "").strip(); a = a if a in here else here[-1]
                while new and st["順序"][st["順序"].index(a) + 1:][:1] and st["順序"][st["順序"].index(a) + 1] in new: a = st["順序"][st["順序"].index(a) + 1]
                new.append(self.add_scene(pid, st, {**c, "chapter": ch}, after=a))
            if new: room -= len(new); todo += new; st.setdefault("校準加過", []).append(ch); self.decide(st, [{"claim": f"照你要的步調，{pid} {ch} 原本排的事裝不完，多排了 {len(new)} 場：" + "、".join(f"〈{self.card(pid, s)['title']}〉" for s in new), "why": "步調放慢以後，同樣的事要分到更多場；篇幅會變長，劇情不刪", "alternative": "不加場：說一聲，改成把這些事壓回原來的場，那幾場會比你要的滿", "high_cost": False}])
            if later: self.decide(st, [{"claim": f"照你要的步調，{pid} {ch} 有 {len(later)} 件原本安排的事規劃時判斷可以不要，先不寫", "內容": later, "why": "拿掉以後這一章比較順；不是因為篇幅放不下", "alternative": "想看是哪幾件、想留哪一件，直接說，會多加一場", "high_cost": False}])
            if not load: break
        st["已校準章"].append(ch); self.wy(P + "進度.yaml", st)

    def patch_card(self, pid, sid, field, value, reason, moving=False):
        if field == "chapter" and not moving: return      # 編號不能從這裡改
        c = self.card(pid, sid); c.setdefault("修訂", []).append({"時間": stamp(), "欄": field, "原": c.get(field), "因": reason})
        c[field] = [x for x in re.split(r"[、，,]\s*", value) if x] if isinstance(c.get(field), list) else value
        self.wy(f"作品/{pid}/規劃/場景/{sid}.yaml", c)

    # ---------- 場景流程 ----------
    @staticmethod
    def tagged(s, tag):
        m = re.search(f"<{tag}>(.*?)</{tag}>", s, re.S)
        if not m and tag == "正文": raise Stop("寫作輸出缺少正文標籤，原始回應已保留")
        return m.group(1).strip() if m else ""

    def save_version(self, pid, st, sid, text, note, state, adopt=True, why=""):
        text = re.sub(r"(?:[ \t]*\n)+", "\n\n", text.strip())      # 段落之間一律空一行：各個角色交回來的寫法不一，接成一份時會前後不一致
        sc = st["場"][sid]; sc["末版"] += 1; v = sc["末版"]; sc.setdefault("版史", []).append({"版": v, "時": stamp(), "因": why or "改稿", "採用": bool(adopt)})
        self.wr(f"作品/{pid}/正文/{sid}/v{v}.md", text + "\n"); self.wr(f"作品/{pid}/正文/{sid}/v{v}.旁註.md", note + "\n")
        if adopt: sc["版"] = v
        if state == "待檢": sc.update(基準版=v, 未驗漂移=0)      # 全新的稿子，不再和更早的稿子比
        sc["狀態"] = state; return v

    def broke(self, sc, new): return [x for x in sc.get("作者句", []) if self.norm(x) not in self.norm(new)]      # 作者親手寫的句子，除非作者要求，不得被改掉

    def ask(self, st, sid, r):
        """把寫手列出的待查問題排進考據佇列。"""
        for q in [re.sub(r"^[-・\d.、\s]+", "", x).strip() for x in self.tagged(r, "待查").splitlines()][:2]:
            if len(q) > 6 and "無" != q[0]: st.setdefault("待查", []).append({"場": sid, "問題": q})

    def lookup(self, pid, q, tag, aspect=""):
        """同一個問題只查一次：以問題本身的雜湊找卡，與提示、模型、來源簿無關。提到本作人名或書名的問題不送出去。"""
        key = "K" + sha(self.norm(q)); f = f"共用/考據/{key}.yaml"; old = self.y(f)
        if old and (old["verdict"] != "查無" or old.get("次", 1) >= 2): return old, key      # 查無的，下次有人再問時重查一次
        n = (old or {}).get("次", 0)
        se = self.y(f"作品/{pid}/設定.yaml"); own = [n for c in se.get("characters", []) for n in (c["name"], c["name"][1:]) if len(n) >= 2] + [se.get("title", "")]
        if any(n and n in q for n in own): v = {"verdict": "查無", "answer": "問題含有本作的人名或書名，沒有送出查詢", "valid_for": "", "sources": [], "method": "", "fails_when": ""}
        else: v, _ = self.call("研究員", [("來源簿", self.rd("共用/考據/來源簿.md")), ("問題", q)], SCHEMA["考據"], tag, sample=n, tools="WebSearch,WebFetch")
        self.wy(f, {"問題": q, "面向": aspect, "查閱日": stamp()[:10], "次": n + 1, **v}); return v, key

    def do_research(self, pid, n):
        """研究員只拿到問題本身：看不到書名、人物與正文，也沒有寫檔權限。"""
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); q = st["待查"][n]; aid = st["場"][q["場"]]["篇"]
        v, key = self.lookup(pid, q["問題"], f"考據{n+1}"); q.update(結果=v["verdict"], 卡=key); sc = st["場"][q["場"]]
        st["篇"][aid]["考據數"] = st["篇"][aid].get("考據數", 0) + 1
        if v["verdict"] in ("不支持", "部分") and v["sources"]:
            sc.update(狀態="待改", 改輪=0, 目標=[f"（考據）查證問題：{q['問題']}｜結果：{v['answer']}。正文若與此不符，用最小的改動修正；若沒有牴觸就不改。"])
        self.wy(P + "進度.yaml", st)

    def fresh(self, build, key_of):
        """提交前用當下的檔案重組一次輸入；和送出時不同，就不採用這份結果。"""
        if sha(str(build())) != key_of: raise Stop("執行期間前提被改動，這份結果不採用，下一輪以新前提重做")

    def do_write(self, pid, sid):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); hint = st.get("寫前提醒", {}).pop(sid, None)
        if hint: c = self.card(pid, sid); c.setdefault("編輯提醒", []).extend(hint); self.wy(P + f"規劃/場景/{sid}.yaml", c)
        build = lambda: self.pack("寫手", pid, st, sid); b = build(); k = sha(str(b))
        r, _ = self.call("寫手", b, None, sid); self.fresh(build, k)
        self.save_version(pid, st, sid, self.tagged(r, "正文"), self.tagged(r, "旁註"), "待檢", why="初稿"); self.ask(st, sid, r); self.wy(P + "進度.yaml", st)

    @staticmethod
    def norm(s): return re.sub(r"[\s「」『』“”‘’\"'.…，。、！？：；—–\-（）()＊*,!?:;~～〜·・•《》〈〉]", "", s)

    def verify_quotes(self, issues, text, basis_text=None):
        """引用必須真的存在。找不到原句的指控直接剔除並計數。"""
        ok, bad = [], []; nt = self.norm(text); nb = self.norm(basis_text or "")
        for i in issues:
            q = self.norm(i["quote"]); good = len(q) >= 3 and q in nt
            if good and basis_text is not None:
                parts = [self.norm(x) for x in re.split(r"…+|\.{3,}|\n|；|」「", i["basis"])]
                good = any(len(x) >= 4 and x in nb for x in parts)
            (ok if good else bad).append(i)
        return ok, bad

    def check(self, pid, st, sid, text):
        b = self.pack("查核員", pid, st, sid, text=text); v, _ = self.call("查核員", b, SCHEMA["查核"], sid); st["場"][sid]["對照"] = self.seen_key(pid, st, sid)
        return self.verify_quotes(v["issues"], text, "\n".join(x[1] for x in b))

    def do_review(self, pid, sid):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); sc = st["場"][sid]; text = self.text(pid, st, sid)
        with ThreadPoolExecutor(2) as ex:
            f1 = ex.submit(self.check, pid, st, sid, text)
            f2 = ex.submit(self.call, "冷讀者", self.pack("冷讀者", pid, st, sid, text=text), SCHEMA["冷讀"], sid)
            (ok, bad), (cr, _) = f1.result(), f2.result()
        cok, cbad = self.verify_quotes(cr["issues"], text); keep = [k for k in cr["keep"] if self.norm(k) in self.norm(text)]
        self.wy(P + f"審核/{sid}-v{sc['版']}.yaml", {"查核": ok, "冷讀": {**cr, "issues": cok, "keep": keep}, "引文不實而剔除": bad + cbad})
        must = [f"（{i['kind']}）「{i['quote']}」：{i['note']}｜依據：{i['basis']}" for i in ok if i["severity"] == "必改" and not i["maybe_intentional"]]
        must += [f"（閱讀）「{i['quote']}」：{i['effect']}｜方向：{i['direction']}" for i in cok if i["severity"] == "必改"]
        sc.update(保留=keep)
        if must: sc.update(狀態="待改", 目標=must, 改輪=0)
        else: sc["狀態"] = "待入帳"
        self.wy(P + "進度.yaml", st)

    def duel(self, pid, st, sid, old, new, goals):
        """匿名、交換順序各比一次。兩次都不選舊稿、至少一次選新稿，才算新稿勝。"""
        with ThreadPoolExecutor(2) as ex:
            a = ex.submit(self.call, "評比者", self.pack("評比者", pid, st, sid, a=old, b=new, goals=goals), SCHEMA["評比"], sid + "正序")
            b = ex.submit(self.call, "評比者", self.pack("評比者", pid, st, sid, a=new, b=old, goals=goals), SCHEMA["評比"], sid + "反序")
            a, b = a.result()[0], b.result()[0]
        votes = [{"甲": "舊", "乙": "新"}.get(a["better"], "平手"), {"甲": "新", "乙": "舊"}.get(b["better"], "平手")]
        d = {"票": votes, "新稿已解決": [a["solved_b"], b["solved_a"]], "舊稿已解決": [a["solved_a"], b["solved_b"]], "理由": [a["reason"], b["reason"]],
                          "新稿缺陷": a["flaws_b"] + b["flaws_a"], "舊稿缺陷": a["flaws_a"] + b["flaws_b"]}
        w = "新" if "新" in votes and "舊" not in votes else "舊" if "舊" in votes and "新" not in votes else "平手"
        return w, a["reason"], d

    def do_revise(self, pid, sid):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); sc = st["場"][sid]; old = self.text(pid, st, sid); goals = "\n".join(f"{i}. {g}" for i, g in enumerate(sc["目標"], 1))
        keep = "\n".join(f"- {x}" for x in sc.get("保留", []) + sc.get("作者句", [])); build = lambda: self.pack("改稿者", pid, st, sid, text=old, goals=goals, keep=keep); b = build(); k = sha(str(b))
        r, _ = self.call("改稿者", b, None, f"{sid} 第{sc['改輪']+1}次", sample=sc["改輪"]); self.fresh(build, k); new = self.tagged(r, "正文")
        if self.norm(new) == self.norm(old): return self.unchanged(pid, st, sid, self.tagged(r, "回應"))
        w, why, d = self.duel(pid, st, sid, old, new, goals); solved = all(x in ("已解決", "不適用") for x in d["新稿已解決"])
        lost = [x for x in sc.get("保留", []) if self.norm(x) not in self.norm(new)]
        by_author = bool(sc.get("指令")); take = (w == "新" or (solved and (w == "平手" or by_author))) and (by_author or not self.broke(sc, new))
        v = self.save_version(pid, st, sid, new, self.tagged(r, "回應"), "待複核", adopt=take, why="、".join(dict.fromkeys(re.findall(r"I\d{4}", " ".join(sc["目標"])))) or "照檢查結果修正"); sc.pop("參考版", None) if take else None
        if take and (a := st["篇"][sc["篇"]])["狀態"] != "寫作中": a["未送採用"] = a.get("未送採用", 0) + 1      # 別篇的改動連帶改到已送審的稿子，要再送一次
        if take: sc.update(基準版=v, 未驗漂移=0)              # 作者要求與必改修正不能被之後的漂移檢查撤掉
        self.wy(P + f"審核/{sid}-比較-v{v}.yaml", {"採用": take, "結果": w, **d, "未保住的句子": lost, "目標": sc["目標"]}); sc["改輪"] += 1
        if not take and sc["改輪"] < self.cfg["同一問題改稿輪數"]: sc["狀態"] = "待改"
        elif not take: sc.setdefault("殘留", []).extend(sc["目標"]); sc["目標"] = []; sc["狀態"] = "待入帳"
        self.wy(P + "進度.yaml", st)

    def unchanged(self, pid, st, sid, note):
        """改稿者認為不必改而原樣交回：不存新版、不評比。作者的要求交給驗收員判斷；其餘照沒改成處理。"""
        P = f"作品/{pid}/"; sc = st["場"][sid]; sc["改輪"] += 1; self.wy(P + f"審核/{sid}-未改-v{sc['版']}-{sc['改輪']}.yaml", {"目標": sc["目標"], "回應": note})
        if sc.get("指令"):
            if self.y(P + f"帳本/{sid}.yaml").get("依據版本") == sc["版"]: sc.update(狀態="完成", 目標=[], 改輪=0); sc.pop("需漣漪", None)
            else: sc["狀態"] = "待複核"
        elif sc["改輪"] >= self.cfg["同一問題改稿輪數"]: sc.setdefault("殘留", []).extend(sc["目標"]); sc["目標"] = []; sc["狀態"] = "待入帳"
        self.wy(P + "進度.yaml", st)

    def do_recheck(self, pid, sid):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); sc = st["場"][sid]; sc.pop("待重驗", None); text = self.text(pid, st, sid); ok, bad = self.check(pid, st, sid, text)
        sc["殘留"] = [r for r in sc.get("殘留", []) if not (m := re.match(r"（[^）]*）「(.+?)」：", r)) or self.norm(m[1]) in self.norm(text)]      # 指的那一句已經不在，就不再掛著
        self.wy(P + f"審核/{sid}-v{sc['版']}-複核.yaml", {"查核": ok, "引文不實而剔除": bad})
        must = [f"（{i['kind']}）「{i['quote']}」：{i['note']}｜依據：{i['basis']}" for i in ok if i["severity"] == "必改" and not i["maybe_intentional"]]
        if must and not sc.get("作者親改") and sc["改輪"] < self.cfg["同一問題改稿輪數"]: sc.update(狀態="待改", 目標=must)
        else:
            if must: sc.setdefault("殘留", []).extend(must)
            sc.update(狀態="待入帳", 目標=[])
        self.wy(P + "進度.yaml", st)

    def do_record(self, pid, sid):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); sc = st["場"][sid]; text = self.text(pid, st, sid); old = self.y(P + f"帳本/{sid}.yaml")
        t = self.norm(text); v, n = self.quoted("記錄員", [("主要人物名單", "、".join(c["name"] for c in self.y(P + "設定.yaml")["characters"])), ("正文", text)], SCHEMA["記錄"], sid, lambda v: v["entries"], lambda x: len(self.norm(x["quote"])) >= 3 and self.norm(x["quote"]) in t)
        sc["漏記"] = n if n > max(2, len(v["entries"]) * 0.2) else 0; ok, bad = self.verify_quotes(v["entries"], text); self.wy(P + f"帳本/{sid}.yaml", {"依據版本": sc["版"], "summary": v["summary"], "end_state": v["end_state"], "entries": ok, "剔除": bad})
        sc.update(狀態="完成", 目標=[], 改輪=0, 可讀版=sc["版"]); sc.pop("作者親改", None); st.get("對帳", {}).pop(sc["章"], None)
        if old and sc.pop("需漣漪", None):   # 作者要求或親改造成的舊場改寫；迭代造成的改動由「重讀」鏡頭一次檢查全書
            # 舊場重寫：後面已完成、人物有交集的場景要重新查核
            who = set(self.card(pid, sid)["present"])
            for s in st["順序"][st["順序"].index(sid) + 1:]:
                if st["場"][s]["狀態"] == "完成" and who & set(self.card(pid, s)["present"]): st["場"][s]["狀態"] = "待複核"
        self.wy(P + "進度.yaml", st)

    # ---------- 篇 ----------
    def reopen(self, st, sid):
        a = st["篇"][st["場"][sid]["篇"]]
        a["狀態"] = "寫作中"

    def part_text(self, pid, st, aid, ver="版"):
        out, ch = [], None
        for s in st["順序"]:
            sc = st["場"][s]
            if sc["篇"] != aid: continue
            if sc["章"] != ch: ch = sc["章"]; out.append(f"## {st['章'][ch]['名']}")
            elif not self.joined(pid, st, s): out.append("＊")
            out.append(self.text(pid, st, s, sc.get(ver)))
        return "\n\n".join(out)

    def do_package(self, pid, aid):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); a = st["篇"][aid]; txt = f"# {a['名']}\n\n{self.part_text(pid, st, aid)}\n"; ids = [s for s in st["順序"] if st["場"][s]["篇"] == aid]
        if a["送審版"] and self.y(P + f"送審/{aid}-v{a['送審版']}.yaml").get("雜湊") == sha(txt):      # 改了又改回來、或退修後一項都沒採用：內容和上次送的一樣，不另出一版
            a.update(狀態="待作者審閱" if a["狀態"] == "寫作中" else a["狀態"], 未送採用=0); self.wy(P + "進度.yaml", st); return self.log(f"{aid} 的內容和 v{a['送審版']} 相同，不另出新版")
        a["送審版"] += 1; v = a["送審版"]; D = f"作者/審閱/{pid}-{aid}-v{v}/"
        self.wr(D + "正文.md", txt); vers = {s: st["場"][s]["版"] for s in ids}
        self.wy(P + f"送審/{aid}-v{v}.yaml", {"雜湊": sha(txt), "場景版本": vers, "時間": stamp()})
        prev = self.y(P + f"送審/{aid}-v{v-1}.yaml").get("場景版本", {}) if v > 1 else {}
        if prev:
            import difflib; o = []
            for s in ids:
                if prev.get(s) == vers[s]: continue
                A = re.split(r"(?<=[。！？」])", self.text(pid, st, s, prev[s])) if s in prev else []; Bt = re.split(r"(?<=[。！？」])", self.text(pid, st, s))
                o.append(f"## {s} {self.card(pid, s)['title']}\n"); sm = difflib.SequenceMatcher(None, A, Bt, autojunk=False)
                for t, i1, i2, j1, j2 in sm.get_opcodes():
                    if t != "equal": o.append("- 原：" + ("".join(A[i1:i2]).strip().replace("\n", " ") or "（無）") + "\n- 新：" + ("".join(Bt[j1:j2]).strip().replace("\n", " ") or "（刪除）") + "\n")
            self.wr(D + "差異.md", f"# 與 v{v-1} 的差異\n\n" + ("\n".join(o) or "沒有文字變動"))
        dec = [d for d in st["決策"] if d["狀態"] == "系統暫定" and d["high_cost"]]; res = [(s, r) for s in ids for r in st["場"][s].get("殘留", [])]
        for s in ids:
            n = self.size(self.text(pid, st, s))
            if n > self.limit(pid, s): res.append((s, f"約 {n} 字，超過你預定的{self.card(pid, s)['length']}。" + ("試過刪減，但比較時原稿較好，所以沒有採用" if any(x["場"] == s and x.get("篇幅") and x["狀態"] == "未採用" for x in st.get("深化", [])) else "還沒試過刪減") + "。要照字數硬刪，或接受現在的長度，請說一聲"))
        self.wr(D + "待決.md", f"# 需要你決定的事\n\n核准請在收件匣寫：核准 {pid} {aid} v{v}\n退修請寫：退修 {pid} {aid} v{v}｜你的意見\n\n## 影響較大的暫定設定\n\n"
                + ("\n".join(f"- {d['編號']}　{d['claim']}\n  - 理由：{d['why']}\n  - 替代：{d['alternative']}" for d in dec) or "無")
                + "\n\n核准這一篇不等於確認上列設定。要確認請寫「確認 D01」，要改就直接說。\n\n## 系統改了仍沒解決的問題\n\n" + ("\n".join(f"- {s}　{r}" for s, r in res) or "無")
                + "\n\n## 評論者提過、但改寫後沒有贏的地方\n\n這些常常不是一場戲改得好的問題，而是情節安排的問題。認同的話，直接在收件匣說要怎麼改規劃；評論全文在「" + f"{pid}-評論.md」。\n\n"
                + ("\n".join(f"- {x['場']}　{x['目標'].replace('（評論）', '')}" for x in st.get("深化", []) if x["鏡頭"] == "評論" and x["狀態"] == "未採用" and not x.get("篇幅") and x["場"] in ids) or "無") + "\n")
        a.update(狀態="待作者審閱", 未送採用=0); self.wy(P + "進度.yaml", st)

    # ---------- 作者指令 ----------
    def unread(self):
        """收件匣以空行分段；同樣文字出現第二次算新的一則。不改動作者的檔案。"""
        seen = collections.Counter(); out = []; have = {self.y("系統/指令", f.name)["鍵"] for f in self.p("系統/指令").glob("I*.yaml")}
        gone = self.y("系統/狀態.yaml").get("刪過", {})
        for b in re.split(r"\n\s*\n", self.rd("作者/收件匣.md")):
            b = b.strip()
            if not b: continue
            seen[b] += 1; k = f"{sha(b)}-{seen[b] + gone.get(sha(b), 0)}"
            if k not in have: out.append((k, b))
        return out

    def tidied(self):
        """作者把處理過的段落刪掉了：記下刪了幾則，之後再寫同樣的話才會算新的一則。"""
        s = self.y("系統/狀態.yaml"); gone = s.get("刪過", {}); here = collections.Counter(sha(b.strip()) for b in re.split(r"\n\s*\n", self.rd("作者/收件匣.md")) if b.strip())
        had = collections.Counter(o["鍵"].rsplit("-", 1)[0] for f in self.p("系統/指令").glob("I*.yaml") if not (o := self.y("系統/指令", f.name)).get("來源")); new = {h: n - here[h] for h, n in had.items() if here[h] < n - gone.get(h, 0)}
        if new: s["刪過"] = {**gone, **new}; self.wy("系統/狀態.yaml", s)

    def open_instr(self, pid):
        return [f.stem for f in sorted(self.p("系統/指令").glob("I*.yaml")) if self.y("系統/指令", f.name).get("專案") == pid and self.y("系統/指令", f.name)["狀態"] == "執行中"]

    def reply(self, iid, ins, text):
        ins.setdefault("歷程", []).append({"時間": stamp(), "狀態": ins["狀態"], "說明": text}); self.wy(f"系統/指令/{iid}.yaml", ins)
        self.wr(f"作者/回覆/{iid}.md", f"> {ins['原話']}\n\n狀態：{ins['狀態']}\n\n" + "\n\n".join(h["說明"] for h in ins["歷程"]) + "\n")

    def do_instr(self, item):
        k, raw = item; iid = f"I{len(list(self.p('系統/指令').glob('I*.yaml')))+1:04d}"; s = self.y("系統/狀態.yaml"); pid = s["作用專案"]
        ins = {"鍵": k, "原話": raw, "收到": stamp(), "專案": pid, "狀態": "已完成", "場": [], "項目": []}; self.work = pid
        if self.fixed(iid, ins, raw, s): return
        if (p := self.meant(raw, pid)) != pid: ins["專案"] = self.work = pid = p
        if not pid: ins["狀態"] = "待作者"; return self.reply(iid, ins, "目前沒有作用中的專案，這則訊息先保留。")
        self.interpret(iid, ins, raw, pid)

    def meant(self, raw, pid):
        """自然語言講的是哪一部：開頭寫了作品編號，或用《》寫了另一部的書名，就是那一部；否則是目前這一部。"""
        m = re.match(r"\s*(P\d{2,})(?!\d)", raw)
        if m and self.p("作品", m[1]).is_dir(): return m[1]
        names = {self.y("作品", d.name, "設定.yaml").get("title"): d.name for d in self.p("作品").glob("P*")}; hit = [names[t] for t in re.findall(r"《(.+?)》", raw) if t in names]
        return hit[0] if hit and pid not in hit else pid

    def fixed(self, iid, ins, raw, s, say=None):
        """固定格式指令：純程式處理，零費用，版本不符就拒絕。"""
        full, raw = raw, self.canon(raw) if self.FIXED.fullmatch(self.canon(raw)) else raw
        say = say or (lambda t, z="已完成": (ins.update(狀態=z), self.reply(iid, ins, t), True)[-1])
        if (r := self.more_fixed(iid, ins, raw, s, say)) is not None: return r
        if raw in ("暫停深化", "恢復深化"): s["深化"] = raw == "恢復深化"; self.wy("系統/狀態.yaml", s); return say(f"已{raw}。新稿的寫作與必要檢查不受影響。")
        if raw in ("暫停創作", "全部暫停"): s["模式"] = raw; self.wy("系統/狀態.yaml", s); return say(f"已{raw}。寫「恢復」即可繼續。")
        if re.fullmatch(r"(?:可以)?(?:恢復|繼續)(?:寫|工作|創作)?(?:了|吧)?", raw):
            q = s["作用專案"]; st = q and self.y(f"作品/{q}/進度.yaml"); x = st and next((x for x in st["順序"] if st["場"][x]["狀態"] == "待寫"), None)
            if s["模式"] == "運作" and x and self.gate(q, st, x): m = self.must_read(q, st, x); self.read_to(q, st, m); return say(f"當作你看過{self.spot(st, m)}了，接著往下寫。這不代表核准任何版本。")
            if s["模式"] == "運作" and st and self.gate(q, st, None):      # 規劃階段停下來等作者：照推薦的往下走，但不替他確認
                f = f"作品/{q}/作品.yaml"; m = self.y(f); pick = st["規劃待辦"][0] == "定位"
                if pick: m["開案"]["作者選"] = True
                else: m["先往下寫"] = True
                self.wy(f, m); return say(f"照推薦的方向〈{m['開案']['directions'][m['開案']['pick'] - 1]['name']}〉往下規劃。" if pick else "先照目前的安排往下寫。那幾項決定仍是暫定，之後隨時可以改。")
            s["模式"] = "運作"; self.wy("系統/狀態.yaml", s); return say("已恢復工作。這不代表核准任何版本。")
        if m := re.fullmatch(r"切換專案\s*(P\d+)", raw):
            if not self.p("作品", m[1]).exists(): return say(f"沒有 {m[1]} 這個專案。", "已拒絕")
            s["作用專案"] = m[1]; self.wy("系統/狀態.yaml", s); return say(f"目前專案改為 {m[1]}，原專案停在原處。")
        if m := re.fullmatch(r"(P\d+)\s*改?用試筆\s*([123])", raw):
            pid, n = m[1], int(m[2]); f = f"作品/{pid}/進度.yaml"; st = self.y(f); d = self.p(f"作者/審閱/{pid}-試筆"); g = sorted(d.glob(f"{n}-*.md")) if d.exists() else []
            if not g: return say(f"找不到 {pid} 的試筆 {n}。", "已拒絕")
            v = self.y(f"作品/{pid}/設定.yaml")["voices"][n - 1]; first = st["順序"][0]; redo = [s for s in st["順序"] if st["場"][s]["版"] and s != first]
            self.wr(f"作品/{pid}/聲音.md", f"{v['name']}\n視角：{v['pov']}\n距離：{v['distance']}\n做法：{v['how']}\n")
            self.save_version(pid, st, first, g[0].read_text().strip(), "作者選用的試筆", "待檢", why=f"{iid} 選用試筆")
            asked = [(o["場"], f"{i['goal']}｜作者原話：{o['原話']}") for g_ in sorted(self.p("系統/指令").glob("I*.yaml")) if (o := self.y("系統/指令", g_.name)).get("專案") == pid and o["狀態"] == "已完成" for i in o.get("項目", []) if i["type"] == "改正文"]      # 舊正文不要了，作者對它提過的要求還算數
            if (rt := self.y(f"作品/{pid}/作品.yaml")).get("讀到") in redo: self.wy(f"作品/{pid}/作品.yaml", {**rt, "讀到": first})
            for s_ in redo:
                if (more := [q for h, q in asked if s_ in h]): c = self.card(pid, s_); c["作者要求"] = list(dict.fromkeys(c.get("作者要求", []) + more)); self.wy(f"作品/{pid}/規劃/場景/{s_}.yaml", c)
                for k in ("保留", "作者句", "殘留", "待重驗", "採用累計", "指令", "可讀版"): st["場"][s_].pop(k, None)
                st["場"][s_].update(狀態="待寫", 目標=[], 改輪=0); self.reopen(st, s_); self.p(f"作品/{pid}/帳本/{s_}.yaml").unlink(missing_ok=True)
            for x in st.get("深化", []):
                if x["狀態"] == "待做": x.update(狀態="未採用", 理由="換了敘述聲音，作廢")
            st["待查"] = [q for q in st.get("待查", []) if "結果" in q]; st["巡迴"] = {}; st["已校準章"] = []; st["對帳"] = {}; b = self.y(self.bp(pid)); b and self.wy(self.bp(pid), {**b, "維護": {}}); st["場"][first].pop("採用累計", None)
            self.reopen(st, first); st["規劃待辦"] = [x for x in st["規劃待辦"] if x != "聲音對齊"] + ["聲音對齊"]; self.wy(f, st)
            return say(f"改用試筆 {n}〈{v['name']}〉。第一場換成該版本，另有 {len(redo)} 場要重寫，舊版本都保留。")
        if m := re.fullmatch(r"(?:還原\s*)?(?:(P\d+)\s*)?(X\d+)(?:\s*改回去)?", raw):
            pid = m[1] or ins["專案"]; ins["專案"] = pid; m = [None, m[2]]; f = f"作品/{pid}/進度.yaml"; st = self.y(f); x = next((x for x in st.get("深化", []) if x["編號"] == m[1]), None)
            if not x or x["狀態"] != "採用": return say(f"{m[1]} 不存在，或目前沒有採用。", "已拒絕")
            sid = x["場"]; sc = st["場"][sid]; old, new = self.text(pid, st, sid, x["原版"]), self.text(pid, st, sid, x["版"]); x["狀態"] = "作者還原"
            if sc["版"] == x["版"]:
                v = self.save_version(pid, st, sid, old, f"作者還原 {m[1]}", "待複核", why=f"{iid} 還原 {m[1]}"); sc.update(基準版=v, 未驗漂移=0, 需漣漪=True, 作者親改=True); self.reopen(st, sid); self.wy(f, st)
                return say(f"{m[1]} 已還原，{sid} 回到改動前的內容。")
            d = self.delta(old, new)
            goal = f"撤回先前的一項改動，其後的其他改動保留。那次改動是（＋為加入，－為刪去）：\n{d}"
            ins["項目"] = [{"type": "改正文", "quote": raw, "goal": goal, "done_when": "上述改動已不在正文裡，其他文字不變"}]; ins["場"] = self.assign(pid, st, iid, [(sid, goal, "")], raw); self.wy(f, st)
            return say(f"{m[1]} 之後 {sid} 還有別的改動，改由改稿者只撤回這一項，完成後驗收。", "執行中")
        if m := re.fullmatch(r"確認\s*(?:(P\d+)\s*)?(D\d+)", raw):
            pid = m[1] or ins["專案"]; f = f"作品/{pid}/進度.yaml"; st = self.y(f); m = [None, m[2]]; d = next((d for d in st.get("決策", []) if d["編號"] == m[1]), None)
            if not d: return say(f"找不到 {m[1]}。", "已拒絕")
            d["狀態"] = "作者確認"; self.wy(f, st); return say(f"{m[1]} 已由作者確認：{d['claim']}")
        if m := re.fullmatch(r"(核准|退修)\s*(P\d+)\s*(A\d+)\s*v(\d+)(?:[｜|](.*))?", raw, re.S):
            act, pid, aid, v, note = m[1], m[2], m[3], int(m[4]), (m[5] or "").strip(); f = f"作品/{pid}/進度.yaml"; st = self.y(f); a = st.get("篇", {}).get(aid); z = self.y(f"作品/{pid}/送審/{aid}-v{v}.yaml")
            if not a or not z: return say(f"找不到送審版 {pid} {aid} v{v}。", "已拒絕")
            if a.get("核准版") == v: return say(f"{pid} {aid} v{v} 先前已核准，沒有重複套用。", "已拒絕")
            if sha(self.rd(f"作者/審閱/{pid}-{aid}-v{v}/正文.md")) != z["雜湊"]: return say("審閱包的正文和送審時不同。若你直接改了審閱包，請說明要採用哪些改動；沒有核准。", "待作者")
            if act == "核准":
                a.update(狀態="已核准" if v == a["送審版"] and a["狀態"] == "待作者審閱" else a["狀態"], 核准版=v)      # 正在改稿時核准：正式版生效，改稿照做，做完再送審
                for sid, ver in z["場景版本"].items(): st["場"][sid]["核准版"] = ver
                self.read_to(pid, st, [x for x in st["順序"] if x in z["場景版本"]][-1]); self.wy(f, st); self.wr(f"作品/{pid}/正式版/{aid}.md", self.rd(f"作者/審閱/{pid}-{aid}-v{v}/正文.md")); return say(f"{pid} {aid} v{v} 已核准並存為正式版。暫定設定沒有因此被確認。")
            if not note: return say("退修需要說明想改什麼，例如：退修 P01 A01 v1｜結尾太快。", "待作者")
            a["狀態"] = "寫作中"; self.revive(st); self.wy(f, st); self.interpret(iid, ins, note, pid, aid); self.learn(pid, iid, raw); return True
        return False

    def drop_scene(self, pid, st, s):
        m = self.y(f"作品/{pid}/作品.yaml"); i = st["順序"].index(s)
        if m.get("讀到") == s: m["讀到"] = st["順序"][i - 1] if i else None; self.wy(f"作品/{pid}/作品.yaml", m)
        self.reopen(st, s); st["順序"].remove(s); st.setdefault("已移除", {})[s] = st["場"].pop(s)
        for x in st.get("深化", []):
            if x["場"] == s and x["狀態"] == "待做": x.update(狀態="未採用", 理由="場景已移除")
        st["待查"] = [q for q in st.get("待查", []) if q["場"] != s]

    def assign(self, pid, st, iid, rows, raw):
        hit = []
        for sid, goal, keep in rows:
            if sid not in st["場"]: continue
            sc = st["場"][sid]
            if sc["版"]:
                old = sc["目標"] if sc["狀態"] == "待改" else []
                if sc["狀態"] == "完成": sc.setdefault("可讀版", sc["版"])
                sc.update(狀態="待改", 目標=old + [f"（作者要求 {iid}）{goal}｜作者原話：{raw}"], 改輪=0, 指令=iid, 需漣漪=True)
                sc.setdefault("指令前版本", {})[iid] = sc["版"]
                if keep: sc["保留"] = sc.get("保留", []) + [keep]
                self.reopen(st, sid)
            else:
                c = self.card(pid, sid); c.setdefault("作者要求", []).append(f"{goal}｜作者原話：{raw}"); self.wy(f"作品/{pid}/規劃/場景/{sid}.yaml", c)
            hit.append(sid)
        return hit

    def rename(self, pid, st, iid, pairs, back=False):
        """人物改名：設定、規劃、帳本、角色檔、風格紀錄與正文裡的全名一次換掉。正文另存新版，紀錄改成依據新版，不必重抽。"""
        P = f"作品/{pid}/"; names = {c["name"] for c in self.y(P + "設定.yaml").get("characters", [])}; g = [(x["old"].strip(), x["new"].strip()) for x in pairs]; ok = [(a, b) for a, b in g if a in names and b and b not in names and len(a) > 1]
        ok += [(a, b) for a, b in g if a not in names and b and len(a) > 1 and any(a in x for x, _ in ok) and not any(a in n for n in names - {x for x, _ in ok})]      # 只叫名字的叫法；和別人撞名就不自動換
        if back: ok = g      # 撤回改名：設定已經先換回去了
        ok = sorted(dict(ok).items(), key=lambda x: -len(x[0]))
        if not ok: return []
        def swap(t):
            for a, b in ok: t = t.replace(a, b)
            return t
        for s in list(st["場"]):
            sc = st["場"][s]
            if not sc["版"] or (t := self.text(pid, st, s)) == swap(t): continue
            old, state = sc["版"], sc["狀態"]; new = self.save_version(pid, st, s, swap(t), "人物改名", state, why=f"{iid} 改名")
            if state == "完成": sc.setdefault("可讀版", new)
            if sc.get("密度", {}).get("版") == old: sc["密度"]["版"] = new
            for k in ("可讀版", "基準版"):
                if sc.get(k) == old: sc[k] = new
            for f in [P + f"帳本/{s}.yaml", P + f"角色/{s}.yaml", *(str(x.relative_to(self.root)) for x in self.p(P + "風格").glob(f"*/紀錄/{s}.yaml"))]:
                if (d := self.y(f)).get("依據版本") == old: self.wy(f, {**d, "依據版本": new})
            if (b := self.y(P + "設定集.yaml")):
                for e in b["條目"]: [r.update(版=new) for r in e["現況"] if r["據"] == s and r.get("版") == old]
                for ch in b.get("維護", {}).values(): ch.update({s: new} if ch.get(s) == old else {})
                self.wy(P + "設定集.yaml", b)
        for f in [self.p(P + x) for x in ("設定.yaml", "設定集.yaml", "聲音.md")] + [x for d in ("規劃", "帳本", "角色", "風格") for x in self.p(P + d).rglob("*.yaml") if "參數" not in x.name]:
            if f.exists() and (t := f.read_text()) != swap(t): self.wr(str(f.relative_to(self.root)), swap(t))
        new = json.loads(swap(json.dumps(st, ensure_ascii=False, default=str))); st.clear(); st.update(new)
        if back: return ok
        self.side["改名"] = ok; g = f"作者/規則/{pid}.md"; self.wr(g, self.rd(g).rstrip("\n") + "\n" + "".join(f"- 「{a}」已經改名叫「{b}」，前面的規則提到舊名時指的是同一個人（{iid}）\n" for a, b in ok)); return ok

    def replan(self, pid, st, iid, it, raw, sys=""):
        """sys：不是作者的要求，是回訪之後系統自己的調整（填那次回訪的組名）。能動的範圍比較小，見 GROW。"""
        P = f"作品/{pid}/"; ins_new, gone_ = [], []
        written = "\n\n".join(f"{s}\n{self.text(pid, st, s)}" for s in st["順序"] if st["場"][s]["版"]); written = written[-60000:] if sys else written[:60000]
        v, _ = self.call("規劃師", [("設定", self.rd(P + "設定.yaml")), self.bible(pid, st, full=True), self.arcs(pid, st), self.reader_block(pid, st), ("開場前就在各人心裡的東西", self.rd(self.mp(pid, "起點"))), self.minds(pid, st, cap=8000), self.density_block(pid, st), ("這幾場裝了什麼", self.crowd(pid, st, it["scenes"])), ("全部場景卡", "\n\n".join(f"{s}（{st['場'][s]['章']}〈{st['章'][st['場'][s]['章']]['名']}〉，{st['場'][s]['狀態']}）\n{self.card_text(pid, s)}" for s in st["順序"])),
            ("已寫正文", written), ("作者規則", self.rules(pid)), *([("全書追蹤表", self.track(pid, st)), ("作者確認過的決定", "\n".join(f"{d['編號']} {d['claim']}" for d in st["決策"] if d["狀態"] == "作者確認")), ("這次要交的", GROW), ("回訪結論", it["goal"])] if sys else [("這次要交的", REPLAN_ASK),
            ("作者要求", f"原話：{raw}\n要達成：{it['goal']}\n完成條件：{it['done_when']}")])], S(**SCHEMA["改規劃"]["properties"], decisions=SCHEMA["場景"]["properties"]["decisions"]) if sys else SCHEMA["改規劃"], iid)
        if sys:      # 系統自己的調整：只動還沒寫的規劃與資料；已寫的正文要改，排成深化去比較；多出來的新場與影響全書的事交給作者
            todo = [s for s in st["順序"] if not st["場"][s]["版"]]; cap = self.cfg["一次加場上限"]; more = v["new_scenes"][cap:]
            v.update(renames=[], setting_updates=[], part_titles=[], origin_updates=[], move_scenes=[], remove_scenes=[s for s in v["remove_scenes"] if s in todo], card_updates=[u for u in v["card_updates"] if u["scene"] in todo], new_scenes=v["new_scenes"][:cap], new_chapters=v["new_chapters"])
            for r in v["rewrite"]:
                if st["場"].get(r["scene"], {}).get("版"): self.add_deep(st, "重讀", "結構", r["scene"], f"（回訪）{r['goal']}" + (f"｜要保留：{r['keep']}" if r["keep"].strip() else ""), sys)
            had = {d["claim"] for d in st["決策"]}; self.decide(st, [x for x in [{**d, "claim": "回訪建議：" + d["claim"]} for d in v["decisions"] if d["claim"].strip()] + [{"claim": f"回訪建議新增一場〈{n['title']}〉：{n['happens'][:200]}", "why": "重讀全書後認為需要；一次自己加的場數有上限，超過的先問你", "alternative": "不加", "high_cost": False} for n in more] if x["claim"] not in had])
            v["rewrite"] = []
        if not st["順序"]: v.update(card_updates=[], new_chapters=[], new_scenes=[], remove_scenes=[], move_scenes=[], rewrite=[])      # 還在規劃，沒有場景可以改：改設定就好，後面的規劃會照新的排
        done = self.rename(pid, st, iid, v["renames"]); swap = lambda t: [t := t.replace(a, b) for a, b in done][-1] if done else t
        v = {k: x if k in ("reason", "kept") else json.loads(swap(json.dumps(x, ensure_ascii=False))) for k, x in v.items()}
        was = {"場": [[s, st["場"][s]["章"]] for s in st["順序"]], "名": [[z, k, x["名"]] for z in ("章", "篇") for k, x in st[z].items()]}      # 順序與名字存在進度檔，撤回時要靠這一份
        ren = {st["場"][u["scene"]]["章"]: u["value"] for u in v["card_updates"] if u["field"] == "chapter" and u["scene"] in st["場"] and not any(k in u["value"] for k in st["章"])}
        v["card_updates"] = [u for u in v["card_updates"] if u["field"] != "chapter"]      # chapter 是編號：填了新名字當作改章名，換章要走 move_scenes
        se = self.y(P + "設定.yaml"); chg = [{"對象": f"章名 {k}", "原": st["章"][k]["名"], "新": n} for k, n in ren.items()]; plan = self.y(P + "規劃/全書.yaml")
        chg += [{"對象": "人名", "原": a, "新": b} for a, b in done]
        for k, n in ren.items():
            for a in plan["parts"]: [c.update(title=n) for c in a["chapters"] if c["title"] == st["章"][k]["名"]]
            st["章"][k]["名"] = n
        if ren: self.wy(P + "規劃/全書.yaml", plan)
        chg += [{"對象": f"人物設定 {u['name']} {u['field']}", "原": next((c.get(u["field"]) for c in se["characters"] if c["name"] == u["name"]), ""), "新": u["value"]} for u in v["character_updates"]]
        chg += [{"對象": f"場景卡 {u['scene']} {u['field']}", "原": self.card(pid, u["scene"]).get(u["field"], ""), "新": u["value"]} for u in v["card_updates"] if u["scene"] in st["場"]]
        chg += [{"對象": f"設定 {u['field']}", "原": se.get(u["field"], ""), "新": u["value"]} for u in v["setting_updates"]] + [{"對象": f"新人物 {c['name']}", "原": "", "新": c} for c in v["new_characters"]]
        chg += self.edit_bible(pid, st, v["bible_updates"], v["arc_updates"], keep=bool(sys))
        plan = self.y(P + "規劃/全書.yaml")
        for u in v["part_titles"]:
            if u["id"] in st["篇"] and (n := bare(u["title"], "篇")): chg.append({"對象": f"篇名 {u['id']}", "原": st["篇"][u["id"]]["名"], "新": n}); [a.update(title=n) for a in plan.get("parts", []) if a["title"] == st["篇"][u["id"]]["名"]]; st["篇"][u["id"]]["名"] = n; self.wy(P + "規劃/全書.yaml", plan)
        se.update({u["field"]: u["value"] for u in v["setting_updates"]}); se["characters"] += [c for c in v["new_characters"] if c["name"] not in [x["name"] for x in se["characters"]]]
        base_ = len(self.y(P + f"審核/{iid}-設定變更.yaml") or []); self.wy(P + f"審核/{iid}-設定變更.yaml", (self.y(P + f"審核/{iid}-設定變更.yaml") or []) + chg)
        for u in v["character_updates"]:
            for c in se["characters"]:
                if c["name"] == u["name"]: set_field(c, u["field"], u["value"])
        for u in v["relation_updates"]:
            old = next((r for r in se.setdefault("relations", []) if {r["a"], r["b"]} == {u["a"], u["b"]}), None); chg.append({"對象": f"關係 {u['a']}與{u['b']}", "原": dict(old) if old else "", "新": u})
            if old: se["relations"].remove(old)
            se["relations"].append(u)
        self.wy(P + f"審核/{iid}-設定變更.yaml", (self.y(P + f"審核/{iid}-設定變更.yaml") or [])[:base_] + chg)
        self.wy(P + "設定.yaml", se); chg += self.edit_origin(pid, st, v["origin_updates"])
        for u in v["card_updates"]:
            if u["scene"] in st["場"]: self.patch_card(pid, u["scene"], u["field"], u["value"], iid)
        o = st["順序"]; dirty = []; ids = {}; plan = self.y(P + "規劃/全書.yaml")
        for n in v["new_chapters"]:
            n["title"] = bare(n["title"], "章")
            k = f"C{max(int(x[1:]) for x in st['章']) + 1:02d}"; near = n["after"] if n["after"] in st["章"] else next(iter(self.layout(st))); aid = st["章"][near]["篇"]; ids[n["id"].strip()] = k; new = {"名": n["title"], "篇": aid, "接在": n["after"]}
            items = list(st["章"].items()); at = next((i + 1 for i, (x, _) in enumerate(items) if x == n["after"]), 0); st["章"] = dict(items[:at] + [(k, new)] + items[at:])
            a = next((a for a in plan.get("parts", []) if any(c["title"] == st["章"][near]["名"] for c in a["chapters"])), None)
            if a: i = next(i for i, c in enumerate(a["chapters"]) if c["title"] == st["章"][near]["名"]); a["chapters"].insert(i + 1 if n["after"] in st["章"] else i, {"title": n["title"], "happens": n["happens"]}); self.wy(P + "規劃/全書.yaml", plan)
            chg.append({"對象": f"新增一章 {k}", "原": "", "新": n["title"]})
        chap = lambda x, default: ids.get(x.strip()) or (x.strip() if x.strip() in st["章"] else default); tail = {}
        for n in v["new_scenes"]:
            spot = (n["after"], n["chapter"].strip()); after = tail.get(spot, n["after"]); n.pop("after")      # 幾場都寫接在同一場之後：照列出的順序排
            k = chap(n["chapter"], None)
            if after not in o:      # 接在這一批自己新增的場後面、或新章的第一場：接在最近一場新增的，或前一章的最後一場
                prev = st["章"][k].get("接在") if k else None; after = next((x for x in reversed(o) if k and st["場"][x]["章"] == k), None) or next((x for x in reversed(o) if st["場"][x]["章"] == prev), None)
                if not after: continue
            k = k or st["場"][after]["章"]; g = [x for x in o if st["場"][x]["章"] == k]
            if st["場"][after]["章"] != k and g: after = o[o.index(g[0]) - 1] if o.index(g[0]) else after
            elif st["場"][after]["章"] != k: after = [x for x in o if st["場"][x]["章"] == st["場"][after]["章"]][-1]      # 新章要接在整章後面，不能插進前一章中間
            n["chapter"] = k; n["depends_on"] = list(dict.fromkeys(n["depends_on"] + ([tail[spot]] if spot in tail else []))); sid = self.add_scene(pid, st, n, after); tail[spot] = sid; ins_new.append(sid); self.reopen(st, sid); chg.append({"對象": f"新增場景 {sid}（{st['章'][k]['名']}）", "原": "", "新": n["title"] + "：" + n["happens"]})
        self.fix_refs(pid, st)
        for s in v["remove_scenes"]:
            if s not in o or len(o) < 2: continue
            dirty += o[o.index(s) + 1:]; gone_.append([s, o.index(s)]); chg.append({"對象": f"移除場景 {s}", "原": self.card(pid, s)["title"], "新": ""}); self.drop_scene(pid, st, s)
        for m in v["move_scenes"]:
            if m["scene"] not in o or m["scene"] == m["after"]: continue
            k = chap(m["chapter"], st["場"][m["after"]]["章"] if m["after"] in o else st["場"][m["scene"]]["章"]); i = o.index(m["scene"]); old_ = st["場"][m["scene"]]["章"]; o.remove(m["scene"]); g = [x for x in o if st["場"][x]["章"] == k]
            at = m["after"] if m["after"] in g else g[-1] if g and m["after"] not in o else None
            j = o.index(at) + 1 if at else o.index(g[0]) if g else next((o.index(x) + 1 for x in reversed(o) if st["場"][x]["章"] == st["章"][k].get("接在")), i)
            o.insert(j, m["scene"]); st["場"][m["scene"]].update(章=k, 篇=st["章"][k]["篇"]); self.patch_card(pid, m["scene"], "chapter", k, iid, True); dirty += o[min(i, j):]; chg.append({"對象": f"場景順序 {m['scene']}", "原": st["章"][old_]["名"], "新": f"改到 {m['after']} 之後（{st['章'][k]['名']}）"})
        for k in [k for k in ids.values() if not any(x["章"] == k for x in st["場"].values())]: st["章"].pop(k)      # 沒有場景的新章不留
        if ins_new or gone_ or ids: self.side.setdefault(iid, []).append((ins_new, gone_))
        moved = v["move_scenes"] and [[s, k, st["場"][s]["章"]] for s, k in was["場"] if s in o]; named = [[z, k, n, st[z][k]["名"]] for z, k, n in was["名"] if k in st[z] and st[z][k]["名"] != n]
        if moved or named: self.side["排列"] = {"原順序": [s for s, _, _ in moved or []], "換章": [x for x in moved or [] if x[1] != x[2]], "名字": named}
        for s in set(dirty) & set(o):
            if st["場"][s]["狀態"] == "完成": st["場"][s]["狀態"] = "待複核"; self.reopen(st, s)
        for s in o:      # 依賴的場景被移除或搬到後面，卡片要跟著改
            c = self.card(pid, s); d = [x for x in c.get("depends_on", []) if x in o[:o.index(s)]]
            if d != c.get("depends_on", []): c["depends_on"] = d; self.wy(P + f"規劃/場景/{s}.yaml", c)
        if chg: self.wy(P + f"審核/{iid}-設定變更.yaml", (self.y(P + f"審核/{iid}-設定變更.yaml") or [])[:base_] + chg)
        hit = self.assign(pid, st, iid, [(r["scene"], r["goal"], "") for r in v["rewrite"] if st["場"].get(r["scene"], {}).get("版")], raw)
        if sys: return [], (f"回訪後的調整：{v['reason']}" if chg else "")
        return hit, f"調整規劃：{v['reason']}　重寫 {'、'.join(hit) or '無'}；更新場景卡 {'、'.join(sorted({u['scene'] for u in v['card_updates']})) or '無'}；保留：{v['kept']}"

    def do_accept(self, pid, iid):
        """只拿原話與前後文字驗收，不看執行過程。未達成就再改一次，之後交回作者。"""
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); ins = self.y(f"系統/指令/{iid}.yaml"); parts = []
        ins["場"] = [s for s in ins["場"] if s in st["場"]]
        if ins.get("來源") == "讀者": return self.split_done(pid, st, iid, ins)      # 系統自己拆的場，由讀者的數字驗收
        for s in ins["場"]:
            sc = st["場"][s]; o = sc.get("指令前版本", {}).get(iid)
            if o and o == sc["版"]: parts.append((f"{s} 全文（改稿者判斷不必改）", self.text(pid, st, s)))
            elif o and sc["版"]: parts.append((f"{s} 修改前", self.text(pid, st, s, o))); parts.append((f"{s} 修改後", self.text(pid, st, s)))
        if not parts and not self.rd(P + f"審核/{iid}-設定變更.yaml"): ins["狀態"] = "已完成"; self.reply(iid, ins, "相關場景還沒寫，要求已寫進場景卡，寫作時會套用。"); return
        want = [i for i in ins["項目"] if i["type"] in ("改正文", "改規劃或設定")]; old = {}
        for s in ins["場"]:      # 同一段期間也改到這些場的其他作者要求：造成的差異不能算成這一則的誤改，更不能還原
            before = st["場"][s].get("指令前版本", {})
            for j, n in before.items():
                if j != iid and n >= before.get(iid, 0) and self.p(f"系統/指令/{j}.yaml").exists(): old[j] = self.y(f"系統/指令/{j}.yaml")["原話"]
        others = "\n".join(f"- {j}：{t}" for j, t in sorted(old.items()))
        v, _ = self.call("驗收員", [("作者原話", ins["原話"]), ("完成條件", "\n".join(f"- {i['done_when']}" for i in want)), ("原話中已另外處理、不必在這裡驗收的部分", "\n".join(f"- {i['quote']}（{i['type']}）" for i in ins["項目"] if i not in want)),
            ("這段期間作者另外要求的事（由此造成的差異不算附帶影響，也不可以要求還原）", others),
            ("設定與場景卡的變更（尚未寫成正文的場景只會改卡片）", self.rd(P + f"審核/{iid}-設定變更.yaml"))] + parts, SCHEMA["驗收"], iid)
        n = ins["驗收次數"] = ins.get("驗收次數", 0) + 1; self.wy(P + f"審核/{iid}-驗收{n}.yaml", v)
        if v["verdict"] == "達成" or n >= 2 or not parts:      # 只改設定的指示沒有場景可以重改，未達成就直接交回作者
            ins["狀態"] = "已完成" if v["verdict"] == "達成" else "待作者"; ins["驗過"] = v["verdict"] == "達成"
            for s in ins["場"]: st["場"][s].pop("指令", None)
            self.reply(iid, ins, f"驗收：{v['verdict']}。{v['missing']}" + (f"\n附帶影響：{v['side_effects']}" if v["side_effects"] else ""))
        else:
            for s in ins["場"]:
                if st["場"][s]["版"]: st["場"][s].update(狀態="待改", 目標=[f"（作者要求 {iid} 尚未完成）{v['missing']}｜作者原話：{ins['原話']}" + (f"｜同時有效、不可改掉的其他作者要求：{others}" if others else "")], 改輪=0)
            self.reply(iid, ins, f"第一次驗收為{v['verdict']}，再改一次：{v['missing']}")
        self.wy(P + "進度.yaml", st)

    def learn(self, pid, iid, raw):
        v, _ = self.call("學習員", [("作者回饋", raw), ("現有偏好", self.rd("共用/偏好.yaml"))], SCHEMA["學習"], iid); f = self.y("共用/偏好.yaml")
        for i in v["items"]:
            if self.norm(i["evidence"])[:8] in self.norm(raw): f["偏好"].append({"編號": f"PF{len(f['偏好'])+1:02d}", "作品": pid, "來源": iid, "有效": True, **i})
        self.wy("共用/偏好.yaml", f)

    def repeats(self, texts, n=7):
        seen = collections.defaultdict(set)
        for s, t in texts.items():
            for seg in re.split(r"[^\u4e00-\u9fff]+", t):
                for i in range(len(seg) - n + 1): seen[seg[i:i+n]].add(s)
        return [f"「{g}」出現在 {'、'.join(sorted(ss))}" for g, ss in seen.items() if len(ss) > 1][:25]

    # ---------- 給作者看的畫面 ----------
    def doctor(self):
        """每日檢查：純程式。版本檔齊全、帳本依據版本正確、狀態可走到下一步、未結預留。"""
        bad = []
        for pd in self.p("作品").glob("P*"):
            st = self.y("作品", pd.name, "進度.yaml")
            for s, sc in st["場"].items():
                if sc["版"] and not self.p("作品", pd.name, "正文", s, f"v{sc['版']}.md").exists(): bad.append(f"{pd.name} {s} 缺正文 v{sc['版']}")
                lb = self.y("作品", pd.name, "帳本", f"{s}.yaml")
                if sc.get("漏記"): bad.append(f"{pd.name} {s} 有 {sc['漏記']} 筆紀錄的原句對不上正文，沒有記進帳本")
                if sc["狀態"] == "完成" and lb.get("依據版本") != sc["版"]: bad.append(f"{pd.name} {s} 帳本依據 v{lb.get('依據版本')}，正文是 v{sc['版']}")
        spent, held = self.ledger()
        if held: bad.append(f"有 {held:.2f} USD 預留尚未結清：呼叫中斷、不知道有沒有扣款。到供應商的用量頁確認沒有扣款後，執行 free 釋放")
        self.git("fsck", "--no-dangling"); print("\n".join(bad) or "檢查通過"); return bad


def fat(ws):
    """規則只會越加越多。每週列出該合併、該拿掉的，不自動刪。"""
    o = []; core = {f.stem: f.read_text() for f in ws.p("系統/提示").glob("*.md")}; st = {pd.name: ws.y("作品", pd.name, "進度.yaml") for pd in sorted(ws.p("作品").glob("P*"))}
    for r, t in core.items():
        size = {p: len(t) + sum(len(ws.rd(f"{ws.lp(p, l)}/提示/{r}.md")) for l in ws.layers(p)) for p in st} or {"核心": len(t)}; p = max(size, key=size.get)
        if size[p] > 2500: o.append(f"- {r}的指示連同風格共 {size[p]} 字（{p}），超過 2,500：合併意思相近的，再照消融程序比一次")
        L = [l for l in "\n".join([t] + [ws.rd(f"{ws.lp(p, l)}/提示/{r}.md") for l in (ws.layers(p) if p in st else [])]).split("\n") if len(l) > 25]
        o += [f"- {r}的指示有兩句幾乎一樣：{a[:40]}…" for i, a in enumerate(L) if any(difflib.SequenceMatcher(None, a, b).ratio() > .8 for b in L[i + 1:])]
    for p, s in st.items():
        n = len(re.findall(r"(?m)^\s*[-・]", ws.rules(p)))
        if n > 20: o.append(f"- {p} 的作者規則累積 {n} 條：擬一份合併版給作者看，作者同意才換")
        for l in ("重讀", "評論", "考據", "對標", "風格"):
            x = [i for i in s.get("深化", []) if i["鏡頭"] == l and i["狀態"] != "待做"]
            if len(x) >= 8 and not any(i["狀態"] == "採用" for i in x): o.append(f"- {p}「{l}」試改 {len(x)} 次沒有一次採用：考慮停用這個鏡頭")
    return o or ["沒有要處理的"]


def report(ws):
    """每週回顧：純統計。看哪一種審核真的有用、錢花在哪。"""
    by = collections.defaultdict(lambda: [0, 0.0, 0, 0, 0]); out = ["# 週報　" + stamp()[:10], "", "| 角色 | 次數 | USD | 輸入 tokens | 輸出 tokens | 平均秒 |", "|---|---|---|---|---|---|"]
    for l in ws.rd("系統/執行/費用.jsonl").splitlines():
        r = json.loads(l)
        if r["ev"] == "結算": b = by[r["role"]]; b[0] += 1; b[1] += r["usd"]; b[2] += r["tin"]; b[3] += r["tout"]; b[4] += r["sec"]
    for k, b in sorted(by.items(), key=lambda x: -x[1][1]): out.append(f"| {k} | {b[0]} | {b[1]:.2f} | {b[2]//b[0]} | {b[3]//b[0]} | {b[4]/b[0]:.0f} |")
    out.append(f"| 合計 | {sum(b[0] for b in by.values())} | {sum(b[1] for b in by.values()):.2f} | | | |"); c = collections.Counter(); words = 0
    for pd in sorted(ws.p("作品").glob("P*")):
        st = ws.y("作品", pd.name, "進度.yaml"); words += sum(len(ws.norm(ws.text(pd.name, st, x))) for x in st["順序"] if st["場"][x]["版"])
        for f in (pd / "審核").rglob("*.yaml"):
            v = yaml.load(f.read_text(), _L)
            if not isinstance(v, dict): continue
            c["引文不實剔除"] += len(v.get("引文不實而剔除", []))
            for i in v.get("查核", []): c["查核" + i["severity"]] += 1
            for i in (v.get("冷讀") or v).get("issues", []) if "keep_reading" in (v.get("冷讀") or v) else []: c["閱讀" + i["severity"]] += 1
            if "採用" in v: c["改稿採用" if v["採用"] else "改稿未採用"] += 1; t = v.get("票") or [0, 0]; c["兩次評比一致" if t[0] == t[1] else "兩次評比不一致"] += 1; c["改稿遺失保留句"] += len(v.get("未保住的句子", []))
    out += ["", "　".join(f"{k} {n}" for k, n in sorted(c.items())), "", f"現有正文 {words} 字，" + (f"每萬字 {sum(b[1] for b in by.values()) / words * 10000:.2f} USD" if words else "尚無法計算每萬字費用")]
    out += ["", "| 作品 | 鏡頭 | 試改 | 採用 | 其中勝出 | 事後被指為拖 | 被讀者喜歡 | 巡迴次數 |", "|---|---|---|---|---|---|---|---|"]; vs = []
    for pd in sorted(ws.p("作品").glob("P*")):
        st = ws.y("作品", pd.name, "進度.yaml")
        for l in ("重讀", "評論", "考據", "對標", "風格"):
            x = [i for i in st.get("深化", []) if i["鏡頭"] == l and i["狀態"] != "待做"]; out.append(f"| {pd.name} | {l} | {len(x)} | {sum(i['狀態'] == '採用' for i in x)} | {sum(bool(i.get('勝出')) and i['狀態'] == '採用' for i in x)} | {sum(bool(i.get('拖累')) for i in x)} | {sum(bool(i.get('亮點')) for i in x)} | {sum(r['次'] for k, r in st.get('巡迴', {}).items() if k.startswith(l))} |")
        for f in sorted((pd / "審核/巡迴").glob("對標-*.yaml")): v = yaml.load(f.read_text(), _L); vs.append(f"- {f.stem}　對《{v['對照']}》　{'勝' if v['prefer'] == v['我方'] else '平' if v['prefer'] == '平手' else '負'}")
    out += ["", "對標", *(vs or ["尚無"]), "", "## 有沒有變胖", "", *fat(ws)]
    ws.wr("系統/執行/週報.md", "\n".join(out) + "\n"); print("\n".join(out))   # 放在不進版本庫的位置，工作輪執行中也能產生


def main():
    ws = WS(sys.argv[1]); cmd = sys.argv[2]; a = sys.argv[3:]
    if cmd == "init": ws.root.mkdir(parents=True, exist_ok=True); ws.init()
    elif cmd == "new": ws.new(a[0], Path(a[1]).read_text())
    elif cmd == "tick": ws.tick(int(a[a.index("--tasks") + 1]) if "--tasks" in a else 50)
    elif cmd == "next": print(ws.next())
    elif cmd == "say":
        with open(ws.p("作者/收件匣.md"), "a") as f: f.write("\n\n" + re.sub(r"\n\s*\n", "\n", a[0].strip()) + "\n")      # 空行是分段記號，原話裡的空行要收掉
    elif cmd == "ask": ws.work = ws.y("系統/狀態.yaml")["作用專案"]; print(ws.answer(ws.work, a[0]))
    elif cmd == "status": print(ws.rd("作者/狀況.md"))
    elif cmd == "report": report(ws)
    elif cmd == "doctor": sys.exit(bool(ws.doctor()))
    elif cmd == "free":      # 釋放中斷呼叫佔住的預留。拿得到鎖才做，避免放掉正在進行的那一筆
        ws.lock(); o = ws.ledger(True); [ws.money(ev="結算", id=i, usd=0, role="人工釋放", tag="中斷的呼叫，已確認沒有扣款", key="", tin=0, tout=0, sec=0) for i in o]; print(f"釋放 {len(o)} 筆，共 {sum(o.values()):.2f} USD")


if __name__ == "__main__": main()
