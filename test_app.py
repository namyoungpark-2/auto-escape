"""통합 진입점 테스트. 화면은 숨기고 네트워크 요청은 모두 막는다."""
import os
import tkinter as tk
import unittest
from unittest import mock

import app

KE, ZD, DM = (m for _, m in app.BRANDS)


class AppTest(unittest.TestCase):
    def setUp(self):
        self.r = r = tk.Tk()
        r.withdraw()
        mock.patch.object(KE.api, "zizums", return_value=[]).start()
        self.lt = mock.patch.object(ZD.zf, "list_themes", return_value=[]).start()
        for m in (KE, ZD, DM):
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
        self.assertEqual([w.nb.tab(i, "text") for i in range(4)], ["공통", "키이스케이프", "제로월드 다이브", "둠이스케이프"])
        self.assertIn("로그 보는 법", w.texts[0].get("1.0", "end"))
        self.assertIn("새로고침", w.texts[2].get("1.0", "end"))
        self.assertIs(app.show_help(self.r, 3), w)   # 두 번 눌러도 창은 하나, 고른 브랜드 탭으로
        self.assertEqual(w.nb.index("current"), 3)

    def test_modules_distinct(self):
        self.assertEqual([m.__name__ for m in (KE, ZD, DM)], ["keyescape.app", "zero-dive.app", "doom-escape.app"])
        self.assertEqual([m.PROFILE_FILE.name for m in (KE, ZD, DM)],
                         [".keyescape_gui.json", ".zerodive_gui.json", ".doomescape_gui.json"])
        self.assertEqual(len({KE.App, ZD.App, DM.App}), 3)

    def test_lazy_tabs(self):
        t = self.tabs
        self.assertIsNotNone(t[0].app)
        self.assertIsNone(t[1].app)
        self.assertIsNone(t[2].app)
        self.lt.assert_not_called()
        self.nb.select(t[2])
        self.r.update()
        self.assertIsNotNone(t[2].app)
        self.assertIsNone(t[1].app)

    def test_alert_selects_tab(self):
        self.nb.select(self.tabs[2])
        self.r.update()
        with mock.patch.object(self.r, "deiconify"), mock.patch.object(app.Tab, "bell"):
            self.tabs[0].app._alert()
            self.r.update()
        self.assertEqual(self.nb.select(), str(self.tabs[0]))

    def _running_doom(self, answer):
        self.nb.select(self.tabs[2])
        self.r.update()
        d = self.tabs[2].app
        d.running = True
        d.cancel = mock.Mock()
        ask = mock.patch.object(DM.messagebox, "askyesno", return_value=answer).start()
        destroy = mock.patch.object(self.r, "destroy").start()
        app.close_all(self.r, self.tabs)
        return d, ask, destroy

    def test_close_no_keeps_window(self):
        d, ask, destroy = self._running_doom(False)
        destroy.assert_not_called()
        d.cancel.set.assert_not_called()

    def test_close_yes_destroys(self):
        d, ask, destroy = self._running_doom(True)
        destroy.assert_called_once()
        d.cancel.set.assert_called_once()
        ask.assert_called_once()


if __name__ == "__main__":
    unittest.main()
