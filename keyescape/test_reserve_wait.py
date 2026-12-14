import datetime as dt
import json
import math
import os
import pathlib
import re
import tempfile
import threading
import time
import unittest
from unittest import mock

import requests

import reserve
import reserve_wait as rw
import api
from test_reserve import SEL, SLOT, parts

KST = rw.KST


def ep(y, mo, d, h=0, mi=0, s=0):
    return dt.datetime(y, mo, d, h, mi, s, tzinfo=KST).timestamp()


T = ep(2026, 12, 16, 20, 0)
SLOTS = [{"num": 999, "hh": "10", "mm": "30", "enable": "Y"}]
MSG = "예약 가능 한 날짜가 아닙니다. 예약오픈시간 : %s"


class FakeClock:
    def __init__(self, t):
        self.t, self.hooks, self.cancel = t, [], threading.Event()

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += max(s, 0)
        for h in [h for h in self.hooks if h[0] <= self.t]:
            self.hooks.remove(h); h[1]()
        return self.cancel.is_set()


class FakeServer:
    def __init__(self, clock, true_off=0.37, rtt=0.05, open_at=T, slots=SLOTS, msg_time="20:00", fail_first=0):
        self.c, self.off, self.rtt, self.open_at, self.slots, self.msg_time = clock, true_off, rtt, open_at, slots, msg_time
        self.calls, self.in_flight, self.max_in_flight, self.last_status, self.fail_first = [], 0, 0, None, fail_first

    def fetch(self, timeout):
        t0 = self.c.t
        self.calls.append((t0, timeout))
        self.in_flight += 1; self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if len(self.calls) <= self.fail_first:
                raise requests.ConnectionError()
            srv = t0 + self.rtt / 2 + self.off
            self.c.t += min(self.rtt, timeout)
            if self.rtt > timeout:
                raise requests.Timeout()
            ok = srv >= self.open_at
            self.last_status = ok
            r = {"status": True, "data": self.slots} if ok else {"status": False, "msg": MSG % self.msg_time}
            return r, t0, self.c.t, math.floor(srv)
        finally:
            self.in_flight -= 1


class FakeLane:
    def __init__(self, ins):
        self.ins = ins; ins.lanes.append(self); self.made = ins.c.t

    def warm(self):
        self.ins.c.t += 0.05

    def post(self, prep):
        return self.ins.post(self, prep)


class FakeIns:
    """ins_rev 가짜 서버. 전송 시각 + up + verify에 오픈 검사, 응답은 down 뒤에 돌아온다.
    script: {전송 순번: (동작, 응답까지 지연|None)}. 동작 ok/fail/early/bad/raise. 순번 0은 첫 겹쳐 전송(T-1.0)."""
    def __init__(self, clock, srv, up=0.02, verify=0.15, down=0.03, verifies=None, off=None,
                 allow_dup=False, script=None, after_fire=None):
        self.c, self.srv, self.up, self.verify, self.down = clock, srv, up, verify, down
        self.verifies, self.allow_dup, self.script, self.after_fire = verifies, allow_dup, script or {}, after_fire
        self.off = off or (lambda: srv.off)
        self.n, self.lanes, self.posts, self.fires = 0, [], [], []
        self.in_flight, self.max_in_flight, self.used, self.booked, self.cur = 0, 0, set(), [], None

    def lane(self, req):
        return FakeLane(self)

    def fire(self, fn):
        c, seq, t = self.c, self.n, self.c.t
        self.n += 1
        v = self.verifies[seq] if self.verifies and seq < len(self.verifies) else self.verify
        act, dl = self.script.get(seq, (None, None))
        self.fires.append(t)
        self.in_flight += 1; self.max_in_flight = max(self.max_in_flight, self.in_flight)

        def run():
            self.cur = (t, v, seq, act)
            try:
                fn()
            finally:
                self.in_flight -= 1
        c.hooks.append((t + (dl if dl is not None else self.up + v + self.down), run))
        if self.after_fire:
            self.after_fire(seq)

    def post(self, lane, prep):
        t, v, seq, act = self.cur
        d = {k: val for k, val, _ in parts(prep)}
        tok = d["g-recaptcha-response"]
        check = t + self.off() + self.up + v
        rec = dict(seq=seq, sent=t, check=check, tok=tok, num=d["theme_time_num"], lane=lane, kind=None)
        self.posts.append(rec)
        if act == "raise":
            raise requests.ConnectionError()
        if act == "bad" or tok in self.used:
            kind, j = "bad", {"status": False, "msg": "[에러] 올바르지 않은 접근입니다."}
        elif act == "early" or (act is None and check < self.srv.open_at):
            kind, j = "early", {"status": False, "msg": "예약가능시간이 아닙니다. 예약오픈시간 : 20:00"}
        elif act == "fail" or (act is None and self.booked and not self.allow_dup):
            kind, j = "fail", {"status": False, "msg": "[예약불가] 예약이 이미 완료되었습니다."}
        else:
            kind, j = "ok", {"status": True, "msg": "예약완료"}; self.booked.append(rec)
        self.used.add(tok); rec["kind"] = kind; rec["done"] = self.c.t
        return 200, "\n" + json.dumps(j)


class SlowPolls:
    """비순차 조회 가짜. fire 시각 t0의 작업을 t0+delay(t0)에 clock hook으로 실행한다.
    그 안의 fetch는 시계를 움직이지 않고 reply(t0, t1)를 돌려준다(예외면 raise, t1-t0 > timeout이면 Timeout).
    작업 밖에서 부른 fetch(동기화·대조)는 FakeServer로 넘긴다."""
    def __init__(self, c, srv, delay, reply):
        self.c, self.srv, self.delay, self.reply = c, srv, delay, reply
        self.fired, self.live, self.max_live, self.cur = [], 0, 0, None

    def fire(self, fn):
        t0 = self.c.t; self.fired.append(t0)
        self.live += 1; self.max_live = max(self.max_live, self.live)

        def run():
            self.cur = t0
            try:
                fn()
            finally:
                self.cur = None; self.live -= 1
        self.c.hooks.append((t0 + self.delay(t0), run))

    def fetch(self, timeout):
        if self.cur is None:
            return self.srv.fetch(timeout)
        t0, t1 = self.cur, self.c.t
        if t1 - t0 > timeout + 1e-9:
            raise requests.Timeout()
        r = self.reply(t0, t1)
        if isinstance(r, Exception):
            raise r
        return r, t0, t1, None


TOKS = ["TOK_%d" % i for i in range(1, 8)]


