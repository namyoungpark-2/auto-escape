"""비트포비아 던전 예약 GUI. 실행: python app.py"""
import datetime as dt
import json
import os
import pathlib
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext

import xdungeon_fire as xf

PROFILE_FILE = pathlib.Path.home() / ".xdungeon_gui.json"   # 선택 기능: 예약자 정보 저장
WAIT_LOG = pathlib.Path.home() / ".xdungeon.log"   # 로그(날짜·밀리초 시각, 이어 쓰기)
COLOR_NAMES = ["빨강", "파랑", "초록"]
PAY_GUIDE = """■ 결제는 프로그램이 하지 않습니다
• 결제 페이지가 뜨면 그 크롬 창에서 직접 가상계좌를 발급받으세요.
• 10분 안에 예약자명으로 입금하세요. 입금하지 않으면 자동 취소됩니다.
• 그 크롬 창을 닫거나 새로고침하지 마세요. 다른 브라우저에서는 결제를 이어갈 수 없습니다.
• 예약은 사이트 '예약확인 및 취소'에서 확인하세요."""


def chrome_exe():   # keyescape captcha.py 에서 복사 (폴더별 빌드)
    for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              os.path.expanduser("~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
              "/Applications/Chromium.app/Contents/MacOS/Chromium",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")):
        if os.path.exists(p):
            return p
    raise RuntimeError("크롬 실행 파일을 못 찾음")


def result_message(text):
    # "결과: 성공 응답 없음"(실패)에는 결제 안내를 붙이지 않도록 "성공 —" 로 구분
    return (text + ("\n\n" + PAY_GUIDE if text.startswith("결과: 성공 —") else "")
            + "\n\n※ 결과는 문자나 사이트 '예약확인 및 취소'에서 꼭 확인하세요.")


def check_start(zizum, theme_num, day, look, time_, person, amount, name, mobile, at_s, now=None):
    """입력 검증. 실패하면 ValueError(사용자에게 보일 문구), 성공하면 작업 dict."""
    if not zizum:
        raise ValueError("지점을 선택하세요.")
    if not theme_num:
        raise ValueError("테마를 선택하세요.")
    try:
        dt.date.fromisoformat(day)
    except ValueError:
        raise ValueError("날짜는 YYYY-MM-DD 형식으로 입력하세요.")
    if look is None or (look["zizum"], look["theme_num"], look["day"]) != (zizum, theme_num, day):
        raise ValueError("지점·테마·날짜를 바꿨으면 [조회]를 다시 누르세요.")
    if not time_ or time_ not in look["times"]:
        raise ValueError("시간을 선택하세요.")
    if person not in look["persons"]:
        raise ValueError("인원을 선택하세요.")
    if amount.strip():
        if not amount.strip().isdigit() or int(amount) <= 0:
            raise ValueError("금액은 숫자(원)로 입력하세요.")
        amount = int(amount)
    elif look["prices"]:
        amount = int(look["prices"][f"price{max(int(person), 2)}"])   # 1명은 2인 금액(사이트 동작)
    else:
        raise ValueError("금액을 읽지 못했습니다. 금액(원) 칸에 직접 입력하세요.")
    # shortcut: 금액을 못 읽으면 인원당 금액이 같다고 보고 계산 — 테마에 따라 인원당 금액이 달라 직접 입력하면 거절될 수 있음
    prices = look["prices"] or {f"price{n}": str(amount * n // max(int(person), 2)) for n in range(2, 8)}
    if not name.strip():
        raise ValueError("이름을 입력하세요.")
    if not re.fullmatch(r"010-\d{4}-\d{4}", mobile.strip()):
        raise ValueError("휴대폰은 010-0000-0000 형식으로 입력하세요.")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", at_s.strip()):
        raise ValueError('오픈 시각은 "2026-12-08 13:00:00" 형식으로 입력하세요.')
    try:
        fire_at = xf.parse_open_at(at_s.strip(), now)
    except xf.Abort as e:
        raise ValueError(str(e))
    return {"zizum": zizum, "theme_num": theme_num, "day": day, "time": time_,
            "time_index": str(look["times"].index(time_)), "person": person, "person_max": look["person_max"],
            "prices": prices, "amount": amount, "name": name.strip(), "mobile": mobile.strip(), "fire_at": fire_at}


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


class App:
    def __init__(self, root):
        self.root = root
        root.title("비트포비아 던전 예약")
        self.q = queue.Queue()
        self.answers = queue.Queue()
        self.busy = self.running = self.sending = False
        self.cancel = None
        self.fire_at, self.offset = None, 0.0
        self.theme_ids, self.theme_names, self.look = [], {}, None
        self.person_keys = []
        xf.log = self.log

        top = ttk.Frame(root, padding=8)
        top.pack(fill="both", expand=True)
        top.columnconfigure(0, weight=1); top.columnconfigure(1, weight=1)

        sf = ttk.LabelFrame(top, text="예약 선택", padding=6)
        sf.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        ttk.Label(sf, text="지점").grid(row=0, column=0, sticky="w")
        self.cb_z = ttk.Combobox(sf, state="readonly", width=28, values=[n for _, n, _ in xf.ZIZUMS])
        self.cb_z.grid(row=0, column=1, columnspan=2, sticky="ew")
        self.cb_z.bind("<<ComboboxSelected>>", self.on_zizum)
        ttk.Label(sf, text="테마").grid(row=1, column=0, sticky="w")
        self.cb_t = ttk.Combobox(sf, state="readonly", width=28)
        self.cb_t.grid(row=1, column=1, columnspan=2, sticky="ew")
        self.cb_t.bind("<<ComboboxSelected>>", self.on_theme)
        ttk.Label(sf, text="날짜").grid(row=2, column=0, sticky="w")
        self.v_day = tk.StringVar(value=dt.date.today().isoformat())
        e_day = ttk.Entry(sf, textvariable=self.v_day, width=14)
        e_day.grid(row=2, column=1, sticky="w")
        self.btn_look = ttk.Button(sf, text="조회", command=self.on_lookup)
        self.btn_look.grid(row=2, column=2, sticky="e")
        ttk.Label(sf, text="시간").grid(row=3, column=0, sticky="nw")
        self.lb = tk.Listbox(sf, height=8, exportselection=False, width=30)
        self.lb.grid(row=3, column=1, columnspan=2, sticky="ew")
        self.lbl_src = ttk.Label(sf, text="", wraplength=300)
        self.lbl_src.grid(row=4, column=1, columnspan=2, sticky="w")
        ttk.Label(sf, text="인원").grid(row=5, column=0, sticky="w")
        self.cb_p = ttk.Combobox(sf, state="readonly", width=28)
        self.cb_p.grid(row=5, column=1, columnspan=2, sticky="ew")
        ttk.Label(sf, text="금액(원)").grid(row=6, column=0, sticky="w")
        self.v_amount = tk.StringVar()
        e_amount = ttk.Entry(sf, textvariable=self.v_amount, width=14)
        e_amount.grid(row=6, column=1, sticky="w")
        ttk.Label(sf, text="못 읽었을 때만 입력").grid(row=6, column=2, sticky="w")
        ttk.Label(sf, text="오픈 시각").grid(row=7, column=0, sticky="w")
        self.v_open = tk.StringVar()
        e_open = ttk.Entry(sf, textvariable=self.v_open, width=22)
        e_open.grid(row=7, column=1, columnspan=2, sticky="w")
        ttk.Label(sf, text="공지 기준: 예약일 6일 전 지점별 시각(바뀔 수 있음)",
                  wraplength=300).grid(row=8, column=1, columnspan=2, sticky="w")
        sf.columnconfigure(1, weight=1)

        ff = ttk.LabelFrame(top, text="예약자 정보", padding=6)
        ff.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self.v_name, self.v_mobile, self.v_save = tk.StringVar(), tk.StringVar(), tk.BooleanVar()
        ttk.Label(ff, text="이름").grid(row=0, column=0, sticky="w")
        e1 = ttk.Entry(ff, textvariable=self.v_name); e1.grid(row=0, column=1, sticky="ew")
        ttk.Label(ff, text="휴대폰").grid(row=1, column=0, sticky="w")
        e2 = ttk.Entry(ff, textvariable=self.v_mobile); e2.grid(row=1, column=1, sticky="ew")
        ttk.Label(ff, text="예: 010-0000-0000").grid(row=1, column=2, sticky="w")
        c2 = ttk.Checkbutton(ff, text="이 PC에 저장 (평문 파일)", variable=self.v_save)
        c2.grid(row=2, column=0, columnspan=3, sticky="w")
        self.btn = ttk.Button(ff, text="시작", command=self.on_start)
        self.btn.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        # busy 중에도 직접 켜야 해서 form_widgets에 넣지 않는다
        self.btn_cancel = ttk.Button(ff, text="대기 취소", command=self.on_cancel, state="disabled")
        self.btn_cancel.grid(row=3, column=2, sticky="ew", pady=(6, 0))
        ff.columnconfigure(1, weight=1)
        self.form_widgets = [self.cb_z, self.cb_t, e_day, self.btn_look, self.lb, self.cb_p, e_amount, e_open,
                             e1, e2, c2, self.btn]

        cf = ttk.LabelFrame(top, text="캡챠 (사람이 입력)", padding=6)
        cf.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.cap = []   # k-1 -> (Entry, 입력 버튼, 새 이미지 버튼, StringVar)
        for k in range(1, xf.SESSIONS + 1):
            v = tk.StringVar()
            tk.Label(cf, text=f"S{k} {COLOR_NAMES[k - 1]}", bg=xf.COLORS[k - 1], fg="white", width=8
                     ).grid(row=k - 1, column=0, padx=(0, 6), pady=1)
            e = ttk.Entry(cf, textvariable=v, width=10, state="disabled")
            e.grid(row=k - 1, column=1)
            e.bind("<Return>", lambda _e, k=k: self.on_code(k))
            b1 = ttk.Button(cf, text="입력", command=lambda k=k: self.on_code(k), state="disabled")
            b1.grid(row=k - 1, column=2, padx=4)
            b2 = ttk.Button(cf, text="새 이미지", command=lambda k=k: self.on_new_image(k), state="disabled")
            b2.grid(row=k - 1, column=3)
            self.cap.append((e, b1, b2, v))
        ttk.Label(cf, text="오픈 몇 분 전에 시작하세요. 크롬 창 위 띠 번호와 같은 칸에 그 창의 숫자를 입력",
                  wraplength=560).grid(row=xf.SESSIONS, column=0, columnspan=4, sticky="w")

        self.status = ttk.Label(top, text="")
        self.status.grid(row=2, column=0, columnspan=2, sticky="w")
        self.log_txt = scrolledtext.ScrolledText(top, height=10, state="disabled")
        self.log_txt.grid(row=3, column=0, columnspan=2, sticky="nsew")
        top.rowconfigure(3, weight=1)

        p = load_profile()
        if p:
            self.v_name.set(p.get("name", "")); self.v_mobile.set(p.get("mobile", ""))
            self.v_save.set(True)

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.poll()   # 시작할 때 네트워크 요청 없음: 테마는 지점을 고른 뒤에 읽는다

    # ---- 스레드/큐 ----
    def log(self, m):
        self.q.put(("log", m))
        try:   # 파일 기록 실패로 앱이 죽지 않게 한다
            t = time.time()
            with open(WAIT_LOG, "a", encoding="utf-8") as f:
                f.write("%s.%03d %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)), int(t * 1000) % 1000, m))
        except Exception:
            pass

    def notify(self, k, v):
        self.q.put(("ev", k, v))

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
                    elif it[0] == "ask":
                        self.enable_cap(it[1])
                    elif it[0] == "ev":
                        self.on_event(it[1], it[2])
                    else:
                        _, cb, err_cb, (kind, val) = it
                        self.set_busy(False)
                        if kind == "err":
                            self._append(val)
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
            except xf.Abort as e:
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
            self.btn_cancel.configure(state="disabled")
            for k in range(1, xf.SESSIONS + 1):
                self.disable_cap(k)

    # ---- 조회 ----
    def zizum_id(self):
        i = self.cb_z.current()
        return xf.ZIZUMS[i][0] if i >= 0 else ""

    def fill_themes(self, names):
        if not names:
            return self.themes_failed("")
        self.theme_names = names
        self.theme_ids = list(names)
        self.cb_t["values"] = [names[i] for i in self.theme_ids]

    def themes_failed(self, _):
        self.status.configure(text="테마 목록을 못 읽었습니다. 인터넷 연결 또는 사이트 변경 확인 후 지점을 다시 고르세요")

    def clear_look(self):
        self.look = None
        self.v_amount.set("")
        self.lb.delete(0, "end"); self.lbl_src.configure(text="")
        self.cb_p["values"] = []; self.cb_p.set(""); self.person_keys = []

    def on_zizum(self, _=None):
        self.theme_ids, self.theme_names = [], {}
        self.cb_t["values"] = []; self.cb_t.set("")
        self.clear_look()
        z = self.zizum_id()
        self.run_bg(lambda: xf.list_themes(z, dt.date.today().isoformat()), self.fill_themes, self.themes_failed)

    def on_theme(self, _=None):
        self.clear_look()

    def on_lookup(self):
        z = self.zizum_id()
        i = self.cb_t.current()
        t = self.theme_ids[i] if i >= 0 else ""
        if not z or not t:
            messagebox.showwarning("확인", "지점을 선택하세요." if not z else "테마를 선택하세요.")
            return
        day = self.v_day.get().strip()
        try:
            dt.date.fromisoformat(day)
        except ValueError:
            messagebox.showwarning("확인", "날짜는 YYYY-MM-DD 형식으로 입력하세요.")
            return
        self.run_bg(lambda: xf.lookup(z, t, day), lambda r: self.fill_day(z, t, day, r))

    def fill_day(self, z, t, day, r):
        self.look = {**r, "zizum": z, "theme_num": t, "day": day}
        prices = r["prices"]
        self.lb.delete(0, "end")
        for tm in r["times"]:
            self.lb.insert("end", tm)
        self.person_keys = list(r["persons"])
        self.cb_p["values"] = [f"{p}명 ({int(prices['price%d' % max(int(p), 2)]):,}원)" if prices else f"{p}명"
                               for p in self.person_keys]
        self.cb_p.set("")
        notes = []
        if r["src"] != day:
            wd = "월화수목금토일"[dt.date.fromisoformat(r["src"]).weekday()]
            notes.append(f"{day}은 아직 시간표가 없어 {r['src']}({wd}) 시간표 사용 — 요일별로 다르면 시각이 어긋날 수 있음")
        notes.append(f"금액·인원: {r['price_src']} 빈자리에서 읽음" if prices else "금액을 못 읽음 — 금액(원) 칸에 직접 입력")
        self.lbl_src.configure(text="\n".join(notes))
        for n in notes:
            self.log(n)
        self.v_open.set(xf.default_open(z, day))
        self.status.configure(text="")

    # ---- 시작 ----
    def on_start(self):
        if self.busy:
            return
        i, sel, pi = self.cb_t.current(), self.lb.curselection(), self.cb_p.current()
        try:
            j = check_start(self.zizum_id(), self.theme_ids[i] if i >= 0 else "", self.v_day.get().strip(), self.look,
                            self.look["times"][sel[0]] if sel and self.look else "",
                            self.person_keys[pi] if pi >= 0 else "", self.v_amount.get(),
                            self.v_name.get(), self.v_mobile.get(), self.v_open.get())
        except ValueError as e:
            messagebox.showwarning("확인", str(e))
            return
        try:
            chrome_exe()
        except RuntimeError:
            messagebox.showwarning("확인", "Google Chrome을 찾을 수 없습니다. 크롬을 설치한 뒤 다시 시도하세요.")
            return
        if not messagebox.askyesno("시작 확인",
                                   f"지점: {self.cb_z.get()}\n테마: {self.cb_t.get()}\n날짜: {j['day']} {j['time']}\n"
                                   f"인원: {j['person']}명 ({j['amount']:,}원)\n"
                                   f"오픈 시각: {self.v_open.get().strip()}\n\n"
                                   f"- 세션 {xf.SESSIONS}개로 최대 {xf.SESSIONS * (len(xf.LIMITED_MS) + len(xf.FORCED_MS))}회 요청합니다.\n"
                                   "- 두 세션이 동시에 성공할 수 있으며 앱은 첫 번째만 엽니다. 결과를 꼭 확인하세요.\n"
                                   "- PC 잠자기 금지, 앱을 닫으면 대기가 취소됩니다.\n"
                                   f"- 크롬 {xf.SESSIONS}개가 차례로 뜹니다.\n"
                                   "- 결제는 프로그램이 하지 않습니다. 성공하면 그 크롬 창에서 10분 안에 입금하세요.\n\n시작할까요?"):
            return
        try:
            save_profile(self.v_save.get(), j["name"], j["mobile"])
        except OSError:
            self.log("예약자 정보 저장 실패")
        self.cancel = threading.Event()
        self.answers = queue.Queue()
        self.fire_at, self.offset, self.running, self.sending = j["fire_at"], 0.0, True, False
        cancel = self.cancel
        self.run_bg(lambda: self.job(j, cancel), self.show_result)
        self.btn_cancel.configure(state="normal")
        self._tick()

    def ask_code(self, k):   # 작업 스레드에서. 반환 "" = 새 이미지
        self.q.put(("ask", k))
        v = self.answers.get()
        if v is None:
            raise xf.Abort("대기를 취소했습니다")
        return v

    def job(self, j, cancel):
        zname = dict((n, name) for n, name, _ in xf.ZIZUMS)[j["zizum"]]
        xf.log(f"  대상: {zname} {self.theme_names.get(j['theme_num'], j['theme_num'])} / {j['day']} {j['time']} "
               f"(time_index {j['time_index']}) / {j['person']}명 {j['amount']:,}원")
        sessions = xf.open_sessions(j, self.ask_code, cancel)
        off = xf.wait_open(j["fire_at"], sessions, self.notify, cancel)
        return xf.fire(sessions, j["fire_at"], off, self.notify)

    # ---- 캡챠 칸 ----
    def enable_cap(self, k):
        e, b1, b2, v = self.cap[k - 1]
        v.set("")
        for w in (e, b1, b2):
            w.configure(state="normal")
        e.focus_set()
        self.status.configure(text=f"S{k} {COLOR_NAMES[k - 1]} 크롬 창의 숫자를 입력하세요")

    def disable_cap(self, k):
        for w in self.cap[k - 1][:3]:
            w.configure(state="disabled")

    def on_code(self, k):
        if str(self.cap[k - 1][0].cget("state")) != "normal":   # 비활성 칸에서도 Enter 바인딩은 실행된다
            return
        code = self.cap[k - 1][3].get().strip()
        if not re.fullmatch(r"\d{5}", code):
            self.status.configure(text="숫자 5자리만 입력하세요")
            return
        self.disable_cap(k)
        self.answers.put(code)

    def on_new_image(self, k):
        if str(self.cap[k - 1][0].cget("state")) != "normal":   # 비활성 칸에서도 Enter 바인딩은 실행된다
            return
        self.disable_cap(k)
        self.answers.put("")   # 실제 클릭은 작업 스레드 read_captcha

    # ---- 진행 ----
    def on_event(self, kind, v):
        if kind == "offset":
            self.offset = v
        elif kind == "sending":
            self.sending = True
            self.btn_cancel.configure(state="disabled")
            self.status.configure(text="발사 중: 취소할 수 없습니다")

    def _tick(self):
        if not self.running:
            return
        if not self.sending and self.fire_at and not any(str(c[0].cget("state")) == "normal" for c in self.cap):
            left_f = self.fire_at.timestamp() + 1 - (time.time() + self.offset)
            if left_f <= 2:   # 첫 발은 T-1.066초 — tick 주기(0.5초)를 감안해 미리 취소를 막는다
                self.btn_cancel.configure(state="disabled")
            left = max(0, int(left_f))
            self.status.configure(text="오픈까지 %d:%02d:%02d · 시계 보정 %+.2fs"
                                  % (left // 3600, left % 3600 // 60, left % 60, self.offset))
        self.root.after(500, self._tick)

    def on_cancel(self):
        if self.cancel:
            self.cancel.set()
        self.answers.put(None)
        self.btn_cancel.configure(state="disabled")
        self.status.configure(text="취소 중...")

    def show_result(self, text):
        self._append(text)
        messagebox.showinfo("결과", result_message(text))

    def on_close(self):
        if self.running:
            msg = ("발사/응답 대기 중입니다. 지금 닫으면 성공 링크를 열지 못할 수 있습니다. 닫을까요?" if self.sending
                   else "닫으면 대기가 취소됩니다. 닫을까요?")
            if not messagebox.askyesno("확인", msg):
                return
            if not self.sending:
                self.cancel.set()
                self.answers.put(None)
        self.root.destroy()


if __name__ == "__main__":
    r = tk.Tk()
    App(r)
    r.mainloop()
