"""둠이스케이프 예약 GUI. 실행: python app.py"""
import datetime as dt
import json
import pathlib
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
from types import SimpleNamespace

import doom_fire as zd

PROFILE_FILE = pathlib.Path.home() / ".doomescape_gui.json"   # 선택 기능: 예약자 정보 저장
WAIT_LOG = pathlib.Path.home() / ".doomescape.log"   # 로그(날짜·밀리초 시각, 이어 쓰기)
ZIZUM = ["1호점", "2호점", "DTH점(부평)", "FEAR점(수원)"]


def open_default(day, zizum, now=None):
    """지점·날짜로 (오픈 시각 칸 값, 안내 문구)."""
    now = now or dt.datetime.now()
    try:
        d = dt.date.fromisoformat(day)
    except ValueError:
        return "", "날짜를 YYYY-MM-DD 로 적으면 오픈 시각이 채워집니다"
    if d < now.date():
        return "", "지난 날짜입니다"
    at = zd.open_at_for(day, zizum)
    if not at:
        return "", "공지 규칙 없음. 오픈 시각을 직접 입력(YYYY-MM-DD HH:MM:SS)"
    if dt.datetime.fromisoformat(at) <= now:
        return at, "이미 열린 날짜 — [시작]하면 바로 시도"
    n, hms, note = zd.OPEN_RULES[zizum]
    return at, (f"공지 기준 자동 입력({ZIZUM[int(zizum) - 1]} {hms[:5]}, {n}일 전"
                + (f", {note}" if note else "") + "). 다르면 고치세요")


def load_profile():
    """저장 파일이 있으면 {"name", "mobile"}, 없거나 깨졌으면 None."""
    try:
        return json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_profile(enabled, name, mobile):
    """체크했으면 저장하고, 해제했으면 기존 파일을 지운다."""
    if enabled:
        PROFILE_FILE.write_text(json.dumps({"name": name, "mobile": mobile}, ensure_ascii=False),
                                encoding="utf-8")
    else:
        PROFILE_FILE.unlink(missing_ok=True)


def lookup(day, zizum):
    """(슬롯, 출처 날짜). 미오픈 날짜는 7일 전(같은 요일) 시각을 후보로 쓴다."""
    slots, src = zd.day_slots(day, zizum), day
    if slots and not any(slots.values()):   # 미오픈: 테마는 있는데 시각이 없음
        src = str(dt.date.fromisoformat(day) - dt.timedelta(days=7))
        prev = zd.day_slots(src, zizum)
        slots = {t: prev.get(t, []) for t in slots}
    return slots, src


def check_start(theme, zizum, day, time_, person, name, mobile, open_at, dry_run, now=None):
    """입력 검증. 실패하면 ValueError(사용자에게 보일 문구), 성공하면 (a, 발사시각)."""
    if not theme:
        raise ValueError("테마를 선택하세요.")
    if zizum not in ("1", "2", "3", "4"):
        raise ValueError("지점을 선택하세요.")
    if time_.endswith("(마감)"):
        raise ValueError("마감된 시각입니다.")
    if person not in range(2, 7):
        raise ValueError("인원은 2~6명")
    a = SimpleNamespace(name=name.strip(), mobile=mobile.strip(), day=day.strip(), zizum=zizum, theme=theme,
                        time=time_.strip(), person=person, dry_run=dry_run, open_at=open_at.strip())
    now = now or dt.datetime.now()
    # 이미 열린 날짜를 자동 채움값 그대로 시작: 지난 오픈 시각 검사를 건너뛰고(now=오픈 시각) 지금부터 조회
    auto = zd.open_at_for(a.day, zizum)
    opened = (a.open_at == auto and dt.date.fromisoformat(a.day) >= now.date()
              and dt.datetime.fromisoformat(auto) < now)
    try:
        fire_at = zd.validate(a, dt.datetime.fromisoformat(auto) if opened else now)
    except zd.Abort as e:
        raise ValueError(str(e))
    return a, now if opened else fire_at


