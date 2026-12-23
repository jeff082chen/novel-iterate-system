"""迭代引擎：稿子寫完之後，用不同鏡頭反覆讀、找機會、改、比較。勝出才採用；採用率決定下一輪看哪裡，連續空手就收斂。"""
import re, html, collections, subprocess, statistics
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse
from revisit import READ_CONFIG

S = lambda **p: {"type": "object", "properties": p, "required": list(p), "additionalProperties": False}
T = {"type": "string"}
L = lambda x: {"type": "array", "items": x}
E = lambda *v: {"type": "string", "enum": list(v)}
CH = L(S(scene=T, goal=T))
DEEP_SCHEMA = {
    "人物走樣": S(items=L(S(who=T, quote=T, basis=T, note=T))),
    "考據規劃": S(items=L(S(aspect=E("服裝", "用品道具", "地點動線", "天氣光線", "飲食", "職業手藝", "制度價格", "用語", "時代"),
                       state=E("已寫但沒有根據", "寫得籠統", "該寫卻沒寫"), quote=T, question=T, why=T, goal=T))),
    "重讀": S(items=L(S(type=E("可先埋", "沒下文", "太齊", "吃書", "人物", "節奏", "擴充"), quotes=L(T), note=T, changes=CH)), plan=L(S(act=E("砍", "長"), about=E("設定", "人物", "大綱"), what=T, why=T))),
    "風格": S(items=L(S(kind=E("敘述", "描寫", "對話"), drift_quote=T, model_quote=T, note=T, scene=T, goal=T))),
    "評論": S(verdict=E("會想一直讀", "讀得下去", "會放下"), why=T, curve=L(S(scene=T, pull=E("抓住", "普通", "想跳過"), moment=T)),
            ai_taste=L(S(quote=T, cause=T)), dull=L(S(quote=T, note=T)), best=L(T), changes=CH),
    "對標": S(prefer=E("甲", "乙", "平手"), why=T, gaps=L(S(leader=E("甲", "乙"), leader_quote=T, other_quote=T, effect=T, transferable=T))),
    "找對標": S(works=L(S(title=T, author=T, why_popular=T, evidence_url=T, read_url=T)), note=T),
}
# 鏡頭：角色、範圍、採用門檻。順序就是第一輪的順序：先動結構，再加材料，最後才統一風格
LENS = {"重讀": ("重讀編輯", "全書", "結構"), "評論": ("評論者", "篇", "觀感"), "考據": ("考據師", "場", "材料"),
        "對標": ("對標讀者", "章", "觀感"), "風格": ("風格校閱", "全書", "結構")}
DEEP_CONFIG = {"連續空手幾次就收斂": 2, "同一單位最多巡幾次": 12, "累積幾項採用就出新版": 6, "幾次採用後檢查漂移": 4, "全書重讀間隔_採用數": 3, "重讀視窗_字": 120000, "回訪間隔_天": 7, "回訪新增場上限": 2, **READ_CONFIG,
               "每場每輪考據題數": 2, "研究員單次上限_USD": 0.6, "對標作品數": 4, "找對標上限_USD": 2.0, "對標長度_字": 2500, "深化每日上限_USD": 0, "迭代額度比例": 0.9, "篇幅容許倍數": 1.3, "每場考據最多輪數": 3, "考據增幅上限": 0.08}


