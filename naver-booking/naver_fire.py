"""네이버 예약 오픈 시각 예약. 전용 크롬에 사람이 네이버 로그인을 해 두면 그 탭 안에서 예약 API 를 호출한다.

naver-booking-requester/book.mjs(반복 요청 방식)의 파이썬판이다. 규칙의 근거(실측)는 그 폴더 README 에 있다.
 - 서버는 한 계정의 예약 요청을 한 번 심사하면(거절 포함) 약 3초 동안 다음 요청을 Duplicated 로 돌려보낸다.
 - 그래서 오픈 전에는 조회만 하고, 정한 시각(오픈 기준 send_ms)에 첫 예약 요청을 보낸 뒤 gap_ms 간격으로 계속 보낸다.
   튕긴 요청은 락을 늘리지 않으므로 락이 풀리는 순간 가장 먼저 닿은 1건이 다시 심사받는다.
 - 결제는 사람이 한다. 성공하면 그 탭을 결제 화면으로 보낸다.
"""
import datetime as dt
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from email.utils import parsedate_to_datetime
from types import SimpleNamespace

import requests
import websocket   # websocket-client

from naver_queries import QUERIES

HOST = "booking.naver.com"
PORT = int(os.environ.get("NAVER_BOOKING_PORT", "9345"))   # 전용 크롬의 디버깅 포트
PROFILE = os.path.expanduser("~/naver_booking_chrome")     # 전용 크롬 사용자 폴더(네이버 로그인이 여기 남는다)
KST = dt.timezone(dt.timedelta(hours=9))
LEAD = 30000          # 오픈 몇 ms 전부터 1초 간격으로 조회할지
STREAM_FOR = 30000    # 오픈 뒤 몇 ms 까지 예약 요청을 되풀이할지
NOW_DELAY = 3000      # 오픈 시각 없이 '지금 바로' 시도할 때 준비에 쓰는 시간(ms)
PREP = 80000          # 오픈 몇 ms 전에 마지막 준비(시계 재측정·정보 갱신)를 시작할지
CHECK_EVERY = 600000  # 기다리는 동안 탭·로그인을 점검하는 간격(ms)
REFRESH_MIN = 12000   # 오픈까지 이보다 적게 남았으면 마지막 준비를 건너뛴다(ms)
NAP = 20000           # 기다리는 동안 한 번에 자는 최대 시간(ms). 깰 때마다 PC 가 잠들었다 깼는지 본다
TERMS_VERSION = "20260831"    # 화면 코드의 srvAgrVer 마지막 값 (2026-12-11 확인)
WEB_VERSION = "261217-1442"   # 화면 요청에서 읽지 못했을 때만 쓰는 x-booking-web-version
LOGIN_URL = "https://nid.naver.com/nidlogin.login?mode=form&url="
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/143.0.0.0 Safari/537.36")   # 서버 시계 측정 요청용

log = print   # GUI 가 바꿔 끼운다


class Abort(Exception):
    """사용자에게 그대로 보여 줄 실패."""


class CdpError(Exception):
    """크롬과의 통신 실패."""


# ---------------------------------------------------------------- 시계
_T0 = time.time() * 1000 - time.perf_counter() * 1000


def now_ms():
    """PC 시각(ms). 시작할 때 한 번 맞추고 그 뒤는 고해상도 타이머로 잰다(윈도우의 time.time 은 눈금이 거칠다)."""
    return _T0 + time.perf_counter() * 1000


def rebase():
    """PC 가 잠들었다 깨면 고해상도 타이머가 멈춰 있었을 수 있다. 벽시계와 1.5초 넘게 벌어졌으면 다시 맞추고 True."""
    global _T0
    d = time.time() * 1000 - now_ms()
    if abs(d) > 1500:
        _T0 += d
        return True
    return False


class Clock:
    """서버 시계. offset = 서버 - PC(ms), one_way = 서버까지 편도 추정, err = 측정 오차."""

    def __init__(self):
        self.offset, self.one_way, self.err = 0, 30, 999

    def srv(self):
        return now_ms() + self.offset

    def stamp(self, t=None):
        d = dt.datetime.fromtimestamp((self.srv() if t is None else t) / 1000, KST)
        return d.strftime("%H:%M:%S.") + "%03d" % (d.microsecond // 1000)

    def sync(self, ms=4000, stop=None):
        """응답 Date 헤더(초 단위)를 여러 번 찍어 서버-PC 시계 차이의 범위를 좁힌다."""
        lo, hi, n, rtt = -math.inf, math.inf, 0, math.inf
        s, t0 = requests.Session(), now_ms()
        while now_ms() - t0 < ms and not (stop is not None and stop.is_set()):
            a = now_ms()
            try:
                r = s.head("https://%s/favicon.ico?t=%d" % (HOST, a), timeout=5,
                           headers={"Cache-Control": "no-store", "User-Agent": UA})
                srv = parsedate_to_datetime(r.headers["Date"]).timestamp() * 1000
            except Exception:
                srv = None
            b = now_ms()
            if srv:
                lo, hi, n, rtt = max(lo, srv - b), min(hi, srv + 1000 - a), n + 1, min(rtt, b - a)
            time.sleep(0.015)
        if not n or lo > hi:
            log("서버 시계 측정 실패 (표본 %d) — 이전 값 %dms 유지" % (n, self.offset))
            return False
        self.offset, self.one_way, self.err = round((lo + hi) / 2), round(rtt / 2), round((hi - lo) / 2)
        log("[%s] 서버 시계: PC보다 %dms %s (±%dms, 표본 %d, 최소 왕복 %dms)"
            % (self.stamp(), abs(self.offset), "빠름" if self.offset >= 0 else "느림", self.err, n, rtt))
        return True


# ---------------------------------------------------------------- 크롬
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 127.0.0.1 은 프록시를 거치지 않게


def _http(port, path, method="GET", timeout=3):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method)
    with _OPENER.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def cdp_alive(port=None, timeout=1):
    try:
        return bool(_http(port or PORT, "/json/version", timeout=timeout))
    except Exception:
        return False


def chrome_exe():
    for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              os.path.expanduser("~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")):
        if os.path.exists(p):
            return p
    raise Abort("Google Chrome 을 찾지 못했습니다. 크롬을 설치한 뒤 다시 시도하세요.")


def ensure_chrome(port=None, profile=None):
    """전용 크롬이 떠 있지 않으면 띄운다. 새로 띄웠으면 True."""
    port = port or PORT
    if cdp_alive(port):
        return False
    args = [chrome_exe(), "--remote-debugging-port=%d" % port, "--user-data-dir=%s" % (profile or PROFILE),
            # 창이 가려지거나 다른 탭을 보고 있어도 요청이 늦어지지 않게
            "--disable-backgrounding-occluded-windows", "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--window-size=1180,820", "--no-first-run", "--no-default-browser-check", "--lang=ko-KR"]
    args += json.loads(os.environ.get("NAVER_BOOKING_CHROME_ARGS", "[]")) + ["about:blank"]   # 개발·시험용 추가 인자
    log("크롬을 띄웁니다 (전용 사용자 폴더: %s)" % (profile or PROFILE))
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        if cdp_alive(port):
            return True
        time.sleep(0.2)
    raise Abort("크롬이 뜨지 않았습니다 (포트 %d). 같은 사용자 폴더를 쓰는 크롬 창이 이미 떠 있으면 모두 닫고 다시 시도하세요." % port)