class App:
    def __init__(self, root):
        self.root = root
        root.title("둠이스케이프 예약")
        self.q = queue.Queue()
        self.busy = self.running = self.sending = False
        self.cancel, self.fire_at, self.slots = None, None, {}
        zd.log = self.log

        top = ttk.Frame(root, padding=8)
        top.pack(fill="both", expand=True)
        top.columnconfigure(0, weight=1); top.columnconfigure(1, weight=1)

        sf = ttk.LabelFrame(top, text="예약 선택", padding=6)
        sf.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        ttk.Label(sf, text="지점").grid(row=0, column=0, sticky="w")
        self.cb_z = ttk.Combobox(sf, state="readonly", width=28, values=ZIZUM)
        self.cb_z.current(0)
        self.cb_z.grid(row=0, column=1, columnspan=2, sticky="ew")
        self.cb_z.bind("<<ComboboxSelected>>", self.on_zizum)
        ttk.Label(sf, text="날짜").grid(row=1, column=0, sticky="w")
        self.v_day = tk.StringVar(value=dt.date.today().isoformat())
        e_day = ttk.Entry(sf, textvariable=self.v_day, width=14)
        e_day.grid(row=1, column=1, sticky="w")
        self.btn_look = ttk.Button(sf, text="조회", command=self.on_lookup)
        self.btn_look.grid(row=1, column=2, sticky="e")
        ttk.Label(sf, text="테마").grid(row=2, column=0, sticky="w")
        self.cb_t = ttk.Combobox(sf, state="readonly", width=28)
        self.cb_t.grid(row=2, column=1, columnspan=2, sticky="ew")
        self.cb_t.bind("<<ComboboxSelected>>", self.on_theme)
        ttk.Label(sf, text="시각").grid(row=3, column=0, sticky="w")
        self.cb_tm = ttk.Combobox(sf, width=28)   # 직접 입력 가능
        self.cb_tm.grid(row=3, column=1, columnspan=2, sticky="ew")
        self.lbl_src = ttk.Label(sf, text="", wraplength=300)
        self.lbl_src.grid(row=4, column=1, columnspan=2, sticky="w")
        ttk.Label(sf, text="인원").grid(row=5, column=0, sticky="w")
        self.cb_p = ttk.Combobox(sf, state="readonly", width=28, values=["2", "3", "4", "5", "6"])
        self.cb_p.set("2")
        self.cb_p.grid(row=5, column=1, columnspan=2, sticky="ew")
        ttk.Label(sf, text="오픈 시각").grid(row=6, column=0, sticky="w")
        self.v_open = tk.StringVar()
        e_open = ttk.Entry(sf, textvariable=self.v_open, width=22)
        e_open.grid(row=6, column=1, columnspan=2, sticky="w")
        self.lbl_open = ttk.Label(sf, text="", wraplength=300)
        self.lbl_open.grid(row=7, column=1, columnspan=2, sticky="w")
        sf.columnconfigure(1, weight=1)

        ff = ttk.LabelFrame(top, text="예약자 정보", padding=6)
        ff.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self.v_name, self.v_mobile, self.v_save = tk.StringVar(), tk.StringVar(), tk.BooleanVar()
        self.v_dry = tk.BooleanVar(value=False)
        ttk.Label(ff, text="이름").grid(row=0, column=0, sticky="w")
        e1 = ttk.Entry(ff, textvariable=self.v_name); e1.grid(row=0, column=1, sticky="ew")
        ttk.Label(ff, text="휴대폰").grid(row=1, column=0, sticky="w")
        e2 = ttk.Entry(ff, textvariable=self.v_mobile); e2.grid(row=1, column=1, sticky="ew")
        ttk.Label(ff, text="예: 010-1234-5678").grid(row=1, column=2, sticky="w")
        c2 = ttk.Checkbutton(ff, text="이 PC에 저장 (평문 파일)", variable=self.v_save)
        c2.grid(row=2, column=0, columnspan=3, sticky="w")
        c3 = ttk.Checkbutton(ff, text="드라이런 (예약 제출은 하지 않음)", variable=self.v_dry)
        c3.grid(row=3, column=0, columnspan=3, sticky="w")
        self.btn = ttk.Button(ff, text="시작", command=self.on_start)
        self.btn.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        # busy 중에도 직접 켜야 해서 form_widgets에 넣지 않는다
        self.btn_cancel = ttk.Button(ff, text="중단", command=self.on_cancel, state="disabled")
        self.btn_cancel.grid(row=4, column=2, sticky="ew", pady=(6, 0))
        ff.columnconfigure(1, weight=1)
        self.v_day.trace_add("write", lambda *_: self.on_zizum())   # 날짜를 바꾸면 이전 조회 결과를 비움
        self.refill_open()
        self.form_widgets = [self.cb_z, e_day, self.btn_look, self.cb_t, self.cb_tm, self.cb_p, e_open,
                             e1, e2, c2, c3, self.btn]

        self.status = ttk.Label(top, text="")
        self.status.grid(row=1, column=0, columnspan=2, sticky="w")
        self.log_txt = scrolledtext.ScrolledText(top, height=10, state="disabled")
        self.log_txt.grid(row=2, column=0, columnspan=2, sticky="nsew")
        top.rowconfigure(2, weight=1)

        p = load_profile()
        if p:
            self.v_name.set(p.get("name", "")); self.v_mobile.set(p.get("mobile", ""))
            self.v_save.set(True)

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.poll()

    # ---- 스레드/큐 ----
    def log(self, m):
        self.q.put(("log", m))
        try:   # 파일 기록 실패로 앱이 죽지 않게 한다
            t = time.time()
            with open(WAIT_LOG, "a", encoding="utf-8") as f:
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
            while True:
                try:
                    it = self.q.get_nowait()
                except queue.Empty:
                    break
                try:
                    if it[0] == "log":
                        self._append(it[1])
                    elif it[0] == "ev":   # 예약 요청 시작: 이후엔 중단 불가
                        self.sending = True
                        self.btn_cancel.configure(state="disabled")
                        self.status.configure(text="예약 요청 중: 중단할 수 없습니다")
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
            self.root.after(100, self.poll)

    def run_bg(self, fn, done, err_cb=None):
        self.set_busy(True)

        def work():
            try:
                r = ("ok", fn())
            except zd.Abort as e:
                r = ("err", str(e))
            except Exception as e:
                r = ("err", f"{type(e).__name__}: {e}")
            self.q.put(("done", done, err_cb, r))
        threading.Thread(target=work, daemon=True).start()

    def set_busy(self, b):
        self.busy = b
        for w in self.form_widgets:
            try:
                w.configure(state="disabled" if b else ("readonly" if w in (self.cb_z, self.cb_t, self.cb_p) else "normal"))
            except tk.TclError:
                pass
        if not b:
            self.running = self.sending = False
            self.status.configure(text="")
            self.btn_cancel.configure(state="disabled")

    # ---- 조회 ----
    def on_zizum(self, _=None):
        self.slots = {}
        self.cb_t["values"] = []; self.cb_t.set("")
        self.cb_tm["values"] = []; self.cb_tm.set("")
        self.lbl_src.configure(text="")
        self.refill_open()

    def refill_open(self):
        at, note = open_default(self.v_day.get().strip(), str(self.cb_z.current() + 1))
        self.v_open.set(at); self.lbl_open.configure(text=note)

    def on_lookup(self):
        day, z = self.v_day.get().strip(), str(self.cb_z.current() + 1)
        try:
            dt.date.fromisoformat(day)
        except ValueError:
            messagebox.showwarning("확인", "날짜는 YYYY-MM-DD 형식으로 입력하세요.")
            return
        self.run_bg(lambda: lookup(day, z), lambda r, day=day: self.fill(day, *r))

    def fill(self, day, slots, src):
        self.slots = {t: [tm if ok or src != day else f"{tm} (마감)" for tm, ok in lst] for t, lst in slots.items()}
        self.cb_t["values"] = list(self.slots)
        self.cb_t.set(""); self.cb_tm["values"] = []; self.cb_tm.set("")
        self.lbl_src.configure(text=f"아직 안 열린 날짜라 {src}(같은 요일) 기준 후보. 다르면 직접 입력" if src != day else "")
        self.status.configure(text="" if slots else "테마를 못 읽었습니다")

    def on_theme(self, _=None):
        self.cb_tm["values"] = self.slots.get(self.cb_t.get(), []); self.cb_tm.set("")

    # ---- 시작 ----
    def on_start(self):
        if self.busy:
            return
        z = str(self.cb_z.current() + 1)
        try:
            p = int(self.cb_p.get())
        except ValueError:
            p = 0
        try:
            a, fire_at = check_start(self.cb_t.get(), z, self.v_day.get(), self.cb_tm.get(), p,
                                     self.v_name.get(), self.v_mobile.get(), self.v_open.get(), self.v_dry.get())
        except ValueError as e:
            messagebox.showwarning("확인", str(e))
            return
        if not a.dry_run and not messagebox.askyesno(
                "시작 확인",
                f"지점: {self.cb_z.get()}\n테마: {a.theme}\n날짜: {a.day} {a.time}\n인원: {a.person}명\n"
                f"오픈 시각: {a.open_at}\n\n실제 예약이 생성되고 무통장입금으로 확정됩니다.\n시작할까요?"):
            return
        fire_at = max(fire_at, dt.datetime.now())   # 확인 창에서 지체해도 30초 조회 창이 지금부터 열리게
        try:
            save_profile(self.v_save.get(), a.name, a.mobile)
        except OSError:
            self.log("예약자 정보 저장 실패")
        self.cancel = threading.Event()
        self.fire_at, self.running, self.sending = fire_at, True, False
        cancel = self.cancel
        self.run_bg(lambda: zd.run(a, fire_at, cancel, lambda: self.q.put(("ev", "book", None))), self.show_result)
        self.btn_cancel.configure(state="normal")
        self._tick()

    def _tick(self):
        if not self.running:
            return
        if not self.sending and self.fire_at:
            # shortcut: 내 PC 시계 기준(서버 시계 보정 없음), 표시용일 뿐 발사는 wait_open 이 서버 시각으로 한다
            left_f = (self.fire_at + dt.timedelta(seconds=1) - dt.datetime.now()).total_seconds()
            if left_f > 0:
                left = int(left_f)
                self.status.configure(text="오픈까지 %d:%02d:%02d" % (left // 3600, left % 3600 // 60, left % 60))
            else:
                self.status.configure(text="조회 중")
        self.root.after(500, self._tick)

    def on_cancel(self):
        if self.cancel:
            self.cancel.set()
        self.btn_cancel.configure(state="disabled")
        self.status.configure(text="중단 중...")

    def show_result(self, r):
        ok, msg = r
        (messagebox.showinfo if ok else messagebox.showwarning)("결과", msg)

    def on_close(self):
        if self.running:
            msg = ("예약/결제 요청 중입니다. 지금 닫으면 결과를 못 볼 수 있습니다. 닫을까요?" if self.sending
                   else "닫으면 대기가 취소됩니다. 닫을까요?")
            if not messagebox.askyesno("확인", msg):
                return
            self.cancel.set()
        self.root.destroy()


if __name__ == "__main__":
    zd.SAVE_DIR = str(pathlib.Path.home())   # 결제 페이지 저장 위치를 통합 exe 와 같게
    r = tk.Tk()
    App(r)
    r.mainloop()
