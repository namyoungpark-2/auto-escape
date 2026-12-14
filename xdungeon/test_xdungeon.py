"""네트워크 없는 단위 테스트(가짜 crypt·가짜 코드만 사용). 실행: python -m unittest -v test_xdungeon"""
import datetime as dt
import pathlib
import re
import tempfile
import threading
import time
import unittest
from unittest import mock

import xdungeon_fire as xf
import app

OK_URL = "https://xdungeon.net/layout/res/home.php?go=rev.toss&code=TESTCODE"
OK_RESP = "<script>location.href='../../layout/res/home.php?go=rev.toss&code=TESTCODE';</script>"
BAD_CAPTCHA = "<script>alert('자동등록방지 코드가 일치하지 않습니다');</script>"
OTHER = "<script>alert('다른 안내');</script>"
TODAY = dt.date(2026, 12, 14)
PRICES = {f"price{n}": str(52000 * n) for n in range(2, 8)}

MAKE_PAGE = ("<input type=hidden name=zizum_num value='3'><input type=hidden name=person_max value='5'>"
             + "".join(f"<input type=hidden name=price{n} value='{52000 * n if n < 7 else 0}'>" for n in range(2, 8))
             + "<option value='2'>2명<option value='3'>3명<option value='5'>5명")


def li(cls, t, crypt=None, extra=""):
    link = f'<a href="home.php?go=rev.make&crypt_data={crypt}">{t}</a>' if crypt else t
    return f'<li class="{cls}">{extra}{link}</li>'


def main_page(theme_num, title, slots):
    """slots: [(시각, crypt|None)] — crypt 없으면 마감. 마지막에 테마 아닌 박스와 예약안내를 붙인다."""
    lis = "".join(li("on" if c else "end", t, c, "<span>SALE</span>" if i == 0 else "") for i, (t, c) in enumerate(slots))
    return (f'<div class="box"><a href="javascript:_fun_theme_view(\'{theme_num}\')"></a>'
            f'<p class="tit">{title}</p><ul>{lis}</ul></div>')


TAIL = '<div class="box"><p class="tit">공지</p></div><!-- box --><p class="tit">예약 안내</p><li class="x">09:00</li>'
PAGE = (main_page("7", "공포 &amp; 테마", [("10:00", "FAKECRYPT1=="), ("11:30", None), ("13:00", "FAKECRYPT2==")])
        + main_page("8", "닫힌 테마", [("10:00", None)])
        + TAIL)
PAGE = PAGE.replace("</ul></div>", '<li class="on"><!-- <a href="x?crypt_data=OLDLINK">14:00</a> -->14:00</li></ul></div>', 1)
CLOSED_PAGE = (f'<div class="box"><a href="javascript:_fun_theme_view(\'7\')"></a><p class="tit">공포</p>'
               f'<p>예약 오픈시간이 아닙니다</p></div>' + TAIL)


class Resp:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.body.encode()


def fake_get(days, calls=None):
    """days: {날짜: rev.main 화면}. rev.make 는 MAKE_PAGE."""
    def get(path):
        if calls is not None:
            calls.append(path)
        if "go=rev.main" in path:
            return days.get(re.search(r"rev_days=([\d-]+)", path).group(1), "")
        if "go=rev.make" in path:
            return MAKE_PAGE
        raise AssertionError(path)
    return get


def mk_sessions(n=xf.SESSIONS):
    return [{"k": i + 1, "d": mock.Mock(), "code": "11111", "cookie": f"PHPSESSID=s{i + 1}", "threads": [],
             "n": 0, "skipped": 0, "bad": threading.Event(), "body": b"x", "keep": "/keep",
             "headers": {"Cookie": f"PHPSESSID=s{i + 1}"}} for i in range(n)]


JOB = dict(zizum="3", theme_num="7", day="2026-12-20", time="11:30", time_index="1", person="3", person_max="5",
           prices=PRICES, amount=156000, name="홍길동", mobile="010-0000-0000")


class Base(unittest.TestCase):
    def setUp(self):
        self.logs = []
        p = mock.patch.object(xf, "log", self.logs.append)
        p.start()
        self.addCleanup(p.stop)


