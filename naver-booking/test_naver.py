"""네트워크 없는 단위 테스트(가짜 크롬·가짜 서버). 실행: python -m unittest -v test_naver"""
import datetime as dt
import json
import math
import os
import pathlib
import socket
import tempfile
import threading
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

import app
import naver_fire as nf
import preset
from naver_queries import QUERIES

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = json.loads((HERE / "fixture_build_input.json").read_text(encoding="utf-8"))
REAL_NPAY = nf.npay_state   # 시험에서는 가짜로 바꿔 끼우므로 원래 함수를 따로 잡아 둔다
WIN_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, obj=None):
    with open(path, "w", encoding="utf-8") as f:
        if obj is not None:
            json.dump(obj, f)


def slot(t, booked=0, stock=1):
    return {"unitStartTime": "2026-12-24 %s:00" % t, "unitStartDateTime": "2026-12-24T%s:00+09:00" % t,
            "slotId": "S" + t.replace(":", ""), "unitBookingCount": booked, "unitStock": stock, "name": "",
            "prices": [{"__typename": "Price", "price": 1000, "priceId": "1"}]}


class Base(unittest.TestCase):
    def setUp(self):
        self.logs = []
        mock.patch.object(nf, "log", self.logs.append).start()
        mock.patch.object(nf, "keep_awake").start()
        mock.patch.object(nf, "NOW_DELAY", 900).start()   # '지금 바로' 시도의 준비 시간을 줄여 시험을 빠르게
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.share = tmp.name
        mock.patch.object(nf, "SHARE", tmp.name).start()   # 창끼리 나누는 파일을 홈 폴더가 아니라 임시 폴더에
        self.npay = mock.patch.object(nf, "npay_state", return_value="가입됨").start()   # 실제 네이버페이 탭을 열지 않는다
        mock.patch.object(nf, "_NPAY_OK", set()).start()   # 앞의 시험이 확인해 둔 계정을 이어 쓰지 않는다
        s = socket.socket()   # 창 번호 확인이 실제로 떠 있는 프로그램과 섞이지 않게 빈 포트 대역을 쓴다
        s.bind(("127.0.0.1", 0))
        mock.patch.object(nf, "CLAIM_PORT", s.getsockname()[1]).start()
        s.close()
        self.addCleanup(mock.patch.stopall)


class QueriesTest(Base):
    def test_same_as_node_tool(self):
        """원본(naver-booking-requester)의 쿼리 파일과 글자 하나까지 같아야 한다."""
        src = HERE.parent / "naver-booking-requester"
        if not src.is_dir():
            self.skipTest("원본 폴더 없음")
        for op, f in (("hourlySchedule", "hourly.json"), ("account", "q-account.json"),
                      ("bookingRequestSupply", "q-bookingRequestSupply.json"), ("submitBooking", "q-submitBooking.json")):
            self.assertEqual(QUERIES[op], json.loads((src / f).read_text(encoding="utf-8"))["query"], op)

    def test_expression(self):
        e = nf.gql_expr("account", {}, nf.default_headers(WIN_UA))
        self.assertTrue(e.startswith("(t=>fetch('/graphql?opName=account',{method:'POST',credentials:'include',headers:{"))
        self.assertTrue(e.endswith("ms:performance.now()-t})))(performance.now())"))   # 탭 안에서 잰 응답 시간을 같이 받는다
        self.assertIn('"x-booking-client-os": "windows"', e)
        self.assertIn("query account", json.loads(e[e.index("body:") + 5:e.index("}).then")]))   # 본문은 JS 문자열 한 덩어리
        self.assertEqual(nf.client_os("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"), "macos")


class BuildInputTest(Base):
    def test_same_as_js(self):
        """원본 JS 조립 함수의 결과(make_fixture.mjs 로 만든 기준 파일)와 값·키 순서까지 같아야 한다."""
        for c in FIXTURE:
            got = nf.build_input(c["business"], c["bizItem"], c["slot"], c["account"], c["supply"], c["ua"], c["href"],
                                 c["answers"])
            self.assertEqual(got, c["expected"], c["name"])
            self.assertEqual(list(got), list(c["expected"]), c["name"])
            self.assertEqual(json.dumps(got, ensure_ascii=False), json.dumps(c["expected"], ensure_ascii=False), c["name"])

    def test_user_agent(self):
        """화면의 UA 분석기가 내놓는 값(2026-12-18 맥·윈도우 크롬에서 확인)."""
        self.assertEqual(nf.user_agent_json(WIN_UA), {"raw": WIN_UA, "os": "Windows", "os_version": "10", "device": "none"})
        mac = FIXTURE[0]["ua"]
        self.assertEqual(nf.user_agent_json(mac),
                         {"raw": mac, "os": "Mac OS", "os_version": "10.15.7", "device": "Macintosh"})

    def test_answers(self):
        c = FIXTURE[2]
        args = (c["business"], c["bizItem"], c["slot"], c["account"], c["supply"], c["ua"], c["href"])
        with self.assertRaisesRegex(nf.Abort, "필수 문항의 답이 없습니다: 참여인원을 골라 주세요 \\(가능: 2인, 3인\\)"):
            nf.build_input(*args, {})
        with self.assertRaisesRegex(nf.Abort, "없는 선택지: 9인"):
            nf.build_input(*args, {"참여인원": "9인"})
        got = nf.build_input(*args, {"참여인원": "2인", "요청": "없음"})["customFormInputJson"]
        self.assertEqual([f.get("value") for f in got], ["동의", "2인", "없음"])   # 선택지 하나뿐인 문항은 자동


class ParseTest(Base):
    OK = dict(url="https://booking.naver.com/booking/12/bizes/843881/items/6627331?startDate=2026-12-25", day="2026-12-25",
              time_="09:40 (0/1)", open_at="2026-12-19 00:00:00", first="0.4", side="전", every="0.15", fallback="안 함",
              answers="", dry=False, now=dt.datetime(2026, 12, 18, 10, 0, tzinfo=nf.KST))

    def test_url(self):
        self.assertEqual(nf.parse_url("https://m.booking.naver.com/booking/12/bizes/1/items/22"), ("1", "22"))
        for bad in ("", "https://naver.com", "https://booking.naver.com/booking/13/bizes/1/items/2"):
            with self.assertRaises(ValueError):
                nf.parse_url(bad)

    def test_open_ms_is_kst(self):
        """PC 시간대와 상관없이 한국 시각으로 읽는다."""
        self.assertEqual(nf.open_ms("2026-12-19 00:00:00"),
                         int(dt.datetime(2026, 12, 18, 15, 0, tzinfo=dt.timezone.utc).timestamp() * 1000))
        self.assertIsNone(nf.open_ms("  "))
        with self.assertRaises(ValueError):
            nf.open_ms("내일 자정")

    def test_check_start(self):
        a = app.check_start(**self.OK)
        self.assertEqual((a.biz, a.item, a.day, a.time, a.send_ms, a.gap_ms, a.fallback, a.answers, a.dry),
                         ("843881", "6627331", "2026-12-25", "09:40", -400, 150, "", {}, False))
        self.assertEqual(a.open_ms, nf.open_ms("2026-12-19 00:00:00"))
        a = app.check_start(**{**self.OK, "open_at": "", "fallback": app.FALLBACK[1], "answers": "참여인원=2인, 경로 = 지인",
                               "first": " 0.02 ", "side": "후"})
        self.assertEqual((a.open_ms, a.fallback, a.answers, a.send_ms), (None, "any", {"참여인원": "2인", "경로": "지인"}, 20))
        self.assertEqual(app.check_start(**{**self.OK, "fallback": "20:55, 17:45"}).fallback, "20:55,17:45")
        for bad, msg in (({"url": "x"}, "상품 주소"), ({"day": "12/25"}, "날짜"), ({"day": "2026-12-17"}, "지난 날짜"),
                         ({"time_": "9시"}, "회차"), ({"first": "빨리"}, "첫 요청 시점"), ({"first": "-0.4"}, "첫 요청 시점"),
                         ({"first": "1.6"}, "1.5초 전"), ({"first": "400"}, "단위는 초"), ({"side": "뒤"}, "전인지 후인지"),
                         ({"first": "5.1", "side": "후"}, "5초 후"), ({"first": "nan"}, "첫 요청 시점"),
                         ({"every": "0.01"}, "간격"), ({"every": "150"}, "간격"), ({"every": "빨리"}, "간격"),
                         ({"fallback": "저녁"}, "대체 회차"), ({"answers": "2인"}, "문항 답"),
                         ({"open_at": "자정"}, "오픈 시각")):
            with self.assertRaisesRegex(ValueError, msg):
                app.check_start(**{**self.OK, **bad})

    def test_seconds_in_words(self):
        """초로 받은 값을 ms 로, ms 를 다시 말로."""
        for first, side, ms, text in (("0.4", "전", -400, "오픈 0.4초 전"), ("1.5", "전", -1500, "오픈 1.5초 전"),
                                      ("0", "전", 0, "오픈 정각"), ("0", "후", 0, "오픈 정각"),
                                      ("0.05", "후", 50, "오픈 0.05초 후"), ("5", "후", 5000, "오픈 5초 후")):
            a = app.check_start(**{**self.OK, "first": first, "side": side})
            self.assertEqual((a.send_ms, nf.send_text(a.send_ms)), (ms, text))
        self.assertEqual([nf.secs(x) for x in (150, 50, 2000, 1234)], ["0.15", "0.05", "2", "1.234"])
        self.assertEqual(app.check_start(**{**self.OK, "every": "0.3"}).gap_ms, 300)
        self.assertEqual(app.FALLBACK, [nf.fallback_text(""), nf.fallback_text("any")])
        self.assertEqual(nf.fallback_text("20:55,17:45"), "20:55,17:45")

    def test_next_midnight(self):
        self.assertEqual(app.next_midnight(dt.datetime(2026, 12, 31, 23, 59, tzinfo=nf.KST)), "2027-01-01 00:00:00")


