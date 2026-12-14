"""네트워크 없는 단위 테스트. 실행: python -m unittest -v test_zeroworld"""
import datetime as dt
import pathlib
import tempfile
import threading
import time
import unittest
from unittest import mock

import zeroworld_fire as zf
import app

OK_URL = "https://zeroworldkorea.com/core/res/rev.make.exe.php?code=abc&layout_folder=layout/res"
OK_RESP = '<script>top.location.href="rev.make.exe.php?code=abc&layout_folder=layout/res";</script>'
BAD_CAPTCHA = "<script>alert('자동등록방지코드가 잘못 입력되었습니다');</script>"
OTHER = "<script>alert('다른 안내');</script>"

THEMES = ("<a href=\"javascript:fun_theme_select('40','2')\" x><p class=\"choice-themes__name\">타쿠의 &amp; 심야괴담</p></a>"
          "<a href=\"javascript:fun_theme_select('39','2')\" x><p class=\"choice-themes__name\">인터뷰</p></a>")
TIMES = ('<a class="choice-time__time" href="javascript:fun_theme_time_select(\'782\',\'0\')">10:50</a>'
         '<a class="choice-time__time disable">12:10</a>'
         '<a class="choice-time__time" href="javascript:fun_theme_time_select(\'784\',\'0\')">13:30</a>')
PERSONS = "<option value='2'>2명   ( 66,000원 )<option value='3'>3명   ( 99,000원 )"


class Resp:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.body.encode()


def fake_post(times=TIMES, empty_days=()):
    def post(path, data):
        act = data["act"]
        if act == "theme_list":
            return THEMES
        if act == "theme_time_list":
            return "" if data["rev_days"] in empty_days else times
        return PERSONS
    return post


def mk_sessions(n=zf.SESSIONS):
    return [{"k": i + 1, "d": mock.Mock(), "code": "1111", "cookie": f"PHPSESSID=s{i + 1}", "threads": [],
             "n": 0, "skipped": 0, "bad": threading.Event(), "body": b"x",
             "headers": {"Cookie": f"PHPSESSID=s{i + 1}"}} for i in range(n)]


class Base(unittest.TestCase):
    def setUp(self):
        self.logs = []
        p = mock.patch.object(zf, "log", self.logs.append)
        p.start()
        self.addCleanup(p.stop)


class Parsing(Base):
    def test_parse_success(self):
        self.assertEqual(zf.parse(OK_RESP), OK_URL)
        self.assertIsNone(zf.parse(OTHER))

    def test_constants(self):
        self.assertEqual(zf.LIMITED_MS, list(range(-1000, -200, 100)))
        self.assertEqual(zf.FORCED_MS, [-200, -100, 0])
        self.assertEqual((zf.STAGGER_MS, zf.SESSIONS, zf.MAX_INFLIGHT, zf.TIMEOUT), (33, 3, 2, 60))

    def test_fire_plan(self):
        T = dt.datetime(2026, 12, 24, 12, 30, 0)
        plan = zf.fire_plan(T)
        ms = lambda a: int((a - T).total_seconds() * 1000)
        self.assertEqual(len(plan), 33)
        self.assertEqual(sum(f for _, _, f in plan), 9)
        self.assertTrue(all(a <= T for a, _, _ in plan))
        self.assertEqual(max(a for a, _, _ in plan), T)
        self.assertEqual(min(ms(a) for a, i, _ in plan if i == 2), -1066)
        self.assertEqual([(ms(a), i) for a, i, _ in plan[:4]], [(-1066, 2), (-1033, 1), (-1000, 0), (-966, 2)])
        self.assertEqual([(ms(a), i, f) for a, i, f in plan[-3:]], [(-66, 2, True), (-33, 1, True), (0, 0, True)])

    def test_parse_open_at(self):
        now = dt.datetime(2026, 12, 10, 12, 30, 0)
        self.assertEqual(zf.parse_open_at("2026-12-10 12:30:30", now), dt.datetime(2026, 12, 10, 12, 30, 29))
        with self.assertRaises(zf.Abort):
            zf.parse_open_at("오늘", now)
        with self.assertRaises(zf.Abort):
            zf.parse_open_at("2026-12-10 12:28:59", now)   # fire_at(12:28:58) 보다 62초 경과
        zf.parse_open_at("2026-12-10 12:29:30", now)       # fire_at 보다 31초 경과는 통과