class Parsing(Base):
    def test_zizums(self):
        self.assertEqual(len(xf.ZIZUMS), 9)
        self.assertEqual({n for n, _, _ in xf.ZIZUMS}, {"1", "2", "3", "4", "5", "6", "7", "9", "10"})

    def test_default_open(self):
        self.assertEqual(xf.default_open("4", "2026-12-20"), "2026-12-14 17:00:00")
        self.assertEqual(xf.default_open("3", "2026-12-20"), "2026-12-14 13:00:00")
        self.assertEqual(xf.default_open("10", "2026-12-20"), "2026-12-14 21:00:00")

    def test_theme_boxes(self):
        b = xf.theme_boxes(PAGE)
        self.assertEqual(set(b), {"7", "8"})   # 공지 박스·예약안내는 테마가 아님
        self.assertEqual(b["7"]["title"], "공포 & 테마")
        self.assertEqual(b["7"]["times"], ["10:00", "11:30", "13:00", "14:00"])   # 마감 포함, SALE 제거
        self.assertEqual(b["7"]["crypts"], {"10:00": "FAKECRYPT1==", "13:00": "FAKECRYPT2=="})   # 주석 속 링크 무시
        self.assertEqual(b["8"]["crypts"], {})
        self.assertNotIn("09:00", sum((v["times"] for v in b.values()), []))   # <!-- box --> 뒤는 제외
        self.assertEqual(xf.theme_boxes(CLOSED_PAGE)["7"]["times"], [])

    def test_list_themes(self):
        with mock.patch.object(xf, "get", fake_get({"2026-12-14": PAGE})):
            self.assertEqual(xf.list_themes("3", "2026-12-14"), {"7": "공포 & 테마", "8": "닫힌 테마"})

    def test_read_make(self):
        with mock.patch.object(xf, "get", fake_get({})):
            prices, pmax, persons = xf.read_make("FAKECRYPT1==")
        self.assertEqual(prices["price3"], "156000")
        self.assertEqual((pmax, persons), ("5", ["2", "3", "5"]))

    def test_captcha_url(self):
        calls = []
        days = {"2026-12-15": PAGE}
        with mock.patch.object(xf, "get", fake_get(days, calls)):
            self.assertEqual(xf.captcha_url("3", TODAY), xf.BASE + xf.MAKE + "FAKECRYPT1==")
            self.assertEqual(len(calls), 2)
            calls.clear()
            self.assertIsNone(xf.captcha_url("3", dt.date(2026, 12, 1)))
            self.assertEqual(len(calls), 7)

    def test_parse_success(self):
        self.assertEqual(xf.parse(OK_RESP), OK_URL)
        self.assertIsNone(xf.parse(OTHER))

    def test_constants(self):
        self.assertEqual(xf.LIMITED_MS, list(range(-1000, -200, 100)))
        self.assertEqual(xf.FORCED_MS, [-200, -100, 0])
        self.assertEqual((xf.STAGGER_MS, xf.SESSIONS, xf.MAX_INFLIGHT, xf.TIMEOUT), (33, 3, 2, 60))

    def test_fire_plan(self):
        T = dt.datetime(2026, 12, 20, 13, 0, 0)
        plan = xf.fire_plan(T)
        ms = lambda a: int((a - T).total_seconds() * 1000)
        self.assertEqual(len(plan), 33)
        self.assertEqual(sum(f for _, _, f in plan), 9)
        self.assertTrue(all(a <= T for a, _, _ in plan))
        self.assertEqual(min(ms(a) for a, i, _ in plan if i == 2), -1066)
        self.assertEqual([(ms(a), i, f) for a, i, f in plan[-3:]], [(-66, 2, True), (-33, 1, True), (0, 0, True)])

    def test_parse_open_at(self):
        now = dt.datetime(2026, 12, 10, 12, 30, 0)
        self.assertEqual(xf.parse_open_at("2026-12-10 12:30:30", now), dt.datetime(2026, 12, 10, 12, 30, 29))
        with self.assertRaises(xf.Abort):
            xf.parse_open_at("오늘", now)
        with self.assertRaises(xf.Abort):
            xf.parse_open_at("2026-12-10 12:28:59", now)   # fire_at(12:28:58) 보다 62초 경과
        xf.parse_open_at("2026-12-10 12:29:30", now)       # fire_at 보다 31초 경과는 통과

    def test_make_form(self):
        f = xf.make_form(JOB, "12345")
        self.assertEqual(set(f), {"person", "name", "mobile1", "mobile2", "mobile3", "coupon", "coupon_exe",
                                  "input_captcha", "agree_all", "agree_a", "agree_b", "agree_c", "zizum_num",
                                  "theme_num", "rev_days", "time_index", "time", "person_max", "theme_price",
                                  "dc_price", "price", "act", "layout_folder", *PRICES})
        self.assertEqual((f["mobile1"], f["mobile2"], f["mobile3"]), ("010", "0000", "0000"))
        self.assertEqual((f["coupon_exe"], f["dc_price"], f["act"], f["input_captcha"]), ("N", 0, "make", "12345"))
        self.assertEqual((f["theme_price"], f["price"], f["rev_days"], f["time_index"]), (156000, 156000, "2026-12-20", "1"))


