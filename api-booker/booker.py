"""방탈출 예약 API 오픈 시각 연타 (play33·지구별 같은 Laravel 예약 사이트 공용).

사용: /usr/bin/python3 booker.py jobs/<job>.json

- 실행 시점에 새 게스트 세션(쿠키 + <meta name="csrf-token">)을 받아 씀
  → 붙여 넣은 세션 쿠키가 2시간 뒤 만료되는 문제를 피함.
  jobs/<job>.json 에 "cookie"·"csrf" 를 넣으면 그 값을 대신 씀(로그인 필요한 사이트용).
- 서버 Date 헤더의 초 경계를 잡아 서버-로컬 오프셋을 구하고, 서버 시각 open - lead 부터
  응답을 받을 때마다 interval 간격으로 순차 재요청. 201 을 받으면 즉시 중단(중복 예약 방지).
- run_date(YYYY-MM-DD, 서버 기준)와 다르거나 open+late_limit 를 넘겨 시작되면 아무것도 안 보냄
  (Mac 이 늦게 깨어나거나 launchd 가 이듬해 다시 띄우는 경우 대비).
"""
import datetime
import email.utils
import http.cookiejar
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

KST = datetime.timezone(datetime.timedelta(hours=9))
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36")
CTX = ssl.create_default_context()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def log(*a):
    now = datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    print(now, *a, flush=True)


def notify(title, msg):
    try:
        subprocess.run(["osascript", "-e",
                        f'display notification {json.dumps(msg, ensure_ascii=False)} '
                        f'with title {json.dumps(title, ensure_ascii=False)} sound name "Glass"'],
                       timeout=5)
    except Exception:
        pass


def server_date(url):
    """리다이렉트를 따라가지 않고 첫 응답의 Date 헤더만 읽음."""
    op = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=CTX))
    req = urllib.request.Request(url, method="HEAD", headers={"user-agent": UA})
    t0 = time.time()
    try:
        r = op.open(req, timeout=5)
        d = r.headers["Date"]
    except urllib.error.HTTPError as e:  # 302 도 여기로 옴
        d = e.headers["Date"]
    t1 = time.time()
    return email.utils.parsedate_to_datetime(d).timestamp(), t0, t1


def sync_offset(url, tries=3):
    """offset = 서버시각 - 로컬시각. 초 경계 감지를 여러 번 해 RTT 가장 짧은 값을 씀."""
    best = None
    for _ in range(tries):
        prev, _, _ = server_date(url)
        for _ in range(80):
            s, t0, t1 = server_date(url)
            if s != prev:
                rtt = t1 - t0
                off = s - (t0 + t1) / 2
                if best is None or rtt < best[1]:
                    best = (off, rtt)
                break
            prev = s
            time.sleep(0.03)
        time.sleep(0.3)
    if best is None:
        s, t0, t1 = server_date(url)
        best = (s + 0.5 - (t0 + t1) / 2, t1 - t0)
    log(f"서버 시각 동기화: offset={best[0]:+.3f}s (서버가 로컬보다 {'빠름' if best[0] > 0 else '느림'}), rtt={best[1] * 1000:.0f}ms")
    return best[0]


def main(job_path):
    job = json.load(open(job_path, encoding="utf-8"))
    base = job["base"].rstrip("/")
    open_at = datetime.datetime.fromisoformat(job["open"]).replace(tzinfo=KST).timestamp()
    lead = float(job.get("lead", 3.5))
    interval = float(job.get("interval", 0.2))
    window = float(job.get("window", 40))
    late_limit = float(job.get("late_limit", 600))
    sync_url = base + job["sync_path"]

    log(f"작업 시작: {os.path.basename(job_path)} → {job['payload'].get('date')} {job['payload'].get('time')}")
    offset = sync_offset(sync_url)
    srv_now = time.time() + offset
    srv_day = datetime.datetime.fromtimestamp(srv_now, KST).strftime("%Y-%m-%d")
    if srv_day != job["run_date"] or srv_now > open_at + late_limit:
        log(f"실행일/시각 벗어남(서버 {datetime.datetime.fromtimestamp(srv_now, KST)}) → 요청 안 보내고 종료")
        return 2

    # 세션 준비
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj),
                                     urllib.request.HTTPSHandler(context=CTX))
    headers = {
        "accept": "application/json, text/javascript, */*; q=0.01",
        "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
        "origin": base,
        "referer": base + job.get("referer_path", "/reservation/create"),
        "user-agent": UA,
        "x-requested-with": "XMLHttpRequest",
    }

    def fresh_session():
        cj.clear()
        html = op.open(urllib.request.Request(base + job.get("session_path", "/reservation"),
                                              headers={"user-agent": UA}), timeout=10).read().decode("utf-8", "replace")
        m = re.search(r'name="csrf-token"[^>]*content="([^"]+)"', html)
        if not m:
            raise RuntimeError("csrf-token meta 를 못 찾음")
        headers["x-csrf-token"] = m.group(1)
        log(f"새 세션 준비: 쿠키 {[c.name for c in cj]}, csrf {m.group(1)[:6]}…")

    if job.get("cookie"):
        headers["cookie"] = job["cookie"]
        headers["x-csrf-token"] = job["csrf"]
        log("붙여 넣은 쿠키/csrf 사용")
    else:
        # 오픈 60초 전쯤 세션을 받음(너무 일찍 받으면 만료 위험은 없지만 가까울수록 안전)
        wait = (open_at - 60) - (time.time() + offset)
        if wait > 0:
            log(f"세션 받기까지 {wait:.0f}초 대기")
            time.sleep(wait)
        fresh_session()
        offset = sync_offset(sync_url, tries=2)  # 발사 직전 재동기화

    data = urllib.parse.urlencode(list(job["payload"].items())).encode()
    fire_local = open_at - lead - offset
    log(f"발사 시작 예정: 서버 {datetime.datetime.fromtimestamp(open_at - lead, KST).strftime('%H:%M:%S.%f')[:-3]}")
    while True:
        d = fire_local - time.time()
        if d <= 0:
            break
        time.sleep(min(d, 0.5) if d > 0.02 else 0.001)

    deadline = time.time() + window
    n, renewed, result = 0, False, None
    while time.time() < deadline:
        n += 1
        srv = datetime.datetime.fromtimestamp(time.time() + offset, KST).strftime("%H:%M:%S.%f")[:-3]
        req = urllib.request.Request(base + job["post_path"], data=data, method="POST", headers=headers)
        try:
            r = op.open(req, timeout=10)
            body = r.read().decode("utf-8", "replace")
            log(f"#{n} (서버≈{srv}) {r.status} {body[:300]}")
            if r.status == 201:
                result = ("성공", body)
                break
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                body = json.dumps(json.loads(body), ensure_ascii=False)
            except Exception:
                pass
            log(f"#{n} (서버≈{srv}) {e.code} {body[:300]}")
            if e.code == 419 and not renewed and not job.get("cookie"):
                log("419(CSRF/세션) → 세션 한 번 새로 받고 계속")
                renewed = True
                fresh_session()
                continue
            if e.code in (401, 403, 419):
                result = ("중단", f"{e.code} {body[:120]}")
                break
            result = ("실패", f"{e.code} {body[:120]}")
        except Exception as e:
            log(f"#{n} (서버≈{srv}) 오류 {e!r}")
            result = ("실패", repr(e))
        time.sleep(interval)

    title = f"예약 {result[0] if result else '결과 없음'}: {job['payload'].get('date')} {job['payload'].get('time')}"
    log(title, result[1] if result else "")
    notify(job.get("label", "방탈출 예약"), title)
    return 0 if result and result[0] == "성공" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
