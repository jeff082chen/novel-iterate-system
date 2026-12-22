"""設定集：世界與人物的完整設定，規劃時建立、每章寫完後依正文維護。

每個條目有一段基本內容，加上「到某一場為止」的現況。現況都附正文原句；原句不在了，那筆現況就自動失效。
交給角色時只給那一場之前已經成立的部分，所以回頭改前面的場景，不會讀到後面才發生的事。
"""
import re
from concurrent.futures import ThreadPoolExecutor

KINDS = ("地理", "歷史", "文化", "物理", "特殊設定", "組織", "用語", "人物")
S = lambda **p: {"type": "object", "properties": p, "required": list(p), "additionalProperties": False}
T, B = {"type": "string"}, {"type": "boolean"}
L = lambda x: {"type": "array", "items": x}
ENTRY = dict(name=T, kind={"type": "string", "enum": list(KINDS)}, keys=L(T), always=B, secret=B, body=T, links=L(S(to=T, how=T)))
BIBLE_SCHEMA = {
    "設定出題": S(questions=L(T)),
    "設定集": S(entries=L(S(**ENTRY)), decisions=L(S(claim=T, why=T, alternative=T, high_cost=B))),
    "設定維護": S(states=L(S(name=T, state=T, scene=T, quote=T)), new_entries=L(S(**ENTRY, scene=T, quote=T)),
                arcs=L(S(who=T, step=T, scene=T, quote=T)), rest_steps=L(S(who=T, steps=L(T), why=T)),
                conflicts=L(S(entry=T, scene=T, quote=T, note=T, fix={"type": "string", "enum": ["改正文", "改設定"]}, goal=T, body=T))),
}
BIBLE_CONFIG = {"設定考據題數": 3, "設定集上限_字": 6000, "設定集全文上限_字": 30000}
ASK = {
    "出題": "設定集要在寫作前先查資料。列出最多 {n} 題，依重要性排序，只問查到之後會改變設定的事：故事所在的真實地方有哪些去處、彼此怎麼走；時代、制度與行業的實際情形；取材的歷史、神話、信仰、科學或類型原本怎麼說。架空的部分改問現實中結構最像的那一個。每題寫成完全不提這部小說與人物也能查的獨立問題，帶上地區與年代，一題只問一件事。沒有值得查的就交空清單。",
    "建立": "建立設定集。先寫地理，再寫這部作品用得到的歷史、文化、物理、特殊設定、組織、用語，最後每個主要人物各一條，name 用「已定設定」裡的姓名。已定設定與已寫出的情節不可牴觸，只能補得更具體。影響全書的選擇列進 decisions，作者已經決定的不要列。",
    "維護": "這一章剛寫完或改過。對照設定集與正文，交出需要更新的部分。scene 填出處的場景編號，quote 逐字抄自那一場。states 的 name 只能填設定集已有的條目，state 寫到這一場為止的完整現況，會取代舊的那一段；正文新增而之後可能用到的地方、組織、人物、規矩，用 new_entries。arcs 只填這一章真的走到的步驟，step 逐字抄弧線裡的那一步。rest_steps 只在實際寫法讓後面的步驟不再合理時才填，列出還沒走到的步驟整段新內容。conflicts 只列正文違反設定集裡的規則、或正文前後說法不同的地方，entry 填相關條目的名稱。fix 選一種：設定當初寫得太細或沒料到，改了不影響力量的規則、作者要求過的事和別的場景，填改設定，body 寫這個條目改好後的整段基本內容；其餘填改正文，goal 寫正文要改成怎樣，body 留空。沒有就交空清單。",
}


