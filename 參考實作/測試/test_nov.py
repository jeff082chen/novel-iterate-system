"""控制流程測試：python3 -m unittest（使用假模型，零費用）。"""
import os, shutil, subprocess, tempfile, unittest, json, re, sys, time
from pathlib import Path
import yaml
H = Path(__file__).resolve().parent; NOV = H.parent / "nov.py"

class T(unittest.TestCase):
    def setUp(s):
        s.t = tempfile.TemporaryDirectory(); s.w = Path(s.t.name) / "ws"; s.log = Path(s.t.name) / "calls"; s.log.write_text("")
        s.run_("init"); (Path(s.t.name) / "i.txt").write_text("測試構想\n語言：敘述與對白都用國語"); s.run_("new", "P01", str(Path(s.t.name) / "i.txt"))
    def tearDown(s): s.t.cleanup()
    def run_(s, *a, **env):
        r = subprocess.run([sys.executable, str(NOV), str(s.w), *a], capture_output=True, text=True,
                           env={**os.environ, "PATH": f"{H/'bin'}:{os.environ['PATH']}", "FAKE_LOG": str(s.log), **env})
        s.assertNotIn("Traceback", r.stderr, r.stderr); return r
    def tick(s, n=60, **e): return s.run_("tick", "--tasks", str(n), **e).stdout
    def done(s):
        """跑到系統自己停下來為止。run.py 會先做好一份範本，這裡直接複製；單獨執行時就現場跑。"""
        t = os.environ.get("NOV_TPL")
        if not t: s.tick(200); return
        shutil.rmtree(s.w); shutil.copytree(Path(t) / "ws", s.w); s.log.write_text((Path(t) / "calls").read_text())
    def st(s, p="P01"): return yaml.safe_load((s.w / f"作品/{p}/進度.yaml").read_text())
    def calls(s): return len(s.log.read_text().splitlines())
    def reply(s, i): return (s.w / f"作者/回覆/I{i:04d}.md").read_text()
    def cfg(s, **k):
        f = s.w / "系統/設定.yaml"; c = yaml.safe_load(f.read_text()); c.update(k); f.write_text(yaml.safe_dump(c, allow_unicode=True))

    def test_01_完整流程到送審且等待不花錢(s):
        out = s.tick(); s.assertEqual(s.st()["篇"]["A01"]["狀態"], "待作者審閱"); s.assertTrue((s.w / "作者/審閱/P01-A01-v1/正文.md").exists())
        n = s.calls(); s.tick(); s.tick(); s.assertEqual(n, s.calls())
    def test_02_規劃有缺漏不得寫正文(s):
        out = s.tick(FAKE_GAP="1"); s.assertIn("缺漏", out); s.assertTrue(all(x["版"] == 0 for x in s.st()["場"].values()))
        s.assertFalse(list((s.w / "作品/P01").glob("正文/*/v*.md")))
    def test_03_付費後提交前當機_重啟不重複付費(s):
        s.tick(4); n = s.calls(); s.tick(1, NOV_CRASH="after_call"); s.assertEqual(s.calls(), n + 1)
        out = s.tick(1); s.assertIn("上次中斷", out); s.assertIn("沿用已付費結果", out); s.assertEqual(s.calls(), n + 1)
    def test_04_寫檔後提交前當機_退回一致狀態(s):
        s.tick(8); a = s.st(); s.tick(1, NOV_CRASH="before_commit"); s.tick(0); s.assertEqual(a, s.st()); s.assertTrue(any((s.w / "系統/救援").iterdir()))
    def test_05_核准版本不符要拒絕_正確才生效一次(s):
        s.done(); s.run_("say", "核准 P01 A01 v9"); s.run_("say", "核准 P01 A01 v1"); s.tick(); s.assertIn("已拒絕", s.reply(1)); s.assertIn("已核准", s.reply(2))
        s.assertEqual(s.st()["篇"]["A01"]["核准版"], 1); s.run_("say", "核准 P01 A01 v1"); s.tick(); s.assertIn("已拒絕", s.reply(3))
    def test_06_核准不會確認暫定設定_無回應不視為同意(s):
        for _ in range(5): s.tick()
        s.assertEqual(s.st()["篇"]["A01"]["狀態"], "待作者審閱"); s.assertFalse((s.w / "作品/P01/正式版").exists())
    def test_07_未核准時後續試寫有上限(s):
        s.cfg(未核准篇後可先寫場數=1); out = s.tick(); s.assertIn("上限", out); s.assertEqual(sum(x["狀態"] == "完成" for x in s.st()["場"].values()), 3)
    def test_08_月上限(s):
        s.cfg(月上限_USD=0.4); out = s.tick(); s.assertIn("額度不足", out); [s.tick() for _ in range(3)]; n = s.calls(); s.tick(); s.assertEqual(n, s.calls())
        s.assertLessEqual(sum(json.loads(l)["usd"] for l in (s.w / "系統/執行/費用.jsonl").read_text().splitlines() if "結算" in l), 0.4)
        s.run_("say", "全部暫停"); s.tick(); s.assertIn("已全部暫停", s.reply(1))
    def test_09_指令先於下一項工作_暫停後不再呼叫(s):
        s.tick(6); n = s.calls(); s.run_("say", "全部暫停"); s.tick(); s.assertEqual(n, s.calls()); s.run_("say", "恢復"); s.tick(1); s.tick(1); s.assertGreater(s.calls(), n)
    def test_10_執行期間規則改變_結果不採用(s):
        s.tick(10); rule = s.w / "作者/規則/P01.md"
        out = s.tick(20, FAKE_EDIT=str(rule)); 
        s.assertIn("前提被改動", out); s.assertIn("執行期間新增", rule.read_text()); Path(str(rule) + ".done").unlink(missing_ok=True); out = s.tick(); s.assertIn("已寫", (s.w / "作者/狀況.md").read_text())
    def test_11_作者親改正文_保留兩版(s):
        s.done(); f = s.w / "作品/P01/正文/S001/v1.md"; o = f.read_text(); f.write_text("作者自己寫的版本，完全不同。\n"); s.tick()
        s.assertEqual(f.read_text(), o); v = s.st()["場"]["S001"]["版"]; s.assertGreater(v, 1); s.assertIn("作者自己寫", (s.w / f"作品/P01/正文/S001/v{v}.md").read_text())
    def test_12_改稿平手不取代原稿_輪數有上限(s):
        s.tick(8); s.tick(3, FAKE_MUST="1"); s.tick(8, FAKE_MUST="1", FAKE_BETTER="平手"); r = [x for x in s.st()["場"].values() if x.get("版")]; s.assertTrue(r)
        for x in r: s.assertLessEqual(x["末版"], 6)
    def test_13_只會改變偏愛位置的評審_視為平手(s):
        s.tick(9, FAKE_BETTER="甲"); s.assertIn("平手，留前者", (s.w / "作者/審閱/P01-試筆/說明.md").read_text())
    def test_14_切換專案不串稿(s):
        s.tick(9); a = s.st(); s.run_("new", "P02", str(Path(s.t.name) / "i.txt")); s.run_("say", "切換專案 P02"); s.tick(6); s.assertEqual(a, s.st()); s.assertTrue(s.st("P02")["篇"])
    def test_15_修改指令完成後驗收_並產生新送審版與差異(s):
        s.done(); s.run_("say", "S001 那場請改短一點"); s.tick(FAKE_BETTER="平手"); s.assertIn("驗收：達成", s.reply(1)); s.assertTrue((s.w / "作者/審閱/P01-A01-v2/差異.md").exists())
    def test_16_驗收兩次未達成_交回作者(s):
        s.done(); s.run_("say", "S001 那場請改短一點"); s.tick(FAKE_VERDICT="未達成"); s.assertIn("狀態：待作者", s.reply(1))
    def test_17_常設規則原句照錄(s):
        s.run_("say", "以後所有作品都不要寫下雨"); s.tick(1); s.assertIn("- 以後所有作品都不要寫下雨（I0001）", (s.w / "作者/規則/全域.md").read_text())
    def test_18_同時兩個工作輪只有一個執行(s):
        env = {**os.environ, "PATH": f"{H/'bin'}:{os.environ['PATH']}", "FAKE_SLEEP": "1.5"}
        p = subprocess.Popen([sys.executable, str(NOV), str(s.w), "tick", "--tasks", "1"], env=env, stdout=subprocess.DEVNULL); time.sleep(.7); s.assertIn("另一個工作輪", s.tick(1)); p.wait()
    def test_21_中斷時作者剛寫的指示不會遺失(s):
        s.tick(3); s.run_("tick", "--tasks", "1", NOV_CRASH="before_commit"); s.run_("say", "以後所有作品都不要寫下雨"); (s.w / "作者/規則/類型/日常.md").write_text("- 新檔\n")
        s.tick(1); s.assertIn("下雨", s.reply(1)); s.assertTrue((s.w / "作者/規則/類型/日常.md").exists())
    def test_22_全書核准後繼續迭代_正式版不動_最後收斂(s):
        s.tick(20); s.tick(200, FAKE_DEEP="1"); s.run_("say", "核准 P01 A01 v1"); s.tick(1); f = s.w / "作品/P01/正式版/A01.md"; o = f.read_text(); s.cfg(連續空手幾次就收斂=5); s.tick(200, FAKE_DEEP="1", FAKE_BETTER_NEW="1")
        s.assertTrue(any(x["狀態"] == "採用" for x in s.st()["深化"])); s.assertEqual(f.read_text(), o); s.assertGreater(s.st()["篇"]["A01"]["送審版"], 1)
        s.tick(400); n = s.calls(); s.assertIn("收斂", s.tick()); s.assertEqual(n, s.calls())
    def test_25_觀感類改動平手不採用(s):
        s.tick(200, FAKE_DEEP="1"); xs = [x for x in s.st()["深化"] if x["鏡頭"] == "評論"]; s.assertTrue(xs); s.assertTrue(all(x["狀態"] == "未採用" for x in xs))
    def test_26_累積變差會退回基準版(s):
        s.done(); f = s.w / "作品/P01/進度.yaml"; d = s.st(); sc = d["場"]["S001"]; sc.update(未驗漂移=9, 基準版=1); (s.w / "作品/P01/正文/S001/v50.md").write_text("變差的版本。\n"); sc.update(版=50, 末版=50); f.write_text(yaml.safe_dump(d, allow_unicode=True, sort_keys=False))
        [s.tick(1, FAKE_OLD="1") for _ in range(3)]; s.assertEqual(s.st()["場"]["S001"]["版"], 1); s.assertEqual(s.run_("report").returncode, 0)
    def test_27_暫停深化不影響新稿(s):
        s.tick(5); s.run_("say", "暫停深化"); s.tick(200); st = s.st(); s.assertEqual(st["篇"]["A01"]["狀態"], "待作者審閱"); n = s.calls(); s.tick(); s.assertEqual(n, s.calls())
    def test_29_採用率最高的鏡頭不會獨占(s):
        s.tick(n=60); sys.path.insert(0, str(NOV.parent)); import nov; ws = nov.WS(s.w); st = s.st()
        st["深化"] = [{"編號": f"X{i}", "鏡頭": "重讀", "場": "S001", "狀態": "採用", "組": "重讀全書1#1", "目標": "x"} for i in range(10)]
        for k in [k for k in st["巡迴"] if not k.startswith("重讀")]: del st["巡迴"][k]
        st["巡迴"] = {"重讀:全書1": {"次": 3, "空手": 0, "場數": 1, "當時採用": 0}}
        s.assertNotIn("重讀", ws.next_deep("P01", st))
    def test_28_巡迴次數有上限_即使評審永遠偏好新稿(s):
        s.cfg(同一單位最多巡幾次=3); s.tick(900, FAKE_DEEP="1", FAKE_BETTER_NEW="1"); s.assertTrue(all(r["次"] <= 4 for r in s.st()["巡迴"].values())); n = s.calls(); s.tick(FAKE_DEEP="1", FAKE_BETTER_NEW="1"); s.assertEqual(n, s.calls())
    def test_23_待查題會派給研究員_提問不含正文(s):
        s.tick(FAKE_ASK="1"); q = [json.loads(l) for l in (s.w / "系統/執行/費用.jsonl").read_text().splitlines() if '"研究員"' in l]; s.assertTrue(q)
        for r in q: i = (s.w / f"系統/執行/呼叫/{r['key']}/輸入.md").read_text(); s.assertNotIn("正文第一句", i); s.assertNotIn("甲乙", i)
    def test_24_作者改用另一種試筆(s):
        s.tick(14); s.run_("say", "P01 改用試筆 3"); s.tick(1); s.assertIn("改用試筆 3", s.reply(1)); st = s.st(); s.assertEqual(st["規劃待辦"], ["聲音對齊"]); s.assertEqual(st["場"]["S002"]["狀態"], "待寫")
        s.tick(); s.assertEqual(s.st()["篇"]["A01"]["狀態"], "待作者審閱")
    def test_19_每日檢查(s): s.tick(); s.assertEqual(s.run_("doctor").returncode, 0)
    def test_20_切換後對舊專案下指令_核准仍綁定原專案(s):
        s.done(); s.run_("new", "P02", str(Path(s.t.name) / "i.txt")); s.run_("say", "切換專案 P02"); s.run_("say", "核准 P01 A01 v1"); s.tick(2); s.assertEqual(s.st()["篇"]["A01"]["狀態"], "已核准")
    def test_30_壞輸出不會被重用_連續失敗會停(s):
        s.cfg(每章加深上限_項=0); s.tick(13); a = s.st(); s.assertEqual(a["場"]["S001"]["狀態"], "完成"); n = s.calls(); o = s.tick(FAKE_BAD="1"); s.assertIn("缺少正文標籤", o); s.assertEqual(s.st()["場"], a["場"]); s.tick(FAKE_BAD="1"); s.tick(FAKE_BAD="1"); s.assertGreaterEqual(s.calls(), n + 3)
        n = s.calls(); s.assertIn("連續失敗 3 次", s.tick(FAKE_BAD="1")); s.assertEqual(n, s.calls())
        (s.w / "系統/執行/失敗.json").unlink(); s.tick(); s.assertEqual(s.st()["篇"]["A01"]["狀態"], "待作者審閱")
    def test_31_額度用盡時_前面的自然語言不擋住固定指令(s):
        s.done(); s.cfg(月上限_USD=0.0001); s.run_("say", "S001 那場請改短一點"); s.run_("say", "核准 P01 A01 v1"); s.tick(); s.assertEqual(s.st()["篇"]["A01"].get("核准版"), 1)
    def test_32_全部暫停時不解讀自然語言_恢復後才處理(s):
        s.done(); s.run_("say", "全部暫停"); s.tick(); n = s.calls(); s.run_("say", "S001 那場請改短一點"); s.tick(); s.assertEqual(n, s.calls())
        s.run_("say", "恢復"); s.tick(); s.assertGreater(s.calls(), n); s.assertTrue(list((s.w / "系統/指令").glob("I0003.yaml")))
    def adopted(s):
        s.tick(20); s.tick(200, FAKE_DEEP="1", FAKE_BETTER_NEW="1"); xs = [x for x in s.st()["深化"] if x["狀態"] == "採用"]; s.assertGreater(len(xs), 1); return xs
    def text(s, v): return (s.w / f"作品/P01/正文/S001/v{v}.md").read_text()
    def test_33_還原最後一項_回到改動前(s):
        x = max(s.adopted(), key=lambda x: x["版"]); s.assertEqual(x["版"], s.st()["場"]["S001"]["版"]); s.run_("say", "暫停深化"); s.run_("say", f"還原 {x['編號']}"); s.tick(2)
        s.assertIn("已還原", s.reply(2)); s.assertEqual(s.text(s.st()["場"]["S001"]["版"]), s.text(x["原版"])); s.run_("say", f"還原 {x['編號']}"); s.tick(1); s.assertIn("已拒絕", s.reply(3))
    def test_34_還原較早的一項_交改稿者只撤這項並驗收(s):
        x = min(s.adopted(), key=lambda x: x["版"]); s.run_("say", "暫停深化"); s.run_("say", f"還原 {x['編號']}"); s.tick(2); s.assertIn("執行中", s.reply(2)); s.assertEqual(s.st()["場"]["S001"]["狀態"], "待改"); s.tick(); s.assertIn("驗收：達成", s.reply(2))
    def test_35_作者親手寫的句子_迭代不得改掉(s):
        s.done(); f = s.w / "作品/P01/正文/S001/v1.md"; f.write_text(f.read_text() + "這一句是作者親手加上去的。\n"); s.tick(300, FAKE_DEEP="1", FAKE_BETTER_NEW="1")
        s.assertIn("作者親手加上去", s.text(s.st()["場"]["S001"]["版"])); s.assertTrue(s.st()["場"]["S001"]["作者句"])
    def test_36_附寫規則後中斷_重做不會寫兩次(s):
        s.run_("say", "以後所有作品都不要寫下雨"); s.tick(1, NOV_CRASH="before_commit"); s.tick(1); s.assertEqual((s.w / "作者/規則/全域.md").read_text().count("不要寫下雨"), 1)
    def test_37_作者要求的改動_成為新的漂移基準(s):
        s.done(); s.run_("say", "S001 那場請改短一點"); s.tick(FAKE_BETTER="平手"); sc = s.st()["場"]["S001"]; s.assertEqual(sc["基準版"], sc["版"])
    def test_38_步驟執行中作者改正文_不會混進系統提交(s):
        s.done(); s.run_("say", "S002 那場請改短一點"); f = s.w / "作品/P01/正文/S001/v1.md"; o = f.read_text()
        env = {**os.environ, "PATH": f"{H/'bin'}:{os.environ['PATH']}", "FAKE_SLEEP": "2"}
        p = subprocess.Popen([sys.executable, str(NOV), str(s.w), "tick", "--tasks", "1"], env=env, stdout=subprocess.DEVNULL); time.sleep(1.2); f.write_text("作者在執行期間改的整場。\n"); p.wait()
        s.tick(1); s.assertEqual(f.read_text(), o); s.assertIn("作者在執行期間改的", s.text(s.st()["場"]["S001"]["版"]))
    def test_39_作者把設定檔改壞_還原並保留副本(s):
        s.done(); f = s.w / "作品/P01/規劃/場景/S001.yaml"; o = f.read_text(); f.write_text("title: [沒有結尾\n"); s.assertIn("不是有效的 YAML", s.tick(1)); s.assertEqual(f.read_text(), o); s.assertTrue(list((s.w / "系統/救援").rglob("S001.yaml")))
    def test_40_暫停深化時_已採用的改動仍會入帳(s):
        s.done(); f = s.w / "作品/P01/進度.yaml"; d = s.st(); d["場"]["S001"].update(版=9, 末版=9, 待重驗=True); f.write_text(yaml.safe_dump(d, allow_unicode=True, sort_keys=False)); (s.w / "作品/P01/正文/S001/v9.md").write_text(s.text(1))
        s.assertNotEqual(s.run_("doctor").returncode, 0); s.run_("say", "暫停深化"); s.tick(); s.assertNotIn("待重驗", s.st()["場"]["S001"]); s.assertEqual(s.run_("doctor").returncode, 0)
    def test_41_改時空與新增人物_寫進設定並驗收(s):
        s.done(); s.run_("say", "時空改成一九九〇年代"); s.tick(); d = yaml.safe_load((s.w / "作品/P01/設定.yaml").read_text()); s.assertEqual(d["premise"], "假的value欄位"); s.assertIn("驗收：達成", s.reply(1)); s.assertTrue(list((s.w / "作品/P01/審核").glob("I0001-設定變更.yaml")))
    def test_42_超過作者預定的篇幅_不採用並排刪減(s):
        s.tick(12); s.cfg(篇幅容許倍數=0.1)
        for f in (s.w / "作品/P01/規劃/場景").glob("*.yaml"): c = yaml.safe_load(f.read_text()); c["length"] = "約100字"; f.write_text(yaml.safe_dump(c, allow_unicode=True))
        s.tick(200, FAKE_DEEP="1", FAKE_BETTER_NEW="1"); xs = s.st()["深化"]; s.assertTrue(any(x.get("篇幅") for x in xs)); s.assertTrue(xs); s.assertFalse([x for x in xs if x["狀態"] == "採用"]); s.assertTrue(all("超過篇幅" in x["理由"] for x in xs if x["狀態"] == "未採用")); s.assertTrue([1 for f in (s.w / "作者/審閱").glob("P01-A01-v*/待決.md") if "超過你預定的約100字" in f.read_text()]); s.assertEqual(s.run_("report").returncode, 0)
    def test_43_刪除場景_後文複核_編號不重用(s):
        s.cfg(未核准篇後可先寫場數=9); s.tick(200, FAKE_SCENES="3"); n = len(s.st()["順序"]); s.run_("say", "把 S002 刪掉"); s.tick(1); d = s.st(); s.assertEqual(len(d["順序"]), n - 1); s.assertIn("S002", d["已移除"]); s.assertEqual(d["場"]["S003"]["狀態"], "待複核")
        s.tick(200); s.assertIn("驗收：達成", s.reply(1)); s.assertEqual(s.run_("doctor").returncode, 0); s.assertGreater(s.st()["篇"]["A01"]["送審版"], 1)
    def test_44_收斂後作者給新規則_鏡頭重新開放(s):
        s.tick(400); a = {k: v["次"] for k, v in s.st()["巡迴"].items()}; s.run_("say", "以後所有作品都不要寫下雨"); s.tick(400); b = s.st()["巡迴"]
        for k in a: s.assertGreater(b[k]["次"], a[k], k)
    def test_45_改稿途中核准_正式版生效且改完仍會送審(s):
        s.done(); s.run_("say", "S001 那場請改短一點"); s.tick(1); s.run_("say", "核准 P01 A01 v1"); s.tick(1); a = s.st()["篇"]["A01"]; s.assertEqual((a["狀態"], a["核准版"]), ("寫作中", 1)); s.tick(FAKE_BETTER="平手"); s.assertEqual(s.st()["篇"]["A01"]["送審版"], 2)
    def test_46_切換專案不越過前面的指示(s):
        s.done(); s.run_("new", "P02", str(Path(s.t.name) / "i.txt")); s.run_("say", "S001 那場請改短一點"); s.run_("say", "切換專案 P02"); s.run_("say", "確認 D01"); s.tick(3)
        g = lambda i: yaml.safe_load((s.w / f"系統/指令/I{i:04d}.yaml").read_text()); s.assertEqual((g(1)["原話"][:4], g(1)["專案"]), ("S001", "P01")); s.assertIn("切換", g(2)["原話"]); s.assertEqual(g(3)["專案"], "P02")
    def asked(s, k): return sum("【問題】" in x and k in x for x in (y.read_text() for y in (s.w / "系統/執行/呼叫").glob("*/輸入.md")))
    def test_47_同一題只查一次(s):
        s.tick(FAKE_ASK="1"); s.assertEqual(len([q for q in s.st()["待查"] if "某條鐵路" in q["問題"] and "結果" in q]), 4); s.assertEqual(s.asked("某條鐵路支線"), 1); s.assertTrue(list((s.w / "共用/考據").glob("K*.yaml")))
    def test_52_含人名的問題不送出(s):
        s.tick(FAKE_ASK="甲乙在二〇二三年住過的宿舍叫什麼名字"); s.assertEqual(s.asked("住過的宿舍"), 0); s.assertTrue(any(x.get("結果") == "查無" for x in s.st()["待查"])); s.assertEqual(s.st()["篇"]["A01"]["狀態"], "待作者審閱")
    def test_48_作者改到舊版檔_不蓋掉現行版(s):
        s.done(); s.run_("say", "S001 那場請改短一點"); s.tick(FAKE_BETTER="平手"); v = s.st()["場"]["S001"]["版"]; s.assertGreater(v, 1); f = s.w / "作品/P01/正文/S001/v1.md"; f.write_text("作者改了舊版。\n"); s.tick(1)
        sc = s.st()["場"]["S001"]; s.assertEqual(sc["版"], v); s.assertIn("舊版 v1", "".join(sc["殘留"])); s.assertIn("作者改了舊版", s.text(sc["末版"]))
    def test_49_換試筆後_重寫的稿子仍會被五種鏡頭看過並重新送審(s):
        s.done(); s.run_("say", "P01 改用試筆 3"); s.tick(1); d = s.st(); s.assertEqual(d["巡迴"], {}); s.assertFalse((s.w / "作品/P01/帳本/S002.yaml").exists()); s.tick(); s.assertIn("重讀:全書1", s.st()["巡迴"]); s.assertEqual(s.st()["篇"]["A01"]["送審版"], 2)
    def test_50_收斂後反覆喚醒_不產生提交(s):
        s.done(); s.tick(); g = lambda: subprocess.run(["git", "rev-list", "--count", "HEAD"], cwd=s.w, capture_output=True, text=True).stdout; a = g(); s.tick(); s.tick(); s.assertEqual(a, g())
    def test_51_寫手與查核員拿得到時空(s):
        s.tick(12); xs = [p.read_text() for p in (s.w / "系統/執行/呼叫").glob("*/輸入.md")]; s.assertTrue([x for x in xs if "【場景卡】" in x and "【時空】" in x]); s.assertTrue([x for x in xs if "【待查正文】" in x and "【時空】" in x])
        ws = __import__("importlib").import_module("nov") if sys.path.insert(0, str(NOV.parent)) is None else None; w = ws.WS(s.w); d = w.y("作品/P01/設定.yaml"); d["characters"].append({**d["characters"][0], "name": "丙丁"}); d["relations"] = [{"a": "甲乙", "b": "丙丁", "a_to_b": "欠他錢", "b_to_a": "不知道"}]; w.wy("作品/P01/設定.yaml", d)
        s.assertIn("欠他錢", w.cast("P01", ["甲乙", "丙丁"])); s.assertNotIn("欠他錢", w.cast("P01", ["甲乙"]))
    def test_53_建立已存在的作品會被拒絕(s):
        s.tick(5); a = s.st(); s.assertNotEqual(s.run_("new", "P01", str(Path(s.t.name) / "i.txt")).returncode, 0); s.assertEqual(a, s.st())
    def test_54_同一鏡頭先看次數最少的單位(s):
        s.tick(200, FAKE_SCENES="3"); sys.path.insert(0, str(NOV.parent)); import nov; ws = nov.WS(s.w); st = s.st(); st["深化"] = []
        for k in list(st["巡迴"]):
            if k.startswith("考據"): del st["巡迴"][k]
            else: st["巡迴"][k].update(次=12, 重置於=0)
        st["巡迴"]["考據:S001"] = {"次": 3, "空手": 0, "場數": 1, "當時採用": 0}; t = ws.next_deep("P01", st); s.assertEqual(t[0], "考據規劃"); s.assertNotEqual(t[2].split("、")[0], "S001")
    def test_55_讀者說拖的段落_追到是哪項改動並排刪減(s):
        s.tick(200, FAKE_DEEP="1", FAKE_BETTER_NEW="1"); sys.path.insert(0, str(NOV.parent)); import nov; ws = nov.WS(s.w); st = s.st(); sc = st["場"]["S001"]; x = [x for x in st["深化"] if x["場"] == "S001" and x["狀態"] == "採用" and x["版"] == sc["版"]][0]; a = ws.rate(st, x["鏡頭"])
        for y in st["深化"]: y.pop("拖累", None); y.pop("篇幅", None)
        a = ws.rate(st, x["鏡頭"]); q = ws.text("P01", st, "S001")[:16]; v = {"dull": [{"quote": q, "note": ""}], "ai_taste": [], "best": []}; ws.blame("P01", st, ["S001", "S002"], v); s.assertTrue(x["拖累"]); s.assertLess(ws.rate(st, x["鏡頭"]), a); s.assertIn("覺得這裡拖", ws.past(st, x["鏡頭"], ["S001"]))
        ws.trim("P01", st, ["S001", "S002"], "t", v["dull"]); t = st["深化"][-1]; s.assertEqual((t["場"], t["狀態"]), ("S001", "待做")); s.assertIn(q, t["目標"]); s.assertLess(t["篇幅"], ws.size(ws.text("P01", st, "S001"))); n = len(st["深化"]); ws.trim("P01", st, ["S001"], "t", v["dull"]); s.assertEqual(n, len(st["深化"]))
    def test_56_每場考據有自己的輪數上限(s):
        s.tick(400, FAKE_DEEP="1", FAKE_BETTER_NEW="1"); r = s.st()["巡迴"]; s.assertTrue([k for k in r if k.startswith("考據")]); s.assertLessEqual(max(v["次"] - v.get("重置於", 0) for k, v in r.items() if k.startswith("考據")), 3)
    def test_57_查無的題目下次再問會真的重查_最多兩次(s):
        s.tick(5); sys.path.insert(0, str(NOV.parent)); import nov; ws = nov.WS(s.w); n = []; none = {"verdict": "查無", "answer": "", "valid_for": "", "sources": [], "method": "", "fails_when": ""}
        ws.call = lambda *a, sample=0, **k: (n.append(sample), (none, "x"))[1]
        for _ in range(4): ws.lookup("P01", "某地某年的公車票價", "t")
        s.assertEqual(n, [0, 1])
    def test_58_回答待作者的指示後_舊的那則會結案(s):
        s.done(); s.run_("say", "結尾要用哪一種比較好"); s.tick(1); g = lambda i: yaml.safe_load((s.w / f"系統/指令/I{i:04d}.yaml").read_text())["狀態"]; s.assertEqual(g(1), "待作者"); s.run_("say", "選第二種"); s.tick(1); s.assertEqual(g(1), "已完成"); s.assertIn("I0002 接手", s.reply(1))
    def test_59_直接改規則檔與加入對照作品_鏡頭會重新看(s):
        s.tick(400); a = {k: v["次"] for k, v in s.st()["巡迴"].items()}; f = s.w / "作者/規則/全域.md"; f.write_text(f.read_text() + "- 不要寫下雨\n"); s.tick(400); b = {k: v["次"] for k, v in s.st()["巡迴"].items()}
        for k in a: s.assertGreater(b[k], a[k], k)
        d = s.w / "共用/參考作品/原文"; d.mkdir(parents=True, exist_ok=True); (d / "作者提供-新.txt").write_text("他推開門，外面沒有人。" * 200); s.tick(400); c = s.st()["巡迴"]; s.assertGreater(c["對標:C01"]["次"], b.get("對標:C01", 0)); s.assertEqual(c["重讀:全書1"]["次"], b["重讀:全書1"])
    def test_60_別的步驟成功不會解除停手(s):
        for _ in range(3): s.tick(FAKE_BAD="1")
        n = s.calls(); s.run_("say", "暫停深化"); s.tick(1); s.tick(FAKE_BAD="1"); s.assertEqual(n, s.calls())
    def test_61_評論提過但沒贏的改動_列進審閱包(s):
        s.tick(200, FAKE_DEEP="1", FAKE_BETTER="平手"); f = sorted((s.w / "作者/審閱").glob("P01-A01-v*/待決.md"))[-1].read_text(); s.assertRegex(f.split("沒有贏的地方")[1], r"- S001　")

    def test_62_沒寫語言不建立_寫了就成為作品規則(s):
        f = Path(s.t.name) / "j.txt"; a = s.st(); f.write_text("只有構想，提到語言但沒有決定"); r = s.run_("new", "P02", str(f)); s.assertNotEqual(r.returncode, 0); s.assertIn("語言", r.stderr); s.assertFalse((s.w / "作品/P02").exists()); s.assertEqual(a, s.st())
        f.write_text("構想\n- 語言：對白用國語，不用方言\n人稱：第三人稱"); s.assertEqual(s.run_("new", "P02", str(f)).returncode, 0); t = (s.w / "作者/規則/P02.md").read_text(); s.assertIn("- 語言：對白用國語，不用方言\n- 人稱：第三人稱\n", t); s.assertNotIn("第三人稱", (s.w / "作者/規則/P01.md").read_text())
        s.run_("say", "切換專案 P02"); s.tick(12); d = s.w / "系統/執行/呼叫"; got = {k: any(x.joinpath("系統.md").read_text().startswith(k) and "對白用國語，不用方言" in x.joinpath("輸入.md").read_text() for x in d.iterdir()) for k in ("你是長篇小說的規劃者", "你是小說作者")}; s.assertTrue(all(got.values()), got)
    # ---------- 設定集 ----------
    def bib(s): return yaml.safe_load((s.w / "作品/P01/設定集.yaml").read_text())
    def packs(s): return [(d.name, (d / "系統.md").read_text(), (d / "輸入.md").read_text()) for d in (s.w / "系統/執行/呼叫").iterdir()]
    def test_63_設定集在篇章之前建立_每章寫完維護一次(s):
        s.tick(3); s.assertTrue(s.bib()["條目"]); s.assertEqual(s.st()["規劃待辦"], ["角色起點", "篇章"]); s.tick(); b = s.bib(); s.assertIn("C01", b["維護"]); s.assertTrue(b["條目"][0]["現況"]); s.assertTrue((s.w / "作者/審閱/P01-設定集.md").exists())
        s.assertIn("✓", (s.w / "作者/審閱/P01-設定集.md").read_text()); n = s.calls(); s.tick(); s.assertEqual(n, s.calls())
    def test_64_只有該看的角色拿得到設定集(s):
        s.done(); g = lambda k: [u for _, y, u in s.packs() if y.startswith(k)]
        for k in ("你是小說作者", "你核對一段新寫的小說", "你是長篇小說的規劃者"): s.assertTrue(any("【設定集】" in u for u in g(k)), k)
        for k in ("你是一位讀很多小說", "你比較同一場小說", "你是獨立的小說評論者", "你從已完成的小說"): s.assertTrue(g(k), k); s.assertFalse(any("【設定集】" in u for u in g(k)), k)
    def test_65_現況只給後面的場景_原句不在就失效(s):
        s.done(); sys.path.insert(0, str(H.parent)); import nov; w = nov.WS(s.w); w.work = "P01"; st = s.st(); a, b = st["順序"][:2]; r = s.bib(); q = w.text("P01", st, a)[:12]
        r["條目"][0]["現況"] = [{"據": a, "版": st["場"][a]["版"], "原句": q, "內容": "屋頂破了", "號": "F900"}]; r["條目"][0].update(always=True); w.wy(w.bp("P01"), r)
        s.assertNotIn("屋頂破了", w.bible("P01", st, a)[1]); s.assertIn("屋頂破了", w.bible("P01", st, a, own=True)[1]); s.assertIn("屋頂破了", w.bible("P01", st, b)[1])
        r["條目"][0]["現況"][0].update(版=99, 原句="正文裡沒有的句子"); w.wy(w.bp("P01"), r); s.assertNotIn("屋頂破了", w.bible("P01", st, b)[1])
        r["條目"][0]["secret"] = True; w.wy(w.bp("P01"), r); s.assertNotIn(r["條目"][0]["body"], w.bible("P01", st, b)[1]); s.assertIn(r["條目"][0]["body"], w.bible("P01", st, full=True)[1])
    def test_66_正文改過_下次送審前重新維護(s):
        s.done(); old = s.bib()["維護"]["C01"]; s.run_("say", "S001 那場請改短一點"); s.tick(FAKE_BETTER="平手"); new = s.bib()["維護"]["C01"]; s.assertNotEqual(old, new); s.assertEqual(new, {k: s.st()["場"][k]["版"] for k in new})
    def test_67_作者改地圖_整條重寫並驗收(s):
        s.done(); s.run_("say", "把地圖改大一點"); s.tick(); e = s.bib()["條目"][0]; s.assertEqual(e["起"], {"據": "計畫"}); s.assertIn("設定集", (s.w / "作品/P01/審核/I0001-設定變更.yaml").read_text()); s.assertIn("驗收：達成", s.reply(1))
    def test_77_改章名_不會弄壞章編號(s):
        s.done(); s.run_("say", "把章名改掉"); s.tick(); st = s.st(); ch = st["場"]["S001"]["章"]; s.assertEqual(st["章"][ch]["名"], "新的章名"); s.assertIn("新的章名", (s.w / "作品/P01/規劃/全書.yaml").read_text()); s.assertEqual(yaml.safe_load((s.w / "作品/P01/規劃/場景/S001.yaml").read_text())["chapter"], ch); s.assertIn("新的章名", (s.w / "作品/P01/審核/I0001-設定變更.yaml").read_text())
    def test_68_正文和設定集衝突_排進改稿(s):
        s.tick(FAKE_CONFLICT="1"); s.assertTrue([x for x in s.st()["深化"] if "和設定集" in x["目標"]])
    def test_78_該改的是設定_就改條目不動正文(s):
        s.tick(FAKE_CONFLICT="設定"); b = s.bib()["條目"]; s.assertTrue([e for e in b if e.get("修訂") and e["修訂"][0]["原"] != "" and e["修訂"][0]["章"] == "C01"]); s.assertFalse([x for x in s.st()["深化"] if "和設定集" in x["目標"]])
    def test_79_改稿者認為不必改_不存新版也不評比(s):
        s.done(); v = s.st()["場"]["S001"]["版"]; s.run_("say", "S001 請改短一點"); s.tick(FAKE_SAME="1", FAKE_BETTER="平手"); x = s.st()["場"]["S001"]; s.assertEqual((x["版"], x["末版"], x["狀態"]), (v, v, "完成")); s.assertEqual(x["目標"], []); s.assertIn("驗收：達成", s.reply(1)); d = s.w / "作品/P01/審核"; s.assertTrue(list(d.glob("S001-未改-*"))); s.assertFalse(list(d.glob("S001-比較-*")))
        s.assertTrue(any("全文（改稿者判斷不必改）" in u for _, y, u in s.packs()))
    def test_80_必改而改稿者不動_走到上限後列為殘留(s):
        s.tick(FAKE_MUST="1", FAKE_SAME="1"); x = s.st()["場"]["S001"]; s.assertEqual((x["版"], x["狀態"]), (1, "完成")); s.assertTrue(x["殘留"])
    def test_81_兩則要求改到同一場_驗收時知道另一則(s):
        s.done(); s.run_("say", "S001 請改短一點"); s.run_("say", "S001 請多一點雨"); s.tick(FAKE_BETTER="平手"); g = [u for _, y, u in s.packs() if "【完成條件】" in u and "這段期間作者另外要求的事" in u]
        s.assertTrue(any("請改短一點" in u.split("這段期間作者另外要求的事")[1].split("\n\n【")[0] for u in g)); s.assertTrue(any("請多一點雨" in u.split("這段期間作者另外要求的事")[1].split("\n\n【")[0] for u in g))
    def test_82_場景欄帶說明_照樣排進去並拆成各場(s):
        s.tick(80, FAKE_LABEL="1"); x = [i for i in s.st()["深化"] if i["鏡頭"] == "評論" and "〔S001、S002 的開頭〕" in i["目標"]]; s.assertEqual({i["場"] for i in x}, {"S001", "S002"})
    def test_83_同一章再維護_沒重報的弧線步驟不會消失(s):
        s.done(); r = s.bib(); r["維護"] = {}; (s.w / "作品/P01/設定集.yaml").write_text(yaml.safe_dump(r, allow_unicode=True, sort_keys=False)); subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@a", "commit", "-qam", "x"], cwd=s.w, check=True)
        s.assertIn("✓", (s.w / "作者/審閱/P01-設定集.md").read_text()); s.tick(FAKE_NOARC="1"); s.assertIn("C01", s.bib()["維護"]); s.assertIn("✓", (s.w / "作者/審閱/P01-設定集.md").read_text())
    def test_84_待決事項編號不重複(s):
        s.tick(FAKE_DEC="1"); d = [x["編號"] for x in s.st()["決策"]]; s.assertGreater(len(d), 2); s.assertEqual(d, [f"D{i:02d}" for i in range(1, len(d) + 1)])
    def test_76_設定集衝突在鏡頭開看之前就採用_不會當掉(s):
        o = s.tick(8, FAKE_CONFLICT="1", FAKE_DEEP="1", FAKE_BETTER_NEW="1")
        while "巡迴" not in s.st() and not [x for x in s.st().get("深化", []) if x["狀態"] == "採用"]: s.tick(1, FAKE_CONFLICT="1", FAKE_DEEP="1", FAKE_BETTER_NEW="1")
        s.assertTrue([x for x in s.st()["深化"] if x["狀態"] == "採用" and "和設定集" in x["目標"]]); s.assertNotIn("巡迴", s.st())
    def test_69_只裝舊版的作品_會補建設定集並補維護(s):
        s.done(); (s.w / "作品/P01/設定集.yaml").unlink(); subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@a", "commit", "-qam", "x"], cwd=s.w, check=True); s.tick(); s.assertIn("C01", s.bib()["維護"]); s.assertEqual(s.st()["規劃待辦"], [])
    def test_70_回到去過的地方_帶上那裡發生過的事(s):
        s.done(); sys.path.insert(0, str(H.parent)); import nov; w = nov.WS(s.w); w.work = "P01"; st = s.st(); a, b = st["順序"][:2]
        for x in (a, b): c = w.card("P01", x); c["where"] = "碼頭邊的倉庫"; w.wy(f"作品/P01/規劃/場景/{x}.yaml", c)
        r = s.bib(); r["條目"].append({**r["條目"][0], "name": "舊倉庫", "keys": ["倉庫"], "kind": "地理"}); w.wy(w.bp("P01"), r)
        w.wy(f"作品/P01/帳本/{a}.yaml", {"summary": "", "entries": [{"kind": "事實", "who": ["路人"], "known_by": ["路人"], "content": "倉庫的門壞了", "quote": "q"}]}); s.assertIn("倉庫的門壞了", w.facts("P01", st, b, ["甲乙"]))
        c["where"] = "山上"; w.wy(f"作品/P01/規劃/場景/{b}.yaml", c); s.assertNotIn("倉庫的門壞了", w.facts("P01", st, b, ["甲乙"]))

    # ---------- 作品風格 ----------
    NOTE = {"名稱": "痕跡", "欄位": ["who", "what", "did", "quote"], "選項": {}, "分組": ["who", "what"], "顯示": ["did"], "共通": "世界", "給": {"寫手": "之前", "規劃師": "全部"}}
    def style(s, name, note=True, p="P01", **k):
        d = s.w / f"作品/{p}/風格/{name}"; (d / "提示").mkdir(parents=True); (d / "範圍.txt").write_text(f"{name}管的事"); (d / "參數.yaml").write_text(yaml.safe_dump(k, allow_unicode=True))
        for r in ("規劃師", "寫手", "評比者", *(["附加紀錄"] if note else [])): (d / f"提示/{r}.md").write_text(f"{name}給{r}的話")
        if note: (d / "紀錄.yaml").write_text(yaml.safe_dump({**s.NOTE, "名稱": name + "痕跡"}, allow_unicode=True))
    def test_71_風格只作用在裝的那部(s):
        s.run_("new", "P02", str(Path(s.t.name) / "i.txt")); s.style("甲風"); s.tick(14); a = {d for d, _, _ in s.packs()}; s.assertTrue(any("【本作風格】" in y for _, y, _ in s.packs()))
        s.run_("say", "切換專案 P02"); s.tick(14); b = [x for x in s.packs() if x[0] not in a]; s.assertTrue(b); s.assertFalse([x for x in b if "【本作風格】" in x[1] or "甲風痕跡" in x[2]])
    def test_72_兩份風格疊加_各標範圍_依順序(s):
        s.style("甲風", 每場考據最多輪數=1, 月上限_USD=9999, 鏡頭比重={"重讀": 2}); s.style("乙風", 每場考據最多輪數=2, 鏡頭比重={"重讀": 3, "考據": 5}); (s.w / "作品/P01/風格/順序.yaml").write_text("順序: [乙風, 甲風]\n")
        sys.path.insert(0, str(H.parent)); import nov; w = nov.WS(s.w); w.work = "P01"; c = w.cfg; s.assertEqual((c["每場考據最多輪數"], c["鏡頭比重"]), (2, {"重讀": 3, "考據": 5})); s.assertNotEqual(c["月上限_USD"], 9999)
        s.tick(200); y = next(y for _, y, _ in s.packs() if y.startswith("你是小說作者")); s.assertLess(y.index("〔乙風〕管：乙風管的事"), y.index("〔甲風〕管：甲風管的事")); s.assertTrue(any("【甲風痕跡】" in u and "【乙風痕跡】" in u for _, y, u in s.packs() if y.startswith("你是小說作者")))
        s.assertTrue(all("【本作風格】" not in y for _, y, _ in s.packs() if y.startswith("你是一位讀很多小說"))); n = s.calls(); s.tick(); s.assertEqual(n, s.calls())
    def test_73_移除風格後_輸入回到原樣(s):
        s.style("甲風"); import shutil; shutil.rmtree(s.w / "作品/P01/風格"); s.tick(); s.assertFalse(any("【本作風格】" in y or "痕跡】" in u for _, y, u in s.packs()))
    def test_74_中途裝風格_補紀錄_對齊未寫場景_會停(s):
        s.done(); n = s.calls(); s.style("甲風"); f = s.w / "作品/P01/進度.yaml"; st = s.st(); st["規劃待辦"].append("風格對齊")
        for r in st["巡迴"].values(): r.update(空手=0, 重置於=r["次"])
        f.write_text(yaml.safe_dump(st, allow_unicode=True, sort_keys=False)); subprocess.run("git add -A && git -c user.name=a -c user.email=a@a commit -qm x", shell=True, cwd=s.w, check=True)
        s.tick(); s.tick(); s.assertGreater(s.calls(), n); s.assertFalse(s.st()["規劃待辦"]); s.assertTrue((s.w / "作品/P01/風格/甲風/紀錄/S001.yaml").exists()); m = s.calls(); s.tick(); s.assertEqual(m, s.calls())
    def test_75_改稿後_附加紀錄跟著新版重抽(s):
        s.style("甲風"); [s.tick(FAKE_BETTER_NEW="1", FAKE_DEEP="1") for _ in range(8)]; x = s.st()["場"]["S001"]; s.assertGreater(x["版"], 1); s.assertEqual(yaml.safe_load((s.w / "作品/P01/風格/甲風/紀錄/S001.yaml").read_text())["依據版本"], x["版"])

    # ---------- 設定集的事實、角色檔、對帳 ----------
    def ws(s):
        sys.path.insert(0, str(H.parent)); import nov; w = nov.WS(s.w); w.work = "P01"; return w
    def test_85_事實可以被取代_取代它的失效時會恢復(s):
        s.done(); w = s.ws(); st = s.st(); a, b = st["順序"][:2]; r = s.bib(); f = lambda n, x, t, **k: {"號": n, "據": x, "版": st["場"][x]["版"], "原句": w.text("P01", st, x)[:12], "內容": t, **k}
        r["條目"][0].update(現況=[f("F901", a, "門鎖壞了"), f("F902", b, "門鎖修好了", 取代=["F901"])], always=True); w.wy(w.bp("P01"), r); full = lambda **k: w.bible("P01", st, full=True, **k)[1]
        s.assertIn("門鎖修好了", full()); s.assertNotIn("門鎖壞了", full()); s.assertIn("門鎖壞了", w.bible("P01", st, b)[1])
        r["條目"][0]["現況"][1].update(版=99, 原句="已經不在的句子"); w.wy(w.bp("P01"), r); s.assertIn("門鎖壞了", full()); s.assertNotIn("門鎖修好了", full())
    def test_86_弧線打勾寫實際發生的樣子_不把計畫當成發生過(s):
        s.done(); w = s.ws(); t = w.arcs("P01", s.st())[1]; s.assertIn("實際寫成：假的actual欄位", t); s.assertIn("不算發生過", t)
    def test_87_半形標點也對得上_真的對不上會重抽並告訴作者(s):
        w = s.ws(); s.assertEqual(w.norm("他說,「好!」走了"), w.norm("他說，「好！」走了")); out = s.tick(FAKE_LOSE="1"); s.assertIn("重抽一次", out)
        s.assertGreater(s.st()["場"]["S001"]["漏記"], 0); s.assertIn("對不上", (s.w / "作者/狀況.md").read_text()); s.assertIn("對不上正文", s.run_("doctor").stdout)
    def test_88_對帳會改正也會補漏_改完存檔(s):
        s.tick(FAKE_AUDIT="1"); b = yaml.safe_load((s.w / "作品/P01/帳本/S001.yaml").read_text())["entries"]; s.assertEqual(b[0]["content"], "對帳後的說法"); s.assertTrue(any(e.get("補") for x in s.st()["順序"] for e in yaml.safe_load((s.w / f"作品/P01/帳本/{x}.yaml").read_text())["entries"]))
        s.assertEqual(set(s.st()["對帳"]), set(s.bib()["維護"])); n = s.calls(); s.tick(FAKE_AUDIT="1"); s.assertEqual(n, s.calls())
    def test_89_角色檔只給那一場之前的_信錯的會註明(s):
        s.done(); w = s.ws(); st = s.st(); a, b = st["順序"][:2]; f = s.w / f"作品/P01/角色/{a}.yaml"; d = yaml.safe_load(f.read_text()); d["items"][0]["beliefs"][0].update(content="門沒鎖", truth="錯"); f.write_text(yaml.safe_dump(d, allow_unicode=True))
        s.assertNotIn("門沒鎖", w.minds("P01", st, a)[1]); t = w.minds("P01", st, b)[1]; s.assertIn("門沒鎖", t); s.assertIn("其實不對，他自己不知道", t); s.assertIn("開場前", t); s.assertTrue((s.w / "作者/審閱/P01-角色.md").exists())
        u = [u for _, y, u in s.packs() if y.startswith("你是小說作者")]; s.assertTrue(all("【角色檔】" in x for x in u)); s.assertFalse(any("【角色檔】" in x for _, y, x in s.packs() if y.startswith(("你是獨立的小說評論者", "你比較同一場", "你是一位讀很多小說"))))
        d["依據版本"] = 99; d["items"][0]["beliefs"][0]["quote"] = "正文裡沒有的句子"; f.write_text(yaml.safe_dump(d, allow_unicode=True)); w = s.ws(); s.assertNotIn("門沒鎖", w.minds("P01", st, b)[1])
    def test_90_每章開寫前先加深設定(s):
        s.done(); s.assertTrue(s.st()["已加深章"]); s.assertTrue(any(e.get("加深") or e.get("因") for e in s.bib()["條目"]))

    # ---------- 作者的話 ----------
    def test_91_說先停在這裡_真的停_不花錢(s):
        s.tick(9); n = s.calls(); s.run_("say", "先停在這裡"); s.tick(); s.assertEqual(n, s.calls()); s.assertEqual(yaml.safe_load((s.w / "系統/狀態.yaml").read_text())["模式"], "全部暫停"); s.run_("say", "恢復"); s.tick(3); s.assertGreater(s.calls(), n)
        s.run_("say", "我累了，先不要動它"); s.tick(); s.assertEqual(yaml.safe_load((s.w / "系統/狀態.yaml").read_text())["模式"], "全部暫停"); s.assertIn("已全部暫停", s.reply(3))
    def edited(s):
        s.done(); s.run_("say", "S001 的開頭改掉"); s.tick(200, FAKE_BETTER_NEW="1", FAKE_VERDICT="達成"); s.assertGreater(s.st()["場"]["S001"]["版"], 1); return s.w / "作品/P01/正文/S001"
    def test_92_上一版比較好_程式直接換回去(s):
        d = s.edited(); n = sum(l.startswith("你修改一場小說") for l in s.log.read_text().splitlines()); s.run_("say", "上一版比較好"); s.tick(1); sc = s.st()["場"]["S001"]; s.assertEqual((d / f"v{sc['版']}.md").read_text(), (d / "v1.md").read_text())
        s.assertEqual(n, sum(l.startswith("你修改一場小說") for l in s.log.read_text().splitlines())); s.assertIn("已換回 v1", s.reply(2))
    def test_93_保留新的又要換回舊的_改稿者拿得到舊版全文(s):
        d = s.edited(); s.run_("say", "回到上一版，但新的對話留著"); s.tick(2); u = [u for _, y, u in s.packs() if "【先前的版本" in u]; s.assertTrue(u); s.assertIn((d / "v1.md").read_text().strip(), u[-1])
    def test_94_撤回一則指示_規則與正文都回去(s):
        s.done(); s.run_("say", "以後都不要下雨"); s.tick(1); s.assertIn("（I0001）", (s.w / "作者/規則/全域.md").read_text() + (s.w / "作者/規則/P01.md").read_text()); s.run_("say", "S001 的開頭改掉"); s.tick(200, FAKE_BETTER_NEW="1"); s.run_("say", "撤回 I0002"); s.tick(1); st = s.st()["場"]["S001"]; d = s.w / "作品/P01/正文/S001"
        s.assertEqual((d / f"v{st['版']}.md").read_text(), (d / "v1.md").read_text()); s.assertIn("狀態：已撤回", s.reply(2)); s.run_("say", "第一則當作沒說過"); s.tick(1); s.assertNotIn("（I0001）", (s.w / "作者/規則/全域.md").read_text() + (s.w / "作者/規則/P01.md").read_text()); s.assertIn("狀態：已撤回", s.reply(1))
    def test_95_撤回改設定的指示(s):
        s.done(); a = (s.w / "作品/P01/設定.yaml").read_text(); s.run_("say", "時空改到海邊"); s.tick(3); s.assertNotEqual(a, (s.w / "作品/P01/設定.yaml").read_text()); s.run_("say", "撤回 I0001"); s.tick(1); s.assertEqual(a, (s.w / "作品/P01/設定.yaml").read_text())
    def test_96_試寫不動正文_採用才換上(s):
        s.done(); v = s.st()["場"]["S001"]["版"]; s.run_("say", "先試寫一版熱鬧的給我看"); s.tick(2); st = s.st(); s.assertEqual(st["場"]["S001"]["版"], v); s.assertEqual(st["試寫"][0]["狀態"], "待作者"); t = (s.w / "作者/審閱/P01-試寫/T01-1.md").read_text().strip(); s.assertIn("選試寫", (s.w / "作者/狀況.md").read_text())
        s.tick(); n = len(s.packs()); s.assertFalse(any(t in u for _, _, u in s.packs())); s.run_("say", "採用 T01-1"); s.tick(1); sc = s.st()["場"]["S001"]; s.assertEqual((s.w / f"作品/P01/正文/S001/v{sc['版']}.md").read_text().strip(), t); s.run_("say", "採用 T09"); s.tick(1); s.assertIn("已拒絕", s.reply(3))
    def test_97_新規則要等下一場做到才算完成(s):
        s.tick(17); w = [x for x in s.st()["順序"] if s.st()["場"][x]["版"]]; s.assertLess(len(w), 4); s.run_("say", "以後都不要寫夢"); s.tick(1); s.assertIn("狀態：執行中", s.reply(1)); s.tick(200); s.assertIn("已經做到", s.reply(1)); s.assertIn("狀態：已完成", s.reply(1)); s.assertFalse(s.st()["待驗規則"])
    def test_98_新規則沒做到_安排改正(s):
        s.tick(17); s.run_("say", "以後都不要寫夢"); s.tick(12, FAKE_RULE="未達成"); s.assertIn("沒有做到", s.reply(1)); s.tick(200); s.assertIn("狀態：已完成", s.reply(1))
    def test_99_不劇透_沒說讀到哪裡就不答_說了只看得到那裡為止(s):
        s.done(); o = s.run_("ask", "後來怎麼了").stdout; s.assertIn("還沒說讀到哪裡", o); s.run_("say", "讀到 第一章第一場"); s.tick(1); s.assertIn("第1章第1場", (s.w / "作者/狀況.md").read_text()); s.run_("ask", "後來怎麼了"); w = s.ws(); st = s.st(); a, b = st["順序"][:2]
        u = [u for _, y, u in s.packs() if y.startswith("你回答作者關於")][-1]; s.assertIn(w.text("P01", st, a)[:14], u); s.assertNotIn(w.text("P01", st, b)[:14], u)
    def test_100_逐章參與_寫完一章停下來等(s):
        s.run_("say", "P01 參與：逐章"); s.tick(200); s.run_("say", "P01 用方向 1"); s.tick(200); st = s.st(); s.assertTrue(all(st["場"][x]["版"] == 0 for x in st["順序"] if st["場"][x]["章"] != "C01")); s.assertIn("讀到 第1章", (s.w / "作者/狀況.md").read_text()); s.run_("say", "讀到 第一章"); s.tick(200); s.assertTrue(all(x["版"] for x in s.st()["場"].values()))
    def test_101_說太擠_換成每千字的目標_寫手看得到(s):
        s.done(); s.run_("say", "之後不要這樣，太擠了"); s.tick(1); m = yaml.safe_load((s.w / "作品/P01/作品.yaml").read_text())["密度"]; s.assertGreater(m["變化"], 0); w = s.ws(); st = s.st(); s.assertIn("改變局面的事", dict(w.pack("寫手", "P01", st, "S001"))["密度"])
    def test_102_新增一章並把場景移過去_章的順序正確(s):
        s.done(); s.run_("say", "後半移到新的一章"); s.tick(1); st = s.st(); w = s.ws(); g = w.layout(st); s.assertEqual([len(x) for x in g.values()][:2], [1, 2]); k = list(g)[1]; s.assertEqual(st["章"][k]["名"], "搬完之後"); s.assertEqual(list(st["章"])[1], k); s.assertEqual(st["場"]["S002"]["章"], k); s.assertEqual(w.card("P01", "S002")["chapter"], k)
        s.tick(200); s.assertTrue(all(x["狀態"] == "完成" for x in s.st()["場"].values())); s.run_("say", "撤回 I0001"); s.tick(1); s.assertIn("狀態：已撤回", s.reply(1))
    def test_103_認得第幾章第幾場(s):
        s.done(); w = s.ws(); st = s.st(); o = st["順序"]; s.assertEqual(w.find_spots(st, "第一章第二場的對話"), [o[1]]); s.assertEqual(w.find_spots(st, "第三場"), [o[2]]); s.assertEqual(w.find_spots(st, "第二章太趕"), o[2:4]); s.assertEqual(w.spot(st, o[3]), "第2章第2場")
    def test_104_大事先問_等選方向與確認決策(s):
        s.run_("say", "P01 參與：大事先問"); out = s.tick(200); s.assertIn("用方向", out); s.assertEqual(s.st()["規劃待辦"][0], "定位"); s.run_("say", "P01 用方向 1"); s.tick(200); s.assertFalse(s.st()["規劃待辦"]); s.assertTrue((s.w / "作者/審閱/P01-開案摘要.md").exists())
    def test_105_自動推送到遠端(s):
        r = Path(s.t.name) / "remote.git"; subprocess.run(["git", "init", "-q", "--bare", str(r)], check=True); subprocess.run(["git", "remote", "add", "origin", str(r)], cwd=s.w, check=True); s.cfg(自動推送=True); s.assertIn("已推送", s.tick(1)); s.assertIn("main", subprocess.run(["git", "branch"], cwd=r, capture_output=True, text=True).stdout)
    def test_106_可讀版只收檢查完的版本(s):
        s.done(); f = next((s.w / "小說").glob("*.md")); a = f.read_text(); s.assertIn("### 第一章", a); s.run_("say", "S001 的開頭改掉"); s.tick(2, FAKE_BETTER_NEW="1"); s.assertEqual(s.st()["場"]["S001"]["狀態"], "待複核"); s.assertEqual(a, f.read_text()); s.tick(200, FAKE_BETTER_NEW="1"); s.assertNotEqual(a, f.read_text())

    def test_107_喜歡一段_整段的句子都保留(s):
        s.done(); w = s.ws(); x = "他從門口走進來了。\n「你今天很早。」她說話了。\n「我一點也不早！」\n他坐下來喝茶。然後走了出去。"
        s.assertEqual(w.passage(x, "「你今天很早。」", "他坐下來喝茶。"), ["「你今天很早。」", "她說話了。", "「我一點也不早！」", "他坐下來喝茶。"]); s.assertEqual(w.passage(x, "他坐下來喝茶", ""), ["他坐下來喝茶。"]); s.assertEqual(w.passage(x, "沒有這句話", ""), [])
        s.assertIn("還沒說讀到哪裡", w.reach("P01", s.st())); s.run_("say", "讀到 第一章"); s.tick(1); s.assertIn("讀到第1章第2場", s.ws().reach("P01", s.st()))

    def test_108_人物特徵用挑的_整組一樣要看得出來_舊作品照樣讀(s):
        sys.path.insert(0, str(NOV.parent)); import cast
        old = {"name": "甲", "basics": "搬運工", "want": "", "avoids_by": "轉移話題", "misjudges": "以為乙在生氣", "boundary": "不欠錢", "speech": "短", "speech_samples": []}
        t = cast.person(old); s.assertIn("遇到難處時：轉移話題", t); s.assertIn("不肯做的事：不欠錢", t); s.assertNotIn("想要", t); s.assertNotIn("性情", t)
        cast.set_field(old, "traits", "遇到難處時：當面講清楚"); s.assertEqual([x["what"] for x in cast.traits(old) if x["kind"] == "遇到難處時"], ["當面講清楚"]); s.assertIn("以為乙在生氣", cast.person(old))
        cast.set_field(old, "traits", "常看錯的事："); s.assertNotIn("以為乙在生氣", cast.person(old)); s.assertNotIn("avoids_by", old)
        g = lambda n, *k: {"name": n, "basics": "", "traits": [{"kind": x, "what": "某事"} for x in k]}
        s.assertTrue(cast.same_mold([g("甲", "祕密"), g("乙", "祕密"), g("丙", "祕密"), g("丁", "本事")])); s.assertFalse(cast.same_mold([g("甲", "祕密"), g("乙", "祕密"), g("丙", "執念"), g("丁", "本事")])); s.assertTrue(cast.same_mold([g("甲", "祕密", "本事", "往事", "缺點", "習慣"), g("乙"), g("丙"), g("丁")]))
        s.assertTrue(cast.same_arcs([{"who": x} for x in "甲乙丙丁"], [g(x) for x in "甲乙丙丁"])); s.assertFalse(cast.same_arcs([{"who": x} for x in "甲乙丙"], [g(x) for x in "甲乙丙丁"]))
    def test_109_改贏了但把人寫成另一種人_不採用(s):
        s.tick(20); s.tick(200, FAKE_DEEP="1", FAKE_BETTER_NEW="1", FAKE_ODD="1"); xs = [x for x in s.st()["深化"] if x["狀態"] in ("採用", "未採用")]; s.assertTrue(xs); s.assertFalse([x for x in xs if x["狀態"] == "採用"]); s.assertTrue(any("不像他" in x["理由"] for x in xs))

    def test_110_舊格式只打勾的弧線_重新對正文(s):
        s.done(); f = s.w / "作品/P01/規劃/全書.yaml"; p = yaml.safe_load(f.read_text()); r = [r for a in p["arcs"] for r in a["到達"]]; s.assertTrue(r)
        for x in r: x.pop("實際")
        f.write_text(yaml.safe_dump(p, allow_unicode=True)); s.git("commit", "-qam", "改成舊格式") if hasattr(s, "git") else subprocess.run(["git", "commit", "-qam", "x"], cwd=s.w, check=True)
        s.tick(100); p = yaml.safe_load(f.read_text()); r = [r for a in p["arcs"] for r in a["到達"]]; s.assertTrue(r); s.assertTrue(all(x["實際"] for x in r))



    def test_111_一次新增兩場都接在同一場之後_照列出的順序排(s):
        s.done(); s.run_("say", "後半移到新的一章，分兩場"); s.tick(1); st = s.st(); w = s.ws(); t = {w.card("P01", x)["title"]: x for x in st["順序"]}
        a, b = t["新章第一場"], t["新章第二場"]; s.assertEqual(st["順序"].index(b), st["順序"].index(a) + 1); s.assertIn(a, w.card("P01", b)["depends_on"])

    def test_112_意思上的雷同_交查核員看_點到的寫進重交要求(s):
        w = s.ws(); seen = []; g = lambda n: {"name": n, "basics": "店員", "nature": "普通", "want": "", "speech": "短", "speech_samples": [], "traits": []}
        w.call = lambda role, blocks, sch, tag: (seen.append((role, tag, dict(blocks))) or ({"items": [{"who": ["甲", "乙"], "what": "都先答應再躲。", "change": "乙改成當場拒絕。"}] * 4}, ""))
        r = w.alike([g("甲"), g("乙"), g("丙")], [], "定位"); s.assertEqual(len(r), 3); s.assertIn("乙改成當場拒絕", r[0]); s.assertEqual(seen[0][:2], ("查核員", "定位同模")); s.assertNotIn("只列弧線", seen[0][2]["這次要交的"])
        w.alike([g("甲"), g("乙"), g("丙")], [{"who": "甲", "change": "變得更固執"}], "篇章"); s.assertIn("變得更固執", seen[1][2]["弧線"]); s.assertIn("只列弧線", seen[1][2]["這次要交的"]); s.assertEqual(w.alike([g("甲"), g("乙")], [], "x"), [])
        v = {"原": 1}; s.assertIs(w.vary(v, [], [], "定位", "x"), v); n = len(seen); w.vary(v, r, [("人物太像同一個模子", r[0])], "定位", "定位"); s.assertEqual(seen[n][:2], ("規劃師", "定位差異"))
        s.assertNotIn("先答應再說", (NOV.parent / "提示/規劃師.md").read_text())

    def test_113_最新正文_檔名是書名_有篇名章名_改書名不留舊檔(s):
        import importlib; sys.path.insert(0, str(NOV.parent)); a = importlib.import_module("author")
        s.assertEqual([a.bare(x, "章") for x in ("第一章　收據背面", "第12章：河", "第一次下水", "麻煩你了")], ["收據背面", "河", "第一次下水", "麻煩你了"]); s.assertEqual([a.cn(i) for i in (1, 10, 11, 20, 35, 101, 110, 215)], ["一", "十", "十一", "二十", "三十五", "一百零一", "一百一十", "二百一十五"])
        s.done(); f = list((s.w / "小說").glob("*.md")); s.assertEqual(len(f), 1); d = s.w / "作品/P01/設定.yaml"; v = yaml.safe_load(d.read_text()); s.assertEqual(f[0].stem, v["title"]); t = f[0].read_text(); s.assertTrue(t.startswith(f"# {v['title']}\n\n## 第一篇")); s.assertIn("### 第一章", t); s.assertNotRegex(t, r"第一章　第")
        v["title"] = "新書名"; d.write_text(yaml.safe_dump(v, allow_unicode=True)); subprocess.run(["git", "commit", "-qam", "x"], cwd=s.w, check=True); s.run_("say", "暫停"); s.tick(1); s.assertEqual([x.name for x in (s.w / "小說").glob("*.md")], ["新書名.md"])

    def test_114_週報讀得懂各種紀錄_指出變胖的地方(s):
        s.done(); (s.w / "作品/P01/審核/I0009-設定變更.yaml").write_text("- {對象: 甲, 原: '', 新: 乙}\n"); f = s.w / "系統/提示/寫手.md"; x = "- 這一句規則寫得很長而且一字不差地在提示裡出現了兩次，應該要被指出來。\n"; f.write_text(f.read_text() + x + x)
        (s.w / "作者/規則/P01.md").write_text("".join(f"- 規則{i}\n" for i in range(25))); r = s.run_("report"); s.assertEqual(r.returncode, 0, r.stderr[-300:]); t = r.stdout.split("有沒有變胖")[1]; s.assertIn("寫手的指示有兩句幾乎一樣", t); s.assertIn("累積 25 條", t)
    def test_115_建構文件與程式一致(s):
        d = [x for x in (NOV.parent.parent / "系統環境建構文件.md", NOV.parent.parent / "x/doc.md") if x.exists()]
        if not d: s.skipTest("找不到建構文件")
        r = subprocess.run([sys.executable, str(NOV.parent / "測試/對照文件.py"), str(d[0])], capture_output=True, text=True); s.assertEqual(r.returncode, 0, r.stdout[-900:])

    def test_116_收件匣清空後再寫同樣的話_算新的一則(s):
        box = s.w / "作者/收件匣.md"; s.run_("say", "全部暫停"); s.tick(1); s.run_("say", "恢復"); s.tick(1); box.write_text(""); s.tick(1); s.run_("say", "全部暫停"); n = s.calls(); s.tick(3); s.assertEqual(n, s.calls())
        s.run_("say", "可以繼續了"); s.tick(1); s.assertEqual(yaml.safe_load((s.w / "系統/狀態.yaml").read_text())["模式"], "運作"); s.assertEqual(len(list((s.w / "系統/指令").glob("I*.yaml"))), 4)
    def test_117_執行期間作者改設定集_不被蓋掉(s):
        s.tick(200, FAKE_SCENES="1") if False else s.done(); f = s.w / "作品/P01/設定集.yaml"; b = yaml.safe_load(f.read_text()); b["維護"] = {}; f.write_text(yaml.safe_dump(b, allow_unicode=True)); s.tick(0)
        out = s.tick(1, FAKE_EDIT=str(f), FAKE_EDIT_AT="把正文新寫出來的事記進設定集", FAKE_EDIT_TEXT="備忘: 作者剛寫的\n"); s.assertIn("前提被改動", out); s.assertIn("作者剛寫的", f.read_text())
        s.tick(1); s.assertTrue(yaml.safe_load(f.read_text())["維護"])
    def test_118_還在規劃時就下指示(s):
        s.tick(1); s.run_("say", "主角改成女生"); s.tick(1); s.assertIn("接下來會照這句規劃", s.reply(1)); s.assertIn("主角改成女生（I0001）", (s.w / "作者/規則/P01.md").read_text())
        s.tick(1); s.run_("say", "主角改成女生，時空也換"); s.tick(1); s.assertTrue(yaml.safe_load((s.w / "作品/P01/審核/I0002-設定變更.yaml").read_text())); s.tick(60); s.assertTrue(s.st()["順序"])
    def test_119_開頭寫了另一部作品的編號(s):
        s.done(); a = s.st(); s.run_("new", "P02", str(Path(s.t.name) / "i.txt")); s.run_("say", "P02 以後不要寫下雨"); s.tick(1); s.assertEqual(yaml.safe_load((s.w / "系統/指令/I0001.yaml").read_text())["專案"], "P02"); s.assertEqual(a, s.st())
    def test_120_換回舊版後_複核有意見也不自動改(s):
        s.done(); s.run_("say", "S001 那場請改短一點"); s.tick(FAKE_BETTER="平手"); s.run_("say", "還是上一版比較好"); s.tick(1); v = s.st()["場"]["S001"]["版"]; shutil.rmtree(s.w / "系統/執行/呼叫"); (s.w / "系統/執行/呼叫").mkdir(); s.tick(6, FAKE_MUST="1"); x = s.st()["場"]["S001"]; s.assertEqual(x["版"], v, x); s.assertTrue(x.get("殘留"), x)
    def test_121_換機器後本月費用接著算(s):
        s.tick(5); f = s.w / "系統/執行/費用.jsonl"; a = yaml.safe_load((s.w / "系統/本月用量.yaml").read_text())["已用"]; s.assertGreater(a, 0); f.unlink(); s.tick(0); s.assertIn(str(a), f.read_text())
    def test_122_核准不能撤回_喜歡的句子可以(s):
        s.done(); s.run_("say", "核准 P01 A01 v1"); s.tick(1); s.run_("say", "撤回 I0001"); s.tick(1); s.assertIn("沒有東西可以還原", s.reply(2)); s.assertEqual(s.st()["篇"]["A01"]["核准版"], 1)
        f = s.w / "作品/P01/進度.yaml"; st = s.st(); st["場"]["S001"].update(作者句=["甲", "乙"], 作者喜歡=["甲"]); f.write_text(yaml.safe_dump(st, allow_unicode=True)); (s.w / "系統/指令/I0003.yaml").write_text(yaml.safe_dump({"鍵": "x-1", "原話": "這句很好", "狀態": "已完成", "專案": "P01", "場": [], "項目": [], "喜歡": {"S001": ["甲"]}}, allow_unicode=True))
        s.run_("say", "撤回 I0003"); s.tick(1); s.assertEqual((s.st()["場"]["S001"]["作者句"], s.st()["場"]["S001"]["作者喜歡"]), (["乙"], []))
    def test_123_讀到還沒寫完的章_記到寫好的最後一場(s):
        s.done(); f = s.w / "作品/P01/進度.yaml"; st = s.st(); ch = st["場"]["S001"]["章"]; ids = [x for x in st["順序"] if st["場"][x]["章"] == ch]; s.assertGreater(len(ids), 1); st["場"][ids[-1]].update(版=0, 狀態="待寫"); f.write_text(yaml.safe_dump(st, allow_unicode=True))
        s.run_("say", "讀到 第一章"); s.tick(1); s.assertEqual(yaml.safe_load((s.w / "作品/P01/作品.yaml").read_text())["讀到"], ids[-2])
    def test_124_迭代改過的章_重新維護後才再對帳(s):
        s.done(); f = s.w / "作品/P01/進度.yaml"; st = s.st(); s.assertTrue(st["對帳"]); ch = st["場"]["S001"]["章"]; st["對帳"].pop(ch); f.write_text(yaml.safe_dump(st, allow_unicode=True)); g = s.w / "作品/P01/設定集.yaml"; b = yaml.safe_load(g.read_text()); b["維護"][ch]["S001"] = 0; g.write_text(yaml.safe_dump(b, allow_unicode=True))
        s.assertNotIn("對帳", s.run_("next").stdout)
    def test_134_開寫前數卡片_太滿的重寫一次_拿掉的事記下來(s):
        s.done(); f = s.w / "作品/P01/作品.yaml"; m = yaml.safe_load(f.read_text()); w = s.ws(); st = s.st(); a, b = st["順序"][:2]
        c = w.card("P01", b); c.pop("密度", None); c.update(length="2000", happens="很滿的計畫"); w.wy(f"作品/P01/規劃/場景/{b}.yaml", c); st["場"][b]["狀態"] = "待寫"; w.wy("作品/P01/進度.yaml", st); ch = st["場"][b]["章"]; seen = []
        one = lambda n: {"scenes": [{"changes": [{"what": f"事{i}", "quote": ""} for i in range(n)], "info": []}]}
        def call(role, parts, *x, **k):
            seen.append((role, dict(parts)))
            if role == "密度員": return one(6 if "很滿" in dict(parts)["正文"] else 2), 1
            return {"updates": [{"scene": b, "field": "happens", "value": "剩兩件事", "reason": "太滿"}], "later": ["移走的事"], "note": ""}, 1
        w.call = call; w.do_calib("P01", ch); s.assertEqual([r for r, _ in seen], ["規劃師"])      # 沒設目標就不數
        c["happens"] = "很滿的計畫"; w.wy(f"作品/P01/規劃/場景/{b}.yaml", c); f.write_text(yaml.safe_dump({**m, "密度": {"變化": 1, "新資訊": 2, "線": 2}}, allow_unicode=True)); seen.clear(); w.do_calib("P01", ch)
        s.assertEqual([r for r, _ in seen], ["密度員", "規劃師", "密度員"]); s.assertIn("超出：改變局面的事排了 6 件，作者要的大約 2 件", seen[1][1]["每張卡片裝了多少事"]); s.assertEqual(w.card("P01", b)["happens"], "剩兩件事")
        d = s.st()["決策"][-1]; s.assertEqual(d["內容"], ["移走的事"]); s.assertNotIn("移走的事", d["claim"]); s.assertIn("規劃時判斷可以不要", d["claim"]); s.assertIn("要把事情分開，不是刪掉", seen[1][1]["這次要交的"])
        # 裝不下的事排成新場，不刪：接在指定的場後面，一次有上限，空的不算
        c["happens"] = "很滿的計畫"; w.wy(f"作品/P01/規劃/場景/{b}.yaml", c); st = s.st(); st["已校準章"].remove(ch); w.wy("作品/P01/進度.yaml", st); card = {k: w.card("P01", b)[k] for k in ("chapter", "title", "when", "where", "present", "pov", "happens", "wants", "must_not_reveal", "end_state", "depends_on", "length")}
        def call2(role, parts, *x, **k):
            if role == "密度員": return one(6 if "很滿" in dict(parts)["正文"] else 2), 1
            return {"updates": [{"scene": b, "field": "happens", "value": "剩兩件事", "reason": "太滿"}], "later": [], "new_scenes": [{**card, "title": "結局", "happens": "把結局寫完"}, {**card, "title": "空的", "happens": " "}, {**card, "title": "二", "happens": "乙", "after": b}, {**card, "title": "三", "happens": "丙", "after": "不存在"}, {**card, "title": "四", "happens": "丁"}], "note": ""}, 1
        w.call = call2; n0 = len(st["順序"]); w.do_calib("P01", ch); st = s.st(); new = st["順序"][st["順序"].index(b) + 1:][:3]; s.assertEqual(len(st["順序"]), n0 + 3)
        s.assertEqual([(w.card("P01", x)["title"], st["場"][x]["章"], st["場"][x]["狀態"]) for x in new], [("結局", ch, "待寫"), ("二", ch, "待寫"), ("三", ch, "待寫")])
        c = w.card("P01", b); c["happens"] = "很滿的計畫"; w.wy(f"作品/P01/規劃/場景/{b}.yaml", c); st = s.st(); s.assertEqual(st["校準加過"], [ch]); st["已校準章"].remove(ch); w.wy("作品/P01/進度.yaml", st); w.do_calib("P01", ch); s.assertEqual(len(s.st()["順序"]), n0 + 3)      # 同一章再校準一次：不再加場
        s.assertEqual(w.card("P01", new[0])["title"], "結局"); s.assertIn("多排了 3 場：〈結局〉、〈二〉、〈三〉", st["決策"][-1]["claim"])
    def test_135_重新下載的工作區照樣能用(s):
        s.tick(12); a = s.w; b = Path(s.t.name) / "clone"; subprocess.run(["git", "clone", "-q", str(a), str(b)], check=True); s.w = b; s.assertFalse((b / "系統/執行").exists())
        s.run_("say", "讀到 S001"); s.tick(3); s.assertTrue(s.st()["場"]); s.run_("doctor"); s.run_("status"); s.run_("new", "P02", str(Path(s.t.name) / "i.txt")); s.w = a
    def test_136_祕密設定不給角色起點(s):
        s.done(); w = s.ws(); st = s.st(); b = s.bib(); b["條目"][0].update(secret=True, body="只有規劃師知道的祕密"); w.wy("作品/P01/設定集.yaml", b); got = []
        w.call = lambda r, parts, *x, **k: (got.append(parts), ({"people": []}, 1))[1]; w.do_origin("P01", st, [("作者規則", ""), w.bible("P01", st, full=True)], "")
        s.assertIn("祕密", w.bible("P01", st, full=True)[1]); s.assertNotIn("只有規劃師知道的祕密", str(got))
    def test_137_中斷留下的最新正文_不會當成作者改的_作者新檔有備份(s):
        s.done(); w = s.ws(); f = next((s.w / "小說").glob("*.md")); old = f.read_text(); v = s.st()["場"]["S001"]["版"]
        w.wr(f"小說/{f.name}", old.replace("後面還有別的內容。", "系統寫一半。", 1)); (s.w / "系統/執行/進行中.txt").write_text("測試"); (s.w / "作者/構想-P09.md").write_text("我的新構想"); (s.w / "作者/隨手記.md").write_text("筆記")
        s.tick(0); s.assertEqual(f.read_text(), old); s.assertEqual(s.st()["場"]["S001"]["版"], v); s.assertEqual((s.w / "作者/構想-P09.md").read_text(), "我的新構想"); s.assertTrue(list((s.w / "系統/救援").glob("*/新檔/作者/隨手記.md")))
    def test_138_改最新正文_馬上看得到_正在改稿也接得上_沒動的場不變(s):
        s.done(); w = s.ws(); st = s.st(); a, b = st["順序"][:2]; f = next((s.w / "小說").glob("*.md")); page = f.read_text(); t = lambda x, v: s.w / f"作品/P01/正文/{x}/v{v}.md"; vb = st["場"][b]["末版"]; va = st["場"][a]["版"]
        old = t(a, va).read_text().rstrip(); base = old + "\n\n中間一段。\n\n第三段。\n"; g = w.graft(base.replace("第三段", "系統改的第三段"), base, base.replace("中間一段", "作者改的一段")); s.assertIn("系統改的第三段", g); s.assertIn("作者改的一段", g)
        st["場"][b].update(版=vb + 1, 末版=vb + 1, 可讀版=vb + 1); t(b, vb + 1).write_text("系統剛更新的第二場。\n"); w.wy("作品/P01/進度.yaml", st); page2 = w.novel("P01"); w.commit("測試")      # 作者開著舊頁面時，第二場更新了
        f.write_text(page.replace("後面還有別的內容。", "作者改的一句。", 1)); s.tick(0); n = s.st()["場"]; s.assertEqual(n[b]["版"], vb + 1); s.assertGreater(n[a]["版"], va); s.tick(1); s.assertIn("作者改的一句。", f.read_text()); s.assertIn("系統剛更新的第二場。", f.read_text())
    def test_139_規劃階段停下時說繼續_照推薦往下走_不算確認(s):
        s.run_("say", "參與：大事先問"); s.tick(9, FAKE_DEC="1"); s.assertEqual(s.st()["規劃待辦"][0], "定位"); s.run_("say", "繼續"); s.tick(30, FAKE_DEC="1"); s.assertNotIn("定位", s.st()["規劃待辦"]); a = s.st()["規劃待辦"]
        for d in (st := s.st())["決策"]: d["high_cost"] = True
        (s.w / "作品/P01/進度.yaml").write_text(yaml.safe_dump(st, allow_unicode=True)); m = yaml.safe_load((s.w / "作品/P01/作品.yaml").read_text()); w = s.ws(); st["規劃待辦"] = ["試筆"]; s.assertTrue(w.gate("P01", st, None)); w.wy("作品/P01/進度.yaml", st); s.run_("say", "繼續"); s.tick(1); s.assertIsNone(s.ws().gate("P01", st, None)); s.assertTrue(all(d["狀態"] == "系統暫定" for d in s.st()["決策"]))
    def test_140_已經改掉的句子_不再掛在待決(s):
        s.done(); w = s.ws(); st = s.st(); st["場"]["S001"].update(狀態="待複核", 殘留=["（設定）「正文裡早就沒有的句子」：不對｜依據：帳本", "你改了 S001 的舊版"]); w.wy("作品/P01/進度.yaml", st); w.do_recheck("P01", "S001"); s.assertEqual(s.st()["場"]["S001"]["殘留"], ["你改了 S001 的舊版"])
    def test_141_撤回規則_後面緊接著又加了一條也撤得掉(s):
        s.done(); w = s.ws(); a = "# 規則\n- 一\n"; b = a + "- 二\n"; s.assertEqual(w.unmerge(b + "- 三\n", b, a), a + "- 三\n"); s.assertIsNone(w.unmerge(a + "- 二改過\n- 三\n", b, a))
        s.run_("say", "以後所有作品都不要寫下雨"); s.tick(1); n = max(x.stem for x in (s.w / "系統/指令").glob("I*.yaml")); s.run_("say", "以後所有作品都不要寫颳風"); s.tick(1); s.run_("say", f"撤回 {n}"); s.tick(1)
        r = (s.w / "作者/規則/全域.md").read_text(); s.assertNotIn("不要寫下雨", r); s.assertIn("不要寫颳風", r)
    def test_142_釋放中斷呼叫佔住的預留(s):
        s.tick(2); w = s.ws(); w.money(ev="預留", id="斷掉的", usd=1.5); s.assertAlmostEqual(w.ledger()[1], 1.5); s.assertIn("1.50", s.run_("doctor").stdout); s.run_("free"); s.assertEqual(w.ledger()[1], 0); s.assertEqual(s.run_("report").returncode, 0)
    def test_143_撤回搬場與改章名_順序和名字都回來(s):
        s.done(); a = s.st(); s.run_("say", "後半移到新的一章"); s.tick(1); n = max(x.stem for x in (s.w / "系統/指令").glob("I*.yaml")); s.assertNotEqual(len(s.st()["章"]), len(a["章"])); s.run_("say", f"撤回 {n}"); s.tick(1); b = s.st()
        s.assertEqual((b["順序"], list(b["章"]), {x: y["章"] for x, y in b["場"].items()}), (a["順序"], list(a["章"]), {x: y["章"] for x, y in a["場"].items()})); w = s.ws(); s.assertTrue(all(w.card("P01", x)["chapter"] == b["場"][x]["章"] for x in b["順序"]))
        s.run_("say", "把第一章的章名改掉"); s.tick(1); n = max(x.stem for x in (s.w / "系統/指令").glob("I*.yaml")); c = s.st()["章"]; s.assertIn("新的章名", [x["名"] for x in c.values()]); s.run_("say", f"撤回 {n}"); s.tick(1); s.assertEqual([x["名"] for x in s.st()["章"].values()], [x["名"] for x in a["章"].values()])
    def old_visit(s, days=8, **k):
        """把上次重讀的時間往前撥，模擬過了幾天。"""
        import datetime; f = s.w / "作品/P01/進度.yaml"; st = s.st(); st["巡迴"]["重讀:全書1"].update(時間=(datetime.datetime.now() - datetime.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S"), **k); f.write_text(yaml.safe_dump(st, allow_unicode=True))
    def plant(s, **e):
        b = s.bib(); b["條目"].append({"name": "沒人用的計畫", "kind": "物品", "keys": [], "always": False, "secret": False, "body": "計畫了但沒寫到", "undecided": "", "links": [], "起": {"據": "計畫"}, "現況": [], **e}); (s.w / "作品/P01/設定集.yaml").write_text(yaml.safe_dump(b, allow_unicode=True))
    def test_144_回訪之後設定人物大綱跟著長_也砍_而且整次可以撤回(s):
        s.cfg(未核准篇後可先寫場數=0); s.tick(200); s.plant(); s.old_visit(); a = s.st(); todo = [x for x in a["順序"] if not a["場"][x]["版"]]; s.assertTrue(todo); w = s.ws(); card = w.card("P01", todo[0])["happens"]; facts = len(s.bib()["條目"][0]["現況"]); s.assertTrue(facts)
        out = s.tick(2, FAKE_GROW="1"); s.assertIn("巡迴　P01　重讀", out); s.assertIn("生長　P01", out); b = s.st(); by = {e["name"]: e for e in s.bib()["條目"]}; n = max(x.stem for x in (s.w / "系統/指令").glob("I*.yaml")); ins = yaml.safe_load((s.w / f"系統/指令/{n}.yaml").read_text())
        s.assertEqual(ins["來源"], "回訪"); r = (s.w / f"作者/回覆/{n}.md").read_text(); s.assertIn(f"撤回 {n}", r); s.assertNotIn("回訪新條目", r); s.assertIn("回訪新條目", next((s.w / "作者/審閱").glob("P01-回訪-*.md")).read_text()); s.assertIn("回訪新條目", by); s.assertNotIn("沒人用的計畫", by); s.assertEqual((by["甲乙"]["body"], len(by["甲乙"]["現況"])), ("回訪補過的內文", facts))      # 正文記下的事實照留
        s.assertEqual(w.card("P01", todo[0])["happens"], "回訪改過的卡片"); s.assertNotEqual(w.card("P01", "S001")["happens"], "回訪改過的卡片"); s.assertIn("S001", b["順序"]); s.assertEqual(len(b["順序"]), len(a["順序"]) + 3)      # 已寫的場不能刪、卡片不改；新場有上限
        d = [x["claim"] for x in b["決策"]]; s.assertTrue(any("回訪建議新增一場" in x for x in d)); s.assertTrue(any("結局改成開放式" in x for x in d)); x = [x for x in b["深化"] if x["目標"].startswith("（回訪）")]; s.assertEqual((x[-1]["場"], x[-1]["狀態"], b["場"]["S001"]["版"]), ("S001", "待做", a["場"]["S001"]["版"]))      # 已寫正文要改：排去比較，不直接動
        arc = yaml.safe_load((s.w / "作品/P01/規劃/全書.yaml").read_text())["arcs"][0]; s.assertEqual(arc["steps"][-1], "回訪新步驟"); s.assertTrue(all(r["步"] in arc["steps"] for r in arc.get("到達", []))); s.assertGreaterEqual(len(arc["steps"]), 1 + len(arc.get("到達", [])))
        s.run_("say", f"撤回 {n}"); s.tick(1); c = s.st(); by = {e["name"]: e for e in s.bib()["條目"]}; s.assertEqual(c["順序"], a["順序"]); s.assertIn("沒人用的計畫", by); s.assertNotIn("回訪新條目", by); s.assertNotEqual(by["甲乙"]["body"], "回訪補過的內文"); s.assertEqual(w.card("P01", todo[0])["happens"], card)
    def test_145_收斂之後隔幾天還是會從頭再讀_設成零就不會(s):
        s.done(); n = s.calls(); s.tick(3); s.assertEqual(n, s.calls()); s.old_visit(); out = s.tick(1); s.assertIn("巡迴　P01　重讀", out); s.assertGreater(s.calls(), n); n = s.calls(); s.tick(3); s.assertEqual(n, s.calls()); s.assertTrue((s.w / "作品/P01/追蹤.md").exists())
        s.cfg(回訪間隔_天=0); s.old_visit(); s.tick(3); s.assertEqual(n, s.calls()); s.cfg(回訪間隔_天=30); s.old_visit(20); s.tick(3); s.assertEqual(n, s.calls())
    def test_146_每場記下對照過哪一版設定與前文_之後改了會列出來_回訪後算對過(s):
        s.done(); w = s.ws(); st = s.st(); ok = [x for x in st["順序"] if st["場"][x]["狀態"] == "完成"]; s.assertTrue(all("對照" in st["場"][x] for x in ok)); s.assertEqual(w.stale("P01", st), {})
        b = s.bib(); b["條目"][0]["body"] = "後來改過的設定"; (s.w / "作品/P01/設定集.yaml").write_text(yaml.safe_dump(b, allow_unicode=True)); old = w.stale("P01", st); s.assertTrue(old); s.assertTrue(all(b["條目"][0]["name"] in v for v in old.values())); s.assertIn("檢查過之後", w.track("P01", st))
        st["場"]["S001"]["版"] += 1; s.assertIn("前文 S001", w.stale("P01", st).get("S002", [])); s.assertTrue(any(k.startswith("角色檔 ") for k in st["場"]["S002"]["對照"])); s.old_visit(); s.tick(1); s.assertEqual(s.ws().stale("P01", s.st()), {})
    def test_147_追蹤表列出沒用到的設定_沒了結的線_人物出場(s):
        s.done(); s.plant(); s.plant(name="還沒辦的事", kind="任務", keys=["正文第一句"]); w = s.ws(); t = w.track("P01", s.st()); a, b_, c = t.index("還沒了結的任務與伏筆"), t.index("計畫了、正文還沒用到的設定"), t.index("人物出場")
        s.assertIn("還沒辦的事", t[a:b_]); s.assertIn("第一次 S001", t[a:b_]); s.assertIn("沒人用的計畫", t[b_:c]); s.assertIn("後面的卡片沒有提到", t[b_:c]); s.assertIn("甲乙：出場", t[c:]); s.assertIn("人物變化走到哪", t[c:]); s.assertIn("步走了", t[c:])
    def test_148_全部寫完之後故事還缺一場_自己加_不必等作者(s):
        s.done(); s.run_("say", "核准 P01 A01 v1"); s.tick(300); a = s.st(); s.assertTrue(all(x["版"] for x in a["場"].values())); s.old_visit(); s.tick(2, FAKE_GROW="1"); b = s.st(); new = [x for x in b["順序"] if x not in a["順序"]]; s.assertEqual(len(new), 1)
        s.assertEqual((b["順序"].index(new[0]), b["場"][new[0]]["狀態"], s.ws().card("P01", new[0])["title"]), (1, "待寫", "寫完之後才想加的場")); s.assertFalse(any("寫完之後才想加的場" in x["claim"] for x in b["決策"]))
    def test_149_寫作途中太久沒從頭讀_換章時先回訪(s):
        s.done(); w = s.ws(); st = s.st(); r = st["巡迴"]["重讀:全書1"]; s.assertIsNone(w.revisit_due("P01", st)); import datetime; old = (datetime.datetime.now() - datetime.timedelta(days=9)).strftime("%Y-%m-%d %H:%M:%S")
        r["時間"] = old; s.assertIsNone(w.revisit_due("P01", st)); r["場數"] -= 1; s.assertEqual(w.revisit_due("P01", st), "全書1"); s.cfg(回訪間隔_天=0); s.assertIsNone(s.ws().revisit_due("P01", st))      # 之後沒有新場景就不必；間隔設零是關掉
        s.cfg(回訪間隔_天=7); w = s.ws(); st["巡迴"] = {}; s.assertIsNone(w.revisit_due("P01", st)); st["場"]["S001"]["版史"][0]["時"] = old; s.assertEqual(w.revisit_due("P01", st), "全書1")      # 從沒讀過：從第一場動筆那天算起
    def test_150_逐段讀者只看得到記憶_剛讀過的一小段和下一段_接著前一場讀(s):
        s.done(); st = s.st(); ok = [x for x in st["順序"] if st["場"][x]["狀態"] == "完成"]; rd = lambda x: yaml.safe_load((s.w / f"作品/P01/讀者/{x}.yaml").read_text()); s.assertTrue(all(rd(x)["依據版本"] == st["場"][x]["版"] for x in ok))
        ins = [u for _, sy, u in s.packs() if sy.startswith("你是第一次讀這部小說的普通讀者")]; s.assertTrue(ins); s.assertTrue(all(set(re.findall(r"【(.+?)】", u)) == {"我記得的", "剛讀過的", "下一段", "這次要交的"} for u in ins)); s.assertTrue(any("【剛讀過的】\n（沒有，這是第一頁。）" in u for u in ins) and any("【剛讀過的】\n第" in u for u in ins)); s.assertIsNone(rd(ok[0])["前"]); s.assertTrue(any("剛翻開第一頁" in u for u in ins)); s.assertEqual(rd(ok[1])["前"], rd(ok[0])["後"])
        s.assertFalse([x for x in st.get("深化", []) if x["類"] == "負荷"]); n = s.calls(); s.tick(3); s.assertEqual(n, s.calls()); s.assertIn("第一次讀的人會在哪裡卡住", (s.w / "作者/審閱/P01-讀者.md").read_text())
    def test_151_太重的場_還沒寫的重新校準_已寫的列給作者決定(s):
        s.tick(200, FAKE_STUCK="1"); st = s.st(); s.assertFalse([x for x in st["深化"] if x["類"] == "負荷"]); d = [d for d in st["決策"] if d.get("讀者")]; s.assertEqual(len(d), 1); s.assertTrue(d[0]["claim"].startswith("讀者建議：") and "每千字卡住" in d[0]["claim"]); s.assertFalse(d[0]["high_cost"])
        s.assertEqual(sorted(d[0]["讀者"]), sorted(st["讀者提過"])); ps = s.packs(); cal = [u for _, sy, u in ps if "【即將開寫的場景卡】" in u]; s.assertTrue(any("【第一次讀的人】\n每千字卡住幾處（2.0 以內算順）：S001 " in u for u in cal)); s.assertGreater(len(cal), len(st["章"]))      # 讀到太重的場，還沒寫的章要再校準一次
        wr = [u for _, sy, u in ps if "【場景卡】" in u and "【第一次讀的人現在記得的】" in u]; s.assertTrue(wr); s.assertIn("每千字", (s.w / "作者/審閱/P01-讀者.md").read_text()); lens = [u for _, sy, u in ps if sy.startswith("你是從頭重讀整部稿子的編輯")]; s.assertTrue(any("【第一次讀的人卡住的地方】" in u for u in lens))
    def test_152_前面的場改了_後面的場不連帶重讀(s):
        s.done(); w = s.ws(); st = s.st(); s.assertIsNone(w.read_due("P01", st)); st["場"]["S001"]["版"] += 1; s.assertEqual(w.read_due("P01", st), "S001"); st["場"]["S001"]["版"] -= 1; st["場"]["S002"]["版"] += 1; s.assertEqual(w.read_due("P01", st), "S002"); s.assertEqual(len(w.segs("甲" * 400 + "\n" + "乙" * 400 + "\n" + "丙" * 100)), 2)
        f = s.w / "作品/P01/讀者/S002.yaml"; r = yaml.safe_load(f.read_text()); r.pop("量法"); f.write_text(yaml.safe_dump(r, allow_unicode=True)); s.assertEqual(s.ws().read_due("P01", s.st()), "S002")      # 舊量法讀的要重讀
    def test_153_讀者的記性由程式執行(s):
        w = s.ws(); K = lambda *n: [{"name": x, "what": "印象" * 20} for x in n]; nm = lambda m: [k["名"] for k in m["認得"]]
        m = w.remember(None, {"known": K("王大明", "李小華", "陳阿土", "沒出現"), "story": "王大明和陳阿土在吵架"}, "王大明、李小華、陳阿土都來了"); s.assertEqual(nm(m), ["王大明", "李小華"]); s.assertEqual(m["經過"], "王大明和（名字沒記住）在吵架"); s.assertEqual(len(m["認得"][0]["是"]), 30)      # 一段只留兩個新的；沒留住的從經過裡塗掉
        m = w.remember(m, {"known": K("王大明", "李小華"), "story": ""}, "大明走了"); s.assertEqual([(k["見"], k["隔"]) for k in m["認得"]], [(2, 0), (1, 1)])                                         # 只叫後兩個字也算出現
        for _ in range(2): m = w.remember(m, {"known": K("王大明", "李小華"), "story": "李小華呢"}, "沒有人")
        s.assertEqual(nm(m), ["王大明"]); s.assertEqual(m["經過"], "（名字沒記住）呢"); s.assertIn("- 王大明：", w.recall(m)); s.assertIn("剛翻開第一頁", w.recall(None))                             # 只看過一次的，隔兩段以上就忘
    def test_159_前面的場寫過的事_讀者不記得_不算這一場太重(s):
        s.done(); w = s.ws(); old = dict(os.environ); s.addCleanup(lambda: (os.environ.clear(), os.environ.update(old))); os.environ.update(PATH=f"{H/'bin'}:{os.environ['PATH']}", FAKE_LOG=str(s.log), FAKE_STUCK="1", FAKE_WORD="黑傘")      # 直接呼叫也只能碰到假模型
        t = "第abc123場的正文第一句話。她把東西接過去。\n" * 3; a, _ = w.read_text(t, None, "甲", 1, before="前一場有人撐著一把黑傘。\n"); b, _ = w.read_text(t, None, "乙", 2, before=""); ps = s.packs()
        s.assertTrue(all(x.get("前") for g in a for x in g["卡"]) and w.stuck_of({"段": a}) and not w.stuck_of({"段": a}, True)); s.assertFalse(any(x.get("前") for g in b for x in g["卡"])); s.assertEqual(len(w.stuck_of({"段": b}, True)), len(w.stuck_of({"段": b})))
        u = [u for _, sy, u in ps if sy.startswith("你是第一次讀這部小說的普通讀者")]; s.assertTrue(any("【剛讀過的】\n前一場有人撐著一把黑傘。" in x for x in u)); s.assertTrue(any("【剛讀過的】\n（沒有，這是第一頁。）" in x for x in u))
        s.w.joinpath("系統/設定.yaml").write_text(s.w.joinpath("系統/設定.yaml").read_text() + "讀者近文_字: 20\n"); long = "很久以前的一句話，後面不該看到。\n" + "剛剛才讀到的這一句。\n"; s.assertEqual(s.ws().near(long), "剛剛才讀到的這一句。")      # 只留最近的，從段落開頭起算
    def test_155_設定集每個世界面向都要有_缺的退回補_沒用到也不砍(s):
        s.done(); w = s.ws(); import bible; st = s.st(); es = yaml.safe_load((s.w / "作品/P01/設定集.yaml").read_text())["條目"]; s.assertEqual(len(bible.KINDS), 17); s.assertEqual([k for k in bible.WORLD if not any(e["kind"] == k for e in es)], [])
        fill = [u for _, sy, u in s.packs() if "設定集還缺下面幾個面向" in u]; s.assertEqual(len(fill), 1); s.assertIn("【已有的條目】", fill[0]); tr = w.track("P01", st); s.assertIn("世界的各個面向", tr); s.assertIn("政治 1／", tr)
        e = next(e for e in es if e["kind"] == "政治" and not e["現況"]); s.assertNotIn(e["name"], tr.split("世界的各個面向")[0]); n = len(es); w.edit_bible("P01", st, [{**{k: e.get(k, "") for k in bible.ENTRY}, "body": ""}], [], keep=True); s.assertEqual(len(yaml.safe_load((s.w / "作品/P01/設定集.yaml").read_text())["條目"]), n)      # 世界面向砍不掉
    def test_156_存稿時段落統一空一行_迭代留一份額度_編號不回收(s):
        s.done(); w = s.ws(); st = s.st(); v = w.save_version("P01", st, "S001", "第一段\n　　第二段 \n\n\n第三段\n", "", "待檢"); s.assertEqual((s.w / f"作品/P01/正文/S001/v{v}.md").read_text(), "第一段\n\n　　第二段\n\n第三段\n")
        import bible; b = {"條目": [{"現況": [{"號": "F003"}]}], "末號": 7}; s.assertEqual(w.fno(b), "F008"); s.assertEqual(w.fno({"條目": [{"現況": [{"號": "F003"}]}]}), "F004")
        st = s.st(); w.cfg["月上限_USD"] = max(sum(w.ledger()), 0.01) / 0.95; s.assertIsNone(w.next_deep("P01", st)); w.cfg["月上限_USD"] = 10 ** 6; st["深化"] = [{"鏡頭": "重讀", "場": "S001", "目標": "改一句", "狀態": "未採用", "理由": "照做會變差"}]; s.assertIn("（未採用：照做會變差）", w.past(st, "重讀", ["S001"])); rr = [u for _, y, u in s.packs() if y.startswith("你是從頭重讀整部稿子的編輯")]; s.assertTrue(rr); s.assertTrue(all(u.startswith("【作者的構想】") for u in rr))
    def test_157_撤回時規則檔帶編號的行一律拿掉_內容沒變不另送審(s):
        s.done(); s.run_("say", "以後所有作品都不要寫下雨"); s.tick(1); f = s.w / "作者/規則/全域.md"; f.write_text(f.read_text() + "- 中斷時留下的一行（I0001）\n- 作者自己加的\n"); s.run_("say", "撤回 I0001"); s.tick(1); r = f.read_text(); s.assertNotIn("（I0001）", r); s.assertIn("作者自己加的", r)
        w = s.ws(); st = s.st(); a = st["篇"]["A01"]; n = a["送審版"]; s.assertTrue(n); w.do_package("P01", "A01"); s.assertEqual(s.st()["篇"]["A01"]["送審版"], n); s.assertFalse((s.w / f"作者/審閱/P01-A01-v{n+1}").exists())
    def test_158_讀者卡住太多的已寫場_系統自己拆場_卡住變少才留下_可撤回(s):
        s.tick(200, FAKE_STUCK="拆了就少", FAKE_SPLIT="1"); st = s.st(); ins = [yaml.safe_load(f.read_text()) | {"號": f.stem} for f in sorted((s.w / "系統/指令").glob("I*.yaml"))]; mine = [x for x in ins if x.get("來源") == "讀者"]; s.assertTrue(mine)
        a = next(x for x in mine if x.get("新場")); new = a["新場"][0]; s.assertEqual(st["順序"][:2], ["S001", new]); s.assertEqual(s.ws().card("P01", new)["title"], "拆出來的場"); s.assertEqual(a["場"], ["S001"]); s.assertGreater(st["場"]["S001"]["版"], 1)
        s.assertEqual(a["狀態"], "已完成"); r = (s.w / f"作者/回覆/{a['號']}.md").read_text(); s.assertIn("不是你的指示", r); s.assertIn("劇情不刪", r); s.assertIn("拆開以後，第一次讀的人每千字卡住", r); s.assertNotIn("還沒寫到", r); s.assertEqual(set(a["拆後"]), {"S001", new}); s.assertIn(f"撤回 {a['號']}", r)
        s.assertEqual((a["拆前處"], a["拆後處"]), (3, 2)); s.assertIn("卡住的地方一共 3 處 → 2 處。", r); s.assertNotIn("還原", r); s.assertFalse([x for x in ins if x.get("來源") == "還原"])      # 總處數變少才算拆成功
        s.assertTrue(all(x in st["拆過"] for x in ["S001", new])); s.assertFalse(st.get("待拆"))      # 每一場最多自動拆一次，拆出來的場不再自動拆
        w = s.ws(); bk = next((s.w / "小說").glob("*.md")).read_text(); x, y = (w.text("P01", st, z).strip() for z in ("S001", new)); s.assertIn(x + "\n\n<!-- 接著寫 -->\n\n" + y, bk); s.assertEqual(bk.count("＊") + bk.count("<!-- 接著寫 -->") + len(st["章"]), len(st["順序"]))      # 連著寫的兩場之間不印分隔
        s.assertIn("接著上一場寫", w.card_text("P01", new)); s.assertIn("下一場會從這一場的最後一句直接接下去", w.card_text("P01", "S001")); s.assertNotIn("接著上一場寫", w.card_text("P01", st["順序"][2]))
        s.assertEqual(w.edited_novel(next((s.w / "小說").glob("*.md")).relative_to(s.w).as_posix(), bk, bk.replace(y, y + "作者加的一句。", 1)), ""); s.assertTrue(w.text("P01", s.st(), new).strip().endswith("作者加的一句。"))      # 作者在可讀檔裡改字，仍然對得到那一場
        s.run_("say", f"撤回 {a['號']}"); s.tick(3); s.assertNotIn(new, s.st()["順序"])
    def test_160_拆了以後卡住的地方沒有變少_整次還原(s):
        s.tick(200, FAKE_STUCK="1", FAKE_SPLIT="1"); st = s.st(); ins = [yaml.safe_load(f.read_text()) | {"號": f.stem} for f in sorted((s.w / "系統/指令").glob("I*.yaml"))]; a = next(x for x in ins if x.get("來源") == "讀者" and x.get("新場")); new = a["新場"][0]
        s.assertEqual(a["狀態"], "已撤回"); s.assertGreaterEqual(a["拆後處"], a["拆前處"]); s.assertNotIn(new, st["順序"]); s.assertEqual(st["順序"][0], "S001"); r = (s.w / f"作者/回覆/{a['號']}.md").read_text(); s.assertIn("卡住的地方沒有變少，只是攤在更長的篇幅裡，所以還原成拆之前的樣子。", r)
        b = next(x for x in ins if x.get("來源") == "還原"); s.assertIn(f"撤回 {a['號']}", b["原話"]); s.assertIn("S001", st["拆過"]); s.assertFalse(st.get("待拆")); w = s.ws(); s.assertEqual(w.text("P01", st, "S001"), w.text("P01", st, "S001", 1))      # 正文回到拆之前那一版，而且不會再拆一次
        s.assertTrue(all(z["狀態"] == "完成" for z in st["場"].values())); d = [d for d in st["決策"] if d.get("讀者")]; s.assertEqual(len(d), 1); s.assertIn("S001", d[0]["讀者"])      # 還是太重：列給作者決定
    def test_125_改書名篇名和開場前的記憶(s):
        s.done(); s.run_("say", "書名和時空換一下，篇名也改，他記得的事也不對"); s.tick(1); st = s.st(); s.assertEqual(st["篇"]["A01"]["名"], "新篇名"); se = yaml.safe_load((s.w / "作品/P01/設定.yaml").read_text()); s.assertEqual(se["title"], "假的value欄位")
        o = yaml.safe_load((s.w / "作品/P01/角色/起點.yaml").read_text())["items"]; ks = [b["號"] for m in o for b in m["beliefs"]]; s.assertEqual(len(ks), len(set(ks))); s.assertTrue((s.w / "小說/假的value欄位.md").exists()); s.assertIn("新篇名", (s.w / "小說/假的value欄位.md").read_text())

    def test_126_直接說決策要改成什麼_就不再等確認(s):
        s.tick(1); f = s.w / "作品/P01/進度.yaml"; st = s.st(); st["決策"] = [{"編號": "D01", "claim": "冬天", "why": "", "alternative": "", "high_cost": True, "狀態": "系統暫定"}]; f.write_text(yaml.safe_dump(st, allow_unicode=True)); s.run_("say", "D01 改成夏天"); s.tick(1); d = s.st()["決策"][0]; s.assertEqual((d["狀態"], d["claim"]), ("作者確認", "改成夏天"))
    def test_127_迭代紀錄不透露還沒讀到的場(s):
        s.done(); f = s.w / "作品/P01/進度.yaml"; st = s.st(); st["深化"] = [{"編號": "X001", "鏡頭": "重讀", "類": "結構", "場": "S002", "目標": "兇手是他", "狀態": "未採用", "理由": "x"}]; f.write_text(yaml.safe_dump(st, allow_unicode=True)); g = s.w / "作者/迭代紀錄.md"
        s.run_("say", "讀到 第一章第一場"); s.tick(1); s.assertNotIn("兇手是他", g.read_text()); s.assertIn("還沒讀到", g.read_text()); s.run_("say", "劇透：全看"); s.tick(1); s.assertIn("兇手是他", g.read_text())

    def test_128_直接改最新正文檔_等於改那一場(s):
        s.done(); f = next((s.w / "小說").glob("*.md")); t = f.read_text(); a = s.st()["場"]["S001"]["版"]; f.write_text(t.replace("後面還有別的內容。", "作者親手改過的這一句。", 1)); s.tick(1); st = s.st(); s.assertEqual(st["場"]["S001"]["版"], a + 1); s.assertTrue(any("作者親手" in x for x in st["場"]["S001"]["作者句"])); s.tick(5); s.assertIn("作者親手改過", f.read_text())
        f.write_text(f.read_text().replace("＊", "").replace("作者親手", "又改了")); s.tick(1); s.assertIn("看不出改的是哪一場", (s.w / "作者/狀況.md").read_text()); s.assertNotIn("又改了", f.read_text())
    def test_129_執行期間改最新正文檔_不被蓋掉(s):
        s.done(); f = next((s.w / "小說").glob("*.md")); s.run_("say", "S001 那場請改短一點"); s.tick(1); s.tick(1, FAKE_EDIT=str(f), FAKE_EDIT_AT="寫得更好", FAKE_EDIT_TEXT="作者加在最後的一句。\n") if False else None
        old = f.read_text(); f.write_text(old.replace("後面還有別的內容。", "作者中途改的一句。", 1)); sys.path.insert(0, str(H.parent)) if False else None; r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(NOV.parent)!r}); import nov; w = nov.WS({str(s.w)!r}); print(w.novel('P01')[0]); print(w.touched('小說/'))"], capture_output=True, text=True); s.assertIn("小說/", r.stdout.split("\n")[1], r.stderr); s.assertIn("作者中途改的", f.read_text())
    def test_130_人物改名_資料與正文一起換_不重抽(s):
        s.done(); f = s.w / "作品/P01/進度.yaml"; st = s.st(); v = st["場"]["S001"]["版"]; g = s.w / f"作品/P01/正文/S001/v{v}.md"; g.write_text(g.read_text().rstrip() + "甲乙走了。\n"); s.tick(1); s.tick(12); v = s.st()["場"]["S001"]["版"]; s.run_("say", "甲乙改名叫戊己"); s.tick(1); st = s.st(); s.assertEqual(st["場"]["S001"]["版"], v + 1)
        s.assertIn("戊己走了", next((s.w / "小說").glob("*.md")).read_text()); s.assertNotIn("甲乙", (s.w / "作品/P01/設定.yaml").read_text() + (s.w / "作品/P01/設定集.yaml").read_text() + (s.w / "作品/P01/帳本/S001.yaml").read_text()); s.assertEqual(yaml.safe_load((s.w / "作品/P01/帳本/S001.yaml").read_text())["依據版本"], v + 1); s.assertIn("已經改名叫", (s.w / "作者/規則/P01.md").read_text())
        s.run_("say", "撤回 I0001"); s.tick(1); t = next((s.w / "小說").glob("*.md")).read_text(); s.assertIn("甲乙走了", t); s.assertNotIn("戊己", t + (s.w / "作品/P01/設定.yaml").read_text() + (s.w / "作品/P01/帳本/S001.yaml").read_text() + (s.w / "作者/規則/P01.md").read_text()); s.assertIn("甲乙", (s.w / "作品/P01/設定.yaml").read_text())
    def test_131_口語也能設參與程度_但不能代為核准(s):
        s.done(); s.run_("say", "以後每章寫完先給我看"); s.tick(1); s.assertEqual(yaml.safe_load((s.w / "作品/P01/作品.yaml").read_text())["參與"], "逐章"); s.run_("say", "你就幫我核准吧"); s.tick(1); s.assertNotIn("核准版", s.st()["篇"]["A01"]); s.assertIn("要請你自己打", s.reply(2))
    def test_132_逐章停下時說繼續_就往下寫(s):
        s.tick(12); s.run_("say", "參與：逐場"); s.tick(40); a = sum(x["版"] > 0 for x in s.st()["場"].values()); s.tick(5); s.assertEqual(a, sum(x["版"] > 0 for x in s.st()["場"].values())); s.run_("say", "繼續"); s.tick(12); s.assertGreater(sum(x["版"] > 0 for x in s.st()["場"].values()), a)
    def test_133_換試筆_作者提過的要求進場景卡(s):
        s.done(); s.run_("say", "S001 那場請改短一點"); s.tick(20); f = s.w / "系統/指令/I0001.yaml"; d = yaml.safe_load(f.read_text()); d["場"] = ["S002"]; d["狀態"] = "已完成"; f.write_text(yaml.safe_dump(d, allow_unicode=True)); s.run_("say", "P01 用試筆 2"); s.tick(1); s.assertTrue(yaml.safe_load((s.w / "作品/P01/規劃/場景/S002.yaml").read_text())["作者要求"]); s.assertNotIn("可讀版", s.st()["場"]["S002"])

if __name__ == "__main__": unittest.main()
