"""劇情密度：先列清單、再數。讀的人列出這一場改變了什麼、要讀者新記住什麼，數字由程式算；作者用話調整，系統換成每千字的目標。

目標存在 作品.yaml 的「密度」。沒有設定目標時只量、不改。
"""
import re
from concurrent.futures import ThreadPoolExecutor

S = lambda **p: {"type": "object", "properties": p, "required": list(p), "additionalProperties": False}
T = {"type": "string"}
L = lambda x: {"type": "array", "items": x}
E = lambda *v: {"type": "string", "enum": list(v)}
DENSITY_SCHEMA = {"密度": S(scenes=L(S(scene=T, before=T, after=T, changes=L(S(what=T, quote=T)), info=L(S(what=T, quote=T, needed=E("之後用得到", "只在當場有用", "拿掉也看得懂"))), threads=L(T), crowded=S(quote=T, why=T), room=L(S(quote=T, what=T)))))}
DENSITY_ASK = """逐場列清單，不要打分數。
- before、after：這一場開始和結束時，局面各是什麼樣子，各一句。
- changes：讓讀者必須更新理解、而且會影響後面的變化：目標、局勢、選擇、關係、承諾、風險、誰知道了什麼。連續幾個動作完成同一件事算一項；沒有出現、沒有說出口、一句隨口的承諾，只要改變了局面也算。
- info：讀者要新記住的東西：新的人名、地名、數字、規則、過去的事、關係、專有名詞。同一樣東西的幾個面向合成一項，已經在前面的場出現過的不算。
- threads：這一場有戲的線，一線一個短名。
- crowded：最擠的一處，為什麼擠。不擠就留空字串。
- room：沒有推動劇情、但讓人物有時間反應、閒聊、做自己事的段落。
每一筆的 quote 逐字抄自那一場，8 到 40 字。"""
AXES = {"變化": "changes", "新資訊": "info", "線": "threads"}
STEP = {"少很多": 0.5, "少一點": 0.7, "不變": 1.0, "多一點": 1.35, "多很多": 1.8}


