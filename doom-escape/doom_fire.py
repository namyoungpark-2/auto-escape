#!/usr/bin/env python3
"""둠이스케이프(doomescape.com) 예약 오픈 시각 예약 도구.
서버 시각 기준 발사시각(오픈시각 - 1초)부터 0.1초마다 슬롯 페이지를 조회하다가 슬롯이 보이면
예약정보 입력 → rev.act.php 제출 → 무통장입금 선택 → 확정까지 진행한다. 캡챠 없음.

사용: ~/keyes-venv312/bin/python doom_fire.py <이름> <전화> <날짜 YYYY-MM-DD> <지점 1-4> <테마> <시각 HH:MM> "<오픈시각 YYYY-MM-DD HH:MM:SS>" [--person 2] [--dry-run]
예)   ~/keyes-venv312/bin/python doom_fire.py 홍길동 010-0000-0000 2026-12-24 1 나폴리탄 12:30 "2026-12-10 10:00:00" --dry-run
--dry-run 은 입력 페이지까지만 읽고 rev.act.php 는 보내지 않는다(조회는 실제로 나간다).
"""
import argparse
import datetime as dt
import email.utils
import html
import http.cookiejar
import os
import re
import sys
import threading
import time

import requests

BASE = "https://doomescape.com"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")
POLL = 0.1          # 조회 시작 간격(초)
MAX_INFLIGHT = 3    # 동시에 떠 있는 조회 수 상한
GIVE_UP = 30        # 오픈시각 T 이후 최대 시도(초)
TIMEOUT = 30        # 요청 하나당. 오픈 순간 서버가 멈출 수 있어 길게 잡는다
SAVE_DIR = os.path.dirname(os.path.abspath(__file__))   # ck_code 를 못 찾았을 때 HTML 저장 위치

HIDDEN = r"<input\s+type=['\"]?hidden['\"]?\s+name=['\"]?(\w+)['\"]?\s+value=['\"]?([^'\"\s>]*)"

# 지점 -> (며칠 전, 시각, 비고). 출처: doomescape.com pds.list&pds_type=2 공지 첨부 이미지(2026-12-14 확인)
OPEN_RULES = {"1": (14, "00:00:00", ""),       # 공지 "24:00" = D-14 0시, 관측 일치
              "2": (15, "23:00:00", "추정"),   # 시각은 공지, 날짜는 추정. 관측으로 확정되면 이 줄만 고친다
              "3": (7, "23:30:00", ""),        # DTH점, 공지·관측 일치
              "4": (7, "23:45:00", "")}        # FEAR점, 공지·관측 일치


def open_at_for(day, zizum):
    """공지 기준 오픈 시각 "YYYY-MM-DD HH:MM:SS". 규칙 없는 지점이거나 날짜 형식이 틀리면 None."""
    rule = OPEN_RULES.get(zizum)
    try:
        d = dt.date.fromisoformat(day)
    except ValueError:
        return None
    return rule and f"{d - dt.timedelta(days=rule[0])} {rule[1]}"


class Abort(Exception):
    """사용자에게 보여줄 문구로 중단. CLI는 sys.exit(str(e))."""


log = lambda m: print(m, flush=True)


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
    sess, prev, end = requests.Session(), None, time.time() + timeout
    while time.time() < end:
        try:
            t0 = time.time()
            r = sess.head(BASE + "/", headers={"User-Agent": UA}, timeout=5)
            t1 = time.time()
        except requests.RequestException:
            continue
        mid, s = (t0 + t1) / 2, email.utils.parsedate_to_datetime(r.headers["Date"]).timestamp()
        if prev and s > prev[1]:  # 초가 넘어간 경계는 직전 샘플과 이번 샘플 사이
            return s - (prev[0] + mid) / 2, (mid - prev[0]) / 2
        prev = (mid, s)
    raise Abort("✖ 서버 시간 측정 실패 (Date 헤더 변화를 못 잡음)")


def wait_open(fire_at, cancel=None):
    """서버시각 fire_at 까지 대기. 마지막으로 잰 offset(서버시각 - 내 시각)을 반환."""
    cancel = cancel or threading.Event()
    offset, err = server_offset()
    log(f"  서버시각 = 내 시각 {offset:+.3f}초 (오차 ±{err:.3f}초)")
    now_srv = lambda: dt.datetime.fromtimestamp(time.time() + offset)
    remeasured = (fire_at - now_srv()).total_seconds() <= 600  # 오래 기다리면 시계가 흐를 수 있어 직전에 한 번 더
    while (left := (fire_at - now_srv()).total_seconds()) > 0:
        if not remeasured and left <= 120:
            offset, err = server_offset()
            remeasured = True
            log(f"  재측정: {offset:+.3f}초 (오차 ±{err:.3f}초)")
            continue
        if cancel.wait(min(left, 30)):
            raise Abort("✖ 중단함")
    return offset


