#!/usr/bin/env python3
"""비트포비아 던전(xdungeon.net) 예약 요청(act=make)을 서버 시각 기준 정해진 시각 1초 전부터 0.2초마다 발사.
구조는 zero-dive/zeroworld_fire.py 를 복사·수정한 것이다(GUI 전용, CLI 없음).

크롬 3개(세션 3개)를 직접 띄워 사이트가 보여 주는 캡챠를 사람이 입력한다. 세션(PHPSESSID)은 그 크롬에서 읽고,
대기 중엔 5분마다 세션을 살려둔다. 성공 응답(결제 페이지 링크)은 같은 크롬에서 연다(1회용 링크).
결제는 하지 않는다 — 그 크롬 창에서 사람이 직접 한다.
"""
import datetime as dt
import email.utils
import html
import http.client
import re
import threading
import time
import urllib.parse
import urllib.request
from urllib.parse import urlencode

# ── 고정값 ────────────────────────────────────────────
BASE = "https://xdungeon.net"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36")
MAIN = "/layout/res/home.php?go=rev.main&s_zizum={}&rev_days={}"
MAKE = "/layout/res/home.php?go=rev.make&crypt_data="
# (번호, 이름, 오픈 시각) — 사이트 예약안내 공지 기준(바뀔 수 있음). 예약일 6일 전 이 시각에 하루치가 열린다
ZIZUMS = [("3", "홍대던전", "13:00"), ("1", "던전101", "14:00"), ("5", "홍대던전Ⅲ", "15:00"),
          ("2", "강남던전", "16:00"), ("4", "강남던전Ⅱ", "17:00"), ("6", "던전루나(강남)", "18:00"),
          ("9", "던전스텔라(강남)", "19:00"), ("7", "서면던전(부산)", "20:00"), ("10", "서면던전 레드(부산)", "21:00")]
OPEN_DAYS_BEFORE = 6
# 오픈시각 T 기준 발사 시점(ms), 서버시각 절대값으로 쏜다. T 이후로는 안 쏘고 응답만 기다린다.
#  T-1.0 ~ T-0.3: 0.1초마다, 단 응답 대기 중인 요청이 MAX_INFLIGHT 개 이상이면 그 발은 건너뜀
#  T-0.2, T-0.1, T: 대기 개수와 상관없이 무조건 발사
LIMITED_MS = list(range(-1000, -200, 100))
FORCED_MS = [-200, -100, 0]
MAX_INFLIGHT = 2  # 세션 하나당
SESSIONS = 3      # 크롬(세션) 개수 — 세션마다 캡챠를 따로 입력
STAGGER_MS = 33   # 세션 k 는 시간표를 k*33ms 앞당겨 쏴서 세 세션이 0.1초 사이를 나눠 채운다
TIMEOUT = 60      # 요청 하나당 응답 대기(초)


class Abort(Exception):
    """사용자에게 보여줄 문구로 중단. GUI는 오류 창."""


log = lambda m: print(m, flush=True)   # GUI가 xf.log = app.log 로 바꿔 끼운다


