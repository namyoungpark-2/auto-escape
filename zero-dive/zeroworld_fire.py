#!/usr/bin/env python3
"""제로월드 다이브(zeroworldkorea.com, s_subj=B) 예약 요청(act=make)을 서버 시각 기준
정해진 시각 1초 전부터 0.2초마다 발사. 구조는 xdungeon_fire.py 와 같다.

스크립트가 크롬 3개(세션 3개)를 직접 띄워 예약 페이지를 열고, 각 화면의 캡챠를 보고 터미널에 숫자만 입력하면 된다.
세션(PHPSESSID)은 그 크롬에서 읽고, 대기 중엔 5분마다 세션을 살려둔다. 서버가 다음 단계
(rev.make.exe.php)로 보내는 응답이 오면 같은 크롬에서 그 페이지를 연다 (1회용 링크).
크롬은 스크립트가 끝나도 열려 있다. 화면의 캡챠 이미지는 이 스크립트 폴더의 zeroworld_captcha.png 로도 저장된다.

사용: ~/keyes-venv312/bin/python ~/escape/zero-dive/zeroworld_fire.py <날짜> <시간> "<오픈 날짜 시각>"
예)   ~/keyes-venv312/bin/python ~/escape/zero-dive/zeroworld_fire.py 2026-12-22 18:50 "2026-12-08 10:00:00"
"""
import base64
import datetime as dt
import email.utils
import html
import http.client
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request

# ── 고정값 ────────────────────────────────────────────
ZIZUM_NUM, S_SUBJ = "2", "B"          # 제로월드 다이브 건대점
THEME_NUM = "40"                      # 39 인터뷰 (INTERVIEW) / 38 오르골 (ORGEL) / 40 타쿠의 심야괴담
PERSON = "3"
NAME, MOBILE = "홍길동", "010-0000-0000"   # 사이트가 010-0000-0000 (13자) 형식을 요구

BASE = "https://zeroworldkorea.com"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36")
# 오픈시각 T 기준 발사 시점(ms), 서버시각 절대값으로 쏜다. T 이후로는 안 쏘고 응답만 기다린다.
#  T-1.0 ~ T-0.3: 0.1초마다, 단 응답 대기 중인 요청이 MAX_INFLIGHT 개 이상이면 그 발은 건너뜀
#  T-0.2, T-0.1, T: 대기 개수와 상관없이 무조건 발사
# 같은 세션 요청은 서버에서 하나씩 처리되므로(PHP 세션 잠금 추정) 많이 쌓아봐야 서로 막기만 한다.
LIMITED_MS = list(range(-1000, -200, 100))
FORCED_MS = [-200, -100, 0]
MAX_INFLIGHT = 2  # 세션 하나당
SESSIONS = 3      # 크롬(세션) 개수 — 세션마다 캡챠를 따로 입력. 서버는 세션끼리는 동시에 처리한다
STAGGER_MS = 33   # 세션 k 는 시간표를 k*33ms 앞당겨 쏴서 세 세션이 0.1초 사이를 나눠 채운다 (정각 이후로는 안 넘어감)
TIMEOUT = 60  # 요청 하나당 응답 대기(초)
SEL = "/core/res/rev.make.sel.php"


