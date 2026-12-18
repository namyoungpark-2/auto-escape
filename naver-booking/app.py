"""네이버 예약 도우미 GUI(단독 프로그램). 실행: python app.py"""
import datetime as dt
import json
import pathlib
import queue
import re
import socket
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
from types import SimpleNamespace

import naver_fire as nf

TITLE = "네이버 예약 도우미"
PROFILE_FILE = pathlib.Path.home() / ".naverbooking_gui.json"   # 마지막 입력값(상품 주소·시각·요청 설정). 이름·연락처는 없다
WAIT_LOG = pathlib.Path.home() / ".naverbooking.log"   # 로그(날짜·밀리초 시각, 이어 쓰기)
FALLBACK = ["안 함", "가까운 시각 순으로 아무 회차"]
SIDES = ("전", "후")                  # 첫 요청 시점: 오픈 전 / 오픈 후
MAX_BEFORE, MAX_AFTER = 1500, 5000    # 첫 요청 시점의 범위(ms). 오픈 2초 전까지는 조회를 하고 있어 그보다 이르게는 못 보낸다
SAVED = ("url", "day", "time", "open", "first", "side", "every", "fallback", "answers")
CLAIM_PORT = 19323   # 창 번호 배정용(127.0.0.1). 키이스케이프(19223~)와 겹치지 않게


