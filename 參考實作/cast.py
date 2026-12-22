"""人物的寫法。固定要寫的只有名字、性情、基本資料、想要什麼、怎麼說話；其他特徵從一份清單裡各挑幾樣。
格子固定，模型就一定填滿，結果每個人都有同一套東西；所以特徵用挑的，而且由程式檢查有沒有整組人都挑同一種。"""

KINDS = ("本事", "缺點", "執念", "習慣", "弱處", "遇到難處時", "常看錯的事", "祕密", "往事", "掛心的人", "不肯做的事", "立場")
OLD = {"copes_by": "遇到難處時", "avoids_by": "遇到難處時", "misjudges": "常看錯的事", "boundary": "不肯做的事"}
MAX = 4


def traits(c):
    """一個人的特徵。舊作品的固定欄位也換算成同一種形式。"""
    return [dict(t) for t in c.get("traits") or []] + [{"kind": k, "what": c[o]} for o, k in OLD.items() if (c.get(o) or "").strip()]


def person(c):
    o = [f"{c['name']}：{c['basics']}"]
    if c.get("nature"): o.append(f"  性情：{c['nature']}")
    if (c.get("want") or "").strip(): o.append(f"  想要：{c['want']}")
    o += [f"  {t['kind']}：{t['what']}" for t in traits(c)]
    o.append(f"  說話：{c['speech']}")
    if c.get("speech_samples"): o.append("  例：" + "／".join(c["speech_samples"]))
    return "\n".join(o)


def brief(c):
    return f"  {c['name']}：{c['basics'][:80]}" + "".join("｜" + x[:70] for x in [c.get("nature") or ""] + [f"{t['kind']}：{t['what']}" for t in traits(c)][:3] if x)


def set_field(c, field, value):
    """改一個欄位。traits 的 value 寫成「種類：內容」，取代同一種；內容空白就是拿掉。"""
    if field != "traits": c[field] = value; return
    k, _, w = value.replace(":", "：", 1).partition("："); k = k.strip()
    c["traits"] = [t for t in traits(c) if t["kind"] != k] + ([{"kind": k, "what": w.strip()}] if w.strip() else [])
    for o in OLD: c.pop(o, None)


def same_mold(cs):
    """整組人是不是同一個模子。四人以上才查。"""
    n = len(cs); o = []
    if n < 4: return o
    for k in KINDS:
        who = [c["name"] for c in cs if any(t["kind"] == k for t in traits(c))]
        if len(who) > (n + 1) // 2: o.append(f"{len(who)}／{n} 個人都寫了「{k}」（{'、'.join(who)}），最多 {(n + 1) // 2} 個")
    o += [f"{c['name']}寫了 {len(traits(c))} 樣特徵，最多 {MAX} 樣" for c in cs if len(traits(c)) > MAX]
    return o


def same_arcs(arcs, cs):
    """是不是每個人都被安排了改變。"""
    who = {a["who"] for a in arcs}; n = len(cs)
    return [f"{n} 個主要人物全部都有弧線。至少一個人應該從頭到尾沒有變，或只是被別人的變化影響；拿掉最勉強的一條"] if n >= 4 and all(c["name"] in who for c in cs) else []


# 欄位比不出意思上的雷同，請查核員看。常見的慣性只列在這裡給檢查的人看，不寫進規劃師的提示：寫給寫的人看，就會變成模板。
SAME = {"type": "object", "additionalProperties": False, "required": ["items"], "properties": {"items": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["who", "what", "change"], "properties": {"who": {"type": "array", "items": {"type": "string"}}, "what": {"type": "string"}, "change": {"type": "string"}}}}}}
SAME_Q = ("看整組人像不像同一個模子做的，不評單一個人好不好。只列這三種："
    "一、兩個以上的人只有職業和年紀不同，遇到事情的反應會一樣；"
    "二、好幾個人的性情或弧線，換掉名字就是同一句話，或都是同一種改變；"
    "三、某個人只有一個標籤，拿掉那個標籤就不知道他是誰。\n"
    "模型寫人物有固定的慣性，請特別對照：先答應再說、做不到才躲；答應太快，後來學會先講清楚條件；不講心事，後來比較肯講；從依賴別人變成自己負責；嘴硬心軟；愛算帳、凡事講價；不多話但什麼都看得準的年長者；老實講規矩的年輕人。一個人這樣不算錯，兩個以上的人都這樣、或弧線多半是同一種改變才列。\n"
    "who 寫是哪些人，what 用一句話寫他們哪裡一樣，change 寫改哪一個人、往什麼方向改，只給方向，不要替他想好新設定。最多三項，最明顯的先列。沒有就交空清單。")
