import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

CURL = ("curl 'https://weread.qq.com/web/book/read' "
        "-H 'cookie: wr_skey=abc123; wr_vid=456' "
        "-d '{\"b\":\"ce032b305a9bc1ce0b0dd2a\",\"c\":\"7f632b502707f6ffaa6bf2e\"}'")


class FakeCookie:
    """模拟 requests 的 Set-Cookie 项"""

    def __init__(self, name, value, domain=".weread.qq.com", path="/", expires=None):
        self.name = name
        self.value = value
        self.domain = domain
        self.path = path
        self.expires = expires

    def is_expired(self):
        return False


class FakeResponse:
    """模拟 requests 响应，只保留主程序实际读取的属性"""

    def __init__(self, payload=None, status=200, cookies=None):
        self._payload = payload
        self.status_code = status
        self.ok = 200 <= status < 400
        self.cookies = list(cookies or ())

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class MainFlowTest(unittest.TestCase):
    """主程序集成测试：选书、上报、结果判定与失败阶段"""

    def setUp(self):
        self._saved = dict(os.environ)
        self.out_dir = tempfile.TemporaryDirectory()
        self.output = Path(self.out_dir.name) / "output.txt"
        self.output.touch()

    def tearDown(self):
        self.out_dir.cleanup()
        os.environ.clear()
        os.environ.update(self._saved)
        for name in ("config", "readdata", "reading_report", "main"):
            if name in sys.modules:
                importlib.reload(sys.modules[name])

    def load_main(self, **env):
        # 直接改写进程环境变量：main() 在测试中执行时仍需读到 GITHUB_OUTPUT
        os.environ.clear()
        os.environ.update({"WXREAD_CURL_BASH": CURL, "GITHUB_OUTPUT": str(self.output)})
        os.environ.update({key: str(value) for key, value in env.items()})
        for name in ("config", "readdata", "reading_report"):
            if name in sys.modules:
                importlib.reload(sys.modules[name])
        if "main" in sys.modules:
            importlib.reload(sys.modules["main"])
        else:
            importlib.import_module("main")
        return sys.modules["main"]

    def outputs(self):
        text = self.output.read_text(encoding="utf-8")
        result = {}
        for line in text.strip().splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                result[key] = value
        return result

    def test_fixed_rounds_completes(self):
        main = self.load_main(READ_NUM="2", DAILY_TARGET_MINUTES="0")
        with patch.object(main, "refresh_cookie", return_value=True), \
                patch.object(main.requests, "post", return_value=FakeResponse({"succ": 1, "synckey": "k"})), \
                patch.object(main.time, "sleep"):
            main.main()
        result = self.outputs()
        self.assertEqual(result.get("reading_outcome"), "fixed_rounds")
        self.assertEqual(result.get("done_rounds"), "2")
        self.assertEqual(result.get("book_selection"), "random")

    def test_target_reached_is_reported(self):
        main = self.load_main(READ_NUM="2", DAILY_TARGET_MINUTES="1", WEREAD_API_KEY="wrk-x")
        with patch.object(main, "refresh_cookie", return_value=True), \
                patch.object(main, "get_today_read_seconds", side_effect=[0, 60]), \
                patch.object(main.requests, "post", return_value=FakeResponse({"succ": 1, "synckey": "k"})), \
                patch.object(main.time, "sleep"):
            main.main()
        result = self.outputs()
        self.assertEqual(result.get("reading_outcome"), "reached")
        self.assertEqual(result.get("done_rounds"), "2")
        self.assertEqual(result.get("added_seconds"), "1 分钟")

    def test_today_total_does_not_reduce_task_target(self):
        # 今日已读 600 秒不再扣减本次目标：目标 1 分钟仍然要读满 2 次
        main = self.load_main(READ_NUM="2", DAILY_TARGET_MINUTES="1", WEREAD_API_KEY="wrk-x")
        with patch.object(main, "get_today_read_seconds", side_effect=[600, 660]), \
                patch.object(main.requests, "post", return_value=FakeResponse({"succ": 1, "synckey": "k"})) as post, \
                patch.object(main.time, "sleep"):
            main.main()
        result = self.outputs()
        self.assertEqual(result.get("reading_outcome"), "reached")
        self.assertEqual(result.get("done_rounds"), "2")
        self.assertEqual(result.get("added_seconds"), "1 分钟")
        self.assertEqual(post.call_count, 2)

    def test_login_rejected_records_stage(self):
        main = self.load_main(READ_NUM="1")
        with patch.object(main, "refresh_cookie", return_value=True), \
                patch.object(main.requests, "post", return_value=FakeResponse({}, status=401)), \
                patch.object(main.requests, "get", return_value=FakeResponse({"errCode": -2012})), \
                patch.object(main.time, "sleep"):
            with self.assertRaises(RuntimeError):
                main.main()
        result = self.outputs()
        self.assertEqual(result.get("failure_stage"), "阅读接口登录校验")
        self.assertEqual(result.get("session_status"), "login_rejected")

    def test_read_rejected_recovers_with_probe_key(self):
        # 读接口明确报错后，先用只读接口下发的新 wr_skey 重试，不调续期
        main = self.load_main(READ_NUM="1")
        read_responses = [FakeResponse({"errCode": -2012}, status=401),
                          FakeResponse({"succ": 1, "synckey": "k"})]
        renew_calls = []

        def fake_post(url, **kwargs):
            if url == main.READ_URL:
                return read_responses.pop(0)
            renew_calls.append(url)
            return FakeResponse({})

        probe = FakeResponse({"books": [{"bookId": "123"}]},
                             cookies=[FakeCookie("wr_skey", "probe-key")])
        with patch.object(main.requests, "post", side_effect=fake_post), \
                patch.object(main.requests, "get", return_value=probe) as get, \
                patch.object(main.COOKIE_STATE, "invalidate") as invalidate, \
                patch.object(main.time, "sleep"):
            main.main()
        self.assertEqual(renew_calls, [])
        self.assertEqual(get.call_count, 1)
        invalidate.assert_not_called()
        self.assertEqual(self.outputs().get("done_rounds"), "1")
        self.assertEqual(main.cookies.get("wr_skey"), "probe-key")

    def test_read_error_falls_back_to_renewal(self):
        # 只读接口返回旧值或没有新密钥时，都要改走续期接口拿新值再继续
        for probe_cookies in ([FakeCookie("wr_skey", "abc123")], []):
            with self.subTest(probe_cookies=probe_cookies):
                main = self.load_main(READ_NUM="1")
                read_responses = [FakeResponse({"errCode": -5000}),
                                  FakeResponse({"succ": 1, "synckey": "k"})]

                def fake_post(url, **kwargs):
                    if url == main.READ_URL:
                        return read_responses.pop(0)
                    return FakeResponse({}, cookies=[FakeCookie("wr_skey", "renewed-key")])

                probe = FakeResponse({"books": [{"bookId": "1"}]}, cookies=probe_cookies)
                with patch.object(main.requests, "post", side_effect=fake_post), \
                        patch.object(main.requests, "get", return_value=probe), \
                        patch.object(main.time, "sleep"):
                    main.main()
                self.assertEqual(self.outputs().get("done_rounds"), "1")
                self.assertEqual(main.cookies.get("wr_skey"), "renewed-key")

    def test_probe_unexpected_response_is_unknown(self):
        main = self.load_main()
        with patch.object(main.requests, "get", return_value=FakeResponse({"unexpected": 1})):
            self.assertEqual(main.probe_readonly_session()[0], "unknown")
        with patch.object(main.requests, "get", return_value=FakeResponse({"books": []})):
            self.assertEqual(main.probe_readonly_session()[0], "unknown")

    def test_non_json_response_records_stage(self):
        main = self.load_main(READ_NUM="1")
        with patch.object(main, "refresh_cookie", return_value=True), \
                patch.object(main.requests, "post", return_value=FakeResponse(ValueError("bad"))), \
                patch.object(main.time, "sleep"):
            with self.assertRaises(RuntimeError):
                main.main()
        result = self.outputs()
        self.assertEqual(result.get("failure_stage"), "阅读上报")
        self.assertIn("非 JSON", result.get("error_summary", ""))

    def test_unknown_book_failure_is_recorded(self):
        main = self.load_main(READ_NUM="1", REPORT_BOOK_ID="123")
        with patch.object(main, "refresh_cookie", return_value=True), \
                patch.object(main.time, "sleep"):
            with self.assertRaises(RuntimeError):
                main.main()
        self.assertEqual(self.outputs().get("failure_stage"), "书籍选择")

    def test_selected_book_uses_official_progress(self):
        main = self.load_main(READ_NUM="1", REPORT_BOOK_ID="123", WEREAD_API_KEY="wrk-x")
        official = {
            "/book/getprogress": {"book": {"chapterUid": 12, "progress": 37}},
            "/book/chapterinfo": {"chapters": [{"chapterUid": 11, "title": "一"},
                                               {"chapterUid": 12, "title": "二"}]},
        }
        posted = []

        def fake_query(key, api, **params):
            if api not in official:
                raise ValueError(api)
            return official[api]

        def fake_post(url, **kwargs):
            posted.append(kwargs)
            return FakeResponse({"succ": 1, "synckey": "k"})

        with patch.object(main, "refresh_cookie", return_value=True), \
                patch.object(main, "query_official", side_effect=fake_query), \
                patch.object(main.requests, "post", side_effect=fake_post), \
                patch.object(main.time, "sleep"):
            main.main()
        result = self.outputs()
        self.assertEqual(result.get("selected_book_id"), "123")
        self.assertEqual(result.get("book_selection"), "official")
        self.assertEqual(len(posted), 1)

    def test_start_notice_sent_once(self):
        main = self.load_main(READ_NUM="1")
        sent = []
        with patch.object(main, "refresh_cookie", return_value=True), \
                patch.object(main, "send_start", side_effect=lambda **kwargs: sent.append(kwargs)), \
                patch.object(main.requests, "post", return_value=FakeResponse({"succ": 1, "synckey": "k"})), \
                patch.object(main.time, "sleep"):
            main.main()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["rounds"], 1)
        self.assertEqual(sent[0]["selection"], "random")
        self.assertEqual(sent[0]["book_name"], "随机书籍/章节")

    def test_start_notice_failure_does_not_break_reading(self):
        main = self.load_main(READ_NUM="1")
        with patch.object(main, "refresh_cookie", return_value=True), \
                patch.object(main, "send_start", side_effect=OSError("smtp down")), \
                patch.object(main.requests, "post", return_value=FakeResponse({"succ": 1, "synckey": "k"})), \
                patch.object(main.time, "sleep"):
            main.main()
        self.assertEqual(self.outputs().get("done_rounds"), "1")

    def test_renewal_deadline_does_not_drift(self):
        main = self.load_main()
        self.assertEqual(main.advance_deadline(2700, 2724, 2700), 5400)
        self.assertEqual(main.advance_deadline(2700, 8101, 2700), 10800)
        self.assertEqual(main.advance_deadline(2700, 1000, 2700), 2700)

    def test_fixed_session_observation_ignores_reading_total(self):
        main = self.load_main(DAILY_TARGET_MINUTES="120")
        clock = [0]
        def sleep(seconds):
            clock[0] += seconds
        with patch.object(main.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(main.time, "sleep", side_effect=sleep), \
                patch.object(main, "probe_readonly_session", return_value=("accepted", "ok", None)) as probe, \
                patch.object(main, "refresh_cookie", return_value=True) as refresh, \
                patch.object(main, "read_once") as read, \
                patch.object(main, "get_today_read_seconds") as total:
            main.observe_session_for(120)
        self.assertEqual(clock[0], 7200)
        self.assertEqual(probe.call_count, 13)
        self.assertEqual(refresh.call_count, 2)
        read.assert_not_called()
        total.assert_not_called()

    def test_fixed_session_observation_stops_on_rejection(self):
        main = self.load_main()
        with patch.object(main, "probe_readonly_session", return_value=("rejected", "401", None)), \
                patch.object(main, "refresh_cookie") as refresh, \
                patch.object(main, "read_once") as read:
            with self.assertRaises(RuntimeError):
                main.observe_session_for(120)
        refresh.assert_not_called()
        read.assert_not_called()

    def test_session_check_requires_credentials(self):
        main = self.load_main(WXREAD_CURL_BASH="")
        with self.assertRaises(SystemExit):
            main.check_session()


if __name__ == "__main__":
    unittest.main()