class CalibTest(Base):
    """첫 요청 시점 계산. 원본 calib.mjs 의 시험과 같은 표본·같은 답."""

    @staticmethod
    def S(win, vals, code="BizItem is not opened."):
        return [{"win": win, "ms": v, "code": code} for v in vals]

    def test_same_answers_as_original(self):
        S = self.S
        both = S("창 1", [301, 328, 340, 353]) + S("창 2", [319, 357, 350, 340])
        apart = S("창 1", [300, 320, 330, 340]) + S("창 2", [440, 470, 450, 480])
        real = S("창 1", [314, 360, 302, 323]) + S("창 2", [362, 322, 298, 431])   # 2026-12-20 00:00 실측
        for name, samples, me, one_way, adjust, basis, want in (
                ("두 창이 비슷하면 합쳐서 쓴다", both, "창 1", 35, -20, "median", -325),
                ("같은 표본, 창 2는 20ms 늦게", both, "창 2", 35, 20, "median", -285),
                ("창 2가 뚜렷이 느리면 창 2 것만", apart, "창 2", 35, 20, "median", -405),
                ("그때 창 1도 자기 것만", apart, "창 1", 35, -20, "median", -310),
                ("한 창만 걸었을 때", S("창 1", [292, 335, 371]), "창 1", 35, -20, "median", -320),
                ("표본 2건이면 조정 안 함", S("창 1", [300, 320]), "창 1", 35, -20, "median", None),
                ("표본 없음", [], "창 1", 35, -20, "median", None),
                ("너무 느리면 오픈 0.5초 전으로 제한", S("창 1", [700, 720, 740]), "창 1", 35, -20, "median", -500),
                ("너무 빠르면 오픈 0.15초 전으로 제한", S("창 1", [120, 130, 140]), "창 1", 35, 20, "median", -150),
                ("거절 종류가 섞이면 많은 쪽만", S("창 1", [300, 320, 340, 330]) + S("창 1", [600], "RT37"), "창 1", 35, 0,
                 "median", -290),
                ("내 표본 2건이 다른 창과 뚜렷이 다르면 조정 안 함", S("창 1", [300, 320]) + S("창 2", [440, 470, 450, 480]),
                 "창 1", 35, -20, "median", None),
                ("내 표본 2건이 다른 창과 비슷하면 합쳐서", S("창 1", [330, 350]) + S("창 2", [320, 340, 345, 360]), "창 1", 35,
                 -20, "median", -328),
                ("가장 빠른 값 기준: 실측 표본, 창 1 +20", real, "창 1", 40, 20, "min", -238),
                ("가장 빠른 값 기준: 실측 표본, 창 2 +60", real, "창 2", 40, 60, "min", -198),
                ("가장 빠른 값 기준: 두 창이 뚜렷이 다르면 이 창의 가장 빠른 값", apart, "창 2", 35, 60, "min", -345),
                ("가장 빠른 값 기준: 유난히 빠른 표본이 있으면 제한", S("창 1", [150, 320, 330, 340]), "창 1", 35, 60, "min", -150),
                ("가장 빠른 값 기준: 표본 2건이면 조정 안 함", S("창 1", [300, 320]), "창 1", 35, 20, "min", None)):
            off, lines = nf.calibrate(samples, me, one_way, adjust, basis)
            self.assertEqual(off, want, "%s\n%s" % (name, "\n".join(lines)))

    def test_same_send_time_as_original_on_real_numbers(self):
        """2026-12-20 00:00 실측값을 넣으면 원본(맥 스크립트)이 그날 계산했을 시점과 같아야 한다.
        원본은 편도를 40ms 로 쟀고, 이 프로그램은 같은 PC 에서 8ms 로 잰다 → 서버 쪽 32ms 를 더해 같은 값이 된다."""
        r = nf.Run(SimpleNamespace(item="1", day="2026-12-26", time="14:25", dry=False))
        r.ck.one_way = 8
        self.assertEqual(r.back(), 40)
        real = self.S("창 1", [314, 360, 302, 323]) + self.S("창 2", [362, 322, 298, 431])
        self.assertEqual([nf.calibrate(real, "창 %d" % (i + 1), r.back(), adj)[0] for i, adj in enumerate((20, 60))], [-238, -198])

    def test_default_is_fastest_and_words(self):
        real = self.S("창 1", [314, 360, 302, 323]) + self.S("창 2", [362, 322, 298, 431])
        off, lines = nf.calibrate(real, "창 1", 40, 20)
        self.assertEqual(off, -238)
        self.assertEqual(lines, [
            "응답 시간 측정값(ms): 이 창 314, 360, 302, 323 (가운데 319ms) / 다른 창 362, 322, 298, 431 (가운데 342ms)",
            "측정 결과: 모든 창의 측정값 8건 중 가장 빠른 응답 298ms − 돌아오는 시간 40ms → 기준 오픈 0.258초 전",
            "자동 조정: 기준에서 0.02초 늦게 → 첫 요청을 오픈 0.238초 전 에 보냅니다"])
        off, lines = nf.calibrate(self.S("창 1", [150, 320, 330]), "창 1", 35, 60)
        self.assertIn("(오픈 0.055초 전 는 허용 범위 오픈 0.5초 전 ~ 오픈 0.15초 전 밖이라 제한)", lines[-1])
        self.assertEqual(nf.median([340, 345]), 343)   # 원본(JS)처럼 .5 는 올린다


class NpayTest(Base):
    def test_reads_final_address_only(self):
        """네이버페이 홈을 새 탭으로 열어 마지막 주소만 보고 닫는다."""
        tab = mock.Mock()
        mock.patch.object(nf, "_http", return_value={"id": "N", "webSocketDebuggerUrl": "ws://x"}).start()
        mock.patch.object(nf, "Tab", return_value=tab).start()
        for url, want in (("https://pay.naver.com/pc/history", "가입됨"), ("https://new-m.pay.naver.com/member/join", "미가입"),
                          ("https://pay.naver.com/agreement/agree", "미가입"), ("https://nid.naver.com/nidlogin.login", "로그아웃"),
                          ("https://www.naver.com/", "확인불가"), (None, "확인불가")):
            tab.evaluate.return_value = url
            self.assertEqual(REAL_NPAY(9345, wait=0), want, url)
        self.assertEqual(nf._http.call_args.args, (9345, "/json/new?https://pay.naver.com/", "PUT"))
        self.assertEqual(tab.send.call_args.args[0], "Page.close")
        self.assertEqual(tab.send.call_count, 6)
        mock.patch.object(nf, "_http", side_effect=OSError("꺼짐")).start()
        self.assertEqual(REAL_NPAY(9345, wait=0), "확인불가")


class ClockTest(Base):
    def test_sync(self):
        """서버가 PC 보다 250ms 빠르고 왕복 60ms 일 때, 초 단위 Date 헤더만으로 차이를 오차 범위 안에서 맞춘다."""
        fake = {"t": 1_800_000_000_123.0}
        mock.patch.object(nf, "now_ms", lambda: fake["t"]).start()
        mock.patch.object(nf.time, "sleep", lambda s: fake.__setitem__("t", fake["t"] + s * 1000)).start()

        class Session:
            def head(self, url, **kw):
                fake["t"] += 30
                srv = fake["t"] + 250
                fake["t"] += 30
                d = dt.datetime.fromtimestamp(math.floor(srv / 1000), dt.timezone.utc)
                return SimpleNamespace(headers={"Date": d.strftime("%a, %d %b %Y %H:%M:%S GMT")})
        mock.patch.object(nf.requests, "Session", Session).start()
        ck = nf.Clock()
        self.assertTrue(ck.sync(4000))
        self.assertLessEqual(abs(ck.offset - 250), ck.err + 1)
        self.assertLess(ck.err, 80)
        self.assertEqual(ck.one_way, 30)

    def test_sync_failure_keeps_old(self):
        mock.patch.object(nf.requests, "Session", lambda: SimpleNamespace(head=mock.Mock(side_effect=OSError))).start()
        ck = nf.Clock()
        ck.offset = 77
        self.assertFalse(ck.sync(60))
        self.assertEqual(ck.offset, 77)

    def test_rebase(self):
        self.assertFalse(nf.rebase())
        with mock.patch.object(nf.time, "time", lambda: (nf.now_ms() + 7_200_000) / 1000):   # 2시간 잠들었다 깸
            self.assertTrue(nf.rebase())
        self.assertAlmostEqual(nf.now_ms(), time.time() * 1000 + 7_200_000, delta=50)
        self.assertTrue(nf.rebase())   # 되돌린다
        self.assertAlmostEqual(nf.now_ms(), time.time() * 1000, delta=50)


class TabTest(Base):
    def test_evaluate(self):
        """응답을 번호로 짝지어 돌려주고, 탭 안 오류·끊김은 CdpError 로 알린다."""
        inbox, sent = [], []
        ready = threading.Semaphore(0)

        class Ws:
            def settimeout(self, _):
                pass

            def send(self, s):
                m = json.loads(s)
                sent.append(m)
                expr = m["params"].get("expression")
                if expr == "boom":
                    ex = {"text": "Uncaught", "exception": {"description": "Error: x"}}
                    inbox.append({"id": m["id"], "result": {"exceptionDetails": ex}})
                elif expr == "drop":
                    inbox.append(None)
                else:
                    inbox.append({"method": "Network.requestWillBeSent", "params": {}})   # 사이에 낀 이벤트
                    inbox.append({"id": m["id"], "result": {"result": {"value": {"echo": expr}}}})
                ready.release()

            def recv(self):
                while not inbox:
                    ready.acquire()
                m = inbox.pop(0)
                if m is None:
                    raise OSError("closed")
                return json.dumps(m)

            def close(self):
                pass
        with mock.patch.object(nf.websocket, "create_connection", return_value=Ws()) as cc:
            tab = nf.Tab(9345, {"id": "T1", "webSocketDebuggerUrl": "ws://x"})
        self.assertTrue(cc.call_args.kwargs["suppress_origin"])   # 크롬은 Origin 이 붙은 연결을 거절한다
        self.assertEqual(tab.evaluate("1+1"), {"echo": "1+1"})
        self.assertEqual(sent[0]["method"], "Runtime.evaluate")
        self.assertTrue(sent[0]["params"]["awaitPromise"])
        with self.assertRaisesRegex(nf.CdpError, "Error: x"):
            tab.evaluate("boom")
        with self.assertRaisesRegex(nf.CdpError, "끊겼습니다"):
            tab.evaluate("drop")
        self.assertFalse(tab.alive)
        with self.assertRaisesRegex(nf.CdpError, "끊겼습니다"):   # 끊긴 뒤에는 기다리지 않고 바로 알린다
            tab.evaluate("1")
        seen = []
        tab.evaluate_async("1", lambda v, err: seen.append(err))
        self.assertIn("끊겼습니다", seen[0])