class Base(unittest.TestCase):
    def go(self, start=T - 3600, sel=None, srv_kw=None, token="TOKEN", open_tb_exc=None, fetch=None, spawn=None,
           stagger=False, tokens=None, ins_kw=None, hooks=(), polls=None):
        self.c = FakeClock(start)
        self.srv = FakeServer(self.c, **(srv_kw or {}))
        self.cancel = self.c.cancel
        self.tb = mock.Mock(); self.tb.token.return_value = token
        if tokens is not None:
            it = iter(tokens)

            def nxt(timeout):
                v = next(it, None)
                if isinstance(v, Exception):
                    raise v
                return v
            self.tb.token.side_effect = nxt
        for ht, hf in hooks:
            self.c.hooks.append((ht, hf))
        kw = dict(ins_kw or {})
        if "e" in kw:
            e = kw.pop("e"); kw["off"] = lambda: self.offset() + e
        self.ins = FakeIns(self.c, self.srv, **kw)
        self.open_tb = mock.Mock(return_value=self.tb, side_effect=open_tb_exc)
        self.open_times = []
        orig = self.open_tb.side_effect
        self.open_tb.side_effect = lambda log: (self.open_times.append(self.c.t), orig(log) if orig else self.tb)[1]
        self.send_at = []
        self.send = mock.Mock(side_effect=lambda p: (self.send_at.append(self.c.t), "ok")[1]); self.close = mock.Mock()
        self.logs, self.notes, self.note_times = [], [], []
        s = dict(SEL, zizum_num=10, **(sel or {}))
        self.req = reserve.make_request(s, "홍길동", "010-0000-0000", "2", "62,000", True)
        self.sel_zizum = s["zizum_num"]
        self.sp = SlowPolls(self.c, self.srv, *polls) if polls else None
        res = rw.run_wait(self.req, T, self.logs.append, self.cancel, lambda k, v: (self.notes.append((k, v)), self.note_times.append((k, self.c.t))),
                          now=self.c.now, sleep=self.c.sleep,
                          fetch=self.sp.fetch if self.sp else (fetch or self.srv.fetch),
                          open_tb=self.open_tb, send=self.send, close=self.close,
                          spawn=spawn or (lambda fn: fn()), stagger=stagger,
                          open_lane=self.ins.lane, fire=self.ins.fire,
                          poll_fire=self.sp.fire if self.sp else (lambda fn: fn()))
        for bad in ("홍길동", "010", "0000", "TOKEN", "TOK_"):
            self.assertFalse([m for m in self.logs if bad in m], bad)
        return res

    def offset(self):
        return [v for k, v in self.notes if k == "offset"][-1]

    def sgo(self, **kw):   # 겹쳐 보내기 기본 조건: 토큰 7개, 서버 시간표 번호와 같은 번호
        kw.setdefault("tokens", TOKS)
        kw["ins_kw"] = dict(verify=0.10, **(kw.get("ins_kw") or {}))   # 시계 추정 오차(±0.07)가 있어도 T-0.2 전송은 오픈 전에 닿는다
        kw.setdefault("sel", {"slot": dict(SLOT, num=999)})
        return self.go(stagger=True, **kw)

    def check_invariants(self):
        posts = self.ins.posts
        self.assertLessEqual(len(posts), rw.STAGGER_MAX)
        self.assertLessEqual(self.send.call_count, 1)
        toks = [p["tok"] for p in posts] + [dict((k, v) for k, v, _ in parts(c[0][0]))["g-recaptcha-response"]
                                           for c in self.send.call_args_list]
        self.assertEqual(len(toks), len(set(toks)))
        self.assertEqual(self.close.call_count, 1)

    def polls(self):  # 조회 격자 구간(T-2.5 이후)의 서버 시각 추정 시작 시각
        off = self.offset()
        return [t + off for t, _ in self.srv.calls if t >= T - 2.5]


class Pure(unittest.TestCase):
    def check_dates(self):
        self.assertEqual(rw.next_open("20:00", ep(2026, 12, 16, 19, 59)), T)
        self.assertEqual(rw.next_open("20:00", T), T + 86400)
        self.assertEqual(rw.next_open("20:00", ep(2026, 12, 16, 20, 1)), T + 86400)
        self.assertEqual(rw.next_open("09:30", ep(2026, 12, 16, 23, 59, 59)), ep(2026, 12, 17, 9, 30))
        self.assertEqual(rw.next_open("09:30", ep(2026, 12, 17, 0, 0, 1)), ep(2026, 12, 17, 9, 30))
        self.assertEqual(rw.target_date(T, 14), dt.date(2026, 12, 29))
        self.assertEqual(rw.target_date(T, 7), dt.date(2026, 12, 22))

    def test_next_open_and_target(self):
        self.check_dates()

    def test_timezone_independent(self):
        if not hasattr(time, "tzset"):
            self.skipTest("no tzset")
        old = os.environ.get("TZ")
        try:
            os.environ["TZ"] = "America/New_York"; time.tzset()
            self.check_dates()
        finally:
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()

    def test_parse_open_msg(self):
        self.assertEqual(rw.parse_open_msg("예약 가능 한 날짜가 아닙니다. 예약오픈시간 : 20:00"), "20:00")
        self.assertEqual(rw.parse_open_msg("예약오픈시간:9:30"), "09:30")
        for m in ("예약 가능 한 날짜가 아닙니다.", None, ""):
            self.assertIsNone(rw.parse_open_msg(m))

    def test_open_time(self):
        self.assertEqual(rw.open_time(10), "20:00")
        self.assertEqual(rw.open_time("10"), "20:00")
        self.assertIsNone(rw.open_time("26"))

    def test_same_weekday(self):
        D = dt.date
        mk = lambda days: {"10": {"56": days}}
        tgt = D(2026, 12, 14)   # 월
        slots = mk({"2026-12-07": {"20:00": 5, "21:00": 6},      # 월: 최근
                    "2026-11-30": {"20:00": 1, "19:00": 2},      # 월: 20:00은 12/07이 이김, 19:00만 여기에
                    "2026-12-08": {"20:00": 9},                  # 화: 제외
                    "2026-12-14": {"20:00": 8}, "2026-12-21": {"20:00": 7}})   # 대상 당일·이후 제외
        self.assertEqual(rw.same_weekday(slots, 10, 56, tgt),
                         {"20:00": (D(2026, 12, 7), 5), "21:00": (D(2026, 12, 7), 6), "19:00": (D(2026, 11, 30), 2)})
        self.assertEqual(rw.same_weekday(slots, "10", "99", tgt), {})
        for bad in (None, [], {"10": []}, {"10": {"56": []}}, mk({"23": []}), mk({"2026-12-07": []}),
                    mk({"x": {"20:00": 1}}), mk({"2026-12-07": {"2000": 5, "20:00": "x", 7: 1}})):
            self.assertEqual(rw.same_weekday(bad, 10, 56, tgt), {}, bad)

    def test_save_slots(self):
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "slots.json"
            with mock.patch.object(rw, "SLOTS_FILE", f):
                data = lambda n: [{"hh": "20", "mm": "00", "num": n}, {"hh": 9, "mm": "5", "num": "7"}, {"hh": "x"}]
                self.assertTrue(rw.save_slots("10", 56, "2026-12-07", data(5)))
                self.assertEqual(rw.load_slots(), {"10": {"56": {"2026-12-07": {"20:00": 5, "09:05": 7}}}})
                self.assertTrue(rw.save_slots("10", 56, "2026-12-14", data(6)))   # 다른 날짜는 누적
                self.assertTrue(rw.save_slots("10", 56, "2026-12-07", data(8)))   # 같은 날짜는 교체
                got = rw.load_slots()["10"]["56"]
                self.assertEqual((got["2026-12-07"]["20:00"], got["2026-12-14"]["20:00"]), (8, 6))
                self.assertEqual(os.listdir(d), ["slots.json"])   # .tmp 없음
                for bad in (None, [], "x", [{"hh": "x"}]):
                    self.assertFalse(rw.save_slots("10", 56, "2026-12-21", bad))
                f.write_text("{", encoding="utf-8")   # 깨진 파일 위에 저장
                self.assertEqual(rw.load_slots(), {})
                self.assertTrue(rw.save_slots("10", 56, "2026-12-07", data(5)))
                f.write_text('{"10": []}', encoding="utf-8")   # 구조가 깨진 파일: 예외 없이 False
                self.assertFalse(rw.save_slots("10", 56, "2026-12-07", data(5)))
            with mock.patch.object(rw, "SLOTS_FILE", pathlib.Path(d) / "nodir" / "s.json"):
                self.assertFalse(rw.save_slots("10", 56, "2026-12-07", data(5)))   # 디렉터리 없음
                self.assertEqual(rw.load_slots(), {})

    def test_match_slot(self):
        self.assertEqual(rw.match_slot(SLOTS, "10:30")["num"], 999)
        self.assertIsNone(rw.match_slot(SLOTS, "11:30"))
        self.assertIsNone(rw.match_slot(None, "10:30"))

    def samples(self, off, rtt, n, gap, t=1000.0):
        out = []
        for i in range(n):
            s = t + i * gap
            out.append((s, s + rtt, math.floor(s + rtt / 2 + off)))
        return out

    def test_estimate_offset(self):
        # 서버 초 경계가 샘플 구간 안에 들어오도록 시작 시각을 맞춘다(0.37 + 999.9 -> 경계 직전)
        smp = self.samples(0.37, 0.05, 7, 0.2, t=1000.0 + 0.5)
        o, e = rw.estimate_offset(smp)
        self.assertLessEqual(e, 0.15)
        self.assertLessEqual(abs(o - 0.37), e + 1e-9)
        o, e = rw.estimate_offset(self.samples(0.37, 0.05, 2, 0.2, t=1000.0))   # 경계 안 넘음
        self.assertGreaterEqual(e, 0.35)
        self.assertIsNone(rw.estimate_offset([(0, 0.1, 5), (0, 0.1, 9)]))

    def test_clock_resets_on_contradiction(self):
        c = rw.ServerClock(lambda: 0)
        c.add(1000.0, 1000.1, 1000); c.add(1100.0, 1100.1, 1100)
        self.assertTrue(c.err is not None)
        c.add(1200.0, 1200.1, 1300)   # PC 시계 점프
        self.assertEqual(len(c.samples), 1)