class Lookup(Base):
    def run_lookup(self, days, day, theme="7"):
        calls = []
        with mock.patch.object(xf, "get", fake_get(days, calls)):
            return xf.lookup("3", theme, day, TODAY), calls

    def dates(self, calls):
        return [dt.date.fromisoformat(re.search(r"rev_days=([\d-]+)", c).group(1)) for c in calls if "rev.main" in c]

    def test_open_day(self):
        r, calls = self.run_lookup({"2026-12-18": PAGE}, "2026-12-18")
        self.assertEqual((r["src"], r["price_src"]), ("2026-12-18", "2026-12-18"))
        self.assertEqual(r["times"], ["10:00", "11:30", "13:00", "14:00"])
        self.assertEqual((r["prices"]["price3"], r["person_max"], r["persons"]), ("156000", "5", ["2", "3", "5"]))
        self.assertEqual(self.dates(calls), [dt.date(2026, 12, 18)])

    def test_closed_day_uses_nearest_open_before(self):
        r, calls = self.run_lookup({"2026-12-25": CLOSED_PAGE, "2026-12-20": PAGE}, "2026-12-25")
        self.assertEqual(r["src"], "2026-12-20")
        # 가져온 날짜는 오늘 이후 + 예약일 이전(그리고 오늘+6일 이내)
        self.assertTrue(all(TODAY <= d <= dt.date(2026, 12, 20) for d in self.dates(calls)))

    def test_price_from_earlier_day(self):
        no_crypt = main_page("7", "공포", [("10:00", None), ("11:30", None)])
        r, calls = self.run_lookup({"2026-12-20": no_crypt, "2026-12-19": PAGE}, "2026-12-20")
        self.assertEqual((r["src"], r["price_src"]), ("2026-12-20", "2026-12-19"))
        self.assertEqual(r["times"], ["10:00", "11:30"])
        self.assertIsNotNone(r["prices"])

    def test_same_weekday_then_weekend_class(self):
        for today, target, days, want in [
                (dt.date(2026, 12, 14), "2026-12-21", ["2026-12-19", "2026-12-14"], "2026-12-14"),   # 같은 요일(월) 우선
                (dt.date(2026, 12, 15), "2026-12-21", ["2026-12-19", "2026-12-18"], "2026-12-18")]:   # 같은 평일 우선
            calls = []
            with mock.patch.object(xf, "get", fake_get({d: PAGE for d in days}, calls)):
                r = xf.lookup("3", "7", target, today)
            self.assertEqual(r["src"], want)
            self.assertTrue(all(today <= d <= today + dt.timedelta(days=6) for d in self.dates(calls)))

    def test_no_vacancy(self):
        no_crypt = main_page("7", "공포", [("10:00", None)])
        days = {f"2026-12-{d}": no_crypt for d in range(14, 21)}
        r, _ = self.run_lookup(days, "2026-12-20")
        self.assertIsNone(r["prices"])
        self.assertEqual((r["persons"], r["person_max"], r["price_src"]), (["2", "3", "4", "5", "6"], "6", None))

    def test_nothing_aborts(self):
        with self.assertRaises(xf.Abort):
            self.run_lookup({}, "2026-12-20")
        with self.assertRaises(xf.Abort):   # 이 테마가 없는 지점
            self.run_lookup({"2026-12-20": PAGE}, "2026-12-20", theme="99")

    def test_past_day_fetches_nothing(self):
        calls = []
        with mock.patch.object(xf, "get", fake_get({"2026-12-10": PAGE}, calls)), self.assertRaises(xf.Abort):
            xf.lookup("3", "7", "2026-12-10", TODAY)
        self.assertEqual(calls, [])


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
        with mock.patch.object(xf.urllib.request, "urlopen", urlopen):
            res = xf.fire(sessions, fire_at, 0.0)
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
        self.assertEqual(len(sends), len(sent))
        self.assertEqual(len(skips), sum(s["skipped"] for s in sessions))
        self.assertTrue(any(m.startswith("  응답 대기 중: S") for m in self.logs))

    def test_fire_unanswered_warns(self):
        def hang(ck, sent, T):
            time.sleep(7)   # 늦은 응답 대기(5초)보다 길게
            return OTHER
        with mock.patch.object(xf, "TIMEOUT", 0):   # 늦은 응답 대기를 5초로 줄인다
            res, _, sent, _ = self.run_fire(hang)
        self.assertTrue(any(m.startswith(f"  끝까지 응답 없음 {len(sent)}개") for m in self.logs))
        self.assertTrue(any("응답을 못 받았거나 실패한 요청" in m and "예약확인 및 취소" in m for m in self.logs))
        self.assertEqual(res, "결과: 성공 응답 없음")

    def test_fire_first_success_only(self):
        def ok(ck, sent, T):
            time.sleep(0.15)
            return OK_RESP
        res, sessions, _, _ = self.run_fire(ok)
        calls = [(s["k"], c) for s in sessions for c in s["d"].execute_script.call_args_list if "location.href" in c.args[0]]
        self.assertEqual(len(calls), 1)   # 첫 성공 세션의 크롬에만
        self.assertEqual(calls[0][1].args[1], OK_URL)
        self.assertTrue(any("추가 성공 링크는 열지 않음" in m for m in self.logs))
        self.assertTrue(res.startswith("결과: 성공 —") and "10분 안에" in res)

    def test_fire_duplicate_warns(self):
        def ok(ck, sent, T):
            time.sleep(0.15)
            return OK_RESP
        self.run_fire(ok)
        self.assertTrue(any("성공 응답이" in m and "예약이 2건 생겼을 수 있습니다" in m for m in self.logs))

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

    def run_open(self, answers, cookies=None, cancel=None, url="http://x/rev.make"):
        cookies = cookies or [[{"name": "PHPSESSID", "value": f"secret{i}"}] for i in range(3)]
        ds = self.drivers(cookies)
        asked, it = [], iter(answers)

        def ask(k):
            asked.append(k)
            return next(it)
        with mock.patch.object(xf, "open_browser", side_effect=ds) as ob, mock.patch.object(xf, "mark_session"), \
                mock.patch.object(xf, "save_captcha", return_value="src"), \
                mock.patch.object(xf, "captcha_url", return_value=url):
            sessions = xf.open_sessions(JOB, ask, cancel)
        return sessions, ds, asked, ob

    def test_open_sessions(self):
        sessions, ds, asked, _ = self.run_open(["12345", "12345", "56789", "90123"])
        self.assertEqual([s["code"] for s in sessions], ["12345", "56789", "90123"])
        self.assertEqual(asked, [1, 2, 2, 3])
        self.assertEqual(sessions[0]["headers"]["User-Agent"], "UA-X")
        self.assertEqual(sessions[0]["headers"]["Referer"], xf.BASE + xf.MAIN.format("3", "2026-12-20"))
        self.assertTrue(sessions[0]["keep"].startswith("/layout/res/home.php?go=rev.main&s_zizum=3&"))
        self.assertTrue(any("같은 코드 12345" in m for m in self.logs))
        body = sessions[0]["body"].decode()
        self.assertIn("mobile1=010", body)
        self.assertIn("input_captcha=12345", body)
        for secret in ("secret", "홍길동", "010-0000-0000", "http://x/rev.make", "mobile"):
            self.assertFalse(any(secret in m for m in self.logs), secret)

    def test_captcha_url_fallback_is_main(self):
        _, _, _, ob = self.run_open(["12345", "23456", "34567"], url=None)
        self.assertEqual(len(ob.call_args_list), 3)
        self.assertTrue(all("go=rev.main" in c.args[1] for c in ob.call_args_list))
        _, _, _, ob = self.run_open(["12345", "23456", "34567"])
        self.assertTrue(all(c.args[1] == "http://x/rev.make" for c in ob.call_args_list))

    def test_read_captcha_rejects_4_digits(self):
        d = mock.Mock()
        answers = iter(["1234", "12345"])
        with mock.patch.object(xf, "save_captcha", return_value="src"):
            self.assertEqual(xf.read_captcha(d, "", lambda _p: next(answers)), "12345")
        self.assertTrue(any("5자리" in m for m in self.logs))

    def test_new_image_clicks(self):
        d = mock.Mock()
        answers = iter(["", "12345"])
        with mock.patch.object(xf, "save_captcha", return_value="src"):
            xf.read_captcha(d, "", lambda _p: next(answers))
        self.assertTrue(any("captcha_img').click()" in c.args[0] for c in d.execute_script.call_args_list))

    def test_open_sessions_aborts(self):
        same = [[{"name": "PHPSESSID", "value": "x"}]] * 3
        with self.assertRaises(xf.Abort):
            self.run_open(["11111", "22222", "33333"], cookies=same)
        with self.assertRaises(xf.Abort):
            self.run_open(["11111"], cookies=[[{"name": "a", "value": "b"}]] * 3)

    def test_open_browser_injects(self):
        for has_img in (False, True):
            d = mock.Mock()
            d.execute_script.side_effect = lambda js, *a: 1920 if "availWidth" in js else has_img
            with mock.patch("selenium.webdriver.Chrome", return_value=d):
                self.assertIs(xf.open_browser(0, "http://x/"), d)
            d.get.assert_called_once_with("http://x/")
            self.assertEqual(any(c.args[0] == xf.INJECT_JS for c in d.execute_script.call_args_list), not has_img)

    def test_cancel_before_browser(self):
        c = threading.Event(); c.set()
        with mock.patch.object(xf, "open_browser") as ob, mock.patch.object(xf, "captcha_url") as cu, \
                self.assertRaises(xf.Abort):
            xf.open_sessions(JOB, lambda k: "12345", c)
        ob.assert_not_called()
        cu.assert_not_called()

    def test_wait_open_cancel(self):
        c = threading.Event(); c.set()
        with mock.patch.object(xf, "server_offset", return_value=(0, 0)), \
                mock.patch.object(xf.urllib.request, "urlopen") as uo, self.assertRaises(xf.Abort):
            xf.wait_open(dt.datetime.now() + dt.timedelta(seconds=100), mk_sessions(), cancel=c)
        uo.assert_not_called()


