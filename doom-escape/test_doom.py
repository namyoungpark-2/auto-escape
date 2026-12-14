"""네트워크 없는 단위 테스트(가짜 HTTP). 실행: python -m unittest -v test_doom"""
import contextlib
import datetime as dt
import io
import os
import pathlib
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import requests

import app
import doom_fire as zd

LIST = '''<p class="name">기담정</p>
<ul><li class="on"><a href="home.php?go=rev.make.input&rev_days=2026-12-24&theme_time_num=1666"><div class="wrap"><span class="num">12:30 </span><span class="txt">예약가능</span></div></a></li></ul>
<p class="name">나폴리탄</p>
<ul><li class="on"><a href="home.php?go=rev.make.input&rev_days=2026-12-24&theme_time_num=1836">
  <div class="wrap">
    <span class="num">12:30 </span>
    <span class="txt">예약가능</span>
</div></a></li>
<li><a><div class="wrap"><span class="num">14:00 </span><span class="txt">예약마감</span></div></a></li></ul>'''
LIST_CLOSED = LIST.replace('<li class="on"><a href="home.php?go=rev.make.input&rev_days=2026-12-24&theme_time_num=1836">',
                           '<li><a>')
NOT_OPEN = '<div class="reserve_info">나폴리탄 예약가능일이 아닙니다</div>'
FIREWALL = "<html>Firewall Alert(406)</html>"
INPUT = '''<form name=register method=post action='../../core/res/rev.act.php'>
	<input type=hidden name=rev_days	value='2026-12-24'>
	<input type=hidden name=theme_time_num	value='1836'>
	<input type=hidden name=price	value='56000'>
	<input type=hidden name=price1	value='56000'>
	<input type=hidden name=price2	value='56000'>
	<input type=hidden name=price3	value='84000'>
	<input type=hidden name=act	value='make'>
	<input type=hidden name=layout_folder	value='layout/res'>
</form>'''
INPUT_ALERT = "<script>alert('예약 완료되었거나 잘못된 날짜입니다.')</script>"
ACT_OK = "<meta charset=\"utf-8\"/>\n<meta http-equiv='Refresh' content='0;url=../../layout/res/home.php?go=rev.kcp&num=132152'>"
ACT_FAIL = "<script>alert('이미 예약된 시간입니다')</script>"
KCP = '''<form name=register method=get action=home.php>
<select name=payment class=select>
        <option value='D'>무통장입금</option>
        </select>
    <input type=hidden name=num                value='132153'>
    <input type=hidden name=ck_code            value='80610'>
    <input type=hidden name=layout_folder    value='layout/res'>
</form>
<form name=order_info method=post>
    <input type="hidden" name="num" value='999'>
    <input type="hidden" name="buyr_name"    value="홍길동"/>
</form>'''
KCP_NO_CK = KCP.replace("    <input type=hidden name=ck_code            value='80610'>\n", "")

ARGS = dict(name="홍길동", mobile="010-0000-0000", day="2026-12-24", zizum="1", theme="나폴리탄",
            time="12:30", person=2, dry_run=False)


def args(**kw):
    return SimpleNamespace(**{**ARGS, **kw})


def future(sec):
    return dt.datetime.fromtimestamp(time.time() + sec)


