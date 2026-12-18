"""네트워크 없는 단위 테스트(가짜 크롬·가짜 서버). 실행: python -m unittest -v test_naver"""
import datetime as dt
import json
import math
import os
import pathlib
import socket
import threading
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

import app
import naver_fire as nf
from naver_queries import QUERIES

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = json.loads((HERE / "fixture_build_input.json").read_text(encoding="utf-8"))
WIN_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"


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
        self.assertTrue(e.startswith("fetch('/graphql?opName=account',{method:'POST',credentials:'include',headers:{"))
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

    def stream(self, send_ms, fallback="", taken=(), gap=50, **server):
        a = SimpleNamespace(biz="1", item="2", day="2026-12-24", time="19:20", open_ms=None, send_ms=send_ms, gap_ms=gap,
                            fallback=fallback, answers={}, dry=False, port=0)
        r = nf.Run(a, clock=nf.Clock())
        r.open_at = r.ck.srv() + 500
        srv = Server(r.ck, r.open_at, self.SLOTS, taken, **server)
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

    def run_flow(self, dry, acc=None, hs=None, eval_async=None, accs=None, **over):
        c = FIXTURE[0]
        self.tab = mock.Mock()
        self.tab.headers = nf.default_headers(c["ua"])
        self.tab.evaluate_async.side_effect = eval_async
        self.tab.evaluate.return_value = "booking.naver.com"
        self.chrome = mock.patch.object(nf, "ensure_chrome", return_value=False).start()   # 실제 크롬을 띄우지 않는다
        mock.patch.object(nf, "main_tab", return_value=self.tab).start()
        st = {"business": c["business"], "bizItem": c["bizItem"], "ua": c["ua"]}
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
        return r.run()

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

    def setUp(self):
        mock.patch.object(nf, "log", nf.log).start()   # App 이 바꿔 끼우는 것을 끝나고 되돌린다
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
        self.assertEqual((d.v_first.get(), d.v_side.get(), d.v_every.get(), d.cb_fb.get(), d.v_dry.get()),
                         ("0.4", "전", "0.15", "안 함", False))
        self.assertRegex(d.v_open.get(), r"^\d{4}-\d\d-\d\d 00:00:00$")   # 기본 오픈 시각 = 다음 자정
        seen = self.texts(self.r)
        for name in ("이용방법", "첫 요청 시점", "전", "후", "다시 보내는 간격", "마감 시 대체 회차", "문항 답",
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
        self.run_.assert_not_called(); self.save.assert_not_called(); self.chrome.assert_not_called()
        self.assertFalse(d.running)

    def test_start_passes_ms_and_saves_as_typed(self):
        """[시작]: 초로 적은 값이 ms 로 넘어가고, 화면에 적은 그대로 저장된다. 연습 모드는 확인 창 없이 시작한다."""
        d = self.d
        self.fill(v_first="0.05", v_side="후", v_every="0.2", v_dry=True)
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
        saved = self.save.call_args.args[0]
        self.assertEqual((saved["first"], saved["side"], saved["every"]), ("0.05", "후", "0.2"))
        self.assertNotIn("open", saved)
        self.assertEqual(info.call_args.args[1], "연습 끝")
        self.assertFalse(d.running)

    def test_profile_restored(self):
        with mock.patch.object(app, "load_profile", return_value={"url": self.URL, "first": "0.1", "side": "후", "every": "0.2"}):
            d = app.App(tk.Toplevel(self.r))
        self.assertEqual((d.v_url.get(), d.v_first.get(), d.v_side.get(), d.v_every.get()), (self.URL, "0.1", "후", "0.2"))
        with mock.patch.object(app, "load_profile", return_value={"send": "-400", "gap": "150", "side": "뒤"}):
            d = app.App(tk.Toplevel(self.r))   # 예전(ms) 저장값·모르는 값은 버리고 기본값
        self.assertEqual((d.v_first.get(), d.v_side.get(), d.v_every.get()), ("0.4", "전", "0.15"))

    def test_help(self):
        w = self.d.show_help()
        text = w.txt.get("1.0", "end")
        for s in ("결제는 프로그램이 하지 않습니다", "첫 요청 시점", "0.4 + 전 = 오픈 0.4초 전에 보냄", "전·후 어느 쪽이든 됩니다",
                  "약 3초 동안", "다시 보내는 간격", "연습 모드", "닫지 마세요", ".naverbooking.log"):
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


if __name__ == "__main__":
    unittest.main()