class Server:
    """가짜 예약 서버. 한 계정의 예약 요청을 심사하면(거절 포함) 3초 동안 다음 요청을 Duplicated 로 돌려보낸다."""

    def __init__(self, ck, open_at, slots, taken=(), delay=0, hidden=False):
        self.ck, self.open_at, self.slots, self.taken = ck, open_at, slots, set(taken)
        self.delay, self.hidden = delay, hidden   # delay: 예약 요청의 응답이 늦게 오는 시간(초), hidden: 오픈 전에는 재고 0/0
        self.judged_at, self.judged, self.dup, self.received, self.lock = -math.inf, [], 0, [], threading.Lock()

    def hourly(self, cb):
        def answer():
            opened = self.ck.srv() >= self.open_at
            hs = [dict(s, unitBookingCount=1 if s["slotId"] in self.taken and opened else 0,
                       unitStock=0 if self.hidden and not opened else s["unitStock"]) for s in self.slots]
            cb({"status": 200, "text": "", "json": {"data": {"schedule": {"bizItemSchedule": {"hourly": hs}}}}})
        threading.Timer(0.03, answer).start()

    def submit(self, body, cb):
        def answer():
            now = self.ck.srv()
            with self.lock:
                self.received.append(body["slotId"])
                if now - self.judged_at < 3000:
                    self.dup += 1
                    code = "Duplicated"
                else:
                    self.judged_at = now
                    code = ("BizItem is not opened." if now < self.open_at
                            else "RT47" if body["slotId"] in self.taken else None)
                    self.judged.append((round(now - self.open_at), body["slotId"], code))
                    if code is None:
                        self.taken.add(body["slotId"])
            j = ({"data": {"submitBooking": {"bookingId": "B-" + body["slotId"]}}} if code is None
                 else {"errors": [{"message": code, "extensions": {"code": code}}]})
            threading.Timer(self.delay, lambda: cb({"status": 200, "text": json.dumps(j), "json": j})).start()
        threading.Timer(0.02, answer).start()


class StreamTest(Base):
    SLOTS = [slot("16:10"), slot("17:45"), slot("19:20"), slot("20:55"), slot("22:30")]

    def stream(self, send_ms, fallback="", taken=(), gap=50, skip=0, flag_after=None, run=None, **server):
        run = run or {}
        a = SimpleNamespace(biz="1", item="2", day="2026-12-24", time="19:20", open_ms=None, send_ms=send_ms, gap_ms=gap,
                            fallback=fallback, answers={}, dry=False, port=0)
        a.__dict__.update(run)
        r = nf.Run(a, clock=nf.Clock())
        if os.path.exists(r.flag_file):   # 앞의 시험 실행이 남긴 '잡았음' 표시 (실제 흐름에서는 시작할 때 지운다)
            os.remove(r.flag_file)
        r.skip = skip
        r.open_at = r.ck.srv() + 500
        srv = Server(r.ck, r.open_at, self.SLOTS, taken, **server)
        if flag_after is not None:   # 다른 창이 그때쯤 잡았다고 친다
            threading.Timer(flag_after, lambda: write(r.flag_file)).start()
        r.send_hourly, r.send_submit = srv.hourly, srv.submit
        r.build = lambda s: {"slotId": s["slotId"]}
        r.input, r.sending = r.build(self.SLOTS[2]), True
        r.until(r.open_at + send_ms)
        t0 = r.ck.srv()
        return r, srv, r.shoot_stream("시험"), r.ck.srv() - t0

    def test_on_time(self):
        """오픈 뒤에 닿은 첫 발이 바로 잡는다."""
        r, srv, won, took = self.stream(30)
        self.assertEqual((won["t"], won["data"]["bookingId"]), ("19:20", "B-S1920"))
        self.assertEqual([(s, c) for _, s, c in srv.judged], [("S1920", None)])
        self.assertLess(took, 1000)

    def test_early_shot_locks_then_retries_at_release(self):
        """오픈 전에 닿으면 거절되고 3초 락. 계속 보내고 있으므로 락이 풀리는 순간 다시 심사받아 잡는다."""
        r, srv, won, took = self.stream(-200)
        self.assertEqual(won["t"], "19:20")
        self.assertEqual([c for _, _, c in srv.judged], ["BizItem is not opened.", None])
        self.assertGreater(srv.dup, 20)   # 락 동안 보낸 것은 전부 Duplicated (락을 늘리지 않는다)
        self.assertLess(srv.judged[1][0] - srv.judged[0][0], 3200)   # 락이 풀리고 0.2초 안에 다시 심사
        self.assertIn("✗ 시험 19:20 예약 요청 #1 거절", "\n".join(self.logs))

    def test_fallback_any_takes_nearest_free(self):
        """목표 회차를 남이 잡았으면(RT47) 락이 풀리는 순간 남은 회차 중 목표와 가장 가까운 것을 잡는다(같으면 늦은 쪽)."""
        r, srv, won, took = self.stream(30, fallback="any", taken=("S1920", "S2055"))
        self.assertEqual(won["t"], "17:45")
        self.assertEqual([(s, c) for _, s, c in srv.judged], [("S1920", "RT47"), ("S1745", None)])
        self.assertIn("보낼 회차 전환: 19:20 → 17:45", "\n".join(self.logs))
        r, srv, won, took = self.stream(30, fallback="any", taken=("S1920",))
        self.assertEqual(won["t"], "20:55")   # 17:45 와 거리가 같으면 늦은 쪽

    def test_slow_success_does_not_fire_fallback(self):
        """내 첫 발이 이미 잡았는데 응답이 늦는 경우: 조회에는 목표 회차가 '꽉 참'으로 보이지만, 그게 내 예약일 수 있으므로
        응답이 올 때까지 대체 회차를 보내지 않는다(보내면 예약이 2건 생길 수 있다)."""
        r, srv, won, took = self.stream(30, fallback="any", delay=1.0)
        self.assertEqual(won["t"], "19:20")
        self.assertEqual(set(srv.received), {"S1920"})
        self.assertNotIn("보낼 회차 전환", "\n".join(self.logs))

    def test_fallback_still_switches_during_lock(self):
        """이른 첫 요청로 락이 걸린 사이 남이 목표 회차를 잡았으면, 락이 풀리는 순간 바로 대체 회차를 심사받게 한다(목표를 한 번 더 보내 3초를 버리지 않는다)."""
        r, srv, won, took = self.stream(-200, fallback="any", taken=("S1920",))
        self.assertEqual(won["t"], "20:55")
        self.assertEqual([(s, c) for _, s, c in srv.judged], [("S1920", "BizItem is not opened."), ("S2055", None)])

    def test_stock_hidden_before_open(self):
        """오픈 전에는 재고가 0/0 으로 보이는 업체: 첫 발 뒤 잠시 멈췄다가 재고가 보이면 다시 보내고, 락이 풀리는 순간 잡는다."""
        r, srv, won, took = self.stream(-200, hidden=True)
        self.assertEqual(won["t"], "19:20")
        self.assertEqual([c for _, _, c in srv.judged], ["BizItem is not opened.", None])

    def test_fallback_list_order(self):
        r, srv, won, took = self.stream(30, fallback="22:30,16:10", taken=("S1920",))
        self.assertEqual(won["t"], "22:30")

    def test_skip_takes_later_candidate(self):
        """앞 번호 창이 같은 상품을 걸어 뒀으면 대체 회차를 그 수만큼 뒤의 것으로 고른다(창끼리 같은 회차를 두고 다투지 않게)."""
        r, srv, won, took = self.stream(30, fallback="any", taken=("S1920",), skip=1)
        self.assertEqual(won["t"], "17:45")   # 가까운 순: 20:55, 17:45, 22:30, 16:10 → 두 번째
        r, srv, won, took = self.stream(30, fallback="any", taken=("S1920", "S2055", "S1745", "S2230"), skip=3)
        self.assertEqual(won["t"], "16:10")   # 남은 것이 하나뿐이면 그것

    def test_stops_when_another_window_won(self):
        """다른 창이 먼저 잡았다는 표시가 생기면 멈춘다. 내가 잡으면 표시를 남긴다."""
        r, srv, won, took = self.stream(-200, flag_after=1.0)   # 이른 첫 요청으로 3초 잠긴 사이 다른 창이 잡음
        self.assertIsNone(won)
        self.assertTrue(r.taken)
        self.assertEqual(r.why, "다른 창이 먼저 예약을 잡았습니다")
        self.assertEqual([c for _, _, c in srv.judged], ["BizItem is not opened."])
        self.assertLess(took, 2000)
        r, srv, won, took = self.stream(30)
        self.assertEqual(json.loads(read(r.flag_file)),
                         {"win": "창 1", "time": "19:20", "bookingId": "B-S1920", "open": None})
        self.assertFalse(r.flag_taken())   # 내가 남긴 표시는 '다른 창이 잡았다'로 세지 않는다

    def test_no_fallback_stops(self):
        r, srv, won, took = self.stream(30, taken=("S1920",))
        self.assertIsNone(won)
        self.assertIn("목표 회차가 마감", r.why)
        self.assertEqual(len(srv.judged), 1)
        self.assertLess(took, 1500)

    def test_all_taken_stops(self):
        r, srv, won, took = self.stream(30, fallback="any", taken=[s["slotId"] for s in self.SLOTS])
        self.assertIsNone(won)
        self.assertEqual(r.why, "남은 회차가 없습니다")