class Base(unittest.TestCase):
    def setUp(self):
        self.sent, self.leaks, self.logs = [], [], []
        self.listing = lambda: (LIST, 200)
        self.input = lambda: INPUT
        self.act = lambda: ACT_OK
        self.kcp = KCP
        self.poll_delay = 0
        for p in (mock.patch.object(requests.Session, "request", autospec=True, side_effect=self.fake),
                  mock.patch.object(requests.adapters.HTTPAdapter, "send", side_effect=self.guard),
                  mock.patch.object(zd, "log", self.logs.append),
                  mock.patch.object(zd, "SAVE_DIR", tempfile.mkdtemp())):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: self.assertEqual(self.leaks, []))

    def guard(self, *a, **k):
        self.leaks.append("adapter")
        raise requests.ConnectionError("blocked")

    def fake(self, sess, method, url, **kw):
        self.sent.append((time.time(), method, url, kw, sess.headers.get("User-Agent")))
        R = lambda text, code=200: SimpleNamespace(text=text, status_code=code)
        if "rev.make.input" in url:
            return R(self.input())
        if "go=rev.make&" in url:
            time.sleep(self.poll_delay)
            return R(*self.listing())
        if "rev.act.php" in url:
            return R(self.act())
        if "go=rev.kcp" in url:
            return R(self.kcp)
        if "mutong" in url:
            return R("<script>mutong ok</script>", 200)
        if "rev.make.exe.php" in url:
            return R("<script>exe ok</script>")
        self.leaks.append(url)
        return R("")

    def urls(self, part):
        return [x for x in self.sent if part in x[2]]


class Parsing(Base):
    def test_parse_open_at(self):
        now = dt.datetime(2026, 12, 8, 9, 59, 59)
        self.assertEqual(zd.parse_open_at("2026-12-08 10:00:00", now), now)
        zd.parse_open_at("2026-12-08 10:00:00", now + dt.timedelta(seconds=60))
        with self.assertRaises(zd.Abort):
            zd.parse_open_at("2026-12-08 10:00:00", now + dt.timedelta(seconds=60.001))
        with self.assertRaises(zd.Abort):
            zd.parse_open_at("내일 열시", now)

    def test_find_slot(self):
        self.assertEqual(zd.find_slot(LIST, "나폴리탄", "12:30"), "1836")
        self.assertEqual(zd.find_slot(LIST, "기담정", "12:30"), "1666")
        self.assertIsNone(zd.find_slot(LIST, "나폴리탄", "14:00"))     # 마감
        self.assertIsNone(zd.find_slot(NOT_OPEN, "나폴리탄", "12:30"))  # 미오픈
        self.assertIsNone(zd.find_slot(LIST_CLOSED, "나폴리탄", "12:30"))  # 다른 테마만 가능

    def test_hidden_and_form(self):
        h = zd.hidden_fields(INPUT)
        self.assertEqual(h["theme_time_num"], "1836")
        self.assertEqual((h["price2"], h["price3"], h["layout_folder"], h["act"]), ("56000", "84000", "layout/res", "make"))
        f = zd.make_form(h, args())
        self.assertEqual((f["price"], f["person"], f["ck_agree"]), ("56000", "2", "on"))
        self.assertEqual((f["mobile1"], f["mobile2"], f["mobile3"], f["name"]), ("010", "0000", "0000", "홍길동"))
        self.assertEqual(zd.make_form(h, args(person=3))["price"], "84000")

    def test_parse_num(self):
        self.assertEqual(zd.parse_num(ACT_OK), "132152")
        self.assertIsNone(zd.parse_num(ACT_FAIL))
        self.assertEqual(zd.alert(ACT_FAIL), "이미 예약된 시간입니다")

    def test_kcp_hidden(self):
        h = zd.hidden_fields(KCP)
        self.assertEqual(h, {"num": "132153", "ck_code": "80610", "layout_folder": "layout/res"})
        self.assertEqual(zd.hidden_fields(INPUT_ALERT), {})
        self.assertNotIn("ck_code", zd.hidden_fields(KCP_NO_CK))


