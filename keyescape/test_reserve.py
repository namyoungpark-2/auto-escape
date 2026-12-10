import email.parser, email.policy, unittest
from unittest import mock
import requests
import reserve
import api

SLOT = {"num": 7, "hh": "10", "mm": "30", "enable": "Y"}
SEL = {"zizum_num": 16, "zizum_name": "테스트점", "theme_num": 56, "theme_info_num": 3,
       "theme_name": "테마", "rev_days": "2026-12-08", "slot": SLOT}


def mk(**kw):
    a = dict(name="홍길동", mobile="010-0000-0000", person="2", price="62,000", agreed=True)
    a.update(kw)
    return reserve.make_request(SEL, **a)


def parts(prep):
    ct = prep.headers["Content-Type"].encode()
    msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(
        b"Content-Type: " + ct + b"\r\n\r\n" + prep.body)
    return [(p.get_param("name", header="content-disposition"),
             p.get_payload(decode=True).decode("utf-8"), p.get_filename()) for p in msg.iter_parts()]


class T(unittest.TestCase):
    def test_build_fields(self):
        p = reserve.build_ins_rev(mk(), "TOKEN")
        self.assertEqual((p.method, p.url), ("POST", reserve.API))
        self.assertTrue(p.headers["Content-Type"].startswith("multipart/form-data; boundary="))
        got = parts(p)
        exp = [("device", "pc"), ("t", "ins_rev"), ("theme_info_num", "3"), ("zizum_num", "16"),
               ("theme_num", "56"), ("rev_days", "2026-12-08"), ("theme_time_num", "7"),
               ("rev_price", "62000"), ("person", "2"), ("name", "홍길동"), ("mobile1", "010"),
               ("mobile2", "0000"), ("mobile3", "0000"), ("g-recaptcha-response", "TOKEN"),
               ("payment", "D"), ("agree_all", "on"), ("agree_1", "on"), ("agree_2", "on"),
               ("agree_3", "on")]
        self.assertEqual(len(exp), 19)
        self.assertEqual([(a, b) for a, b, _ in got], exp)
        self.assertTrue(all(f is None for _, _, f in got))

    def test_headers(self):
        h = reserve.build_ins_rev(mk(), "TOKEN").headers
        self.assertIn("reservation2.php", h["Referer"])
        self.assertEqual(h["X-Requested-With"], "XMLHttpRequest")
        self.assertEqual(h["Origin"], "https://www.keyescape.com")
        self.assertIn("Accept", h)
        self.assertEqual(h["User-Agent"], reserve.UA)
        self.assertNotIn("Cookie", h)

    def run_flow(self, check, tok="TOKEN", send=None):
        order = []
        tb = mock.Mock()
        tb.token.return_value = tok
        send = send or mock.Mock(side_effect=lambda p: order.append("send") or "ok")
        close = mock.Mock(side_effect=lambda t: order.append("close"))
        open_tb = mock.Mock(return_value=tb)
        r = reserve.run_reservation(mk(), lambda m: None, check=lambda q: check,
                                    open_tb=open_tb, send=send, close=close)
        return r, open_tb, send, close, order

    def test_slot_closed(self):
        for c in ({"enable": "N"}, None):
            _, o, s, _, _ = self.run_flow(c)
            o.assert_not_called(); s.assert_not_called()

    def test_token_timeout(self):
        _, _, s, c, _ = self.run_flow(SLOT, tok=None)
        s.assert_not_called(); self.assertEqual(c.call_count, 1)

    def test_send_once_then_close(self):
        _, _, s, c, order = self.run_flow(SLOT)
        self.assertEqual(s.call_count, 1)
        self.assertIn(b"TOKEN", s.call_args[0][0].body)
        self.assertEqual(order, ["send", "close"])

    def test_send_error_no_retry(self):
        s = mock.Mock(side_effect=requests.Timeout())
        r, _, s, c, _ = self.run_flow(SLOT, send=s)
        self.assertEqual(s.call_count, 1)
        self.assertIn("알 수 없습니다", r)
        self.assertEqual(c.call_count, 1)

    def test_close_error_keeps_response(self):
        tb = mock.Mock(); tb.token.return_value = "TOKEN"
        r = reserve.run_reservation(mk(), lambda m: None, check=lambda q: SLOT,
                                    open_tb=lambda l: tb, send=lambda p: "ok",
                                    close=mock.Mock(side_effect=RuntimeError("x")))
        self.assertEqual(r, "ok")
        with mock.patch("reserve.free_port", side_effect=RuntimeError("x")):
            reserve.close_chrome(None)

    def test_validation(self):
        for kw in (dict(name=" "), dict(mobile="12345"), dict(person="0"), dict(price="abc"),
                   dict(agreed=False)):
            with self.assertRaises(ValueError, msg=str(kw)):
                mk(**kw)
        for slot in (None, {**SLOT, "enable": "N"}):
            with self.assertRaises(ValueError):
                reserve.make_request({**SEL, "slot": slot}, "홍길동", "010-0000-0000", "2", "1000", True)
        bp = {**SEL, "by_person": [{"person": 2, "price": 62000, "deposit": 20000}]}
        with self.assertRaises(ValueError):
            reserve.make_request(bp, "홍길동", "010-0000-0000", "3", "", True)
        r = reserve.make_request(bp, "홍길동", "010-0000-0000", "2", "", True)
        self.assertEqual((r["rev_price"], r["use_price"], r["deposit"]), ("20000", "62000", "20000"))
        r = mk(mobile="01012345678")
        self.assertEqual((r["mobile1"], r["mobile2"], r["mobile3"]), ("010", "1234", "5678"))

    def test_summary_matches_sent(self):
        req = mk()
        s = reserve.summary(req)
        for v in ("홍길동", "010-0000-0000", "2026-12-08 10:30", "2명", "62,000원"):
            self.assertIn(v, s)
        bp = {**SEL, "by_person": [{"person": 2, "price": 62000, "deposit": 20000}]}
        s2 = reserve.summary(reserve.make_request(bp, "홍길동", "010-0000-0000", "2", "", True))
        self.assertIn("62,000원", s2); self.assertIn("20,000원", s2)
        sent = {a: b for a, b, _ in parts(reserve.build_ins_rev(req, "TOKEN"))}
        self.assertEqual(sent["name"], "홍길동")
        self.assertEqual(sent["rev_price"], "62000")
        self.assertEqual(sent["person"], "2")

    def test_prices_parse(self):
        html = ("<option value='2' data-rev_price='20000' data-price='62000'>2</option>"
                "<option value='3' data-rev_price='30000' data-price='87000'>3</option>"
                '<pre class="doc"><b>안내</b></pre>')
        z, t = {"num": 16}, {"theme_num": 56, "info_num": 3, "info_name": "테마"}
        with mock.patch("api.post", return_value=html):
            r = api.prices(z, t, "2026-12-08", {"theme_time_num": 7, "time": "10:30"})
        self.assertEqual(r["by_person"], [{"person": 2, "price": 62000, "deposit": 20000},
                                          {"person": 3, "price": 87000, "deposit": 30000}])
        self.assertEqual(r["doc"], "안내")

    def test_zizums_parse_failure(self):
        with mock.patch("api.post", return_value=""):
            with self.assertRaises(RuntimeError):
                api.zizums()


if __name__ == "__main__":
    unittest.main()