class RunTest(Base):
    """준비 → 대기 → 조회 → 예약 요청 → 결과까지 전체 흐름 (가짜 탭)."""

    def run_flow(self, dry, **kw):
        return self.make(dry, **kw).run()

    def make(self, dry, acc=None, hs=None, eval_async=None, accs=None, setting=None, item_extra=None, **over):
        c = FIXTURE[0]
        self.tab = mock.Mock()
        self.tab.headers = nf.default_headers(c["ua"])
        self.tab.evaluate_async.side_effect = eval_async
        self.tab.evaluate.return_value = "booking.naver.com"
        self.chrome = mock.patch.object(nf, "ensure_chrome", return_value=False).start()   # 실제 크롬을 띄우지 않는다
        mock.patch.object(nf, "main_tab", return_value=self.tab).start()
        item = {**c["bizItem"], **(item_extra or {})}
        if setting is not None:
            item["bookableSettingJson"] = setting
        st = {"business": c["business"], "bizItem": item, "ua": c["ua"]}
        mock.patch.object(nf, "load_state", return_value=st).start()
        self.account = mock.patch.object(nf, "account", return_value=c["account"] if acc is None else acc).start()
        if accs:   # 부를 때마다 차례로, 다 쓰면 마지막 것
            self.account.side_effect = lambda *a, **k: accs.pop(0) if len(accs) > 1 else accs[0]
        mock.patch.object(nf, "supply", return_value=c["supply"]).start()
        hs = [c["slot"]] if hs is None else hs
        mock.patch.object(nf, "hourly", return_value=hs).start()
        mock.patch.object(nf.Clock, "sync", return_value=True).start()
        a = SimpleNamespace(**{**dict(biz="100001", item="2000001", day="2026-12-24", time="19:20", open_ms=None, send_ms=-400,
                                      gap_ms=100, fallback="", answers={}, dry=dry, port=0), **over})
        self.events = []
        r = nf.Run(a, on_event=self.events.append)
        r.send_hourly = lambda cb: threading.Timer(0.02, lambda: cb(
            {"status": 200, "text": "", "json": {"data": {"schedule": {"bizItemSchedule": {"hourly": hs}}}}})).start()
        self.r = r
        return r

    # ---- 첫 요청 시점 자동 조정
    def auto_env(self):
        """시험을 빠르게: 오픈 8.5초 전에 시작해 5.2~2.8초 전에 잰다. 가짜 응답은 늘 330ms, 가짜 잠금은 0.3초."""
        for k, v in (("PREP", 6500), ("PREP_AUTO", 6500), ("CHECK_EVERY", 10 ** 9), ("REFRESH_MIN", 800), ("LEAD", 3500),
                     ("PROBE_MIN", 1), ("DRY_LOCK", 300), ("DRY_JIT", 0)):
            mock.patch.object(nf, k, v).start()
        return dict(open_ms=round(nf.now_ms() + 8500), auto=True, adjust_ms=20, probe_at=[5.2, 4.4, 3.6, 2.8], win=0)

    def test_auto_measures_then_first_request_passes(self):
        """오픈 전에 응답 시간을 네 번 재고(가짜 서버: 330ms), 가장 빨랐던 값 기준에서 0.02초 늦게 보낸다 → 첫 요청이 통과한다."""
        ok, msg = self.run_flow(dry=True, **self.auto_env())
        text = "\n".join(self.logs)
        self.assertTrue(ok)
        self.assertIn("첫 요청 자동(오픈 5.2·4.4·3.6·2.8초 전에 응답 시간을 재서 정함, 기준에서 0.02초 늦게. 재지 못하면 오픈 0.4초 전)", text)
        self.assertEqual(text.count("330ms — 판매 시작 전 거절(BizItem is not opened.)"), 4)
        self.assertIn("응답 시간 측정값(ms): 이 창 330, 330, 330, 330 (가운데 330ms) / 다른 창 없음", text)
        # 돌아오는 시간 = 편도 30ms(시험 기본값) + 서버 쪽 32ms
        self.assertIn("이 창의 측정값 4건 중 가장 빠른 응답 330ms − 돌아오는 시간 62ms → 기준 오픈 0.268초 전", text)
        self.assertIn("자동 조정: 기준에서 0.02초 늦게 → 첫 요청을 오픈 0.248초 전 에 보냅니다", text)
        self.assertIn("첫 요청 예정: 오픈 0.248초 전", text)
        self.assertRegex(text, r"✔ .* 예약 성공 \(예약 요청 #1,")
        self.assertNotIn("예약 요청 #1 거절", text)
        rows = [json.loads(x) for x in read(self.r.probe_file).splitlines()]
        self.assertEqual([(q["win"], q["ms"], q["code"]) for q in rows], [("창 1", 330, "BizItem is not opened.")] * 4)

    def test_two_windows_share_measurements(self):
        """창 두 개(계정 두 개): 잰 값을 합쳐 쓰고, 창마다 다른 때에 첫 요청을 보낸다."""
        env = self.auto_env()
        r1 = self.make(dry=True, **env)
        r2 = self.make(dry=True, **{**env, "adjust_ms": 60, "probe_at": [5.4, 4.6, 3.8, 3.0], "win": 1})
        out = {}
        ts = [threading.Thread(target=lambda r=r, k=k: out.__setitem__(k, r.run())) for k, r in ((1, r1), (2, r2))]
        for t in ts:
            t.start()
        for t in ts:
            t.join(30)
        text = "\n".join(self.logs)
        self.assertEqual((out[1][0], out[2][0]), (True, True))
        self.assertEqual(text.count("이 창 330, 330, 330, 330 (가운데 330ms) / 다른 창 330, 330, 330, 330 (가운데 330ms)"), 2)
        self.assertEqual(text.count("모든 창의 측정값 8건 중 가장 빠른 응답 330ms"), 2)
        self.assertIn("첫 요청을 오픈 0.248초 전 에 보냅니다", text)   # 창 1: 기준에서 0.02초 늦게
        self.assertIn("첫 요청을 오픈 0.208초 전 에 보냅니다", text)   # 창 2: 기준에서 0.06초 늦게
        self.assertIn("창 1 계정:", text)
        self.assertIn("창 2 계정:", text)

    def test_too_few_measurements_uses_typed_time(self):
        """측정값이 3건 미만이면 자동으로 정하지 않고 적어 둔 시점으로 보낸다."""
        ok, msg = self.run_flow(dry=True, **{**self.auto_env(), "probe_at": [2.6, 0.5]})   # 0.5초 전은 너무 늦어 빼 버린다
        text = "\n".join(self.logs)
        self.assertEqual(text.count("판매 시작 전 거절"), 1)
        self.assertIn("측정값이 1건뿐이라 첫 요청 시점을 자동으로 정하지 못했습니다.", text)
        self.assertIn("정해 둔 시점(오픈 0.4초 전)에 보냅니다.", text)
        self.assertIn("첫 요청 예정: 오픈 0.4초 전", text)

    def test_does_not_measure_when_item_is_on_sale(self):
        """상품이 '판매 전' 상태가 아니면 재지 않는다(재려고 보낸 요청이 실제 예약이 되므로). 지금 바로 시도할 때도 재지 않는다."""
        j = {"data": {"submitBooking": {"bookingId": "777"}}}
        sent = []

        def fake_eval(expr, cb):
            sent.append(expr)
            threading.Timer(0.02, lambda: cb({"status": 200, "text": json.dumps(j)}, None)).start()
        with mock.patch.object(nf, "_tab", mock.Mock(id="PAY")):
            ok, msg = self.run_flow(dry=False, eval_async=fake_eval, setting={"isOpened": True}, **self.auto_env())
        nf._front = None
        text = "\n".join(self.logs)
        self.assertTrue(ok)
        self.assertIn("응답 시간을 재지 않습니다: 상품이 '판매 전' 상태가 아닙니다", text)
        self.assertIn("첫 요청 예정: 오픈 0.4초 전", text)
        self.assertEqual(len(sent), 1)   # 예약 요청은 첫 요청 하나뿐
        self.logs.clear()
        del sent[:]
        with mock.patch.object(nf, "_tab", mock.Mock(id="PAY")):   # 판매 전인지 알 수 없을 때(표시가 없음)도 재지 않는다
            ok, msg = self.run_flow(dry=False, eval_async=fake_eval, setting={"isUseOpen": True}, **self.auto_env())
        nf._front = None
        self.assertIn("응답 시간을 재지 않습니다", "\n".join(self.logs))
        self.assertEqual(len(sent), 1)
        self.logs.clear()
        self.assertTrue(self.run_flow(dry=True, **{**self.auto_env(), "open_ms": None})[0])
        text = "\n".join(self.logs)
        self.assertIn("(지금 바로 시도라 자동 조정 없음)", text)
        self.assertNotIn("응답 시간 재기", text)

    def test_measuring_request_that_passes_is_a_booking(self):
        """상품이 예정보다 일찍 열려 재려고 보낸 요청이 통과하면 그대로 예약 성공으로 처리한다: 결제 화면을 띄우고, 다른 창이 멈추게 표시를 남긴다."""
        pay = "https://orders.pay.naver.com/order/bridge/easybooking/y"
        j = {"data": {"submitBooking": {"bookingId": "555", "provider": "NAVER_PAY", "url": {"pc": pay}}}}
        sent = []

        def fake_eval(expr, cb):
            sent.append(expr)
            threading.Timer(0.05, lambda: cb({"status": 200, "text": json.dumps(j), "ms": 123.4}, None)).start()
        with mock.patch.object(nf, "_tab", mock.Mock(id="PAY")):
            ok, msg = self.run_flow(dry=False, eval_async=fake_eval, setting={"isOpened": False}, **self.auto_env())
        nf._front = None
        text = "\n".join(self.logs)
        self.assertTrue(ok)
        self.assertIn("예약번호 555", msg)
        self.assertIn("응답 시간을 재려고 보낸 요청이 통과함", text)
        self.assertIn("응답 123ms", text)   # 탭 안에서 잰 값
        self.assertEqual(len(sent), 1)       # 그 뒤로는 아무것도 보내지 않는다
        self.assertEqual(self.events, [])
        flag = json.loads(read(self.r.flag_file))
        self.assertEqual((flag["win"], flag["time"], flag["bookingId"], flag["open"]), ("창 1", "19:20", "555", self.r.a.open_ms))
        self.assertEqual([c.args for c in self.tab.send.call_args_list],
                         [("Page.navigate", {"url": pay}), ("Page.bringToFront",)])

    def probe_server(self, reply):
        """실제 모드에서 크롬으로 나가는 예약 요청을 받아 주는 가짜. reply(몇 번째 요청) → (응답까지 초, 예약번호 또는 거절 코드)"""
        sent = []

        def fake_eval(expr, cb):
            sent.append(expr)
            delay, what = reply(len(sent))
            j = ({"data": {"submitBooking": {"bookingId": what[1:], "url": {"pc": "https://pay/" + what[1:]}}}}
                 if what.startswith("#") else {"errors": [{"message": what, "extensions": {"code": what}}]})
            threading.Timer(delay, lambda: cb({"status": 200, "text": json.dumps(j), "ms": delay * 1000}, None)).start()
        return sent, fake_eval

    def test_late_answer_to_measuring_request_is_still_my_booking(self):
        """재려고 보낸 요청이 통과했는데 그 응답이 첫 요청 뒤에야 온 경우: '다른 창이 잡았다'가 아니라 내 예약 성공으로 처리하고
        결제 화면을 띄운다. 더 보내지 않는다."""
        # 네 번째로 잰 요청(오픈 2.8초 전)이 실제로는 예약이 됐고, 그 응답은 3.2초 뒤(오픈 0.4초 후)에 온다
        sent, fake_eval = self.probe_server(lambda n: (0.05, "BizItem is not opened.") if n <= 3 else
                                            (3.2, "#555") if n == 4 else (0.03, "Duplicated"))
        with mock.patch.object(nf, "_tab", mock.Mock(id="PAY")):
            ok, msg = self.run_flow(dry=False, eval_async=fake_eval, setting={"isOpened": False}, gap_ms=50, fallback="any",
                                    **self.auto_env())
        nf._front = None
        text = "\n".join(self.logs)
        self.assertTrue(ok)
        self.assertIn("예약번호 555", msg)
        self.assertNotIn("다른 창", msg)
        self.assertFalse(self.r.taken)
        self.assertIn("응답 시간을 재려고 보낸 요청이 통과함", text)
        self.assertIn("측정값 3건 중", text)   # 답이 안 온 것을 빼고 정했다
        self.assertEqual(self.events, ["send"])
        self.assertLess(len(sent), 4 + 25)   # 응답을 받은 뒤로는 보내지 않는다 (0.05초 간격으로 0.8초쯤)
        self.assertEqual(self.tab.send.call_args_list[0].args, ("Page.navigate", {"url": "https://pay/555"}))

    def test_stop_while_measuring_still_checks_the_answer(self):
        """재려고 보낸 요청의 응답을 기다리는 중에 [중단]해도, 그 요청이 예약이 됐으면 결제 화면을 띄운다."""
        sent, fake_eval = self.probe_server(lambda n: (1.0, "#777"))
        env = self.auto_env()
        r = self.make(dry=False, eval_async=fake_eval, setting={"isOpened": False}, **env)
        threading.Timer(3.6, r.cancel.set).start()   # 첫 측정(오픈 5.2초 전 = 3.3초 뒤)을 보낸 직후
        with mock.patch.object(nf, "_tab", mock.Mock(id="PAY")):
            ok, msg = r.run()
        nf._front = None
        self.assertTrue(ok)
        self.assertIn("예약번호 777", msg)
        self.assertIn("멈추려던 참에, 응답 시간을 재려고 보낸 요청이 예약을 잡은 것을 확인했습니다", "\n".join(self.logs))
        self.assertEqual(len(sent), 1)
        self.logs.clear()   # 응답이 거절이면 그대로 중단
        sent, fake_eval = self.probe_server(lambda n: (1.0, "BizItem is not opened."))
        r = self.make(dry=False, eval_async=fake_eval, setting={"isOpened": False}, **self.auto_env())
        threading.Timer(3.6, r.cancel.set).start()
        with self.assertRaisesRegex(nf.Abort, "중단했습니다"):
            r.run()
        self.assertEqual(r.probes_out, 0)

    def test_measuring_is_skipped_when_it_got_too_late(self):
        """회차 조회를 기다리다 늦어졌으면 그 회는 재지 않는다(늦게 재면 오픈 때까지 계정이 잠길 수 있다)."""
        env = self.auto_env()
        mock.patch.object(nf, "PROBE_LATE", 400).start()
        r = self.make(dry=True, **env)
        quick, calls = r.send_hourly, []

        def slow_first(cb):   # 첫 조회만 0.9초 걸린다
            calls.append(1)
            threading.Timer(0.9 if len(calls) == 1 else 0, lambda: quick(cb)).start()
        r.send_hourly = slow_first
        self.assertTrue(r.run()[0])
        text = "\n".join(self.logs)
        self.assertIn("응답 시간 재기(오픈 5.2초 전) 건너뜀: 너무 늦었습니다", text)
        self.assertEqual(text.count("판매 시작 전 거절"), 3)
        self.assertIn("측정값 3건 중", text)

    def test_start_keeps_flag_of_another_window_for_same_open(self):
        """늦게 시작한(또는 다시 시작한) 창이 같은 오픈에서 다른 창이 남긴 '잡았음' 표시를 지우지 않는다: 요청을 보내지 않고 멈춘다.
        지난 오픈의 표시나 이 창이 남긴 표시는 지우고 진행한다."""
        env = self.auto_env()
        r = self.make(dry=True, **env)
        mine = {"win": "창 2", "time": "19:20", "bookingId": "9", "open": env["open_ms"]}
        write(r.flag_file, mine)
        t0 = time.time()
        ok, msg = r.run()
        self.assertTrue(ok)
        self.assertIn("다른 창이 먼저 예약을 잡아 이 창은 멈췄습니다", msg)
        self.assertIn("창 2 이 이미 이 오픈에서 예약을 잡았습니다 (19:20 회차). 이 창은 시작하지 않습니다.", "\n".join(self.logs))
        self.assertLess(time.time() - t0, 2)
        self.assertEqual(json.loads(read(r.flag_file)), mine)   # 그대로 둔다
        self.assertEqual(self.events, [])
        for stale in ({**mine, "open": env["open_ms"] - 86400000}, {**mine, "win": "창 1"}, None):   # 지난 오픈 / 내 표시 / 빈 파일
            r = self.make(dry=True, **{**env, "auto": False, "open_ms": None if stale is None or stale["win"] == "창 2"
                                       else round(nf.now_ms() + 2500)})
            if stale is not None and stale["win"] == "창 1":
                stale = {**stale, "open": r.a.open_ms}
            write(r.flag_file, stale)
            ok, msg = r.run()
            self.assertIn("연습 끝: 가짜 응답으로 19:20 회차까지", msg)

    def test_other_window_won_before_first_request(self):
        """첫 요청을 보내기 전에 다른 창이 잡았으면(재려고 보낸 요청이 통과한 경우) 이 창은 보내지 않는다."""
        env = self.auto_env()
        r = self.make(dry=True, **env)
        threading.Timer(4.5, lambda: write(r.flag_file)).start()   # 오픈 4초 전쯤
        ok, msg = r.run()
        text = "\n".join(self.logs)
        self.assertTrue(ok)
        self.assertIn("다른 창이 먼저 예약을 잡아 이 창은 멈췄습니다", msg)
        self.assertIn("다른 창이 이미 예약을 잡아", text)
        self.assertNotIn("예약 요청 #1", text)
        self.assertEqual(self.events, [])

    # ---- 시작할 때 계정 확인
    def test_id_limit_blocks(self):
        """업체가 아이디마다 예약 횟수를 정해 둔 상품: 이미 다 쓴 아이디는 시작되지 않는다."""
        full = {"totalBookedCount": 1, "bookingCountSettingJson": {"maxPersonBookingCount": 1}}
        with self.assertRaisesRegex(nf.Abort, r"더 예약할 수 없습니다 \(이미 1번 예약, 아이디당 1번까지\)"):
            self.run_flow(dry=True, item_extra=full)
        r = self.make(dry=True)
        self.tab.evaluate.return_value = True   # 수량은 못 읽었지만 상품 화면에 안내 문구가 떠 있다
        with self.assertRaisesRegex(nf.Abort, "더 예약할 수 없습니다. 업체가"):
            r.run()
        self.assertIn(nf.LIMIT_TEXT, self.tab.evaluate.call_args.args[0])
        ok, msg = self.run_flow(dry=True, item_extra={**full, "totalBookedCount": 0})
        self.assertTrue(ok)
        self.assertIn("이 아이디의 이 상품 예약: 0/1 (아이디당 1번까지)", "\n".join(self.logs))

    def test_npay_not_joined_blocks(self):
        """네이버페이로 결제하는 상품인데 계정이 네이버페이에 가입돼 있지 않으면 시작되지 않는다."""
        def check(open_in=600000, **kw):   # 준비 단계의 계정 확인만
            r = self.make(dry=True, open_ms=None if open_in is None else round(nf.now_ms() + open_in), **kw)
            r.tab, r.st, r.acc = self.tab, nf.load_state(), nf.account()
            r.pause = lambda sec: None
            r.check_account()
        self.npay.return_value = "미가입"
        with self.assertRaisesRegex(nf.Abort, "네이버페이에 가입돼 있지 않아"):
            check()
        self.npay.return_value = "확인불가"   # 확인하지 못한 것은 막지 않고 알린다
        check()
        self.assertIn("네이버페이: 확인불가 — 확인하지 못했습니다. 이 계정으로 결제할 수 있는지 직접 확인하세요.", "\n".join(self.logs))
        self.npay.return_value = "가입됨"
        check()
        self.assertEqual(self.npay.call_count, 3)
        check()   # 한 번 가입을 확인한 계정은 다시 열어 보지 않는다
        self.assertEqual(self.npay.call_count, 3)
        self.assertIn("네이버페이: 가입됨 (앞서 확인함)", self.logs[-1])
        nf._NPAY_OK.clear()
        check(open_in=None)   # 지금 바로 시도·오픈 임박: 6초 걸리는 확인으로 첫 요청을 늦추지 않는다
        check(open_in=30000)
        self.assertEqual(self.npay.call_count, 3)
        self.assertIn("지금 바로 시도라 가입 확인은 건너뜁니다", self.logs[-2])
        self.assertIn("오픈이 1분도 남지 않아 가입 확인은 건너뜁니다", self.logs[-1])
        check(item_extra={"isNPayUsed": False})   # 네이버페이를 쓰지 않는 상품은 보지 않는다
        self.assertEqual(self.npay.call_count, 3)
        self.assertTrue(FIXTURE[0]["bizItem"]["isNPayUsed"])

    def test_same_account_in_two_windows(self):
        """다른 창이 같은 계정으로 걸어 뒀으면 시작되지 않는다. 다른 계정이면 대체 회차를 그 창과 겹치지 않게 고른다."""
        mock.patch.object(nf, "instance_alive", return_value=True).start()
        other = {"id": nf.id_hash(FIXTURE[0]["account"]), "item": "2000001", "day": "2026-12-24", "open": None, "dry": True,
                 "fallback": "any"}
        write(nf.run_file(0), other)
        with self.assertRaisesRegex(nf.Abort, "창 1 와 같은 네이버 계정"):
            self.run_flow(dry=True, win=1)
        self.assertFalse(os.path.exists(nf.run_file(1)))
        write(nf.run_file(0), {**other, "id": "someone-else"})
        seen = []
        r = self.make(dry=True, win=1, fallback="any")
        real = r.check_account
        r.check_account = lambda: (real(), seen.append(json.loads(read(nf.run_file(1)))))
        self.assertTrue(r.run()[0])
        self.assertEqual((seen[0]["item"], seen[0]["day"], seen[0]["id"], seen[0]["dry"], seen[0]["fallback"]),
                         ("2000001", "2026-12-24", other["id"], True, "any"))
        self.assertNotIn("tester01", json.dumps(seen[0]))   # 아이디 자체는 파일에 남기지 않는다
        self.assertEqual(r.skip, 1)
        self.assertIn("2번째 대체 회차부터 잡습니다", "\n".join(self.logs))
        self.assertFalse(os.path.exists(nf.run_file(1)))   # 끝나면 지운다
        for peer in ({"fallback": ""}, {"dry": False}, {"day": "2026-12-25"}):   # 대체 회차를 안 쓰는 창·실제 모드 창·다른 날짜는 세지 않는다
            write(nf.run_file(0), {**other, "id": "someone-else", **peer})
            r = self.make(dry=True, win=1, fallback="any")
            self.assertTrue(r.run()[0])
            self.assertEqual(r.skip, 0, peer)
        mock.patch.object(nf, "instance_alive", return_value=False).start()   # 꺼진 창이 남긴 파일은 무시한다
        write(nf.run_file(0), other)
        self.assertTrue(self.run_flow(dry=True, win=1)[0])

    def test_instance_alive_by_port(self):
        """창이 떠 있는지는 그 창이 쥐고 있는 번호 배정용 포트로 안다."""
        self.assertFalse(nf.instance_alive(1))
        s = socket.socket()
        s.bind(("127.0.0.1", nf.CLAIM_PORT + 1))
        try:
            self.assertTrue(nf.instance_alive(1))
            self.assertFalse(nf.instance_alive(2))
            write(nf.run_file(1), {"id": "x"})
            write(nf.run_file(2), {"id": "y"})   # 꺼진 창이 남긴 것
            self.assertEqual(nf.peers(0), [(1, {"id": "x"})])
            self.assertEqual(nf.peers(1), [])
        finally:
            s.close()
        self.assertFalse(nf.instance_alive(1))

    def test_dry_run_now(self):
        ok, msg = self.run_flow(dry=True)
        self.assertTrue(ok)
        self.assertIn("연습 끝", msg)
        self.assertIn("19:20", msg)
        self.assertEqual(self.events, ["send"])
        self.tab.evaluate_async.assert_not_called()   # 연습 모드은 예약 요청을 크롬으로 보내지 않는다
        self.assertEqual(self.r.input["slotId"], FIXTURE[0]["slot"]["slotId"])
        self.assertIn("신청서 미리 만들기 성공 (54개 항목)", "\n".join(self.logs))

    def test_dry_run_with_open_time(self):
        """오픈 시각이 있는 흐름: 대기 중 점검 → 직전 갱신 → 오픈 전 조회 → 이른 첫 요청은 '오픈 전' 거절(가짜) → 락이 풀리면 성공(가짜)."""
        for k, v in (("PREP", 4500), ("CHECK_EVERY", 300), ("NAP", 300), ("REFRESH_MIN", 800), ("LEAD", 3500)):
            mock.patch.object(nf, k, v).start()
        ok, msg = self.run_flow(dry=True, open_ms=round(nf.now_ms() + 6000))
        text = "\n".join(self.logs)
        self.assertTrue(ok)
        self.assertIn("직전 갱신 완료 (로그인 True", text)
        self.assertRegex(text, "예약 요청 #1 거절 .*BizItem is not opened")
        self.assertIn("예약 성공", text)
        self.assertGreaterEqual(self.account.call_count, 3)   # 준비 + 대기 중 점검 + 직전 갱신
        self.assertGreaterEqual(text.count("조회 #"), 3)
        self.assertEqual(self.events, ["send"])
        self.tab.evaluate_async.assert_not_called()

    def test_relogin_before_open(self):
        """직전 갱신 때 로그인이 풀려 있었으면 알리고, 오픈 직전에 다시 확인해 그사이 로그인했으면 본문을 새 토큰으로 만든다."""
        for k, v in (("PREP", 4500), ("CHECK_EVERY", 10 ** 9), ("REFRESH_MIN", 800), ("LEAD", 3500)):
            mock.patch.object(nf, k, v).start()
        c = FIXTURE[0]
        accs = [c["account"], {"isLoggedIn": False}, {**c["account"], "csrfToken": "NEW-TOKEN"}]   # 준비 / 직전 갱신 / 오픈 직전
        self.assertTrue(self.run_flow(dry=True, open_ms=round(nf.now_ms() + 6000), accs=accs)[0])
        self.assertEqual(self.events, ["logout", "login_ok", "send"])
        self.assertEqual(self.r.input["csrfToken"], "NEW-TOKEN")
        self.assertIn("직전 갱신 완료 (로그인 False", "\n".join(self.logs))

    def test_real_success_opens_pay_page(self):
        """성공하면 그 탭을 결제 화면으로 보내고 앞으로 가져온다. 결제는 사람이 한다."""
        pay = "https://orders.pay.naver.com/order/bridge/easybooking/x"
        j = {"data": {"submitBooking": {"bookingId": "777", "provider": "NAVER_PAY", "url": {"pc": pay, "mobile": "m"}}}}
        sent = []

        def fake_eval(expr, cb):
            sent.append(expr)
            threading.Timer(0.02, lambda: cb({"status": 200, "text": json.dumps(j)}, None)).start()
        with mock.patch.object(nf, "_tab", mock.Mock(id="PAY")) as mine:
            ok, msg = self.run_flow(dry=False, eval_async=fake_eval)
            self.assertIsNone(nf._tab)   # 결제 화면이 된 탭에서 손을 뗀다: 다음 조회가 덮어쓰지 않게
            self.assertEqual(nf._front, "PAY")
            mine.close.assert_called_once()
        nf._front = None
        self.assertTrue(ok)
        self.assertIn("예약번호 777", msg)
        self.assertIn("지금 직접 결제하세요", msg)
        self.assertEqual(len(sent), 1)   # 성공 응답 뒤에는 더 보내지 않는다
        self.assertIn("opName=submitBooking", sent[0])
        body = json.loads(json.loads(sent[0][sent[0].index("body:") + 5:sent[0].index("}).then")]))
        self.assertEqual(body["variables"]["input"], self.r.input)
        self.assertEqual(body["query"], QUERIES["submitBooking"])
        self.assertEqual([c.args for c in self.tab.send.call_args_list],
                         [("Page.navigate", {"url": pay}), ("Page.bringToFront",)])

    def test_not_logged_in_waits_then_cancels(self):
        """로그인이 안 돼 있으면 로그인 화면을 띄우고 기다린다. [중단]하면 멈춘다."""
        cancel = threading.Event()
        c = FIXTURE[0]
        tab = mock.Mock()
        tab.evaluate.return_value = "nid.naver.com"
        mock.patch.object(nf, "main_tab", return_value=tab).start()
        st = {"business": c["business"], "bizItem": c["bizItem"], "ua": c["ua"]}
        mock.patch.object(nf, "load_state", return_value=st).start()
        mock.patch.object(nf, "account", return_value={"isLoggedIn": False}).start()
        mock.patch.object(nf.Clock, "sync", return_value=True).start()
        a = SimpleNamespace(biz="100001", item="2000001", day="2026-12-24", time="19:20", open_ms=None, send_ms=-400,
                            gap_ms=100, fallback="", answers={}, dry=False, port=0)
        events = []
        threading.Timer(0.3, cancel.set).start()
        with self.assertRaisesRegex(nf.Abort, "중단했습니다"):
            nf.Run(a, cancel, events.append).run()
        self.assertEqual(events, ["login"])
        url = tab.send.call_args_list[0].args[1]["url"]
        self.assertEqual(url, nf.LOGIN_URL + "https%3A%2F%2Fbooking.naver.com%2Fbooking%2F12%2Fbizes%2F100001%2Fitems%2F2000001")

    def test_no_saved_contact(self):
        c = FIXTURE[0]
        mock.patch.object(nf, "main_tab", return_value=mock.Mock()).start()
        st = {"business": c["business"], "bizItem": c["bizItem"], "ua": c["ua"]}
        mock.patch.object(nf, "load_state", return_value=st).start()
        mock.patch.object(nf, "account", return_value=c["account"]).start()
        mock.patch.object(nf, "supply", return_value={"contact": None}).start()
        mock.patch.object(nf.Clock, "sync", return_value=True).start()
        a = SimpleNamespace(biz="1", item="2", day="2026-12-24", time="19:20", open_ms=None, send_ms=0, gap_ms=100,
                            fallback="", answers={}, dry=True, port=0)
        with self.assertRaisesRegex(nf.Abort, "저장된 예약자 연락처가 없어"):
            nf.Run(a).run()

    def test_missing_slot_fails(self):
        ok, msg = self.run_flow(dry=True, hs=[slot("17:45")])
        self.assertFalse(ok)
        self.assertIn("19:20 이 없습니다 (있는 회차: 17:45)", msg)