class MainArgs(Base):
    def test_main_bad_args(self):
        good = ["홍길동", "010-0000-0000", "2026-12-24", "1", "나폴리탄", "12:30"]
        at = future(300).strftime("%Y-%m-%d %H:%M:%S")
        old = future(-70).strftime("%Y-%m-%d %H:%M:%S")
        cases = [good + [at, "--person", "7"], ["홍길동", "01012345678"] + good[2:] + [at],
                 good[:2] + ["12/24"] + good[3:] + [at], good[:5] + ["1230", at],
                 good[:3] + ["5"] + good[4:] + [at], good + [old]]
        for argv in cases:
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as c:
                    zd.main(argv)
                self.assertNotEqual(c.exception.code, 0)
        self.assertEqual(self.sent, [])

    def test_main_last_line(self):
        argv = ["홍길동", "010-0000-0000", "2026-12-24", "1", "나폴리탄", "12:30", "2099-01-01 00:00:00"]
        with mock.patch.object(zd, "wait_open", return_value=0.0), mock.patch.object(zd, "fire", return_value="132152"):
            zd.main(argv)
            self.assertTrue(self.logs[-1].startswith("결과: 확정까지 완료"))
            self.kcp = KCP_NO_CK
            with self.assertRaises(SystemExit) as c:
                zd.main(argv)
        self.assertEqual(c.exception.code, 1)
        self.assertIn("132152", self.logs[-1])
        self.assertIn("PHPSESSID", self.logs[-1])


