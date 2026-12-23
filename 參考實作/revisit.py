"""完整回訪：重讀鏡頭每次從頭讀完整部，手上有程式算出的全書追蹤表；讀完之後，設定、人物與大綱跟著正文長（也砍）。"""
import datetime, hashlib, collections
from bible import WORLD

h6 = lambda s: hashlib.sha256(s.encode()).hexdigest()[:6]
S = lambda **p: {"type": "object", "properties": p, "required": list(p), "additionalProperties": False}
T = {"type": "string"}
READ_SCHEMA = {"逐段": S(stuck={"type": "array", "items": S(kind={"type": "string", "enum": ["不知道這是誰", "不知道這是什麼", "看不懂發生什麼事", "不懂為什麼", "太多要記"]}, quote=T, word=T, say=T)}, known={"type": "array", "items": S(name=T, what=T)}, story=T, pull={"type": "string", "enum": ["想", "普通", "想放下"]})}
READ_CONFIG = {"逐段_字": 700, "讀者記憶_字": 250, "讀者近文_字": 1400, "每段記得住_個": 2, "記得多久_段": 2, "卡住容許_每千字": 2.0}
READER = 2      # 讀者的量法換過就加一：舊量法留下的紀錄不能跟新的比，全部重讀
BLANK = "（剛翻開第一頁，什麼都還不知道。）"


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

    # ---------- 逐段讀者：從零開始、一段一段讀，記憶有上限 ----------
    def segs(self, text):
        out, cur = [], ""
        for para in [p for p in text.split("\n") if p.strip()]:
            if cur and len(cur) + len(para) > self.cfg["逐段_字"]: out.append(cur); cur = ""
            cur += para + "\n"
        return out + ([cur] if cur else [])

    def reading(self, pid, sid): return self.y(f"作品/{pid}/讀者/{sid}.yaml") or {}

    @staticmethod
    def stuck_of(r, own=False):
        """own：只算這一場自己造成的。「前」是卡住的那個詞在前面的場寫過，讀者只是不記得；那靠拆場解決不了，不算進這一場的負荷。"""
        return [x for g in r.get("段", []) for x in g["卡"] if not (own and x.get("前"))]

    @staticmethod
    def recall(m):
        return BLANK if not m else "我認得的人和東西：\n" + ("\n".join(f"- {k['名']}：{k['是']}" for k in m["認得"]) or "（還沒有）") + "\n\n到目前為止：" + m["經過"]

    def remember(self, m, v, seg):
        """記性由程式執行：一段最多留住幾個新名字；隔了「看過的次數 × 記得多久_段」段沒再出現的忘掉；忘掉的名字從經過裡塗掉。"""
        c = self.cfg; old = {k["名"]: k for k in (m or {}).get("認得", [])}; out, new = {}, 0
        hit = lambda n: n in seg or (len(n) > 2 and any(n[i:i + 2] in seg for i in range(len(n) - 1)))      # 只叫名字後兩個字也算
        for k in v["known"]:
            n = k["name"].strip(); o = old.get(n)
            if len(n) < 2 or n in out: continue
            if o: out[n] = {"名": n, "是": k["what"][:30], "見": o["見"] + hit(n), "隔": 0 if hit(n) else o["隔"] + 1}
            elif n in seg and new < c["每段記得住_個"]: new += 1; out[n] = {"名": n, "是": k["what"][:30], "見": 1, "隔": 0}
        keep = [k for k in out.values() if k["隔"] <= k["見"] * c["記得多久_段"]]; story = v["story"][:int(c["讀者記憶_字"] * 1.3)]
        for n in {*old, *(k["name"].strip() for k in v["known"])} - {k["名"] for k in keep}:
            if len(n) >= 2: story = story.replace(n, "（名字沒記住）")
        return {"認得": keep, "經過": story}

    def near(self, t):
        """剛讀過的原文：最近幾分鐘讀的記得清楚，更早的只剩「我記得的」。從段落開頭起算。"""
        n = self.cfg["讀者近文_字"]; cut = len(t) > n; t = t[-n:] if n else ""
        return (t[t.find("\n") + 1:] if cut and "\n" in t[:-1] else t).strip() or "（沒有，這是第一頁。）"

    def read_text(self, text, mem=None, tag="", sample=0, before=""):
        """從 mem 這份記憶接著讀一份文字：每段一次呼叫，看得到剛讀過的一小段原文（before 是這份文字之前的原文），更早的只有記憶。回傳各段的紀錄與讀完時的記憶。"""
        c = self.cfg; out = []; old = before; ask = f"照實回報這一段卡住的地方。known 裡這一段新出現的最多留得住 {c['每段記得住_個']} 個；story 最多 {c['讀者記憶_字']} 字。"
        for i, seg in enumerate(self.segs(text)):
            v, _ = self.call("逐段讀者", [("我記得的", self.recall(mem)), ("剛讀過的", self.near(before)), ("下一段", seg), ("這次要交的", ask)], READ_SCHEMA["逐段"], f"{tag} 第{i+1}段", sample); before += seg
            out.append({"起": seg.strip()[:12], "卡": [{**x, **({"前": True} if len(x["word"].strip()) >= 2 and x["word"].strip() in old else {})} for x in v["stuck"] if len(self.norm(x["quote"])) >= 3 and self.norm(x["quote"]) in self.norm(seg)], "想讀": v["pull"]}); mem = self.remember(mem, v, seg)
        return out, mem

    def read_scene(self, pid, st, sid, text=None):
        """讀一場：接著前一場讀完時的記憶。text 給了就讀那份文字（驗收改稿用），不存檔。"""
        o = self.done_scenes(st); prev = o[o.index(sid) - 1] if sid in o and o.index(sid) else None; first = self.reading(pid, prev).get("後") if prev else None
        before = "".join(self.text(pid, st, s) + "\n" for s in o[:o.index(sid)]) if sid in o else ""
        out, mem = self.read_text(text or self.text(pid, st, sid), first, sid, before=before); r = {"依據版本": st["場"][sid]["版"], "量法": READER, "前": first, "後": mem, "段": out}
        if text is None: self.wy(f"作品/{pid}/讀者/{sid}.yaml", r)
        return r

    def read_due(self, pid, st):
        """還沒讀過、讀過之後正文又換了版本、或是用舊量法讀的場。只看自己的版本：前面的場改了不連帶重讀，否則改一句話要重讀整本。"""
        return next((s for s in self.done_scenes(st) if (self.reading(pid, s).get("依據版本"), self.reading(pid, s).get("量法")) != (st["場"][s]["版"], READER) and not st["場"][s].get("待重驗")), None)

    def stuck_lines(self, pid, st, ids):
        return "\n".join(f"{s}：" + "；".join(f"〔{x['kind']}〕「{x['quote']}」{x['say']}" for x in k) for s in ids if (k := self.stuck_of(self.reading(pid, s), True)))

    def load(self, pid, st, sid):
        """這一場每千字卡住幾處；還沒讀過是 None。"""
        r = self.reading(pid, sid); return round(len(self.stuck_of(r, True)) * 1000 / max(1, self.size(self.text(pid, st, sid))), 1) if r else None

    def heavy(self, pid, st): return [s for s in self.done_scenes(st) if (self.load(pid, st, s) or 0) > self.cfg["卡住容許_每千字"] and len(self.stuck_of(self.reading(pid, s), True)) >= 2]

    def reader_ask(self, pid, st):
        """系統自己拆過一次還是太重的場：不再自動重排，併成一筆決策列給作者。"""
        asked = st.setdefault("讀者問過", []); still = [s for s in self.heavy(pid, st) if s in st.get("拆過", []) and s not in asked]; asked += still; allow = self.cfg["卡住容許_每千字"]
        if not still: return
        d = next((d for d in st["決策"] if d.get("讀者") and d["狀態"] == "系統暫定"), None)
        if not d: self.decide(st, [{"claim": "", "讀者": [], "why": f"系統已經自己拆過一次，沒有降到容許值以內，不再自動重排。卡在哪裡寫在 審閱/{pid}-讀者.md（會提到還沒讀到的劇情）", "alternative": "要再改就直接說，例如「把第一場再拆成兩場」；維持原樣就確認這一項", "high_cost": False}]); d = st["決策"][-1]
        d["讀者"] += still; d["claim"] = "讀者建議：" + "、".join(f"{self.spot(st, s)}（每千字卡住 {self.load(pid, st, s)} 處）" for s in d["讀者"] if s in st["場"]) + f" 拆過一次，對第一次讀的人還是太重，{allow} 處以內才算順"

    def split_due(self, pid, st):
        """有已寫的場對第一次讀的人太重、還沒處理，而且手上沒有正在改的場：輪到拆場。回傳這一次的序號。"""
        q = [s for s in st.get("待拆", []) if s in st["場"]]
        return f"{st.get('拆場次數', 0) + 1:03d}" if q and all(st["場"][s]["狀態"] in ("完成", "待寫") for s in st["順序"]) else None

    def do_split(self, pid, key):
        """系統自己把太重的場拆開，或把當場用不到的東西往後移。一次處理一章，劇情不刪，可整次撤回。"""
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); q = [s for s in st["順序"] if s in st.get("待拆", [])]; ch = st["場"][q[0]]["章"]; allow = self.cfg["卡住容許_每千字"]
        ids = [s for s in q if st["場"][s]["章"] == ch]; st["待拆"] = [s for s in q if s not in ids]; st["拆場次數"] = int(key)
        ids = [s for s in ids if s in self.heavy(pid, st)]      # 排隊期間改過、已經不重的不動
        if not ids: self.wy(P + "進度.yaml", st); return
        iid = f"I{len(list(self.p('系統/指令').glob('I*.yaml')))+1:04d}"; was = {s: self.load(pid, st, s) for s in ids}
        raw = "（系統自己做的調整，不是你的指示）" + "、".join(f"{self.spot(st, s)}（每千字卡住 {was[s]} 處）" for s in ids) + f"對第一次讀的人太重，{allow} 處以內才算順。把這幾場各拆成幾場，或把當場用不到的人、名詞和說明移到後面第一次用到的地方，讓每一場只放讀者一次吃得下的份量。劇情不刪：原來發生的每一件事都要留在某一場，篇幅和場數增加沒有關係。"
        it = {"type": "改規劃或設定", "quote": raw, "goal": raw + "\n\n第一次讀的人卡住的地方：\n" + self.stuck_lines(pid, st, ids), "done_when": f"拆開後每一場，第一次讀的人每千字卡住不超過 {allow} 處；原來的事都還在", "scenes": ids}
        ins = {"鍵": f"讀者-{key}", "原話": raw, "收到": self.stamp(), "專案": pid, "狀態": "執行中", "場": [], "項目": [it], "來源": "讀者", "步": f"拆場　{pid}　{key}", "拆前": was, "拆前處": self.stuck_n(pid, ids)}
        old = list(st["順序"]); hit, note = self.replan(pid, st, iid, it, raw); self.side_into(iid, ins); new = [s for s in st["順序"] if s not in old]
        st.setdefault("拆過", []).extend(ids + new); st.setdefault("讀者提過", []).extend(new); ins.update(場=sorted(set(hit)), 新場=new); self.revive(st); self.wy(P + "進度.yaml", st)
        if not hit: ins["狀態"] = "已完成"      # 沒有要重寫的場，不必等驗收
        if not hit and not new: self.reader_ask(pid, st); self.wy(P + "進度.yaml", st); self.reply(iid, ins, "第一次讀的人在這幾場卡住太多，但規劃時找不到拆得開的地方，沒有動。"); return
        self.reply(iid, ins, "第一次讀的人在" + "、".join(self.spot(st, s) for s in ids) + f"卡住太多，系統把它拆開重排：重寫 {len(hit)} 場，多排 {len(new)} 場。劇情不刪，篇幅會變長。寫完會再讓讀者讀一次，數字寫在這裡。\n\n不要這次的調整，就說「撤回 {iid}」。")

    def stuck_n(self, pid, ids): return sum(len(self.stuck_of(self.reading(pid, s), True)) for s in ids)

    def split_done(self, pid, st, iid, ins):
        """拆完重寫好了：報告讀者的數字。卡住的總處數沒有變少，就只是把同樣多的疑問攤在更長的篇幅裡，整次還原。"""
        ids = [s for s in ins["場"] + ins.get("新場", []) if s in st["場"]]; wait = [s for s in ids if st["場"][s]["狀態"] != "完成"]
        now = {s: self.load(pid, st, s) for s in ids if s not in wait}; was, n = ins.get("拆前處"), self.stuck_n(pid, ids); ins.update(狀態="已完成", 拆後=now, 拆後處=n)
        say = "拆開以後，第一次讀的人每千字卡住：" + "、".join(f"{self.spot(st, s)} {x} 處" for s, x in now.items()) + "（原來：" + "、".join(f"{x} 處" for x in ins.get("拆前", {}).values()) + "）。" + (f"卡住的地方一共 {was} 處 → {n} 處。" if was is not None else "") + (f"另有 {len(wait)} 場還沒寫到。" if wait else "")
        if was is None or wait or n < was: self.reader_ask(pid, st); self.wy(f"作品/{pid}/進度.yaml", st); return self.reply(iid, ins, say)
        self.reply(iid, ins, say + "卡住的地方沒有變少，只是攤在更長的篇幅裡，所以還原成拆之前的樣子。"); self.wy(f"作品/{pid}/進度.yaml", st)
        jid = f"I{len(list(self.p('系統/指令').glob('I*.yaml')))+1:04d}"; raw = f"（系統自己做的，不是你的指示）撤回 {iid}：拆開以後第一次讀的人沒有少卡住。"
        j = {"鍵": f"還原-{ins['鍵']}", "原話": raw, "收到": self.stamp(), "專案": pid, "狀態": "執行中", "場": [], "項目": [], "來源": "還原"}
        def done(t, s="已完成"): j["狀態"] = s; self.reply(jid, j, t)
        self.undo(jid, j, [iid], done, pid, st); st = self.y(f"作品/{pid}/進度.yaml"); self.reader_ask(pid, st); self.wy(f"作品/{pid}/進度.yaml", st)

    def reader_now(self, pid, st, sid):
        """給寫手：讀者讀到這一場之前真正留住的東西。"""
        o = self.done_scenes(st); prev = [s for s in self.before(st, sid) if s in o and self.reading(pid, s)]
        return ("第一次讀的人現在記得的", self.recall(self.reading(pid, prev[-1])["後"]) if prev else "")

    def reader_block(self, pid, st):
        """給規劃師：前面各場讀起來有多重、讀者現在留住了什麼、最近卡在哪。"""
        ids = [s for s in self.done_scenes(st) if self.reading(pid, s)]
        if not ids: return ("第一次讀的人", "")
        return ("第一次讀的人", f"每千字卡住幾處（{self.cfg['卡住容許_每千字']} 以內算順）：" + "　".join(f"{s} {self.load(pid, st, s)}" for s in ids) + "\n\n" + self.recall(self.reading(pid, ids[-1])["後"]) + "\n\n最近卡住的地方：\n" + (self.stuck_lines(pid, st, ids[-2:]) or "（沒有）"))

    def do_read(self, pid, sid):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); self.read_scene(pid, st, sid); allow = self.cfg["卡住容許_每千字"]
        told = st.setdefault("讀者提過", []); new = [s for s in self.heavy(pid, st) if s not in told]; told += new
        if new:      # 太重是計畫排太滿，改文字降不下來：還沒寫的場重新校準，已經寫的排隊由系統自己拆
            st["已校準章"] = [c for c in st["已校準章"] if not any(st["場"][s]["章"] == c and st["場"][s]["狀態"] == "待寫" for s in st["順序"])]
        q = st.setdefault("待拆", []); q += [s for s in self.heavy(pid, st) if s not in q and s not in st.get("拆過", [])]      # 已經寫好的：排隊由系統拆。每一場只自動拆一次
        self.reader_ask(pid, st)
        o = ["# 第一次讀的人會在哪裡卡住", "", f"由一個只記得剛讀過的一小段、更早的只剩印象的讀者，從第一場一段一段讀下來的紀錄。每千字卡住 {allow} 處以內算順。標「前面寫過」的是前面的場寫過、讀者不記得的事，不算進這一場的數字。會引用還沒讀到的正文。", ""]
        for s in self.done_scenes(st):
            r = self.reading(pid, s)
            if r: o += [f"## {self.spot(st, s)}（{len(self.stuck_of(r, True))} 處，每千字 {self.load(pid, st, s)}" + (f"；另有 {n} 處前面寫過" if (n := len(self.stuck_of(r)) - len(self.stuck_of(r, True))) else "") + "）", "", *(f"- {x['kind']}{'（前面寫過）' if x.get('前') else ''}：「{x['quote']}」{x['say']}" for x in self.stuck_of(r)), ""]
        self.wr(f"作者/審閱/{pid}-讀者.md", "\n".join(o)); self.wy(P + "進度.yaml", st)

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
            elif not used and not e["facts"] and e["kind"] not in WORLD and e["kind"] != "人物": b.append(f"- {e['name']}（{e['kind']}）：後面：{nxt}")
        if a: out += ["還沒了結的任務與伏筆", *a]
        if b: out += ["", "計畫了、正文還沒用到的設定", *b]
        if es: out += ["", "世界的各個面向（條數／正文寫到的條數；這些是世界的底，沒用到不必砍，沒有或太薄的要補）", "　".join(f"{k} {len(x := [e for e in es if e['kind'] == k])}／{sum(1 for e in x if e['facts'] or any(self.hit(e, txt[s]) for s in done))}" for k in WORLD)]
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