class Wait(Base):
    def test_unknown_zizum(self):
        self.c = FakeClock(T - 3600)
        srv = FakeServer(self.c); tb = mock.Mock(); send, close = mock.Mock(), mock.Mock()
        fetch = mock.Mock(side_effect=srv.fetch)
        req = dict(reserve.make_request(dict(SEL, zizum_num=26), "홍길동", "010-0000-0000", "2", "1000", True))
        r = rw.run_wait(req, T, lambda m: None, self.c.cancel, now=self.c.now, sleep=self.c.sleep, fetch=fetch,
                        open_tb=tb, send=send, close=close)
        self.assertEqual(r[0], "no_open_time")
        for m in (fetch, tb, send, close):
            m.assert_not_called()

    def test_open_then_send(self):
        r = self.go(sel={"slot": dict(SLOT, num=7)})
        self.assertEqual(r[0], "sent")
        self.send.assert_called_once()
        self.assertTrue(self.srv.last_status)   # true가 마지막 조회: 이후 추가 조회 없음
        d = {k: v for k, v, _ in parts(self.send.call_args[0][0])}
        self.assertEqual((d["rev_days"], d["theme_time_num"], d["rev_price"], d["person"]),
                         (self.req["rev_days"], "999", self.req["rev_price"], "2"))
        self.assertNotEqual(d["theme_time_num"], self.req["theme_time_num"])
        self.assertEqual(self.close.call_count, 1)

    def test_closed_and_no_slot(self):
        for slots, kind in (([dict(SLOTS[0], enable="N")], "closed"), ([dict(SLOTS[0], hh="11")], "no_slot")):
            r = self.go(srv_kw={"slots": slots})
            self.assertEqual(r[0], kind)
            self.send.assert_not_called()
            self.assertTrue(self.srv.last_status)
            self.assertEqual(self.close.call_count, 1)

    def test_timeout(self):
        r = self.go(srv_kw={"open_at": T + 1000})
        self.assertEqual(r[0], "timeout")
        self.send.assert_not_called()
        p = self.polls()
        self.assertLessEqual(max(p), T + 15 + 1e-6)
        self.assertLessEqual(len(p), rw.MAX_POLLS)
        self.assertEqual(self.close.call_count, 1)

    def test_poll_grid(self):
        self.go(srv_kw={"open_at": T + 1000})
        p = self.polls()
        self.assertTrue(all(b - a >= 0.1 - 1e-6 for a, b in zip(p, p[1:])))  # epoch float 정밀도(~2e-7) 감안
        self.assertEqual(len([s for s in p if abs(s - T) < 1e-6]), 1)
        self.assertEqual(self.srv.max_in_flight, 1)

    def test_T_tick_with_slow_prior(self):
        self.go(srv_kw={"open_at": T + 1000, "rtt": 0.3})
        off = self.offset()
        self.assertEqual(len([t for t, _ in self.srv.calls if abs(t + off - T) < 1e-6]), 1)
        for t, to in self.srv.calls:
            if T - 2.5 <= t + off < T - 1e-6:
                self.assertLessEqual(to, T - (t + off) + 1e-9)

    def test_no_drift_with_late_wakeups(self):
        # 실제 sleep처럼 매번 3ms 늦게 깨어도 틱 지연이 누적되지 않아야 한다
        c = FakeClock(T - 3600)
        real = c.sleep
        c.sleep = lambda s: real(s + 0.003)
        with mock.patch(__name__ + ".FakeClock", lambda t: c):
            self.go(srv_kw={"open_at": T + 1000})
        off = self.offset()
        p = self.polls()
        near = [x for x in p if abs(x - T) < 0.005]
        self.assertEqual(len(near), 1)
        # 간격 기준(>=0.1)은 예정 시각 기준이다. 실제 출발 시각은 ms 단위로 흔들려도 된다.
        for x in p:
            self.assertLess(x - (T + round((x - T) * 20) / 20), 0.005 + 1e-6)

    def test_garbled_responses_then_ok(self):
        Orig = FakeServer

        class S(Orig):
            def fetch(s, timeout):
                r = Orig.fetch(s, timeout)
                if r[0].get("status"):
                    n = getattr(s, "n", 0); s.n = n + 1
                    if n == 0:
                        return [], r[1], r[2], r[3]
                    if n == 1:
                        return {"status": True, "data": [{"num": 1}] + SLOTS}, r[1], r[2], r[3]
                    if n == 2:
                        return None, r[1], r[2], r[3]
                return r
        with mock.patch(__name__ + ".FakeServer", S):
            r = self.go()
        self.assertEqual(r[0], "sent")
        self.send.assert_called_once()
        self.assertTrue([m for m in self.logs if "형식 오류" in m])

    def test_T_moved_at_start_single_alert(self):
        self.go(srv_kw={"open_at": T + 1800, "msg_time": "20:30"})
        self.assertEqual(len([1 for k, _ in self.notes if k == "alert"]), 1)

    def test_T_moved_at_T120_alerts_twice(self):
        T2 = T + 1800

        def f(to):   # 시작·주기 동기화는 20:00, T-120 점검부터 20:30
            self.srv.msg_time = "20:30" if self.c.t >= T - 125 else "20:00"
            return self.srv.fetch(to)
        r = self.go(srv_kw={"open_at": T2}, fetch=f)
        self.assertEqual(r[0], "sent")
        al = [t for k, t in self.note_times if k == "alert"]
        self.assertEqual(len(al), 2)
        self.assertLess(abs(al[1] - (T2 - 120)), 2)
        self.assertGreaterEqual(self.open_times[0], T2 - rw.TOKEN_LEAD - 1)

    def reconfirm(self, replies):
        it = iter(replies)
        state = {}

        def f(to):
            if state.get("late"):
                return next(it), self.c.t, self.c.t, None
            return self.srv.fetch(to)

        def spawn(fn):
            def run():
                state["late"] = True; fn()
            self.c.hooks.append((T + 0.5, run))
        return self.go(fetch=f, spawn=spawn)

    def test_reconfirm_retries(self):
        ok = {"status": True, "data": SLOTS}
        r = self.reconfirm([[], {"status": False}, ok])
        self.assertEqual(r[0], "sent"); self.send.assert_called_once()

    def test_reconfirm_fails(self):
        r = self.reconfirm([[], {"status": False}, None])
        self.assertEqual(r[0], "timeout"); self.send.assert_not_called()
        self.assertEqual(self.close.call_count, 1)

    def test_schedule(self):
        self.go(srv_kw={"open_at": T + 1000})
        st = T - 3600
        early = [t for t, _ in self.srv.calls if t < T - 2.5]
        self.assertEqual(len([t for t in early if t < st + 3]), 7)
        self.assertEqual(len([t for t in early if T - 125 < t < T - 110]), 7)
        self.assertEqual(len([t for t in early if T - 12 < t]), 7)
        mid = [t for t in early if st + 3 <= t <= T - 125]
        self.assertEqual(len(early), 7 + 7 + 7 + len(mid))
        self.assertTrue(4 <= len(mid) <= 6)
        self.assertTrue(all(b - a >= 595 for a, b in zip(mid, mid[1:])))
        self.assertTrue(all(t >= T - rw.TOKEN_LEAD - 1 for t in self.open_times))
        self.assertEqual(len(self.open_times), 1)

    def test_sync_at_start(self):
        self.go(srv_kw={"open_at": T + 1000})
        first = [t for t, _ in self.srv.calls[:7]]
        self.assertTrue(all(abs((b - a) - 0.2) < 1e-6 for a, b in zip(first, first[1:])))
        self.assertTrue(first[-1] - first[0] < 1.3)
        self.assertLessEqual(abs(self.offset() - 0.37), 0.16)

    def test_sync_failure_continues(self):
        r = self.go(srv_kw={"fail_first": 7})   # 시작 버스트 7회 모두 실패
        self.assertEqual(r[0], "sent")
        self.assertTrue([m for m in self.logs if "동기화 실패" in m])

    def test_msg_overrides_T(self):
        r = self.go(srv_kw={"open_at": T + 1800, "msg_time": "20:30"})
        self.assertEqual(r[0], "sent")
        self.assertIn(("T", T + 1800), self.notes)
        self.assertTrue([m for m in self.logs if "서버 오픈 시각" in m])
        late = [t for t, _ in self.srv.calls if t > T + 1780]
        self.assertGreaterEqual(min(late), T + 1800 - 12)

    def test_no_token(self):
        r = self.go(token=None)
        self.assertEqual(r[0], "token"); self.send.assert_not_called()
        self.assertEqual(self.close.call_count, 1)

    def test_token_error(self):
        r = self.go(open_tb_exc=RuntimeError("x"))
        self.assertEqual(r[0], "token"); self.send.assert_not_called()
        self.assertEqual([t for t, _ in self.srv.calls if t >= T - 12], [])
        self.assertEqual(self.close.call_count, 1)

    def test_token_too_old(self):
        c = FakeClock(T - 3600)
        srv_holder = {}

        def fetch(timeout):
            if c.t >= T - 2.5 and "j" not in srv_holder:
                srv_holder["j"] = 1
                c.t = T + 38
                return {"status": True, "data": SLOTS}, c.t, c.t, None
            return srv_holder["s"].fetch(timeout)
        # go() 안에서 새 FakeClock이 만들어지므로 같은 시계를 쓰도록 주입한다
        with mock.patch(__name__ + ".FakeClock", lambda t: c):
            srv_holder["s"] = FakeServer(c)
            r = self.go(fetch=fetch)
        self.assertEqual(r[0], "token"); self.assertIn("만료", r[1])
        self.send.assert_not_called()

    def test_late_token(self):
        def spawn(fn):
            self.c.hooks.append((T + 0.5, fn))
        r = self.go(spawn=spawn)
        self.assertEqual(r[0], "sent"); self.send.assert_called_once()
        self.assertEqual(self.close.call_count, 1)

    def test_cancel_before_open(self):
        c = FakeClock(T - 3600)
        with mock.patch(__name__ + ".FakeClock", lambda t: c):
            c.hooks.append((T - 300, c.cancel.set))
            r = self.go()
        self.assertEqual(r[0], "cancelled")
        self.open_tb.assert_not_called(); self.send.assert_not_called()
        self.close.assert_called_once_with(None)

    def test_cancel_after_sending(self):
        r = self.go_with_send()
        self.assertEqual(r[0], "sent"); self.send.assert_called_once()

    def go_with_send(self):
        c = FakeClock(T - 3600)
        with mock.patch(__name__ + ".FakeClock", lambda t: c):
            srv = FakeServer(c)
            send = mock.Mock(side_effect=lambda p: c.cancel.set() or "ok")
            self.send = send
            tb = mock.Mock(); tb.token.return_value = "TOKEN"
            r = rw.run_wait(reserve.make_request(dict(SEL, zizum_num=10), "홍길동", "010-0000-0000", "2", "1", True),
                            T, lambda m: None, c.cancel, now=c.now, sleep=c.sleep, fetch=srv.fetch,
                            open_tb=lambda log: tb, send=send, close=mock.Mock(), spawn=lambda fn: fn(),
                            poll_fire=lambda fn: fn())
        return r

    @mock.patch.object(rw, "TOKEN_LEAD", 75)   # 토큰 1개 경로: T-100에 받은 토큰은 T+10쯤 110초를 넘는다(실사용은 늘 겹쳐 보내기)
    def test_slow_polls_incident(self):   # 조회가 5초씩 걸려도 T+6 이후 열리면 1건
        ok = {"status": True, "data": SLOTS}
        r = self.go(polls=(lambda t0: 4.9 if t0 >= T else 0.05,
                           lambda t0, t1: ok if t1 >= T + 6 else {"status": False, "msg": MSG % "20:00"}))
        self.assertEqual(r[0], "sent")
        self.send.assert_called_once()
        self.assertTrue(T + 6 <= self.send_at[0] <= T + 15, self.send_at[0] - T)
        self.assertLessEqual(self.sp.max_live, rw.POLL_LIVE)
        self.assertEqual(self.close.call_count, 1)

    def test_polls_fire_without_waiting(self):   # 응답이 안 와도 다음 격자에 발사, 진행 중 상한 8
        r = self.go(polls=(lambda t0: 100 if t0 >= T else 0.05, lambda t0, t1: {"status": False}))
        self.assertEqual(r[0], "timeout")
        post = [t for t in self.sp.fired if t >= T]
        self.assertEqual(len(post), rw.POLL_LIVE)
        self.assertTrue(all(abs(b - a - 0.1) < 1e-6 for a, b in zip(post, post[1:])))
        self.assertLessEqual(self.sp.max_live, rw.POLL_LIVE)
        self.assertLessEqual(len(self.sp.fired), rw.MAX_POLLS)
        self.send.assert_not_called()
        self.assertEqual(self.close.call_count, 1)

    def test_first_true_wins(self):
        ok = lambda n: {"status": True, "data": [dict(SLOTS[0], num=n)]}
        for name, seq in (("ok_first", [ok(999), requests.ConnectionError(), {"status": False}, ok(555)]),
                          ("late_true", [requests.ConnectionError(), {"status": False}, ok(999), ok(555)])):
            with self.subTest(name):
                it = iter(seq + [{"status": False}] * 200)

                def reply(t0, t1):
                    return next(it) if t0 >= T else {"status": False}
                r = self.go(polls=(lambda t0: 1.0 if t0 >= T else 0.05, reply))
                self.assertEqual(r[0], "sent")
                self.assertEqual(self.send.call_count, 1)
                d = {k: v for k, v, _ in parts(self.send.call_args[0][0])}
                self.assertEqual(d["theme_time_num"], "999")
        with self.subTest("reversed"):   # 먼저 쏜 조회가 더 늦게 오고 false, 뒤의 조회가 true
            first = []

            def delay(t0):
                if t0 < T:
                    return 0.05
                if not first:
                    first.append(t0); return 3.0
                return 0.3
            r = self.go(polls=(delay, lambda t0, t1: {"status": False} if t0 < T or t0 == first[0]
                               else {"status": True, "data": SLOTS}))
            self.assertEqual(r[0], "sent")
            self.assertEqual(self.send.call_count, 1)
            self.assertLess(self.send_at[0], first[0] + 3)

    def test_late_true_ignored(self):   # T+15 이후 도착한 true로는 보내지 않는다
        r = self.go(polls=(lambda t0: 4.9 if t0 >= T else 0.05,
                           lambda t0, t1: {"status": True, "data": SLOTS} if t0 >= T + 11 else {"status": False}))
        self.assertEqual(r[0], "timeout")
        self.send.assert_not_called()
        self.assertEqual(self.close.call_count, 1)

    def test_missed_at_start(self):
        r = self.go(start=T + 16)
        self.assertEqual(r[0], "missed")
        self.assertEqual(self.srv.calls, [])
        self.open_tb.assert_not_called(); self.send.assert_not_called(); self.close.assert_not_called()

    def test_missed_after_wake(self):
        c = FakeClock(T - 3600)
        c.hooks.append((T - 1000, lambda: setattr(c, "t", T + 20)))
        with mock.patch(__name__ + ".FakeClock", lambda t: c):
            r = self.go()
        self.assertEqual(r[0], "missed")
        self.assertEqual([t for t, _ in self.srv.calls if t >= T], [])   # 깨어난 뒤 조회 없음
        self.open_tb.assert_not_called(); self.send.assert_not_called()
        self.assertEqual(self.close.call_count, 1)

    def test_unexpected_exception_still_closes(self):
        close = mock.Mock()
        c = FakeClock(T - 3600)
        with self.assertRaises(KeyError):
            rw.run_wait(reserve.make_request(dict(SEL, zizum_num=10), "홍길동", "010-0000-0000", "2", "1", True),
                        T, lambda m: None, c.cancel, now=c.now, sleep=c.sleep,
                        fetch=mock.Mock(side_effect=KeyError("x")), open_tb=mock.Mock(), send=mock.Mock(), close=close)
        close.assert_called_once()

    def test_send_error_no_retry(self):
        r = self.go_err()
        self.assertEqual(r[0], "send_error"); self.assertIn("알 수 없습니다", r[1])
        self.assertEqual(self.send.call_count, 1)

    def go_err(self):
        c = FakeClock(T - 3600); srv = FakeServer(c)
        send = mock.Mock(side_effect=requests.Timeout()); self.send = send
        tb = mock.Mock(); tb.token.return_value = "TOKEN"
        return rw.run_wait(reserve.make_request(dict(SEL, zizum_num=10), "홍길동", "010-0000-0000", "2", "1", True),
                           T, lambda m: None, c.cancel, now=c.now, sleep=c.sleep, fetch=srv.fetch,
                           open_tb=lambda log: tb, send=send, close=mock.Mock(), spawn=lambda fn: fn(),
                           poll_fire=lambda fn: fn())