class Listing(Base):
    def test_list_themes(self):
        with mock.patch.object(zf, "post", fake_post()):
            self.assertEqual(zf.list_themes("2026-12-24"), {"40": "타쿠의 & 심야괴담", "39": "인터뷰"})

    def test_list_times(self):
        with mock.patch.object(zf, "post", fake_post()):
            times, slots, src = zf.list_times("40", "2026-12-24")
        self.assertEqual(times, ["10:50", "12:10", "13:30"])
        self.assertEqual(slots, {"10:50": "782", "13:30": "784"})   # 마감(12:10)은 slots 에 없음
        self.assertEqual(src, "2026-12-24")
        with mock.patch.object(zf, "post", fake_post(empty_days=("2026-12-24",))):
            self.assertEqual(zf.list_times("40", "2026-12-24")[2], "2026-12-31")

    def test_list_persons(self):
        with mock.patch.object(zf, "post", fake_post()):
            self.assertEqual(zf.list_persons("40", "2026-12-24"), {"2": "66,000원", "3": "99,000원"})

    def test_list_open_days(self):
        html = ('<div class="calendar__cell disable day_index  "><a href="#self">9</a></div>'
                '<div class="calendar__cell day_index today  is-active"><a href="javascript:fun_days_select(\'2026-12-10\',\'9\')">10</a></div>'
                '<div class="calendar__cell day_index  sat "><a href="javascript:fun_days_select(\'2026-12-12\',\'11\')">12</a></div>')
        with mock.patch.object(zf, "post", return_value=html) as p:
            self.assertEqual(zf.list_open_days("2026-12-01"), {"2026-12-10", "2026-12-12"})
            self.assertEqual(p.call_args[0][1]["act"], "calendar")

    def test_prepare(self):
        with mock.patch.object(zf, "post", fake_post()):
            self.assertEqual(zf.prepare("2026-12-24", "13:30", "40", "3"), ("784", "타쿠의 & 심야괴담", "99,000원"))

    def test_prepare_aborts(self):
        with mock.patch.object(zf, "post", fake_post()):
            for args in [("2026-12-24", "09:00", "40", "3"), ("2026-12-24", "12:10", "40", "3"),
                         ("2026-12-24", "13:30", "40", "9"), ("2026-12-24", "13:30", "99", "3")]:
                with self.subTest(args=args), self.assertRaises(zf.Abort):
                    zf.prepare(*args)


class Fire(Base):
    def run_fire(self, responder, sessions=None):
        sessions = sessions or mk_sessions()
        fire_at = dt.datetime.now() + dt.timedelta(seconds=1.2)
        T = (fire_at + dt.timedelta(seconds=1)).timestamp()
        sent = []

        def urlopen(req, timeout=None):
            ck = req.get_header("Cookie")
            sent.append((time.time(), ck))
            return Resp(responder(ck, sent, T))
        with mock.patch.object(zf.urllib.request, "urlopen", urlopen):
            res = zf.fire(sessions, fire_at, 0.0)
        return res, sessions, sent, T

    def test_fire_skip_inflight(self):
        def block(ck, sent, T):
            time.sleep(max(0, T + 0.3 - time.time()))
            return OTHER
        _, sessions, sent, T = self.run_fire(block)
        self.assertEqual([(s["n"], s["skipped"]) for s in sessions], [(5, 6)] * 3)
        self.assertTrue(all(t < T + 0.05 for t, _ in sent))

    def test_fire_logs_every_shot(self):
        def block(ck, sent, T):
            time.sleep(max(0, T + 0.3 - time.time()))
            return OTHER
        _, sessions, sent, _ = self.run_fire(block)
        sends = [m for m in self.logs if "보냄" in m and m.endswith("…")]
        skips = [m for m in self.logs if "건너뜀" in m and "응답 대기" in m]
        self.assertEqual(len(sends), len(sent))                       # 보낸 요청마다 보내는 순간 한 줄
        self.assertEqual(len(skips), sum(s["skipped"] for s in sessions))   # 건너뛴 발사도 한 줄씩
        self.assertTrue(any(m.startswith("  응답 대기 중: S") for m in self.logs))

    def test_fire_unanswered_warns(self):
        def hang(ck, sent, T):
            time.sleep(7)   # 늦은 응답 대기(5초)보다 길게
            return OTHER
        with mock.patch.object(zf, "TIMEOUT", 0):   # 늦은 응답 대기를 5초로 줄인다
            res, _, sent, _ = self.run_fire(hang)
        self.assertTrue(any(m.startswith(f"  끝까지 응답 없음 {len(sent)}개") for m in self.logs))
        self.assertTrue(any("응답을 못 받았거나 실패한 요청" in m for m in self.logs))
        self.assertEqual(res, "결과: 성공 응답 없음")

    def test_fire_first_success_only(self):
        def ok(ck, sent, T):
            time.sleep(0.15)
            return OK_RESP
        res, sessions, _, _ = self.run_fire(ok)
        calls = [c for s in sessions for c in s["d"].execute_script.call_args_list if "location.href" in c.args[0]]
        self.assertEqual(len(calls), 1)
        self.assertTrue(any("추가 성공 링크는 열지 않음" in m for m in self.logs))
        self.assertTrue(res.startswith("결과: 성공"))

    def test_fire_captcha_bad_stops(self):
        res, sessions, _, _ = self.run_fire(lambda ck, s, T: BAD_CAPTCHA if ck == "PHPSESSID=s1" else OTHER)
        self.assertEqual(sessions[0]["n"], 1)
        self.assertTrue(sessions[0]["bad"].is_set())
        self.assertEqual([sessions[1]["n"], sessions[2]["n"]], [11, 11])
        self.assertEqual(res, "결과: 성공 응답 없음")

    def test_fire_late_success_opens(self):
        def late(ck, sent, T):
            if len(sent) == 33:   # 정렬상 마지막(정각) 발사
                time.sleep(max(0, T + 0.5 - time.time()))
                return OK_RESP
            return OTHER
        res, sessions, _, _ = self.run_fire(late)
        calls = [c for s in sessions for c in s["d"].execute_script.call_args_list if "location.href" in c.args[0]]
        self.assertEqual(len(calls), 1)
        self.assertTrue(res.startswith("결과: 성공"))