class Tab:
    """크롬 탭 하나에 붙은 CDP 연결. 응답은 읽기 스레드가 받아 콜백으로 넘긴다."""

    def __init__(self, port, info):
        self.port, self.id = port, info["id"]
        self.headers, self.seen = None, {}
        self.alive, self._seq, self._wait, self._lock, self.listeners = True, 0, {}, threading.Lock(), []
        try:   # 크롬은 Origin 헤더가 붙은 웹소켓 연결을 거절한다
            self.ws = websocket.create_connection(info["webSocketDebuggerUrl"], suppress_origin=True, timeout=10)
        except Exception as e:
            raise CdpError("크롬 탭에 연결하지 못했습니다: %s" % e)
        self.ws.settimeout(None)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            while True:
                m = json.loads(self.ws.recv())
                try:   # 콜백 하나의 오류로 읽기 스레드가 죽지 않게
                    if "id" in m:
                        cb = self._wait.pop(m["id"], None)
                        if cb:
                            cb(m)
                    else:
                        for f in list(self.listeners):
                            f(m)
                except Exception as e:
                    log("응답 처리 오류: %s: %s" % (type(e).__name__, e))
        except Exception:
            pass
        finally:
            with self._lock:   # 이 뒤로는 send_async 가 콜백을 등록하지 않는다
                self.alive = False
                left = list(self._wait.values())
                self._wait.clear()
            for cb in left:
                try:
                    cb({"error": {"message": "크롬 연결이 끊겼습니다"}})
                except Exception:
                    pass

    def send_async(self, method, params, cb):
        with self._lock:
            if not self.alive:
                raise CdpError("%s: 크롬 연결이 끊겼습니다" % method)
            self._seq += 1
            i = self._seq
            self._wait[i] = cb
            try:
                self.ws.send(json.dumps({"id": i, "method": method, "params": params or {}}))
            except Exception as e:
                self._wait.pop(i, None)
                raise CdpError("%s: 보내지 못했습니다 (%s)" % (method, e))

    def send(self, method, params=None, timeout=30):
        ev, box = threading.Event(), []
        self.send_async(method, params, lambda m: (box.append(m), ev.set()))
        if not ev.wait(timeout):
            raise CdpError("%s: %d초 동안 응답이 없습니다" % (method, timeout))
        if "error" in box[0]:
            raise CdpError("%s: %s" % (method, box[0]["error"].get("message")))
        return box[0].get("result", {})

    @staticmethod
    def _value(m):
        """Runtime.evaluate 응답 → (값, 오류 문구)."""
        if "error" in m:
            return None, str(m["error"].get("message"))
        r = m.get("result", {})
        if r.get("exceptionDetails"):
            ex = r["exceptionDetails"]
            return None, str((ex.get("exception") or {}).get("description") or ex.get("text"))
        return r.get("result", {}).get("value"), None

    def evaluate(self, expr, timeout=30):
        """탭 안에서 식을 실행하고 값을 돌려받는다 (Promise 는 기다린다)."""
        ev, box = threading.Event(), []
        self.evaluate_async(expr, lambda v, err: (box.append((v, err)), ev.set()))
        if not ev.wait(timeout):
            raise CdpError("탭이 %d초 동안 응답하지 않습니다" % timeout)
        if box[0][1] is not None:
            raise CdpError(box[0][1])
        return box[0][0]

    def evaluate_async(self, expr, cb):
        """cb(값, 오류 문구) 는 읽기 스레드에서 불린다."""
        try:
            self.send_async("Runtime.evaluate", {"expression": expr, "awaitPromise": True, "returnByValue": True},
                            lambda m: cb(*self._value(m)))
        except CdpError as e:
            cb(None, str(e))

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def open_tab(port=None):
    """전용 탭을 연다. 방금 띄운 크롬의 빈 탭이 있으면 그것을 쓴다(사람이 쓰는 탭은 건드리지 않는다)."""
    port = port or PORT
    global _front
    try:
        blank = [t for t in _http(port, "/json") if t.get("type") == "page" and t.get("url") == "about:blank"]
        info = blank[0] if blank else _http(port, "/json/new?about:blank", "PUT")
    except Exception as e:
        raise CdpError("크롬에 연결하지 못했습니다 (포트 %d): %s" % (port, e))
    if _front and not blank:   # 새 탭이 결제 화면을 가리지 않게 그 탭을 다시 앞에 둔다
        try:
            _OPENER.open("http://127.0.0.1:%d/json/activate/%s" % (port, _front), timeout=3).read()
        except Exception:
            pass
    _front = None
    return Tab(port, info)


def tab_exists(tab):
    """탭이 크롬에 아직 있는지 (잠깐의 응답 오류와 닫힌 탭을 구분한다)."""
    if tab is None or not tab.alive:
        return False
    try:
        return any(t.get("id") == tab.id for t in _http(tab.port, "/json"))
    except Exception:
        return False


# ---------------------------------------------------------------- 예약 API (탭 안에서 호출, 쿠키는 브라우저가 붙인다)
def client_os(ua):
    """화면 코드와 같은 판정(x-booking-client-os)."""
    for pat, name in ((r"android", "android"), (r"iphone|ipad|ipod", "ios"), (r"windows", "windows"),
                      (r"macintosh|mac os", "macos")):
        if re.search(pat, ua or "", re.I):
            return name
    return "unknown"


def default_headers(ua):
    return {"x-booking-client-device": "pc", "content-type": "application/json",
            "x-booking-client-environment": "pc_web", "x-booking-is-pc-map": "false",
            "x-booking-web-version": WEB_VERSION, "x-booking-is-naver-map-inapp-browser": "false",
            "x-booking-client-os": client_os(ua)}


def gql_expr(op, variables, headers):
    body = json.dumps({"operationName": op, "variables": variables, "query": QUERIES[op]},
                      ensure_ascii=False, separators=(",", ":"))
    return ("fetch('/graphql?opName=%s',{method:'POST',credentials:'include',headers:%s,body:%s})"
            ".then(async r=>({status:r.status,text:await r.text()}),e=>({status:0,text:String(e)}))"
            % (op, json.dumps(headers), json.dumps(body)))


def _result(v, err=None):
    """{status, text, json} 으로 맞춘다."""
    r = v if isinstance(v, dict) else {"status": 0, "text": str(err if err is not None else v)}
    try:
        r["json"] = json.loads(r.get("text") or "")
    except ValueError:
        r["json"] = None
    return r


def dig(o, *keys):
    for k in keys:
        if isinstance(o, dict):
            o = o.get(k)
        elif isinstance(o, list) and isinstance(k, int) and -len(o) <= k < len(o):
            o = o[k]
        else:
            return None
    return o


def gql(tab, op, variables, timeout=15):
    try:
        return _result(tab.evaluate(gql_expr(op, variables, tab.headers or default_headers("")), timeout))
    except CdpError as e:
        return _result(None, e)


def gql_async(tab, op, variables, cb):
    tab.evaluate_async(gql_expr(op, variables, tab.headers or default_headers("")), lambda v, err: cb(_result(v, err)))