class AppLogic(unittest.TestCase):
    LOOK = {"times": ["10:00", "11:30", "13:00"], "src": "2026-12-20", "prices": PRICES, "person_max": "5",
            "persons": ["1", "2", "3", "4", "5"], "price_src": "2026-12-20",
            "zizum": "3", "theme_num": "7", "day": "2026-12-20"}
    ARGS = dict(zizum="3", theme_num="7", day="2026-12-20", look=LOOK, time_="11:30", person="3", amount="",
                name="홍길동", mobile="010-0000-0000", at_s="2026-12-14 13:00:00", now=dt.datetime(2026, 12, 14, 12, 0, 0))

    def test_check_start(self):
        j = app.check_start(**self.ARGS)
        self.assertEqual(j, {"zizum": "3", "theme_num": "7", "day": "2026-12-20", "time": "11:30", "time_index": "1",
                             "person": "3", "person_max": "5", "prices": PRICES, "amount": 156000,
                             "name": "홍길동", "mobile": "010-0000-0000", "fire_at": dt.datetime(2026, 12, 14, 12, 59, 59)})
        self.assertEqual(app.check_start(**{**self.ARGS, "person": "1"})["amount"], 104000)   # 1명은 2인 금액
        self.assertEqual(app.check_start(**{**self.ARGS, "amount": "99000"})["amount"], 99000)

    def test_check_start_errors(self):
        nolook = {**self.LOOK, "prices": None}
        bad = [dict(zizum=""), dict(theme_num=""), dict(day="내일"), dict(look=None), dict(day="2026-12-19"),
               dict(zizum="1"), dict(time_=""), dict(time_="12:00"), dict(person="9"), dict(person=""),
               dict(name=" "), dict(mobile="01012345678"), dict(at_s="내일"), dict(at_s="2026-12-14 11:00:00"),
               dict(amount="오만원"), dict(amount="0"), dict(look=nolook)]
        for b in bad:
            with self.subTest(b=b), self.assertRaises(ValueError):
                app.check_start(**{**self.ARGS, **b})

    def test_check_start_amount_unread(self):
        nolook = {**self.LOOK, "prices": None}
        j = app.check_start(**{**self.ARGS, "look": nolook, "person": "2", "amount": "58000"})
        self.assertEqual((j["amount"], j["prices"]["price2"], j["prices"]["price3"]), (58000, "58000", "87000"))

    def test_result_message(self):
        ok = app.result_message("결과: 성공 — S1 크롬에 결제 페이지가 열렸습니다")
        self.assertIn(app.PAY_GUIDE, ok)
        self.assertIn("예약확인 및 취소", ok)
        self.assertNotIn(app.PAY_GUIDE, app.result_message("결과: 성공 응답 없음"))
        self.assertNotIn(app.PAY_GUIDE, app.result_message("결과: 캡챠 오류로 전부 중단"))

    def test_profile(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "PROFILE_FILE", pathlib.Path(d) / "p.json"):
            self.assertIsNone(app.load_profile())
            app.save_profile(True, "홍길동", "010-0000-0000")
            self.assertEqual(app.load_profile(), {"name": "홍길동", "mobile": "010-0000-0000"})
            app.save_profile(False, "", "")
            self.assertFalse(app.PROFILE_FILE.exists())


if __name__ == "__main__":
    unittest.main()
