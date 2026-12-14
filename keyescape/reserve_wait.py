"""예약 대기: 오픈 시각까지 기다렸다가 열리면 자동으로 예약 1회. tkinter를 import하지 않는다."""
import datetime as dt
import email.utils
import json
import pathlib
import re
import threading
import time

import requests

import reserve
import api

KST = dt.timezone(dt.timedelta(hours=9))   # PC 타임존 무관
# 지점 num(str) -> 오픈 "HH:MM". 출처: reservation.php "지점별 예약 오픈 시간" 공지(2026-12-14 대조). 표가 바뀌면 이 줄만 고친다. 없는 지점(에버랜드 26, movie)은 대기 불가.
OPEN_TIMES = {"31": "09:30", "14": "10:00", "16": "10:00", "19": "10:00", "20": "10:00",
              "18": "10:30", "23": "11:00", "22": "11:30", "3": "18:00", "9": "18:00",
              "7": "18:00", "10": "20:00"}
POLL_BEFORE, POLL_AFTER, POLL_GAP = 2.0, 15.0, 0.1   # T-2~T+2는 0.1초 격자, T+2~T+15는 0.25초
POLL_FINE, POLL_GAP2 = 2.0, 0.25
MAX_POLLS, POLL_LIVE = 100, 8          # 총 조회 상한(격자 93틱보다 큼) / 진행 중 조회 상한
SCAN_TIMEOUT, SCAN_STEP = 5.0, 0.02    # T 이후 조회의 읽기 제한 / 자는 동안 응답 확인 주기
TOKEN_LEAD, ALERT_LEAD, LAST_SYNC_LEAD = 100, 120, 10   # T-100에 토큰 시작: 그림 문제 풀 시간 ~75초, 첫 토큰도 전송 때 110초 미만
TOKEN_MAX_AGE = 110
SYNC_BURST, SYNC_SPACING, SYNC_EVERY = 7, 0.2, 600
OFFSET_WARN = 2.0
POLL_TIMEOUT, SYNC_TIMEOUT = 2.0, 5.0
FETCH_ERR = (requests.RequestException, ValueError)
TOKEN_GOAL, TOKEN_CUTOFF = 7, 25        # 겹쳐 6 + 예비 1 / 토큰 마감 T-25
STAGGER_AT = (-1.0, -0.8, -0.6, -0.4, -0.2, 0.0)   # 서버 시각 기준 전송 시각. 토큰이 적으면 앞쪽부터 줄인다
STAGGER_MAX, STAGGER_GAP = len(STAGGER_AT), 0.2    # 지각 기준: 계획 시각 + GAP/2
WARM_LEAD, STAGGER_MAX_ERR = 1.0, 0.3
SLOTS_FILE = pathlib.Path.home() / ".keyescape_slots.json"
_SLOTS_LOCK = threading.Lock()   # 시작 시 일괄 조회와 화면 조회가 동시에 저장해도 서로 덮어쓰지 않게
INS_TIMEOUT, INS_WAIT, COLLECT_STEP = (3, 10), 15.0, 0.005
LABEL = {"ok": "성공", "early": "오픈 전", "bad_token": "토큰 오류", "fail": "실패", "unknown": "접수 불명"}
DUP_WARN = "경고: 중복 예약 가능 — 예약 조회 페이지에서 즉시 확인하고 필요하면 취소하세요"
_thread = lambda fn: threading.Thread(target=fn, daemon=True).start()


def open_time(zizum_num):
    return OPEN_TIMES.get(str(zizum_num))


def next_open(hhmm, now_epoch):
    n = dt.datetime.fromtimestamp(now_epoch, KST)
    h, m = hhmm.split(":")
    t = n.replace(hour=int(h), minute=int(m), second=0, microsecond=0)
    if n >= t:
        t += dt.timedelta(days=1)
    return t.timestamp()


def target_date(T_epoch, doing):
    return dt.datetime.fromtimestamp(T_epoch, KST).date() + dt.timedelta(days=doing - 1)