class Bible:
    @staticmethod
    def bp(pid): return f"作品/{pid}/設定集.yaml"

    def no_bible(self, pid): return bool(self.y(f"作品/{pid}/設定.yaml").get("characters")) and not self.p(self.bp(pid)).exists()

    # ---------- 讀取：依場景取用 ----------
    def alive(self, pid, st, r):
        """一筆由正文得來的內容是否仍然成立：那一場還在，而且版本沒變或原句還在。"""
        if r["據"] == "計畫": return True
        sc = st["場"].get(r["據"])
        return bool(sc and sc["版"] and r["據"] in st["順序"] and (sc["版"] == r["版"] or self.norm(r["原句"]) in self.norm(self.text(pid, st, r["據"]))))

    def entries(self, pid, st, sid=None, own=False):
        """sid 之前（own 時含這一場）已經成立的條目，每條附上當時最新的現況；沒給 sid 就是目前為止全部。"""
        o = st["順序"]; ok = set(o) if sid is None else set(o[:o.index(sid) + own]); out = []
        for e in self.y(self.bp(pid)).get("條目", []):
            if e["起"]["據"] != "計畫" and not (e["起"]["據"] in ok and self.alive(pid, st, e["起"])): continue
            now = [r for r in e["現況"] if r["據"] in ok and self.alive(pid, st, r)]
            out.append({**e, "now": max(now, key=lambda r: o.index(r["據"])) if now else None})
        return out

    @staticmethod
    def entry_text(e, note=True):
        t = f"〔{e['kind']}〕{e['name']}{'（讀者還不知道，不可寫出）' if e['secret'] and note else ''}：{e['body'].strip()}"
        if e["links"]: t += "\n  " + ("相鄰與交通" if e["kind"] == "地理" else "相關") + "：" + "；".join(f"{x['to']}（{x['how']}）" for x in e["links"])
        return t + (f"\n  到 {e['now']['據']} 為止：{e['now']['內容'].strip()}" if e.get("now") else "")

    @staticmethod
    def hit(e, hay): return any(len(k) >= 2 and k in hay for k in [e["name"], *e["keys"]])

    def bible(self, pid, st, sid=None, own=False, full=False):
        """full：規劃與維護用的全文，含讀者還不知道的事。否則只挑這一場用得到的，其餘列名稱。"""
        if not self.p(self.bp(pid)).exists(): return ("設定集", "")
        es = self.entries(pid, st, sid, own); es = es if full else [e for e in es if not e["secret"]]
        if full or sid is None: rank = {e["name"]: (0 if e["always"] else 1) for e in es}; cap = self.cfg["設定集全文上限_字"]
        else:
            c = self.card(pid, sid); hay = self.card_text(pid, sid) + self.prev_text(pid, st, sid)[1][-3000:]; cap = self.cfg["設定集上限_字"]
            rank = {e["name"]: 0 if e["always"] or (e["kind"] == "人物" and any(n in e["name"] or e["name"] in n for n in c["present"])) else 1 for e in es if e["always"] or e["kind"] == "人物" and any(n in e["name"] or e["name"] in n for n in c["present"]) or self.hit(e, hay)}
            near = {x["to"] for e in es if e["name"] in rank and e["kind"] == "地理" and self.hit(e, c["where"]) for x in e["links"]}
            for e in es:
                if e["name"] in near: rank.setdefault(e["name"], 2)
        pick = [e for e in es if e["name"] in rank]; size = lambda: sum(len(self.entry_text(e)) for e in pick)
        while size() > cap and any(rank[e["name"]] for e in pick): pick.remove(max(reversed(pick), key=lambda e: rank[e["name"]]))
        rest = [f"{e['name']}（{e['kind']}）" for e in es if e not in pick]
        return ("設定集", "\n".join(self.entry_text(e) for e in pick) + ("\n其他條目（這裡只列名稱）：" + "、".join(rest) if rest else ""))

    def arcs(self, pid, st):
        out = []
        for a in self.y(f"作品/{pid}/規劃/全書.yaml").get("arcs", []):
            done = {r["步"]: r["據"] for r in a.get("到達", []) if self.alive(pid, st, r)}
            out.append(f"{a['who']}：{a['change']}\n" + "\n".join(f"  {'✓ ' + done[s] if s in done else '□'}　{s}" for s in a["steps"]))
        return ("人物弧線", "\n".join(out))

    def places(self, pid, st, sid):
        """這一場所在的地方，在更早的哪些場出現過。只認得出特定地方的條目，全書到處都是的大地名不算。"""
        if not self.p(self.bp(pid)).exists(): return set()
        where = {s: self.card(pid, s).get("where", "") for s in st["順序"]}; out = set()
        for e in self.y(self.bp(pid))["條目"]:
            if e["kind"] != "地理" or not self.hit(e, where[sid]): continue
            same = {s for s, w in where.items() if self.hit(e, w)}
            if len(same) <= max(3, len(where) // 2): out |= same
        return out

    # ---------- 建立 ----------
    def make_bible(self, pid, st, base, cur, dec):
        n = max(0, min(self.cfg["設定考據題數"], 8)); mats = ""
        done = "\n".join(f"{s}：{self.y(f'作品/{pid}/帳本/{s}.yaml').get('summary', '')}" for s in st["順序"] if st["場"][s]["版"]); ctx = base + [("已定設定", cur), ("已寫出的情節", done)]
        if n:
            qs = self.call("設定員", ctx + [("這次要交的", ASK["出題"].format(n=n))], BIBLE_SCHEMA["設定出題"], "設定出題")[0]["questions"][:n]
            with ThreadPoolExecutor(self.cfg["平行數"]) as ex: ans = list(ex.map(lambda x: self.lookup(pid, x[1], f"設定考據{x[0]+1}", "設定")[0], enumerate(qs)))
            mats = "\n\n".join(f"問：{q}\n（{a['verdict']}）{a['answer']}" + (f"\n適用：{a['valid_for']}" if a.get("valid_for") else "") for q, a in zip(qs, ans))
        v, _ = self.call("設定員", ctx + [("查到的資料（查無的不可當成事實）", mats), ("這次要交的", ASK["建立"])], BIBLE_SCHEMA["設定集"], "設定集")
        out = {}
        for e in v["entries"]: out.setdefault(e["name"], {**e, "起": {"據": "計畫"}, "現況": []})
        dec(v["decisions"]); self.save_bible(pid, st, {"條目": list(out.values()), "維護": {}})

    # ---------- 維護 ----------
    def upkeep_due(self, pid, st, changed=()):
        """寫完而從沒維護過的章；changed 列出的章，正文版本和上次維護時不同也算。"""
        if not self.p(self.bp(pid)).exists(): return None
        kept = self.y(self.bp(pid)).get("維護", {}); by = {}
        for s in st["順序"]: by.setdefault(st["場"][s]["章"], []).append(s)
        for ch, ids in by.items():
            if any(st["場"][s]["狀態"] != "完成" or st["場"][s].get("待重驗") for s in ids): continue
            if ch not in kept or (ch in changed and kept[ch] != {s: st["場"][s]["版"] for s in ids}): return ch
        return None

    def do_upkeep(self, pid, ch):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); b = self.y(self.bp(pid)); ids = [s for s in st["順序"] if st["場"][s]["章"] == ch]
        gone = []      # 依據的原句已經不在：直接拿掉，並告訴設定員，由它決定要不要照新的正文補回來
        for e in b["條目"]:
            bad = [r for r in e["現況"] if not self.alive(pid, st, r)]; gone += [f"{e['name']}（{r['據']}）：{r['內容']}" for r in bad]; e["現況"] = [r for r in e["現況"] if r not in bad]
        gone += [f"新增條目 {e['name']}：{e['body']}" for e in b["條目"] if not self.alive(pid, st, e["起"])]
        b["條目"] = [e for e in b["條目"] if self.alive(pid, st, e["起"])]; self.wy(self.bp(pid), b)
        v, _ = self.call("設定員", [("作者規則", self.rules(pid)), self.bible(pid, st, full=True), self.arcs(pid, st), ("依據已經消失的內容", "\n".join(gone)), ("這一章的正文", self.marked(pid, st, ids)), ("這次要交的", ASK["維護"])], BIBLE_SCHEMA["設定維護"], f"設定維護 {ch}")
        by = {e["name"]: e for e in b["條目"]}; drop = []
        good = lambda x: x["scene"] in ids and len(self.norm(x["quote"])) >= 3 and self.norm(x["quote"]) in self.norm(self.text(pid, st, x["scene"]))
        src = lambda x: {"據": x["scene"], "版": st["場"][x["scene"]]["版"], "原句": x["quote"]}
        for x in v["new_entries"]:
            if not good(x): drop.append(x); continue
            if x["name"] in by: v["states"].append({"name": x["name"], "state": x["body"], "scene": x["scene"], "quote": x["quote"]}); continue
            by[x["name"]] = e = {**{k: x[k] for k in ENTRY}, "起": src(x), "現況": []}; b["條目"].append(e)
        for x in v["states"]:
            if x["name"] not in by or not good(x): drop.append(x); continue
            e = by[x["name"]]; e["現況"] = [r for r in e["現況"] if r["據"] != x["scene"]] + [{**src(x), "內容": x["state"]}]
        plan = self.y(P + "規劃/全書.yaml"); A = {a["who"]: a for a in plan.get("arcs", [])}
        for a in A.values(): a["到達"] = [r for r in a.get("到達", []) if self.alive(pid, st, r) and r["據"] not in ids]      # 這一章的重新認定
        for x in v["arcs"]:
            a = A.get(x["who"]); step = next((s for s in (a or {}).get("steps", []) if self.norm(s) == self.norm(x["step"])), None)
            if not step or not good(x): drop.append(x); continue
            if all(r["步"] != step for r in a["到達"]): a["到達"].append({"步": step, **src(x)})
        for x in v["rest_steps"]:
            a = A.get(x["who"])
            if not a or not x["steps"]: drop.append(x); continue
            past = [s for s in a["steps"] if any(r["步"] == s for r in a["到達"])]; new = past + [s for s in x["steps"] if s not in past]
            if new != a["steps"]: a.setdefault("修訂", []).append({"章": ch, "原": a["steps"], "因": x["why"]}); a["steps"] = new
        for x in v["conflicts"]:
            if not good(x): drop.append(x); continue
            if x["fix"] == "改設定":      # 正文為準：直接改條目，不花錢去改沒有錯的正文
                e = by.get(x["entry"])
                if not e or not x["body"].strip(): drop.append(x); continue
                e.setdefault("修訂", []).append({"章": ch, "原": e["body"], "因": x["note"], **src(x)}); e["body"] = x["body"]; continue
            self.add_deep(st, "重讀", "結構", x["scene"], f"（吃書）{x['goal']}｜緣由：和設定集〈{x['entry']}〉不合：{x['note']}｜相關原句：{x['quote']}", f"設定{ch}")
        b["維護"][ch] = {s: st["場"][s]["版"] for s in ids}
        self.wy(P + "規劃/全書.yaml", plan); self.wy(P + "進度.yaml", st); self.wy(P + f"審核/設定維護-{ch}.yaml", {**v, "依據消失": gone, "剔除": drop}); self.save_bible(pid, st, b)

    def edit_bible(self, pid, st, ups, arcs):
        """作者要求的設定改動：整條重寫，並讓受影響的章在下次送審前重新維護。回傳給驗收員看的前後差異。"""
        b = self.y(self.bp(pid)); chg = []; ups = ups if b else []      # 還沒建立設定集時不必改，建立時會讀到作者規則
        for u in ups:
            old = next((e for e in b["條目"] if e["name"] == u["name"]), None); new = {**{k: u[k] for k in ENTRY}, "起": {"據": "計畫"}, "現況": []}
            chg.append({"對象": f"設定集 {u['name']}", "原": self.entry_text({**old, "now": (old["現況"] or [None])[-1]}, False) if old else "", "新": self.entry_text(new, False) + ("\n（由正文得來的現況已清空，下次維護時照新的正文重寫，不是遺漏）" if old and old["現況"] else "")})
            if old:
                b["條目"][b["條目"].index(old)] = new
                for r in old["現況"] + [old["起"]]:
                    if r["據"] in st["場"]: b["維護"].pop(st["場"][r["據"]]["章"], None)
            else: b["條目"].append(new)
        plan = self.y(f"作品/{pid}/規劃/全書.yaml")
        for u in arcs:
            a = next((a for a in plan.get("arcs", []) if a["who"] == u["who"]), None)
            chg.append({"對象": f"人物弧線 {u['who']}", "原": {"change": a["change"], "steps": a["steps"]} if a else "", "新": {"change": u["change"], "steps": u["steps"]}})
            if a: a.update(change=u["change"], steps=u["steps"], 到達=[r for r in a.get("到達", []) if r["步"] in u["steps"]])
            elif plan: plan["arcs"].append(dict(u))
        if arcs and plan: self.wy(f"作品/{pid}/規劃/全書.yaml", plan)
        if ups: self.save_bible(pid, st, b)
        return chg

    # ---------- 給作者看 ----------
    def save_bible(self, pid, st, b):
        self.wy(self.bp(pid), b); es = self.entries(pid, st); o = ["# 設定集", "", "要改直接在收件匣說，不必改這個檔案。標「劇透」的是讀者或人物還不知道的事。", ""]
        geo = [e for e in es if e["kind"] == "地理"]; idx = {e["name"]: f"p{i}" for i, e in enumerate(geo)}; seen = set(); q = lambda t: t.replace('"', "＂").replace("|", "｜").replace("\n", " ")
        for k in KINDS:
            g = [e for e in es if e["kind"] == k]
            if not g: continue
            o += [f"## {k}", ""]
            if k == "地理":
                edge = []
                for e in geo:
                    for x in e["links"]:
                        if x["to"] in idx and frozenset((e["name"], x["to"])) not in seen: seen.add(frozenset((e["name"], x["to"]))); edge.append(f'  {idx[e["name"]]} ---|"{q(x["how"])}"| {idx[x["to"]]}')
                if edge: o += ["```mermaid", "flowchart LR", *[f'  {i}["{q(n)}"]' for n, i in idx.items()], *edge, "```", ""]
            for e in g:
                o += [f"### {e['name']}{'（劇透）' if e['secret'] else ''}", "", e["body"].strip(), ""]
                if e["links"]: o += ["- " + "\n- ".join(f"{x['to']}：{x['how']}" for x in e["links"]), ""]
                if e["now"]: o += [f"到 {e['now']['據']} 為止：{e['now']['內容'].strip()}", ""]
        a = self.arcs(pid, st)[1]
        if a: o += ["## 人物弧線（劇透）", "", "```text", a, "```", ""]
        self.wr(f"作者/審閱/{pid}-設定集.md", "\n".join(o))