HELP = """■ 준비물: Google Chrome, 네이버 계정
• 네이버 예약을 써 본 계정이어야 합니다(예약자 연락처가 네이버에 저장돼 있어야 신청서를 채울 수 있습니다).
• 네이버페이로 결제하는 상품은 결제할 수 있는 계정으로 로그인하세요. 예약 직후 결제하지 않으면 자리가 풀립니다.

■ 사용 순서
1. 네이버 예약의 상품 페이지 주소를 [상품 주소]에 붙여 넣습니다. 주소에 /booking/12/bizes/…/items/… 가 들어 있어야 합니다.
2. [크롬 열기 · 로그인 확인]을 누르면 전용 크롬 창이 뜹니다. 그 창에서 네이버에 직접 로그인합니다('로그인 상태 유지' 체크 권장).
   다시 버튼을 눌러 '로그인됨'이 나오는지 확인합니다. 로그인은 그 크롬에 남으므로 다음부터는 다시 하지 않아도 됩니다.
3. 날짜를 적고 [조회] → 회차를 고릅니다. 아직 회차가 없는 날짜면 시각을 직접 적습니다(예: 19:20).
   요일마다 회차 시각이 다를 수 있으니, 같은 요일의 열린 날짜를 조회해 시각을 확인하세요.
4. 오픈 시각을 확인합니다(기본값은 다음 자정). 이미 열려 있는 회차를 지금 잡으려면 칸을 비웁니다.
5. [첫 요청 시점]을 정하고 [시작] → 확인 창 승인. 몇 시간 전에 미리 걸어 둬도 됩니다.
6. 성공하면 크롬 창에 결제 화면(또는 예약 내역)이 뜹니다. 결제는 직접 하세요.

■ 첫 요청 시점
• 오픈 시각을 기준으로 첫 예약 요청을 '보내는' 때입니다. 숫자는 초이고, 옆에서 [전]·[후]를 고릅니다.
  예: 0.4 + 전 = 오픈 0.4초 전에 보냄 / 0 = 오픈 정각 / 0.05 + 후 = 오픈 0.05초 뒤에 보냄.
  넣을 수 있는 범위는 오픈 1.5초 전 ~ 오픈 5초 후입니다.
• 전·후 어느 쪽이든 됩니다. 요청이 서버에 닿는 데 걸리는 시간과 서버가 실제로 받기 시작하는 순간이 업체마다 다를 수 있어서,
  맞는 값은 써 보면서 찾아야 합니다.
• 서버 시계 기준입니다. 시작할 때와 오픈 1분쯤 전에 서버 시계를 재서 PC 시계와의 차이를 보정합니다.
• 너무 이르면 '아직 오픈 전'으로 거절되고, 그 뒤 약 3초 동안은 같은 계정의 요청을 서버가 받아 주지 않습니다
  (그동안 보낸 요청은 모두 Duplicated 로 튕깁니다).
• 너무 늦으면 다른 사람이 먼저 잡습니다.
• 끝난 뒤 로그의 '예약 요청 #1' 줄에서 결과와 응답 시간을 보고 다음 값을 조절하세요.
  BizItem is not opened. = 일렀음(더 늦게) / RT47 = 이미 마감(더 일찍)

■ 다시 보내는 간격
• 첫 요청 뒤에는 이 간격(초)으로 예약 요청을 계속 보냅니다(오픈 뒤 30초까지). 기본값 0.15초.
• 첫 요청이 일러서 거절됐을 때를 위한 것입니다. 튕긴 요청은 3초를 다시 늘리지 않으므로,
  서버가 다시 받아 주는 순간 가장 먼저 닿은 요청이 판정받습니다.

■ 마감 시 대체 회차
• '가까운 시각 순으로 아무 회차': 목표 회차가 마감되면 남은 회차 중 목표와 가장 가까운 시각(같으면 늦은 쪽)을 잡습니다.
  원하지 않는 시간이 잡힐 수 있으니 필요할 때만 고르세요.
• '20:55,17:45'처럼 직접 적으면 그 순서대로 시도합니다.

■ 먼저 연습 모드로 확인하세요
• [연습 모드]를 체크하면 예약 요청을 실제로 보내지 않고 로그인·회차·신청서 만들기·보내는 시점까지만 확인합니다
  (예약 요청의 응답은 가짜입니다).
• 신청서에 고르는 문항이 있는 상품은 연습 모드에서 '필수 문항의 답이 없습니다'가 뜹니다. [문항 답]에 '제목 일부=값'으로 적으세요.

■ 하면 안 되는 것
• 전용 크롬 창을 닫지 마세요. 그 창의 '[자동예약 …] 닫지 마세요' 탭을 닫거나 다른 주소로 옮기지 마세요. 같은 창의 다른 탭은 써도 됩니다.
• 대기 중에 그 크롬에서 네이버 로그아웃을 하지 마세요.
• 오픈 직전·직후에 같은 계정으로 직접 예약 버튼을 누르지 마세요. 서버가 약 3초 동안 그 계정의 요청을 받아 주지 않아
  프로그램의 요청이 튕깁니다.
• 예약 요청을 보내기 시작한 뒤에는 [중단]이 되지 않습니다.
• 프로그램을 여러 번 실행하면 창이 여러 개 뜨고(최대 5개), 창마다 다른 전용 크롬을 씁니다(로그인도 창마다 따로).
  같은 네이버 계정으로 두 창에서 동시에 대기를 걸지 마세요. 서로 요청을 막고, 목표가 다르면 예약이 2건 생길 수 있습니다.

■ 로그
• 아래 칸이 진행 기록입니다. 파일로도 남습니다: 홈 폴더의 .naverbooking.log
  (Windows 는 파일 탐색기 주소창에 %USERPROFILE% 을 입력하면 나오는 폴더)
• 로그에는 예약번호와 결제 주소가 남습니다(이름·전화번호는 남지 않습니다). 믿을 수 있는 사람에게만 보내세요.

■ 주의
• 대기하는 동안 PC 가 잠들지 않게 화면을 켜 둡니다(Windows). 노트북 덮개는 닫지 마세요.
• PC 시간대와 상관없이 오픈 시각은 한국 시각으로 읽습니다.
• 결제는 프로그램이 하지 않습니다. 결과 창이 뜨면 바로 크롬 창에서 결제하고, 네이버 예약 내역에서 꼭 다시 확인하세요.
• 수량 1건(기본 가격)으로만 예약합니다. 인원·옵션을 고르는 상품, 주소에 /booking/12/ 가 없는 상품은 지원하지 않습니다.
• 자동 프로그램 사용이 의심되면 네이버나 업체가 예약을 제한·취소할 수 있습니다.
"""


def next_midnight(now=None):
    now = now or dt.datetime.now(nf.KST)
    return (now + dt.timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")


def load_profile():
    """저장 파일이 있으면 마지막 입력값, 없거나 깨졌으면 None."""
    try:
        return json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_profile(values):
    PROFILE_FILE.write_text(json.dumps(values, ensure_ascii=False), encoding="utf-8")


def parse_fallback(text):
    """대체 회차 칸 → '' | 'any' | 'HH:MM,HH:MM'"""
    text = (text or "").strip()
    if text in ("", FALLBACK[0]):
        return ""
    if text in ("any", FALLBACK[1]):
        return "any"
    times = [t.strip() for t in text.split(",") if t.strip()]
    if not times or not all(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t) for t in times):
        raise ValueError("대체 회차는 목록에서 고르거나 '20:55,17:45'처럼 시각을 쉼표로 이어 적으세요.")
    return ",".join(times)


