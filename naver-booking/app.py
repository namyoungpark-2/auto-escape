"""네이버 예약 GUI. 실행: python app.py"""
import datetime as dt
import json
import pathlib
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
from types import SimpleNamespace

import naver_fire as nf

PROFILE_FILE = pathlib.Path.home() / ".naverbooking_gui.json"   # 마지막 입력값(상품 주소·시각·발사 설정). 이름·연락처는 없다
WAIT_LOG = pathlib.Path.home() / ".naverbooking.log"   # 로그(날짜·밀리초 시각, 이어 쓰기)
FALLBACK = ["안 함", "가까운 시각 순으로 아무 회차"]
SAVED = ("url", "day", "time", "open", "send", "gap", "fallback", "answers")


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


def check_start(url, day, time_, open_at, send, gap, fallback, answers, dry, now=None):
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
    try:
        send_ms = int(send.strip())
    except ValueError:
        raise ValueError("발사 타이밍은 숫자(ms)로 적으세요. 예: -400 = 오픈 0.4초 전, 20 = 오픈 0.02초 뒤")
    if not -1500 <= send_ms <= 5000:   # 오픈 2초 전까지는 조회를 하고 있어 그보다 이른 발사는 지킬 수 없다
        raise ValueError("발사 타이밍은 -1500 ~ 5000 ms 사이로 적으세요.")
    try:
        gap_ms = int(gap.strip())
    except ValueError:
        raise ValueError("연속 발사 간격은 숫자(ms)로 적으세요. 예: 150")
    if not 50 <= gap_ms <= 2000:
        raise ValueError("연속 발사 간격은 50 ~ 2000 ms 사이로 적으세요.")
    return SimpleNamespace(biz=biz, item=item, day=str(d), time=tm, open_ms=nf.open_ms(open_at), send_ms=send_ms,
                           gap_ms=gap_ms, fallback=parse_fallback(fallback), answers=parse_answers(answers),
                           dry=bool(dry), port=nf.PORT)


class App:
    def __init__(self, root):
        self.root = root
        root.title("네이버 예약")
        self.q = queue.Queue()
        self.busy = self.running = self.sending = False
        self.cancel, self.open_ms = None, None
        nf.log = self.log

        top = ttk.Frame(root, padding=8)
        top.pack(fill="both", expand=True)
        top.columnconfigure(0, weight=1); top.columnconfigure(1, weight=1)

        sf = ttk.LabelFrame(top, text="예약 선택", padding=6)
        sf.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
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

        ff = ttk.LabelFrame(top, text="발사 설정", padding=6)
        ff.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self.v_send, self.v_gap, self.v_ans = tk.StringVar(value="-400"), tk.StringVar(value="150"), tk.StringVar()
        self.v_dry = tk.BooleanVar(value=False)
        ttk.Label(ff, text="발사 타이밍(ms)").grid(row=0, column=0, sticky="w")
        e_send = ttk.Entry(ff, textvariable=self.v_send, width=8)
        e_send.grid(row=0, column=1, sticky="w")
        ttk.Label(ff, text="오픈 기준 첫 요청을 보내는 시각. 음수 = 오픈 전 (-400 = 0.4초 전). "
                           "너무 이르면 '오픈 전'으로 거절되고 약 3초 동안 다시 심사받지 못합니다",
                  foreground="gray", wraplength=330).grid(row=1, column=0, columnspan=3, sticky="w")
        ttk.Label(ff, text="연속 발사 간격(ms)").grid(row=2, column=0, sticky="w")
        e_gap = ttk.Entry(ff, textvariable=self.v_gap, width=8)
        e_gap.grid(row=2, column=1, sticky="w")
        ttk.Label(ff, text="마감 시 대체 회차").grid(row=3, column=0, sticky="w")
        self.cb_fb = ttk.Combobox(ff, width=26, values=FALLBACK)   # '20:55,17:45' 직접 입력 가능
        self.cb_fb.set(FALLBACK[0])
        self.cb_fb.grid(row=3, column=1, columnspan=2, sticky="ew")
        ttk.Label(ff, text="문항 답").grid(row=4, column=0, sticky="w")
        e_ans = ttk.Entry(ff, textvariable=self.v_ans)
        e_ans.grid(row=4, column=1, columnspan=2, sticky="ew")
        ttk.Label(ff, text="신청서에 고르는 문항이 있을 때만. 예: 참여인원=2인", foreground="gray").grid(
            row=5, column=1, columnspan=2, sticky="w")
        c_dry = ttk.Checkbutton(ff, text="드라이런 (예약 요청은 보내지 않음)", variable=self.v_dry)
        c_dry.grid(row=6, column=0, columnspan=3, sticky="w")
        self.btn = ttk.Button(ff, text="시작", command=self.on_start)
        self.btn.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        # busy 중에도 직접 켜야 해서 form_widgets에 넣지 않는다
        self.btn_cancel = ttk.Button(ff, text="중단", command=self.on_cancel, state="disabled")
        self.btn_cancel.grid(row=7, column=2, sticky="ew", pady=(6, 0))
        ff.columnconfigure(1, weight=1)
        self.form_widgets = [e_url, e_day, self.btn_look, self.cb_tm, e_open, self.btn_login, e_send, e_gap,
                             self.cb_fb, e_ans, c_dry, self.btn]

        self.status = ttk.Label(top, text="")
        self.status.grid(row=1, column=0, columnspan=2, sticky="w")
        self.log_txt = scrolledtext.ScrolledText(top, height=12, state="disabled")
        self.log_txt.grid(row=2, column=0, columnspan=2, sticky="nsew")
        top.rowconfigure(2, weight=1)

        p = load_profile() or {}
        for k, var in (("url", self.v_url), ("day", self.v_day), ("send", self.v_send), ("gap", self.v_gap),
                       ("answers", self.v_ans)):
            if p.get(k):
                var.set(p[k])
        if p.get("time"):
            self.cb_tm.set(p["time"])
        if p.get("fallback"):
            self.cb_fb.set(p["fallback"])

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.poll()

    # ---- 스레드/큐 ----
    def log(self, m):
        """실행 스레드에서도 부른다. 여기서는 큐에만 넣고 파일 기록은 화면 스레드가 한다(발사 직전에 파일 쓰기로 늦어지지 않게)."""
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
                "send": self.v_send.get(), "gap": self.v_gap.get(), "fallback": self.cb_fb.get(), "answers": self.v_ans.get()}

    def on_start(self):
        if self.busy:
            return
        v = self.values()
        try:
            a = check_start(v["url"], v["day"], v["time"], v["open"], v["send"], v["gap"], v["fallback"], v["answers"],
                            self.v_dry.get())
        except ValueError as e:
            messagebox.showwarning("확인", str(e))
            return
        late = a.open_ms is not None and a.open_ms <= time.time() * 1000
        when = "지금 바로" if a.open_ms is None or late else v["open"].strip()
        if not a.dry and not messagebox.askyesno(
                "시작 확인",
                f"상품: 업체 {a.biz} / 상품 {a.item}\n날짜·회차: {a.day} {a.time}\n오픈 시각: {when}\n"
                f"발사 타이밍: 오픈 {a.send_ms:+d}ms, 이후 {a.gap_ms}ms 간격\n"
                f"마감 시 대체 회차: {a.fallback or '안 함'}\n\n"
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
            # shortcut: 내 PC 시계 기준(서버 시계 보정 없음), 표시용일 뿐 발사는 서버 시각으로 한다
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
    r = tk.Tk()
    App(r)
    r.mainloop()
