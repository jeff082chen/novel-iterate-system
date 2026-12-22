"""角色檔：每個人自己的版本。他經歷了什麼、記得什麼、相信什麼（包括信錯的）、怎麼看自己和別人、有什麼沒說。

一場一份，附正文原句。要用的時候把「那一場之前」的疊起來，就是那個人走到那裡為止的內心狀態。
"""
import collections, re

S = lambda **p: {"type": "object", "properties": p, "required": list(p), "additionalProperties": False}
T = {"type": "string"}
L = lambda x: {"type": "array", "items": x}
E = lambda *v: {"type": "string", "enum": list(v)}
MIND = S(who=T, did=T, memories=L(S(what=T, quote=T)), mood=S(what=T, basis=E("寫出來的", "從舉動看得出"), quote=T),
         beliefs=L(S(content=T, status=E("新相信", "起疑", "改變想法", "確認"), source=E("親眼看到", "聽人說", "自己推的", "本來就知道"), told_by=T, truth=E("對", "錯", "還看不出來"), replaces=L(T), quote=T)),
         toward=L(S(whom=T, view=T, why=T, quote=T)), unsaid=L(S(what=T, quote=T)))
PEOPLE_SCHEMA = {"角色起點": S(people=L(S(who=T, memories=L(T), beliefs=L(S(content=T, truth=E("對", "錯", "還看不出來"))), toward=L(S(whom=T, view=T, why=T)), unsaid=L(T)))),
                 "角色記錄": S(items=L(MIND))}
MIND_ASK = {
    "起點": "替每個主要人物寫下故事開場前就在他心裡的東西。memories 他真的會想起來的往事，零到五件，過得平順的人可以很少，寫他記得的樣子（時間、地方、誰、發生什麼），兩個人共同經歷過的事，各寫各的版本，可以記得不一樣；不可和已定設定、設定集牴觸，也不要發明設定裡沒有的重大祕密或創傷。beliefs 他深信而會影響行為的看法，有幾條寫幾條；看事情準的人可以沒有信錯的，不要替每個人都安排一個誤會，truth 照實際情形填。toward 對每個有往來的主要人物、以及對他自己（whom 填「自己」）現在怎麼看，寫具體的評語和原因，不寫關係名稱。unsaid 他沒告訴別人的事，沒有就空；不要讓每個人都瞞著什麼。一律從他自己的角度寫，用他會用的話。",
    "記錄": "逐一記下這一場在場的主要人物各自帶走了什麼。",
}