def parse_answers(text):
    """'참여인원=2인, 방문경로=지인' → {'참여인원': '2인', '방문경로': '지인'}"""
    out = {}
    for part in (text or "").split(","):
        if not part.strip():
            continue
        k, sep, v = part.partition("=")
        if not sep or not k.strip() or not v.strip():
            raise ValueError("문항 답은 '제목=값' 형식으로 적고, 여러 개면 쉼표로 나누세요.")
        out[k.strip()] = v.strip()
    return out


def parse_secs(text, bad):
    """'0.4' → 400(ms). 숫자가 아니거나 음수면 ValueError(bad)."""
    try:
        v = float(text.strip())
    except ValueError:
        raise ValueError(bad)
    if not 0 <= v < 1e6:   # nan·inf 도 여기서 걸린다
        raise ValueError(bad)
    return int(round(v * 1000))


def claim_instance(n=5):
    """프로그램을 여러 번 띄웠을 때 창마다 다른 전용 크롬을 쓰도록 빈 번호(0~n-1)를 잡는다.
    돌려준 소켓을 프로그램이 끝날 때까지 쥐고 있어야 번호가 유지된다(종료되면 OS가 풀어 준다)."""
    for i in range(n):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", CLAIM_PORT + i))
        except OSError:
            s.close()
            continue
        return s, i
    return None, 0   # 다 찼으면 첫 창과 같은 크롬을 쓴다


def check_start(url, day, time_, open_at, first, side, every, fallback, answers, dry, now=None):
    """입력 검증. 실패하면 ValueError(사용자에게 보일 문구), 성공하면 실행 설정."""
    biz, item = nf.parse_url(url.strip())
    try:
        d = dt.date.fromisoformat(day.strip())
    except ValueError:
        raise ValueError("날짜는 YYYY-MM-DD 형식으로 적으세요.")
    if d < (now or dt.datetime.now(nf.KST)).date():
        raise ValueError("지난 날짜입니다.")
    tm = time_.strip()[:5]
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", tm):
        raise ValueError("회차는 19:20 처럼 시:분으로 적거나 [조회]한 목록에서 고르세요.")
    lead = parse_secs(first, "첫 요청 시점은 0 이상의 숫자(초)로 적고, 오픈 전인지 후인지는 옆에서 고르세요. 예: 0.4")
    if side not in SIDES:
        raise ValueError("첫 요청 시점이 오픈 전인지 후인지 고르세요.")
    if lead > (MAX_BEFORE if side == SIDES[0] else MAX_AFTER):
        raise ValueError("첫 요청 시점은 오픈 %s초 전 ~ 오픈 %s초 후 사이로 적으세요. 단위는 초입니다 (0.4 = 0.4초)."
                         % (nf.secs(MAX_BEFORE), nf.secs(MAX_AFTER)))
    send_ms = -lead if side == SIDES[0] else lead
    gap_ms = parse_secs(every, "다시 보내는 간격은 숫자(초)로 적으세요. 예: 0.15")
    if not 50 <= gap_ms <= 2000:
        raise ValueError("다시 보내는 간격은 0.05 ~ 2초 사이로 적으세요. 단위는 초입니다 (0.15 = 0.15초).")
    return SimpleNamespace(biz=biz, item=item, day=str(d), time=tm, open_ms=nf.open_ms(open_at), send_ms=send_ms,
                           gap_ms=gap_ms, fallback=parse_fallback(fallback), answers=parse_answers(answers),
                           dry=bool(dry), port=nf.PORT)