class TestClassifyLane(unittest.TestCase):
    def test_classify(self):
        J = lambda **d: json.dumps(d)
        for code, text, kind in (
                (200, J(status=True), "ok"),
                (200, "\n" + J(status=True), "ok"),
                (200, "﻿\r\n" + J(status=True), "ok"),
                (200, J(status=False, msg="예약오픈시간 : 20:00"), "early"),
                (200, J(status=False, msg="[에러] 올바르지 않은 접근입니다."), "bad_token"),
                (200, J(status=False, msg="[예약불가] 이미 완료"), "fail"),
                (502, "<html>", "unknown"), (200, "<html>", "unknown"), (200, "[1]", "unknown")):
            self.assertEqual(rw.classify(code, text)[0], kind, text)
        self.assertEqual(rw.classify(200, J(status=False, msg="마감"))[1], "마감")

    def test_lane_session_once(self):
        with mock.patch.object(rw.requests, "Session") as S:
            ln = rw.Lane({"rev_days": "2026-12-23", "zizum_num": "10", "theme_num": "56"})
            ln.warm()
            S.return_value.send.return_value = mock.Mock(status_code=200, text="x")
            self.assertEqual(ln.post("P1"), (200, "x")); ln.post("P2")
        self.assertEqual(S.call_count, 1)
        self.assertEqual(S.return_value.send.call_count, 2)
        for c in S.return_value.send.call_args_list:
            self.assertEqual(c[1]["timeout"], rw.INS_TIMEOUT)


