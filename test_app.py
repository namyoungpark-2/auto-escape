"""통합 진입점 테스트. 화면은 숨기고 네트워크 요청은 모두 막는다."""
import datetime as dt
import os
import tkinter as tk
import unittest
from unittest import mock

import app

KE, ZD, DM, XD, NV = (m for _, m in app.BRANDS)


class AppTest(unittest.TestCase):
    def setUp(self):
        self.r = r = tk.Tk()
        r.withdraw()
        mock.patch.object(KE.api, "zizums", return_value=[]).start()
        self.lt = mock.patch.object(ZD.zf, "list_themes", return_value=[]).start()
        self.xg = mock.patch.object(XD.xf, "get", return_value="").start()
        for m in (KE, ZD, DM, XD, NV):
            mock.patch.object(m, "load_profile", return_value=None).start()
            mock.patch.object(m, "WAIT_LOG", os.devnull).start()   # 실제 로그 파일에 쓰지 않게
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(r.destroy)
        # 닫힌 창의 poll 타이머가 다음 테스트 이벤트 루프에서 깨어나 오류를 내지 않게 먼저 지운다
        self.addCleanup(lambda: [r.after_cancel(i) for i in r.tk.splitlist(r.tk.call("after", "info"))])
        self.nb, self.tabs = app.build(r)
        r.update()

    def test_help_window(self):
        btn = self.r.pack_slaves()[0].winfo_children()[0]
        self.assertEqual(btn.winfo_manager(), "pack")   # 버튼이 실제로 창에 배치돼 있어야 한다
        btn.invoke()   # 키이스케이프 탭을 보고 있으므로 키이스케이프 안내가 먼저 열린다
        self.assertEqual(self.r.help_win.nb.index("current"), 1)
        w = app.show_help(self.r)
        self.assertEqual([w.nb.tab(i, "text") for i in range(6)],
                         ["공통", "키이스케이프", "제로월드 다이브", "둠이스케이프", "비트포비아 던전", "네이버 예약"])
        self.assertIn("로그 보는 법", w.texts[0].get("1.0", "end"))
        self.assertIn("새로고침", w.texts[2].get("1.0", "end"))
        for s in ("결제 페이지가 뜨면 그 크롬 창에서 직접 가상계좌를 발급", "10분 안에", "예약자명으로 입금",
                  "입금하지 않으면 자동 취소", "결제는 프로그램이 하지 않", "새로고침", "창을 닫지", "예약 양식에 직접 입력"):
            self.assertIn(s, w.texts[4].get("1.0", "end"))
        for s in ("결제는 프로그램이 하지 않습니다", "발사 타이밍", "약 3초 동안 다시 심사받지 못합니다", "드라이런", "닫지 마세요"):
            self.assertIn(s, w.texts[5].get("1.0", "end"))
        self.assertIn(".naverbooking.log", w.texts[0].get("1.0", "end"))
        self.assertIs(app.show_help(self.r, 3), w)   # 두 번 눌러도 창은 하나, 고른 브랜드 탭으로
        self.assertEqual(w.nb.index("current"), 3)

    def test_modules_distinct(self):
        self.assertEqual([m.__name__ for m in (KE, ZD, DM, XD, NV)],
                         ["keyescape.app", "zero-dive.app", "doom-escape.app", "xdungeon.app", "naver-booking.app"])
        self.assertEqual([m.PROFILE_FILE.name for m in (KE, ZD, DM, XD, NV)],
                         [".keyescape_gui.json", ".zerodive_gui.json", ".doomescape_gui.json", ".xdungeon_gui.json",
                          ".naverbooking_gui.json"])
        self.assertEqual(len({KE.App, ZD.App, DM.App, XD.App, NV.App}), 5)

    def test_lazy_tabs(self):
        t = self.tabs
        self.assertIsNotNone(t[0].app)
        self.assertIsNone(t[1].app)
        self.assertIsNone(t[2].app)
        self.assertIsNone(t[3].app)
        self.lt.assert_not_called()
        self.xg.assert_not_called()
        self.nb.select(t[2])
        self.r.update()
        self.assertIsNotNone(t[2].app)
        self.assertIsNone(t[1].app)
        self.nb.select(t[3])
        self.r.update()
        self.assertIsNotNone(t[3].app)
        self.xg.assert_not_called()   # 던전 탭도 만들 때 네트워크 요청 없음(테마는 지점을 고른 뒤)

    def test_naver_tab(self):
        """네이버 탭: 만들 때 크롬·네트워크를 건드리지 않고, 잘못된 입력은 시작 전에 걸러진다."""
        self.assertIsNone(self.tabs[4].app)
        with mock.patch.object(NV.nf, "ensure_chrome") as chrome, mock.patch.object(NV.nf, "run") as run, \
                mock.patch.object(NV.messagebox, "showwarning") as warn, \
                mock.patch.object(NV.messagebox, "askyesno", return_value=False) as ask, \
                mock.patch.object(NV, "save_profile") as save:
            self.nb.select(self.tabs[4]); self.r.update(); d = self.tabs[4].app
            self.assertEqual((d.v_send.get(), d.v_gap.get(), d.cb_fb.get()), ("-400", "150", "안 함"))
            self.assertRegex(d.v_open.get(), r"^\d{4}-\d\d-\d\d 00:00:00$")   # 기본 오픈 시각 = 다음 자정
            d.on_start()   # 상품 주소가 비어 있음
            self.assertIn("상품 주소", warn.call_args.args[1])
            d.v_url.set("https://booking.naver.com/booking/12/bizes/1/items/2")
            d.v_day.set(str(dt.date.today() + dt.timedelta(days=7))); d.cb_tm.set("19:20 (0/1)"); d.v_send.set("-250")
            d.on_start()   # 확인 창에서 [아니오]
            self.assertIn("오픈 -250ms", ask.call_args.args[1])
            self.assertIn("실제 예약이 만들어집니다", ask.call_args.args[1])
            run.assert_not_called(); save.assert_not_called(); chrome.assert_not_called()
            self.assertFalse(d.running)

    def test_close_no_keeps_window_naver(self):
        d, ask, destroy = self._running(4, NV, False)
        destroy.assert_not_called()
        d.cancel.set.assert_not_called()

    def test_alert_selects_tab(self):
        self.nb.select(self.tabs[2])
        self.r.update()
        with mock.patch.object(self.r, "deiconify"), mock.patch.object(app.Tab, "bell"):
            self.tabs[0].app._alert()
            self.r.update()
        self.assertEqual(self.nb.select(), str(self.tabs[0]))

    def test_doom_open_autofill(self):
        self.nb.select(self.tabs[2]); self.r.update(); d = self.tabs[2].app
        day = str(dt.date.today() + dt.timedelta(days=30))
        d.v_day.set(day)
        self.assertEqual(d.v_open.get(), DM.zd.open_at_for(day, "1"))
        d.v_open.set("x"); d.cb_t.set(""); d.on_theme()   # 테마 변경은 덮지 않음
        self.assertEqual(d.v_open.get(), "x")
        d.cb_z.current(2); d.on_zizum()
        self.assertEqual(d.v_open.get(), DM.zd.open_at_for(day, "3"))

    def _running(self, i, mod, answer):
        self.nb.select(self.tabs[i])
        self.r.update()
        d = self.tabs[i].app
        d.running = True
        d.cancel = mock.Mock()
        ask = mock.patch.object(mod.messagebox, "askyesno", return_value=answer).start()
        destroy = mock.patch.object(self.r, "destroy").start()
        app.close_all(self.r, self.tabs)
        return d, ask, destroy

    def test_close_no_keeps_window(self):
        d, ask, destroy = self._running(2, DM, False)
        destroy.assert_not_called()
        d.cancel.set.assert_not_called()

    def test_close_no_keeps_window_xdungeon(self):
        d, ask, destroy = self._running(3, XD, False)
        destroy.assert_not_called()
        d.cancel.set.assert_not_called()

    def test_close_yes_destroys(self):
        d, ask, destroy = self._running(2, DM, True)
        destroy.assert_called_once()
        d.cancel.set.assert_called_once()
        ask.assert_called_once()


if __name__ == "__main__":
    unittest.main()