class AppTest(unittest.TestCase):
    """화면: 크롬·네트워크 없이 만들어지고, 보내는 시점을 초와 전·후로 받는다."""

    URL = "https://booking.naver.com/booking/12/bizes/1/items/2"
    PRESET = None

    def setUp(self):
        mock.patch.object(nf, "log", nf.log).start()   # App 이 바꿔 끼우는 것을 끝나고 되돌린다
        mock.patch.object(app, "PRESET", self.PRESET).start()   # 기본은 일반 프로그램(전용판 설정 없음)
        mock.patch.object(app, "load_profile", return_value=None).start()
        mock.patch.object(app, "WAIT_LOG", os.devnull).start()   # 실제 로그 파일에 쓰지 않게
        mock.patch.object(app.App, "_alert").start()
        self.chrome = mock.patch.object(nf, "ensure_chrome").start()
        self.run_ = mock.patch.object(nf, "run").start()
        self.save = mock.patch.object(app, "save_profile").start()
        self.warn = mock.patch.object(app.messagebox, "showwarning").start()
        self.addCleanup(mock.patch.stopall)
        self.r = tk.Tk()
        self.r.withdraw()
        self.addCleanup(self.r.destroy)
        self.d = app.App(self.r)
        self.r.update()

    def texts(self, w):
        out = []
        for c in w.winfo_children():
            try:
                out.append(str(c.cget("text")))
            except tk.TclError:
                pass
            out += self.texts(c)
        return out

    def fill(self, **over):
        d = self.d
        d.v_url.set(self.URL)
        d.v_day.set(str(dt.datetime.now(nf.KST).date() + dt.timedelta(days=7)))
        d.cb_tm.set("19:20 (0/1)")
        for k, v in over.items():
            getattr(d, k).set(v)

    def test_defaults_and_names(self):
        d = self.d
        self.assertEqual(self.r.title(), "네이버 예약 도우미")
        self.assertEqual((d.v_mode.get(), d.v_adj.get(), d.v_first.get(), d.v_side.get(), d.v_every.get(), d.cb_fb.get(),
                          d.v_dry.get()), ("자동", "0.02", "0.24", "전", "0.15", "안 함", False))
        self.assertRegex(d.v_open.get(), r"^\d{4}-\d\d-\d\d 00:00:00$")   # 기본 오픈 시각 = 다음 자정
        seen = self.texts(self.r)
        for name in ("이용방법", "첫 요청 시점", "자동", "직접", "자동일 때", "기준보다", "초 늦게", "직접 정할 때", "전", "후",
                     "다시 보내는 간격", "마감 시 대체 회차", "문항 답",
                     "연습 모드 (실제 예약 요청은 보내지 않음)", "크롬 열기 · 로그인 확인", "시작", "중단"):
            self.assertIn(name, seen)
        self.assertEqual([t for t in seen if "발사" in t or "드라이런" in t or "(ms)" in t or "음수" in t], [])
        self.chrome.assert_not_called()   # 만들 때 크롬·네트워크를 건드리지 않는다

    def test_confirm_says_it_in_words(self):
        d = self.d
        d.on_start()   # 상품 주소가 비어 있음
        self.assertIn("상품 주소", self.warn.call_args.args[1])
        self.fill(v_first="0.25")
        with mock.patch.object(app.messagebox, "askyesno", return_value=False) as ask:
            d.on_start()   # 확인 창에서 [아니오]
            self.assertIn("첫 요청: 자동 — 오픈 직전에 응답 시간을 재서 정함 (기준보다 0.02초 늦게. 재지 못하면 오픈 0.25초 전), "
                          "이후 0.15초마다 다시 보냄", ask.call_args.args[1])
            self.fill(v_mode="직접")
            d.on_start()
            self.assertIn("첫 요청: 오픈 0.25초 전, 이후 0.15초마다 다시 보냄", ask.call_args.args[1])
            self.assertIn("마감 시 대체 회차: 안 함", ask.call_args.args[1])
            self.assertIn("실제 예약이 만들어집니다", ask.call_args.args[1])
            self.fill(v_first="0.05", v_side="후")
            d.cb_fb.set(app.FALLBACK[1])
            d.on_start()
            self.assertIn("첫 요청: 오픈 0.05초 후,", ask.call_args.args[1])
            self.assertIn("마감 시 대체 회차: 가까운 시각 순으로 아무 회차", ask.call_args.args[1])
        self.fill(v_first="-0.4")   # 음수는 받지 않는다: 전·후는 옆에서 고른다
        d.on_start()
        self.assertIn("전인지 후인지는 옆에서 고르세요", self.warn.call_args.args[1])
        self.run_.assert_not_called()
        self.save.assert_not_called()
        self.chrome.assert_not_called()
        self.assertFalse(d.running)

    def test_start_passes_ms_and_saves_as_typed(self):
        """[시작]: 초로 적은 값이 ms 로 넘어가고, 화면에 적은 그대로 저장된다. 연습 모드는 확인 창 없이 시작한다."""
        d = self.d
        self.fill(v_first="0.05", v_side="후", v_every="0.2", v_dry=True, v_mode="직접")
        self.run_.return_value = (True, "연습 끝")
        with mock.patch.object(app.messagebox, "askyesno") as ask, mock.patch.object(app.messagebox, "showinfo") as info:
            d.on_start()
            self.assertTrue(d.running)
            end = time.time() + 5
            while d.busy and time.time() < end:
                self.r.update()
                time.sleep(0.02)
        ask.assert_not_called()
        a = self.run_.call_args.args[0]
        self.assertEqual((a.biz, a.item, a.time, a.send_ms, a.gap_ms, a.dry), ("1", "2", "19:20", 50, 200, True))
        self.assertEqual((a.auto, a.adjust_ms, a.probe_at, a.win), (False, 0, [], 0))
        saved = self.save.call_args.args[0]
        self.assertEqual((saved["wins"], saved["every"], saved["mode"]),
                         ({"0": {"first": "0.05", "side": "후", "adj": "0.02"}}, "0.2", "직접"))
        self.assertNotIn("open", saved)
        self.assertNotIn("first", saved)
        self.assertEqual(info.call_args.args[1], "연습 끝")
        self.assertFalse(d.running)

    def test_profile_restored(self):
        p = {"url": self.URL, "every": "0.2", "mode": "직접",
             "wins": {"0": {"first": "0.1", "side": "후", "adj": "0.03"}, "1": {"first": "0.3", "side": "전", "adj": "0.07"}}}
        with mock.patch.object(app, "load_profile", return_value=p):
            d = app.App(tk.Toplevel(self.r))
            d2 = app.App(tk.Toplevel(self.r), 1)   # 창마다 따로 둔 값은 그 창 것만 읽는다
            d3 = app.App(tk.Toplevel(self.r), 2)   # 저장한 적 없는 창은 그 창 번호의 기본값
            self.assertEqual(d2.to_save(d2.values())["wins"]["0"], p["wins"]["0"])   # 저장할 때 다른 창의 값은 그대로 둔다
        self.assertEqual((d.v_url.get(), d.v_first.get(), d.v_side.get(), d.v_every.get(), d.v_mode.get(), d.v_adj.get()),
                         (self.URL, "0.1", "후", "0.2", "직접", "0.03"))
        self.assertEqual((d2.v_url.get(), d2.v_first.get(), d2.v_side.get(), d2.v_adj.get()), (self.URL, "0.3", "전", "0.07"))
        self.assertEqual((d3.v_first.get(), d3.v_side.get(), d3.v_adj.get(), d3.v_mode.get()), ("0.22", "전", "0.04", "직접"))
        old = {"send": "-400", "gap": "150", "side": "뒤", "first": "0.4", "mode": "빨리"}
        with mock.patch.object(app, "load_profile", return_value=old):
            d = app.App(tk.Toplevel(self.r))   # 예전 판의 저장값(창 구분 없는 첫 요청 시점)·모르는 값은 버리고 기본값
        self.assertEqual((d.v_first.get(), d.v_side.get(), d.v_every.get(), d.v_mode.get()), ("0.24", "전", "0.15", "자동"))

    def test_auto_settings(self):
        """자동: 창 번호마다 기본값이 다르고(다른 때에 보내고, 같은 순간에 재지 않게), 재는 때가 실행 설정으로 넘어간다."""
        ok = dict(url=self.URL, day="2026-12-27", time_="14:25", open_at="2026-12-21 00:00:00", first="0.24", side="전",
                  every="0.15", fallback="", answers="", dry=False, now=dt.datetime(2026, 12, 20, tzinfo=nf.KST))
        a = app.check_start(**ok, mode="자동", adj="0.02", win=0)
        self.assertEqual((a.auto, a.adjust_ms, a.probe_at, a.send_ms, a.win), (True, 20, [40.5, 30.5, 20.5, 10.5], -240, 0))
        a = app.check_start(**ok, mode="자동", adj="0.06", win=1)
        self.assertEqual((a.adjust_ms, a.probe_at, a.win), (60, [44.5, 34.5, 24.5, 14.5], 1))
        self.assertEqual(app.check_start(**ok, mode="자동", adj="0", win=2).probe_at, [42.5, 32.5, 22.5, 12.5])
        self.assertEqual(app.first_text(a), "자동 — 오픈 직전에 응답 시간을 재서 정함 (기준보다 0.06초 늦게. 재지 못하면 오픈 0.24초 전)")
        a = app.check_start(**ok)   # 직접
        self.assertEqual((a.auto, a.adjust_ms, a.probe_at, app.first_text(a)), (False, 0, [], "오픈 0.24초 전"))
        for bad, msg in (({"adj": "-0.02"}, "기준보다 늦출 시간"), ({"adj": "빨리"}, "기준보다 늦출 시간"),
                         ({"adj": "0.5"}, "0 ~ 0.3초"), ({"adj": "20"}, "단위는 초"), ({"mode": "알아서"}, "자동으로 정할지")):
            with self.assertRaisesRegex(ValueError, msg):
                app.check_start(**{**ok, "mode": "자동", "adj": "0.02", **bad})
        self.assertEqual((len(app.WIN_ADJ), len(app.WIN_FIRST), len(app.WIN_SHIFT)), (nf.MAX_WIN,) * 3)
        for adj, first in zip(app.WIN_ADJ, app.WIN_FIRST):   # 못 쟀을 때의 시점 = 오픈 0.26초 전에서 그 창의 여유만큼 늦게
            self.assertAlmostEqual(float(first), 0.26 - float(adj))
        self.assertEqual(len({x + s for s in app.WIN_SHIFT for x in app.PROBE_BASE}), 20)   # 창끼리 재는 때가 겹치지 않는다

    def test_help(self):
        w = self.d.show_help()
        text = w.txt.get("1.0", "end")
        for s in ("결제는 프로그램이 하지 않습니다", "첫 요청 시점", "0.4 + 전 = 오픈 0.4초 전에 보냄", "전·후 어느 쪽이든 됩니다",
                  "약 3초 동안", "다시 보내는 간격", "연습 모드", "닫지 마세요", ".naverbooking.log",
                  "첫 요청 시점 — 자동 (기본)", "가장 빨랐던 값을 기준으로", "계정 여러 개로 걸기", "한 창이 예약을 잡으면 나머지 창은 멈춥니다",
                  "네이버페이에 가입돼 있는지", "한 아이디로 한 번만"):
            self.assertIn(s, text)
        self.assertNotRegex(text, "발사|드라이런|음수")
        self.assertIs(self.d.show_help(), w)   # 두 번 눌러도 창은 하나

    def test_close_no_keeps_window(self):
        d = self.d
        d.running, d.cancel = True, mock.Mock()
        with mock.patch.object(app.messagebox, "askyesno", return_value=False), \
                mock.patch.object(self.r, "destroy") as destroy:
            d.on_close()
            destroy.assert_not_called()
            d.cancel.set.assert_not_called()
            app.messagebox.askyesno.return_value = True
            d.on_close()
            destroy.assert_called_once()
            d.cancel.set.assert_called_once()

    def test_claim_instance(self):
        """프로그램을 여러 번 띄우면 창 번호가 0, 1 … 로 달라지고, 닫힌 번호는 다시 쓴다."""
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        base = s.getsockname()[1]
        s.close()
        with mock.patch.object(app, "CLAIM_PORT", base):
            a, i = app.claim_instance(2)
            self.addCleanup(a.close)
            b, j = app.claim_instance(2)
            self.addCleanup(b.close)
            self.assertEqual((i, j), (0, 1))
            self.assertEqual(app.claim_instance(2), (None, 0))   # 다 찼으면 첫 창과 같은 크롬
            a.close()
            c, k = app.claim_instance(2)
            self.addCleanup(c.close)
            self.assertEqual(k, 0)


