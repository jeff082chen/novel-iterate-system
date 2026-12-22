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