class Stagger(Base):
    def posts(self, lo=0):
        return [p for p in self.ins.posts if p["seq"] >= lo]

    def kinds(self):
        return [p["kind"] for p in sorted(self.ins.posts, key=lambda p: p["seq"])]

    def test_stagger_schedule(self):
        r = self.sgo(srv_kw={"open_at": T + 100})
        self.assertEqual(r[0], "timeout")
        off, sent = self.offset(), self.posts()
        self.assertEqual(len(sent), 6)
        for p, a in zip(sent, rw.STAGGER_AT):
            self.assertLess(abs(p["sent"] + off - (T + a)), 0.02)
        for a, b in zip(sent, sent[1:]):
            self.assertLess(abs(b["sent"] - a["sent"] - 0.2), 1e-3)
        self.assertEqual(len({p["tok"] for p in sent}), 6)
        self.assertLessEqual(self.ins.max_in_flight, 6)
        self.send.assert_not_called()
        self.check_invariants()
        r = self.sgo()   # 정각에 열림: 마지막 1건만 성공
        self.assertEqual(r[0], "sent")
        self.assertEqual(self.kinds(), ["early"] * 5 + ["ok"])
        self.send.assert_not_called()
        self.check_invariants()

    def test_faster_than_legacy(self):
        self.sgo()
        new = [p for p in self.ins.posts if p["kind"] == "ok"][0]["check"]
        self.go()   # 기존 경로: 새 연결 TLS 0.08초 포함
        old = self.send_at[0] + self.srv.off + 0.08 + 0.02 + 0.15
        self.assertLess(new, old)
        self.assertLessEqual(new, T + 0.25)

    def test_success_stops_rest(self):
        r = self.sgo(ins_kw=dict(script={3: ("ok", 0.05)}))
        self.assertEqual(r[0], "sent")
        self.assertEqual(len(self.ins.fires), 4)
        self.send.assert_not_called()
        self.check_invariants()

    def test_all_early_reserve(self):
        r = self.sgo(srv_kw={"open_at": T + 0.6}, sel={"slot": dict(SLOT, num=7)})
        self.assertEqual(r[0], "sent")
        self.assertEqual({p["kind"] for p in self.ins.posts}, {"early"})
        self.assertEqual({p["num"] for p in self.ins.posts}, {"7"})
        self.send.assert_called_once()
        d = {k: v for k, v, _ in parts(self.send.call_args[0][0])}
        self.assertEqual((d["theme_time_num"], d["g-recaptcha-response"]), ("999", "TOK_7"))
        self.check_invariants()

    def test_unknown_no_reserve(self):
        r = self.sgo(ins_kw=dict(script={0: ("raise", 0.05)}))
        self.assertEqual(r[0], "send_error"); self.assertIn("예약 조회", r[1])
        self.send.assert_not_called()
        self.assertEqual(len(self.ins.fires), 1)   # 예외 난 1건뿐
        self.check_invariants()

    def test_unknown_plus_ok(self):
        r = self.sgo(ins_kw=dict(script={4: ("raise", 0.5)}))
        self.assertEqual(r[0], "sent"); self.assertIn("중복", r[1])
        self.assertEqual(self.kinds()[5], "ok")
        self.send.assert_not_called()
        self.check_invariants()

    def test_fail_msg(self):   # 번호가 대상일과 같으면 서버 msg 그대로, 재전송 없음
        r = self.sgo(ins_kw=dict(script={5: ("fail", 0.05)}))
        self.assertEqual(r[0], "sent"); self.assertIn("이미 완료", r[1])
        self.assertEqual(len(self.ins.fires), 6)
        self.send.assert_not_called()
        self.check_invariants()

    def test_fail_wrong_num_resends(self):   # 실패만 왔고 번호가 다르면 실제 번호로 1건
        r = self.sgo(sel={"slot": dict(SLOT, num=7)}, ins_kw=dict(script={5: ("fail", 0.05)}))
        self.assertEqual(r[0], "sent")
        self.send.assert_called_once()
        d = {k: v for k, v, _ in parts(self.send.call_args[0][0])}
        self.assertEqual((d["theme_time_num"], d["g-recaptcha-response"]), ("999", "TOK_7"))
        self.assertEqual(len(self.ins.fires), 6)
        self.assertEqual([k for k, _ in self.notes].count("sending"), 1)
        self.check_invariants()

    def test_fail_plus_unknown_no_resend(self):
        r = self.sgo(sel={"slot": dict(SLOT, num=7)}, ins_kw=dict(script={4: ("raise", 0.5), 5: ("fail", 0.05)}))
        self.assertEqual(r[0], "send_error")
        self.send.assert_not_called()
        self.check_invariants()

    def test_bad_token_then_reserve(self):
        self.sgo(srv_kw={"open_at": T + 0.6}, ins_kw=dict(script={0: ("bad", 0.05)}))
        self.assertEqual(len(self.ins.fires), 1)
        self.send.assert_called_once()
        self.check_invariants()

    def test_token_counts(self):
        for n in range(1, 8):
            with self.subTest(n=n):
                # n=1은 겹쳐 보내기 없이 기존 방식(정각에 열림). n>=2는 열리지 않는 서버로 전송 수만 센다
                r = self.sgo(tokens=TOKS[:n]) if n == 1 else self.sgo(tokens=TOKS[:n], srv_kw={"open_at": T + 100})
                self.assertEqual(len(self.ins.fires), n - 1)
                self.assertEqual(self.send.call_count, 1 if n == 1 else 0)
                self.assertEqual(self.tb.reset.call_count, min(n, 6))   # 7개째 전에는 reset 없이 끝낸다
                self.assertEqual(r[0], "sent" if n == 1 else "timeout")
                if n == 4:   # 앞쪽 시각부터 줄어든다
                    for t, a in zip(self.ins.fires, (-0.4, -0.2, 0.0)):
                        self.assertLess(abs(t + self.offset() - (T + a)), 0.02)
                self.check_invariants()

    def test_token_exc_after_some(self):
        r = self.sgo(tokens=TOKS[:3] + [RuntimeError()])
        self.assertEqual(r[0], "sent")
        self.assertEqual(len(self.ins.fires), 2)
        self.assertTrue([m for m in self.logs if "추가 토큰 발급 중단" in m])

    def test_token_exc_first(self):
        r = self.sgo(tokens=[RuntimeError()])
        self.assertEqual(r[0], "token")
        self.assertEqual(len(self.ins.fires), 0); self.send.assert_not_called()

    def test_dup_tokens(self):
        self.sgo(tokens=["TOK_1", "TOK_1", "TOK_2", "TOK_3", "TOK_3", "TOK_4"])
        self.assertTrue([m for m in self.logs if "토큰 4개" in m])
        self.assertEqual(len(self.ins.fires), 3)
        self.check_invariants()

    def test_late_start_legacy(self):   # T-19에 시작하면 토큰 1개라 기존 방식
        self.sgo(start=T - 19)
        self.assertEqual(len(self.ins.fires), 0)
        self.send.assert_called_once()

    def test_stop_on_non_early(self):
        for act in ("ok", "fail", "raise", "bad"):
            with self.subTest(act=act):
                self.sgo(ins_kw=dict(script={2: (act, 0.05)}))
                self.assertEqual(len(self.ins.fires), 3)
                self.assertEqual(self.send.call_count, 1 if act == "bad" else 0)   # bad만 예비 경로로 1건
                self.check_invariants()

    def test_first_ok_finish(self):
        r = self.sgo(ins_kw=dict(script={0: ("ok", 0.05)}))
        self.assertEqual(r[0], "sent")
        self.assertEqual(len(self.ins.fires), 1); self.send.assert_not_called()
        self.assertEqual(len([t for t, _ in self.srv.calls if t >= self.ins.fires[0]]), 1)   # 대조 fetch 1회

    def test_weekday_off(self):
        self.go(tokens=TOKS)
        self.assertEqual(len(self.ins.fires), 0)
        self.tb.reset.assert_not_called(); self.send.assert_called_once()

    def test_num_mismatch(self):
        r = self.sgo(sel={"slot": dict(SLOT, num=7)})
        self.assertIn("다릅니다", r[1])
        r = self.sgo()
        self.assertNotIn("경고", r[1])

    def test_double_ok(self):
        r = self.sgo(srv_kw={"open_at": T - 0.5}, ins_kw=dict(down=0.2, allow_dup=True))
        self.assertIn("중복", r[1])
        self.assertGreaterEqual(len([p for p in self.ins.posts if p["kind"] == "ok"]), 2)

    def test_cancel_before_stagger(self):
        r = self.sgo(hooks=[(T - 1.5, lambda: self.cancel.set())])
        self.assertEqual(r[0], "cancelled")
        self.assertEqual(len(self.ins.fires), 0)
        self.assertNotIn("sending", [k for k, _ in self.notes])
        self.assertEqual(self.close.call_count, 1)

    def test_cancel_before_tokens_done(self):
        r = self.sgo(hooks=[(T - 30, lambda: self.cancel.set())])
        self.assertEqual(r[0], "cancelled")
        self.assertEqual(len(self.ins.fires), 0)

    def test_cancel_after_start(self):
        r = self.sgo(srv_kw={"open_at": T + 100},
                     ins_kw=dict(after_fire=lambda seq: self.cancel.set() if seq == 1 else None))
        self.assertNotEqual(r[0], "cancelled")
        self.assertEqual(len(self.ins.fires), 6)
        self.assertIn("sending", [k for k, _ in self.notes])

    def test_lanes_reused(self):
        self.sgo()
        lanes = self.ins.lanes
        first = min(self.ins.fires)
        self.assertTrue(all(ln.made < first for ln in lanes))
        self.assertIs(self.ins.posts[0]["lane"], lanes[0])
        sl = [p["lane"] for p in self.posts()]
        self.assertEqual(len(set(map(id, sl))), len(sl))
        self.assertTrue(all(x in lanes for x in sl))

    def test_stagger_logs(self):
        self.sgo()
        pat = re.compile(r"겹쳐 전송 \d/\d: T[+-]\d\.\d{3}초 전송, 왕복 \d\.\d{3}초, (성공|오픈 전|토큰 오류|실패|접수 불명)")
        self.assertEqual(len([m for m in self.logs if pat.search(m)]), len(self.posts()))

    def test_warm_stall_stops_burst(self):   # lane0 warm이 2초 막히면 겹쳐 보내기를 멈추고 예비 경로로
        n = {"i": 0}

        def w(ln):
            n["i"] += 1   # 1번째 = run_stagger의 lane0
            ln.ins.c.t += 2.0 if n["i"] == 1 else 0.05
        with mock.patch.object(FakeLane, "warm", w):
            r = self.sgo(ins_kw=dict(allow_dup=True))
        self.assertEqual(self.posts(), [])
        self.assertTrue([m for m in self.logs if "전송 계획 시각을 지나" in m])
        self.send.assert_called_once()
        self.check_invariants()

    def test_clock_err_disables(self):
        with mock.patch.object(rw, "STAGGER_MAX_ERR", -1):
            self.sgo()
        self.assertTrue([m for m in self.logs if "서버 시각 오차가 커서" in m])
        self.assertEqual(len(self.ins.fires), 0)
        self.send.assert_called_once()
        self.check_invariants()

    def test_warm_fail_still_sends(self):   # warm이 실패해도 겹쳐 보내기는 간다(전송 때 새로 연결)
        with mock.patch.object(FakeLane, "warm", side_effect=requests.ConnectionError()):
            r = self.sgo()
        self.assertTrue([m for m in self.logs if "연결 준비 실패" in m])
        self.assertEqual(len(self.ins.fires), 6)
        self.assertEqual(r[0], "sent")
        self.send.assert_not_called()
        self.check_invariants()

    def test_fire_exc_unknown(self):
        orig = FakeIns.fire
        def f(ins, fn):
            if ins.n == 1: ins.n += 1; raise RuntimeError()
            orig(ins, fn)
        with mock.patch.object(FakeIns, "fire", f):
            r = self.sgo(srv_kw={"open_at": T + 10})
        self.assertNotEqual(r[0], "cancelled")   # 예외가 run_wait 밖으로 새지 않는다
        self.assertTrue([m for m in self.logs if "접수 불명" in m])

    def test_no_response_cap(self):
        r = self.sgo(srv_kw={"open_at": T + 10}, ins_kw=dict(script={1: ("ok", 100)}))
        self.assertEqual(r[0], "send_error"); self.assertIn("응답 없음", r[1])
        self.send.assert_not_called()