class Density:
    def do_density(self, pid, ch):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); self.measure(pid, st, [s for s in st["順序"] if st["場"][s]["章"] == ch and st["場"][s]["版"]]); self.wy(P + "進度.yaml", st)

    def density_due(self, pid, st):
        """每章寫完量一次；作者設了目標的，改過之後要再量。只量，不會因為數字自動改稿。"""
        goal = self.y(f"作品/{pid}/作品.yaml").get("密度")
        for ch in st["章"]:
            ids = [s for s in st["順序"] if st["場"][s]["章"] == ch]
            if ids and all(st["場"][s]["狀態"] == "完成" and not st["場"][s].get("待重驗") for s in ids) and any(("密度" not in st["場"][s]) or goal and st["場"][s]["密度"]["版"] != st["場"][s]["版"] for s in ids): return ch
        return None

    def measure(self, pid, st, ids):
        """量這幾場；同一版已經量過就不再花錢。結果進 st['場'][s]['密度']，清單另存。"""
        todo = [s for s in ids if st["場"][s].get("密度", {}).get("版") != st["場"][s]["版"]]
        if not todo: return
        def one(sid):      # 一次只給一場：幾場一起量，模型每場會少列將近一半，和單獨量的數字比不起來
            before = "\n".join(f"{s}：{self.y(f'作品/{pid}/帳本/{s}.yaml').get('summary', '')}" for s in self.before(st, sid) if st["場"][s]["版"])
            v = self.call("密度員", [("前面的情節（已經出現過的不算新資訊）", before), ("正文", self.marked(pid, st, [sid])), ("這次要交的", DENSITY_ASK)], DENSITY_SCHEMA["密度"], f"密度 {sid}")[0]["scenes"]
            return next((x for x in v if x["scene"] == sid), v[0] if v else None)
        with ThreadPoolExecutor(self.cfg["平行數"]) as ex: got = list(ex.map(one, todo))
        for sid, x in zip(todo, got):
            if not x: continue
            text = self.text(pid, st, sid); t = self.norm(text); real = lambda r: len(self.norm(r["quote"])) >= 3 and self.norm(r["quote"]) in t
            for k in ("changes", "info", "room"): x[k] = [r for r in x[k] if real(r)]
            st["場"][sid]["密度"] = {"版": st["場"][sid]["版"], "千字": max(0.1, round(self.size(text) / 1000, 1)), **{a: len(x[k]) for a, k in AXES.items()}}; self.wy(f"作品/{pid}/審核/密度-{sid}.yaml", {"版": st["場"][sid]["版"], **x, "scene": sid})

    def rates(self, st, ids=None):
        """每千字幾項；線是每場幾條。幾場合起來算，不平均平均數。"""
        d = [st["場"][s]["密度"] for s in (ids or st["順序"]) if s in st["場"] and "密度" in st["場"][s]]; n = sum(x["千字"] for x in d)
        return {"變化": round(sum(x["變化"] for x in d) / n, 2), "新資訊": round(sum(x["新資訊"] for x in d) / n, 2), "線": round(sum(x["線"] for x in d) / len(d), 1)} if n else {}

    def density_block(self, pid, st, sid=None):
        """給規劃師、寫手看的密度要求。作者沒設目標就只給規劃師前面實際量到的數字。"""
        g = self.y(f"作品/{pid}/作品.yaml").get("密度"); c = self.card(pid, sid) if sid else {}; own = c.get("密度")
        if sid:
            g = own or g
            if not g: return ("密度", "")
            q = self.quota(g, c)
            return ("密度", f"作者要的疏密，換算到這一場大約是：改變局面的事 {q[0]} 件上下，讀者要新記住的東西 {q[1]} 項以內，有戲的線 {q[2]} 條。" + ("其餘篇幅留給反應、閒聊和人物手上正在做的事。" if g["變化"] <= 1.5 else "這一場要緊湊，字數守住場景卡寫的範圍，同一件事不要反覆寫。") + "場景卡的事件若超過這個量，次要的一句帶過或不寫，在旁註說明。")
        rows = [f"{s}：{d['千字']} 千字，變化 {d['變化']}，新資訊 {d['新資訊']}，線 {d['線']}" for s in st["順序"] if (d := st["場"][s].get("密度"))]; r = self.rates(st)
        return ("密度", ((f"作者要的疏密（每千字）：改變局面的事 {g['變化']} 件、讀者要新記住的東西 {g['新資訊']} 項；每場有戲的線約 {g['線']} 條。安排場景時照這個量，裝不下的移到後面的場或章，不要硬塞。\n" if g else "") + ("前面各場實際寫出來的：\n" + "\n".join(rows) + f"\n合計每千字：變化 {r['變化']}，新資訊 {r['新資訊']}" if rows else "")))

    @staticmethod
    def quota(g, card):
        """每千字的目標換成這一場的件數。"""
        n = [int(x) for x in re.findall(r"\d{3,5}", str(card.get("length", "")).replace(",", ""))]; k = sum(n[:2]) / len(n[:2]) / 1000 if n else 3
        return max(1, round(g["變化"] * k)), max(1, round(g["新資訊"] * k)), max(1, round(g["線"]))

    def plan_load(self, pid, st, ids):
        """開寫前數場景卡：計畫裡已經排了幾件事，和作者要的差多少。作者沒設目標就不數。回傳 (給規劃師看的清單, 有沒有差太多)。"""
        base = self.y(f"作品/{pid}/作品.yaml").get("密度"); want = {s: self.quota(g, self.card(pid, s)) for s in ids if (g := self.card(pid, s).get("密度") or base)}
        def one(s):
            v = self.call("密度員", [("前面的情節（已經出現過的不算新資訊）", "\n".join(f"{x}：{self.y(f'作品/{pid}/帳本/{x}.yaml').get('summary', '')}" for x in self.before(st, s) if st["場"][x]["版"])), ("正文", f"（這一場還沒寫，下面是計畫）\n〔{s}〕\n{self.card(pid, s)['happens']}"), ("這次要交的", DENSITY_ASK)], DENSITY_SCHEMA["密度"], f"密度 {s} 計畫")[0]["scenes"]
            return v[0] if v else {"changes": [], "info": []}
        with ThreadPoolExecutor(self.cfg["平行數"]) as ex: got = dict(zip(want, ex.map(one, want)))
        o, off = [], False
        for s, (a, b, _) in want.items():
            n = len(got[s]["changes"]); far = "超出" if n >= a + 2 and n > a * 1.25 else "不足" if n <= a - 2 and n < a * .75 else "合適"; off = off or far != "合適"
            o.append(f"{s}　{far}：改變局面的事排了 {n} 件，作者要的大約 {a} 件；要新記住的東西 {len(got[s]['info'])} 項，上限 {b} 項\n  " + "\n  ".join(f"{i}. {x['what']}" for i, x in enumerate(got[s]["changes"], 1)))
        return "\n".join(o), off

    def tune(self, pid, st, d, ref):
        """把作者的話換成目標。回傳（目標, 說明）。scenes 空＝整部作品往後都照這樣。"""
        ids = [s for s in (d["scenes"] or st["順序"]) if s in st["場"] and st["場"][s]["版"]]; base_ids = [s for s in ref if s in st["場"] and st["場"][s]["版"]] or ids
        if base_ids: self.measure(pid, st, base_ids)
        meta = self.y(f"作品/{pid}/作品.yaml"); own = meta.get("密度") if not ref and not d["scenes"] else None; now_ = own and {a: own[a] for a in ("變化", "新資訊", "線")} or self.rates(st, base_ids) or meta.get("密度") or {"變化": 1.2, "新資訊": 2.5, "線": 2}
        goal = {a: round(max(0.3, now_[a] * STEP[d[k]]), 2) for a, k in (("變化", "changes"), ("新資訊", "info"), ("線", "threads"))}; goal["線"] = max(1.0, goal["線"])
        if not d["scenes"]: meta["密度"] = {**goal, "依據": "、".join(ref) or "目前寫出來的平均"}; self.wy(f"作品/{pid}/作品.yaml", meta)
        else:
            for s in d["scenes"]:
                if s in st["場"]: c = self.card(pid, s); c["密度"] = goal; self.wy(f"作品/{pid}/規劃/場景/{s}.yaml", c)
        for x in st["順序"]:      # 還沒寫的場，卡片是照舊的步調排的，開寫前要重新校準
            if st["場"][x]["狀態"] == "待寫" and (not d["scenes"] or x in d["scenes"]) and st["場"][x]["章"] in st["已校準章"]: st["已校準章"].remove(st["場"][x]["章"])
        w = lambda r: f"每千字變化 {r['變化']}、新資訊 {r['新資訊']}，每場 {r['線']} 條線"
        return goal, f"密度：{'參照的段落' if ref else '原本'}是{w(now_)}；" + ("照這個當標準" if goal == now_ else f"調成{w(goal)}") + f"，用在{'、'.join(d['scenes']) or '之後要寫的所有場景'}。"

    def crowd(self, pid, st, ids):
        """給規劃師改規劃時看的清單：這幾場各裝了什麼，哪些可以拿掉或往後移。"""
        o = []
        for s in ids:
            x = self.y(f"作品/{pid}/審核/密度-{s}.yaml")
            if x: o.append(f"{s}：{x['before']} → {x['after']}\n  變化：" + "；".join(c["what"] for c in x["changes"]) + "\n  讀者要新記住的：" + "；".join(f"{c['what']}（{c['needed']}）" for c in x["info"]) + (f"\n  最擠的地方：「{x['crowded']['quote']}」{x['crowded']['why']}" if x["crowded"]["quote"] else ""))
        return "\n".join(o)