class People:
    @staticmethod
    def mp(pid, sid): return f"作品/{pid}/角色/{sid}.yaml"

    def no_minds(self, pid): return self.p(self.bp(pid)).exists() and not self.p(self.mp(pid, "起點")).exists()

    def do_origin(self, pid, st, base, cur):
        v, _ = self.call("角色記錄員", base[:-1] + [self.bible(pid, st), ("已定設定", cur), ("這次要交的", MIND_ASK["起點"])], PEOPLE_SCHEMA["角色起點"], "角色起點")
        self.wy(self.mp(pid, "起點"), {"items": self.origin_rows(v["people"])}); self.mind_page(pid, st)

    @staticmethod
    def origin_rows(people, top=0):
        out = []
        for i, c in enumerate(people, top + 1):
            out.append({"who": c["who"], "did": "", "memories": [{"what": m} for m in c["memories"]], "mood": None, "beliefs": [{"號": f"起點-{i}{j}", "content": b["content"], "status": "本來就這樣想", "source": "本來就知道", "told_by": "", "truth": b["truth"], "取代": []} for j, b in enumerate(c["beliefs"], 1)],
                        "toward": c["toward"], "unsaid": [{"what": u} for u in c["unsaid"]]})
        return out

    def edit_origin(self, pid, st, ups):
        """作者改了某個人開場前就在心裡的事，或加了新人物：那個人整份換掉，其他人不動。編號往後接，免得撞號。"""
        f = self.mp(pid, "起點"); old = self.y(f).get("items", []); names = {c["name"] for c in self.y(f"作品/{pid}/設定.yaml").get("characters", [])}; ups = [u for u in ups if u["who"] in names]
        if not ups or not self.p(f).exists(): return []
        import re
        top = max([int(n) // 10 if n > "9" else int(n) for m in old for b in m["beliefs"] for n in re.findall(r"起點-(\d+)", b["號"])] or [0]); was = {m["who"]: m for m in old}; new = self.origin_rows(ups, max(top, len(old)))
        self.wy(f, {"items": [m for m in old if m["who"] not in {u["who"] for u in ups}] + new}); self.mind_page(pid, st)
        say = lambda m: "；".join([x["what"] for x in m["memories"]] + [b["content"] for b in m["beliefs"]] + [f"看{t['whom']}：{t['view']}" for t in m["toward"]]) if m else ""
        return [{"對象": f"開場前的 {n['who']}", "原": say(was.get(n["who"])), "新": say(n)} for n in new]

    def mind_due(self, pid, st):
        """寫完、帳本也對得上的場，都要有同一版的角色紀錄。"""
        if not self.p(self.mp(pid, "起點")).exists(): return None
        return next((s for s in st["順序"] if st["場"][s]["狀態"] == "完成" and not st["場"][s].get("待重驗") and self.y(self.mp(pid, s)).get("依據版本") != st["場"][s]["版"]), None)

    def mind_history(self, pid, st, sid=None, own=False):
        """每個人依時間排好的紀錄：[(場, 那一場的紀錄)]。sid 之後的不給。"""
        o = st["順序"]; ids = ["起點"] + (o if sid is None else o[:o.index(sid) + own]); out = collections.OrderedDict()
        for s in ids:
            if s != "起點" and not st["場"][s]["版"]: continue
            d = self.y(self.mp(pid, s)); t = None
            for m in d.get("items", []):
                if s != "起點" and d.get("依據版本") != st["場"][s]["版"]:      # 正文改過、還沒重抽：只留原句還在的
                    t = t or self.norm(self.text(pid, st, s)); live = lambda r: self.norm(r.get("quote", "")) in t
                    m = {**m, "did": "", **{k: [r for r in m[k] if live(r)] for k in ("memories", "beliefs", "toward", "unsaid")}, "mood": m["mood"] if m["mood"] and live(m["mood"]) else None}
                out.setdefault(m["who"], []).append((s, m))
        return out

    def mind_text(self, who, hist, cap, ids=False):
        """一個人此刻的內心：現在仍相信的、最新的看法、會記得的事、最近的心情與沒說的話。超過字數先丟最舊的經歷。"""
        tag = lambda s: "開場前" if s == "起點" else s; gone = {n for _, m in hist for b in m["beliefs"] for n in b.get("取代", [])}
        bel = [(s, b) for s, m in hist for b in m["beliefs"] if b["號"] not in gone]; view = collections.OrderedDict()
        for s, m in hist:
            for t in m["toward"]: view[t["whom"]] = (s, t)
        note = lambda b: "（" + "，".join(x for x in [f"聽{b['told_by']}說的" if b["source"] == "聽人說" and b["told_by"] else b["source"] if b["source"] != "本來就知道" else "", {"錯": "其實不對，他自己不知道", "還看不出來": "是不是真的還不知道"}.get(b["truth"], ""), "起疑中" if b["status"] == "起疑" else ""] if x) + "）"
        went = [f"[{tag(s)}] {m['did']}" for s, m in hist if m["did"]]; mem = [f"[{tag(s)}] {r['what']}" for s, m in hist for r in m["memories"]]; uns = [f"[{tag(s)}] {r['what']}" for s, m in hist[-3:] for r in m["unsaid"]]; mood = next((f"[{tag(s)}] {m['mood']['what']}" for s, m in reversed(hist) if m.get("mood") and m["mood"]["what"]), "")
        def build():
            o = [f"〈{who}〉"]
            if went: o += ["  經歷過：" + " ".join(went)]
            if mem: o += ["  記得（他記得的樣子）：" + "；".join(mem)]
            if bel: o += ["  現在相信："] + [f"    ・{b['號'] + ' ' if ids else ''}[{tag(s)}] {b['content']}{note(b).replace('（）', '')}" for s, b in bel]
            if view: o += ["  怎麼看："] + [f"    ・對{w}：{t['view']}（從 {tag(s)} 起；{t['why']}）" for w, (s, t) in view.items()]
            if mood: o += ["  最近的狀態：" + mood]
            if uns: o += ["  沒說出口的：" + "；".join(uns)]
            return "\n".join(o)
        while len(build()) > cap and (len(went) > 2 or len(mem) > 3): (went if len(went) > 2 else mem).pop(0)
        return build()

    def minds(self, pid, st, sid=None, names=None, own=False, ids=False, cap=None):
        h = self.mind_history(pid, st, sid, own); pick = {w: x for w, x in h.items() if names is None or any(w in n or n in w for n in names)}
        if not pick: return ("角色檔", "")
        cap = cap or self.cfg["角色檔上限_字"]
        return ("角色檔", "\n".join(self.mind_text(w, x, max(500, cap // len(pick)), ids) for w, x in pick.items()))

    def do_mind(self, pid, sid):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); text = self.text(pid, st, sid); names = [c["name"] for c in self.y(P + "設定.yaml")["characters"]]; old = self.y(self.mp(pid, sid)); t = self.norm(text)
        rows = lambda v: [r for m in v["items"] for r in self.mind_quotes(m)]
        v, _ = self.quoted("角色記錄員", [("主要人物名單", "、".join(names)), ("這一場之前，各人的角色檔", self.minds(pid, st, sid, ids=True, cap=12000)[1]), ("這一場的視角", self.card(pid, sid).get("pov", "")), ("正文", text), ("這次要交的", MIND_ASK["記錄"])], PEOPLE_SCHEMA["角色記錄"], sid, rows, lambda r: self.norm(r["quote"]) in t and len(self.norm(r["quote"])) >= 3)
        have = {self.norm(b["quote"]): b["號"] for m in old.get("items", []) for b in m["beliefs"] if b.get("quote")}; top = max([int(n.split("-")[1]) for n in have.values()] + [old.get("末號", 0)]); out, drop = [], []
        good = lambda r: len(self.norm(r["quote"])) >= 3 and self.norm(r["quote"]) in t
        for m in v["items"]:
            w = next((n for n in names if m["who"] in n or n in m["who"]), None)
            if not w: drop.append({"who": m["who"], "因": "不在主要人物名單"}); continue
            m["who"] = w; drop += [r for r in self.mind_quotes(m) if not good(r)]; m["mood"] = m["mood"] if good(m["mood"]) else None
            for k in ("memories", "beliefs", "toward", "unsaid"): m[k] = [r for r in m[k] if good(r)]
            for b in m["beliefs"]:
                n = have.get(self.norm(b["quote"]))      # 重抽時同一句沿用舊編號，後面的場才對得到
                if not n or any(b2.get("號") == n for m2 in out + [m] for b2 in m2["beliefs"]): top += 1; n = f"{sid}-{top}"
                b["號"] = n; b["取代"] = [x for y in b.pop("replaces") for x in re.findall(r"(?:起點|S\d{3,})-\d+", y) if x != n]
            out.append(m)
        self.wy(self.mp(pid, sid), {"依據版本": st["場"][sid]["版"], "末號": top, "items": out, "剔除": drop}); self.mind_page(pid, st)

    @staticmethod
    def mind_quotes(m): return [r for k in ("memories", "beliefs", "toward", "unsaid") for r in m[k]] + ([m["mood"]] if m.get("mood") else [])

    @staticmethod
    def mind_rows(d):
        """給對帳用：每一筆寫成一句，附上所在的清單，才能就地改或刪。"""
        out = []
        for m in d.get("items", []):
            if m["did"]: out.append((f"{m['who']}經歷：{m['did']}", [], m, "did"))
            for k, z, f in (("memories", "記得", "what"), ("beliefs", "相信", "content"), ("toward", "看法", "view"), ("unsaid", "沒說出口", "what")):
                out += [(f"{m['who']}{z}{'（對' + r['whom'] + '）' if k == 'toward' else ''}：{r[f]}", m[k], r, f) for r in m[k]]
        return out

    # ---------- 給作者看 ----------
    def mind_page(self, pid, st):
        h = self.mind_history(pid, st); o = ["# 角色", "", "每個人自己的版本：他經歷過什麼、記得什麼、相信什麼（信錯的會註明）、怎麼看別人。兩個人對同一件事可以記得不一樣。要改直接在收件匣說。", ""]; sp = lambda s: "開場前" if s == "起點" else self.spot(st, s)
        for w, x in h.items():
            o += [f"## {w}", ""]; gone = {n: s for s, m in x for b in m["beliefs"] for n in b.get("取代", [])}
            went = [(s, m["did"]) for s, m in x if m["did"]]; mem = [(s, r["what"]) for s, m in x for r in m["memories"]]
            if went: o += ["### 經歷", "", *(f"- {sp(s)}　{t}" for s, t in went), ""]
            if mem: o += ["### 記得的事", "", *(f"- {sp(s)}　{t}" for s, t in mem), ""]
            b = [(s, r) for s, m in x for r in m["beliefs"]]
            if b: o += ["### 相信的事", "", *(f"- {sp(s)}　{'~~' + r['content'] + '~~' if r['號'] in gone else r['content']}" + "".join(f"　{z}" for z in [{"聽人說": f"聽{r['told_by']}說", "自己推的": "自己推的", "親眼看到": "親眼看到"}.get(r["source"], ""), {"錯": "**其實不對**"}.get(r["truth"], ""), f"（到{sp(gone[r['號']])}不再這樣想）" if r["號"] in gone else ""] if z) for s, r in b), ""]
            g = collections.OrderedDict()
            for s, m in x:
                for r in m["toward"]: g.setdefault(r["whom"], []).append((s, r))
            if g: o += ["### 怎麼看自己和別人", ""] + [l for k, v in g.items() for l in [f"- 對{k}", *(f"  - {sp(s)}　{r['view']}（{r['why']}）" for s, r in v)]] + [""]
            md = [(s, m["mood"]["what"]) for s, m in x if m.get("mood")]
            if md: o += ["### 心情與身體", "", *(f"- {sp(s)}　{t}" for s, t in md), ""]
            u = [(s, r["what"]) for s, m in x for r in m["unsaid"]]
            if u: o += ["### 沒說出口的", "", *(f"- {sp(s)}　{t}" for s, t in u), ""]
        self.wr(f"作者/審閱/{pid}-角色.md", "\n".join(o) + "\n")
