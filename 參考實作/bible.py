"""設定集：世界與人物的完整設定，規劃時建立、每章寫完後依正文維護。

每個條目有一段基本內容（計畫），加上從正文一筆一筆記下來的事實。每筆事實各附自己的原句；原句不在了，那一筆就自動失效。
新事實可以取代舊事實；取代它的那一筆失效時，舊的會自動恢復。
交給角色時只給那一場之前已經成立的部分，所以回頭改前面的場景，不會讀到後面才發生的事。
"""
import re
from concurrent.futures import ThreadPoolExecutor

KINDS = ("地理", "歷史", "生態", "物理", "特殊設定", "政治", "經濟", "信仰", "文化", "生活", "族群", "組織", "用語", "人物", "物品", "任務", "伏筆")
WORLD = KINDS[:12]            # 世界的各個面向：每一面都要有底，正文用不到也要有；不會因為沒用到而被砍
TRACK = ("任務", "伏筆")      # 有始有終的東西：要看得出還開著還是已經了結
S = lambda **p: {"type": "object", "properties": p, "required": list(p), "additionalProperties": False}
T, B = {"type": "string"}, {"type": "boolean"}
L = lambda x: {"type": "array", "items": x}
ENTRY = dict(name=T, kind={"type": "string", "enum": list(KINDS)}, keys=L(T), always=B, secret=B, body=T, undecided=T, links=L(S(to=T, how=T)))
BIBLE_SCHEMA = {
    "設定出題": S(questions=L(T)),
    "設定集": S(entries=L(S(**ENTRY)), decisions=L(S(claim=T, why=T, alternative=T, high_cost=B))),
    "設定維護": S(facts=L(S(name=T, fact=T, scene=T, quote=T, said_by=T, replaces=L(T), closed=B)), new_entries=L(S(**ENTRY, scene=T, quote=T)),
                arcs=L(S(who=T, step=T, actual=T, scene=T, quote=T)), rest_steps=L(S(who=T, steps=L(T), why=T)),
                conflicts=L(S(entry=T, scene=T, quote=T, note=T, fix={"type": "string", "enum": ["改正文", "改設定"]}, goal=T, body=T))),
    "設定加深": S(more=L(S(name=T, add=T, scene=T, why=T)), new_entries=L(S(**ENTRY, scene=T, why=T)), settled=L(S(name=T, decision=T, left=T, why=T))),
    "對帳": S(wrong=L(S(no=T, problem={"type": "string", "enum": ["正文沒有", "與正文相反", "這個人不可能知道"]}, detail=T, fix=T, known_by=L(T))),
            missed=L(S(scene=T, kind={"type": "string", "enum": ["事實", "說法", "認知", "物件", "承諾", "異狀"]}, who=L(T), content=T, known_by=L(T), quote=T, entry=T))),
}
BIBLE_CONFIG = {"設定考據題數": 3, "每章加深上限_項": 6, "角色檔上限_字": 4000, "設定集上限_字": 6000, "設定集全文上限_字": 50000}
ASK = {
    "出題": "設定集要在寫作前先查資料。列出最多 {n} 題，依重要性排序，只問查到之後會改變設定的事：故事所在的真實地方有哪些去處、彼此怎麼走；時代、制度與行業的實際情形；取材的歷史、神話、信仰、科學或類型原本怎麼說。架空的部分改問現實中結構最像的那一個。每題寫成完全不提這部小說與人物也能查的獨立問題，帶上地區與年代，一題只問一件事。沒有值得查的就交空清單。",
    "建立": "建立設定集。它要撐得起一個完整的世界，不是只有故事會碰到的部分：地理、歷史、生態、物理、特殊設定、政治、經濟、信仰、文化、生活、族群、組織，每一面都要想過、各至少一條，正文也許永遠不會寫到的也要有個底。故事會碰到的寫細，碰不到的一兩句就好。和現實相同的面向，寫一條「同某年某地的現實」，再寫本作和它不同的地方；這個世界沒有的東西（例如沒有超自然的規則），也寫一條說明沒有，不要為了湊數編造。地理先寫一條世界全貌：這個世界多大、故事的舞台在其中哪裡、舞台以外還有哪些地方與勢力。接著是用語，每個主要人物各一條，name 用「已定設定」裡的姓名；最後是開場時就存在、有人在意的物品，有人已經要去做的事（任務），以及打算埋的伏筆（secret 填 true）。undecided 寫這一條還沒決定、寫的人不可以自己定下來的部分，沒有就空。已定設定與已寫出的情節不可牴觸，只能補得更具體。影響全書的選擇列進 decisions，作者已經決定的不要列。",
    "補齊": "設定集還缺下面幾個面向，一條都沒有：{kinds}。只補這幾面，每一面至少一條，寫法與要求同前；和現實相同就寫同哪裡的現實、本作哪裡不同，這個世界沒有的就寫沒有。不要重寫已有的條目，name 不可和已有的重複。decisions 交空清單。",
    "維護": "這一章剛寫完或改過。對照設定集與正文，把正文新寫出來的事記進設定集。scene 填出處的場景編號，quote 逐字抄自那一場。facts 一筆只寫一件事，name 只能填設定集已有的條目；fact 只寫那一句原文看得出來的內容，日期、數量、原因這類正文沒寫出來的，不要從設定集或計畫抄過來。said_by：只有某個人這樣說、敘述沒有證實的，填他的名字，其餘留空。replaces：這件事讓設定集裡哪幾筆不再成立，填那幾筆的編號（F012 這種），沒有就空。closed：任務完成、失敗或放棄，伏筆已經揭曉時填 true，其餘 false。已經記過的不要重複。正文新增而之後可能用到的地方、組織、人物、規矩、有人在意的物品、有人要去做的事（任務）、讀者看得到但還沒有解釋的異狀（伏筆），用 new_entries，body 同樣只寫正文看得出來的。arcs 只填這一章真的走到的步驟，step 逐字抄弧線裡的那一步，actual 寫正文裡實際發生的樣子，和計畫不同就照正文。rest_steps 只在實際寫法讓後面的步驟不再合理時才填，列出還沒走到的步驟整段新內容。conflicts 只列正文違反設定集裡的規則、或正文前後說法不同的地方，entry 填相關條目的名稱。fix 選一種：設定當初寫得太細或沒料到，改了不影響力量的規則、作者要求過的事和別的場景，填改設定，body 寫這個條目改好後的整段基本內容；其餘填改正文，goal 寫正文要改成怎樣，body 留空。沒有就交空清單。",
    "加深": "接下來要寫「即將開寫的場景卡」這一章。先把這幾場真的會用到、而設定集寫得太薄的地方補深，寫的人才有東西可用。more：替已有條目補內容，add 只寫新增的部分，寫具體而能用在場面裡的事（這地方平常誰在、有什麼規矩、出過什麼事；這個人以前遇過什麼、跟誰有過節、手上有什麼本事和毛病），不重複已有的。new_entries：這幾場會用到而還沒有的條目。settled：條目裡「還沒決定」的部分，如果這一章一定要用到，就定下來，decision 寫定案，left 寫定案之後仍然沒決定的部分（沒有就空）；故意留著不說的不要定。scene 填會用到它的場景編號，why 一句。不可和已寫出的事實、作者規則牴觸；不要替人物加上全書計畫裡沒有的重大祕密。全部加起來不超過 {n} 項，沒有需要就交空清單。",
    "對帳": "下面是正文，以及聲稱從正文記下來的紀錄。做兩件事。一、逐筆核對：紀錄裡有正文找不到的具體細節、與正文相反、或寫成某人知道但他不可能知道的，列進 wrong，no 填那筆的編號，detail 寫哪裡不對，fix 寫改成正文支持的完整說法；整筆都站不住就把 fix 留空；帳本的紀錄若是「知道的人」寫錯，fix 照抄原內容，known_by 填改正後的名單，其他情形 known_by 留空。合理的概括與換句話說算有依據，不要列。二、找漏記：正文裡之後寫錯會矛盾、或讀者會等下文的事，紀錄裡完全沒有的，列進 missed，quote 逐字抄 8 到 60 字，known_by 只列在場且看到或聽到的人；和設定集某個條目有關就在 entry 填它的名稱，沒有就空。衣著、餐點、一次性的動作不算漏。沒有就交空清單。",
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
        return bool(sc and sc["版"] and sc["狀態"] != "待寫" and r["據"] in st["順序"] and (sc["版"] == r["版"] or self.norm(r["原句"]) in self.norm(self.text(pid, st, r["據"]))))

    def entries(self, pid, st, sid=None, own=False):
        """sid 之前（own 時含這一場）已經成立的條目，每條附上當時還有效的事實；沒給 sid 就是目前為止全部。"""
        o = st["順序"]; ok = set(o) if sid is None else set(o[:o.index(sid) + own]); out = []
        for e in self.y(self.bp(pid)).get("條目", []):
            if e["起"]["據"] != "計畫" and not (e["起"]["據"] in ok and self.alive(pid, st, e["起"])): continue
            now = [r for r in e["現況"] if r.get("號") and r["據"] in ok and self.alive(pid, st, r)]; gone = {n for r in now for n in r.get("取代", []) if n != r["號"]}
            more = [m for m in e.get("加深", []) if sid is None or m["場"] in o and o.index(m["場"]) <= o.index(sid) or m["場"] not in o]
            out.append({**e, "加深": more, "facts": sorted((r for r in now if r["號"] not in gone), key=lambda r: o.index(r["據"])), "past": [r for r in now if r["號"] in gone]})
        return out

    @staticmethod
    def open_(e): return e["kind"] in TRACK and not any(r.get("了結") for r in e["facts"])

    @staticmethod
    def entry_text(e, note=True, ids=False):
        t = f"〔{e['kind']}〕{e['name']}{'（讀者還不知道，不可寫出）' if e['secret'] and note else ''}：{e['body'].strip()}" + "".join(f"\n  {m['內容'].strip()}" for m in e.get("加深", []))
        if (e.get("undecided") or "").strip(): t += f"\n  還沒決定，不要自己定下來：{e['undecided'].strip()}"
        if e["links"]: t += "\n  " + ("相鄰與交通" if e["kind"] == "地理" else "相關") + "：" + "；".join(f"{x['to']}（{x['how']}）" for x in e["links"])
        f = e.get("facts") or []
        return t + ("\n  正文已經寫出來的：" + "".join(f"\n  ・[{r['據']}{' ' + r['號'] if ids else ''}] {r['內容'].strip()}" + (f"（只有{r['說']}這樣說）" if r.get("說") else "") + ("（到此了結）" if r.get("了結") else "") for r in f) if f else "")

    @staticmethod
    def hit(e, hay): return any(len(k) >= 2 and k in hay for k in [e["name"], *e["keys"]])

    def bible(self, pid, st, sid=None, own=False, full=False, ids=False):
        """full：規劃與維護用的全文，含讀者還不知道的事。否則只挑這一場用得到的，其餘列名稱。"""
        if not self.p(self.bp(pid)).exists(): return ("設定集", "")
        es = self.entries(pid, st, sid, own); hid = [f"  ・[{r['據']}] {r['內容'].strip()}" for e in es if e["secret"] and not full for r in e["facts"]]; es = es if full else [e for e in es if not e["secret"]]
        if full or sid is None: rank = {e["name"]: (0 if e["always"] else 2 if e["kind"] in WORLD and not e["facts"] else 1) for e in es}; cap = self.cfg["設定集全文上限_字"]
        else:
            c = self.card(pid, sid); hay = self.card_text(pid, sid) + self.prev_text(pid, st, sid)[1][-3000:]; cap = self.cfg["設定集上限_字"]
            rank = {e["name"]: 0 if e["always"] or (e["kind"] == "人物" and any(n in e["name"] or e["name"] in n for n in c["present"])) else 1 for e in es if e["always"] or e["kind"] == "人物" and any(n in e["name"] or e["name"] in n for n in c["present"]) or self.hit(e, hay)}
            near = {x["to"] for e in es if e["name"] in rank and e["kind"] == "地理" and self.hit(e, c["where"]) for x in e["links"]}
            for e in es:
                if e["name"] in near: rank.setdefault(e["name"], 2)
        pick = [e for e in es if e["name"] in rank]; size = lambda: sum(len(self.entry_text(e, True, ids)) for e in pick)
        while size() > cap and any(rank[e["name"]] for e in pick): pick.remove(max(reversed(pick), key=lambda e: rank[e["name"]]))
        rest = [f"{e['name']}（{e['kind']}）" for e in es if e not in pick]
        return ("設定集", "\n".join(self.entry_text(e, True, ids) for e in pick) + ("\n其他正文已經寫出來、讀者看過的事：\n" + "\n".join(hid) if hid else "") + ("\n其他條目（這裡只列名稱）：" + "、".join(rest) if rest else ""))

    def arcs(self, pid, st):
        out = []
        for a in self.y(f"作品/{pid}/規劃/全書.yaml").get("arcs", []):
            done = {r["步"]: r for r in a.get("到達", []) if self.alive(pid, st, r)}
            out.append(f"{a['who']}：{a['change']}\n" + "\n".join(f"  ✓ {done[s]['據']}　實際寫成：{done[s].get('實際') or '「' + done[s]['原句'] + '」'}　（原計畫：{s}。計畫裡沒寫進正文的部分不算發生過）" if s in done else f"  □　{s}" for s in a["steps"]))
        return ("人物弧線", "\n".join(out))

    def open_threads(self, pid, st):
        if not self.p(self.bp(pid)).exists(): return ""
        return "\n".join(f"〔{e['kind']}〕{e['name']}：{e['body'].strip()[:120]}　出現過：{'、'.join(dict.fromkeys(([e['起']['據']] if e['起']['據'] in st['場'] else []) + [r['據'] for r in e['facts']])) or '還沒寫到'}" for e in self.entries(pid, st) if self.open_(e))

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
        lack = [k for k in WORLD if not any(e["kind"] == k for e in out.values())]
        if lack:      # 完整不靠模型自律：缺的面向退回去補一次；還缺的，全書追蹤表會一直列著，回訪時補
            more = self.call("設定員", ctx + [("已有的條目", "\n".join(f"〔{e['kind']}〕{e['name']}：{e['body']}" for e in out.values())), ("這次要交的", ASK["補齊"].format(kinds="、".join(lack)))], BIBLE_SCHEMA["設定集"], "設定集補齊")[0]["entries"]
            for e in more:
                if e["kind"] in lack: out.setdefault(e["name"], {**e, "起": {"據": "計畫"}, "現況": []})
        dec(v["decisions"]); self.save_bible(pid, st, {"條目": list(out.values()), "維護": {}})

    @staticmethod
    def fno(b):
        """事實編號全書連續，用過的不再用：被刪掉的那一筆可能還被別筆的「取代」指著。"""
        b["末號"] = max([b.get("末號", 0)] + [int(r["號"][1:]) for e in b["條目"] for r in e["現況"] if r.get("號")]) + 1; return f"F{b['末號']:03d}"

    # ---------- 維護 ----------
    def old_arcs(self, pid):
        """舊格式的弧線只打勾，沒寫正文實際的樣子；不能當成已經發生，要重新對一次。"""
        return any(not r.get("實際") for a in (self.y(f"作品/{pid}/規劃/全書.yaml") or {}).get("arcs", []) for r in a.get("到達", []))

    def upkeep_due(self, pid, st, changed=()):
        """寫完而從沒維護過的章；changed 列出的章，正文版本和上次維護時不同也算。"""
        if not self.p(self.bp(pid)).exists(): return None
        b = self.y(self.bp(pid)); kept = b.get("維護", {}) if all(r.get("號") for e in b.get("條目", []) for r in e["現況"]) and not self.old_arcs(pid) else {}; by = {}      # 舊格式的現況沒有編號：整部重新維護一次
        for s in st["順序"]: by.setdefault(st["場"][s]["章"], []).append(s)
        for ch, ids in by.items():
            if any(st["場"][s]["狀態"] != "完成" or st["場"][s].get("待重驗") for s in ids): continue
            if ch not in kept or (ch in changed and kept[ch] != {s: st["場"][s]["版"] for s in ids}): return ch
        return None

    def do_upkeep(self, pid, ch):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); b = self.y(self.bp(pid)); o = st["順序"]; ids = [s for s in o if st["場"][s]["章"] == ch]
        if self.old_arcs(pid):
            plan = self.y(P + "規劃/全書.yaml"); b["維護"] = {}
            for a in plan["arcs"]: a["到達"] = [r for r in a.get("到達", []) if r.get("實際")]
            self.wy(P + "規劃/全書.yaml", plan)
        if any(not r.get("號") for e in b["條目"] for r in e["現況"]):      # 舊格式：一段話裡混著計畫，分不出哪句有依據，全部重記
            b["維護"] = {}
            for e in b["條目"]: e["現況"] = [r for r in e["現況"] if r.get("號")]
        gone = []      # 依據的原句已經不在：直接拿掉，並告訴設定員，由它決定要不要照新的正文補回來
        for e in b["條目"]:
            bad = [r for r in e["現況"] if not self.alive(pid, st, r)]; gone += [f"{e['name']}（{r['據']}）：{r['內容']}" for r in bad]; e["現況"] = [r for r in e["現況"] if r not in bad]
        gone += [f"新增條目 {e['name']}：{e['body']}" for e in b["條目"] if not self.alive(pid, st, e["起"])]
        b["條目"] = [e for e in b["條目"] if self.alive(pid, st, e["起"])]; self.wy(self.bp(pid), b); by = {e["name"]: e for e in b["條目"]}; drop = []
        later = [e["name"] for e in b["條目"] if e["起"]["據"] in o and o.index(e["起"]["據"]) > o.index(ids[-1])]
        good = lambda x: x["scene"] in ids and len(self.norm(x["quote"])) >= 3 and self.norm(x["quote"]) in self.norm(self.text(pid, st, x["scene"]))
        v, bad = self.quoted("設定員", [("作者規則", self.rules(pid)), self.bible(pid, st, ids[-1], own=True, full=True, ids=True), ("後面的章才出現的條目（這裡只列名稱，這一章提到就用同一個名稱）", "、".join(later)), self.arcs(pid, st), ("依據已經消失的內容", "\n".join(gone)), ("這一章的正文", self.marked(pid, st, ids)), ("這次要交的", ASK["維護"])],
                             BIBLE_SCHEMA["設定維護"], f"設定維護 {ch}", lambda v: [x for k in ("facts", "new_entries", "arcs") for x in v[k]], good)
        src = lambda x: {"據": x["scene"], "版": st["場"][x["scene"]]["版"], "原句": x["quote"]}
        for x in v["new_entries"]:
            if not good(x): drop.append(x); continue
            if x["name"] in by:
                e = by[x["name"]]; v["facts"].append({"name": x["name"], "fact": x["body"], "scene": x["scene"], "quote": x["quote"], "said_by": "", "replaces": [], "closed": False})
                if e["起"]["據"] in o and o.index(e["起"]["據"]) > o.index(x["scene"]): e["起"] = src(x)      # 前面的章後來補寫到它：條目從那裡就成立
                continue
            by[x["name"]] = e = {**{k: x[k] for k in ENTRY}, "起": src(x), "現況": []}; b["條目"].append(e)
        for x in v["facts"]:
            if x["name"] not in by or not good(x): drop.append(x); continue
            e = by[x["name"]]
            if any(r["據"] == x["scene"] and self.norm(r["內容"]) == self.norm(x["fact"]) for r in e["現況"]): continue
            e["現況"].append({"號": self.fno(b), **src(x), "內容": x["fact"], "說": x["said_by"].strip(), "取代": [n for y in x["replaces"] for n in re.findall(r"F\d{3,}", y)], "了結": bool(x["closed"] and e["kind"] in TRACK)})
        plan = self.y(P + "規劃/全書.yaml"); A = {a["who"]: a for a in plan.get("arcs", [])}
        for a in A.values(): a["到達"] = [r for r in a.get("到達", []) if self.alive(pid, st, r)]      # 原句還在就算數，不靠設定員每次重報
        for x in v["arcs"]:
            a = A.get(x["who"]); step = next((s for s in (a or {}).get("steps", []) if self.norm(s) == self.norm(x["step"])), None)
            if not step or not good(x): drop.append(x); continue
            a["到達"] = [r for r in a["到達"] if r["步"] != step or r.get("實際")]
            if all(r["步"] != step for r in a["到達"]): a["到達"].append({"步": step, "實際": x["actual"], **src(x)})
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
        b["維護"][ch] = {s: st["場"][s]["版"] for s in ids}; st.setdefault("對帳", {}).pop(ch, None)
        self.wy(P + "規劃/全書.yaml", plan); self.wy(P + "進度.yaml", st); self.wy(P + f"審核/設定維護-{ch}.yaml", {**v, "依據消失": gone, "剔除": drop}); self.save_bible(pid, st, b)

    # ---------- 對帳：正文 ↔ 帳本、設定集、弧線、角色檔，兩個方向都查 ----------
    def audit_due(self, pid, st):
        """設定維護做完的章，都要對過一次帳。"""
        kept = self.y(self.bp(pid)).get("維護", {}); now = lambda ch: {s: st["場"][s]["版"] for s in st["順序"] if st["場"][s]["章"] == ch}      # 正文又改過的章，等重新維護後再對，不在每次小改後都對一次
        return next((ch for ch in st["章"] if ch in kept and ch not in st.get("對帳", {}) and now(ch) and kept[ch] == now(ch)), None)

    def do_audit(self, pid, ch):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); ids = [s for s in st["順序"] if st["場"][s]["章"] == ch]; b = self.y(self.bp(pid)); plan = self.y(P + "規劃/全書.yaml"); led = {s: self.y(P + f"帳本/{s}.yaml") for s in ids}; mind = {s: self.y(P + f"角色/{s}.yaml") for s in ids}
        rows = {}      # 編號 → (說明, 改內容的函式, 刪掉的函式)
        who = {f"{s}-帳{i}": e for s in ids for i, e in enumerate(led[s].get("entries", []), 1)}
        def put(k, text, box, item, field): rows[k] = (text, lambda t: item.update({field: t}), lambda: box.remove(item))
        for s in ids:
            for i, e in enumerate(led[s].get("entries", []), 1): put(f"{s}-帳{i}", f"（{e['kind']}）{e['content']}　知道的人：{'、'.join(e['known_by'])}", led[s]["entries"], e, "content")
            for i, (t, box, item, f) in enumerate(self.mind_rows(mind[s]), 1): put(f"{s}-人{i}", t, box, item, f)
        for e in b["條目"]:
            for r in e["現況"]:
                if r["據"] in ids and r.get("號"): put(r["號"], f"{e['name']}：{r['內容']}", e["現況"], r, "內容")
        for i, (a, r) in enumerate([(a, r) for a in plan.get("arcs", []) for r in a.get("到達", []) if r["據"] in ids and r.get("實際")], 1): put(f"弧{i}", f"{a['who']}：{r['實際']}", a["到達"], r, "實際")
        v, _ = self.call("設定員", [("這一章之前的情節", "\n".join(f"{s}：{self.y(P + f'帳本/{s}.yaml').get('summary', '')}" for s in self.before(st, ids[0]))), ("設定集條目名稱", "、".join(e["name"] for e in b["條目"])), ("這一章的正文", self.marked(pid, st, ids)), ("紀錄", "\n".join(f"{k}　{t[0]}" for k, t in rows.items())), ("這次要交的", ASK["對帳"])], BIBLE_SCHEMA["對帳"], f"對帳 {ch}")
        fixed = []; seen = set()
        for x in v["wrong"]:
            k = x["no"].strip()
            if k not in rows or k in seen: continue
            seen.add(k); t, set_, del_ = rows[k]; fixed.append({**x, "原": t}); (set_(x["fix"].strip()), who[k].update(known_by=x["known_by"]) if x["known_by"] and k in who else None) if x["fix"].strip() else del_()
        ok, bad = [], []; by = {e["name"]: e for e in b["條目"]}
        for x in v["missed"]:
            t = self.norm(self.text(pid, st, x["scene"])) if x["scene"] in ids else ""; q = self.norm(x["quote"])
            if len(q) < 3 or q not in t: bad.append(x); continue
            ok.append(x); led[x["scene"]].setdefault("entries", []).append({**{k: x[k] for k in ("kind", "who", "content", "known_by", "quote")}, "補": "對帳"})
            if x["entry"] in by: by[x["entry"]]["現況"].append({"號": self.fno(b), "據": x["scene"], "版": st["場"][x["scene"]]["版"], "原句": x["quote"], "內容": x["content"], "說": x["who"][0] if x["kind"] == "說法" and x["who"] else "", "取代": [], "了結": False})
        for s in ids:
            if led[s]: self.wy(P + f"帳本/{s}.yaml", led[s])
            if mind[s]: self.wy(P + f"角色/{s}.yaml", mind[s])
        st.setdefault("對帳", {})[ch] = {"筆數": len(rows), "改正": len(fixed), "補漏": len(ok)}; self.wy(P + "規劃/全書.yaml", plan); self.wy(P + "進度.yaml", st); self.wy(P + f"審核/對帳-{ch}.yaml", {"改正": fixed, "補漏": ok, "剔除": bad}); self.save_bible(pid, st, b); self.mind_page(pid, st)

    # ---------- 加深：每章開寫前，把這一章用得到的設定補到夠用 ----------
    def do_deepen(self, pid, ch):
        P = f"作品/{pid}/"; st = self.y(P + "進度.yaml"); b = self.y(self.bp(pid)); todo = [s for s in st["順序"] if st["場"][s]["章"] == ch and st["場"][s]["狀態"] == "待寫"]; n = self.cfg["每章加深上限_項"]
        v, _ = self.call("設定員", [("作者規則", self.rules(pid)), self.bible(pid, st, full=True), self.arcs(pid, st), self.minds(pid, st, todo[0]), ("已寫出的情節", "\n".join(f"{s}：{self.y(P + f'帳本/{s}.yaml').get('summary', '')}" for s in self.before(st, todo[0]) if st["場"][s]["版"])),
            ("即將開寫的場景卡", "\n\n".join(f"{s}\n{self.card_text(pid, s)}" for s in todo)), ("這次要交的", ASK["加深"].replace("{n}", str(n)))], BIBLE_SCHEMA["設定加深"], f"設定加深 {ch}"); by = {e["name"]: e for e in b["條目"]}
        for x in v["more"]:
            if x["name"] in by and x["scene"] in todo: by[x["name"]].setdefault("加深", []).append({"章": ch, "場": x["scene"], "內容": x["add"], "因": x["why"]})
        for x in v["new_entries"]:
            if x["name"] not in by: by[x["name"]] = e = {**{k: x[k] for k in ENTRY}, "起": {"據": "計畫"}, "現況": [], "因": f"{ch}：{x['why']}"}; b["條目"].append(e)
        for x in v["settled"]:
            if x["name"] in by: by[x["name"]].setdefault("加深", []).append({"章": ch, "場": todo[0], "內容": x["decision"], "因": x["why"]}); by[x["name"]]["undecided"] = x["left"].strip()
        st.setdefault("已加深章", []).append(ch); self.wy(P + "進度.yaml", st); self.wy(P + f"審核/設定加深-{ch}.yaml", v); self.save_bible(pid, st, b)

    def edit_bible(self, pid, st, ups, arcs, keep=False):
        """作者要求的設定改動：整條重寫，並讓受影響的章在下次送審前重新維護。回傳給驗收員看的前後差異。
        keep：回訪後系統自己的調整。正文沒變，所以從正文記下的事實照留；body 留空是拿掉一條沒用到的計畫。"""
        b = self.y(self.bp(pid)); chg = []; ups = ups if b else []      # 還沒建立設定集時不必改，建立時會讀到作者規則
        for u in ups:
            old = next((e for e in b["條目"] if e["name"] == u["name"]), None); new = {**{k: u[k] for k in ENTRY}, "起": {"據": "計畫"}, "現況": []}
            if keep and not u["body"].strip():
                if old and old["起"]["據"] == "計畫" and not old["現況"] and old["kind"] not in WORLD: b["條目"].remove(old); chg.append({"對象": f"設定集 {u['name']}（拿掉：計畫了但沒用到）", "原": self.entry_text({**old, "facts": []}, False), "新": ""})
                continue
            if keep and old: new = {**old, **{k: u[k] for k in ENTRY}}; chg.append({"對象": f"設定集 {u['name']}", "原": self.entry_text({**old, "facts": []}, False), "新": self.entry_text({**new, "facts": []}, False)}); b["條目"][b["條目"].index(old)] = new; continue
            chg.append({"對象": f"設定集 {u['name']}", "原": self.entry_text({**old, "facts": old["現況"]}, False) if old else "", "新": self.entry_text(new, False) + ("\n（由正文記下的事實已清空，下次維護時照新的正文重記，不是遺漏）" if old and old["現況"] else "")})
            if old:
                b["條目"][b["條目"].index(old)] = new
                for r in old["現況"] + [old["起"]]:
                    if r["據"] in st["場"]: b["維護"].pop(st["場"][r["據"]]["章"], None)
            else: b["條目"].append(new)
        plan = self.y(f"作品/{pid}/規劃/全書.yaml")
        for u in arcs:
            a = next((a for a in plan.get("arcs", []) if a["who"] == u["who"]), None)
            chg.append({"對象": f"人物弧線 {u['who']}", "原": {"change": a["change"], "steps": a["steps"]} if a else "", "新": {"change": u["change"], "steps": u["steps"]}})
            got = [r["步"] for r in a.get("到達", [])] if a and keep else []
            if got: u = {**u, "steps": [s for s in a["steps"] if s in got] + [s for s in u["steps"] if s not in got]}      # 已經走到的步驟不能被改寫掉
            if a: a.update(change=u["change"], steps=u["steps"], 到達=[r for r in a.get("到達", []) if r["步"] in u["steps"]])
            elif plan: plan["arcs"].append(dict(u))
        if arcs and plan: self.wy(f"作品/{pid}/規劃/全書.yaml", plan)
        if ups: self.save_bible(pid, st, b)
        return chg

    # ---------- 給作者看 ----------
    def save_bible(self, pid, st, b):
        self.wy(self.bp(pid), b); es = self.entries(pid, st); o = ["# 設定集", "", "要改直接在收件匣說，不必改這個檔案。每一條先寫設定（計畫），再寫正文已經寫出來的事；沒有後面那段的，就是還沒在故事裡出現。標「劇透」的是讀者或人物還不知道的事。", ""]
        op = [e for e in es if self.open_(e)]
        if op: o += ["## 還沒了結的事", "", *(f"- {e['kind']}　{e['name']}　" + (f"從 {self.spot(st, e['facts'][0]['據'])} 開始，最近一次在 {self.spot(st, e['facts'][-1]['據'])}" if e["facts"] else f"{self.spot(st, e['起']['據'])}提到" if e["起"]["據"] in st["場"] else "還沒寫到") for e in op), ""]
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
                if e.get("加深"): o += [f"後來補的設定：{m['內容'].strip()}" for m in e["加深"]] + [""]
                if (e.get("undecided") or "").strip(): o += [f"還沒決定：{e['undecided'].strip()}", ""]
                if e["facts"]: o += ["正文已經寫出來的：", *(f"- {self.spot(st, r['據'])}　{r['內容'].strip()}" + (f"（只有{r['說']}這樣說）" if r.get("說") else "") + ("　**到此了結**" if r.get("了結") else "") for r in e["facts"]), ""]
                if e["past"]: o += ["後來不再成立的：" + "；".join(r["內容"].strip() for r in e["past"]), ""]
        a = self.arcs(pid, st)[1]
        if a: o += ["## 人物弧線（劇透）", "", "```text", a, "```", ""]
        self.wr(f"作者/審閱/{pid}-設定集.md", "\n".join(o))
