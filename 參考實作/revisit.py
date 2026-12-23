"""完整回訪：重讀鏡頭每次從頭讀完整部，手上有程式算出的全書追蹤表；讀完之後，設定、人物與大綱跟著正文長（也砍）。"""
import datetime, hashlib, collections

h6 = lambda s: hashlib.sha256(s.encode()).hexdigest()[:6]


class Revisit:
    # ---------- 每一場檢查時對照的是哪一版設定與前文 ----------
    def seen_key(self, pid, st, sid):
        o = st["順序"]; c = self.card(pid, sid); hay = self.card_text(pid, sid) + (self.text(pid, st, sid) if st["場"][sid]["版"] else "")
        k = {f"前文 {s}": st["場"][s]["版"] for s in dict.fromkeys(c.get("depends_on", []) + o[max(0, o.index(sid) - 1):o.index(sid)]) if s in st["場"]}
        if self.p(self.bp(pid)).exists(): k.update({e["name"]: h6(self.entry_text(e)) for e in self.entries(pid, st, sid, own=True) if e["always"] or self.hit(e, hay)})
        for w, x in self.mind_history(pid, st, sid).items():      # 在場的人走進這一場時帶著什麼
            if any(w in n or n in w for n in c["present"]): k[f"角色檔 {w}"] = h6(self.mind_text(w, x, 10 ** 6))
        return k

    def stale(self, pid, st):
        """檢查過之後，用到的設定或前面的場又改了的場景。回訪時交給重讀編輯特別留意，讀完就算對照過新的。"""
        out = {}
        for s in st["順序"]:
            old = st["場"][s].get("對照")
            if old is None or st["場"][s]["狀態"] != "完成": continue
            d = [n for n, v in self.seen_key(pid, st, s).items() if old.get(n) != v]
            if d: out[s] = d
        return out

    # ---------- 全書追蹤表：程式算，不花錢 ----------
    def track(self, pid, st):
        o = st["順序"]; done = [s for s in o if st["場"][s]["版"]]; todo = [s for s in o if not st["場"][s]["版"]]
        txt = {s: self.text(pid, st, s) for s in done}; cards = {s: self.card_text(pid, s) for s in todo}; out = []
        ago = lambda s: f"{s}（之後 {len(done) - 1 - done.index(s)} 場沒再動）" if s != done[-1] else f"{s}（最新一場）"
        later = lambda f: "、".join(s for s in todo if f(cards[s])) or "後面的卡片沒有提到"
        es = self.entries(pid, st) if self.p(self.bp(pid)).exists() else []
        a = []; b = []
        for e in es:
            used = [s for s in done if self.hit(e, txt[s])]; nxt = later(lambda t: self.hit(e, t))
            if self.open_(e): a.append(f"- {e['name']}（{e['kind']}{'，讀者還不知道' if e['secret'] else ''}）：" + (f"第一次 {used[0]}，最近 {ago(used[-1])}" if used else "正文還沒寫到") + f"；後面：{nxt}")
            elif not used and not e["facts"] and e["kind"] != "人物": b.append(f"- {e['name']}（{e['kind']}）：後面：{nxt}")
        if a: out += ["還沒了結的任務與伏筆", *a]
        if b: out += ["", "計畫了、正文還沒用到的設定", *b]
        ppl = []
        for c in self.y(f"作品/{pid}/設定.yaml").get("characters", []):
            n = c["name"]; on = [s for s in done if any(n in x or x in n for x in self.card(pid, s)["present"])]; nxt = [s for s in todo if any(n in x or x in n for x in self.card(pid, s)["present"])]
            ppl.append(f"- {n}：出場 {len(on)} 場" + (f"，最近 {ago(on[-1])}" if on else "") + f"；後面還排了 {len(nxt)} 場")
        if ppl: out += ["", "人物出場", *ppl]
        arcs = []
        for a in self.y(f"作品/{pid}/規劃/全書.yaml").get("arcs", []):
            got = [r for r in a.get("到達", []) if self.alive(pid, st, r) and r["據"] in done]; left = [s for s in a["steps"] if s not in {r["步"] for r in got}]
            arcs.append(f"- {a['who']}：{len(a['steps'])} 步走了 {len(got)} 步" + (f"，最近一步在 {ago(max((r['據'] for r in got), key=done.index))}" if got else "") + (f"；下一步：{left[0][:60]}" if left else "；已經走完"))
        if arcs: out += ["", "人物變化走到哪", *arcs]
        old = self.stale(pid, st)
        if old: out += ["", "檢查過之後，用到的設定或前文又改了的場（特別對一下有沒有矛盾）", *(f"- {s}：{'、'.join(d[:8])}" for s, d in old.items())]
        return "\n".join(out)

    def revisit_due(self, pid, st):
        """寫作途中：離上次回訪超過間隔，而且之後又寫完了新場景。回傳該讀的單位。"""
        days = self.cfg["回訪間隔_天"]; us = self.units(pid, st, "重讀")
        if not days or not us: return None
        u = list(us)[-1]; r = st.get("巡迴", {}).get(f"重讀:{u}"); first = st["場"][us[u][0]].get("版史", [{}])[0].get("時")
        last = (r or {}).get("時間") or first
        return u if last and (not r or r.get("場數", 0) < len(us[u])) and self.days_since(last) >= days else None

    @staticmethod
    def days_since(t): return (datetime.datetime.now() - datetime.datetime.strptime(t, "%Y-%m-%d %H:%M:%S")).total_seconds() / 86400

    # ---------- 生長：回訪之後，設定、人物、大綱跟著改 ----------
    def do_grow(self, pid, key):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); g = st.pop("待生長"); iid = f"I{len(list(self.p('系統/指令').glob('I*.yaml')))+1:04d}"
        raw = f"（系統第 {int(key)} 次回訪後自己做的調整，不是你的指示）"; goal = "\n".join(f"- 〔{x['act']}・{x['about']}〕{x['what']}｜{x['why']}" for x in g["plan"])
        it = {"type": "改規劃或設定", "quote": raw, "goal": goal, "done_when": "", "scenes": []}
        ins = {"鍵": f"回訪-{key}", "原話": raw, "收到": self.stamp(), "專案": pid, "狀態": "已完成", "場": [], "項目": [it], "來源": "回訪", "步": f"生長　{pid}　{key}"}
        _, note = self.replan(pid, st, iid, it, raw, sys=g["組"]); self.side_into(iid, ins); chg = self.y(P + f"審核/{iid}-設定變更.yaml") or []
        self.wy(P + "進度.yaml", st)
        if not chg: return      # 什麼都沒動，不留紀錄
        kinds = collections.Counter(c["對象"].split(" ")[0].split("（")[0] for c in chg); f = f"審閱/{pid}-回訪-{key}.md"      # 細節會提到還沒讀到的劇情，回覆只給數量
        self.wr("作者/" + f, f"# 第 {int(key)} 次回訪後的調整\n\n這一頁會提到還沒讀到的劇情。\n\n{note}\n\n## 動了什麼\n\n" + "\n".join(f"- {c['對象']}" for c in chg) + f"\n\n## 重讀全書後的結論\n\n{goal}\n")
        self.reply(iid, ins, "系統從頭重讀全書之後，調整了資料與後面的規劃：" + "、".join(f"{k} {n} 項" for k, n in kinds.items()) + f"。內容在 `{f}`（會提到還沒讀到的劇情）。\n\n不要這次的調整，就說「撤回 {iid}」。")