def find_slot(page, theme, time_):
    """해당 테마·시각 슬롯의 theme_time_num, 없거나 마감이면 None."""
    for block in page.split('<p class="name">')[1:]:
        if html.unescape(block.split("</p>", 1)[0]).strip() != theme:
            continue
        for li in block.split("<li")[1:]:
            if re.search(r'class="num">\s*' + re.escape(time_) + r"\s*<", li):
                m = re.search(r"theme_time_num=(\d+)", li)   # 마감 슬롯은 href 가 없으니 None
                return m and m.group(1)
    return None


def list_slots(page):
    """{테마: [(시각, 예약가능 여부)]}. 미오픈 날짜는 빈 리스트, 차단·오류 페이지는 {}."""
    out = {}
    for block in page.split('<p class="name">')[1:]:
        name = html.unescape(block.split("</p>", 1)[0]).strip()
        out[name] = [(m.group(1), "theme_time_num=" in li) for li in block.split("<li")[1:]
                     if (m := re.search(r'class="num">\s*(\d{2}:\d{2})', li))]
    return out


def day_slots(day, zizum):
    """[조회]용 한 번 읽기."""
    r = requests.get(f"{BASE}/layout/res/home.php?go=rev.make&rev_days={day}&s_zizum={zizum}",
                     headers={"User-Agent": UA}, timeout=10)
    return list_slots(r.text)


def hidden_fields(page):
    """register 폼의 hidden 값만 dict 로. 폼이 없으면 {} (alert 페이지 등)."""
    form = page.partition("name=register")[2].split("</form>")[0]
    return dict(re.findall(HIDDEN, form))


def make_form(hidden, a):
    return {**hidden, "price": hidden[f"price{a.person}"], "name": a.name,
            **dict(zip(("mobile1", "mobile2", "mobile3"), a.mobile.split("-"))),
            "person": str(a.person), "ck_agree": "on"}


def parse_num(resp):
    m = re.search(r"go=rev\.kcp&num=(\d+)", resp)
    return m and m.group(1)


def alert(resp):
    m = re.search(r"alert\(['\"](.*?)['\"]\)", resp)
    return m.group(1) if m else resp.strip()[:200]


def book(s, a, ttn):
    """입력 페이지 → rev.act.php. num / "dry" / None(재조회)."""
    url = f"{BASE}/layout/res/home.php?go=rev.make.input&rev_days={a.day}&theme_time_num={ttn}"
    page = s.get(url, timeout=TIMEOUT).text
    hidden = hidden_fields(page)
    if "theme_time_num" not in hidden:
        log(f"  입력 페이지 거부: {alert(page)}")
        return None
    form = make_form(hidden, a)
    if a.dry_run:
        log(f"  [드라이런] 제출할 폼: {form}")
        return "dry"
    resp = s.post(f"{BASE}/core/res/rev.act.php", data=form, timeout=TIMEOUT,
                  headers={"Referer": url, "Origin": BASE}).text
    num = parse_num(resp)
    if not num:
        log(f"  예약 거부: {alert(resp)}")
    return num


def fire(a, fire_at, offset, s, cancel=None, on_book=lambda: None):
    """조회 루프. num, "dry", None 중 하나를 돌려준다."""
    cancel = cancel or threading.Event()
    poll = requests.Session()
    poll.headers["User-Agent"] = UA
    poll.cookies.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))  # 조회는 쿠키 없이
    hit, done, found, threads = threading.Event(), threading.Event(), [], []
    url = f"{BASE}/layout/res/home.php?go=rev.make&rev_days={a.day}&s_zizum={a.zizum}"

    def poll_once(n):
        if done.is_set():
            return
        t0 = time.time() + offset
        try:
            r = poll.get(url, timeout=(3, TIMEOUT))   # 연결이 멈춘 조회가 상한 3칸을 오래 막지 않게
        except requests.RequestException as e:
            log(f"  조회 #{n} 실패: {e}")
            return
        ttn = find_slot(r.text, a.theme, a.time)
        what = ("방화벽 차단" if r.status_code == 406 or "Firewall Alert" in r.text
                else f"슬롯 발견 {ttn}" if ttn else "아직 없음")
        log(f"  조회 #{n} {dt.datetime.fromtimestamp(t0):%H:%M:%S.%f}"[:-3] + f" {what}")
        if ttn:
            found.append(ttn)
            hit.set()

    at, end, n = fire_at.timestamp(), fire_at.timestamp() + 1 + GIVE_UP, 0
    try:
        while not cancel.is_set() and (now := time.time() + offset) < end:
            if hit.wait(max(0, at - now)):
                hit.clear()
                on_book()
                try:
                    r = book(s, a, found[-1])
                except requests.RequestException as e:
                    log(f"  예약 요청 실패: {e} — 서버에선 예약이 생겼을 수 있음, 사이트 예약확인에서 확인")
                    r = None
                if r:
                    return r
                at = max(at, time.time() + offset)
                continue
            if sum(t.is_alive() for t in threads) < MAX_INFLIGHT:
                n += 1
                threads.append(threading.Thread(target=poll_once, args=(n,), daemon=True))
                threads[-1].start()
            at += POLL
        if cancel.is_set():
            raise Abort("✖ 중단함")
        return None
    finally:
        done.set()