class OpenSessions(Base):
    def drivers(self, cookies):
        ds = []
        for c in cookies:
            d = mock.Mock()
            d.get_cookies.return_value = c
            d.execute_script.side_effect = lambda js, *a: "UA-X" if "userAgent" in js else None
            ds.append(d)
        return ds

    def run_open(self, answers, cookies=None, cancel=None):
        cookies = cookies or [[{"name": "PHPSESSID", "value": f"secret{i}"}] for i in range(3)]
        ds = self.drivers(cookies)
        asked, it = [], iter(answers)

        def ask(k):
            asked.append(k)
            return next(it)
        with mock.patch.object(zf, "open_browser", side_effect=ds), mock.patch.object(zf, "mark_session"), \
                mock.patch.object(zf, "save_captcha", return_value="src"):
            return zf.open_sessions("2026-12-24", "40", "784", "3", "홍길동", "010-0000-0000",
                                    ask=ask, path=None, cancel=cancel), ds, asked

    def test_open_sessions(self):
        sessions, ds, asked = self.run_open(["1234", "1234", "5678", "9012"])
        self.assertEqual([s["code"] for s in sessions], ["1234", "5678", "9012"])
        self.assertEqual(asked, [1, 2, 2, 3])
        self.assertEqual(sessions[0]["headers"]["User-Agent"], "UA-X")
        self.assertTrue(any("같은 코드 1234" in m for m in self.logs))
        self.assertFalse(any("secret" in m for m in self.logs))
        self.assertIn("input_captcha=1234", sessions[0]["body"].decode())

    def test_new_image_clicks(self):
        sessions, ds, _ = self.run_open(["", "1234", "5678", "9012"])
        self.assertTrue(any("captcha_img').click()" in c.args[0] for c in ds[0].execute_script.call_args_list))

    def test_open_sessions_aborts(self):
        same = [[{"name": "PHPSESSID", "value": "x"}]] * 3
        with self.assertRaises(zf.Abort):
            self.run_open(["1111", "2222", "3333"], cookies=same)
        with self.assertRaises(zf.Abort):
            self.run_open(["1111"], cookies=[[{"name": "a", "value": "b"}]] * 3)

    def test_cancel_before_browser(self):
        c = threading.Event(); c.set()
        with mock.patch.object(zf, "open_browser") as ob, self.assertRaises(zf.Abort):
            zf.open_sessions("2026-12-24", "40", "784", "3", "a", "010-0000-0000", cancel=c)
        ob.assert_not_called()

    def test_wait_open_cancel(self):
        c = threading.Event(); c.set()
        with mock.patch.object(zf, "server_offset", return_value=(0, 0)), \
                mock.patch.object(zf.urllib.request, "urlopen") as uo, self.assertRaises(zf.Abort):
            zf.wait_open(dt.datetime.now() + dt.timedelta(seconds=100), mk_sessions(), cancel=c)
        uo.assert_not_called()


class AppLogic(unittest.TestCase):
    ARGS = dict(theme_num="40", day="2026-12-24", looked_day="2026-12-24", time_="13:30",
                times=["10:50", "12:10", "13:30"], slots={"10:50": "782", "13:30": "784"},
                person="3", persons={"3": "99,000원"}, name="홍길동", mobile="010-0000-0000",
                at_s="2026-12-10 12:30:00", now=dt.datetime(2026, 12, 10, 12, 0, 0))

    def test_check_start(self):
        j = app.check_start(**self.ARGS)
        self.assertEqual(j, {"day": "2026-12-24", "theme_num": "40", "theme_time_num": "784", "person": "3",
                             "name": "홍길동", "mobile": "010-0000-0000", "fire_at": dt.datetime(2026, 12, 10, 12, 29, 59)})
        bad = [dict(theme_num=""), dict(day="내일"), dict(day="2026-12-25"), dict(time_=""), dict(time_="12:10"),
               dict(person="2"), dict(name=" "), dict(mobile="01012345678"), dict(at_s="내일"),
               dict(at_s="2026-12-10 11:00:00")]
        for b in bad:
            with self.subTest(b=b), self.assertRaises(ValueError):
                app.check_start(**{**self.ARGS, **b})
        self.assertEqual(app.default_open("2026-12-24"), "2026-12-10 12:30:00")

    def test_profile(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "PROFILE_FILE", pathlib.Path(d) / "p.json"):
            self.assertIsNone(app.load_profile())
            app.save_profile(True, "홍길동", "010-0000-0000")
            self.assertEqual(app.load_profile(), {"name": "홍길동", "mobile": "010-0000-0000"})
            app.save_profile(False, "", "")
            self.assertFalse(app.PROFILE_FILE.exists())


if __name__ == "__main__":
    unittest.main()
