"""作者介面：聽懂作者的話、直接執行能由程式做的事（停止、還原、撤回、採用試寫），以及給作者看的頁面。"""
import collections, difflib, re, subprocess, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from density import STEP

S = lambda **p: {"type": "object", "properties": p, "required": list(p), "additionalProperties": False}
T, B = {"type": "string"}, {"type": "boolean"}
L = lambda x: {"type": "array", "items": x}
E = lambda *v: {"type": "string", "enum": list(v)}
AUTHOR_SCHEMA = {
    "解讀": S(items=L(S(type=E("討論", "提問", "常設規則", "改正文", "改規劃或設定"), quote=T, scope=E("全域", "類型", "作品", "指定處"), scenes=L(T), goal=T, done_when=T)),
            commands=L(T), restore=L(S(scene=T, version=T, keep=T)), trials=L(S(scene=T, variants=L(S(goal=T, same=T)))),
            density=L(S(scenes=L(T), changes=E(*STEP), info=E(*STEP), threads=E(*STEP), like=L(T))), likes=L(S(scene=T, quote=T, quote_end=T)), decided=L(S(no=T, claim=T)), need_text=L(T),
            answers=L(T), reply=T, assumptions=T, needs_author=T),
    "規則驗證": S(results=L(S(no=T, verdict=E("達成", "未達成", "這一場用不到"), quote=T, note=T))),
}
LEVELS = {"放手": "你只在想看的時候看，系統一路寫下去", "大事先問": "開寫前，影響全書的決定要你點頭", "逐章": "每寫完一章停下來等你看", "逐場": "每寫完一場停下來等你看"}
SPOIL = {"不劇透": "只提你已經讀到的部分", "只看方向": "可以提後面大致往哪裡走，不提怎麼發生", "全看": "什麼都可以提"}
CNUM = {c: i for i, c in enumerate("零一二三四五六七八九十")}
ASK_AUTHOR = ("把作者這則訊息拆成項目。quote 逐字照抄對應的原話。「改正文」「改規劃或設定」要列出 scenes（只能用場景索引裡的編號）、goal 與 done_when。「常設規則」的 quote 會原句寫進規則檔。"
              "討論在 reply 直接回答。needs_author 沒有就空字串；用不到的欄位交空清單。這則訊息若是在回答「先前等作者回答的指示」，把那幾則的編號（I0003 這種）列進 answers。")


def num(t):
    if t.isdigit(): return int(t)
    a, _, b = t.partition("十")
    return (CNUM.get(a, 1 if not a else 0) * 10 + CNUM.get(b, 0)) if "十" in t else CNUM.get(t, 0)



def bare(name, unit):
    """章名只留名字：去掉模型自己加的「第一章　」。"""
    return re.sub(rf"^\s*第\s*[0-9０-９一二三四五六七八九十百零〇]+\s*{unit}[\s：:、・.　]*", "", name).strip()