def post(path, data):
    req = urllib.request.Request(BASE + path, data=urllib.parse.urlencode(data).encode(),
                                 headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def prepare(day, time_):
    """(theme_time_num, 테마명, 인원별 금액표시). 시간 목록은 오픈 전 날짜도 내려온다."""
    themes = post(SEL, {"act": "theme_list", "zizum_num": ZIZUM_NUM, "rev_days": day,
                        "theme_num": THEME_NUM, "s_subj": S_SUBJ})
    names = dict(re.findall(r"fun_theme_select\('(\d+)'.*?choice-themes__name\">(.*?)</p>", themes, re.S))
    if THEME_NUM not in names:
        sys.exit(f"✖ 테마 {THEME_NUM} 없음 (있는 테마: {names})")
    target = dt.date.fromisoformat(day)
    for week in range(3):  # 오픈 전 다음 날짜는 시간 목록이 0/0 → 1~2주 뒤 같은 요일에서 번호를 읽는다
        src = (target + dt.timedelta(weeks=week)).isoformat()
        tl = post(SEL, {"act": "theme_time_list", "zizum_num": ZIZUM_NUM, "rev_days": src, "theme_num": THEME_NUM})
        times = re.findall(r">([\d:]{5})</a>", tl)
        if times:
            break
    slots = {t: num for num, t in re.findall(r"fun_theme_time_select\('(\d+)','\d+'\)\">([\d:]+)<", tl)}
    if src != day:
        print(f"  ({day} 은 아직 시간 목록이 비어 있어 {src} (같은 요일) 기준 번호 사용)")
    if time_ not in times:
        sys.exit(f"✖ {day} 에 {time_} 시간이 없음 (있는 시간: {', '.join(times)})")
    if time_ not in slots:
        sys.exit(f"✖ {day} {time_} 은 이미 마감 표시")
    sel = post(SEL, {"act": "theme_select", "theme_num": THEME_NUM, "rev_days": day, "theme_time_num": ""})
    persons = dict(re.findall(r"<option value='(\d+)'>\s*\d+명\s*\(\s*([\d,]+원)", sel))
    if PERSON not in persons:
        sys.exit(f"✖ 인원 {PERSON}명 선택 불가 (가능: {', '.join(persons)})")
    return slots[time_], html.unescape(names[THEME_NUM]), persons[PERSON]


def server_offset(timeout=6):
    """서버 Date 헤더(초 단위)가 바뀌는 순간을 잡아 (서버시각 - 내 시각, 오차) 를 초 단위로 구한다."""
    host = urllib.parse.urlparse(BASE)
    conn_cls = http.client.HTTPSConnection if host.scheme == "https" else http.client.HTTPConnection
    conn, prev, end = None, None, time.time() + timeout
    while time.time() < end:
        try:
            conn = conn or conn_cls(host.netloc, timeout=5)
            t0 = time.time()
            conn.request("HEAD", "/layout/images/ico/back_ico.png", headers={"User-Agent": UA})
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
    sys.exit("✖ 서버 시간 측정 실패 (Date 헤더 변화를 못 잡음)")


def parse(resp):
    """성공 시 다음 단계 URL, 아니면 None.
    실측 성공 응답: <script>top.location.href="rev.make.exe.php?code=...&layout_folder=layout/res";</script>"""
    m = re.search(r"location\.href\s*=\s*[\"']([^\"']*rev\.make\.exe\.php[^\"']*)", resp)
    return urllib.parse.urljoin(BASE + "/core/res/", m.group(1)) if m else None


def open_browser(k=0):
    """예약 페이지를 띄운 크롬(k번째, 창을 옆으로 나란히). 사람이 캡챠를 읽는 용도. 크롬마다 세션이 따로다."""
    from selenium import webdriver  # keyes-venv312 에만 있음
    o = webdriver.ChromeOptions()
    o.add_experimental_option("detach", True)  # 스크립트 끝나도 창 유지 (결제/확인용)
    o.add_argument("--lang=ko-KR")
    d = webdriver.Chrome(options=o)
    d.set_window_rect(x=40 + k * 480, y=40, width=760, height=900)
    d.get(f"{BASE}/layout/res/home.php?go=rev.make&s_subj={S_SUBJ}")
    return d


CAPTCHA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "zeroworld_captcha.png")
# 화면에 그려진 이미지를 그대로 PNG 로 (다시 요청하지 않으므로 코드가 바뀌지 않음)
SNAP_JS = """
var i = document.getElementById('captcha_img');
if (!i || !i.complete || !i.naturalWidth || i.src === arguments[0]) return null;
var c = document.createElement('canvas'); c.width = i.naturalWidth; c.height = i.naturalHeight;
c.getContext('2d').drawImage(i, 0, 0);
return [i.src, c.toDataURL('image/png').split(',')[1]];
"""


def save_captcha(d, old_src=None, timeout=10, path=CAPTCHA_FILE):
    """크롬에 뜬 캡챠(old_src 와 다른 새 이미지)가 로드되면 path 로 저장하고 src 반환."""
    end = time.time() + timeout
    while time.time() < end:
        r = d.execute_script(SNAP_JS, old_src)
        if r:
            with open(path, "wb") as f:
                f.write(base64.b64decode(r[1]))
            print(f"  캡챠 이미지 저장: {path}")
            return r[0]
        time.sleep(0.2)
    print("  ! 캡챠 이미지 저장 실패 (로드 안 됨) — 크롬 화면을 보고 입력하세요")
    return old_src


COLORS = ["#e53935", "#1e88e5", "#43a047", "#fb8c00", "#8e24aa"]
MARK_JS = """
var k = arguments[0], c = arguments[1];
document.title = 'S' + k + ' ◀ 이 창 캡챠를 [S' + k + '] 에 입력';
var b = document.createElement('div');
b.textContent = 'S' + k + '  ◀ 터미널 [S' + k + '] 에 이 창의 캡챠를 입력';
b.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483647;padding:14px;font:bold 28px sans-serif;'
  + 'color:#fff;text-align:center;background:' + c;
document.body.appendChild(b);
var i = document.getElementById('captcha_img');
if (i) { i.style.outline = '6px solid ' + c; i.scrollIntoView({block: 'center'}); }
"""


def mark_session(d, k):
    """창 제목·상단 띠·캡챠 테두리를 세션 번호/색으로 표시 — 다른 창 캡챠를 넣는 실수 방지."""
    d.execute_script(MARK_JS, k, COLORS[(k - 1) % len(COLORS)])


