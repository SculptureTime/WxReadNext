import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from requests.cookies import RequestsCookieJar
from cookie_state import CookieState


def renewal(value="new-key-not-truncated", status=200, domain="weread.qq.com", expires=None):
    jar = RequestsCookieJar()
    jar.set("wr_skey", value, domain=domain, path="/", expires=expires)
    jar.set("wr_vid", "123", domain=domain, path="/")
    return SimpleNamespace(status_code=status, cookies=jar)


class CookieStateTest(unittest.TestCase):
    def test_persistence_and_full_key(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / ".wxread-session.json"
            initial = {"wr_skey": "old"}
            state = CookieState(path, initial)
            self.assertTrue(state.accept_renewal(renewal()))
            next_cookies = {"wr_skey": "old"}
            CookieState(path, next_cookies).load()
            self.assertEqual(next_cookies, {"wr_skey": "new-key-not-truncated", "wr_vid": "123"})
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_new_manual_login_wins(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / ".wxread-session.json"
            CookieState(path, {"wr_skey": "old"}).accept_renewal(renewal())
            fresh = {"wr_skey": "manual"}
            CookieState(path, fresh).load()
            self.assertEqual(fresh["wr_skey"], "manual")

    def test_reject_invalid_response(self):
        cookies = {"wr_skey": "old"}
        state = CookieState(None, cookies)
        for response in (renewal(status=401), renewal(status=302), renewal(domain="example.org"),
                         renewal(expires=int(time.time()) - 1), renewal(value="")):
            self.assertFalse(state.accept_renewal(response))
            self.assertEqual(cookies, {"wr_skey": "old"})

    def test_expired_state_and_invalidation(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / ".wxread-session.json"
            state = CookieState(path, {"wr_skey": "old"})
            state.accept_renewal(renewal(expires=int(time.time()) + 60))
            saved = json.loads(path.read_text())
            saved["expiries"]["wr_skey"] = 1
            path.write_text(json.dumps(saved))
            fresh = {"wr_skey": "old"}
            CookieState(path, fresh).load()
            self.assertEqual(fresh["wr_skey"], "old")
            state.invalidate()
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
