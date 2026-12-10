"""예약 흐름(요청 생성·검증·토큰·전송). tkinter를 import하지 않는다."""
import re
import requests
import api
import captcha
from captcha import TokenBox, free_port

API = "https://www.keyescape.com/controller/run_proc.php"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36")
HEADERS = {"Accept": "application/json, text/javascript, */*; q=0.01",
           "X-Requested-With": "XMLHttpRequest",
           "Origin": "https://www.keyescape.com",
           "Referer": "https://www.keyescape.com/reservation2.php",
           "User-Agent": UA}
REV_PRICE_FIELD = "deposit"  # ins_rev rev_price에 보낼 값: "deposit"(예약금) 또는 "price"(이용금액). 확정(사용자 결정: 예약금)
TOKEN_TIMEOUT = 120
SENT_KEYS = ("theme_info_num", "zizum_num", "theme_num", "rev_days", "theme_time_num",
             "rev_price", "person", "name", "mobile1", "mobile2", "mobile3")


def make_request(sel, name, mobile, person, price, agreed):
    name = (name or "").strip()
    if not name:
        raise ValueError("이름을 입력하세요.")
    m = re.match(r"^(01\d)-?(\d{3,4})-?(\d{4})$", (mobile or "").strip())
    if not m:
        raise ValueError("휴대폰 번호 형식이 올바르지 않습니다.")
    try:
        p = int(str(person).strip())
    except ValueError:
        p = 0
    bp = sel.get("by_person") or []
    if bp:
        row = next((b for b in bp if b["person"] == p), None)
        if not row:
            raise ValueError("선택할 수 없는 인원입니다.")
        use, dep = int(row["price"]), int(row["deposit"])
    else:
        if not 1 <= p <= 10:
            raise ValueError("인원은 1~10 사이여야 합니다.")
        pr = str(price).replace(",", "").strip()
        if not (pr.isdigit() and int(pr) > 0):
            raise ValueError("금액은 양의 정수로 입력하세요.")
        use = dep = int(pr)
    rev_price = dep if REV_PRICE_FIELD == "deposit" else use
    slot = sel.get("slot")
    if not slot or slot.get("enable") != "Y":
        raise ValueError("예약 가능한 시간대를 선택하세요.")
    if not agreed:
        raise ValueError("약관과 개인정보 수집에 동의해야 합니다.")
    return {"theme_info_num": str(sel["theme_info_num"]), "zizum_num": str(sel["zizum_num"]),
            "theme_num": str(sel["theme_num"]), "rev_days": str(sel["rev_days"]),
            "theme_time_num": str(slot["num"]), "rev_price": str(rev_price), "person": str(p),
            "name": name, "mobile1": m.group(1), "mobile2": m.group(2), "mobile3": m.group(3),
            "use_price": str(use), "deposit": str(dep), "zizum_name": str(sel["zizum_name"]), "theme_name": str(sel["theme_name"]),
            "rev_time": "%02d:%02d" % (int(slot["hh"]), int(slot["mm"]))}


def summary(req):
    return (f"지점: {req['zizum_name']}\n테마: {req['theme_name']}\n"
            f"일시: {req['rev_days']} {req['rev_time']}\n인원: {req['person']}명\n"
            f"이용금액: {int(req['use_price']):,}원 / 예약금: {int(req['deposit']):,}원 (무통장 입금)\n"
            f"전송 금액(rev_price): {int(req['rev_price']):,}원\n"
            f"예약자: {req['name']} {req['mobile1']}-{req['mobile2']}-{req['mobile3']}")


def check_slot(req):
    r = api.proc(t="get_theme_time", date=req["rev_days"],
                   zizumNum=req["zizum_num"], themeNum=req["theme_num"])
    if not r.get("status"):
        return None
    for s in r.get("data") or []:
        if str(s["num"]) == req["theme_time_num"]:
            return s
    return None


def build_ins_rev(req, token):
    fields = [("device", "pc"), ("t", "ins_rev")] \
        + [(k, req[k]) for k in SENT_KEYS] \
        + [("g-recaptcha-response", token), ("payment", "D"),
           ("agree_all", "on"), ("agree_1", "on"), ("agree_2", "on"), ("agree_3", "on")]
    return requests.Request("POST", API, headers=HEADERS,
                            files=[(k, (None, v)) for k, v in fields]).prepare()


def unescape(text):
    return re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)


def send_ins_rev(prep):
    r = requests.Session().send(prep, timeout=(10, 30))
    return f"[HTTP {r.status_code}]\n" + unescape(r.text)


class LogTokenBox(TokenBox):
    def __init__(self, log):
        self._sink = log  # super().__init__ 안에서 바로 _log가 불린다
        super().__init__()

    def _log(self, m):
        self._sink(m)


def close_chrome(tb):
    if tb is not None:
        try:
            tb.d.quit()
        except Exception:
            pass
    try:
        free_port(captcha.PORT)
    except Exception:
        pass


def run_reservation(req, log, check=check_slot, open_tb=LogTokenBox,
                    send=send_ins_rev, close=close_chrome):
    slot = check(req)
    if not slot or slot.get("enable") != "Y":
        return "예약 가능한 상태가 아니어서 중단했습니다(토큰 발급 안 함)."
    tb = None
    try:
        tb = open_tb(log)
        tok = tb.token(timeout=TOKEN_TIMEOUT)
        if not tok:
            return "제한 시간 안에 토큰을 받지 못해 예약을 보내지 않았습니다."
        prep = build_ins_rev(req, tok)
        log("예약 등록 요청 전송")
        try:
            return send(prep)
        except Exception as e:
            return (f"전송 중 오류({type(e).__name__}). 접수 여부를 알 수 없습니다. "
                    "다시 시도하기 전에 예약 조회 페이지를 꼭 확인하세요.")
    finally:
        try:
            close(tb)
        except Exception as e:  # 전송 결과를 잃지 않기 위해 삼킨다
            log(f"크롬 정리 실패: {type(e).__name__}")