def read_captcha(d, label="", path=CAPTCHA_FILE):
    """크롬 화면의 캡챠를 사람이 읽어 입력. 엔터만 치면 새 이미지."""
    src = save_captcha(d, path=path)
    while True:
        code = input(f"{label}크롬 화면의 자동등록방지 코드 (엔터=새 이미지): ").strip()
        if re.fullmatch(r"\d{4,5}", code):  # 실측 4자리(2577)
            return code
        if code:
            print(" 숫자 4~5자리만")  # 오타면 같은 이미지 그대로 다시 입력
        else:
            d.execute_script("document.getElementById('captcha_img').click()")
            src = save_captcha(d, src, path=path)

def main():
    args = sys.argv[1:]
    if len(args) != 3:
        sys.exit(__doc__)
    day, time_, at_s = args
    if not re.fullmatch(r"010-\d{4}-\d{4}", MOBILE):
        sys.exit("✖ MOBILE 은 010-0000-0000 형식")
    # 발사시각은 서버 시각 기준 (1초 전부터)
    try:  # 발사시각은 서버 시각 기준 "YYYY-MM-DD HH:MM:SS" (1초 전부터 쏨)
        fire_at = dt.datetime.fromisoformat(at_s) - dt.timedelta(seconds=1)
    except ValueError:
        sys.exit(f'✖ 발사시각 형식: "2026-12-08 10:00:00" (받은 값: {at_s})')
    if (dt.datetime.now() - fire_at).total_seconds() > 60:
        sys.exit(f"✖ 발사시각 {at_s} 이 이미 지났음")

    theme_time_num, theme_name, price = prepare(day, time_)
    print(f"  대상 : {theme_name} / {day} {time_} (theme_time_num {theme_time_num}) / {PERSON}명 {price}")
    print(f"  예약자: {NAME} {MOBILE}")
    sessions = []
    names = ["빨강", "파랑", "초록", "주황", "보라"]
    for k in range(SESSIONS):
        d = open_browser(k)
        mark_session(d, k + 1)
        label = f"[S{k + 1} {names[k % len(names)]}] "
        print(f"  {label}지금 보이는 크롬 창(상단 {names[k % len(names)]} 띠 'S{k + 1}') 의 캡챠를 입력하세요")
        while True:
            code = read_captcha(d, label, CAPTCHA_FILE.replace(".png", f"_{k + 1}.png"))
            if code not in [o["code"] for o in sessions]:
                break
            print(f"  ! 앞 세션과 같은 코드 {code} — 다른 창 캡챠를 넣은 것 같아요. S{k + 1} 창을 보고 다시 입력")
        d.minimize_window()  # 입력 끝난 창은 내려서 다음 창 캡챠만 보이게
        cookie = "; ".join(f"{c['name']}={c['value']}" for c in d.get_cookies())
        if "PHPSESSID=" not in cookie:
            sys.exit(f"✖ {label}크롬에서 PHPSESSID 를 못 읽음")
        if any(cookie == o["cookie"] for o in sessions):
            sys.exit(f"✖ {label}앞 크롬과 세션이 같음 — 세션이 분리되지 않았음")
        form = {"name": NAME, "mobile": MOBILE, "person": PERSON, "input_captcha": code,
                "zizum_num": ZIZUM_NUM, "rev_days": day, "theme_num": THEME_NUM,
                "theme_time_num": theme_time_num, "act": "make", "s_subj": S_SUBJ}
        sessions.append({
            "k": k + 1, "d": d, "code": code, "cookie": cookie, "threads": [], "n": 0, "skipped": 0,
            "bad": threading.Event(), "body": urllib.parse.urlencode(form).encode(),
            "headers": {"User-Agent": UA, "Origin": BASE, "Content-Type": "application/x-www-form-urlencoded",
                        "Referer": f"{BASE}/layout/res/home.php?go=rev.make&s_subj={S_SUBJ}", "Cookie": cookie}})
        print(f"  {label}캡챠 {code} / 세션 {cookie}")

    def keepalive(se):  # 세션 만료(PHP 기본 24분) 방지 — 캡챠는 세션에 저장돼 있음
        try:
            req = urllib.request.Request(BASE + SEL, headers=se["headers"],
                                         data=urllib.parse.urlencode({"act": "theme_time_list", "zizum_num": ZIZUM_NUM,
                                                                      "rev_days": day, "theme_num": THEME_NUM}).encode())
            urllib.request.urlopen(req, timeout=10).read()
        except Exception as e:
            print(f"  [S{se['k']}] 세션 유지 요청 실패: {e}", flush=True)

    print(f"  발사 : 세션 {SESSIONS}개, 서버시각 {fire_at:%m-%d %H:%M:%S} 부터 세션마다 0.1초마다 (대기 {MAX_INFLIGHT}개까지), "
          f"0.2초 전부터 정각까지 무조건, 이후 응답 대기")

    offset, err = server_offset()
    print(f"  서버시각 = 내 시각 {offset:+.3f}초 (오차 ±{err:.3f}초)")
    now_srv = lambda: dt.datetime.fromtimestamp(time.time() + offset)
    remeasured = (fire_at - now_srv()).total_seconds() <= 600  # 오래 기다리면 시계가 흐를 수 있어 직전에 한 번 더
    last_ping = time.time()
    while (left := (fire_at - now_srv()).total_seconds()) > 0:
        if not remeasured and left <= 120:
            offset, err = server_offset()
            remeasured = True
            print(f"  재측정: {offset:+.3f}초 (오차 ±{err:.3f}초)", flush=True)
            continue
        if time.time() - last_ping > 300:
            for se in sessions:
                keepalive(se)
            last_ping = time.time()
        time.sleep(min(left, 30))

    done, lock, won, counts = threading.Event(), threading.Lock(), [], {}

    def shoot(se, n):
        t0 = now_srv()
        try:
            req = urllib.request.Request(BASE + "/core/res/rev.act.php", data=se["body"], headers=se["headers"])
            # 오픈 순간 서버가 10초 넘게 멈춘 적 있음(실측 13초) — 늦게 온 성공 응답도 받으려고 길게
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
            counts[key] = counts.get(key, 0) + 1
            print(f"  S{se['k']} #{n:<3} 보냄 {t0:%H:%M:%S.%f}"[:-3] + f" → 응답 {t1:%H:%M:%S.%f}"[:-3]
                  + f" ({(t1 - t0).total_seconds():5.2f}초) {what}", flush=True)
            if url and not done.is_set():
                done.set()
                print(f"★ S{se['k']} #{n} 성공: {url}", flush=True)
                won.append((se, url))
            elif url:  # 다른 세션이 이미 성공 — 이 링크는 열지 않음(2단계를 안 열면 확정되지 않음)
                print(f"  S{se['k']} #{n} 추가 성공 링크는 열지 않음 (중복 예약 방지)", flush=True)
            if "자동등록방지코드가 잘못" in resp:  # 실측 문구 — 이 세션 코드가 틀렸거나 소모됨
                if not se["bad"].is_set():
                    print(f"  S{se['k']} 캡챠 오류 → 이 세션은 발사 중단", flush=True)
                se["bad"].set()

    target = fire_at + dt.timedelta(seconds=1)  # 사용자가 준 오픈시각 T
    plan = sorted((target + dt.timedelta(milliseconds=ms - i * STAGGER_MS), i, ms in FORCED_MS)
                  for i in range(SESSIONS) for ms in LIMITED_MS + FORCED_MS)
    for at, i, forced in plan:
        se = sessions[i]
        if done.is_set():
            break
        if se["bad"].is_set():
            continue
        while (left := (at - now_srv()).total_seconds()) > 0:
            time.sleep(min(left, 0.01))
        if not forced and sum(th.is_alive() for th in se["threads"]) >= MAX_INFLIGHT:
            se["skipped"] += 1
            continue
        se["n"] += 1
        th = threading.Thread(target=shoot, args=(se, se["n"]), daemon=True)
        th.start()
        se["threads"].append(th)
    # 발사가 끝나도 늦게 오는 응답을 기다린다 — 그중 성공이 오면 바로 연다 (1회용 링크, 그 세션의 크롬)
    alive = lambda: any(th.is_alive() for se in sessions for th in se["threads"])
    if alive() and not won:
        print(f"  발사 종료, 남은 응답 대기 (최대 {TIMEOUT}초)...", flush=True)
    opened, wait_end = False, time.time() + TIMEOUT + 5
    while True:
        if won and not opened:
            se, url = won[0]
            se["d"].maximize_window()
            # d.get 은 페이지가 다 뜰 때까지 막혀서 서버가 느리면 120초 뒤 죽는다 → 이동만 시키고 로딩은 크롬에 맡김
            se["d"].execute_script("location.href = arguments[0]", url)
            opened = True
        if not alive() or time.time() > wait_end:
            break
        time.sleep(0.05)
    print("  응답 집계: " + " / ".join(f"{k} {v}" for k, v in counts.items()))
    for se in sessions:
        print(f"  S{se['k']}: {se['n']}회 발사, 대기 초과로 건너뜀 {se['skipped']}회" + (" (캡챠 오류)" if se["bad"].is_set() else ""))
    print("결과: " + (f"성공 — S{won[0][0]['k']} 크롬에 열린 페이지를 확인하세요" if won else
          "캡챠 오류로 전부 중단" if all(se["bad"].is_set() for se in sessions) else "성공 응답 없음"))

if __name__ == "__main__":
    main()