try:
    import tkinter as tk
    import app
    _root = tk.Tk(); _root.withdraw()
except Exception:
    _root = None


@unittest.skipIf(_root is None, "Tk 생성 실패")
class TestAppWait(unittest.TestCase):
    ZS = [{"num": "10", "name": "홍대"}, {"num": "26", "name": "에버랜드"}]

    def setUp(self):
        import app
        self.app_mod = app
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.dir = pathlib.Path(d.name)
        for obj, name, val in ((rw, "SLOTS_FILE", self.dir / "slots.json"), (app, "WAIT_LOG", self.dir / "wait.log"),
                               (app, "PROFILE_FILE", self.dir / "profile.json")):
            pt = mock.patch.object(obj, name, val); pt.start(); self.addCleanup(pt.stop)   # App 생성 전에 걸어야 __init__ 로그·프로필도 격리된다
        with mock.patch.object(api, "zizums", return_value=self.ZS):
            self.a = app.App(_root)
        self.a.set_busy(False)   # 초기 zizums 로딩의 busy 해제(mainloop이 없어 poll이 안 돈다)
        self.a.zizums = self.ZS
        self.a.themes = [{"info_name": "테마", "info_num": 3, "theme_num": 56, "doing": 14}]
        self.a.cb_t["values"] = ["테마"]; self.a.cb_t.current(0)
        self.a.theme_name = "테마"

    def tearDown(self):
        self.a.waiting = False
        for w in _root.winfo_children():
            w.destroy()

    def dates(self, zi):
        self.a.cb_z["values"] = ["홍대", "에버랜드"]; self.a.cb_z.current(zi)
        today = dt.date.today()
        self.a.fill_dates({"data": {"name": "테마", "memo": ""}, "calendarData": {"today": today.isoformat()}})
        return list(self.a.cb_d["values"])

    def ready(self):
        self.dates(0)
        self.a.cb_d.current(len(self.a.dates))
        self.a.slot = {"num": 1, "hh": "20", "mm": "00", "enable": "Y",
                       "rec": self.a.wait_item["target"] - dt.timedelta(days=7)}
        self.a.by_person = []; self.a.v_price.set("62000")
        self.a.v_name.set("홍길동"); self.a.v_mobile.set("010-0000-0000"); self.a.v_agree.set(True)

    def test_smoke(self):
        self.assertTrue(self.a.btn_cancel.instate(["disabled"]))

    def test_everland_no_wait_item(self):
        self.assertFalse([v for v in self.dates(1) if "오픈 대기" in v])
        self.assertIsNone(self.a.wait_item)
        self.assertTrue([v for v in self.dates(0) if "오픈 대기" in v])

    def test_target_date_listed_once(self):
        vals = self.dates(0); tgt = self.a.wait_item["target"].isoformat()
        self.assertEqual(sum(tgt in v for v in vals), 1)
        self.assertNotIn(self.a.wait_item["target"], self.a.dates)

    def test_confirm_no_starts_nothing(self):
        self.ready()
        with mock.patch.object(self.app_mod.captcha, "chrome_exe", return_value="x"), \
                mock.patch.object(self.app_mod.messagebox, "askyesno", return_value=False), \
                mock.patch.object(self.app_mod.reserve_wait, "run_wait") as rwm, \
                mock.patch.object(self.app_mod.threading, "Thread") as th, \
                mock.patch.object(self.app_mod, "save_profile") as sp:
            self.a.on_wait()
        rwm.assert_not_called(); th.assert_not_called(); sp.assert_not_called()
        self.assertFalse(self.a.waiting)

    def test_waiting_blocks_and_close(self):
        self.ready()
        blocker = lambda req, T, log, cancel, notify=None, **kw: (cancel.wait(5), ("cancelled", "x"))[1]
        am = self.app_mod
        with mock.patch.object(am.captcha, "chrome_exe", return_value="x"), \
                mock.patch.object(am.messagebox, "askyesno", return_value=True), \
                mock.patch.object(am.reserve_wait, "run_wait", side_effect=blocker), \
                mock.patch.object(am, "save_profile"):
            self.a.on_wait()
        self.assertTrue(self.a.busy and self.a.waiting)
        with mock.patch.object(am.reserve, "make_request") as mr, mock.patch.object(self.a, "run_bg") as rb:
            self.a.on_reserve(); self.a.on_wait()
        # 선택 위젯은 busy로 잠겨 on_zizum을 사용자가 부를 수 없다(on_zizum 자체에는 busy 가드가 없다)
        self.assertTrue(all(str(w.cget('state')) == 'disabled' for w in (self.a.cb_z, self.a.cb_t, self.a.cb_d, self.a.lb)))
        mr.assert_not_called(); rb.assert_not_called()
        with mock.patch.object(am.messagebox, "askyesno", return_value=False), \
                mock.patch.object(self.a.root, "destroy") as d, mock.patch.object(am.captcha, "free_port") as fp:
            self.a.on_close()
        d.assert_not_called(); fp.assert_not_called(); self.assertFalse(self.a.cancel.is_set())
        with mock.patch.object(am.messagebox, "askyesno", return_value=True), \
                mock.patch.object(self.a.root, "destroy") as d, mock.patch.object(am.captcha, "free_port") as fp:
            self.a.on_close()
        d.assert_called_once(); fp.assert_called_once(); self.assertTrue(self.a.cancel.is_set())

    def test_wait_passes_stagger(self):
        self.ready()
        am = self.app_mod
        tgt = self.a.wait_item["target"]; rec = self.a.slot["rec"]
        for deleted in (False, True):
            with self.subTest(deleted=deleted):
                if deleted:   # 저장 파일이 사라져도 슬롯을 고를 때 잡은 번호로 대기가 시작된다
                    rw.SLOTS_FILE.unlink(missing_ok=True)
                with mock.patch.object(am.captcha, "chrome_exe", return_value="x"), \
                        mock.patch.object(am.messagebox, "askyesno", return_value=True) as ay, \
                        mock.patch.object(am.reserve_wait, "run_wait", return_value=("cancelled", "x")) as rwm, \
                        mock.patch.object(self.a, "run_bg") as rb, mock.patch.object(am, "save_profile"):
                    self.a.on_wait()
                    rb.call_args[0][0]()
                self.assertTrue(rwm.call_args[1]["stagger"])
                msg = ay.call_args[0][1]
                for want in (rec.isoformat(), "기록", "번호 1", "겹쳐"):
                    self.assertIn(want, msg)
                req = rwm.call_args[0][0]
                self.assertEqual((req["theme_time_num"], req["rev_days"]), ("1", tgt.isoformat()))
                self.a.waiting = False

    def test_fetch_times_records(self):
        am = self.app_mod
        z, t, day = {"num": "10"}, {"theme_num": 56}, "2026-12-07"
        ok = {"status": True, "data": [{"hh": "20", "mm": "00", "num": 5, "enable": "Y"}]}
        with mock.patch.object(am.api, "proc", return_value=ok):
            self.assertIs(am.fetch_times(z, t, day), ok)
        self.assertEqual(rw.load_slots(), {"10": {"56": {day: {"20:00": 5}}}})
        with mock.patch.object(am.api, "proc", return_value={"status": False, "data": ok["data"]}):
            am.fetch_times(z, t, "2026-12-14")
        self.assertNotIn("2026-12-14", rw.load_slots()["10"]["56"])
        with mock.patch.object(rw, "SLOTS_FILE", self.dir / "nodir" / "s.json"), \
                mock.patch.object(am.api, "proc", return_value=ok):
            self.assertIs(am.fetch_times(z, t, day), ok)   # 저장 실패해도 결과는 돌려준다

    def test_wait_no_record(self):
        self.dates(0)
        self.a.cb_d.current(len(self.a.dates))
        am = self.app_mod
        with mock.patch.object(am.api, "proc") as pr:
            self.a.on_date()
        pr.assert_not_called()
        self.assertEqual(self.a.status.cget("text"), am.NO_REC)
        self.assertEqual((self.a.lb.size(), self.a.slots, self.a.slot), (0, [], None))
        with mock.patch.object(am.messagebox, "showwarning") as sw, \
                mock.patch.object(am.reserve_wait, "run_wait") as rwm:
            self.a.on_wait()
        sw.assert_called_once(); rwm.assert_not_called()

    def test_wait_manual_time(self):
        am = self.app_mod
        self.dates(0)
        self.a.cb_d.current(0)   # 일반 날짜에서는 직접 입력을 막는다
        self.a.v_manual.set("18:40")
        with mock.patch.object(am.messagebox, "showwarning") as sw:
            self.a.on_manual()
        sw.assert_called_once(); self.assertIsNone(self.a.slot)
        self.a.cb_d.current(len(self.a.dates))
        for bad in ("1840x", "25:00", ""):
            self.a.v_manual.set(bad)
            with mock.patch.object(am.messagebox, "showwarning") as sw:
                self.a.on_manual()
            sw.assert_called_once(); self.assertIsNone(self.a.slot)
        self.a.v_manual.set("1840")
        self.a.on_manual()
        self.assertEqual((self.a.slot["hh"], self.a.slot["mm"], self.a.slot["rec"]), ("18", "40", None))
        self.a.v_price.set("62000")
        self.a.v_name.set("홍길동"); self.a.v_mobile.set("010-0000-0000"); self.a.v_agree.set(True)
        with mock.patch.object(am.captcha, "chrome_exe", return_value="x"), \
                mock.patch.object(am.messagebox, "askyesno", return_value=True) as ay, \
                mock.patch.object(am.reserve_wait, "run_wait", return_value=("cancelled", "x")) as rwm, \
                mock.patch.object(self.a, "run_bg") as rb, mock.patch.object(am, "save_profile"):
            self.a.on_wait()
            rb.call_args[0][0]()
        self.assertFalse(rwm.call_args[1]["stagger"])   # 번호를 모르니 오픈 확인 후 1회
        req = rwm.call_args[0][0]
        self.assertEqual((req["rev_time"], req["theme_time_num"], req["rev_days"]),
                         ("18:40", "", self.a.wait_item["target"].isoformat()))
        self.assertIn("기록 없음", ay.call_args[0][1]); self.assertNotIn("겹쳐 보냅니다", ay.call_args[0][1])
        self.a.waiting = False

    def test_wait_times_from_record(self):
        self.dates(0)
        self.a.cb_d.current(len(self.a.dates))
        am = self.app_mod
        tgt = self.a.wait_item["target"]
        d7, d14 = tgt - dt.timedelta(days=7), tgt - dt.timedelta(days=14)
        sl = lambda hh, n: {"hh": hh, "mm": "00", "num": n}
        rw.save_slots("10", 56, d14.isoformat(), [sl("19", 4), sl("20", 3)])
        rw.save_slots("10", 56, d7.isoformat(), [sl("20", 5)])
        rw.save_slots("10", 56, (tgt - dt.timedelta(days=1)).isoformat(), [sl("20", 9)])   # 다른 요일
        with mock.patch.object(am.api, "proc") as pr, mock.patch.object(am.api, "prices") as pc, \
                mock.patch.object(self.a, "run_bg") as rb:
            self.a.on_date()
            self.assertEqual(self.a.lb.size(), 2)   # 19:00(14일 전), 20:00(7일 전)
            self.a.lb.selection_set(1)
            self.a.on_slot()
            rb.call_args[0][0]()
        pr.assert_not_called()
        self.assertEqual((self.a.slot["num"], self.a.slot["rec"]), (5, d7))
        z, t, day, slot = pc.call_args[0]
        self.assertEqual((day, slot["theme_time_num"], slot["time"]), (d7.isoformat(), 5, "20:00"))

    def test_log_file(self):
        am = self.app_mod
        am.WAIT_LOG.unlink(missing_ok=True)   # 3.9(Tk 8.5)는 App 생성 때 경고 줄이 먼저 들어간다
        self.a.log("첫째"); self.a.log("둘째")
        lines = am.WAIT_LOG.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertRegex(lines[0], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} 첫째$")
        with mock.patch.object(am, "WAIT_LOG", self.dir / "nodir" / "w.log"):
            n = self.a.q.qsize()
            self.a.log("실패해도 앱은 산다")   # 예외가 새지 않고 화면 큐에는 들어간다
            self.assertEqual(self.a.q.qsize(), n + 1)

    def test_refresh_levels(self):
        a = self.a
        with mock.patch.object(a, "on_date") as od, mock.patch.object(a, "on_theme") as ot, \
             mock.patch.object(a, "on_zizum") as oz, mock.patch.object(a, "run_bg") as rb:
            a.cb_d["values"] = ["d"]; a.cb_d.current(0); a.on_refresh()        # 날짜까지 골랐으면 시간표만
            a.cb_d.set(""); a.on_refresh()                                       # 테마까지면 날짜부터
            a.cb_t.set(""); a.cb_z["values"] = ["z"]; a.cb_z.current(0); a.on_refresh()
            a.cb_z.set(""); a.on_refresh()                                       # 아무것도 없으면 지점 목록
        self.assertEqual((od.call_count, ot.call_count, oz.call_count), (1, 1, 1))
        rb.assert_called_once()
        self.assertIs(rb.call_args[0][0], api.zizums)



