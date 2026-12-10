#!/usr/bin/env python3
"""키이스케이프(keyescape.com) 방탈출 지점·테마·예약 가능 날짜/시간·금액 수집.

사이트가 쓰는 엔드포인트를 그대로 호출한다.
  run_proc.php get_theme_info_list(zizum_num)           -> 지점별 테마 목록 (info_num, theme_num, doing=예약 오픈 일수)
  run_proc.php get_theme_date(num=info_num)             -> 테마 상세 + 서버 기준 today
  run_proc.php get_theme_time(date, zizumNum, themeNum) -> 날짜별 시간대 (enable Y/N)
  reservation2.php                                      -> 인원별 금액 (person 셀렉트박스)
예약 오픈 창(서버 today ~ today+doing-1) 안의 날짜만 조회한다.

사용: python3 keyescape_scrape.py [-o out.json]
"""
import argparse
import datetime as dt
import json
import re
import sys
import time
import urllib.parse
import urllib.request

BASE = "https://www.keyescape.com"
UA = {"User-Agent": "Mozilla/5.0"}


def post(path, params):
    req = urllib.request.Request(BASE + path, data=urllib.parse.urlencode(params).encode() if params else None,
                                 headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        body = r.read().decode("utf-8")
    time.sleep(0.2)  # 사이트 부하 배려
    return body


def proc(**params):
    return json.loads(post("/controller/run_proc.php", params))


def prices(z, t, day, slot):
    # 인원 선택 단계(reservation2.php)의 인원별 총액. 이름·전화 입력 전 화면이라 예약은 생기지 않는다.
    html = post("/reservation2.php", {
        "zizumNum": z["num"], "themeNum": t["theme_num"], "themeInfoNum": t["info_num"],
        "revDays": day, "themeTimeNum": slot["theme_time_num"], "revTimes": slot["time"],
        "themeName": t["info_name"]})
    # price=이용금액, deposit=예약금(온라인 결제액), doc=요금 안내문(조조할인 등)
    doc = re.search(r'<pre class="doc">(.*?)</pre>', html, re.S)
    return {"by_person": [{"person": int(p), "price": int(pr), "deposit": int(dep)} for p, dep, pr in
                          re.findall(r"<option value='(\d+)' data-rev_price='(\d+)' data-price='(\d+)'", html)],
            "doc": re.sub(r"</?[bB]>", "", doc.group(1)).strip() if doc else None}


def zizums():
    # reservation.php 에 박혀 있는 originalZizumData (방탈출=room, 무비무드=movie)
    m = re.search(r"originalZizumData\s*=\s*(\[.*?\]);", post("/reservation.php", None))
    if not m:
        raise RuntimeError("지점 목록(originalZizumData)을 찾지 못함 — 페이지 구조가 바뀐 듯")
    return [z for z in json.loads(m.group(1)) if z["category"] == "room"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out", default="keyescape.json")
    out = ap.parse_args().out

    result = []
    for z in zizums():
        tl = proc(t="get_theme_info_list", zizum_num=z["num"])
        zinfo = tl.get("zizum") or {}
        themes = []
        for t in tl.get("data") or []:
            detail = proc(t="get_theme_date", num=t["info_num"])
            info, cal = detail.get("data") or {}, detail.get("calendarData") or {}
            today = dt.date.fromisoformat(cal["today"])
            days = {}
            for i in range(max(int(t.get("doing") or 0), 1)):
                day = (today + dt.timedelta(days=i)).isoformat()
                r = proc(t="get_theme_time", date=day, zizumNum=z["num"], themeNum=t["theme_num"])
                if not r.get("status"):
                    days[day] = {"error": r.get("msg")}
                    continue
                days[day] = [{"time": f'{s["hh"]}:{s["mm"]}', "available": s["enable"] == "Y",
                              "theme_time_num": s["num"], "sale_txt": s.get("sale_txt", "")}
                             for s in r.get("data") or []]
            # 금액은 시간대마다 다를 수 있다(첫 타임 조조할인 등): 일반 시간대 1개 + 첫 타임 1개만 조회
            # shortcut: 요일(주중/주말)별 차이는 안 봄, 필요하면 날짜마다 조회로 바꿀 것
            first = next(((d, v) for d, v in days.items() if isinstance(v, list) and v), None)
            pr = {"by_person": [], "doc": None}
            if first:
                d0, slots = first
                pr = prices(z, t, d0, slots[1] if len(slots) > 1 else slots[0])
                early = prices(z, t, d0, slots[0])["by_person"] if len(slots) > 1 else pr["by_person"]
                if early != pr["by_person"]:
                    pr["first_slot_by_person"] = early
            themes.append({
                "theme_info_num": t["info_num"], "theme_num": t["theme_num"], "zizum_num": z["num"],
                "name": info.get("name") or t["info_name"], "genre": info.get("genre"),
                "level": info.get("level"), "play_time": info.get("play_time"),
                "open_days": t.get("doing"), "image_url": info.get("image_url"),
                "prices": pr,
                "memo": info.get("memo"),
                "reservation_url": f'{BASE}/reservation1.php?zizum_num={z["num"]}'
                                   f'&theme_num={t["theme_num"]}&theme_info_num={t["info_num"]}',
                "schedule": days,
            })
            n_open = sum(s["available"] for v in days.values() if isinstance(v, list) for s in v)
            pr = ", ".join(f'{p["person"]}인 {p["price"]:,}' for p in pr["by_person"]) or "금액 없음"
            if "first_slot_by_person" in themes[-1]["prices"]:
                pr += " (첫 타임 할인 있음)"
            print(f'{z["name"]} / {themes[-1]["name"]}: {len(days)}일, 예약가능 {n_open}슬롯, {pr}', file=sys.stderr)
        result.append({"zizum_num": z["num"], "name": z["name"], "phone": zinfo.get("phone") or z["phone"],
                       "themes": themes})

    with open(out, "w", encoding="utf-8") as f:
        json.dump({"collected_at": dt.datetime.now().isoformat(timespec="seconds"), "zizums": result},
                  f, ensure_ascii=False, indent=2)
    print(f"저장: {out} (지점 {len(result)}, 테마 {sum(len(z['themes']) for z in result)})", file=sys.stderr)


if __name__ == "__main__":
    main()