def cn(i):
    d = "零一二三四五六七八九"
    if i < 10: return d[i]
    if i < 100: return ("" if i < 20 else d[i // 10]) + "十" + (d[i % 10] if i % 10 else "")
    return d[i // 100] + "百" + ("" if i % 100 == 0 else ("零" if i % 100 < 10 else "") + ("一" if 10 <= i % 100 < 20 else "") + cn(i % 100))


def heading(i, unit, name):
    return f"第{cn(i)}{unit}" + (f"　{bare(name, unit)}" if bare(name, unit) else "")

JOIN = "<!-- 接著寫 -->"      # 兩場連著寫的地方：排版後看不見，只供程式認出場與場的界線

class Author:
    # ---------- 位置：作者說的是第幾章第幾場，不是 S 編號 ----------
    @staticmethod
    def layout(st):
        g = collections.OrderedDict()
        for s in st["順序"]: g.setdefault(st["場"][s]["章"], []).append(s)
        return g

    def spot(self, st, sid):
        for i, (ch, ids) in enumerate(self.layout(st).items(), 1):
            if sid in ids: return f"第{i}章第{ids.index(sid)+1}場"
        return sid

    def find_spots(self, st, raw):
        """把「第一章第二場」「第三章」「第五場」換成編號。只說第幾場而不說章，算全書第幾場。"""
        g = list(self.layout(st).values()); n = r"([一二三四五六七八九十]+|\d+)"; out = []; t = raw
        for m in re.finditer(rf"第\s*{n}\s*章\s*的?\s*第\s*{n}\s*場", raw):
            a, b = num(m[1]), num(m[2]); t = t.replace(m[0], "")
            if 0 < a <= len(g) and 0 < b <= len(g[a - 1]): out.append(g[a - 1][b - 1])
        for m in re.finditer(rf"第\s*{n}\s*場", t):
            if 0 < num(m[1]) <= len(st["順序"]): out.append(st["順序"][num(m[1]) - 1])
        for m in re.finditer(rf"第\s*{n}\s*章", t):
            if 0 < num(m[1]) <= len(g): out += g[num(m[1]) - 1]
        return list(dict.fromkeys(out))

    # ---------- 固定格式裡，跟作者介面有關的幾種 ----------
    MORE_FIXED = re.compile(r"先?停(?:一下|下來|在這裡|在這)?|先停在這裡吧?|今天到這裡|暫停|(?:P\d+\s*)?撤回\s*I\d+|(?:P\d+\s*)?不?採用\s*T\d+(?:-\d+)?|(?:P\d+\s*)?讀到\s*\S+|(?:P\d+\s*)?劇透\s*[：:]?\s*(?:不劇透|只看方向|全看)|(?:P\d+\s*)?參與\s*[：:]?\s*(?:放手|大事先問|逐章|逐場)|P\d+\s*用方向\s*\d")

    def more_fixed(self, iid, ins, raw, s, say):
        if re.fullmatch(r"先?停(?:一下|下來|在這裡|在這)?|先停在這裡吧?|今天到這裡|暫停", raw): self.control("全部暫停"); return say("已停下。寫「恢復」就會繼續。")
        pid = (re.match(r"P\d+", raw) or [ins["專案"]])[0]; body = re.sub(r"^P\d+\s*", "", raw)
        if not pid or not self.p("作品", pid).exists(): return say("找不到這個專案。", "已拒絕") if self.MORE_FIXED.fullmatch(raw) else None
        f = f"作品/{pid}/作品.yaml"; ins["專案"] = pid
        if m := re.fullmatch(r"撤回\s*(I\d+)", body): return self.undo(iid, ins, [m[1]], say)
        if m := re.fullmatch(r"不採用\s*(T\d+)(?:-\d+)?", body):
            st = self.y(f"作品/{pid}/進度.yaml"); x = next((x for x in st.get("試寫", []) if x["編號"] == m[1]), None)
            if not x: return say(f"沒有 {m[1]}。", "已拒絕")
            x["狀態"] = "未採用"; self.wy(f"作品/{pid}/進度.yaml", st); return say(f"{m[1]} 不採用。正文沒有動過。")
        if m := re.fullmatch(r"採用\s*(T\d+(?:-\d+)?)", body): st = self.y(f"作品/{pid}/進度.yaml"); ok, t = self.adopt(pid, st, iid, m[1], ins); self.wy(f"作品/{pid}/進度.yaml", st); return say(t, ("執行中" if ins["場"] else "已完成") if ok else "已拒絕")
        if m := re.fullmatch(r"讀到\s*(\S+)", body):
            st = self.y(f"作品/{pid}/進度.yaml"); g = [x for x in ([m[1]] if m[1] in st["場"] else self.find_spots(st, m[1])) if st["場"][x]["版"]]      # 整章還沒寫完，就記到寫好的最後一場
            if not g: return say("找不到這個位置。可以寫「讀到 第二章」或「讀到 第二章第一場」。", "已拒絕")
            self.wy(f, {**self.y(f), "讀到": g[-1]}); return say(f"記下了，你讀到{self.spot(st, g[-1])}。之後回報只提到這裡為止的內容。")
        if m := re.fullmatch(r"劇透\s*[：:]?\s*(\S+)", body): self.wy(f, {**self.y(f), "劇透": m[1]}); return say(f"之後的回報：{SPOIL[m[1]]}。")
        if m := re.fullmatch(r"參與\s*[：:]?\s*(\S+)", body): self.wy(f, {**self.y(f), "參與": m[1]}); return say(f"之後照「{m[1]}」：{LEVELS[m[1]]}。")
        if m := re.fullmatch(r"用方向\s*(\d)", body):
            meta = self.y(f); st = self.y(f"作品/{pid}/進度.yaml"); d = meta.get("開案", {}).get("directions", []); n = int(m[1])
            if not 0 < n <= len(d): return say("沒有這個方向。", "已拒絕")
            if "定位" not in st["規劃待辦"]: return say("這部作品已經照選定的方向規劃了。要換方向，請另外建立一部新作品，這一部會留著。", "已拒絕")
            meta["開案"].update(pick=n, 作者選=True); self.wy(f, meta); return say(f"採用方向 {n}〈{d[n-1]['name']}〉，接著往下規劃。")
        return None

    def control(self, word):
        s = self.y("系統/狀態.yaml")
        if word.endswith("深化"): s["深化"] = word == "恢復深化"
        else: s["模式"] = "運作" if word == "恢復" else word
        self.wy("系統/狀態.yaml", s)

    def read_to(self, pid, st, sid):
        f = f"作品/{pid}/作品.yaml"; m = self.y(f); old = m.get("讀到")
        if old not in st["順序"] or st["順序"].index(sid) > st["順序"].index(old): m["讀到"] = sid; self.wy(f, m)

    def reach(self, pid, st):
        m = self.y(f"作品/{pid}/作品.yaml"); lv = m.get("劇透", "不劇透"); r = m.get("讀到")
        return (f"讀到{self.spot(st, r)}（{r}）。" if r in st["場"] else "他還沒說讀到哪裡；他這則訊息提到的場視為讀過。") + f"回報的程度：{lv}，{SPOIL[lv]}。"

    def seen(self, pid, st):
        """作者讀過的場景；全看的人視為全部讀過。"""
        m = self.y(f"作品/{pid}/作品.yaml"); o = st["順序"]
        return o if m.get("劇透") == "全看" else o[:o.index(m["讀到"]) + 1] if m.get("讀到") in o else []

    # ---------- 自然語言 ----------
    def versions(self, pid, st, ids):
        """每場有哪些版本、各是怎麼來的。總編靠這張表找作者說的「上一版」。"""
        sent = [(k, a["送審版"]) for k, a in st["篇"].items() if a.get("送審版")]; got = {s: v for k, n in sent for s, v in self.y(f"作品/{pid}/送審/{k}-v{n}.yaml").get("場景版本", {}).items()}; o = []
        for s in ids:
            sc = st["場"][s]; h = {x["版"]: x for x in sc.get("版史", [])}; dx = {x.get("版"): x["編號"] for x in st.get("深化", []) if x["場"] == s and x["狀態"] == "採用"}
            vs = [v for v in range(sc["末版"], 0, -1) if v == sc["版"] or v == got.get(s) or v in dx or h.get(v, {}).get("採用", v == 1)][:8]
            o.append(f"{s}（{self.spot(st, s)}）：" + "｜".join(f"v{v}{' 現行' if v == sc['版'] else ''}{' 作者上次拿到的' if v == got.get(s) else ''}（{h.get(v, {}).get('因') or dx.get(v) or ('初稿' if v == 1 else '改稿')}{'，' + h[v]['時'][5:16] if v in h else ''}）" for v in vs))
        return "\n".join(o)

    def interpret(self, iid, ins, raw, pid, aid=None):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml")
        idx = "\n".join(f"{s}｜{self.spot(st, s)}（全書第{i}場）｜{st['篇'][st['場'][s]['篇']]['名']}／{st['章'][st['場'][s]['章']]['名']}／{self.card(pid, s)['title']}｜{st['場'][s]['狀態']}｜"
                        + (self.y(P + f"帳本/{s}.yaml").get("summary") or "計畫：" + self.card(pid, s)["happens"]) for i, s in enumerate(st["順序"], 1))
        said = [self.norm(q) for q in re.findall(r"「([^」]{4,})」", raw)]      # 作者通常不寫編號，會引一句原文
        has = lambda s: s in st["場"] and st["場"][s]["版"]
        named = [s for s in dict.fromkeys(re.findall(r"S\d{3}", raw) + self.find_spots(st, raw) + [s for s in st["順序"] if has(s) and any(len(q) >= 4 and q in self.norm(self.text(pid, st, s)) for q in said)]) if has(s)][:6]
        olds = [(f.stem, self.y("系統/指令", f.name)) for f in sorted(self.p("系統/指令").glob("I*.yaml"))]; mine = [(k, o) for k, o in olds if o.get("專案") == pid and k != iid]
        waiting = "\n\n".join(f"{k}\n" + self.rd("作者/回覆", k + ".md")[-1200:] for k, o in mine if o["狀態"] == "待作者")[-3600:]
        recent = "\n".join(f"{k}（{self.state_name(o)}）{o['原話'][:120]}" for k, o in mine[-8:]); trial = "\n".join(f"{x['編號']}　{self.spot(st, x['場'])}　" + "；".join(f"{x['編號']}-{i} {v['goal'][:60]}" for i, v in enumerate(x["變體"], 1)) for x in st.get("試寫", []) if x["狀態"] == "待作者")
        written = [s for s in st["順序"] if has(s)]; more = []

        def ask(n):
            ids = [s for s in st["順序"] if s in named + more]
            return self.call("總編", [("人物", self.cast(pid)), ("場景索引", idx), ("相關場景的正文", "\n\n".join(f"〔{s}〕\n{self.text(pid, st, s)}" for s in ids)), ("各場的版本", self.versions(pid, st, ids or written[-12:])), ("暫定決策", self.dump(st["決策"])), ("現有作者規則", self.rules(pid)), self.density_block(pid, st),
                ("作者讀到哪裡", self.reach(pid, st)), ("最近的指示", recent), ("等作者決定的試寫", trial), ("先前等作者回答的指示", waiting), ("這次要交的", ASK_AUTHOR), ("作者訊息" + (f"（針對 {aid}）" if aid else ""), raw)], self.SCHEMA["解讀"], iid if not n else f"{iid} 讀過正文後")[0]
        v = ask(0); more = [s for s in v["need_text"] if has(s) and s not in named][:6]
        if more: v = ask(1)
        hit, notes, lost, quick = [], [], [], False
        for c in v["commands"]:      # 作者的話等於某個固定指令：和他自己打那一句走同一條路
            c = re.sub(r"^(?=改?用(?:試筆|方向))", pid + " ", self.canon(c)); r = []
            if not re.search(r"核准|確認|切換|還原|改回去", c) and self.FIXED.fullmatch(c): self.fixed(iid, ins, c, self.y("系統/狀態.yaml"), lambda t, z="已完成": r.append(t) or True); quick = True; st = self.y(P + "進度.yaml"); hit += ins["場"]
            notes += r or [f"（沒有執行「{c}」：要請你自己打這一句）"]
        for r in v["restore"]:
            sid, m = r["scene"], re.search(r"\d+", r["version"]); n = int(m[0]) if m else 0
            if not has(sid) or not self.p(P + f"正文/{sid}/v{n}.md").exists() or n == st["場"][sid]["版"]: lost.append(f"{self.spot(st, sid) if sid in st['場'] else sid} 要回到哪一版"); continue
            if r["keep"].strip():
                hit += self.assign(pid, st, iid, [(sid, f"以現在這一版為底，把「先前的版本」裡作者要的部分換回來。現在這一版要留下的：{r['keep']}。其餘照先前的版本，接縫處補順", "")], raw); st["場"][sid]["參考版"] = n; notes.append(f"{self.spot(st, sid)}：從 v{n} 取回，保留現在的「{r['keep']}」，由改稿者合併後驗收")
            else: self.revert(pid, st, sid, n, iid); notes.append(f"{self.spot(st, sid)}已換回 v{n} 的內容；換掉的那一版還留著"); quick = True
        for x in v["trials"]:
            if x["scene"] in st["場"] and x["variants"]:
                d = st.setdefault("試寫", []); t = {"編號": f"T{len(d)+1:02d}", "場": x["scene"], "底": st["場"][x["scene"]]["版"], "變體": x["variants"][:3], "指令": iid, "狀態": "待寫"}; d.append(t); notes.append(f"{t['編號']}：替{self.spot(st, x['scene'])}寫 {len(t['變體'])} 份試寫，正文先不動")
            else: lost.append("要試寫哪一場")
        for d in v["density"]: _, t = self.tune(pid, st, {**d, "scenes": [s for s in d["scenes"] if s in st["場"]]}, d["like"]); notes.append(t); quick = True
        for x in v["likes"]:
            t = self.passage(self.text(pid, st, x["scene"]), x["quote"], x["quote_end"]) if has(x["scene"]) else []
            if t: sc = st["場"][x["scene"]]; sc["作者喜歡"] = list(dict.fromkeys(sc.get("作者喜歡", []) + ["".join(t)])); sc["作者句"] = list(dict.fromkeys(sc.get("作者句", []) + t)); ins.setdefault("喜歡", {}).setdefault(x["scene"], []).extend(t); notes.append(f"{self.spot(st, x['scene'])}從「{self.norm(t[0])[:16]}」到「{self.norm(t[-1])[-16:]}」共 {len(t)} 句已標記保留，之後不會被改掉"); quick = True
            else: lost.append(x["quote"])
        for x in v["decided"]:
            d = next((d for d in st["決策"] if d["編號"] == x["no"].strip()), None)
            if d: d.update(狀態="作者確認", claim=x["claim"].strip() or d["claim"]); notes.append(f"{d['編號']} 照你說的定下來：{d['claim']}"); quick = True
        for it in v["items"]:
            if self.norm(it["quote"]) not in self.norm(raw): lost.append(it["quote"]); notes.append("（略過一項：引用與你的原話不符）"); continue
            if it["type"] == "常設規則":
                f = "作者/規則/全域.md" if it["scope"] == "全域" else f"作者/規則/{pid}.md"; q = it["quote"].strip(); line = f"- {q}（{iid}）"
                if f"- {q}（" not in self.rd(f): self.wr(f, self.rd(f).rstrip("\n") + f"\n{line}\n")      # 回滾會保住規則檔，重做時不能再附一次
                if st["順序"] and not any(st["場"][s]["狀態"] == "待寫" for s in st["順序"]): notes.append(f"已加入{'全域' if it['scope'] == '全域' else '本作'}規則：「{q}」。目前沒有還沒寫的場，之後的改稿和新的篇章都會照這條；要回頭改寫過的地方，請說是哪裡"); quick = True; continue
                st.setdefault("待驗規則", []).append({"指令": iid, "規則": q, "看過": [s for s in st["順序"] if st["場"][s]["版"]], "次": 0}); notes.append(f"已加入{'全域' if it['scope'] == '全域' else '本作'}規則：「{q}」。等下一場新稿寫出來，會檢查有沒有做到")
            elif it["type"] == "改正文":
                h = self.assign(pid, st, iid, [(x, it["goal"], "") for x in it["scenes"]], raw); hit += h
                if not h: lost.append(it["quote"]); continue
                notes.append(f"安排修改{'、'.join(self.spot(st, x) for x in h)}：{it['goal']}")
            elif it["type"] == "改規劃或設定" and not self.p(P + "設定.yaml").exists():      # 還沒定位，沒有東西可改：原話寫進本作規則，接下來的規劃會照著做
                f = f"作者/規則/{pid}.md"; self.wr(f, self.rd(f).rstrip("\n") + f"\n- {it['quote'].strip()}（{iid}）\n"); notes.append(f"記下了：「{it['quote'].strip()}」。人物和設定還沒定，接下來會照這句規劃"); quick = True
            elif it["type"] == "改規劃或設定":
                if not st["順序"]: g = f"作者/規則/{pid}.md"; self.wr(g, self.rd(g).rstrip("\n") + f"\n- {it['quote'].strip()}（{iid}）\n")      # 後面的規劃還沒做，要讓它看得到這句
                h, n = self.replan(pid, st, iid, it, raw); hit += h; notes.append(n)
        if lost and not v["needs_author"]: v["needs_author"] = "這幾處我找不到你指的是哪裡，沒有動手：" + "；".join(f"「{q}」" for q in lost) + "。請說第幾章第幾場，或用「」引一句原文。"
        asked = [i["quote"] for i in v["items"] if i["type"] == "提問"]
        if asked: v["reply"] = (v["reply"].strip() + "\n\n" + self.answer(pid, "\n".join(asked), iid)).strip()
        for a in v["answers"]:
            if a != iid and self.p(f"系統/指令/{a}.yaml").exists() and (o := self.y(f"系統/指令/{a}.yaml"))["狀態"] == "待作者" and o.get("專案") == pid: o["狀態"] = "已完成"; self.reply(a, o, f"由 {iid} 接手。")
        self.side_into(iid, ins)
        rule = any(i["type"] == "常設規則" for i in v["items"])
        if hit or rule or any(i["type"] == "改規劃或設定" for i in v["items"]): self.revive(st)      # 標準變了，收斂過的地方值得再看
        busy = hit or self.y(P + f"審核/{iid}-設定變更.yaml") or v["trials"] or any(r["指令"] == iid for r in st.get("待驗規則", []))
        ins.update(項目=v["items"], 場=sorted(set(hit)), 狀態="執行中" if busy else ("待作者" if v["needs_author"] else "已完成"), 做了=bool(quick)); self.wy(P + "進度.yaml", st)
        self.reply(iid, ins, "\n\n".join(x for x in [v["reply"], "\n".join(f"- {n}" for n in notes), v["assumptions"] and "採用的假設：" + v["assumptions"], v["needs_author"] and "需要你決定：" + v["needs_author"]] if x))

    def side_into(self, iid, ins):
        """改規劃時順手做掉的事（改名、搬場、增刪場），記在指示上，撤回時才還原得了。"""
        if (z := self.side.pop("改名", None)): ins["改名"] = [list(x) for x in z]
        if (z := self.side.pop("排列", None)): ins["排列"] = z
        for a, b in self.side.pop(iid, []): ins["新場"] = ins.get("新場", []) + a; ins["移除場"] = ins.get("移除場", []) + b

    def passage(self, text, a, b):
        """作者說喜歡的一段：從第一句到最後一句，換成正文裡實際的整句。只指一句就是那一句。"""
        cut = [x.strip() for x in re.split(r"(?<=[。！？」\n])(?!」)", text) if self.norm(x)]
        at = lambda q, lo=0: next((i for i in range(lo, len(cut)) if len(k := self.norm(q)) >= 3 and (k in self.norm(cut[i]) or len(self.norm(cut[i])) >= 4 and self.norm(cut[i]) in k)), None)
        i = at(a); j = at(b, i) if i is not None and b.strip() else i
        return [] if i is None else [x for x in cut[i:(j if j is not None else i) + 1] if len(self.norm(x)) >= 4]

    # ---------- 還原、撤回：全部由程式做，不靠改稿者揣摩 ----------
    def revert(self, pid, st, sid, n, why):
        sc = st["場"][sid]; v = self.save_version(pid, st, sid, self.text(pid, st, sid, n), f"{why}：換回 v{n}", "待複核", why=f"{why} 換回 v{n}"); sc.update(基準版=v, 未驗漂移=0, 需漣漪=True, 作者親改=True, 目標=[], 改輪=0); sc.pop("待重驗", None); sc.pop("指令", None)
        for x in st.get("深化", []):
            if x["場"] == sid and x["狀態"] == "採用" and x["版"] > n: x.update(狀態="作者還原")
        self.reopen(st, sid); return v

    def undo(self, iid, ins, ids, say, pid=None, st=None):
        """撤回一則指示的全部改動：規則、設定、場景卡、正文。之後又改過的地方，只抽掉那一則造成的部分。"""
        k = ids[0]; o = self.y(f"系統/指令/{k}.yaml"); pid = o.get("專案") or pid; P = f"作品/{pid}/"; ins["專案"] = pid
        if not o or k == iid or o["狀態"] == "已撤回": return say(f"{k} 不存在，或已經撤回過。", "已拒絕")
        if re.search(r"核准|確認|用試筆|切換專案|停|恢復|繼續|用方向", w := self.canon(o["原話"])) and self.FIXED.fullmatch(w): return say(f"「{w}」這種指令沒有東西可以還原。要改變它，直接下相反或新的指令，例如說要改什麼、切換回去、換另一份試筆。", "已拒絕")
        st = st or self.y(P + "進度.yaml"); notes = []; clash = []; hit = []
        after = self.git("log", "-F", f"--grep={o.get('步') or '指令　' + o['鍵']}", "--format=%H", "-1", check=False)
        if after:
            for f in self.git("diff", "--name-only", f"{after}^", after, "--", P + "設定.yaml", P + "設定集.yaml", P + "規劃", P + "作品.yaml", P + "聲音.md", "作者/規則").splitlines():
                a, b_ = self.git("show", f"{after}^:{f}", check=False), self.git("show", f"{after}:{f}", check=False); cur = self.rd(f)
                if not a or not cur: continue
                t = self.unmerge(cur, b_ + "\n", a + "\n")
                if t is None: clash.append(f); continue
                self.wr(f, t); notes.append(f)
        for f in ("作者/規則/全域.md", f"作者/規則/{pid}.md"):      # 附寫規則後中斷過的話，那一行不在那次提交裡，上面抽不掉
            if (t := self.rd(f)) != (u := "".join(l for l in t.splitlines(True) if not l.rstrip().endswith(f"（{k}）"))): self.wr(f, u); f in notes or notes.append(f)
        st["待驗規則"] = [r for r in st.get("待驗規則", []) if r["指令"] != k]
        for s, qs in o.get("喜歡", {}).items():
            if s in st["場"]: st["場"][s]["作者句"] = [q for q in st["場"][s].get("作者句", []) if q not in qs]; st["場"][s]["作者喜歡"] = [q for q in st["場"][s].get("作者喜歡", []) if q != "".join(qs)]; notes.append(f"{self.spot(st, s)}那一段不再特別保留")
        for x in st.get("試寫", []):
            if x["指令"] == k and x["狀態"] in ("待寫", "待作者"): x["狀態"] = "未採用"
        for s in o.get("新場", []):
            if s in st["順序"] and len(st["順序"]) > 1: self.drop_scene(pid, st, s); notes.append(f"移除那次新增的場景 {s}")
        for s, i in o.get("移除場", []):
            if s in st.get("已移除", {}): st["場"][s] = st["已移除"].pop(s); st["順序"].insert(min(i, len(st["順序"])), s); notes.append(f"放回那次移除的場景 {s}")
        if (z := o.get("排列")):
            for kind, x, a, b in z["名字"]:
                if x in st[kind] and st[kind][x]["名"] == b: st[kind][x]["名"] = a; notes.append(f"名稱改回〈{a}〉")
            for s, a, b in z["換章"]:
                if s in st["場"] and a in st["章"] and st["場"][s]["章"] == b: st["場"][s].update(章=a, 篇=st["章"][a]["篇"])
            if z["原順序"]:      # 照原來的先後排回去；之後才新增的場跟在原本前一場後面
                now = st["順序"]; old = [s for s in z["原順序"] if s in now]; prev = {s: now[i - 1] if i else None for i, s in enumerate(now)}
                for s in now:
                    if s not in old: old.insert(old.index(prev[s]) + 1 if prev[s] in old else 0, s)
                st["順序"][:] = old; notes.append("場景順序改回來")
        for x in [x for x, c in st["章"].items() if "接在" in c and not any(y["章"] == x for y in st["場"].values())]: st["章"].pop(x)
        for s in list(st["場"]):
            sc = st["場"][s]; base = sc.get("指令前版本", {}).pop(k, None); sc["目標"] = [g for g in sc.get("目標", []) if k not in g]
            if not base: continue
            if sc["狀態"] == "待改" and not sc["目標"]: sc["狀態"] = "待複核"
            if sc["版"] == base: sc.pop("指令", None); continue
            later = [h for h in sc.get("版史", []) if h["採用"] and h["版"] > base]; own = [h for h in later if k in h["因"]]
            if not own: continue
            if later == own: self.revert(pid, st, s, base, iid); notes.append(f"{self.spot(st, s)}的正文換回 v{base}"); continue
            d = self.delta(self.text(pid, st, s, base), self.text(pid, st, s, own[-1]["版"])); hit += self.assign(pid, st, iid, [(s, f"撤回先前一項要求造成的改動，其後的其他改動保留。那次的改動是（＋為加入，－為刪去）：\n{d}", "")], f"撤回 {k}"); notes.append(f"{self.spot(st, s)}之後還有別的改動，由改稿者只抽掉這一則的部分")
        if o.get("改名"): self.rename(pid, st, iid, [{"old": b, "new": a} for a, b in o["改名"]], back=True); notes.append("名字換回" + "、".join(a for a, _ in o["改名"]))
        o["狀態"] = "已撤回"; self.reply(k, o, f"已由 {iid} 撤回。"); self.wy(P + "進度.yaml", st)
        ins["場"] = sorted(set(ins["場"] + hit)); ins["項目"] = ins["項目"] or [{"type": "改正文", "quote": f"撤回 {k}", "goal": f"撤回 {k}", "done_when": f"「{o['原話'][:200]}」造成的改動已不在正文裡，其他文字不變"}] if hit else ins["項目"]
        names = [n for n in notes if "/" not in n] + (["設定、規劃與規則回到那次之前"] if any("/" in n for n in notes) else [])
        return say(f"{k} 已撤回：" + ("；".join(names) or "那次沒有造成任何改動") + "。" + (f"\n這幾個檔案後來又改過同一處，沒辦法自動還原，請說要保留哪一邊：{'、'.join(clash)}" if clash else ""), "待作者" if clash else "執行中" if hit else "已完成")

    def unmerge(self, cur, after, before):
        """反向套用：把 before→after 的差異從現在的檔案抽掉。有衝突或讀不回來就回傳 None。"""
        d = self.p("系統/執行"); fs = [d / f"還原-{x}" for x in "abc"]
        for f, t in zip(fs, (cur, after, before)): f.write_text(t if t.endswith("\n") else t + "\n")
        r = subprocess.run(["git", "merge-file", "-p", *map(str, fs)], capture_output=True, text=True); [f.unlink() for f in fs]
        if not r.returncode: return r.stdout
        x, y, c = after.splitlines(), before.splitlines(), cur.splitlines()      # 合併工具把「緊接在後面又加了一行」也當衝突。那次只是加了幾行、那幾行現在原封不動，就直接抽掉
        for k, a, b, _, _ in reversed(difflib.SequenceMatcher(None, x, y, False).get_opcodes()):
            if k == "equal": continue
            at = [i for i in range(len(c)) if c[i:i + b - a] == x[a:b]]
            if k != "delete" or len(at) != 1: return None
            del c[at[0]:at[0] + b - a]
        return "\n".join(c) + "\n"

    @staticmethod
    def delta(old, new):
        cut = lambda t: re.split(r"(?<=[。！？」\n])", t)
        return "\n".join(l for l in difflib.unified_diff(cut(old), cut(new), n=0, lineterm="") if l.strip() and l[:2] not in ("--", "++", "@@"))

    # ---------- 試寫：採用以前，不進任何角色看得到的地方 ----------
    def do_trial(self, pid, tid):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); x = next(x for x in st["試寫"] if x["編號"] == tid); sid = x["場"]; sc = st["場"][sid]; old = self.text(pid, st, sid) if sc["版"] else ""; D = f"作者/審閱/{pid}-試寫/{tid}"

        def run(i):
            g = x["變體"][i]; t = f"（試寫）這一次只改這一件事：{g['goal']}\n這些不能動：{g['same'] or '其他全部'}"
            b = self.pack("改稿者", pid, st, sid, text=old, goals=t, keep="\n".join("- " + k for k in sc.get("作者句", []))) if old else self.pack("寫手", pid, st, sid) + [("這次試寫的要求", t)]
            return self.tagged(self.call("改稿者" if old else "寫手", b, None, f"試寫 {tid}-{i+1}")[0], "正文")
        with ThreadPoolExecutor(3) as ex: res = list(ex.map(run, range(len(x["變體"]))))
        for i, t in enumerate(res, 1): self.wr(f"{D}-{i}.md", t + "\n")
        self.wr(f"{D}-說明.md", f"# {tid}　{self.spot(st, sid)}的試寫\n\n正文沒有動。每一份只改一件事：\n\n" + "\n".join(f"- {tid}-{i}（{self.size(t)} 字{'，原稿 ' + str(self.size(old)) + ' 字' if old else ''}）：{x['變體'][i-1]['goal']}" for i, t in enumerate(res, 1))
                + f"\n\n要用哪一份就說「採用 {tid}-1」；都不要就說「不採用 {tid}」。也可以說想把哪幾份合在一起。\n" + ("".join(f"\n## {tid}-{i} 改了哪裡\n\n" + "\n".join("- " + l for l in self.delta(old, t).splitlines()) + "\n" for i, t in enumerate(res, 1)) if old else ""))
        x["狀態"] = "待作者"; self.wy(P + "進度.yaml", st); ins = self.y(f"系統/指令/{x['指令']}.yaml")
        if not any(y["指令"] == x["指令"] and y["狀態"] == "待寫" for y in st["試寫"]) and not ins["場"] and not any(r["指令"] == x["指令"] for r in st.get("待驗規則", [])): ins["狀態"] = "待作者"
        self.reply(x["指令"], ins, f"試寫好了：`審閱/{pid}-試寫/{tid}-說明.md`。採用以前，正文和後面的場景都不受影響。")

    def adopt(self, pid, st, iid, code, ins):
        m = re.fullmatch(r"(T\d+)(?:-(\d+))?", code.strip()); x = m and next((x for x in st.get("試寫", []) if x["編號"] == m[1]), None)
        if not x or x["狀態"] not in ("待作者", "未採用"): return False, f"沒有可以採用的 {code}。"
        n = int(m[2] or 1); f = f"作者/審閱/{pid}-試寫/{m[1]}-{n}.md"
        if not self.p(f).exists() or not m[2] and len(x["變體"]) > 1: return False, f"{m[1]} 有 {len(x['變體'])} 份，請說是哪一份，例如「採用 {m[1]}-1」。"
        sid = x["場"]; sc = st["場"].get(sid)
        if not sc: return False, "那一場已經不在了。"
        t = self.rd(f).strip(); x.update(狀態="採用", 採用=n)
        if (o := self.y(f"系統/指令/{x['指令']}.yaml")).get("狀態") == "待作者" and x["指令"] != iid: o["狀態"] = "已完成"; self.reply(x["指令"], o, f"{code} 已採用（{iid}）。")
        if sc["版"] and sc["版"] != x["底"]:      # 試寫之後正文又改過：不能整場蓋掉
            v = self.save_version(pid, st, sid, t, f"{code} 試寫稿", sc["狀態"], adopt=False, why=code); ins["場"] = self.assign(pid, st, iid, [(sid, f"把「先前的版本」（作者選的試寫稿）裡和這件事有關的寫法搬進現在的正文：{x['變體'][n-1]['goal']}。試寫之後才做的其他改動保留", "")], f"採用 {code}"); sc["參考版"] = v
            ins["項目"] = ins["項目"] or [{"type": "改正文", "quote": code, "goal": x["變體"][n-1]["goal"], "done_when": x["變體"][n-1]["goal"]}]; return True, f"{self.spot(st, sid)}在試寫之後又改過，由改稿者把 {code} 的寫法合進去。"
        self.save_version(pid, st, sid, t, f"作者採用 {code}", "待複核", why=f"{iid} 採用 {code}"); sc.update(基準版=sc["版"], 未驗漂移=0, 需漣漪=True, 作者親改=True, 目標=[], 改輪=0); self.reopen(st, sid)
        return True, f"{code} 已採用，成為{self.spot(st, sid)}現在的內容；先前的版本還留著。"

    # ---------- 新規則：下一場真的有做到，才算完成 ----------
    def rule_due(self, st):
        for s in st["順序"]:
            if st["場"][s]["狀態"] == "完成" and not st["場"][s].get("待重驗") and any(s not in r["看過"] for r in st.get("待驗規則", [])): return s
        return None

    def do_rule(self, pid, sid):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); rs = [r for r in st["待驗規則"] if sid not in r["看過"]]; text = self.text(pid, st, sid)
        v, _ = self.call("驗收員", [("作者新加的規則", "\n".join(f"{i}. {r['規則']}" for i, r in enumerate(rs, 1))), ("規則加入之後新寫的一場", text), ("這次要交的", "逐條判斷這一場有沒有做到。no 填編號。這一場沒有出現規則管的情形，填「這一場用不到」。未達成時 quote 逐字抄違反的那一句。")], self.SCHEMA["規則驗證"], f"規則驗證 {sid}")
        for x in v["results"]:
            i = int((re.findall(r"\d+", x["no"]) or [0])[0]) - 1
            if not 0 <= i < len(rs): continue
            r = rs[i]; r["看過"].append(sid); k = r["指令"]; ins = self.y(f"系統/指令/{k}.yaml")
            if x["verdict"] == "這一場用不到": continue
            r["次"] += 1
            if x["verdict"] == "達成":
                st["待驗規則"].remove(r)
                if not any(y["指令"] == k for y in st["待驗規則"]) and not ins["場"]: ins["狀態"] = "已完成"
                ins["驗過"] = True; self.reply(k, ins, f"「{r['規則']}」：{self.spot(st, sid)}是加入規則後寫的，已經做到。"); continue
            self.assign(pid, st, k, [(sid, f"違反作者規則「{r['規則']}」：「{x['quote']}」{x['note']}。只改掉違反的地方", "")], r["規則"])
            if r["次"] >= 3: st["待驗規則"].remove(r)
            ins["場"] = sorted(set(ins["場"] + [sid])); ins["項目"].append({"type": "改正文", "quote": r["規則"], "goal": r["規則"], "done_when": f"{sid} 符合規則：{r['規則']}"}); ins["狀態"] = "執行中"; self.reply(k, ins, f"「{r['規則']}」：{self.spot(st, sid)}沒有做到，已安排改正。" + ("連續三場都要事後改，這條規則寫的時候不容易遵守，可能要換個說法。" if r["次"] >= 3 else "下一場會再檢查。"))
        self.wy(P + "進度.yaml", st)

    # ---------- 回答問題：只看得到作者讀過的部分 ----------
    def answer(self, pid, q, tag="提問"):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); ids = [s for s in self.seen(pid, st) if st["場"][s]["版"]]
        if not ids: return "你還沒說讀到哪裡，為了不劇透，這題先不回答。告訴我「讀到 第幾章」就可以。"
        text, n = [], 0
        for s in reversed(ids):
            t = self.text(pid, st, s); n += len(t); text.append(f"〔{self.spot(st, s)}〕\n" + (t if n <= 60000 else "（摘要）" + self.y(P + f"帳本/{s}.yaml").get("summary", "")))
        # 設定集的基本內容是計畫，可能透露還沒寫到的事：只給正文已經寫出來的部分
        es = "\n".join(f"{e['name']}：" + "；".join(r["內容"] for r in e["facts"]) for e in self.entries(pid, st, ids[-1], own=True) if e["facts"] and not e["secret"]) if self.p(self.bp(pid)).exists() else ""
        plan = (self.arcs(pid, st)[1] + "\n\n" + "\n".join(f"{self.spot(st, s)}：{self.card(pid, s)['happens']}" for s in st["順序"] if not st["場"][s]["版"])) if self.y(P + "作品.yaml").get("劇透") == "全看" else ""
        return self.call("答問員", [("還沒寫的部分目前的計畫（作者說過什麼都可以提）", plan), ("到目前為止的正文", "\n\n".join(reversed(text))), ("從正文整理出來的事實", es), ("問題", q)], None, tag)[0].strip()

    # ---------- 頁面 ----------
    def state_name(self, o):
        z = o["狀態"]
        if z == "已完成": return "已驗證" if o.get("驗過") or o.get("做了") or "項目" in o and not o["項目"] else "已回覆"
        return {"執行中": "處理中", "待作者": "待你釐清", "已拒絕": "未採用"}.get(z, z)

    def behind(self, pid, st):
        """哪些紀錄還沒跟上正文。"""
        P = f"作品/{pid}/"; w = [s for s in st["順序"] if st["場"][s]["版"]]; o = []; ch = {st["場"][s]["章"] for s in w}
        a = [s for s in w if self.y(P + f"帳本/{s}.yaml").get("依據版本") != st["場"][s]["版"]]; b = [s for s in w if self.y(self.mp(pid, s)).get("依據版本") != st["場"][s]["版"]] if self.p(self.mp(pid, "起點")).exists() else []
        kept = self.y(self.bp(pid)).get("維護", {}); c = [k for k in st["章"] if k in ch and kept.get(k) != {s: st["場"][s]["版"] for s in st["順序"] if st["場"][s]["章"] == k}]; g = list(self.layout(st))
        if a: o.append("事實紀錄：" + "、".join(self.spot(st, s) for s in a))
        if b: o.append("角色檔：" + "、".join(self.spot(st, s) for s in b))
        if c: o.append("設定集：" + "、".join(f"第{g.index(k)+1}章" for k in c))
        lost = [s for s in w if st["場"][s].get("漏記")]
        if lost: o.append("原句對不上而沒記進去的紀錄較多：" + "、".join(f"{self.spot(st, s)} {st['場'][s]['漏記']} 筆" for s in lost))
        return o

    def readable(self, pid, st):
        """最新正文收哪幾場、各用哪一版：連到第一個還沒檢查完的場為止。"""
        o = []
        for i, (ch, ids) in enumerate(self.layout(st).items(), 1):
            for j, s in enumerate(ids):
                x = st["場"][s]; v = x.get("可讀版") or (x["版"] if x["狀態"] == "完成" else 0)
                if not v or not self.p(f"作品/{pid}/正文/{s}/v{v}.md").exists(): return o
                o.append((s, v, i, ch, j))
        return o

    @staticmethod
    def graft(cur, base, mine):
        """三方合併：以作者看到的那一版為底，把他的改動套到現行版；同一處兩邊都改過，用作者的。"""
        with tempfile.TemporaryDirectory() as d:
            for n, t in (("cur", cur), ("base", base), ("mine", mine)): (Path(d) / n).write_text(t + "\n")
            return subprocess.run(["git", "merge-file", "-p", "-q", "--theirs", "cur", "base", "mine"], cwd=d, capture_output=True, text=True).stdout.strip()

    def edited_novel(self, path, old, new):
        """作者直接在最新正文裡改字：逐場找出改了哪裡，寫回那一場的版本檔，之後照「作者親改」處理。回傳要提醒作者的話。"""
        pid = next((q.name for q in self.p("作品").glob("P*") if self.y(f"作品/{q.name}/作品.yaml").get("可讀檔") == path), None); cut = lambda t: re.split(r"(?m)^(?:#.*|＊|<!--.*-->)[ \t]*$", t)
        a, b = ([x.strip() for x in cut(t) if x.strip()] for t in (old, new)); g = self.readable(pid, self.y(f"作品/{pid}/進度.yaml")) if pid else []; head = lambda t: re.findall(r"(?m)^#.*$", t)
        if len(a) != len(b) or len(a) > len(g):
            r = self.p("系統/救援", self.stamp().replace(":", "").replace(" ", "-")); r.mkdir(parents=True, exist_ok=True); (r / path.split("/")[-1]).write_text(new)
            return f"你改了 `{path}`，但場與場的分隔（＊ 或標題）和原來對不起來，看不出改的是哪一場，所以沒有採用。你的版本存在 `{r.relative_to(self.root)}/`；要改哪裡可以在收件匣說，或保留分隔再改一次"
        st = self.y(f"作品/{pid}/進度.yaml")
        for (s, *_), x, y in zip(g, a, b):
            if x == y or any(self.rd(f"作品/{pid}/正文/{s}/v{v}.md").strip() == y for v in range(st["場"][s]["末版"], 0, -1)): continue      # 他開著檔案時系統更新過別場：那一場他沒動
            v = next((v for v in range(st["場"][s]["末版"], 0, -1) if self.rd(f"作品/{pid}/正文/{s}/v{v}.md").strip() == x), st["場"][s]["版"])      # 他看到的是哪一版，就算改在哪一版
            if v != (n := st["場"][s]["版"]): y, v = self.graft(self.text(pid, st, s).strip(), x, y), n      # 那一場正在改稿：把他的改動接到最新那一版上
            self.wr(f"作品/{pid}/正文/{s}/v{v}.md", y + "\n")
        return "書名、篇名、章名要改，請在收件匣說一聲；直接改 `小說/` 裡的標題不會生效" if head(old) != head(new) else ""

    def novel(self, pid):
        """最新正文：`小說/作品名.md`。每一場取最後一次檢查完的版本，到第一個還沒寫的場為止。書名、篇名、章名都在裡面。回傳 (路徑, 最後一場, 字數)。"""
        st = self.y(f"作品/{pid}/進度.yaml"); meta = self.y(f"作品/{pid}/作品.yaml"); title = self.y(f"作品/{pid}/設定.yaml").get("title"); out, n, last, part = [], 0, "", None; parts = list(st.get("篇", {}))
        for s, v, i, ch, j in self.readable(pid, st) if title else []:
            if st["場"][s]["篇"] != part: part = st["場"][s]["篇"]; out.append("## " + heading(parts.index(part) + 1, "篇", st["篇"][part]["名"]))
            out.append("### " + heading(i, "章", st["章"][ch]["名"]) if not j else JOIN if self.joined(pid, st, s) else "＊"); t = self.text(pid, st, s, v); out.append(t); n += len(self.norm(t)); last = s
        if not last: return None
        f = "小說/" + re.sub(r'[\\/:*?"<>|\s]+', " ", title).strip() + ".md"; old = meta.get("可讀檔")
        if old != f:
            if old: self.p(old).unlink(missing_ok=True)
            meta["可讀檔"] = f; self.wy(f"作品/{pid}/作品.yaml", meta)
        t = f"# {title}\n\n" + "\n\n".join(out) + "\n"
        if f in self.touched("小說/"): return f, last, n      # 作者正好在改這份檔案：先不蓋掉，下一輪開工時照他改的納入
        if self.rd(f) != t: self.wr(f, t); self.mine.add(f)
        return f, last, n

    NEXT = {"寫": "寫{}的初稿", "檢": "檢查{}", "改": "修改{}", "複核": "改完後再核對{}", "入帳": "記下{}發生的事", "角色": "記下{}裡每個人帶走了什麼", "設定維護": "把新寫的內容記進設定集", "對帳": "拿紀錄和正文互相核對", "設定加深": "替下一章補設定", "校準": "開寫前檢查下一章的安排", "密度": "量這一章有多擠",
            "巡迴": "用「{}」的角度重讀，找可以更好的地方", "深化": "試改幾個地方，贏過原稿才採用", "生長": "照重讀全書的結論，調整設定、人物和後面的大綱", "逐段": "像第一次讀的人那樣，一段一段讀{}", "考據規劃": "找值得查證的細節", "深化考據": "查證資料", "考據": "查證資料", "送審": "整理一份給你看的版本", "驗收": "檢查你要求的事有沒有做到", "試寫": "寫試寫稿", "規則驗證": "檢查新規則有沒有做到", "漂移": "確認改了幾次之後沒有變差", "找對標": "找可以對照的作品", "附加紀錄": "更新風格紀錄", "規劃": "規劃：{}", "指令": "處理你的訊息"}

    def render(self, doing="", wait=""):
        s = self.y("系統/狀態.yaml"); pid = s["作用專案"]; spent, held = self.ledger(); o = [f"# 狀況　{self.stamp()[5:16]} 更新", ""]
        ins = [self.y("系統/指令", f.name) | {"id": f.stem} for f in sorted(self.p("系統/指令").glob("I*.yaml"))]; new = self.unread()
        done = {q.name: self.novel(q.name) for q in sorted(self.p("作品").glob("P*")) if (q / "進度.yaml").exists()}; here = done.get(pid)
        if pid:
            st = self.y(f"作品/{pid}/進度.yaml"); se = self.y(f"作品/{pid}/設定.yaml"); meta = self.y(f"作品/{pid}/作品.yaml"); title = se.get("title", "（規劃中）"); g = self.layout(st); w = [x for x in st["順序"] if st["場"][x]["版"]]; seen = set(self.seen(pid, st)); full = meta.get("劇透") == "全看"
            words = sum(len(self.norm(self.text(pid, st, x))) for x in w); c = collections.Counter(x["狀態"] for x in st["場"].values())
            o += [f"**《{title}》**（{pid}）　模式：{s['模式']}{'，不再改舊稿' if s.get('深化', True) is False else ''}", ""]
            if w: o.append(f"- 寫到：{self.spot(st, w[-1])}。全書目前規劃 {len(g)} 章 {len(st['順序'])} 場，寫好 {len(w)} 場，已寫 {words} 字" + (f"，其中 {len(w) - c['完成']} 場正在改" if len(w) > c["完成"] else ""))
            if here: o.append(f"- 最新正文：`{here[0]}`，到{self.spot(st, here[1])}，{here[2]} 字")
            o.append(f"- 你讀到：{self.spot(st, meta['讀到']) if meta.get('讀到') in st['場'] else '還沒說。說一聲「讀到 第幾章」，之後就不會提到更後面的事'}")
            if doing: o.append(f"- 剛做完：{doing}")
            if s.get("提醒"): o.append(f"- 請看一下：{s['提醒']}")
            if "對標" in st and not self.benchmarks(st): o.append("- 對照作品：找到的幾部程式都抓不到，所以還沒有拿受歡迎的作品來對照。你可以把喜歡的作品片段存成純文字檔放進 `共用/參考作品/原文/`，檔名以「作者提供-」開頭")
            if wait: o.append(f"- 停在這裡：{wait}")
            elif s["模式"] == "運作" and st["順序"]:
                try: t = self.next(); o.append("- 接下來：" + ((self.NEXT.get(t[0], t[0]).format(self.spot(st, t[2]) if len(t) > 2 and t[2] in st["場"] else t[2] if len(t) > 2 else "")) if t[0] != "等待" else t[1]))
                except Exception as e: o.append(f"- 接下來：（算不出來：{type(e).__name__}）")
            b = self.behind(pid, st); o.append("- 紀錄有沒有跟上正文：" + ("還在補　" + "；".join(b) if b else "都跟上了") if w else "")
            ask = [f"看過 `審閱/{pid}-{k}-v{a['送審版']}/`，決定要不要核准" for k, a in st["篇"].items() if a["狀態"] == "待作者審閱"] + [f"選試寫：`審閱/{pid}-試寫/{x['編號']}-說明.md`" for x in st.get("試寫", []) if x["狀態"] == "待作者"] + [f"回答 {i['id']}：{i['原話'][:24].splitlines()[0]}…" for i in ins if i["狀態"] == "待作者" and not any(x["指令"] == i["id"] for x in st.get("試寫", []))]
            dec = [d for d in st["決策"] if d["狀態"] == "系統暫定" and d["high_cost"]]
            if dec: ask.append(f"{len(dec)} 項影響全書的暫定決定，在 `意見與決策.md`")
            if ask: o += ["", "## 等你決定", "", *("- " + a for a in ask)]
            ch = sorted(((h["時"], x, h) for x in w for h in st["場"][x].get("版史", []) if h["採用"] and h["因"] not in ("初稿", "試筆")), key=lambda r: r[0])[-6:][::-1]; dx = {x["編號"]: x for x in st.get("深化", [])}
            if ch:
                o += ["", "## 最近改了什麼", ""]
                for t, x, h in ch:
                    d = dx.get(h["因"]); why = (d["目標"].split("｜")[0].replace("\n", " ")[:60] if d else h["因"]) if full or x in seen else {"重讀": "前後對照後改了一處", "評論": "依評論者的意見改了一處", "考據": "依查到的資料改了一處", "對標": "對照別的作品後改了一處", "風格": "把文字調回一致"}.get(d["鏡頭"], "改了一處") if d else h["因"].split("：")[0]
                    o.append(f"- {t[5:16]}　{self.spot(st, x)}　{why}" + (f"（不要的話說「{h['因']} 改回去」）" if d else ""))
            xs = [x for x in st.get("深化", []) if x["狀態"] in ("採用", "未採用")]
            if xs: self.iter_page(pid, st)
            self.outline_page(pid, st, title); self.opinion_page(pid, st, ins, new)
        if ins or new: o += ["", "## 你最近說的", ""] + [f"- 收到　{b[:30].splitlines()[0]}" for _, b in new] + [f"- {self.state_name(i)}　{i['id']}　{i['原話'][:30].splitlines()[0]}" for i in ins[-5:][::-1]]
        o += ["", f"本月費用　已用 {spent:.2f}　預留 {held:.2f}　上限 {self.cfg['月上限_USD']:.2f} USD"]
        if pid: o += ["", f"更多：`意見與決策.md`、`迭代紀錄.md`。下面這幾份會提到還沒讀到的劇情：`審閱/{pid}-評論.md`、`審閱/{pid}-大綱.md`、`審閱/{pid}-設定集.md`、`審閱/{pid}-角色.md`"]
        t = re.sub(r"\n{3,}", "\n\n", "\n".join(o)) + "\n"
        if t.split("\n", 1)[1] != self.rd("作者/狀況.md").partition("\n")[2]: self.wr("作者/狀況.md", t)      # 只有時間不同就不寫，免得每次喚醒都多一筆提交

    def put(self, f, t):
        if self.rd(f) != t: self.wr(f, t)

    def outline_page(self, pid, st, title):
        """計畫和實際並列：寫出來的以正文為準。"""
        P = f"作品/{pid}/"; o = [f"# {title}　大綱", "", "**這份會劇透。** 寫好的場寫實際發生的事，還沒寫的寫計畫。", ""]; plan = self.y(P + "規劃/全書.yaml"); last = None
        for i, (ch, ids) in enumerate(self.layout(st).items(), 1):
            a = st["章"][ch]["篇"]
            if a != last: o += ["## " + heading(list(st['篇']).index(a) + 1, "篇", st['篇'][a]['名']), ""]; last = a
            o += ["### " + heading(i, "章", st['章'][ch]['名']), ""]
            for j, s in enumerate(ids, 1):
                c = self.card(pid, s); led = self.y(P + f"帳本/{s}.yaml"); d = st["場"][s].get("密度"); o += [f"- **{j}　{c['title']}**（{s}，{'已寫' if st['場'][s]['版'] else '計畫'}）" + (led.get("summary") or c["happens"]).replace("\n", " ") + (f"　［{d['千字']} 千字：變化 {d['變化']}、新資訊 {d['新資訊']}、線 {d['線']}］" if d else "")]
            o.append("")
        if plan.get("arcs"): o += ["## 人物弧線", "", "```text", self.arcs(pid, st)[1], "```", ""]
        if st["順序"]: self.put(f"作者/審閱/{pid}-大綱.md", "\n".join(o))

    def opinion_page(self, pid, st, ins, new):
        o = ["# 意見與決策", "", "你說過的每一句話、系統怎麼處理、現在算數的規則和決定。撤回任何一則，說「撤回 I0003」。", "", "## 你說過的話", ""]
        o += [f"- **收到**　{b}" for _, b in new]
        for i in reversed([i for i in ins if i.get("專案") in (pid, None)]): o += [f"- **{self.state_name(i)}**　{i['id']}　{i['原話'].replace(chr(10), ' ')[:200]}", f"  - {(i.get('歷程') or [{'說明': ''}])[-1]['說明'].strip().replace(chr(10), ' ')[:240]}"]
        o += ["", "## 現在算數的規則", "", self.rules(pid), ""]; lk = [f"- {self.spot(st, s)}　「{q[:60]}」" for s in st["順序"] for q in st["場"][s].get("作者喜歡", [])]
        if lk: o += ["## 你說要留著的段落", "", *lk, ""]
        pf = self.prefs(pid)
        if pf: o += ["## 從你的回饋歸納的偏好（系統推的，不是你說的）", "", pf, ""]
        for z, t in (("作者確認", "你確認過的決定"), ("系統暫定", "系統先決定、你可以改的")):
            d = [x for x in st["決策"] if x["狀態"] == z]
            if d: o += [f"## {t}", "", *(f"- {x['編號']}　{x['claim']}{'（影響全書）' if x['high_cost'] else ''}\n  - 理由：{x['why']}\n  - 也可以：{x['alternative']}" for x in d), ""]
        self.put("作者/意見與決策.md", "\n".join(o) + "\n")