class Fire(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(zd, "GIVE_UP", 0)
        p.start()
        self.addCleanup(p.stop)

    def test_wait_open_logs_offset(self):
        with mock.patch.object(zd, "server_offset", return_value=(0.123, 0.01)):
            self.assertEqual(zd.wait_open(future(-5)), 0.123)
        self.assertTrue(any("+0.123" in m for m in self.logs))

    def test_fire_timing(self):
        self.listing = lambda: (NOT_OPEN, 200)
        fire_at = future(5.3)
        self.assertIsNone(zd.fire(args(), fire_at, 5.0, requests.Session()))
        polls = self.urls("go=rev.make&")
        first = polls[0][0] + 5.0 - fire_at.timestamp()
        self.assertTrue(0 <= first < 0.05, first)
        gaps = [b[0] - a[0] for a, b in zip(polls, polls[1:])]
        self.assertTrue(gaps and all(0.07 <= g <= 0.13 for g in gaps), gaps)
        self.assertEqual(self.urls("rev.act"), [])
        self.assertTrue(all(x[4] == zd.UA for x in self.sent))

    def test_fire_books_once(self):
        self.poll_delay = 0.25
        s = requests.Session()
        self.assertEqual(zd.fire(args(), future(0.2), 0.0, s), "132152")
        act = self.urls("rev.act")
        self.assertEqual(len(act), 1)
        self.assertEqual([x for x in self.urls("go=rev.make&") if x[0] > act[0][0]], [])
        kw = act[0][3]
        self.assertEqual(kw["headers"]["Origin"], zd.BASE)
        self.assertIn("go=rev.make.input", kw["headers"]["Referer"])
        self.assertEqual(kw["data"]["price"], kw["data"]["price2"])

    def test_fire_retry_after_alert(self):
        ins, acts = [INPUT_ALERT], [ACT_FAIL]
        self.input = lambda: ins.pop() if ins else INPUT
        self.act = lambda: acts.pop() if acts else ACT_OK
        self.assertEqual(zd.fire(args(), future(0.1), 0.0, requests.Session()), "132152")
        self.assertEqual(len(self.urls("rev.act")), 2)
        self.assertTrue(any("이미 예약된 시간입니다" in m for m in self.logs))

    def test_fire_timeout(self):
        self.listing = lambda: (NOT_OPEN, 200)
        fire_at = future(0.2)
        with mock.patch.object(zd, "GIVE_UP", 0.3):
            self.assertIsNone(zd.fire(args(), fire_at, 0.0, requests.Session()))
        end = fire_at.timestamp() + 1.3
        self.assertEqual([x for x in self.sent if x[0] > end + 0.05], [])

    def test_fire_firewall(self):
        self.listing = lambda: (FIREWALL, 406)
        self.assertIsNone(zd.fire(args(), future(0.05), 0.0, requests.Session()))
        self.assertTrue(any("방화벽" in m for m in self.logs))

    def test_fire_dry_run(self):
        self.assertEqual(zd.fire(args(dry_run=True), future(0.1), 0.0, requests.Session()), "dry")
        self.assertEqual(self.urls("rev.act"), [])
        self.assertTrue(any("ck_agree" in m for m in self.logs))


class Pay(Base):
    def test_pay_ok(self):
        self.assertTrue(zd.pay(requests.Session(), "132152"))
        kcp, mutong, exe = [x for x in self.sent]
        self.assertIn("go=rev.kcp&num=132152", kcp[2])
        self.assertIn("rev.make.mutong.php", mutong[2])
        self.assertIn("ck_code=80610", mutong[2])
        self.assertEqual(mutong[3]["headers"]["Referer"], kcp[2])
        self.assertIs(mutong[3]["allow_redirects"], False)
        self.assertIn("rev.make.exe.php", exe[2])
        self.assertEqual(exe[3]["headers"]["Referer"], mutong[2])
        self.assertTrue(any("mutong ok" in m for m in self.logs) and any("exe ok" in m for m in self.logs))

    def test_pay_no_ck(self):
        self.kcp = KCP_NO_CK
        self.assertFalse(zd.pay(requests.Session(), "132152"))
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(os.path.exists(os.path.join(zd.SAVE_DIR, "doom_kcp_132152.html")))


THEMES = ["나폴리탄", "Rendering", "기담정", "인앤아웃"]
CLOSED4 = "".join(f'<p class="name">{t}</p><p class="num">1호점</p>'
                  '<div class="reserve_info">예약가능일이 아닙니다</div>\n' for t in THEMES)
LIST4 = LIST + '''
<p class="name">Rendering</p>
<ul><li class="on"><a href="home.php?go=rev.make.input&rev_days=2026-12-24&theme_time_num=1900"><div class="wrap"><span class="num">11:20 <img src='../images/board/sale.png'></span><span class="txt">예약가능</span></div></a></li></ul>
<p class="name">인앤아웃</p>
<ul><li><a><div class="wrap"><span class="num">15:00 </span><span class="txt">예약마감</span></div></a></li></ul>'''
OK_KW = dict(theme="나폴리탄", zizum="1", day="2026-12-24", time_="12:30", person=2, name="홍길동",
             mobile="010-0000-0000", dry_run=False)


class Gui(Base):
    def test_list_slots(self):
        r = zd.list_slots(LIST4)
        self.assertEqual(set(r), set(THEMES))
        self.assertEqual(r["나폴리탄"], [("12:30", True), ("14:00", False)])
        self.assertIn(("11:20", True), r["Rendering"])
        self.assertEqual(zd.list_slots(CLOSED4), {t: [] for t in THEMES})
        self.assertEqual(zd.list_slots(FIREWALL), {})

    def test_lookup_fallback(self):
        pages = [CLOSED4, LIST4]
        self.listing = lambda: (pages.pop(0), 200)
        slots, src = app.lookup("2026-12-24", "1")
        self.assertEqual(src, "2026-12-17")
        self.assertEqual(set(slots), set(THEMES))
        self.assertIn("rev_days=2026-12-17", self.urls("go=rev.make&")[1][2])

    def test_check_start_errors(self):
        at = future(300).strftime("%Y-%m-%d %H:%M:%S")
        old = future(-70).strftime("%Y-%m-%d %H:%M:%S")
        cases = [dict(theme=""), dict(zizum="5"), dict(day="12/24"), dict(time_="1230"), dict(person=7),
                 dict(name=" "), dict(mobile="01012345678"), dict(time_="12:30 (마감)"),
                 dict(open_at="내일"), dict(open_at=old)]
        for c in cases:
            with self.subTest(c=c):
                with self.assertRaises(ValueError) as e:
                    app.check_start(**{**OK_KW, "open_at": at, **c})
                self.assertTrue(str(e.exception))

    def test_check_start_ok(self):
        at = future(300).replace(microsecond=0)
        a, fire_at = app.check_start(**OK_KW, open_at=str(at))
        want = {k: v for k, v in OK_KW.items() if k != "time_"}
        self.assertEqual(vars(a), {**want, "time": "12:30", "open_at": str(at)})
        self.assertEqual(fire_at, at - dt.timedelta(seconds=1))

    def test_wait_open_cancel(self):
        c = threading.Event()
        threading.Timer(0.2, c.set).start()
        t0 = time.time()
        with mock.patch.object(zd, "server_offset", return_value=(0, 0.01)):
            with self.assertRaises(zd.Abort):
                zd.wait_open(future(60), c)
        self.assertLess(time.time() - t0, 1)

    def test_fire_cancel(self):
        self.listing = lambda: (NOT_OPEN, 200)
        c = threading.Event()
        threading.Timer(0.3, c.set).start()
        t0 = time.time()
        with mock.patch.object(zd, "GIVE_UP", 30):
            with self.assertRaises(zd.Abort):
                zd.fire(args(), future(0), 0.0, requests.Session(), c)
        self.assertLess(time.time() - t0, 1)
        self.assertEqual([x for x in self.sent if x[0] > t0 + 0.3 + 0.15], [])

    def test_run_dry(self):
        with mock.patch.object(zd, "server_offset", return_value=(0.0, 0.01)):
            ok, msg = zd.run(args(dry_run=True, open_at="x"), future(0.1))
        self.assertTrue(ok)
        self.assertIn("드라이런", msg)
        for part in ("rev.act", "mutong", "rev.make.exe"):
            self.assertEqual(self.urls(part), [])

    def test_run_on_book(self):
        calls = []
        with mock.patch.object(zd, "server_offset", return_value=(0.0, 0.01)):
            r = zd.run(args(open_at="x"), future(0.1), on_book=lambda: calls.append(1))
        self.assertEqual(r, (True, "결과: 확정까지 완료 (num 132152)"))
        self.assertEqual(calls, [1])

    def test_open_at_for(self):
        want = {"1": "2026-12-16 00:00:00", "2": "2026-12-15 23:00:00",
                "3": "2026-12-23 23:30:00", "4": "2026-12-23 23:45:00"}
        for z, w in want.items():
            self.assertEqual(zd.open_at_for("2026-12-30", z), w)
        self.assertIsNone(zd.open_at_for("2026-12-30", "9"))
        self.assertIsNone(zd.open_at_for("12/30", "1"))

    def test_open_default(self):
        NOW = dt.datetime(2026, 12, 14, 12, 0)
        at, note = app.open_default("2026-12-30", "1", NOW)
        self.assertEqual(at, "2026-12-16 00:00:00")
        self.assertIn("1호점 00:00, 14일 전", note)
        self.assertIn("추정", app.open_default("2026-12-30", "2", NOW)[1])
        at, note = app.open_default("2026-12-17", "1", NOW)
        self.assertEqual(at, "2026-12-03 00:00:00")
        self.assertIn("이미 열린", note)
        at, note = app.open_default("2026-12-13", "1", NOW)
        self.assertEqual(at, ""); self.assertIn("지난", note)
        self.assertEqual(app.open_default("x", "1", NOW)[0], "")
        at, note = app.open_default("2026-12-30", "9", NOW)
        self.assertEqual(at, ""); self.assertIn("직접 입력", note)

    def test_check_start_already_open(self):
        NOW = dt.datetime(2026, 12, 14, 12, 0)
        a, fire_at = app.check_start(**{**OK_KW, "day": "2026-12-17", "open_at": "2026-12-03 00:00:00"}, now=NOW)
        self.assertEqual(fire_at, NOW)
        self.assertEqual(a.open_at, "2026-12-03 00:00:00")
        for day, at in (("2026-12-17", "2026-12-03 01:00:00"), ("2026-12-13", "2026-11-29 00:00:00")):
            with self.assertRaises(ValueError):
                app.check_start(**{**OK_KW, "day": day, "open_at": at}, now=NOW)

    def test_profile(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "PROFILE_FILE", pathlib.Path(d) / "p.json"):
            self.assertIsNone(app.load_profile())
            app.save_profile(True, "홍길동", "010-0000-0000")
            self.assertEqual(app.load_profile(), {"name": "홍길동", "mobile": "010-0000-0000"})
            app.save_profile(False, "", "")
            self.assertIsNone(app.load_profile())


if __name__ == "__main__":
    unittest.main()