def pay(s, num):
    """무통장입금 선택 → 확정. 끝까지 갔으면 True."""
    kcp = f"{BASE}/layout/res/home.php?go=rev.kcp&num={num}"
    page = s.get(kcp, timeout=TIMEOUT).text
    ck = hidden_fields(page).get("ck_code")
    if not ck:
        path = os.path.join(SAVE_DIR, f"doom_kcp_{num}.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(page)
        log(f"  ck_code 를 못 찾음 — 결제 페이지 저장: {path}")
        return False
    mutong = (f"{BASE}/core/res/rev.make.mutong.php?payment=D&num={num}&ck_code={ck}"
              "&layout_folder=layout%2Fres")
    r = s.get(mutong, headers={"Referer": kcp}, allow_redirects=False, timeout=TIMEOUT)
    log(f"  무통장입금 선택 {r.status_code}: {r.text.strip()}")
    r = s.get(f"{BASE}/core/res/rev.make.exe.php?num={num}&ck_code={ck}&layout_folder=layout/res",
              headers={"Referer": mutong}, timeout=TIMEOUT)
    log(f"  확정 응답: {r.text.strip()}")
    return True


def validate(a, now=None):
    """CLI·GUI 공통 입력 검증. 발사시각 반환, 틀리면 Abort."""
    if not a.name.strip():
        raise Abort("✖ 이름이 비어 있음")
    if not re.fullmatch(r"010-\d{4}-\d{4}", a.mobile):
        raise Abort("✖ 전화는 010-0000-0000 형식")
    try:
        dt.date.fromisoformat(a.day)
    except ValueError:
        raise Abort("✖ 날짜는 YYYY-MM-DD 형식")
    if not re.fullmatch(r"\d{2}:\d{2}", a.time):
        raise Abort("✖ 시각은 HH:MM 형식")
    return parse_open_at(a.open_at, now)


def run(a, fire_at, cancel=None, on_book=lambda: None):
    """대기 → 조회·예약 → 결제. 결과 줄을 log 하고 (성공 여부, 결과 문구) 반환."""
    s = requests.Session()
    s.headers["User-Agent"] = UA
    log(f"  대상 : {a.theme} / {a.day} {a.time} / {a.zizum}호점 / {a.person}명 / {a.name} {a.mobile}"
        + (" (드라이런)" if a.dry_run else ""))
    r = fire(a, fire_at, wait_open(fire_at, cancel), s, cancel, on_book)
    if r is None:
        msg, ok = "결과: 실패 — 성공 응답 없음", False
    elif r == "dry":
        msg, ok = "결과: 드라이런 — rev.act.php 는 보내지 않음", True
    else:
        try:
            ok = pay(s, r)
        except requests.RequestException as e:
            log(f"  결제 단계 요청 실패: {e}")
            ok = False
        msg = (f"결과: 확정까지 완료 (num {r})" if ok else
               f"결과: num {r} 은 얻었으나 결제 단계 미완료 — 결제 페이지 "
               f"{BASE}/layout/res/home.php?go=rev.kcp&num={r} / PHPSESSID {s.cookies.get('PHPSESSID')}")
    log(msg)
    return ok, msg


def main(argv=None):
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("name")
    p.add_argument("mobile")
    p.add_argument("day")
    p.add_argument("zizum", choices=["1", "2", "3", "4"])
    p.add_argument("theme")
    p.add_argument("time")
    p.add_argument("open_at")
    p.add_argument("--person", type=int, choices=range(2, 7), default=2)
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    try:
        ok, _ = run(a, validate(a))
    except Abort as e:
        sys.exit(str(e))
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