def load_slots():
    try:
        d = json.loads(SLOTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def save_slots(zizum, theme, day, data):
    """시간표 응답 data의 번호를 누적 저장한다(같은 날짜는 덮어씀). 원자적 쓰기. 실패하면 False"""
    m = {}
    for s in data if isinstance(data, list) else []:
        try:
            m["%02d:%02d" % (int(s["hh"]), int(s["mm"]))] = int(s["num"])
        except (KeyError, TypeError, ValueError):
            continue
    if not m:
        return False
    try:
        with _SLOTS_LOCK:
            return _save_slots(zizum, theme, day, m)
    except Exception:   # 저장 실패로 앱이 죽지 않게 한다(깨진 구조의 AttributeError 포함)
        return False


def _save_slots(zizum, theme, day, m):
    d = load_slots()
    d.setdefault(str(zizum), {}).setdefault(str(theme), {})[day] = m
    tmp = SLOTS_FILE.with_name(SLOTS_FILE.name + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    tmp.replace(SLOTS_FILE)
    return True


def same_weekday(slots, zizum, theme, target):
    """대상일 이전의 같은 요일 기록에서 HH:MM별 가장 최근 (날짜, 번호). 없으면 {}"""
    z = slots.get(str(zizum)) if isinstance(slots, dict) else None
    days = z.get(str(theme)) if isinstance(z, dict) else None
    out = {}
    for k in sorted(days) if isinstance(days, dict) else []:   # ISO 문자열 정렬 = 날짜순
        try:
            d = dt.date.fromisoformat(k)
        except ValueError:
            continue
        m = days[k]
        if d.weekday() != target.weekday() or d >= target or not isinstance(m, dict):
            continue
        for hm, n in m.items():
            if re.fullmatch(r"\d\d:\d\d", str(hm)) and isinstance(n, int):
                out[hm] = (d, n)   # 날짜순이라 최근 기록이 덮어쓴다
    return out


def parse_open_msg(msg):
    m = re.search(r"예약오픈시간\s*:\s*(\d{1,2}):(\d{2})", msg or "")
    return "%02d:%02d" % (int(m.group(1)), int(m.group(2))) if m else None


def match_slot(data, hhmm):
    if isinstance(data, list):
        for s in data:
            try:
                hm = "%02d:%02d" % (int(s["hh"]), int(s["mm"]))
            except (KeyError, TypeError, ValueError):
                continue   # 깨진 슬롯만 건너뛴다
            if hm == hhmm:
                return s
    return None


def estimate_offset(samples):  # samples: [(t0, t1, D)] -> (오프셋, ±오차) | None
    lo = max(d - t1 for t0, t1, d in samples)
    hi = min(d + 1 - t0 for t0, t1, d in samples)
    return None if lo > hi else ((lo + hi) / 2, (hi - lo) / 2)


class ServerClock:
    def __init__(self, now=time.time):
        self._now = now
        self.samples, self.offset, self.err, self.rtt = [], 0.0, None, 0.15

    def add(self, t0, t1, d):
        self.samples = [s for s in self.samples if t1 - s[1] < 3600] + [(t0, t1, d)]
        est = estimate_offset(self.samples)
        if est is None:  # PC 시계 점프 등으로 교집합이 빔 -> 새 샘플만 남긴다
            self.samples = [(t0, t1, d)]
            est = estimate_offset(self.samples)
        self.offset, self.err = est
        self.rtt = max(b - a for a, b, _ in self.samples[-10:])

    def now(self):
        return self._now() + self.offset


def _time_query(req):
    return {"t": "get_theme_time", "date": req["rev_days"],
            "zizumNum": req["zizum_num"], "themeNum": req["theme_num"]}


def unknown_msg(why):
    return ("전송 중 오류(%s). 접수 여부를 알 수 없습니다. "
            "다시 시도하기 전에 예약 조회 페이지를 꼭 확인하세요." % why)


def classify(code, text):
    """ins_rev 응답 분류. kind: ok, early, bad_token, fail, unknown"""
    if code >= 500:
        return ("unknown", "HTTP %d" % code)
    try:
        j = json.loads(text.strip(" \t\r\n\ufeff"))   # 실응답은 앞에 줄바꿈이 붙는다
    except ValueError:
        return ("unknown", "JSON 아님")
    if not isinstance(j, dict):
        return ("unknown", "형식 오류")
    if j.get("status"):
        return ("ok", "")
    msg = str(j.get("msg") or "")
    if parse_open_msg(msg):
        return ("early", "")
    if "올바르지 않은 접근" in msg:
        return ("bad_token", "")
    return ("fail", msg)


class Lane:
    """ins_rev 전용 keep-alive 연결 1개. 전송 시점에 Session을 새로 만들지 않는다."""
    # shortcut: Session을 닫지 않는다. 대기 1건에 4개뿐이라 GC에 맡긴다.
    def __init__(self, req):
        self.s, self.q = requests.Session(), _time_query(req)

    def warm(self):
        self.s.post(api.BASE + "/controller/run_proc.php", data=self.q, headers=api.UA, timeout=POLL_TIMEOUT)

    def post(self, prep):
        r = self.s.send(prep, timeout=INS_TIMEOUT)   # send_ins_rev와 같이 쿠키 없이 보낸다
        return r.status_code, r.text


def make_fetch(req, now=time.time):
    sess = requests.Session()   # keep-alive 재사용
    data = _time_query(req)

    def fetch(timeout):
        t0 = now()
        r = sess.post(api.BASE + "/controller/run_proc.php", data=data, headers=api.UA, timeout=timeout)
        t1 = now()
        h = r.headers.get("Date")
        try:   # 깨진 Date: 3.12는 ValueError, 3.9는 TypeError
            d = email.utils.parsedate_to_datetime(h).timestamp() if h else None
        except (TypeError, ValueError):
            d = None
        return r.json(), t0, t1, d
    return fetch


class _End(Exception):
    def __init__(self, kind, text):
        self.res = (kind, text)


def run_wait(req, open_at, log, cancel, notify=lambda kind, val: None, *,
             now=time.time, sleep=None, fetch=None,
             open_tb=reserve.LogTokenBox, send=reserve.send_ins_rev, close=reserve.close_chrome,
             spawn=_thread, stagger=False, open_lane=Lane, fire=_thread, poll_fire=_thread):
    """반환 (kind, text). kind: sent, send_error, closed, no_slot, timeout, token, missed,
    cancelled, already_open, no_open_time"""
    hhmm = open_time(req["zizum_num"])
    if hhmm is None:
        return ("no_open_time", "오픈 시각을 알 수 없어 예약 대기 불가")
    T = open_at
    if now() > T + POLL_AFTER:
        return ("missed", "오픈 시각을 놓쳤습니다")
    nap = sleep or time.sleep   # 전송 시작 뒤 취소를 무시하는 잠(실전: time.sleep, 테스트: FakeClock)
    sleep = sleep or cancel.wait
    fetch = fetch or make_fetch(req, now)
    clock = ServerClock(now)
    box, done = {"toks": []}, threading.Event()   # toks: [(tok, at)] 워커가 append만 한다
    used, hot = set(), [False]                    # hot: sending 알림 뒤(취소 무시)
    last_sync = [0.0]

    def sync(n):
        first, got = None, 0
        for i in range(n):
            s = now()
            try:
                j, t0, t1, d = fetch(SYNC_TIMEOUT)
            except FETCH_ERR:
                j = None
            else:
                if first is None and isinstance(j, dict):
                    first = j
                if d is not None:
                    clock.add(t0, t1, d); got += 1
            if i < n - 1 and sleep(max(0.0, s + SYNC_SPACING - now())):
                raise _End("cancelled", "대기를 취소했습니다")
        last_sync[0] = now()
        if got:
            log("서버 시각 차이 %+.2f초 (±%.2f)" % (clock.offset, clock.err))
            notify("offset", clock.offset)
            if abs(clock.offset) > OFFSET_WARN:
                log("경고: PC 시계가 서버와 %.1f초 넘게 다릅니다" % abs(clock.offset))
        else:
            log("서버 시각 동기화 실패 — 이전 값 유지")
        return first

    def chk():
        if cancel.is_set():
            raise _End("cancelled", "대기를 취소했습니다")
        if "err" in box:
            raise _End("token", "토큰 발급 실패(%s)" % box["err"])
        if clock.now() > T + POLL_AFTER:
            raise _End("missed", "오픈 시각을 놓쳤습니다")

    def until(t):
        while True:
            chk()
            if clock.now() >= t:
                return
            if sleep(min(1.0, t - clock.now())):
                raise _End("cancelled", "대기를 취소했습니다")
            if now() - last_sync[0] > SYNC_EVERY and t - clock.now() > 130:
                sync(1)

    def precheck(r, strict):
        nonlocal T, hhmm
        if not r:
            return
        if r.get("status"):
            raise _End("already_open", "대상 날짜가 이미 열려 있습니다. 즉시 예약을 이용하세요.")
        m = parse_open_msg(r.get("msg"))
        if m is None:
            if strict:
                log("경고: 서버 응답에서 오픈 시각을 확인하지 못했습니다")
        elif m != hhmm:
            d = dt.datetime.fromtimestamp(T, KST).replace(hour=int(m[:2]), minute=int(m[3:]))
            log("경고: 서버 오픈 시각 %s이(가) 설정값 %s와 다릅니다. 서버 값을 따릅니다" % (m, hhmm))
            hhmm, T = m, d.timestamp()
            notify("T", T)

    def token_worker():
        quiet = lambda m: None if done.is_set() else log(m)  # 정리 후 token() 루프 로그 폭주 방지
        toks = box["toks"]
        try:
            tb = open_tb(quiet); box["tb"] = tb
            if done.is_set():
                close(tb); return   # shortcut: 정리와 경합한 크롬, 드문 경우라 여기서만 처리(close가 드물게 2회 호출될 수 있음, 무해)
            for i in range(TOKEN_GOAL + 3):   # 같은 값이 계속 나와도 끝나도록 시도 상한
                if i:
                    if not stagger or len(toks) >= TOKEN_GOAL or done.is_set() or clock.now() >= T - TOKEN_CUTOFF:
                        break
                    tb.reset()
                end = T - TOKEN_CUTOFF if toks else T + POLL_AFTER + 1   # 첫 토큰은 T+16까지
                tok = tb.token(timeout=max(1, end - clock.now()))
                if not tok:
                    break
                if any(tok == t for t, _ in toks):
                    continue   # 중복 값은 세지 않는다
                toks.append((tok, now()))
        except Exception as e:
            if toks:
                quiet("추가 토큰 발급 중단(%s)" % type(e).__name__)
            else:
                box["err"] = type(e).__name__

    def snooze(s):   # 조회 루프·늦은 토큰 대기용: 전송 시작 뒤에는 취소를 무시한다
        if hot[0]:
            nap(max(0.0, s)); return False
        return sleep(s)

    def pick():   # 가장 오래된 미사용 토큰. 110초 넘은 토큰은 건너뛴다
        for tok, at in list(box["toks"]):
            if tok not in used and now() - at <= TOKEN_MAX_AGE:
                used.add(tok); return tok, at
        return None

    def launch(lane, prep, res, i):
        t0 = clock.now()   # 보낸 시각은 메인에서 잰다(테스트 결정성)

        def job():
            try:
                code, text = lane.post(prep); c = classify(code, text)
            except Exception as e:   # 연결 단계 실패 포함: 접수 불명
                code, text, c = 0, "", ("unknown", type(e).__name__)
            res.append((i, t0, clock.now() - t0, c, code, text))
        try:
            fire(job)
        except Exception as e:   # 시작 실패: 접수 불명으로 기록
            res.append((i, t0, 0.0, ("unknown", type(e).__name__), 0, ""))

    def collect(res, n):
        end = clock.now() + INS_WAIT
        while len(res) < n and clock.now() < end:
            nap(COLLECT_STEP)
        return sorted(list(res))   # 복사본: 늦은 스레드 append와 경합 방지

    def fmt(g):
        return "[HTTP %d]\n%s" % (g[4], reserve.unescape(g[5]))

    def slot_now():   # 대상일 시간표에서 고른 시각의 슬롯. 실패하면 None
        try:
            r = fetch(POLL_TIMEOUT)[0]
        except FETCH_ERR:
            return None
        return match_slot(r.get("data"), req["rev_time"]) if isinstance(r, dict) else None

    def finish(g, n_ok, n_unknown):
        warn = [DUP_WARN] if n_ok > 1 or n_unknown else []
        s = slot_now()
        if s is None or "num" not in s:
            warn.append("경고: 대상일 시간표 번호를 대조하지 못했습니다 — 예약 시각을 확인하세요")
        elif str(s["num"]) != req["theme_time_num"]:
            warn.append("경고: 보낸 시간표 번호가 대상일 %s의 번호와 다릅니다 — 예약 시각을 꼭 확인하세요" % req["rev_days"])
        for w in warn:
            log(w)
        return ("sent", "\n".join(warn + [fmt(g)]))

    def prep_stagger():   # T-25: 확보된 토큰 수로 건수를 정하고 연결을 만든다
        n = len(box["toks"])
        k = min(n - 1, STAGGER_MAX)   # 1개는 예비 경로용으로 남긴다
        if k < 1:
            log("토큰 %d개 — 겹쳐 보내기 없이 기존 방식" % n); return None
        log("토큰 %d개 확보" % n)
        return [open_lane(req) for _ in range(k)]

    def run_stagger(lanes):
        picked = [p for p in (pick() for _ in range(len(lanes))) if p]
        if not picked:
            return None
        k = len(picked)
        plan = [T + a for a in STAGGER_AT[-k:]]
        preps = [reserve.build_ins_rev(req, tok) for tok, _ in picked]
        log("겹쳐 보내기 %d건: T%+.3f초부터 %.1f초 간격, 시간표 번호 %s, 시계 ±%.2f초"
            % (k, plan[0] - T, STAGGER_GAP, req["theme_time_num"], clock.err))
        until(plan[0] - WARM_LEAD)
        for ln in [None] + lanes:   # None = 조회 연결(예비 경로의 T 조회가 차가워지지 않게)
            if clock.now() > plan[0] - 0.2:
                break
            try:
                ln.warm() if ln else fetch(POLL_TIMEOUT)
            except Exception as e:
                log("연결 준비 실패(%s)" % type(e).__name__)   # 전송 때 새로 연결된다
        until(plan[0])   # 여기까지 취소 가능
        notify("sending", None); hot[0] = True   # 이 뒤로는 취소를 무시한다
        res, n = [], 0
        for i, prep in enumerate(preps):
            nap(max(0.0, plan[i] - clock.now()))
            if clock.now() > plan[i] + STAGGER_GAP / 2:
                log("전송 계획 시각을 지나 겹쳐 보내기를 멈춥니다"); break
            if any(r[3][0] != "early" for r in list(res)):
                break   # 성공·실패·불명·토큰 오류를 알게 되면 새 전송 중단
            if now() - picked[i][1] > TOKEN_MAX_AGE:
                log("토큰 만료 — %d번 건너뜀" % (i + 1)); continue
            launch(lanes[i], prep, res, i); n += 1
        got = collect(res, n)
        for i, t0, rtt, (kind, why), _, _ in got:
            log("겹쳐 전송 %d/%d: T%+.3f초 전송, 왕복 %.3f초, %s%s"
                % (i + 1, k, t0 - T, rtt, LABEL[kind], " (%s)" % why if kind == "unknown" else ""))
        kinds = [g[3][0] for g in got] + ["unknown"] * (n - len(got))
        if n > len(got):
            log("응답 없음 %d건" % (n - len(got)))
        oks = [g for g in got if g[3][0] == "ok"]
        if oks:
            return finish(oks[0], len(oks), kinds.count("unknown"))
        if "unknown" in kinds:
            why = next((g[3][1] for g in got if g[3][0] == "unknown"), "응답 없음")
            return ("send_error", unknown_msg(why))
        fails = [g for g in got if g[3][0] == "fail"]
        if fails:   # 접수 불명이 섞이면 위에서 이미 send_error로 끝났다
            s = slot_now()
            if s and "num" in s and s.get("enable") == "Y" and str(s["num"]) != req["theme_time_num"]:
                log("겹쳐 보낸 번호가 대상일 번호와 달라 실제 번호로 1회 다시 보냅니다")
                return ("retry", s)
            return ("sent", fmt(fails[0]))   # 마감·중복 등: 서버 msg 그대로
        return None   # 전부 오픈 전/토큰 오류 -> 예비 경로

    def match(r):
        """status true 응답에서 슬롯을 찾는다. 없거나 마감이면 종료."""
        s = match_slot(r.get("data"), req["rev_time"])
        if s is None or "num" not in s:
            raise _End("no_slot", "해당 시각 없음")
        if s.get("enable") != "Y":
            raise _End("closed", "마감")
        return s

    polled = []   # 조회 결과(도착 순서). 조회 스레드는 append만 한다(GIL로 안전)

    def poll(to):
        try:
            r = fetch(to)[0]
        except Exception as e:   # 스레드 밖으로 새지 않게 예외도 결과로 넘긴다
            r = e
        polled.append(r)

    seen = [0]

    def judge():   # 도착 순서대로 보고 처음 온 status true 하나로 확정. 슬롯 없음·마감도 그 응답으로(match가 _End)
        while seen[0] < len(polled):
            r = polled[seen[0]]; seen[0] += 1
            if isinstance(r, Exception):
                log("조회 오류(%s)" % type(r).__name__)
            elif not isinstance(r, dict):
                log("조회 응답 형식 오류")
            elif r.get("status"):
                return match(r)
        return None

    def wait_to(t):   # t까지 자면서 SCAN_STEP마다 응답을 본다
        while clock.now() < t:
            if snooze(min(SCAN_STEP, t - clock.now())):
                raise _End("cancelled", "대기를 취소했습니다")
            f = judge()
            if f:
                return f
        return None

    def scan():
        n2 = int(round((POLL_AFTER - POLL_FINE) / POLL_GAP2))
        ticks = [T + (k - 20) / 10 for k in range(41)] + [T + POLL_FINE + POLL_GAP2 * j for j in range(1, n2 + 1)]
        calls, last = 0, None
        for k, tick in enumerate(ticks):
            f = judge()
            if f:
                return f
            chk_tick = clock.now()
            if not hot[0] and cancel.is_set():
                raise _End("cancelled", "대기를 취소했습니다")
            if "err" in box:
                raise _End("token", "토큰 발급 실패(%s)" % box["err"])
            if k < 20 and tick + 1.5 * clock.rtt + 0.02 > T:
                continue
            if k != 20 and chk_tick > tick + 0.02:
                continue
            if calls >= MAX_POLLS:
                break
            target = tick if last is None else max(tick, last + POLL_GAP)
            f = wait_to(target)
            if f:
                return f
            last = target   # 예정 시각 기준(지연 누적 방지)
            if calls - len(polled) >= POLL_LIVE:
                continue    # 진행 중 상한: 이 틱은 건너뛴다
            # shortcut: requests timeout은 connect/read 각각이라 재연결 시 최대 2배, 필요하면 소켓 단위로 제한
            to = min(POLL_TIMEOUT, T - tick - 0.01) if k < 20 else SCAN_TIMEOUT
            calls += 1
            try:
                poll_fire(lambda to=to: poll(to))
            except Exception as e:
                polled.append(e)   # 시작 실패도 결과 1건으로 쳐서 진행 중 계산을 맞춘다
        f = judge() or wait_to(T + POLL_AFTER)   # T+15 이후 도착분은 보지 않는다
        if f:
            return f
        log("조회 %d회" % calls)
        raise _End("timeout", "오픈 미확인(시간 초과)")

    try:
        start = now()
        r = sync(1 if T - start <= LAST_SYNC_LEAD else SYNC_BURST)
        precheck(r, False)
        until(T - ALERT_LEAD)
        T0 = T
        if T - start > ALERT_LEAD:
            precheck(sync(SYNC_BURST), True)
        notify("alert", None)
        if T != T0:   # 서버가 더 늦은 오픈 시각을 알려 줌: 새 T 직전에 다시 부른다
            until(T - ALERT_LEAD)
            notify("alert", None)
        until(T - TOKEN_LEAD)
        spawn(token_worker)
        plan = None
        if stagger:
            until(T - TOKEN_CUTOFF)
            plan = prep_stagger()
        until(T - LAST_SYNC_LEAD)
        if T - start > LAST_SYNC_LEAD:
            sync(SYNC_BURST)
        until(T - POLL_BEFORE)
        if plan and (clock.err is None or clock.err > STAGGER_MAX_ERR):
            log("서버 시각 오차가 커서 겹쳐 보내기를 끕니다"); plan = None
        found = None
        if plan:
            out = run_stagger(plan)
            if out and out[0] == "retry":
                found = out[1]   # 아래 토큰 대기·pick·send를 그대로 탄다(1회)
            elif out:
                return out
            else:
                if clock.now() > T + POLL_AFTER:
                    raise _End("timeout", "예비 전송 시간 창을 넘겨 전송 안 함")
                log("겹쳐 보낸 요청이 모두 오픈 전/토큰 오류 — 예비 토큰으로 조회 후 1회 전송")
        if found is None:
            found = scan()

        waited = False
        while not box["toks"] and clock.now() <= T + POLL_AFTER + 1:
            chk_err = box.get("err")
            if chk_err:
                raise _End("token", "토큰 발급 실패(%s)" % chk_err)
            waited = True
            if snooze(0.1):
                raise _End("cancelled", "대기를 취소했습니다")
        if not box["toks"]:
            raise _End("token", "토큰 없음 — 전송 안 함")
        if waited:   # 늦은 토큰: 응답이 깨졌거나 아직 false여도 창 안에서 최대 3회 재확인
            found = None
            for i in range(3):
                if i:
                    if snooze(POLL_GAP):
                        raise _End("cancelled", "대기를 취소했습니다")
                    if clock.now() > T + POLL_AFTER + 1:
                        break
                try:
                    r = fetch(POLL_TIMEOUT)[0]
                except FETCH_ERR:
                    continue
                if isinstance(r, dict) and r.get("status"):
                    found = match(r)
                    break
            if found is None:
                raise _End("timeout", "재확인 실패 — 전송 안 함")
        p = pick()
        if p is None:
            raise _End("token", "토큰 만료 — 전송 안 함")
        if not hot[0]:
            if cancel.is_set():
                raise _End("cancelled", "대기를 취소했습니다")
            notify("sending", None)   # 이 뒤로는 취소를 무시한다
        prep = reserve.build_ins_rev(dict(req, theme_time_num=str(found["num"])), p[0])
        log("예약 등록 요청 전송")
        try:
            return ("sent", send(prep))
        except Exception as e:
            return ("send_error", unknown_msg(type(e).__name__))
    except _End as e:
        return e.res
    finally:
        done.set()
        try:
            close(box.get("tb"))
        except Exception as e:  # 전송 결과를 잃지 않기 위해 삼킨다
            log("크롬 정리 실패: %s" % type(e).__name__)