def hourly_vars(biz, item, day):
    return {"scheduleParams": {"businessId": biz, "bizItemId": item, "businessTypeId": 12,
                               "startDateTime": "%sT00:00:00+09:00" % day, "endDateTime": "%sT00:00:00+09:00" % day}}


def hourly_of(r):
    return dig(r, "json", "data", "schedule", "bizItemSchedule", "hourly")


def hourly(tab, biz, item, day, timeout=15):
    return hourly_of(gql(tab, "hourlySchedule", hourly_vars(biz, item, day), timeout))


def account(tab, timeout=15):
    return dig(gql(tab, "account", {}, timeout), "json", "data", "account")


def supply(tab, biz, item, timeout=15):
    v = {"bookingRequestSupplyInput": {"isBusinessGroupOrder": False, "businessId": biz, "bizItemId": item}}
    return dig(gql(tab, "bookingRequestSupply", v, timeout), "json", "data", "bookingRequestSupply")


STATE_JS = """(() => { const s = window.__APOLLO_STATE__; if (!s || !s['Business:%(biz)s']) return null;
  const k = Object.keys(s).filter((x) => x.startsWith('BizItem:%(item)s_'))
    .sort((a, b) => JSON.stringify(s[b]).length - JSON.stringify(s[a]).length)[0];
  return k ? JSON.stringify({ business: s['Business:%(biz)s'], bizItem: s[k], ua: navigator.userAgent }) : null; })()"""
LABEL_JS = """(() => { const t = %s; document.title = t; const el = document.querySelector('title');
  if (el) new MutationObserver(() => { if (document.title !== t) document.title = t; })
    .observe(el, { childList: true, characterData: true, subtree: true }); })()"""


def item_url(biz, item):
    return "https://%s/booking/12/bizes/%s/items/%s" % (HOST, biz, item)


def load_state(tab, biz, item, label=None, timeout=15):
    """상품 페이지를 열어 화면이 쓰는 업체·상품 정보를 읽는다. 화면이 보내는 x-booking-* 헤더도 받아 둔다.
    timeout 초 안에 못 읽으면 Abort."""
    seen, end = {}, now_ms() + timeout * 1000

    def left(cap):
        return max(0.5, min(cap, (end - now_ms()) / 1000))

    def on(m):
        if m.get("method") == "Network.requestWillBeSent" and "/graphql" in (dig(m, "params", "request", "url") or ""):
            h = {k.lower(): v for k, v in (dig(m, "params", "request", "headers") or {}).items()}
            if "x-booking-client-environment" in h:
                seen.update({k: v for k, v in h.items() if k.startswith("x-booking-")})
    tab.listeners.append(on)
    try:
        tab.send("Network.enable", timeout=left(10))
        tab.send("Page.navigate", {"url": item_url(biz, item)}, timeout=left(10))
        st = None
        while not st and now_ms() < end:
            time.sleep(0.25)
            try:
                r = tab.evaluate(STATE_JS % {"biz": biz, "item": item}, timeout=left(5))
            except CdpError:
                r = None
            if r:
                st = json.loads(r)
        if not st:
            raise Abort("상품 페이지를 읽지 못했습니다. 상품 주소가 맞는지, 크롬 창에 그 페이지가 열리는지 확인하세요.")
        more = min(end, now_ms() + 2000)   # 화면이 첫 요청을 보낼 때까지 잠깐 기다린다
        while not seen and now_ms() < more:
            time.sleep(0.1)
    finally:
        tab.listeners.remove(on)
        try:
            tab.send("Network.disable", timeout=3)
        except CdpError:
            pass
    if seen:
        tab.seen = seen
    tab.headers = {**default_headers(st.get("ua")), **tab.seen}
    if label:   # 사람이 어떤 탭인지 알아보고 닫지 않게 이름표를 붙인다
        try:
            tab.evaluate(LABEL_JS % json.dumps(label), timeout=3)
        except CdpError:
            pass
    return st


# ---------------------------------------------------------------- 예약 요청 본문 (화면 코드의 조립 규칙과 같게)
class _Undef:
    """JS 의 undefined. JSON 으로 만들 때 그 키는 빠진다."""

    def __bool__(self):
        return False


UNDEF = _Undef()


def _get(o, k):
    return o.get(k, UNDEF) if isinstance(o, dict) else UNDEF


def _nn(v):
    return v is None or v is UNDEF


def _strip(o):
    return {k: v for k, v in o.items() if k != "__typename"} if isinstance(o, dict) else o


def _first_url(lst):
    if _nn(lst) or not lst or _nn(lst[0]):
        return UNDEF
    return _get(lst[0], "resourceUrl")


def _clean(o):
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items() if v is not UNDEF}
    if isinstance(o, list):
        return [_clean(v) for v in o]
    return o


def user_agent_json(raw):
    """화면은 UA 분석기(react-device-detect)를 쓴다. 맥·윈도우 크롬에서 화면이 실제로 만드는 값과 같게 만든다(2026-12-18 확인)."""
    raw = raw or ""
    mac, win = re.search(r"Mac OS X ([\d_]+)", raw), re.search(r"Windows NT ([\d.]+)", raw)
    if mac:
        return {"raw": raw, "os": "Mac OS", "os_version": mac.group(1).replace("_", "."), "device": "Macintosh"}
    if win:
        ver = {"10.0": "10", "6.3": "8.1", "6.2": "8", "6.1": "7"}.get(win.group(1), win.group(1))
        return {"raw": raw, "os": "Windows", "os_version": ver, "device": "none"}
    return {"raw": raw, "os": "none", "os_version": "none", "device": "none"}   # 확인하지 못한 환경