class TestCollectSlots(unittest.TestCase):
    def test_saves_open_days_of_every_theme(self):
        import app
        today = dt.date(2026, 12, 14)
        def proc(t, **k):
            if t == "get_theme_info_list":
                return {"status": True, "data": [{"theme_num": 70 + int(k["zizum_num"]), "doing": 2}]}
            if k["date"] == "2026-12-15" and k["zizumNum"] == "2":   # 안 열린 날
                return {"status": False, "msg": "예약 가능 한 날짜가 아닙니다."}
            return {"status": True, "data": [{"num": 5, "hh": "10", "mm": "15", "enable": "Y"}]}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(rw, "SLOTS_FILE", pathlib.Path(d) / "s.json"), \
                mock.patch.object(api, "proc", side_effect=proc):
            n = app.collect_slots([{"num": "1"}, {"num": "2"}], today)
            s = rw.load_slots()
        self.assertEqual(n, 3)
        self.assertEqual(sorted(s["1"]["71"]), ["2026-12-14", "2026-12-15"])
        self.assertEqual(sorted(s["2"]["72"]), ["2026-12-14"])
        self.assertEqual(s["1"]["71"]["2026-12-14"], {"10:15": 5})


class TestInstances(unittest.TestCase):
    def test_each_window_gets_own_port_and_profile(self):
        import captcha
        saved = captcha.PORT, captcha.PROFILE
        held = []
        try:
            with mock.patch.object(captcha, "CLAIM_PORT", 29223):
                for want in range(3):
                    s, i = captcha.claim_instance(); held.append(s)
                    self.assertEqual(i, want)
                    self.assertEqual(captcha.PORT, captcha.BASE_PORT + want)
                    self.assertEqual(captcha.PROFILE, captcha.BASE_PROFILE + (str(want + 1) if want else ""))
                held.pop(0).close()   # 첫 창이 닫히면 그 번호를 다시 쓴다
                s, i = captcha.claim_instance(); held.append(s)
                self.assertEqual(i, 0)
        finally:
            for s in held:
                s.close()
            captcha.PORT, captcha.PROFILE = saved