class Deep:
    # ---------- 決定下一個深化動作 ----------
    def done_scenes(self, st): return [s for s in st["順序"] if st["場"][s]["狀態"] == "完成"]

    def units(self, pid, st, lens):
        ids = self.done_scenes(st); scope = LENS[lens][1]
        if scope == "場": return {s: [s] for s in ids}
        if scope in ("章", "篇"):
            g = collections.OrderedDict()
            for s in st["順序"]: g.setdefault(st["場"][s][scope], []).append(s)
            return {k: v for k, v in g.items() if all(x in ids for x in v)}      # 整章／整篇寫完才看
        out, cur, n = {}, [], 0                                                 # 全書：太長就切成有重疊的視窗
        for s in ids:
            t = len(self.text(pid, st, s))
            if cur and n + t > self.cfg["重讀視窗_字"]: out[f"全書{len(out)+1}"] = cur; cur = cur[-2:]; n = sum(len(self.text(pid, st, x)) for x in cur)
            cur = cur + [s]; n += t
        if cur: out[f"全書{len(out)+1}"] = cur
        return out

    def due(self, pid, st, lens, unit, ids, first):
        r = st.setdefault("巡迴", {}).get(f"{lens}:{unit}")
        if not r or r["場數"] < len(ids): return True
        if lens == "對標" and not first and len(self.benchmarks(st)) > r.get("對照數", 99): return True      # 作者加了新的對照作品
        if lens == "重讀" and not first and self.cfg["回訪間隔_天"] and r.get("時間") and self.days_since(r["時間"]) >= self.cfg["回訪間隔_天"]: return True      # 就算已經收斂，隔一段時間還是從頭讀一次
        if first or r["次"] - r.get("重置於", 0) >= self.cfg["每場考據最多輪數" if lens == "考據" else "同一單位最多巡幾次"]: return False      # 一場戲值得查的東西有限；再查下去只是加細節
        changed = sum(st["場"][s].get("採用累計", 0) for s in ids) - r["當時採用"]
        need = self.cfg["全書重讀間隔_採用數"] if LENS[lens][1] == "全書" else 2
        return changed >= need or (r["空手"] < self.cfg["連續空手幾次就收斂"] and (changed or LENS[lens][1] != "全書" or r["次"] - r.get("重置於", 0) < 2))

    def revive(self, st):
        """作者給了新回饋：過去判定收斂的地方值得再看。"""
        for r in st.get("巡迴", {}).values(): r.update(空手=0, 重置於=r["次"])

    def rate(self, st, lens):
        x = [i for i in st.get("深化", []) if i["鏡頭"] == lens and i["狀態"] in ("採用", "未採用")]
        return (sum(i["狀態"] == "採用" and not i.get("拖累") for i in x) + 1) / (len(x) + 2)      # 當時贏了、整篇讀起來卻拖的，不算成果

    def next_deep(self, pid, st, first=False):
        if self.y("系統/狀態.yaml").get("深化", True) is False: return None          # 作者說暫停就全部停，包括送審前的第一輪
        cap = self.cfg["深化每日上限_USD"]
        if cap and not first and self.spent_today() >= cap: return None
        if sum(self.ledger()) >= self.cfg["月上限_USD"] * self.cfg["迭代額度比例"]: return None      # 留一份給寫新稿、送審前的補記與作者的指示，不讓迭代把它們卡住
        many = self.cfg["平行數"]
        if st.get("待生長"): return ("生長", pid, st["待生長"]["號"])
        if any(x.get("深化") and "結果" not in x for x in st.get("待查", [])): return ("深化考據", pid)
        batch = {}
        for x in st.get("深化", []):                      # 不同場景可以同時改；同一場一次只改一項
            near = {st["順序"][i] for b in batch for i in range(max(0, st["順序"].index(b) - 1), st["順序"].index(b) + 2) if i < len(st["順序"])}
            if x["狀態"] == "待做" and st["場"][x["場"]]["狀態"] == "完成" and x["場"] not in near and len(batch) < many: batch[x["場"]] = x["編號"]      # 相鄰場不同批，否則首尾會接著舊稿寫
        if batch: return ("深化", pid, "、".join(batch.values()))
        for s in self.done_scenes(st):
            if st["場"][s].get("未驗漂移", 0) >= self.cfg["幾次採用後檢查漂移"]: return ("漂移", pid, s)
        seen = lambda k: [r["次"] for u, r in st.get("巡迴", {}).items() if u.startswith(k + ":")]
        share = lambda k: self.rate(st, k) / (1 + sum(seen(k)) / max(1, len(self.units(pid, st, k))))    # 採用率除以平均已巡次數，避免贏最多的鏡頭獨占
        heavy = self.cfg.get("鏡頭比重", {})
        order = list(LENS) if first else sorted(LENS, key=lambda k: -share(k) * heavy.get(k, 1))
        for lens in order:
            us = self.units(pid, st, lens); us = dict(sorted(us.items(), key=lambda k: st.get("巡迴", {}).get(f"{lens}:{k[0]}", {}).get("次", 0)))      # 看過最少次的先，否則前面的場景會被一看再看
            for u, ids in us.items():
                if self.due(pid, st, lens, u, ids, first):
                    if lens == "對標":
                        if "對標" not in st or st["對標"] and not self.benchmarks(st): return ("找對標", pid)      # 原文檔不進版本庫，換機器後要重抓
                        if not self.benchmarks(st): break
                    if lens == "考據":
                        return ("考據規劃", pid, "、".join([k for k, v in us.items() if self.due(pid, st, lens, k, v, first)][:many]))
                    return ("巡迴", pid, lens, u)
        return None

    # ---------- 用一個鏡頭讀一次 ----------
    def marked(self, pid, st, ids): return "\n\n".join(f"〔{s}〕\n{self.text(pid, st, s)}" for s in ids)

    def past(self, st, lens, ids):
        return "\n".join(f"- {x['場']}：{x['目標'][:120]}（{x['狀態']}{'：' + x['理由'][:60] if x['狀態'] == '未採用' and x.get('理由') else ''}{'；但讀者讀整篇時覺得這裡拖：「' + x['拖累'][:40] + '」' if x.get('拖累') else ''}）" for x in st.get("深化", []) if x["鏡頭"] == lens and x["場"] in ids)[-4000:]

    def do_lens(self, pid, lens, unit):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); ids = self.units(pid, st, lens)[unit]; role, _, kind = LENS[lens]
        r = st.setdefault("巡迴", {}).setdefault(f"{lens}:{unit}", {"次": 0, "空手": 0}); n = r["次"]
        if r.get("場數", 0) < len(ids): r.update(重置於=n, 空手=0)          # 又寫了新場景，次數上限重新起算
        new = []; full = self.marked(pid, st, ids); past = ("這個鏡頭以前提過的", self.past(st, lens, ids))
        have = lambda q, t=full: len(self.norm(q)) >= 3 and self.norm(q) in self.norm(t)
        ask = lambda blocks, sch: self.call(role, blocks, DEEP_SCHEMA[sch], f"{lens}{unit}#{n+1}", sample=n)[0]
        if lens == "重讀":
            todo = "\n\n".join(f"{s}\n{self.card_text(pid, s)}" for s in st["順序"] if st["場"][s]["狀態"] == "待寫")
            loose = "\n".join(f"[{s}] {e['content']}" for s in ids for e in self.y(P + f"帳本/{s}.yaml").get("entries", []) if e["kind"] in ("承諾", "異狀"))
            table = self.track(pid, st); self.wr(P + "追蹤.md", "# 全書追蹤表\n\n每次回訪前由程式重算，會提到還沒寫到的事。\n\n" + table + "\n")
            rest = "\n".join(f"{s}：{self.y(P + f'帳本/{s}.yaml').get('summary', '')}" for s in self.done_scenes(st) if s not in ids)      # 書比一個視窗長：其餘各場給摘要，仍然追得到整部
            v = ask([("作者的構想", self.y(P + "作品.yaml").get("構想原文", "")), ("後面還沒寫的場景計畫", todo), ("帳本中的承諾與異狀", loose), *self.extra("重讀編輯", pid, st), self.bible(pid, st, full=True), self.arcs(pid, st), ("全書追蹤表", table), ("第一次讀的人卡住的地方", self.stuck_lines(pid, st, ids)), self.minds(pid, st, cap=8000), past, ("不在這次原文裡的場（摘要）", rest), ("到目前為止的正文", full)], "重讀")
            plan = [x for x in v["plan"] if x["what"].strip()]
            if plan: k = sum(1 for f in self.p("系統/指令").glob("I*.yaml") if self.y("系統/指令", f.name).get("來源") == "回訪") + 1; st["待生長"] = {"號": f"{k:03d}", "組": f"{lens}{unit}#{n+1}", "plan": plan}
            for s in ids: st["場"][s]["對照"] = self.seen_key(pid, st, s)      # 這次讀過，算對照過目前的設定與前文
            for i in v["items"]:
                good = [q for q in i["quotes"] if have(q)]
                if len(good) < (2 if i["type"] == "吃書" else 1): continue
                new += [(c["scene"], f"（{i['type']}）{c['goal']}｜緣由：{i['note']}｜相關原句：{'／'.join(good)}", "結構" if i["type"] != "擴充" else "觀感") for c in i["changes"]]
        elif lens == "風格":
            v = ask([("敘述聲音", self.rd(P + "聲音.md")), ("每場統計", self.style_stats(pid, st, ids)), past, ("全部正文", full)], "風格")
            new = [(i["scene"], f"（風格・{i['kind']}）{i['goal']}｜漂移處：「{i['drift_quote']}」｜靠攏的對照：「{i['model_quote']}」｜{i['note']}", kind) for i in v["items"] if have(i["drift_quote"]) and have(i["model_quote"])]
        elif lens == "評論":
            v = ask([("正文", full)], "評論"); new = [(c["scene"], f"（評論）{c['goal']}", kind) for c in v["changes"]]
            v["ai_taste"] = [x for x in v["ai_taste"] if have(x["quote"])]; v["dull"] = [x for x in v["dull"] if have(x["quote"])]
            self.wr(f"作者/審閱/{pid}-評論.md", self.critic_page(unit, n + 1, v))
        elif lens == "對標":
            b = self.benchmarks(st); w = b[n % len(b)]; ours = "\n\n".join(self.text(pid, st, s) for s in ids); k = self.cfg["對標長度_字"]
            cut = lambda t: t[:k].rsplit("\n", 1)[0] if len(t) > k else t
            theirs = cut(self.rd(f"共用/參考作品/原文/{w['檔']}")); side = "乙" if n % 2 else "甲"; m = cut(ours)
            v = ask([("甲", m if side == "甲" else theirs), ("乙", theirs if side == "甲" else m)], "對標"); v["我方"] = side; v["對照"] = w["title"]; r["對照數"] = len(b)
            for g in v["gaps"]:
                s = next((s for s in ids if have(g["other_quote"], self.text(pid, st, s))), None)
                if g["leader"] != side and s: new.append((s, f"（對標）{g['transferable']}｜目前這裡：「{g['other_quote']}」｜讀者少了什麼：{g['effect']}", kind))
        lost = [f"{s}：{g}" for s, g, _ in new if s not in st["場"]]
        if lost: v["沒有排進去的"] = lost; self.log(f"  ！{lens} {unit} 有 {len(lost)} 項認不出場景，沒有排進去")
        self.wy(P + f"審核/巡迴/{lens}-{unit}-{n+1}.yaml", v); grp = f"{lens}{unit}#{n+1}"
        if lens == "評論": self.blame(pid, st, ids, v); self.trim(pid, st, ids, grp, v["dull"])
        for s, g, k in new:
            if s in st["場"]: self.add_deep(st, lens, k, s, g, grp)
        r.update(次=n + 1, 空手=r["空手"] + 1, 場數=len(ids), 時間=self.stamp(), 當時採用=sum(st["場"][s].get("採用累計", 0) for s in ids)); self.wy(P + "進度.yaml", st)

    def do_planresearch(self, pid, units):
        """主動考據：不等寫手說不確定，逐場找出值得查、查了會讓場面更可信的東西。"""
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); units = units.split("、"); asked = "\n".join("- " + x["問題"] for x in st.get("待查", []))
        place = self.y(P + "設定.yaml")["setting"][:1500]

        def run(u):
            r = st.setdefault("巡迴", {}).setdefault(f"考據:{u}", {"次": 0, "空手": 0}); c = self.card(pid, u)
            return self.call("考據師", [("時空", f"{place}\n這一場：{c['when']}　{c['where']}"), self.bible(pid, st, u, own=True), ("在場人物", self.cast(pid, c["present"])), ("已經查過的問題", asked), ("這個鏡頭以前提過的", self.past(st, "考據", [u])), ("正文", self.text(pid, st, u))],
                             DEEP_SCHEMA["考據規劃"], f"考據{u}#{r['次']+1}", sample=r["次"])[0]
        with ThreadPoolExecutor(self.cfg["平行數"]) as ex: res = list(ex.map(run, units))
        for u, v in zip(units, res):
            r = st["巡迴"][f"考據:{u}"]; self.wy(P + f"審核/巡迴/考據-{u}-{r['次']+1}.yaml", v); t = self.norm(self.text(pid, st, u)); q = lambda x: len(self.norm(x)) >= 3 and self.norm(x) in t
            for i in v["items"][:self.cfg["每場每輪考據題數"]]:
                if (i["state"] != "該寫卻沒寫" and not q(i["quote"])) or any(i["question"] == x["問題"] for x in st.get("待查", [])): continue
                st.setdefault("待查", []).append({"場": u, "問題": i["question"], "深化": True, "面向": i["aspect"], "目標": i["goal"], "因": i["why"]})
            r.update(次=r["次"] + 1, 空手=r["空手"] + 1, 場數=1, 當時採用=st["場"][u].get("採用累計", 0))
        self.wy(P + "進度.yaml", st)

    def add_deep(self, st, lens, kind, sid, goal, grp, cards=()):
        d = st.setdefault("深化", [])
        if st["場"][sid]["版"]: d.append({"編號": f"X{len(d)+1:03d}", "鏡頭": lens, "類": kind, "場": sid, "目標": goal, "材料": list(cards), "組": grp, "狀態": "待做"})
        else: st.setdefault("寫前提醒", {}).setdefault(sid, []).append(goal)      # 還沒寫的場景：直接加進場景卡

    def note_sources(self, q, v):
        """把打開過、有支持結論的網域記進來源簿，下次同面向的問題先從這裡找。作者可以直接增刪。"""
        f = "共用/考據/來源簿.md"; t = self.rd(f) or "# 來源簿\n\n依面向記錄曾經查到答案的來源。可以手動增刪。\n"
        for x in v["sources"][:3]:
            h = urlparse(x["url"]).hostname or ""
            if h and h not in t: t += f"- {q['面向']}｜{h}｜{x['title'][:40]}｜{x['url']}\n"
        self.wr(f, t)

    def do_deepresearch(self, pid):
        """所有待查問題平行查；同一場的結果合成一次深化，避免一場戲被改五次。"""
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); qs = [x for x in st["待查"] if x.get("深化") and "結果" not in x][:self.cfg["平行數"] * 3]
        run = lambda q: self.lookup(pid, q["問題"], f"考據{q['場']}", q["面向"])
        with ThreadPoolExecutor(self.cfg["平行數"]) as ex: res = list(ex.map(run, qs))
        for q, (v, key) in zip(qs, res): self.note_sources(q, v); q.update(結果=v["verdict"] if v["sources"] else "查無", 卡=key)
        for sid in dict.fromkeys(q["場"] for q in qs):
            ok = [x for x in st["待查"] if x["場"] == sid and x.get("深化") and x.get("結果") not in (None, "查無") and not x.get("已排")]
            if any(x["場"] == sid and x.get("深化") and "結果" not in x for x in st["待查"]) or not ok: continue
            for x in ok: x["已排"] = True
            self.add_deep(st, "考據", "材料", sid, "（考據）從下列幾項中挑最能讓人看見這場戲的一到兩項，並修正與材料不符之處。以替換為主：用查到的事物換掉原稿籠統或錯的字句，放進人物此刻在意的事裡；不加操作步驟、尺寸、材質的說明：\n" + "\n".join(f"- {q['面向']}：{q['目標']}（{q['因']}）" for q in ok), f"考據{sid}", [q["卡"] for q in ok])
        self.wy(P + "進度.yaml", st)

    # ---------- 篇幅：每次小增補都可能勝出，累積起來就會超過作者要的長度 ----------
    @staticmethod
    def size(t): return len(re.sub(r"\s", "", t))

    def limit(self, pid, sid):
        n = [int(x) for x in re.findall(r"\d{3,5}", str(self.card(pid, sid).get("length", "")).replace(",", ""))]
        return int(max(n) * self.cfg["篇幅容許倍數"]) if n else 10 ** 9

    def blame(self, pid, st, ids, v):
        """一次改一場時贏了比較的東西，讀整篇時可能變成拖。讀者說拖或像機器的原句，往回找是哪一項改動寫進去的。"""
        for key, tag in (("dull", "拖累"), ("ai_taste", "拖累"), ("best", "亮點")):
            for e in v[key]:
                q = self.norm(e if isinstance(e, str) else e["quote"]).strip("「」")[:20]
                s = next((s for s in ids if len(q) >= 6 and q in self.norm(self.text(pid, st, s))), None)
                if not s: continue
                for x in st.get("深化", []):      # 改之前沒有這句、改之後有，才是它寫進去的
                    if x["場"] == s and x["狀態"] == "採用" and q in self.norm(self.text(pid, st, s, x["版"])) and q not in self.norm(self.text(pid, st, s, x["原版"])): x[tag] = q

    def trim(self, pid, st, ids, grp, dull=()):
        """超長的場，或讀者指名覺得拖的場，各排一項刪減。是否達成由程式量字數。"""
        for s in ids:
            t = self.norm(self.text(pid, st, s)); n, m = self.size(self.text(pid, st, s)), self.limit(pid, s); slow = [x["quote"] for x in dull if self.norm(x["quote"]) in t]; mine = [x for x in st.get("深化", []) if x["場"] == s and x.get("篇幅")]
            if any(x["狀態"] == "待做" for x in mine) or not slow and (n <= m or any(x["狀態"] == "未採用" for x in mine)): continue
            top = m if n > m else n - max(30, sum(map(self.size, slow)) // 2)
            why = f"這一場約 {n} 字，作者預定的是{self.card(pid, s)['length']}。" if n > m else ""
            self.add_deep(st, "評論", "結構", s, f"（篇幅）{why}刪到 {top} 字以內：" + (f"先刪讀者讀到會走神的地方（引文只是開頭，連同前後同樣性質的段落）：{'／'.join('「' + q + '」' for q in slow)}；再刪" if slow else "先刪") + "作用重複的鋪陳、解釋已經看得懂的事、沒有人物在用的細節。事件、伏筆與最有力的句子留著。", grp); st["深化"][-1]["篇幅"] = top

    # ---------- 改、比、採用 ----------
    def deep_blocks(self, pid, st, x):
        P = f"作品/{pid}/"; sid = x["場"]; sc = st["場"][sid]; c = self.card(pid, sid); o = st["順序"]; nx = next((s for s in o[o.index(sid) + 1:] if st["場"][s]["版"]), None)
        mats = "\n".join(f"- {k['問題']}\n  {k['answer']}（適用：{k['valid_for']}）" for k in (self.y(f"共用/考據/{m}.yaml") for m in x["材料"]))
        n, m = self.size(self.text(pid, st, sid)), self.limit(pid, sid); room = "" if m >= 10 ** 9 or x.get("篇幅") else f"\n\n篇幅：這一場預定{c['length']}，原稿約 {n} 字。" + (f"改完不得超過 {int(min(m, n * (1 + self.cfg['考據增幅上限']))) if x['鏡頭'] == '考據' else m} 字。" if n < m else "已經超過預定，改完不得比原稿長：要加東西，就先刪掉作用重複的段落。")
        undone = "\n".join("- " + y["目標"].split("｜")[0][:200] for y in st["深化"] if y["場"] == sid and y["狀態"] == "作者還原")
        return [("時空", self.world(pid)), self.bible(pid, st, sid, own=True), ("敘述聲音", self.rd(P + "聲音.md")), ("在場人物", self.cast(pid, c["present"])), ("帳本：已成立的事", self.facts(pid, st, sid, c["present"])), self.minds(pid, st, sid, c["present"]), *self.extra("深化者", pid, st, sid), ("作者撤回過的改動（不要再做同樣的事）", undone), ("前文的最後一段", self.prev_text(pid, st, sid)[1][-3000:]),
                ("下一場的開頭", self.text(pid, st, nx)[:800] if nx else ""), ("作者規則", self.rules(pid)), ("此時不能說破", c.get("must_not_reveal", "")), ("考據材料", mats), ("原稿", self.text(pid, st, sid)),
                ("必須保留", "\n".join("- " + k for k in [k for k in sc.get("保留", []) if self.norm(k) not in self.norm(x["目標"])] + sc.get("作者句", []))), ("目標", x["目標"] + room)]

    def changed_people(self, pid, sid, old, new):
        """比較的人偏愛會動腦、會耍嘴皮的版本。所以改贏了還要看：有沒有為了好看，把某個人寫成另一種人。"""
        v, _ = self.call("查核員", [("人物設定", self.cast(pid, self.card(pid, sid)["present"])), ("原稿", old), ("新版", new), ("這次要交的", "只看一件事：新版比起原稿，有沒有把某個人改得和人物設定相反，而文字裡沒有給原因。例如嚴肅的人忽然跟著耍嘴皮，直來直往的人忽然拐彎抹角，靠力氣或照步驟做事的人忽然想出奇招，自私的人忽然體貼。原稿就已經這樣的不算；設定沒寫的小地方、講話更好笑但還是同一種人，不算。quote 逐字抄新版，basis 抄設定。沒有就交空清單。")], DEEP_SCHEMA["人物走樣"], f"人物走樣 {sid}{self.sha(new)[:6]}")
        t = self.norm(new); return [x for x in v["items"] if self.norm(x["quote"]) and self.norm(x["quote"]) in t]

    def do_deep(self, pid, xids):
        """平行改多場、平行比較；結果回來後再依序寫入狀態。"""
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); xs = [i for i in st["深化"] if i["編號"] in xids.split("、")]

        def run(x):
            b = self.deep_blocks(pid, st, x); r, _ = self.call("深化者", b, None, f"{x['場']} {x['編號']}"); new = self.tagged(r, "正文"); old = self.text(pid, st, x["場"])
            if self.norm(new) == self.norm(old): return self.sha(str(b)), old, new, self.tagged(r, "回應"), None
            a, b_, m = self.size(old), self.size(new), self.limit(pid, x["場"])
            top = (m if x["篇幅"] is True else x["篇幅"]) if x.get("篇幅") else max(a, min(m, a * (1 + self.cfg["考據增幅上限"]))) if x["鏡頭"] == "考據" else max(a, m)
            if b_ > top * 1.03: return self.sha(str(b)), old, new, self.tagged(r, "回應"), ("超長", f"改後約 {b_} 字，超過篇幅上限 {int(top)} 字，沒有送去比較", {})
            w, why, d = self.duel(pid, st, x["場"], old, new, "")          # 盲比：評審若知道目標，「達成目標」會冒充「更好看」
            if x.get("篇幅"): d["達成檢查"] = "已解決"                      # 字數由程式量
            elif w == "平手" and x["類"] != "觀感":                           # 看不出優劣時，才另外問目標有沒有達成
                g = self.call("評比者", self.pack("評比者", pid, st, x["場"], a=old, b=new, goals=x["目標"]), self.SCHEMA["評比"], f"{x['場']} {x['編號']}達成檢查")[0]; d["達成檢查"] = g["solved_b"]
            if w == "新" or d.get("達成檢查") == "已解決": d["人物走樣"] = self.changed_people(pid, x["場"], old, new)
            return self.sha(str(b)), old, new, self.tagged(r, "回應"), (w, why, d)
        with ThreadPoolExecutor(self.cfg["平行數"]) as ex: res = list(ex.map(run, xs))
        for x, (k, *_) in zip(xs, res): self.fresh(lambda: self.deep_blocks(pid, st, x), k)
        for x, (_, old, new, note, dl) in zip(xs, res):
            sid = x["場"]; sc = st["場"][sid]
            if not dl: x.update(狀態="未採用", 理由="改稿者認為照做會變差，交回原稿"); continue
            w, why, d = dl; solved = d.get("達成檢查") == "已解決"
            odd = d.get("人物走樣") or []
            if odd: why = "把人改得不像他：" + "；".join(f"{y['who']}，{y['note']}" for y in odd)
            take = not odd and not self.broke(sc, new) and (w == "新" or w == "平手" and solved and x["類"] != "觀感")      # 觀感類一定要贏；結構與材料類打平且達成目標即可
            x["原版"] = sc["版"]; v = self.save_version(pid, st, sid, new, note, "完成", adopt=take, why=x["編號"]); x.update(狀態="採用" if take else "未採用", 版=v, 勝出=w == "新", 理由=why[:300])
            self.wy(P + f"審核/{sid}-深化-{x['編號']}.yaml", {"採用": take, "結果": w, **d, "未保住的句子": [q for q in sc.get("保留", []) if self.norm(q) not in self.norm(new)], "目標": x["目標"]})
            if not take: continue
            sc.update(未驗漂移=sc.get("未驗漂移", 0) + 1, 改輪=0, 待重驗=True, 保留=[q for q in sc.get("保留", []) if self.norm(q) in self.norm(new)])
            a = st["篇"][sc["篇"]]; a["未送採用"] = a.get("未送採用", 0) + 1
            if w != "新": continue
            sc["採用累計"] = sc.get("採用累計", 0) + 1        # 只有真的勝出才算進展，平手採用不算，否則永遠不會收斂
            for u in st.get("巡迴", {}):
                if x["組"].split("#")[0] == u.replace(":", ""): st["巡迴"][u]["空手"] = 0
        for sid in {x["場"] for x in xs}:                     # 這一場沒有其他待改項目了，才統一複核並重抽帳本
            if st["場"][sid].get("待重驗") and not any(y["場"] == sid and y["狀態"] == "待做" for y in st["深化"]): st["場"][sid].pop("待重驗"); st["場"][sid]["狀態"] = "待複核"
        self.wy(P + "進度.yaml", st)

    def do_drift(self, pid, sid):
        """每次都小勝，累積起來仍可能變差。隔幾次採用就拿現行版和基準版直接比。"""
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); sc = st["場"][sid]; base = sc.get("基準版", 1); w, why, d = self.duel(pid, st, sid, self.text(pid, st, sid, base), self.text(pid, st, sid), "")
        self.wy(P + f"審核/{sid}-漂移-v{base}對v{sc['版']}.yaml", {"基準版": base, "現行版": sc["版"], "採用": w != "舊", "結果": w, **d})
        if w == "舊" and self.broke(sc, self.text(pid, st, sid, base)): self.log(f"  漂移：{sid} 的舊版沒有作者留下的句子，不退回"); w = "作者句在新版"
        if w == "舊":
            for x in st.get("深化", []):
                if x["場"] == sid and x["狀態"] == "採用" and x["版"] > base: x.update(**({"狀態": "待做", "重排": True} if (x["類"] == "材料" or "（吃書）" in x["目標"]) and not x.get("重排") else {"狀態": "未採用", "理由": "漂移檢查退回"}))      # 事實更正不能跟著不見，重排一次
            sc.update(版=base, 狀態="待入帳"); self.log(f"  漂移：{sid} 退回 v{base}")
        else: sc["基準版"] = sc["版"]
        sc["未驗漂移"] = 0; self.wy(P + "進度.yaml", st)

    # ---------- 對標材料 ----------
    def benchmarks(self, st):
        have = {f.name for f in self.p("共用/參考作品/原文").glob("*.txt")}
        listed = [w for w in st.get("對標", []) if w["檔"] in have]
        return listed + [{"title": f[:-4], "檔": f} for f in sorted(have) if f.startswith("作者提供-")]

    def do_findbench(self, pid):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); m = self.y(P + "作品.yaml"); n = self.cfg["對標作品數"]
        kind = m.get("對標類型") or "、".join(m["類型"]) or "以繁體中文寫成的長篇小說"
        v, _ = self.call("研究員", [("問題", f"找出 {n + 3} 部受讀者歡迎的小說，類型接近：{kind}。受歡迎要有依據（獎項、銷量、點閱或改編）。每部都要有任何人不必登入就能讀到正文段落的合法網址（作者或出版社公開的試閱、連載平台免費章節、公版全文），read_url 必須是你實際打開並確認看得到小說正文的那一頁，不是書籍介紹。這幾部至少分散在三個不同的網站：有些網站你打得開，程式卻抓不到。\n可能的來源：連載平台的免費章節（鏡文學、KadoKado 角角者、POPO 原創等）、出版社官網或博客來商品頁的試閱與內容連載、媒體書摘（Openbook、鏡週刊、關鍵評論網等）、公版全文。盡量涵蓋不同寫法：至少一半是讀者多、節奏快的通俗或網路小說，其餘可以是獲獎作品。\n這一題例外，可以搜尋十二次、打開二十頁。")],
                         DEEP_SCHEMA["找對標"], "找對標", tools="WebSearch,WebFetch", cap=self.cfg["找對標上限_USD"]); ok = []
        for i, w in enumerate(v["works"], 1):
            t = self.fetch_text(w["read_url"]); w["取得字數"] = len(t); w["檔"] = f"{pid}-{i}.txt"
            if len(t) >= 800 and len(ok) < n: self.p("共用/參考作品/原文").mkdir(parents=True, exist_ok=True); self.p("共用/參考作品/原文", w["檔"]).write_text(t); ok.append(w)
        self.wy(f"共用/參考作品/{pid}-對標書目.yaml", {"查閱日": self.today(), "可用": ok, "全部": v["works"], "說明": v["note"]}); st["對標"] = ok; self.wy(P + "進度.yaml", st)

    @staticmethod
    def fetch_text(url):
        """只抓公開網頁的正文段落，存在不進版本庫的位置，只給對標讀者看。"""
        h = urlparse(url)
        if h.scheme != "https" or not h.hostname or re.fullmatch(r"[\d.:]+|localhost", h.hostname) or "." not in h.hostname: return ""
        r = subprocess.run(["curl", "-sL", "--proto", "=https", "--proto-redir", "=https", "--max-time", "20", "--max-filesize", "3000000", "-A", "Mozilla/5.0", "--", url], capture_output=True)
        t = re.sub(r"(?is)<(script|style|nav|header|footer)[^>]*>.*?</\1>", "", r.stdout.decode("utf-8", "ignore")); t = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", t)))
        ls = [l.strip() for l in t.split("\n")]; good = [len(re.findall(r"[\u4e00-\u9fff]", l)) >= 8 and re.search(r"[。！？」…，]", l) for l in ls]; best, cur, gap = [], [], 0
        for l, g in zip(ls, good):       # 取最長的一段連續內文，避開選單與推薦清單
            if g: cur.append(l); gap = 0
            elif l: gap += 1
            if gap > 3:
                if sum(map(len, cur)) > sum(map(len, best)): best = cur
                cur, gap = [], 0
        if sum(map(len, cur)) > sum(map(len, best)): best = cur
        return "\n\n".join(best)[:12000]

    # ---------- 統計與給作者看的頁面 ----------
    def style_stats(self, pid, st, ids):
        rows = ["場景｜字數｜平均句長｜句長標準差｜對話占比｜平均段長｜每千字比喻｜每千字破折號｜結尾句"]
        for s in ids:
            t = self.text(pid, st, s); sen = [len(self.norm(x)) for x in re.split(r"[。！？]", t) if self.norm(x)]; dia = sum(map(len, re.findall(r"「[^」]*」", t))); ps = [p for p in t.split("\n") if p.strip()]; n = len(self.norm(t)) or 1; per = lambda r: round(len(re.findall(r, t)) * 1000 / n, 1)
            rows.append(f"{s}｜{n}｜{statistics.mean(sen):.0f}｜{statistics.pstdev(sen):.0f}｜{dia/len(t):.0%}｜{len(t)/len(ps):.0f}｜{per(r'像是|好像|彷彿|宛如|如同|像[^。，]{1,12}(?:一樣|似的)')}｜{per('——')}｜{re.split(r'(?<=[。！？」])', ps[-1].strip())[-2:][0][-40:]}")
        return "\n".join(rows) + "\n跨場重複字串：" + "；".join(self.repeats({s: self.text(pid, st, s) for s in ids})[:15])

    def critic_page(self, unit, n, v):
        q = lambda xs, k: "\n".join(f"- 「{x['quote']}」\n  {x[k]}" for x in xs) or "無"
        return (f"# 獨立評論者讀後（{unit} 第 {n} 次）\n\n結論：{v['verdict']}\n\n{v['why']}\n\n## 注意力\n\n" + "\n".join(f"- {c['scene']}　{c['pull']}　{c['moment']}" for c in v["curve"])
                + f"\n\n## 像機器寫的地方\n\n{q(v['ai_taste'], 'cause')}\n\n## 乏味的地方\n\n{q(v['dull'], 'note')}\n\n## 最好的地方\n\n" + "\n".join("- " + b for b in v["best"]) + "\n\n## 提出的改動\n\n" + ("\n".join(f"- {c['scene']}　{c['goal']}" for c in v["changes"]) or "無") + "\n")

    def iter_page(self, pid, st):
        xs = [x for x in st.get("深化", []) if x["狀態"] != "待做"]; o = [f"# 迭代紀錄", "", f"提出並試改 {len(xs)} 項，採用 {sum(x['狀態']=='採用' for x in xs)} 項。沒有在匿名比較中勝出的都沒有採用。", ""]
        for l in LENS:
            y = [x for x in xs if x["鏡頭"] == l]; o.append(f"- {l}：試 {len(y)}，採用 {sum(x['狀態']=='採用' for x in y)}（其中 {sum(bool(x.get('拖累')) for x in y)} 項事後被讀者指為拖），已巡 {sum(r['次'] for k, r in st.get('巡迴', {}).items() if k.startswith(l))} 次")
        ok = set(self.seen(pid, st)) if self.y(f"作品/{pid}/作品.yaml").get("劇透", "不劇透") == "不劇透" else set(st["場"])
        for x in xs[::-1][:30]:
            if x["場"] not in ok: o += ["", f"## {x['編號']} {self.spot(st, x['場']) if x['場'] in st['順序'] else x['場']} {x['鏡頭']}　{x['狀態']}", "", "這一場你還沒讀到，內容先不寫。說「讀到 第幾章」或「劇透：全看」就會列出來。"]; continue
            o += ["", f"## {x['編號']} {self.spot(st, x['場']) if x['場'] in st['順序'] else x['場']} {x['鏡頭']}　{x['狀態']}", "", x["目標"].split("｜")[0], "", f"理由：{x.get('理由', '')}"]
        self.wr("作者/迭代紀錄.md", "\n".join(o) + "\n")