def build_input(business, biz_item, slot, acc, sup, ua, href, answers=None):
    """submitBooking 의 input. answers: {'문항 제목에 들어가는 글자': '고를 값'}. 선택지가 하나뿐인 문항은 자동으로 고른다."""
    a, d, answers = business, biz_item, answers or {}
    is_npay = bool(d.get("isNPayUsed")) and a.get("nPayRegStatusCode") == "PA01"
    prices = []
    for i, p in enumerate(slot["prices"]):
        q = {"__typename": _get(p, "__typename")}
        q.update({k: v for k, v in p.items() if k != "__typename"})
        q["bookingCount"] = 1 if i == 0 else 0
        prices.append(q)
    price = sum(p["price"] * p["bookingCount"] for p in prices if p["bookingCount"])
    forms = []
    for f in a.get("customFormJson") or []:
        key = next((k for k in answers if k in f["title"]), None)
        value = answers[key] if key is not None else UNDEF
        opts = f.get("options")
        if value is UNDEF and isinstance(opts, list) and len(opts) == 1:
            value = opts[0]["value"]
        can = " (가능: %s)" % ", ".join(str(o["value"]) for o in opts) if isinstance(opts, list) else ""
        if value is UNDEF and f.get("required") == "y":
            raise Abort("필수 문항의 답이 없습니다: %s%s — [문항 답] 칸에 '제목=값'으로 적으세요." % (f["title"], can))
        if value is not UNDEF and isinstance(opts, list) and not any(o["value"] == value for o in opts):
            raise Abort("\"%s\" 에 없는 선택지: %s%s" % (f["title"], value, can))
        forms.append(f if value is UNDEF else {**f, "value": value, "originalValue": value})
    start = dt.datetime.fromisoformat(slot["unitStartDateTime"].replace("Z", "+00:00"))
    kst = start.astimezone(KST)
    minute, day = kst.hour * 60 + kst.minute, kst.strftime("%Y-%m-%d")
    utc = start.astimezone(dt.timezone.utc)
    iso = utc.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (utc.microsecond // 1000)
    pay = dict(d.get("paymentSettingJson") or {}) if is_npay else {}
    npay_code = _get(a, "nPayRegStatusCode")
    if _nn(npay_code):
        err = _get(a, "nPayErrorStatus")
        npay_code = UNDEF if _nn(err) else _get(err, "originCode")
    refund = _get(a, "refundPolicy")
    slot_name = _get(slot, "name")
    return _clean({
        "businessTypeId": _get(a, "businessTypeId"), "isNPayUsed": _get(d, "isNPayUsed"),
        "businessId": _get(a, "businessId"),
        "businessName": a["rawNames"]["name"], "serviceName": a["rawNames"]["serviceName"],
        "businessAddressJson": _strip(a["addressJson"]),
        "bookingTimeUnitCode": _get(a, "bookingTimeUnitCode"), "translateStatusJson": _get(a, "translationStatusJson"),
        "bizItemId": _get(d, "bizItemId"), "bizItemName": _get(d, "name"), "isPeriodFixed": _get(d, "isPeriodFixed"),
        "bizItemAddressJson": _strip(d["addressJson"]), "isSeatUsed": _get(d, "isSeatUsed"),
        "uncompletedBookingProcessCode": _get(a, "uncompletedBookingProcessCode"),
        "uncompletedBookingRefundRate": _get(a, "uncompletedBookingRefundRate"),
        "language": "ko", "userAgentJson": user_agent_json(ua), "bookingCount": 1, "price": price,
        "priceTypeJson": prices,
        "name": sup["contact"]["requesterNameItem"]["supplyValue"],
        "contactSupplyReuseRequest": {"requesterPhoneNumberItem": {
            "isReusingSupply": True,
            "unmaskedSha512Hex": sup["contact"]["requesterPhoneNumberItem"]["unmaskedSha512Hex"],
            "hashVersion": _get(sup, "hashVersion")}},
        "customFormInputJson": forms, "termsVersion": TERMS_VERSION, "isSmsAlarm": _get(acc, "isSmsAlarm"),
        "csrfToken": _get(acc, "csrfToken"),
        "optionCategories": [], "isPostPayment": False, "slotId": slot["slotId"], "startMinute": minute,
        "endDate": day, "bizItemPrice": price,
        "slotName": "" if _nn(slot_name) else slot_name, "hasVisitor": False, "paymentSettingJson": pay or None,
        "extraFeeJson": {},
        "nPayRegStatusCode": npay_code, "startDate": day, "hourBit": "",
        "startDateTime": iso, "endDateTime": iso, "endMinute": minute,
        "refundPolicyId": str(refund["refundPolicyId"]) if refund else refund,
        "businessThumbImage": _first_url(_get(a, "businessResources")),
        "isAgency": len(a.get("agencies") or []) > 0, "bizItemThumbImage": _first_url(_get(d, "resources")),
        "bookingCondition": "",
        "bookingConfirmCode": "CF01" if is_npay else (_get(d, "bookingConfirmCode") or _get(a, "bookingConfirmCode")),
        "naverPayBackUrl": href if is_npay else "", "isAdminBooking": False, "globalTimezone": "Asia/Seoul",
        "bookingOptionJson": [], "birthday": None, "todayDealRate": None,
    })


# ---------------------------------------------------------------- 입력 해석
def parse_url(url):
    """상품 주소 → (업체 번호, 상품 번호). 시간제 예약(/booking/12/) 상품만 확인했다."""
    m = re.search(r"/booking/(\d+)/bizes/(\d+)/items/(\d+)", url or "")
    if not m:
        raise ValueError("상품 주소는 https://booking.naver.com/booking/12/bizes/<업체>/items/<상품> 형식이어야 합니다.")
    if m.group(1) != "12":
        raise ValueError("주소에 /booking/12/ 가 들어간 상품만 지원합니다 (지금 주소는 /booking/%s/)." % m.group(1))
    return m.group(2), m.group(3)


def open_ms(text):
    """'YYYY-MM-DD HH:MM[:SS]' (한국 시각) → 에포크 ms. 비어 있으면 None(지금 바로)."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        d = dt.datetime.fromisoformat(text)
    except ValueError:
        raise ValueError("오픈 시각은 YYYY-MM-DD HH:MM:SS 형식으로 적으세요 (비우면 지금 바로 시도).")
    return int((d if d.tzinfo else d.replace(tzinfo=KST)).timestamp() * 1000)


def hm(h):
    return h["unitStartTime"][11:16]


def mins(t):
    return int(t[:2]) * 60 + int(t[3:5])


def slots_text(hs):
    return " ".join("%s(%s/%s)" % (hm(h), h.get("unitBookingCount"), h.get("unitStock")) for h in hs) or "없음"


def secs(ms):
    """밀리초를 초 글자로: 400 → '0.4', 150 → '0.15', 2000 → '2'"""
    return ("%.3f" % (ms / 1000)).rstrip("0").rstrip(".")


def send_text(ms):
    """첫 요청 시점을 말로: -400 → '오픈 0.4초 전', 0 → '오픈 정각', 50 → '오픈 0.05초 후'"""
    return "오픈 정각" if ms == 0 else "오픈 %s초 %s" % (secs(abs(ms)), "전" if ms < 0 else "후")


def fallback_text(fallback):
    return {"": "안 함", "any": "가까운 시각 순으로 아무 회차"}.get(fallback, fallback)


def mask_id(acc):
    s = str((acc or {}).get("userId") or (acc or {}).get("id") or "")
    return s[:3] + "*" * max(0, len(s) - 3) if s else "(아이디 확인 안 됨)"


_awake = None


def keep_awake(on):
    """대기하는 동안 PC 가 잠들지 않게 한다 (윈도우: 부른 스레드가 사는 동안, 맥: caffeinate).
    윈도우는 화면도 켜 둔다 — 요즘 노트북(Modern Standby)은 화면이 꺼지면 대기 상태로 들어가 프로그램이 멈출 수 있다."""
    global _awake
    try:
        if os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000003 if on else 0x80000000)
        elif sys.platform == "darwin":
            if on and _awake is None:
                _awake = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
            elif not on and _awake is not None:
                _awake.terminate()
                _awake = None
    except Exception:
        pass


# ---------------------------------------------------------------- 화면에서 쓰는 조회
_tab = None     # 프로그램이 쓰는 탭
_front = None   # 앞에 두어야 하는 탭(결제 화면)의 id


def main_tab(port=None):
    """프로그램이 쓰는 탭 하나를 계속 쓴다. 닫혔으면 새로 연다. (마지막 탭을 닫으면 윈도우 크롬이 꺼져 로그인이 풀릴 수 있다)"""
    global _tab
    port = port or PORT
    ensure_chrome(port)
    if _tab is not None and _tab.alive and _tab.port == port:
        try:
            _tab.evaluate("1", timeout=3)
            return _tab
        except CdpError:
            _tab.close()
    _tab = open_tab(port)
    return _tab


def new_tab(port=None):
    """쓰던 탭을 버리고 새 탭을 연다 (닫혔거나 다른 곳에 가 있을 때). 헤더는 이어 쓴다."""
    global _tab
    old = _tab
    ensure_chrome(port or PORT)
    _tab = open_tab(port or PORT)
    if old is not None:
        _tab.headers, _tab.seen = old.headers, old.seen
        old.close()
    return _tab


def release_tab():
    """프로그램 탭에서 손을 뗀다. 예약에 성공해 결제 화면이 된 탭을 다음 조회·실행이 덮어쓰지 않게 하려는 것(탭은 열어 둔다)."""
    global _tab, _front
    if _tab is not None:
        _front = _tab.id
        _tab.close()
        _tab = None


def lookup(biz, item, day, port=None):
    """상품·회차·로그인 상태를 읽는다 (조회만)."""
    tab = main_tab(port)
    st = load_state(tab, biz, item, "[네이버 예약 프로그램] 닫지 마세요")
    acc = account(tab)
    hs = hourly(tab, biz, item, day)
    return SimpleNamespace(business=dig(st, "business", "rawNames", "serviceName") or "", item=dig(st, "bizItem", "name") or "",
                           setting=dig(st, "bizItem", "bookableSettingJson"), slots=hs or [],
                           logged_in=bool((acc or {}).get("isLoggedIn")), user=mask_id(acc))


def login(biz, item, port=None):
    """로그인돼 있으면 가린 아이디를, 아니면 로그인 화면을 띄우고 None 을 돌려준다."""
    tab = main_tab(port)
    load_state(tab, biz, item, "[네이버 예약 프로그램] 닫지 마세요")
    acc = account(tab)
    if (acc or {}).get("isLoggedIn"):
        return mask_id(acc)
    tab.send("Page.navigate", {"url": LOGIN_URL + urllib.parse.quote(item_url(biz, item), safe="")})
    try:
        tab.send("Page.bringToFront")
    except CdpError:
        pass
    return None


# ---------------------------------------------------------------- 실행
class Run:
    """한 번의 예약 시도. a: biz, item, day, time, open_ms(None=지금), send_ms, gap_ms, fallback, answers, dry, port"""

    def __init__(self, a, cancel=None, on_event=None, clock=None):
        self.a, self.cancel, self.on_event = a, cancel or threading.Event(), on_event or (lambda kind: None)
        self.ck = clock or Clock()
        self.inbox = queue.Queue()   # 읽기 스레드가 받은 응답을 실행 스레드로 넘긴다
        self.tab = self.st = self.acc = self.sup = self.slot = self.input = self.build_err = None
        self.open_at, self.polls, self.sent, self.sending, self.last_dry = None, 0, 0, False, -math.inf
        self.now = False   # 오픈 시각이 없거나 이미 지나 지금 바로 시도하는 경우
        self.logged_out = False   # 기다리는 동안 로그인이 풀린 것을 봤는지
        self._exprs, self.why = {}, ""
        self.label = "[자동예약 %s] 닫지 마세요" % a.time

    # ---- 공통 도구
    def log(self, m):
        log("[%s] %s" % (self.ck.stamp(), m))

    def pause(self, sec):
        """쉰다. 예약 요청을 보내기 전까지는 중단을 받아들인다."""
        if sec <= 0:
            return
        if self.sending:
            time.sleep(sec)
        elif self.cancel.wait(sec):
            raise Abort("중단했습니다.")

    def drain(self):
        while True:
            try:
                f = self.inbox.get_nowait()
            except queue.Empty:
                return
            try:   # 응답 하나를 처리하다 난 오류로 실행 전체가 끝나지 않게 (뒤에 성공 응답이 있을 수 있다)
                f()
            except Exception as e:
                self.log("응답 처리 오류: %s: %s" % (type(e).__name__, e))

    def until(self, t):
        """서버 시각 t(ms)까지 기다린다. 마지막 20ms 는 돌면서 기다린다(타이머 오차 제거)."""
        while t - self.ck.srv() > 25:
            if t - self.ck.srv() > 80:   # 직전에는 응답 처리(기록)를 미룬다: 시각을 넘기지 않게
                self.drain()
            self.pause(min(t - self.ck.srv() - 20, 200) / 1000)
        while self.ck.srv() < t:
            pass

    # ---- 서버 호출 (시험에서는 이 둘을 바꿔 끼운다)
    def send_hourly(self, cb):
        gql_async(self.tab, "hourlySchedule", hourly_vars(self.a.biz, self.a.item, self.a.day), cb)

    def send_submit(self, body, cb):
        if self.a.dry:   # 가짜 응답: 3초 락과 오픈 전 거절을 흉내 낸다
            at = self.ck.srv()

            def err(m):
                return {"errors": [{"message": m, "extensions": {"code": m}}]}
            if at - self.last_dry < 3000:
                j = err("Duplicated")
            else:
                self.last_dry = at
                j = (err("BizItem is not opened.") if not self.now and at + self.ck.one_way < self.open_at
                     else {"data": {"submitBooking": {"bookingId": "DRY-RUN"}}})
            threading.Timer(0.15, lambda: cb({"status": 200, "text": json.dumps(j), "json": j})).start()
            return
        key = body["slotId"]
        if key not in self._exprs:
            self._exprs[key] = gql_expr("submitBooking", {"input": body}, self.tab.headers)
        self.tab.evaluate_async(self._exprs[key], lambda v, e: cb(_result(v, e)))

    # ---- 준비
    def build(self, slot):
        return build_input(self.st["business"], self.st["bizItem"], slot, self.acc, self.sup, self.st.get("ua"),
                           item_url(self.a.biz, self.a.item) + "/request", self.a.answers)

    def fresh_tab(self):
        """탭이 닫혔거나 다른 곳에 가 있으면 새 탭을 열고 True."""
        ensure_chrome(self.a.port)
        if re.search(r"(^|\.)booking\.naver\.com$", self.host() or ""):
            return False
        self.log("전용 탭이 닫혔거나 다른 곳으로 이동해 새 탭을 엽니다.")
        self.tab = new_tab(self.a.port)
        return True

    def host(self):
        """탭이 보고 있는 호스트 이름. 페이지가 바뀌는 중이라 못 읽었으면 '', 탭이 없어졌으면 None."""
        for _ in range(2):
            try:
                return self.tab.evaluate("location.hostname", timeout=3) or ""
            except CdpError:
                if not tab_exists(self.tab):
                    return None
                time.sleep(0.3)
        return ""

    def back_home(self):
        """갱신이 실패했어도 탭은 예약 사이트에 있어야 한다(조회·예약 요청을 그 탭에서 보낸다)."""
        try:
            for _ in range(2):
                h = self.host()
                if h and h.endswith(HOST):
                    return
                if h is None:
                    self.tab = new_tab(self.a.port)
                self.tab.send("Page.navigate", {"url": item_url(self.a.biz, self.a.item)}, timeout=5)
                time.sleep(1.5)
            self.log("경고: 탭을 예약 사이트로 되돌리지 못했습니다.")
        except (CdpError, Abort) as e:
            self.log("경고: 탭을 예약 사이트로 되돌리지 못했습니다: %s" % e)

    def wait_login(self):
        """로그인될 때까지 기다린다 (사람이 크롬 창에서 직접 로그인)."""
        a = self.a
        self.log("네이버 로그인이 필요합니다. 크롬 창에서 로그인하세요 — 로그인하면 자동으로 이어집니다.")
        self.on_event("login")
        go = LOGIN_URL + urllib.parse.quote(item_url(a.biz, a.item), safe="")
        self.tab.send("Page.navigate", {"url": go})
        try:
            self.tab.send("Page.bringToFront")
        except CdpError:
            pass
        n = 0
        while True:
            self.pause(2)
            n += 1
            if a.open_ms is not None and self.ck.srv() > a.open_ms - 15000:
                raise Abort("오픈 시각까지 로그인하지 못해 멈췄습니다.")
            host = self.host()
            if host is None:   # 탭을 닫았으면 새로 열어 로그인 화면을 다시 띄운다
                self.tab = new_tab(a.port)
                self.tab.send("Page.navigate", {"url": go})
                continue
            if host.endswith(HOST):
                if (account(self.tab) or {}).get("isLoggedIn"):
                    self.on_event("login_ok")
                    return
            elif host != "nid.naver.com" and n % 5 == 0:   # 로그인 뒤 다른 페이지에 가 있으면 상품 페이지로 데려온다
                self.tab.send("Page.navigate", {"url": item_url(a.biz, a.item)})

    def prepare(self):
        a = self.a
        self.st = load_state(self.tab, a.biz, a.item, self.label)
        self.acc = account(self.tab)
        if not (self.acc or {}).get("isLoggedIn"):
            self.wait_login()
            self.st = load_state(self.tab, a.biz, a.item, self.label)
            self.acc = account(self.tab)
        if not (self.acc or {}).get("csrfToken"):
            raise Abort("로그인 정보를 읽지 못했습니다. 크롬 창에서 네이버 로그인 상태를 확인하세요.")
        self.sup = supply(self.tab, a.biz, a.item)
        if not dig(self.sup, "contact", "requesterPhoneNumberItem", "unmaskedSha512Hex"):
            raise Abort("네이버 예약에 저장된 예약자 연락처가 없어 신청서를 채울 수 없습니다. "
                        "이 계정으로 네이버 예약 신청서를 한 번 열어 연락처를 확인한 뒤 다시 시도하세요.")

    def check_login(self):
        """기다리는 동안 10분마다: 탭과 로그인이 살아 있는지 본다."""
        try:
            if self.fresh_tab():
                load_state(self.tab, self.a.biz, self.a.item, self.label)
            self.note_login(bool((account(self.tab, 10) or {}).get("isLoggedIn")))
        except (CdpError, Abort) as e:
            self.log("점검 실패: %s" % e)

    def note_login(self, ok):
        if not ok:
            self.log("경고: 로그인이 풀렸습니다. 크롬 창에서 다시 로그인하세요.")
            self.on_event("logout")
        elif self.logged_out:
            self.log("다시 로그인된 것을 확인했습니다.")
            self.on_event("login_ok")
        self.logged_out = not ok

    def relogin(self):
        """직전 갱신 때 로그인이 풀려 있었으면 오픈 10초 전에 한 번 더 본다. 그사이 로그인했으면 본문을 새 토큰으로 다시 만든다."""
        self.logged_out = False   # 한 번만 본다
        acc = account(self.tab, 3)
        if not (acc or {}).get("isLoggedIn"):
            self.log("경고: 아직 로그인이 안 돼 있습니다. 이대로면 예약 요청이 거절됩니다.")
            return
        self.acc, self.sup = acc, supply(self.tab, self.a.biz, self.a.item, 3) or self.sup
        self.slot = self.input = None   # 다음 조회에서 본문을 다시 만든다
        self.log("다시 로그인된 것을 확인했습니다. 신청서를 새로 만듭니다.")
        self.on_event("login_ok")

    # ---- 조회
    def poll(self, done=None):
        """회차 조회 1건을 보내고 기다리지 않는다. 목표 회차가 처음 보이면 본문을 만든다."""
        self.polls += 1
        n, t, at = self.polls, now_ms(), self.ck.stamp()

        def got(r, t1):
            hs = hourly_of(r)
            shown = slots_text(hs) if hs is not None else "실패 %s" % str(r.get("text"))[:120]
            self.log("조회 #%d (%s 보냄, 응답 %dms): %s" % (n, at, t1 - t, shown))
            s = next((h for h in hs or [] if hm(h) == self.a.time), None)
            if s and not self.slot:
                try:
                    self.slot, self.input = s, self.build(s)
                    self.log("회차 발견·신청서 준비 완료: %s slotId=%s 예약 %s/%s (조회 #%d)"
                             % (s["unitStartTime"], s["slotId"], s.get("unitBookingCount"), s.get("unitStock"), n))
                except Abort as e:
                    self.slot, self.build_err = None, str(e)
            if done:
                done(hs)
        try:
            self.send_hourly(lambda r: self.inbox.put(lambda r=r, t1=now_ms(): got(r, t1)))
        except CdpError as e:
            self.inbox.put(lambda e=e, t1=now_ms(): got({"text": str(e)}, t1))

    def poll_wait(self, timeout=10):
        box = []
        self.poll(lambda hs: box.append(hs))
        end = now_ms() + timeout * 1000
        while not box and now_ms() < end:
            time.sleep(0.01)
            self.drain()
        return box[0] if box else None

    # ---- 예약 요청
    def one(self, body, label, cb):
        """예약 요청 1건. cb({data, sent} | {sent, code, limited, judged})"""
        self.sent += 1
        i, t, sent = self.sent, now_ms(), self.ck.srv()
        at = self.ck.stamp(sent)

        def got(r, t1):
            data = dig(r, "json", "data", "submitBooking")
            if isinstance(data, dict) and data.get("bookingId"):
                self.log("✔ %s 예약 성공 (예약 요청 #%d, %s 보냄, 응답 %dms): bookingId=%s %s"
                         % (label, i, at, t1 - t, data["bookingId"], json.dumps(data, ensure_ascii=False)[:300]))
                return cb({"data": data, "sent": sent})
            errs = dig(r, "json", "errors")
            code = (" / ".join(str(dig(e, "extensions", "code") or dig(e, "message")) for e in errs)
                    if isinstance(errs, list) else "HTTP %s" % r.get("status"))
            text = r.get("text") or json.dumps(r.get("json"), ensure_ascii=False)
            self.log("✗ %s 예약 요청 #%d 거절 (%s 보냄, 응답 %dms): %s%s"
                     % (label, i, at, t1 - t, code, "" if code == "Duplicated" else " :: " + str(text)[:300]))
            limited = r.get("status") == 429 or '"status":429' in (r.get("text") or "")
            cb({"sent": sent, "code": code, "limited": limited,
                "judged": isinstance(errs, list) and code != "Duplicated" and not limited})
        try:
            self.send_submit(body, lambda r: self.inbox.put(lambda r=r, t1=now_ms(): got(r, t1)))
        except CdpError as e:
            self.inbox.put(lambda e=e, t1=now_ms(): got({"status": 0, "text": str(e)}, t1))

    def shoot_stream(self, label):
        """첫 발 뒤 gap_ms 간격으로 응답을 기다리지 않고 계속 보낸다 (오픈 + STREAM_FOR 까지).
        매번 '그때 남아 있는 회차'를 고른다: 목표 회차가 살아 있으면 목표, 아니면 fallback 순서에서 자리가 남은 회차.
        두 번째 심사 뒤로는 429 를 피하려고 락이 풀릴 무렵(심사받은 발송 2.9초 뒤)부터만 보낸다."""
        a, ck = self.a, self.ck
        first, bad, bodies = ck.srv(), set(), {a.time: self.input}
        s = SimpleNamespace(won=None, fatal=None, n=0, pending=0, judged=0, j=first, quiet=0, gap=a.gap_ms,
                            avail=None, avail_at=-math.inf, empty=0, last=a.time, flying={})

        def free(h):
            return hm(h) not in bad and (a.dry or (h.get("unitBookingCount") or 0) < (h.get("unitStock") or 0))

        def maybe_mine():
            """목표 회차로 보낸 요청 가운데, 심사받았을 수 있는데(락이 없을 때 보낸 것) 아직 응답이 없는 것이 있는가.
            있으면 조회에 '꽉 참'으로 보이는 그 자리가 내 예약일 수 있다. 5초 넘게 답이 없는 요청은 잃은 것으로 본다."""
            free_at, now = (s.j + 2900 if s.judged else -math.inf), ck.srv()
            return any(t == a.time and free_at <= sent > now - 5000 for t, sent in s.flying.values())

        def pick():   # 지금 보낼 회차
            if a.time not in bad:
                if s.avail is None or any(hm(h) == a.time and free(h) for h in s.avail):
                    return a.time
                if maybe_mine():   # 응답을 기다린다: 대체 회차를 보내면 예약이 2건 생길 수 있다
                    return None
            if not a.fallback:
                return None
            cand = [h for h in s.avail or [] if hm(h) != a.time and free(h)]
            if a.fallback == "any":   # 목표 시각과 가까운 순, 같으면 늦은 쪽
                cand.sort(key=lambda h: (abs(mins(hm(h)) - mins(a.time)), -mins(hm(h))))
            else:
                cand = [h for h in (next((c for c in cand if hm(c) == t), None) for t in a.fallback.split(",")) if h]
            if not cand:
                return None
            t = hm(cand[0])
            if t not in bodies:
                try:
                    bodies[t] = self.build(cand[0])
                except Exception as e:
                    self.log("대체 회차 %s 신청서 만들기 실패: %s" % (t, e))
                    bad.add(t)
                    return None
            return t

        def done(r, t, k):
            s.pending -= 1
            s.flying.pop(k, None)
            if r.get("data"):
                s.won = s.won or dict(r, t=t)
            elif r["limited"]:
                s.quiet, s.gap = ck.srv() + 2000, max(s.gap, 300)
                self.log("요청 과다(429) — 2초 쉬고 간격을 0.3초 이상으로 늘립니다.")
            elif r["judged"]:   # Duplicated·통신 오류는 심사받지 못한 것
                s.judged, s.j = s.judged + 1, max(s.j, r["sent"])
                if re.search(r"UNAUTHENTICATED|InvalidBookingUser", r["code"]):
                    s.fatal = s.fatal or r["code"]
                elif re.search(r"RT(?!37\b)\d+|SlotNotFound|STALE_DATA", r["code"]):
                    bad.add(t)   # 그 회차는 끝. RT37(재고가 아직 안 풀림)·오픈 전 거절은 회차를 버리지 않는다

        def fire():
            t = pick()
            if not t:
                return
            if t != s.last:
                self.log("보낼 회차 전환: %s → %s (남은 회차: %s)"
                         % (s.last, t, " ".join(hm(h) for h in s.avail or [] if free(h)) or "없음"))
                s.last = t
            s.n, s.pending = s.n + 1, s.pending + 1
            s.flying[s.n] = (t, ck.srv())
            self.one(bodies[t], "%s %s" % (label, t), lambda r, t=t, k=s.n: done(r, t, k))

        def refresh():
            at = ck.srv()

            def got(hs):
                if hs is None or at < s.avail_at:
                    return
                s.avail, s.avail_at = hs, at
                s.empty = s.empty + 1 if at > self.open_at + 500 and not any(free(h) for h in hs) else 0
            self.poll(got)

        refresh()
        fire()   # 정한 시점의 첫 요청
        nxt, nxt_poll = first + s.gap, first + 400
        while True:
            time.sleep(max(1, min(10, min(nxt, nxt_poll) - ck.srv())) / 1000)
            self.drain()
            now = ck.srv()
            if s.won or s.fatal:
                break
            if now > self.open_at + STREAM_FOR:
                self.why = "오픈 뒤 %d초 동안 잡지 못했습니다" % (STREAM_FOR // 1000)
                break
            if s.empty >= 3:
                self.why = "남은 회차가 없습니다"
                break
            if not a.fallback and a.time in bad:
                self.why = "목표 회차가 마감됐습니다 (대체 회차는 잡지 않는 설정)"
                break
            if now >= nxt_poll:
                refresh()
                nxt_poll = now + 400
            if now >= nxt:
                if now >= s.quiet and not (s.judged >= 2 and now < s.j + 2900):
                    fire()
                nxt = max(nxt + s.gap, now + 1)
        end = now_ms() + 5000   # 날아가 있는 응답을 마저 받는다
        while not s.won and s.pending > 0 and now_ms() < end:
            time.sleep(0.01)
            self.drain()
        if s.won:
            if s.won["t"] != a.time:
                self.log("목표 %s 대신 %s 회차를 잡았습니다." % (a.time, s.won["t"]))
            return s.won
        if s.fatal:
            self.why = "로그인·계정 문제 (%s)" % s.fatal
        self.log("요청 끝 (보낸 예약 요청 %d건 중 서버가 판정한 것 %d건, 마감 확인된 회차 %s): %s"
                 % (s.n, s.judged, " ".join(sorted(bad)) or "없음", self.why))
        return None

    # ---- 전체 흐름
    def run(self):
        keep_awake(True)
        try:
            return self._run()
        finally:
            keep_awake(False)

    def _run(self):
        a, ck = self.a, self.ck
        ck.sync(4000, self.cancel)
        self.pause(0.001)
        self.tab = main_tab(a.port)
        self.prepare()
        self.now = a.open_ms is None or a.open_ms < ck.srv() + NOW_DELAY
        self.open_at = ck.srv() + NOW_DELAY if self.now else a.open_ms
        if self.now and a.open_ms is not None:
            self.log("오픈 시각이 이미 지났습니다. 지금 바로 시도합니다.")
        name = self.st["bizItem"]["name"]
        note = "  [연습 모드: 예약 요청은 보내지 않음]" if a.dry else ""
        self.log("대상: %s / %s / %s %s%s" % (dig(self.st, "business", "rawNames", "serviceName"), name, a.day, a.time, note))
        self.log("계정: %s. 오픈 %s, 첫 요청 %s, 이후 %s초마다 다시 보냄(오픈 뒤 %d초까지)%s. 상품 오픈 설정: %s"
                 % (mask_id(self.acc), "없음(지금 바로)" if self.now else
                    dt.datetime.fromtimestamp(self.open_at / 1000, KST).strftime("%Y-%m-%d %H:%M:%S"),
                    send_text(a.send_ms), secs(a.gap_ms), STREAM_FOR // 1000,
                    ", 마감 시 대체 회차: %s" % fallback_text(a.fallback) if a.fallback else "",
                    json.dumps(dig(self.st, "bizItem", "bookableSettingJson"), ensure_ascii=False)))
        probe = None   # 지금 있는 아무 회차로 본문을 미리 만들어 본다 (문항 답 누락 같은 문제를 지금 드러내려고)
        for i in range(8):
            day = (dt.datetime.now(KST) + dt.timedelta(days=i)).strftime("%Y-%m-%d")
            probe = (hourly(self.tab, a.biz, a.item, day) or [None])[0]
            if probe:
                break
        if probe:
            b = self.build(probe)
            self.log("신청서 미리 만들기 성공 (%d개 항목). 문항 답: %s 가격 %s"
                     % (len(b), json.dumps([[f.get("title"), f.get("value")] for f in b["customFormInputJson"]],
                                           ensure_ascii=False), b["price"]))
        else:
            self.log("미리 만들어 볼 회차가 없습니다 (오픈 때 처음 만듭니다)")

        # 대기: 오픈 80초 전까지 10분마다 로그인 점검
        checked = now_ms()
        while self.open_at - ck.srv() > PREP:
            self.pause(min(self.open_at - ck.srv() - PREP, NAP) / 1000)
            if rebase():
                self.log("PC 시계가 건너뛰었습니다 (잠들었다 깬 것으로 보임). 서버 시계를 다시 잽니다.")
                ck.sync(4000, self.cancel)
            if now_ms() - checked > CHECK_EVERY and self.open_at - ck.srv() > PREP * 1.25:
                checked = now_ms()
                self.check_login()
        if not self.now and ck.srv() > self.open_at:
            self.log("경고: 오픈 시각이 이미 지났습니다 (PC 가 잠들었을 수 있습니다). 바로 시도합니다.")
        # 직전: 시계를 다시 재고 토큰·업체 정보를 새로 받는다
        left = self.open_at - ck.srv()
        if left > REFRESH_MIN:
            ck.sync(min(30000, max(1000, left - 8000)), self.cancel)
            self.pause(0.001)
            limit = max(3, min(15, (self.open_at - LEAD - 3000 - ck.srv()) / 1000))   # 오픈 전 조회가 시작되기 전에 끝낸다
            try:
                self.fresh_tab()
                self.st = load_state(self.tab, a.biz, a.item, self.label, limit)
                self.acc = account(self.tab, 5) or self.acc
                self.sup = supply(self.tab, a.biz, a.item, 5) or self.sup
                self.log("직전 갱신 완료 (로그인 %s, 토큰 %d자)"
                         % (self.acc.get("isLoggedIn"), len(self.acc.get("csrfToken") or "")))
                self.note_login(bool(self.acc.get("isLoggedIn")))
            except (CdpError, Abort) as e:
                self.log("직전 갱신 실패, 이전 값 사용: %s" % e)
                self.back_home()
        # 오픈 전: 조회만, 1초마다 (응답을 기다리지 않는다)
        t = self.open_at - LEAD
        while t <= self.open_at - 2000:
            if ck.srv() <= t + 500:
                self.until(t)
                self.poll()
                if self.logged_out and self.open_at - t <= 10000:
                    self.relogin()
            t += 1000
        fire_at = self.open_at + a.send_ms
        self.log("첫 요청 예정: %s = 서버 시각 %s 에 보냄 (가는 데 약 %dms → 서버에는 %s 도착 예상). 시계 오차 ±%dms"
                 % (send_text(a.send_ms), ck.stamp(fire_at), ck.one_way, send_text(a.send_ms + ck.one_way), ck.err))
        self.until(min(self.open_at - 400, fire_at - 350))
        self.poll()   # 연결 데우기 겸 마지막 조회
        self.pause(0.001)
        self.sending = True   # 여기부터는 중단할 수 없다
        self.on_event("send")
        self.until(fire_at)
        while not self.input:   # 회차가 아직 안 보이면 0.2초마다 조회하다가 보이는 즉시 보낸다
            if self.build_err:
                raise Abort(self.build_err)
            if ck.srv() > self.open_at + 60000:
                self.why = "오픈 60초가 지나도록 %s 회차가 나타나지 않았습니다" % a.time
                break
            hs = self.poll_wait()
            if not self.input and hs and ck.srv() > self.open_at + 3000:
                self.why = "회차는 열렸지만 %s 이 없습니다 (있는 회차: %s)" % (a.time, " ".join(hm(h) for h in hs))
                break
            if not self.input:
                time.sleep(0.2)
        won = self.shoot_stream(name) if self.input else None
        time.sleep(1.5)   # 날아가 있는 조회 응답을 받아 기록에 남긴다
        self.drain()
        if a.dry:
            self.log("[연습 모드] 실제 예약 요청은 보내지 않았습니다 (가짜 응답, 조회 %d회·예약 요청 %d건)." % (self.polls, self.sent))
            return bool(won), ("연습 끝: 가짜 응답으로 %s 회차까지 진행했습니다. 실제 예약은 만들지 않았습니다." % won["t"]
                               if won else "연습 끝: %s" % (self.why or "목표 회차를 찾지 못했습니다"))
        if not won:
            hs = hourly(self.tab, a.biz, a.item, a.day)
            self.log("현재 %s: %s" % (a.day, slots_text(hs or [])))
            return False, "예약 실패: %s.\n네이버 예약 내역에서 한 번 더 확인하세요." % (self.why or "예약 요청을 보내지 못했습니다")
        data = won["data"]
        url = data.get("url")   # 네이버페이 업체는 { pc, mobile } 묶음으로 온다
        pay = url if isinstance(url, str) else (dig(url, "pc") or dig(url, "mobile"))
        if pay:
            self.log("결제 필요: %s %s" % (data.get("provider") or "", pay))
        try:
            self.tab.send("Page.navigate", {"url": pay or "https://%s/my/bookings/%s" % (HOST, data["bookingId"])})
            self.tab.send("Page.bringToFront")
        except CdpError as e:
            self.log("결제 화면 이동 실패: %s" % e)
        release_tab()   # 이 탭은 이제 결제 화면이다: 다음 조회·실행이 덮어쓰지 않게 손을 뗀다
        return True, ("예약 성공: %s %s %s (예약번호 %s)\n\n%s"
                      % (name, a.day, won["t"], data["bookingId"],
                         "크롬 창에 결제 화면을 띄웠습니다. 지금 직접 결제하세요 — 결제하지 않으면 예약이 취소됩니다." if pay
                         else "크롬 창의 예약 내역에서 확인하세요."))


def run(a, cancel=None, on_event=None):
    """(성공 여부, 사용자에게 보일 문구)"""
    return Run(a, cancel, on_event).run()