class TestChallengeClick(unittest.TestCase):
    def box(self, shown):
        import captcha
        anchor = mock.Mock(**{"get_attribute.return_value": "https://www.google.com/recaptcha/api2/anchor?k=x"})
        chal = mock.Mock(**{"get_attribute.return_value": "https://www.google.com/recaptcha/api2/bframe?k=x",
                            "is_displayed.return_value": shown})
        cb = mock.Mock(**{"is_displayed.return_value": True, "is_enabled.return_value": True})
        d = mock.Mock()
        d.find_elements.side_effect = lambda by, sel: [anchor, chal] if sel == "iframe" else []
        tb = object.__new__(captcha.TokenBox); tb.d, tb.verbose = d, False
        tb._find_checkbox = mock.Mock(side_effect=[None, cb])   # 메인 문서엔 없고 anchor 안에 있다
        return tb, d, cb

    def test_no_click_while_picture_open(self):
        tb, d, cb = self.box(True)
        self.assertFalse(tb.try_click_recaptcha())
        cb.click.assert_not_called(); d.switch_to.frame.assert_not_called()

    def test_clicks_anchor_when_closed_and_skips_bframe(self):
        tb, d, cb = self.box(False)
        self.assertTrue(tb.try_click_recaptcha())
        cb.click.assert_called_once()
        self.assertTrue(all("anchor" in c.args[0].get_attribute() for c in d.switch_to.frame.call_args_list))

if __name__ == "__main__":
    unittest.main()