class PresetTest(AppTest):
    """전용판: 값이 다 채워져 있어 [시작]만 누르면 된다."""

    PRESET = {"title": "시험 전용", "name": "시험 업체 「시험 상품」", "url": "https://booking.naver.com/booking/12/bizes/7/items/8",
              "day": str(dt.datetime.now(nf.KST).date() + dt.timedelta(days=7)), "time": "14:25",
              "open": (dt.datetime.now(nf.KST) + dt.timedelta(days=1)).strftime("%Y-%m-%d 00:00:00"),
              "fallback": "가까운 시각 순으로 아무 회차"}

    def test_defaults_and_names(self):
        d, p = self.d, self.PRESET
        self.assertEqual(self.r.title(), "네이버 예약 도우미 — 시험 전용")
        self.assertEqual((d.v_url.get(), d.v_day.get(), d.cb_tm.get(), d.v_open.get(), d.cb_fb.get(), d.v_mode.get()),
                         (p["url"], p["day"], "14:25", p["open"], p["fallback"], "자동"))
        self.assertIn("전용판: 시험 업체 「시험 상품」", d.lbl_preset.cget("text"))
        self.assertIn("[시작]만 누르면 됩니다", d.lbl_preset.cget("text"))
        self.chrome.assert_not_called()

    def test_start_needs_nothing_else(self):
        """아무것도 넣지 않고 [시작] → 확인 창 [예] → 정해 둔 값으로 실행된다."""
        d, p = self.d, self.PRESET
        self.run_.return_value = (True, "끝")
        with mock.patch.object(app.messagebox, "askyesno", return_value=True) as ask, \
                mock.patch.object(app.messagebox, "showinfo"):
            d.on_start()
            end = time.time() + 5
            while d.busy and time.time() < end:
                self.r.update()
                time.sleep(0.02)
        self.assertIn("날짜·회차: %s 14:25" % p["day"], ask.call_args.args[1])
        self.assertIn("오픈 시각: %s" % p["open"], ask.call_args.args[1])
        a = self.run_.call_args.args[0]
        self.assertEqual((a.biz, a.item, a.day, a.time, a.open_ms, a.fallback, a.auto, a.adjust_ms, a.dry),
                         ("7", "8", p["day"], "14:25", nf.open_ms(p["open"]), "any", True, 20, False))

    def test_profile_restored(self):
        """저장해 둔 값이 있어도 상품·날짜·회차·오픈 시각은 전용판 값이 먼저다. 창별 첫 요청 시점 값은 저장값을 쓴다."""
        saved = {"url": self.URL, "day": "2026-01-01", "time": "09:00", "fallback": "안 함", "mode": "직접",
                 "wins": {"0": {"first": "0.3", "side": "전", "adj": "0.05"}}}
        with mock.patch.object(app, "load_profile", return_value=saved):
            d = app.App(tk.Toplevel(self.r))
        p = self.PRESET
        self.assertEqual((d.v_url.get(), d.v_day.get(), d.cb_tm.get(), d.cb_fb.get(), d.v_mode.get(), d.v_adj.get()),
                         (p["url"], p["day"], "14:25", p["fallback"], "자동", "0.05"))

    def test_after_open_time_only_address_is_filled(self):
        """오픈 시각이 지난 뒤에 띄우면 상품 주소만 채운다(지난 시각으로 [시작]하면 바로 예약을 시도하므로)."""
        d, p = self.d, self.PRESET
        d.apply_preset(p, now_ms=nf.open_ms(p["open"]) + 1000)
        self.assertEqual((d.v_url.get(), d.v_day.get(), d.cb_tm.get(), d.cb_fb.get()), (p["url"], "", "", "안 함"))
        self.assertIn("오픈 시각(%s)이 지나" % p["open"], d.lbl_preset.cget("text"))
        d.on_start()
        self.assertIn("날짜", self.warn.call_args.args[1])   # 날짜가 비어 시작되지 않는다
        self.run_.assert_not_called()

    def test_help(self):
        text = self.d.show_help().txt.get("1.0", "end")
        self.assertTrue(text.startswith("■ 이 프로그램은 전용판입니다: 시험 업체 「시험 상품」"))
        self.assertIn("그 창에서 네이버에 로그인하면 나머지는 자동으로 진행됩니다", text)
        self.assertIn("■ 준비물: Google Chrome, 네이버 계정", text)

    def test_confirm_says_it_in_words(self):
        pass   # 일반 프로그램의 확인 창 문구 시험 (전용판은 test_start_needs_nothing_else 에서 본다)

    def test_start_passes_ms_and_saves_as_typed(self):
        pass

    def test_shipped_preset_is_valid(self):
        """저장소에 든 전용판 설정(preset.py)이 그대로 [시작]될 수 있는 값인지."""
        p = preset.PRESET
        if p is None:
            self.skipTest("일반 프로그램")
        before = dt.datetime.fromisoformat(p["open"]).replace(tzinfo=nf.KST) - dt.timedelta(hours=3)
        a = app.check_start(p["url"], p["day"], p["time"], p["open"], "0.24", "전", "0.15", p["fallback"], "", False,
                            now=before, mode="자동", adj="0.02", win=0)
        self.assertEqual((a.day, a.time, a.open_ms), (p["day"], p["time"], nf.open_ms(p["open"])))
        self.assertIn(p["fallback"], app.FALLBACK)
        self.assertLess(before.date(), dt.date.fromisoformat(p["day"]))
        for k in ("title", "name"):
            self.assertTrue(p[k])


if __name__ == "__main__":
    unittest.main()
