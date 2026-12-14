"""키이스케이프 예약 GUI. 실행: python app.py"""
import concurrent.futures
import datetime as dt
import json
import pathlib
import queue
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext

import reserve
import reserve_wait
import captcha
import api

PROFILE_FILE = pathlib.Path.home() / ".keyescape_gui.json"   # 선택 기능: 예약자 정보 저장
WAIT_LOG = pathlib.Path.home() / ".keyescape_wait.log"   # 예약 대기 로그(날짜·밀리초 시각, 이어 쓰기)
WD = "월화수목금토일"
TAG = ""   # 두 번째 창부터 로그 앞에 [창N]
NO_REC = "같은 요일 기록이 없습니다 — '직접 입력'에 시각(예: 18:40)을 넣고 적용을 누르세요"


def fetch_times(z, t, day):
    """시간표 조회. 성공하면 번호를 저장 파일에 누적한다(실패는 무시)."""
    r = api.proc(t="get_theme_time", date=day, zizumNum=z["num"], themeNum=t["theme_num"])
    if isinstance(r, dict) and r.get("status"):
        reserve_wait.save_slots(z["num"], t["theme_num"], day, r.get("data"))
    return r


def collect_slots(zs, today):
    """모든 지점·테마의 열린 날짜 시간표를 조회해 번호를 저장한다(요일 기록 쌓기). 저장한 (테마, 날짜) 수"""
    def one(z):
        n = 0
        try:
            r = api.proc(t="get_theme_info_list", zizum_num=z["num"])
        except Exception:
            return 0
        for t in (r.get("data") or []) if isinstance(r, dict) and r.get("status") else []:
            for i in range(max(int(t.get("doing") or 0), 1)):   # 아직 안 열린 날은 실패로 건너뛴다
                try:
                    if fetch_times(z, t, (today + dt.timedelta(days=i)).isoformat()).get("status"):
                        n += 1
                except Exception:
                    continue
        return n
    with concurrent.futures.ThreadPoolExecutor(4) as ex:   # 지점 4곳씩 동시에(저장은 save_slots 잠금으로 직렬화)
        return sum(ex.map(one, zs))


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
        root.title("키이스케이프 예약")
        self.q = queue.Queue()
        self.busy = self.reserving = False
        self.zizums, self.themes, self.dates, self.slots = [], [], [], []
        self.slot = None
        self.by_person = []
        self.wait_item = None   # {"T","open","doing","target"}
        self.waiting, self.cancel, self.wait_T, self.wait_off, self.wait_info = False, None, 0.0, 0.0, ""
        self.theme_name = ""
        self.sel_widgets, self.form_widgets = [], []

        top = ttk.Frame(root, padding=8)
        top.pack(fill="both", expand=True)
        top.columnconfigure(0, weight=1); top.columnconfigure(1, weight=1)
        top.rowconfigure(1, weight=1)

        sf = ttk.LabelFrame(top, text="예약 선택", padding=6)
        sf.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.cb_z = self._combo(sf, "지점", 0, self.on_zizum)
        self.cb_t = self._combo(sf, "테마", 1, self.on_theme)
        self.cb_d = self._combo(sf, "날짜", 2, self.on_date)
        ttk.Label(sf, text="시간").grid(row=3, column=0, sticky="nw")
        self.lb = tk.Listbox(sf, height=8, exportselection=False, width=30)
        self.lb.grid(row=3, column=1, sticky="ew")
        self.lb.bind("<<ListboxSelect>>", self.on_slot)
        # 같은 요일 기록이 없을 때 '오픈 대기' 시각을 직접 넣는다
        ttk.Label(sf, text="직접 입력").grid(row=4, column=0, sticky="w", pady=(4, 0))
        mf = ttk.Frame(sf)
        mf.grid(row=4, column=1, sticky="ew", pady=(4, 0))
        mf.columnconfigure(0, weight=1)
        self.v_manual = tk.StringVar()
        self.e_manual = ttk.Entry(mf, textvariable=self.v_manual)
        self.e_manual.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.e_manual.bind("<Return>", lambda _: self.on_manual())
        self.btn_manual = ttk.Button(mf, text="적용", command=self.on_manual)
        self.btn_manual.grid(row=0, column=1)
        ttk.Label(sf, text="가격 안내").grid(row=5, column=0, sticky="nw", pady=(6, 0))
        self.price_txt = tk.Text(sf, height=4, width=30, wrap="word", state="disabled")
        self.price_txt.grid(row=5, column=1, sticky="ew", pady=(6, 0))
        self.btn_refresh = ttk.Button(sf, text="새로고침", command=self.on_refresh)
        self.btn_refresh.grid(row=6, column=1, sticky="e", pady=(6, 0))
        sf.columnconfigure(1, weight=1)
        self.sel_widgets = [self.cb_z, self.cb_t, self.cb_d, self.lb, self.btn_refresh, self.e_manual, self.btn_manual]

        ff = ttk.LabelFrame(top, text="예약자 정보", padding=6)
        ff.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self.v_name, self.v_mobile = tk.StringVar(), tk.StringVar()
        self.v_person, self.v_price = tk.StringVar(value="2"), tk.StringVar()
        self.v_agree, self.v_save = tk.BooleanVar(), tk.BooleanVar()
        ttk.Label(ff, text="이름").grid(row=0, column=0, sticky="w")
        e1 = ttk.Entry(ff, textvariable=self.v_name); e1.grid(row=0, column=1, sticky="ew")
        ttk.Label(ff, text="예: 김또깡").grid(row=0, column=2, sticky="w")
        ttk.Label(ff, text="휴대폰").grid(row=1, column=0, sticky="w")
        e2 = ttk.Entry(ff, textvariable=self.v_mobile); e2.grid(row=1, column=1, sticky="ew")
        ttk.Label(ff, text="예: 010-1234-5678").grid(row=1, column=2, sticky="w")
        ttk.Label(ff, text="인원").grid(row=2, column=0, sticky="w")
        sp = ttk.Combobox(ff, textvariable=self.v_person, values=[str(i) for i in range(1, 11)],
                          state="readonly", width=5)
        sp.grid(row=2, column=1, sticky="w")
        sp.bind("<<ComboboxSelected>>", self.on_person)
        ttk.Label(ff, text="금액").grid(row=3, column=0, sticky="w")
        e3 = ttk.Entry(ff, textvariable=self.v_price, state="readonly"); e3.grid(row=3, column=1, sticky="ew")
        ttk.Label(ff, text="원").grid(row=3, column=2, sticky="w")
        ttk.Label(ff, text="결제").grid(row=4, column=0, sticky="w")
        ttk.Label(ff, text="무통장 입금(고정)").grid(row=4, column=1, sticky="w")
        c1 = ttk.Checkbutton(ff, text="이용약관·개인정보 수집에 동의", variable=self.v_agree)
        c1.grid(row=5, column=0, columnspan=3, sticky="w")
        c2 = ttk.Checkbutton(ff, text="이 PC에 예약자 정보 저장 (평문 파일)", variable=self.v_save)
        c2.grid(row=6, column=0, columnspan=3, sticky="w")
        self.btn = ttk.Button(ff, text="예약", command=self.on_reserve)
        self.btn.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        self.btn_wait = ttk.Button(ff, text="예약 대기", command=self.on_wait)
        self.btn_wait.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        # busy 중에도 직접 켜야 해서 form_widgets에 넣지 않는다
        self.btn_cancel = ttk.Button(ff, text="대기 취소", command=self.on_cancel_wait, state="disabled")
        self.btn_cancel.grid(row=8, column=2, sticky="ew", pady=(6, 0))
        ttk.Label(ff, text="대기는 앱이 켜져 있고 PC가 깨어 있을 때만 동작합니다").grid(
            row=9, column=0, columnspan=3, sticky="w")
        ff.columnconfigure(1, weight=1)
        self.e_price, self.cb_p = e3, sp
        self.form_widgets = [e1, e2, sp, e3, c1, c2, self.btn, self.btn_wait]

        self.status = ttk.Label(top, text="")
        self.status.grid(row=1, column=0, columnspan=2, sticky="w")
        self.log_txt = scrolledtext.ScrolledText(top, height=10, state="disabled")
        self.log_txt.grid(row=2, column=0, columnspan=2, sticky="nsew")
        top.rowconfigure(2, weight=1)

        # 선택 저장 기능(빼려면 이 블록, PROFILE_FILE, load/save_profile, c2, on_reserve의 save 호출을 지운다)
        p = load_profile()
        if p:
            self.v_name.set(p.get("name", "")); self.v_mobile.set(p.get("mobile", ""))
            self.v_save.set(True)

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        if sys.platform == "darwin" and tk.TkVersion < 8.6:
            self.log(f"경고: Tk {tk.TkVersion}은 오래되어 화면이 깨질 수 있습니다.")
        self.poll()
        self.run_bg(api.zizums, self.fill_zizums)

    def _combo(self, parent, label, row, cb):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w")
        c = ttk.Combobox(parent, state="readonly", width=30)
        c.grid(row=row, column=1, sticky="ew")
        c.bind("<<ComboboxSelected>>", cb)
        return c

    # ---- 스레드/큐 ----
    def log(self, m):
        self.q.put(("log", m))
        try:   # 파일 기록 실패로 앱이 죽지 않게 한다
            t = time.time()
            with open(WAIT_LOG, "a", encoding="utf-8") as f:
                f.write("%s.%03d %s%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)), int(t * 1000) % 1000, TAG, m))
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
                    elif it[0] == "call":
                        it[1]()
                    elif it[0] == "wait":
                        self.on_wait_event(it[1], it[2])
                    else:
                        _, cb, (kind, val) = it
                        self.set_busy(False)
                        if kind == "err":
                            self._append(val)
                            messagebox.showerror("오류", val)
                        else:
                            cb(val)
                except Exception as e:
                    self._append(f"화면 갱신 오류: {type(e).__name__}: {e}")
        finally:
            self.root.after(100, self.poll)

    def run_bg(self, fn, done):
        self.set_busy(True)

        def work():
            try:
                r = ("ok", fn())
            except Exception as e:
                r = ("err", f"{type(e).__name__}: {e}")
            self.q.put(("done", done, r))
        threading.Thread(target=work, daemon=True).start()

    def set_busy(self, b):
        self.busy = b
        for w in self.sel_widgets + self.form_widgets:
            try:
                ro = w in (self.cb_z, self.cb_t, self.cb_d, self.cb_p) or (w is self.e_price and self.by_person)
                w.configure(state="disabled" if b else ("readonly" if ro else "normal"))
            except tk.TclError:
                pass
        if not b:
            self.reserving = False
            self.waiting = False
            self.btn_cancel.configure(state="disabled")

    # ---- 조회 ----
    def set_price(self, text):
        self.price_txt.configure(state="normal")
        self.price_txt.delete("1.0", "end"); self.price_txt.insert("1.0", text)
        self.price_txt.configure(state="disabled")

    def on_refresh(self):
        """선택된 가장 아래 단계부터 다시 불러온다(시간표 > 날짜 > 테마 > 지점 목록)."""
        if self.cb_d.current() >= 0:
            self.on_date()
        elif self.cb_t.current() >= 0:
            self.on_theme()
        elif self.cb_z.current() >= 0:
            self.on_zizum()
        else:
            self.run_bg(api.zizums, self.fill_zizums)

    def fill_zizums(self, zs):
        self.zizums = zs
        self.cb_z["values"] = [z["name"] for z in zs]
        if not getattr(self, "_collected", False):   # 켤 때 한 번만
            self._collected = True
            threading.Thread(target=self._collect, args=(zs,), daemon=True).start()

    def _collect(self, zs):
        self.log("요일별 회차 기록 갱신 중… (모든 지점·테마, 30초~1분)")
        n = collect_slots(zs, dt.date.today())
        self.log(f"회차 기록 갱신 완료: {n}개 날짜 저장")
        self.q.put(("call", self._after_collect))

    def _after_collect(self):
        if self._wait_sel() and not self.busy and self.cb_d.current() >= 0:
            self.on_date()   # '오픈 대기'를 고른 채 기록이 없었다면 다시 보여준다

    def on_zizum(self, _=None):
        z = self.zizums[self.cb_z.current()]
        for c in (self.cb_t, self.cb_d):
            c.set(""); c["values"] = []
        self.lb.delete(0, "end"); self.slot = None; self.set_price("")
        self.run_bg(lambda: api.proc(t="get_theme_info_list", zizum_num=z["num"]), self.fill_themes)

    def fill_themes(self, r):
        self.themes = (r.get("data") or []) if r.get("status") else []
        if not self.themes:
            self.status.configure(text=str(r.get("msg") or "테마가 없습니다"))
        self.cb_t["values"] = [t["info_name"] for t in self.themes]

    def on_theme(self, _=None):
        t = self.themes[self.cb_t.current()]
        self.cb_d.set(""); self.cb_d["values"] = []
        self.lb.delete(0, "end"); self.slot = None; self.set_price("")
        self.run_bg(lambda: api.proc(t="get_theme_date", num=t["info_num"]), self.fill_dates)

    def fill_dates(self, r):
        t = self.themes[self.cb_t.current()]
        data, cal = r.get("data") or {}, r.get("calendarData") or {}
        self.theme_name = data.get("name") or t["info_name"]
        today = dt.date.fromisoformat(cal["today"])
        self.dates = [today + dt.timedelta(days=i) for i in range(max(int(t.get("doing") or 0), 1))]
        self.cb_d["values"] = [f"{d.isoformat()} ({WD[d.weekday()]})" for d in self.dates]
        memo = re.sub(r"<[^>]*>", " ", data.get("memo") or "")
        i = memo.find("금액")
        self.set_price(re.sub(r"\s+", " ", memo[i:]).strip() if i >= 0
                       else "가격 안내를 찾지 못했습니다. 사이트에서 확인하세요")
        self.wait_item = None
        hhmm = reserve_wait.open_time(self.zizums[self.cb_z.current()]["num"]); doing = int(t.get("doing") or 0)
        if hhmm and doing:
            T = reserve_wait.next_open(hhmm, time.time()); tgt = reserve_wait.target_date(T, doing)
            self.wait_item = {"T": T, "open": hhmm, "doing": doing, "target": tgt}
            self.dates = [d for d in self.dates if d != tgt]   # 아직 안 열린 목표일은 '오픈 대기'로만 보인다
            self.cb_d["values"] = [f"{d.isoformat()} ({WD[d.weekday()]})" for d in self.dates] + [
                f"{tgt.isoformat()} ({WD[tgt.weekday()]}) · {hhmm} 오픈 대기"]
        elif not hhmm:
            self.status.configure(text="오픈 시각을 알 수 없어 예약 대기 불가")

    def _wait_sel(self):
        return bool(self.wait_item) and self.cb_d.current() == len(self.dates)

    def on_date(self, _=None):
        z = self.zizums[self.cb_z.current()]; t = self.themes[self.cb_t.current()]
        self.lb.delete(0, "end"); self.slot = None
        if self._wait_sel():
            rec = reserve_wait.same_weekday(reserve_wait.load_slots(), z["num"], t["theme_num"], self.wait_item["target"])
            if not rec:
                self.slots = []; self.status.configure(text=NO_REC); return
            self.status.configure(text="같은 요일 기록에서 시각을 고르세요")
            self.fill_slots({"status": True, "data": [
                {"num": n, "hh": hm[:2], "mm": hm[3:], "enable": "Y", "rec": d} for hm, (d, n) in sorted(rec.items())]})
            return
        day = self.dates[self.cb_d.current()].isoformat()
        self.run_bg(lambda: fetch_times(z, t, day), self.fill_slots)

    def on_manual(self):
        """기록 없는 '오픈 대기'용: 번호 없이 시각만 고른다. 오픈 후 대상일 시간표에서 번호를 찾아 1회 보낸다."""
        if self.busy:
            return
        m = re.match(r"^\s*(\d{1,2}):?(\d{2})\s*$", self.v_manual.get())
        if not self._wait_sel():
            messagebox.showwarning("확인", "직접 입력은 날짜에서 '오픈 대기' 항목을 고른 뒤에 씁니다."); return
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            messagebox.showwarning("확인", "시각을 18:40 처럼 입력하세요."); return
        self.lb.selection_clear(0, "end")
        self.slot = {"num": "", "hh": m.group(1), "mm": m.group(2), "enable": "Y", "rec": None}
        self.by_person = []; self.v_price.set("")
        self.cb_p["values"] = [str(i) for i in range(1, 11)]; self.v_person.set("2")
        self.e_price.configure(state="normal")
        self.status.configure(text="%02d:%02d 직접 입력 — 금액은 가격 안내를 보고 직접 넣으세요" % (int(m.group(1)), int(m.group(2))))

    def fill_slots(self, r):
        if not r.get("status"):
            self.status.configure(text=str(r.get("msg") or "조회 실패"))
            return
        self.slots = r.get("data") or []
        wait = self._wait_sel()   # 대기 모드는 기준일 마감 여부가 의미 없다
        for i, s in enumerate(self.slots):
            ok = wait or s.get("enable") == "Y"
            self.lb.insert("end", "%02d:%02d %s" % (int(s["hh"]), int(s["mm"]), "" if ok else "(마감)"))
            if not ok:
                self.lb.itemconfig(i, fg="gray")

    def on_slot(self, _=None):
        sel = self.lb.curselection()
        if not sel:
            return
        s = self.slots[sel[0]]
        if s.get("enable") != "Y" and not self._wait_sel():
            self.lb.selection_clear(0, "end"); self.slot = None
            self.status.configure(text="선택 불가")
        else:
            self.slot = s; self.status.configure(text="")
            self.by_person = []; self.v_price.set("")
            self.cb_p["values"] = [str(i) for i in range(1, 11)]
            z = self.zizums[self.cb_z.current()]; t = self.themes[self.cb_t.current()]
            day = (s["rec"] if self._wait_sel() else self.dates[self.cb_d.current()]).isoformat()
            sl = {"theme_time_num": s["num"], "time": "%02d:%02d" % (int(s["hh"]), int(s["mm"]))}
            self.run_bg(lambda: api.prices(z, t, day, sl), self.fill_prices)

    def fill_prices(self, r):
        self.by_person = r.get("by_person") or []
        if r.get("doc"):
            self.set_price(r["doc"])
        if self.by_person:
            self.cb_p["values"] = [str(b["person"]) for b in self.by_person]
            self.v_person.set(str(self.by_person[0]["person"]))
            self.on_person()
            self.e_price.configure(state="readonly")
        else:
            self.cb_p["values"] = [str(i) for i in range(1, 11)]
            self.v_person.set("2")
            self.e_price.configure(state="normal")
            self.status.configure(text="금액을 자동으로 못 가져옴 — 직접 입력")

    def on_person(self, _=None):
        for b in self.by_person:
            if str(b["person"]) == self.v_person.get():
                self.v_price.set(str(b["price"]))

    # ---- 예약 ----
    def on_reserve(self):
        if self.busy:
            return
        try:
            sel = {"zizum_num": self.zizums[self.cb_z.current()]["num"],
                   "zizum_name": self.cb_z.get(),
                   "theme_num": self.themes[self.cb_t.current()]["theme_num"],
                   "theme_info_num": self.themes[self.cb_t.current()]["info_num"],
                   "theme_name": self.theme_name,
                   "rev_days": self.dates[self.cb_d.current()].isoformat(), "slot": self.slot,
                   "by_person": self.by_person}
        except IndexError:
            messagebox.showwarning("확인", "지점, 테마, 날짜를 선택하세요.")
            return
        try:
            req = reserve.make_request(sel, self.v_name.get(), self.v_mobile.get(),
                                       self.v_person.get(), self.v_price.get(), self.v_agree.get())
        except ValueError as e:
            messagebox.showwarning("확인", str(e))
            return
        try:
            captcha.chrome_exe()
        except RuntimeError:
            messagebox.showwarning("확인", "Google Chrome을 찾을 수 없습니다. 크롬을 설치한 뒤 다시 시도하세요.")
            return
        if not messagebox.askyesno("예약 확인", reserve.summary(req) + "\n\n이대로 예약할까요?"):
            return
        try:
            save_profile(self.v_save.get(), req["name"], self.v_mobile.get().strip())
        except OSError:
            self.log("예약자 정보 저장 실패")
        self.reserving = True
        self.run_bg(lambda: reserve.run_reservation(req, self.log), self.show_result)

    # ---- 예약 대기 ----
    def on_wait(self):
        if self.busy:
            return
        if not self._wait_sel() or not self.slot:
            messagebox.showwarning("확인", "날짜에서 '오픈 대기' 항목과 시각을 선택하세요.")
            return
        w = self.wait_item
        T = reserve_wait.next_open(w["open"], time.time())
        if reserve_wait.target_date(T, w["doing"]) != w["target"]:
            messagebox.showwarning("확인", "다음 오픈 날짜가 바뀌었습니다. 테마를 다시 고르세요.")
            return
        try:
            sel = {"zizum_num": self.zizums[self.cb_z.current()]["num"], "zizum_name": self.cb_z.get(),
                   "theme_num": self.themes[self.cb_t.current()]["theme_num"],
                   "theme_info_num": self.themes[self.cb_t.current()]["info_num"],
                   "theme_name": self.theme_name, "rev_days": w["target"].isoformat(),
                   "slot": {**self.slot, "enable": "Y"}, "by_person": self.by_person}
            req = reserve.make_request(sel, self.v_name.get(), self.v_mobile.get(),
                                       self.v_person.get(), self.v_price.get(), self.v_agree.get())
        except (IndexError, ValueError) as e:
            messagebox.showwarning("확인", str(e))
            return
        try:
            captcha.chrome_exe()
        except RuntimeError:
            messagebox.showwarning("확인", "Google Chrome을 찾을 수 없습니다. 크롬을 설치한 뒤 다시 시도하세요.")
            return
        dtm = dt.datetime.fromtimestamp(T, reserve_wait.KST)
        rd = self.slot["rec"]
        manual = rd is None   # 직접 입력: 번호를 모르니 겹쳐 보내기 없이 오픈 확인 후 1회
        how = ("\n번호: 기록 없음 — 오픈 직후 대상일 시간표에서 이 시각을 찾아 1회 전송(겹쳐 보내기 없음, 조금 느림)"
               "\n금액: 직접 입력값" if manual else
               f"\n번호: {rd.isoformat()}({WD[rd.weekday()]}) 기록, 번호 {req['theme_time_num']}"
               f"\n금액: {rd.isoformat()} 기준 조회값(실패 시 직접 입력값)"
               f"\n※ 오픈 1초 전부터 {reserve_wait.STAGGER_GAP}초 간격으로 같은 예약을 최대 {reserve_wait.STAGGER_MAX}번(정각 1건 포함) 겹쳐 보냅니다. "
               "드물게 중복 예약이 생길 수 있어 결과를 꼭 확인해야 합니다."
               "\n※ 대상일 번호가 기록과 다르면 거절되거나 다른 회차가 잡힐 수 있습니다. 결과를 예약 조회 페이지에서 꼭 확인하세요.")
        if not messagebox.askyesno("예약 대기 확인", reserve.summary(req)
                                   + f"\n\n오픈: {dtm:%Y-%m-%d %H:%M} (서버 시각 기준)" + how
                                   + "\n오픈 시 확인 없이 자동 전송됩니다. 오픈 약 2분 전부터 PC 앞에 있어야 합니다(캡차)."
                                   + "\nPC가 잠자기에 들어가거나 앱을 닫으면 대기가 사라집니다.\n\n대기를 걸까요?"):
            return
        try:
            save_profile(self.v_save.get(), req["name"], self.v_mobile.get().strip())
        except OSError:
            self.log("예약자 정보 저장 실패")
        self.cancel = threading.Event()
        self.waiting, self.wait_T, self.wait_off = True, T, 0.0
        self.wait_info = f"{req['zizum_name']}/{req['theme_name']} {req['rev_days']} {req['rev_time']}"
        cancel = self.cancel
        self.run_bg(lambda: reserve_wait.run_wait(req, T, self.log, cancel,
                                                  notify=lambda k, v: self.q.put(("wait", k, v)), stagger=not manual),
                    self.show_wait_result)
        self.btn_cancel.configure(state="normal")
        self._tick()

    def on_wait_event(self, kind, v):
        if kind == "T":
            self.wait_T = v
        elif kind == "offset":
            self.wait_off = v
        elif kind == "alert":
            self._alert()
        elif kind == "sending":
            self.reserving = True
            self.btn_cancel.configure(state="disabled")
            self.status.configure(text="전송 중 — 취소할 수 없습니다")

    def _tick(self):
        if not self.waiting:
            return
        if not self.reserving:
            left = max(0, int(self.wait_T - (time.time() + self.wait_off)))
            self.status.configure(text="대기: %s · 오픈까지 %d:%02d:%02d · 시계 보정 %+.2fs"
                                  % (self.wait_info, left // 3600, left % 3600 // 60, left % 60, self.wait_off))
        self.root.after(500, self._tick)

    def _alert(self):
        r = self.root
        r.deiconify(); r.lift(); r.attributes("-topmost", True)
        r.after(1500, lambda: r.attributes("-topmost", False))
        r.focus_force()
        for ms in (0, 400, 800):
            r.after(ms, r.bell)
        self.status.configure(text="곧 오픈 — 크롬에 캡차가 뜨면 직접 푸세요")

    def on_cancel_wait(self):
        if self.cancel:
            self.cancel.set()
        self.btn_cancel.configure(state="disabled")
        self.status.configure(text="취소 중...")

    def show_wait_result(self, res):
        kind, text = res
        self._append(text)
        if kind in ("sent", "send_error"):
            messagebox.showinfo("서버 응답", text + "\n\n※ 결과는 확인 문자나 예약 조회 페이지에서 꼭 확인하세요.")
        else:
            messagebox.showinfo("예약 대기 결과", text)

    def show_result(self, text):
        self._append(text)
        messagebox.showinfo("서버 응답", text + "\n\n※ 결과는 확인 문자나 예약 조회 페이지에서 꼭 확인하세요.")

    def on_close(self):
        if self.waiting and not self.reserving:
            if not messagebox.askyesno("확인", "예약 대기 중입니다. 닫으면 대기가 취소됩니다. 닫을까요?"):
                return
            self.cancel.set()
        elif self.reserving and not messagebox.askyesno(
                "확인", "예약이 진행 중입니다. 지금 닫으면 접수 여부를 알 수 없습니다. 닫을까요?"):
            return
        if self.reserving or self.waiting:
            try:
                captcha.free_port(captcha.PORT)
            except Exception:
                pass
        self.root.destroy()


if __name__ == "__main__":
    _inst, n = captcha.claim_instance()
    TAG = "[창%d] " % (n + 1) if n else ""
    r = tk.Tk()
    App(r)
    if n:
        r.title("키이스케이프 예약 (창 %d)" % (n + 1))
    r.mainloop()