def get(path):
    req = urllib.request.Request(BASE + path, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def theme_boxes(page):
    """rev.main 화면의 테마 박스 {theme_num: {"title", "times"(마감 포함 전체), "crypts"{시각: crypt}(열린 슬롯만)}}"""
    out = {}
    for box in page.split('<div class="box">')[1:]:
        box = box.split("<!-- box -->")[0]          # 마지막 박스 뒤의 예약안내·퀵메뉴(<p class="tit">예약 등) 제외
        num = re.search(r"_fun_theme_view\('(\d+)'\)", box)
        tit = re.search(r'<p class="tit">(.*?)</p>', box, re.S)
        if not (num and tit):
            continue
        times, crypts = [], {}
        for li in re.findall(r'<li class="[^"]*">(.*?)</li>', box, re.S):
            body = re.sub(r"<!--.*?-->", "", li, flags=re.S)   # 주석 속 옛 링크 무시
            t = re.sub(r"<[^>]+>|SALE|\s", "", body)
            times.append(t)
            m = re.search(r"crypt_data=([^\"'&]+)", body)
            if m:
                crypts[t] = m.group(1)
        out[num.group(1)] = {"title": html.unescape(tit.group(1)).strip(), "times": times, "crypts": crypts}
    return out


def list_themes(zizum, day):
    """{theme_num: 테마명}. 안 열린 날짜에서도 테마 목록은 읽힌다."""
    return {n: b["title"] for n, b in theme_boxes(get(MAIN.format(zizum, day))).items()}


def read_make(crypt):
    """빈자리 예약 화면(rev.make)에서 (금액 dict | None, person_max, 인원 목록). 읽기만 한다."""
    page = get(MAKE + crypt)
    form = dict(re.findall(r"<input\s+type=hidden\s+name=(\w+)\s+value='([^']*)'", page))
    prices = {f"price{n}": form[f"price{n}"] for n in range(2, 8) if f"price{n}" in form}
    return (prices if "price2" in prices else None, form.get("person_max", "6"),
            re.findall(r"<option value='(\d+)'>\d+명", page))


def lookup(zizum, theme_num, day, today=None):
    """시간표·time_index 는 day 가 열렸으면 day, 아니면 열린 날짜 중 같은 요일 → 같은 평일/주말 → 가까운 날 순으로(실측: 평일·주말 시간표가 다름),
    금액·인원은 이 테마 빈자리 rev.make 에서."""
    today = today or dt.date.today()
    target = dt.date.fromisoformat(day)
    last = min(target, today + dt.timedelta(days=OPEN_DAYS_BEFORE))
    cands = [last - dt.timedelta(days=k) for k in range((last - today).days + 1)]
    cands.sort(key=lambda d: (d.weekday() != target.weekday(), (d.weekday() >= 5) != (target.weekday() >= 5), target - d))
    r = {"times": None, "src": None, "prices": None, "person_max": "6",
         "persons": [str(n) for n in range(2, 7)], "price_src": None}
    for d in cands:
        d = d.isoformat()
        b = theme_boxes(get(MAIN.format(zizum, d))).get(theme_num)
        if not b or not b["times"]:
            continue
        if r["times"] is None:
            r["times"], r["src"] = b["times"], d
        if b["crypts"]:
            prices, pmax, persons = read_make(next(iter(b["crypts"].values())))
            if prices:
                r.update(prices=prices, person_max=pmax, persons=persons or r["persons"], price_src=d)
                break
    if r["times"] is None:
        raise Abort("✖ 열린 날짜에서 이 테마 시간표를 찾지 못했습니다")
    return r


def captcha_url(zizum, today=None):
    """오늘~6일 뒤를 차례로 보고 처음 나온 빈자리 rev.make 주소(사이트 JS 가 캡챠를 띄운다). 없으면 None."""
    today = today or dt.date.today()
    for k in range(OPEN_DAYS_BEFORE + 1):
        for b in theme_boxes(get(MAIN.format(zizum, today + dt.timedelta(days=k)))).values():
            if b["crypts"]:
                return BASE + MAKE + next(iter(b["crypts"].values()))
    return None


def default_open(zizum, day):
    hh = dict((n, t) for n, _, t in ZIZUMS)[zizum]
    return f"{dt.date.fromisoformat(day) - dt.timedelta(days=OPEN_DAYS_BEFORE)} {hh}:00"


def parse_open_at(at_s, now=None):
    """발사시각 fire_at = 오픈시각 - 1초. 서버 시각 기준 "YYYY-MM-DD HH:MM:SS"."""
    try:
        fire_at = dt.datetime.fromisoformat(at_s) - dt.timedelta(seconds=1)
    except ValueError:
        raise Abort(f'✖ 발사시각 형식: "2026-12-08 10:00:00" (받은 값: {at_s})')
    if ((now or dt.datetime.now()) - fire_at).total_seconds() > 60:
        raise Abort(f"✖ 발사시각 {at_s} 이 이미 지났음")
    return fire_at


def server_offset(timeout=6):
    """서버 Date 헤더(초 단위)가 바뀌는 순간을 잡아 (서버시각 - 내 시각, 오차) 를 초 단위로 구한다."""
    host = urllib.parse.urlparse(BASE)
    conn_cls = http.client.HTTPSConnection if host.scheme == "https" else http.client.HTTPConnection
    conn, prev, end = None, None, time.time() + timeout
    while time.time() < end:
        try:
            conn = conn or conn_cls(host.netloc, timeout=5)
            t0 = time.time()
            conn.request("HEAD", "/layout/images/ico/ico_refresh.png", headers={"User-Agent": UA})
            r = conn.getresponse()
            r.read()
            t1 = time.time()
            if r.getheader("Connection", "").lower() == "close":
                conn.close()
                conn = None
        except (OSError, http.client.HTTPException):
            conn = None
            continue
        mid, s = (t0 + t1) / 2, email.utils.parsedate_to_datetime(r.getheader("Date")).timestamp()
        if prev and s > prev[1]:  # 초가 넘어간 경계는 직전 샘플과 이번 샘플 사이
            return s - (prev[0] + mid) / 2, (mid - prev[0]) / 2
        prev = (mid, s)
    raise Abort("✖ 서버 시간 측정 실패 (Date 헤더 변화를 못 잡음)")


def parse(resp):
    """성공 시 결제 페이지 URL, 아니면 None.
    성공 응답: location.href='../../layout/res/home.php?go=rev.toss&code=...'"""
    m = re.search(r"location\.href\s*=\s*[\"']([^\"']*go=rev\.toss[^\"']*)", resp)
    return urllib.parse.urljoin(BASE + "/core/res/", m.group(1)) if m else None


def make_form(j, code):
    m1, m2, m3 = j["mobile"].split("-")
    return {"person": j["person"], "name": j["name"], "mobile1": m1, "mobile2": m2, "mobile3": m3,
            "coupon": "", "coupon_exe": "N", "input_captcha": code,
            "agree_all": "on", "agree_a": "on", "agree_b": "on", "agree_c": "on",
            "zizum_num": j["zizum"], "theme_num": j["theme_num"], "rev_days": j["day"],
            "time_index": j["time_index"], "time": j["time"], "person_max": j["person_max"], **j["prices"],
            # shortcut: 이벤트 할인(event_data) 미반영 — 할인 있는 날이면 금액 불일치로 거절될 수 있음
            "theme_price": j["amount"], "dc_price": 0, "price": j["amount"],
            "act": "make", "layout_folder": "layout/res"}


# 사이트 /core/captcha/jscript.captcha.js 와 같은 호출. 빈자리 화면이 없을 때만 쓴다(실측 검증 전)
INJECT_JS = """
var i = document.createElement('img'); i.id = 'captcha_img'; i.width = 120; i.height = 60;
i.style.cssText = 'position:fixed;top:80px;left:20px;z-index:2147483646;background:#fff;border:1px solid #000;cursor:pointer';
i.onclick = function () { $.post('/core/captcha/session.php', function () { i.src = '/core/captcha/image.php?t=' + Date.now(); }); };
document.body.appendChild(i); i.click();
"""


def open_browser(k, url):
    """url 을 띄운 크롬(k번째, 창을 옆으로 나란히). 사람이 캡챠를 읽는 용도. 크롬마다 세션이 따로다."""
    from selenium import webdriver  # keyes-venv312 에만 있음
    o = webdriver.ChromeOptions()
    o.add_experimental_option("detach", True)  # 스크립트 끝나도 창 유지 (결제용)
    o.add_argument("--lang=ko-KR")
    d = webdriver.Chrome(options=o)
    w = d.execute_script("return screen.availWidth")
    d.set_window_rect(x=max(0, min(40 + k * 480, w - 760)), y=40, width=760, height=900)
    d.get(url)
    if not d.execute_script("return !!document.getElementById('captcha_img')"):
        d.execute_script(INJECT_JS)
        log(f"  [S{k + 1}] 빈자리 예약 화면이 없어 예약 화면 밖에서 캡챠를 받음 (실측 검증 전 방식)")
    return d


# 화면에 그려진 이미지가 새로 로드됐는지 확인(다시 요청하지 않으므로 코드가 바뀌지 않음)
SNAP_JS = """
var i = document.getElementById('captcha_img');
if (!i || !i.complete || !i.naturalWidth || i.src === arguments[0]) return null;
var c = document.createElement('canvas'); c.width = i.naturalWidth; c.height = i.naturalHeight;
c.getContext('2d').drawImage(i, 0, 0);
return [i.src, c.toDataURL('image/png').split(',')[1]];
"""


def save_captcha(d, old_src=None, timeout=10):
    """크롬에 뜬 캡챠(old_src 와 다른 새 이미지)가 로드되길 기다려 src 반환. 파일로 저장하지 않는다."""
    end = time.time() + timeout
    while time.time() < end:
        r = d.execute_script(SNAP_JS, old_src)
        if r:
            return r[0]
        time.sleep(0.2)
    log("  ! 캡챠 이미지 로드 확인 실패 — 크롬 화면을 보고 입력하세요")
    return old_src


COLORS = ["#e53935", "#1e88e5", "#43a047", "#fb8c00", "#8e24aa"]
MARK_JS = """
var k = arguments[0], c = arguments[1];
document.title = 'S' + k + ' ◀ 이 창 캡챠를 [S' + k + '] 에 입력';
var b = document.createElement('div');
b.textContent = 'S' + k + '  ◀ 입력 칸 [S' + k + '] 에 이 창의 캡챠를 입력';
b.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483647;padding:14px;font:bold 28px sans-serif;'
  + 'color:#fff;text-align:center;background:' + c;
document.body.appendChild(b);
var i = document.getElementById('captcha_img');
if (i) { i.style.outline = '6px solid ' + c; i.scrollIntoView({block: 'center'}); }
"""


def mark_session(d, k):
    """창 제목·상단 띠·캡챠 테두리를 세션 번호/색으로 표시 — 다른 창 캡챠를 넣는 실수 방지."""
    d.execute_script(MARK_JS, k, COLORS[(k - 1) % len(COLORS)])


def read_captcha(d, label, ask):
    """크롬 화면의 캡챠를 사람이 읽어 입력. ask(프롬프트) 가 "" 를 돌려주면 새 이미지."""
    src = save_captcha(d)
    while True:
        code = ask(f"{label}크롬 화면의 자동등록방지 코드 (엔터=새 이미지): ").strip()
        if re.fullmatch(r"\d{5}", code):
            return code
        if code:
            log(" 숫자 5자리만")  # 오타면 같은 이미지 그대로 다시 입력
        else:
            d.execute_script("document.getElementById('captcha_img').click()")
            src = save_captcha(d, src)


def open_sessions(j, ask, cancel=None):
    """크롬 SESSIONS 개를 차례로 띄워 캡챠를 사람이 입력받고 세션 dict 목록을 만든다. ask(번호) 는 입력 문자열 반환."""
    sessions = []
    names = ["빨강", "파랑", "초록", "주황", "보라"]
    for k in range(SESSIONS):
        if cancel is not None and cancel.is_set():
            raise Abort("대기를 취소했습니다")
        url = captcha_url(j["zizum"]) or BASE + MAIN.format(j["zizum"], dt.date.today())   # url(crypt)은 로그에 남기지 않는다
        d = open_browser(k, url)
        mark_session(d, k + 1)
        label = f"[S{k + 1} {names[k % len(names)]}] "
        log(f"  {label}지금 보이는 크롬 창(상단 {names[k % len(names)]} 띠 'S{k + 1}') 의 캡챠를 입력하세요")
        while True:
            code = read_captcha(d, label, lambda _p, k=k: ask(k + 1))
            if code not in [o["code"] for o in sessions]:
                break
            log(f"  ! 앞 세션과 같은 코드 {code} — 다른 창 캡챠를 넣은 것 같아요. S{k + 1} 창을 보고 다시 입력")
        d.minimize_window()  # 입력 끝난 창은 내려서 다음 창 캡챠만 보이게
        cookie = "; ".join(f"{c['name']}={c['value']}" for c in d.get_cookies())
        if "PHPSESSID=" not in cookie:
            raise Abort(f"✖ {label}크롬에서 PHPSESSID 를 못 읽음")
        if any(cookie == o["cookie"] for o in sessions):
            raise Abort(f"✖ {label}앞 크롬과 세션이 같음 — 세션이 분리되지 않았음")
        ua = d.execute_script("return navigator.userAgent") or UA
        sessions.append({
            "k": k + 1, "d": d, "code": code, "cookie": cookie, "threads": [], "n": 0, "skipped": 0,
            "bad": threading.Event(), "body": urlencode(make_form(j, code)).encode(),
            "keep": MAIN.format(j["zizum"], dt.date.today()),
            "headers": {"User-Agent": ua, "Origin": BASE, "Content-Type": "application/x-www-form-urlencoded",
                        "Referer": BASE + MAIN.format(j["zizum"], j["day"]), "Cookie": cookie}})
        log(f"  {label}캡챠 {code} / 세션 확인됨")
    return sessions


def wait_open(fire_at, sessions, notify=lambda k, v: None, cancel=None):
    """서버시각 fire_at 까지 대기(세션 유지 포함). 마지막으로 잰 offset(서버시각 - 내 시각)을 반환."""
    cancel = cancel or threading.Event()

    def keepalive(se):  # 세션 만료(PHP 기본 24분) 방지 — 캡챠는 세션에 저장돼 있음. GET 만 보낸다
        try:
            urllib.request.urlopen(urllib.request.Request(BASE + se["keep"], headers=se["headers"]), timeout=10).read()
        except Exception as e:
            log(f"  [S{se['k']}] 세션 유지 요청 실패: {e}")

    offset, err = server_offset()
    notify("offset", offset)
    log(f"  서버시각 = 내 시각 {offset:+.3f}초 (오차 ±{err:.3f}초)")
    now_srv = lambda: dt.datetime.fromtimestamp(time.time() + offset)
    remeasured = (fire_at - now_srv()).total_seconds() <= 600  # 오래 기다리면 시계가 흐를 수 있어 직전에 한 번 더
    last_ping = time.time()
    while (left := (fire_at - now_srv()).total_seconds()) > 0:
        if not remeasured and left <= 120:
            offset, err = server_offset()
            notify("offset", offset)
            remeasured = True
            log(f"  재측정: {offset:+.3f}초 (오차 ±{err:.3f}초)")
            continue
        if time.time() - last_ping > 300:
            for se in sessions:
                keepalive(se)
            last_ping = time.time()
        cancel.wait(min(left, 30))
        if cancel.is_set():
            raise Abort("대기를 취소했습니다")
    return offset


def fire_plan(target):
    return sorted((target + dt.timedelta(milliseconds=ms - i * STAGGER_MS), i, ms in FORCED_MS)
                  for i in range(SESSIONS) for ms in LIMITED_MS + FORCED_MS)


def fire(sessions, fire_at, offset, notify=lambda k, v: None):
    """발사 → 늦은 응답 대기 → 첫 성공 링크만 그 세션 크롬에서 연다. 결과 문구를 log 하고 반환."""
    now_srv = lambda: dt.datetime.fromtimestamp(time.time() + offset)
    done, lock, won, counts = threading.Event(), threading.Lock(), [], {}
    pending = {}  # (세션, 번호) -> 보낸 시각. 응답이 오면 지운다

    def shoot(se, n):
        t0 = now_srv()
        with lock:  # 응답을 못 받고 끝나도 무엇을 언제 보냈는지 남도록 보내는 순간에도 기록
            pending[(se['k'], n)] = t0
            log(f"  S{se['k']} #{n:<3} 보냄 {t0:%H:%M:%S.%f}"[:-3] + " …")
        try:
            req = urllib.request.Request(BASE + "/core/res/rev.act.php", data=se["body"], headers=se["headers"])
            # 오픈 순간 서버가 오래 멈출 수 있어 늦게 온 성공 응답도 받으려고 길게
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                resp = r.read().decode("utf-8", "replace")
        except Exception as e:
            resp = f"(요청 실패: {e})"
        t1 = now_srv()
        url = parse(resp)
        alert = re.search(r"alert\(['\"](.*?)['\"]\)", resp)
        what = "성공 " + url if url else alert.group(1) if alert else resp.strip()[:200]
        key = "성공" if url else what
        with lock:
            pending.pop((se['k'], n), None)
            counts[key] = counts.get(key, 0) + 1
            log(f"  S{se['k']} #{n:<3} 보냄 {t0:%H:%M:%S.%f}"[:-3] + f" → 응답 {t1:%H:%M:%S.%f}"[:-3]
                + f" ({(t1 - t0).total_seconds():5.2f}초) {what}")
            if url and not done.is_set():
                done.set()
                log(f"★ S{se['k']} #{n} 성공: {url}")
                won.append((se, url))
            elif url:  # 다른 세션이 이미 성공 — 이 링크는 열지 않음 (열지 않아도 서버에 예약이 남을 수 있어 끝에 경고)
                log(f"  S{se['k']} #{n} 추가 성공 링크는 열지 않음 (중복 예약 방지)")
            if "자동등록방지" in resp:  # 실기 확인 항목 — 이 세션 코드가 틀렸거나 소모됨
                if not se["bad"].is_set():
                    log(f"  S{se['k']} 캡챠 오류 → 이 세션은 발사 중단")
                se["bad"].set()

    target = fire_at + dt.timedelta(seconds=1)  # 사용자가 준 오픈시각 T
    notify("sending", None)
    for at, i, forced in fire_plan(target):
        se = sessions[i]
        if done.is_set():
            with lock:
                log("  성공 응답을 받아 남은 발사 중단")
            break
        if se["bad"].is_set():
            continue
        while (left := (at - now_srv()).total_seconds()) > 0:
            time.sleep(min(left, 0.01))
        if not forced and sum(th.is_alive() for th in se["threads"]) >= MAX_INFLIGHT:
            se["skipped"] += 1
            with lock:
                log(f"  S{se['k']} 건너뜀 {at:%H:%M:%S.%f}"[:-3] + f" (응답 대기 {MAX_INFLIGHT}개 차 있음)")
            continue
        se["n"] += 1
        th = threading.Thread(target=shoot, args=(se, se["n"]), daemon=True)
        th.start()
        se["threads"].append(th)
    # 발사가 끝나도 늦게 오는 응답을 기다린다 — 그중 성공이 오면 바로 연다 (1회용 링크, 그 세션의 크롬)
    alive = lambda: any(th.is_alive() for se in sessions for th in se["threads"])
    if alive() and not won:
        with lock:
            log(f"  발사 종료, 남은 응답 대기 {len(pending)}개 (최대 {TIMEOUT}초)...")
            log("  응답 대기 중: " + ", ".join(f"S{k} #{n}({t:%S.%f}"[:-3] + ")" for (k, n), t in sorted(pending.items(), key=lambda x: x[1])))
    opened, wait_end = False, time.time() + TIMEOUT + 5
    while True:
        if won and not opened:
            se, url = won[0]
            se["d"].maximize_window()
            # d.get 은 페이지가 다 뜰 때까지 막혀서 서버가 느리면 죽는다 → 이동만 시키고 로딩은 크롬에 맡김
            se["d"].execute_script("location.href = arguments[0]", url)
            opened = True
        if not alive() or time.time() > wait_end:
            break
        time.sleep(0.05)
    with lock:
        left_over = dict(pending)
    if left_over:
        log(f"  끝까지 응답 없음 {len(left_over)}개: " + ", ".join(f"S{k} #{n}({t:%S.%f}"[:-3] + ")" for (k, n), t in sorted(left_over.items(), key=lambda x: x[1])))
    log("  응답 집계: " + " / ".join(f"{k} {v}" for k, v in counts.items()))
    for se in sessions:
        log(f"  S{se['k']}: {se['n']}회 발사, 대기 초과로 건너뜀 {se['skipped']}회" + (" (캡챠 오류)" if se["bad"].is_set() else ""))
    unsure = len(left_over) + sum(v for k, v in counts.items() if k.startswith("(요청 실패"))
    if counts.get("성공", 0) > 1:
        log(f"  ! 성공 응답이 {counts['성공']}개 — 예약이 2건 생겼을 수 있습니다. 사이트 '예약확인 및 취소'에서 확인하고 하나는 취소하세요")
    if unsure and not won:
        log(f"  ! 응답을 못 받았거나 실패한 요청 {unsure}개 — 서버에는 예약됐을 수 있습니다. 문자·사이트 '예약확인 및 취소'로 확인하세요")
    result = "결과: " + (f"성공 — S{won[0][0]['k']} 크롬에 결제 페이지가 열렸습니다. 그 창에서 10분 안에 가상계좌를 발급받아 예약자명으로 입금하세요" if won else
                       "캡챠 오류로 전부 중단" if all(se["bad"].is_set() for se in sessions) else "성공 응답 없음")
    log(result)
    return result