class App:
    def __init__(self, root):
        self.root = root
        root.title(TITLE)
        self.q = queue.Queue()
        self.busy = self.running = self.sending = False
        self.cancel, self.open_ms = None, None
        nf.log = self.log

        top = ttk.Frame(root, padding=8)
        top.pack(fill="both", expand=True)
        top.columnconfigure(0, weight=1); top.columnconfigure(1, weight=1)
        ttk.Button(top, text="이용방법", command=self.show_help).grid(row=0, column=1, sticky="e", pady=(0, 4))

        sf = ttk.LabelFrame(top, text="예약 대상", padding=6)
        sf.grid(row=1, column=0, sticky="nsew", padx=(0, 4))
        self.v_url, self.v_day, self.v_open = tk.StringVar(), tk.StringVar(), tk.StringVar(value=next_midnight())
        ttk.Label(sf, text="상품 주소").grid(row=0, column=0, sticky="w")
        e_url = ttk.Entry(sf, textvariable=self.v_url, width=44)
        e_url.grid(row=0, column=1, columnspan=2, sticky="ew")
        ttk.Label(sf, text="예: https://booking.naver.com/booking/12/bizes/123456/items/1234567",
                  foreground="gray").grid(row=1, column=1, columnspan=2, sticky="w")
        ttk.Label(sf, text="날짜").grid(row=2, column=0, sticky="w")
        e_day = ttk.Entry(sf, textvariable=self.v_day, width=14)
        e_day.grid(row=2, column=1, sticky="w")
        self.btn_look = ttk.Button(sf, text="조회", command=self.on_lookup)
        self.btn_look.grid(row=2, column=2, sticky="e")
        ttk.Label(sf, text="회차").grid(row=3, column=0, sticky="w")
        self.cb_tm = ttk.Combobox(sf, width=28)   # 직접 입력 가능
        self.cb_tm.grid(row=3, column=1, columnspan=2, sticky="ew")
        self.lbl_info = ttk.Label(sf, text="[조회]하면 크롬이 뜨고 회차 목록을 읽습니다", wraplength=330)
        self.lbl_info.grid(row=4, column=1, columnspan=2, sticky="w")
        ttk.Label(sf, text="오픈 시각").grid(row=5, column=0, sticky="w")
        e_open = ttk.Entry(sf, textvariable=self.v_open, width=22)
        e_open.grid(row=5, column=1, columnspan=2, sticky="w")
        ttk.Label(sf, text="한국 시각 YYYY-MM-DD HH:MM:SS. 비우면 지금 바로 시도", foreground="gray",
                  wraplength=330).grid(row=6, column=1, columnspan=2, sticky="w")
        self.btn_login = ttk.Button(sf, text="크롬 열기 · 로그인 확인", command=self.on_login)
        self.btn_login.grid(row=7, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.lbl_login = ttk.Label(sf, text="", wraplength=200)
        self.lbl_login.grid(row=7, column=2, sticky="w", pady=(6, 0))
        sf.columnconfigure(1, weight=1)

        ff = ttk.LabelFrame(top, text="요청 설정", padding=6)
        ff.grid(row=1, column=1, sticky="nsew", padx=(4, 0))
        self.v_first, self.v_side = tk.StringVar(value="0.4"), tk.StringVar(value=SIDES[0])
        self.v_every, self.v_ans, self.v_dry = tk.StringVar(value="0.15"), tk.StringVar(), tk.BooleanVar(value=False)
        ttk.Label(ff, text="첫 요청 시점").grid(row=0, column=0, sticky="w")
        f1 = ttk.Frame(ff)
        f1.grid(row=0, column=1, columnspan=2, sticky="w")
        ttk.Label(f1, text="오픈").pack(side="left")
        e_first = ttk.Entry(f1, textvariable=self.v_first, width=6)
        e_first.pack(side="left", padx=4)
        ttk.Label(f1, text="초").pack(side="left")
        r_side = [ttk.Radiobutton(f1, text=x, value=x, variable=self.v_side) for x in SIDES]
        for w in r_side:
            w.pack(side="left", padx=(8, 0))
        ttk.Label(ff, text="오픈 시각 기준으로 첫 예약 요청을 보내는 때입니다.\n"
                           "너무 이르면 '아직 오픈 전'으로 거절되고,\n그 뒤 약 3초 동안은 다시 받아 주지 않습니다.",
                  foreground="gray").grid(row=1, column=0, columnspan=3, sticky="w")
        ttk.Label(ff, text="다시 보내는 간격").grid(row=2, column=0, sticky="w")
        f2 = ttk.Frame(ff)
        f2.grid(row=2, column=1, columnspan=2, sticky="w")
        e_every = ttk.Entry(f2, textvariable=self.v_every, width=6)
        e_every.pack(side="left", padx=(0, 4))
        ttk.Label(f2, text="초마다 (오픈 뒤 %d초까지)" % (nf.STREAM_FOR // 1000)).pack(side="left")
        ttk.Label(ff, text="마감 시 대체 회차").grid(row=3, column=0, sticky="w")
        self.cb_fb = ttk.Combobox(ff, width=26, values=FALLBACK)   # '20:55,17:45' 직접 입력 가능
        self.cb_fb.set(FALLBACK[0])
        self.cb_fb.grid(row=3, column=1, columnspan=2, sticky="ew")
        ttk.Label(ff, text="문항 답").grid(row=4, column=0, sticky="w")
        e_ans = ttk.Entry(ff, textvariable=self.v_ans)
        e_ans.grid(row=4, column=1, columnspan=2, sticky="ew")
        ttk.Label(ff, text="신청서에 고르는 문항이 있을 때만. 예: 참여인원=2인", foreground="gray").grid(
            row=5, column=1, columnspan=2, sticky="w")
        c_dry = ttk.Checkbutton(ff, text="연습 모드 (실제 예약 요청은 보내지 않음)", variable=self.v_dry)
        c_dry.grid(row=6, column=0, columnspan=3, sticky="w")
        self.btn = ttk.Button(ff, text="시작", command=self.on_start)
        self.btn.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        # busy 중에도 직접 켜야 해서 form_widgets에 넣지 않는다
        self.btn_cancel = ttk.Button(ff, text="중단", command=self.on_cancel, state="disabled")
        self.btn_cancel.grid(row=7, column=2, sticky="ew", pady=(6, 0))
        ff.columnconfigure(1, weight=1)
        self.form_widgets = [e_url, e_day, self.btn_look, self.cb_tm, e_open, self.btn_login, e_first, *r_side, e_every,
                             self.cb_fb, e_ans, c_dry, self.btn]

        self.status = ttk.Label(top, text="")
        self.status.grid(row=2, column=0, columnspan=2, sticky="w")
        self.log_txt = scrolledtext.ScrolledText(top, height=12, state="disabled")
        self.log_txt.grid(row=3, column=0, columnspan=2, sticky="nsew")
        top.rowconfigure(3, weight=1)

        p = load_profile() or {}
        for k, var in (("url", self.v_url), ("day", self.v_day), ("first", self.v_first), ("every", self.v_every),
                       ("answers", self.v_ans)):
            if p.get(k):
                var.set(p[k])
        if p.get("side") in SIDES:
            self.v_side.set(p["side"])
        if p.get("time"):
            self.cb_tm.set(p["time"])
        if p.get("fallback"):
            self.cb_fb.set(p["fallback"])

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.poll()

    # ---- 스레드/큐 ----
    def show_help(self):
        """이용방법 창. 이미 열려 있으면 앞으로 가져온다."""
        w = getattr(self, "help_win", None)
        if w is None or not w.winfo_exists():
            self.help_win = w = tk.Toplevel(self.root)
            w.title("이용방법")
            w.txt = scrolledtext.ScrolledText(w, width=84, height=32, wrap="word")
            w.txt.insert("1.0", HELP)
            w.txt.configure(state="disabled")
            w.txt.pack(fill="both", expand=True, padx=8, pady=(8, 0))
            ttk.Button(w, text="닫기", command=w.destroy).pack(pady=8)
        w.lift()
        return w

    def log(self, m):
        """실행 스레드에서도 부른다. 여기서는 큐에만 넣고 파일 기록은 화면 스레드가 한다(첫 요청 직전에 파일 쓰기로 늦어지지 않게)."""
        self.q.put(("log", m, time.time()))

    def _write(self, items):
        try:   # 파일 기록 실패로 앱이 죽지 않게 한다
            with open(WAIT_LOG, "a", encoding="utf-8") as f:
                for m, t in items:
                    f.write("%s.%03d %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)), int(t * 1000) % 1000, m))
        except Exception:
            pass

    def _append(self, m):
        self.log_txt.configure(state="normal")
        self.log_txt.insert("end", m + "\n")
        self.log_txt.see("end")
        self.log_txt.configure(state="disabled")

    def poll(self):
        try:
            self._drain()
        finally:
            self.root.after(100, self.poll)

    def _drain(self):
        """큐에 쌓인 로그·이벤트·작업 결과를 처리하고, 로그는 한 번에 파일로 쓴다."""
        lines = []
        try:
            while True:
                try:
                    it = self.q.get_nowait()
                except queue.Empty:
                    break
                try:
                    if it[0] == "log":
                        self._append(it[1])
                        lines.append(it[1:])
                    elif it[0] == "ev":
                        self.on_event(it[1])
                    else:
                        _, cb, err_cb, (kind, val) = it
                        self.set_busy(False)
                        if kind == "err":
                            self.log(val)   # 중단·오류도 로그 파일에 남게
                            if err_cb:
                                err_cb(val)
                            else:
                                messagebox.showerror("오류", val)
                        else:
                            cb(val)
                except Exception as e:
                    self._append(f"화면 갱신 오류: {type(e).__name__}: {e}")
        finally:
            if lines:
                self._write(lines)

    def on_event(self, kind):
        if kind == "send":   # 예약 요청 시작: 이후엔 중단 불가
            self.sending = True
            self.btn_cancel.configure(state="disabled")
            self.status.configure(text="예약 요청 중: 중단할 수 없습니다")
        elif kind in ("login", "logout"):   # 사람이 크롬 창에서 로그인해야 한다
            self.waiting_login = True
            self.status.configure(text="크롬 창에서 네이버에 로그인하세요")
            self._alert()
        elif kind == "login_ok":
            self.waiting_login = False

    waiting_login = False

    def _alert(self):
        try:
            self.root.bell()
            self.root.deiconify()
            self.root.lift()
        except tk.TclError:
            pass

    def run_bg(self, fn, done, err_cb=None):
        self.set_busy(True)

        def work():
            try:
                r = ("ok", fn())
            except (nf.Abort, nf.CdpError, ValueError) as e:
                r = ("err", str(e))
            except Exception as e:
                r = ("err", f"{type(e).__name__}: {e}")
            self.q.put(("done", done, err_cb, r))
        threading.Thread(target=work, daemon=True).start()

    def set_busy(self, b):
        self.busy = b
        for w in self.form_widgets:
            try:
                w.configure(state="disabled" if b else "normal")
            except tk.TclError:
                pass
        if not b:
            self.running = self.sending = self.waiting_login = False
            self.status.configure(text="")
            self.btn_cancel.configure(state="disabled")

    # ---- 조회·로그인 ----
    def _ids(self):
        try:
            return nf.parse_url(self.v_url.get().strip())
        except ValueError as e:
            messagebox.showwarning("확인", str(e))
            return None

    def on_lookup(self):
        ids, day = self._ids(), self.v_day.get().strip()
        if not ids:
            return
        try:
            dt.date.fromisoformat(day)
        except ValueError:
            messagebox.showwarning("확인", "날짜는 YYYY-MM-DD 형식으로 입력하세요.")
            return
        self.status.configure(text="크롬에서 회차를 읽는 중...")
        self.run_bg(lambda: nf.lookup(ids[0], ids[1], day), lambda r, day=day: self.fill(day, r))

    def fill(self, day, r):
        self.cb_tm["values"] = ["%s (%s/%s)" % (nf.hm(h), h.get("unitBookingCount"), h.get("unitStock")) for h in r.slots]
        note = ("회차 %d개 (예약 수/정원. 0/0 = 아직 안 열림)" % len(r.slots) if r.slots
                else "이 날짜에는 아직 회차가 없습니다. 회차 시각을 직접 적으세요 (예: 19:20)")
        self.lbl_info.configure(text="%s / %s — %s" % (r.business, r.item, note))
        self.lbl_login.configure(text="로그인됨: %s" % r.user if r.logged_in else "로그인 안 됨")
        self.log("조회 %s: %s / %s — %s. 상품 오픈 설정: %s"
                 % (day, r.business, r.item, nf.slots_text(r.slots), json.dumps(r.setting, ensure_ascii=False)))

    def on_login(self):
        ids = self._ids()
        if not ids:
            return
        self.status.configure(text="크롬을 여는 중...")
        self.run_bg(lambda: nf.login(ids[0], ids[1]), self.show_login)

    def show_login(self, user):
        if user:
            self.lbl_login.configure(text="로그인됨: %s" % user)
        else:
            self.lbl_login.configure(text="로그인 안 됨")
            messagebox.showinfo("로그인", "크롬 창에 네이버 로그인 화면을 띄웠습니다.\n직접 로그인한 뒤 이 버튼을 다시 눌러 확인하세요.\n"
                                       "('로그인 상태 유지'를 체크하면 다음에도 로그인이 남습니다.)")

    # ---- 시작 ----
    def values(self):
        return {"url": self.v_url.get(), "day": self.v_day.get(), "time": self.cb_tm.get(), "open": self.v_open.get(),
                "first": self.v_first.get(), "side": self.v_side.get(), "every": self.v_every.get(),
                "fallback": self.cb_fb.get(), "answers": self.v_ans.get()}

    def on_start(self):
        if self.busy:
            return
        v = self.values()
        try:
            a = check_start(v["url"], v["day"], v["time"], v["open"], v["first"], v["side"], v["every"], v["fallback"],
                            v["answers"], self.v_dry.get())
        except ValueError as e:
            messagebox.showwarning("확인", str(e))
            return
        late = a.open_ms is not None and a.open_ms <= time.time() * 1000
        when = "지금 바로" if a.open_ms is None or late else v["open"].strip()
        if not a.dry and not messagebox.askyesno(
                "시작 확인",
                f"상품: 업체 {a.biz} / 상품 {a.item}\n날짜·회차: {a.day} {a.time}\n오픈 시각: {when}\n"
                f"첫 요청: {nf.send_text(a.send_ms)}, 이후 {nf.secs(a.gap_ms)}초마다 다시 보냄\n"
                f"마감 시 대체 회차: {nf.fallback_text(a.fallback)}\n\n"
                "실제 예약이 만들어집니다. 결제는 크롬 창에서 직접 해야 합니다.\n시작할까요?"):
            return
        try:
            save_profile({k: v[k] for k in SAVED if k != "open"})
        except OSError:
            self.log("입력값 저장 실패")
        self.cancel = threading.Event()
        self.open_ms, self.running, self.sending = (None if late else a.open_ms), True, False
        cancel = self.cancel
        self.run_bg(lambda: nf.run(a, cancel, lambda kind: self.q.put(("ev", kind))), self.show_result)
        self.btn_cancel.configure(state="normal")
        self._tick()

    def _tick(self):
        if not self.running:
            return
        if not self.sending and not self.waiting_login:
            # shortcut: 내 PC 시계 기준(서버 시계 보정 없음), 표시용일 뿐 요청은 서버 시각에 맞춰 보낸다
            left_f = (self.open_ms - time.time() * 1000) / 1000 + 1 if self.open_ms else 0
            if left_f > 0:
                left = int(left_f)
                self.status.configure(text="오픈까지 %d:%02d:%02d" % (left // 3600, left % 3600 // 60, left % 60))
            else:
                self.status.configure(text="준비 중")
        self.root.after(500, self._tick)

    def on_cancel(self):
        if self.cancel:
            self.cancel.set()
        self.btn_cancel.configure(state="disabled")
        self.status.configure(text="중단 중...")

    def show_result(self, r):
        ok, msg = r
        self.log("결과: " + msg.replace("\n", " "))
        self._alert()
        (messagebox.showinfo if ok else messagebox.showwarning)("결과", msg)

    def on_close(self):
        if self.running:
            late = "예약 요청 중입니다. 지금 닫으면 결과를 못 보고 결제 화면도 뜨지 않습니다. 닫을까요?"
            asked_sending = self.sending
            if not messagebox.askyesno("확인", late if asked_sending else "닫으면 대기가 취소됩니다. 닫을까요?"):
                return
            # 확인 창이 떠 있는 사이 발송이 시작됐으면 취소되지 않는다: 한 번 더 묻는다
            if self.running and self.sending and not asked_sending and not messagebox.askyesno(
                    "확인", "그사이 예약 요청이 시작돼 취소되지 않습니다.\n" + late):
                return
            self.cancel.set()
        self._drain()   # 남은 로그를 파일에 쓴다
        self.root.destroy()


if __name__ == "__main__":
    _inst, n = claim_instance()   # 소켓을 끝까지 쥐고 있어야 창 번호가 유지된다
    if n:   # 창마다 다른 전용 크롬(포트·사용자 폴더)을 써서 같은 탭을 두고 다투지 않게 한다
        nf.PORT, nf.PROFILE = nf.PORT + n, nf.PROFILE + str(n + 1)
    r = tk.Tk()
    App(r)
    if n:
        r.title("%s (창 %d)" % (TITLE, n + 1))
    r.mainloop()
