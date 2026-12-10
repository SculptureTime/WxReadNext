import importlib
import os
import unittest
from unittest.mock import patch

import config

CURL = ("curl 'https://weread.qq.com/web/book/read' "
        "-H 'cookie: wr_skey=abc123; wr_vid=456' "
        "-d '{\"b\":\"ce032b305a9bc1ce0b0dd2a\",\"c\":\"7f632b502707f6ffaa6bf2e\"}'")


class ConfigValidationTest(unittest.TestCase):
    """验证配置预检查能指出缺失与冲突，而不是等到运行时才炸"""

    def setUp(self):
        self._saved = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._saved)
        importlib.reload(config)

    def load(self, **env):
        with patch.dict(os.environ, env, clear=True):
            module = importlib.reload(config)
            return module.validate_config()

    def test_missing_curl_reported(self):
        errors, _ = self.load()
        self.assertTrue(any("WXREAD_CURL_BASH" in item for item in errors))

    def test_valid_minimal_config_passes(self):
        errors, _ = self.load(WXREAD_CURL_BASH=CURL)
        self.assertEqual(errors, [])

    def test_book_id_requires_api_key(self):
        errors, _ = self.load(WXREAD_CURL_BASH=CURL, REPORT_BOOK_ID="123,456")
        self.assertTrue(any("WEREAD_API_KEY" in item for item in errors))

    def test_book_id_without_contexts_warns_about_auto_build(self):
        errors, warnings = self.load(
            WXREAD_CURL_BASH=CURL, REPORT_BOOK_ID="123", WEREAD_API_KEY="wrk-x")
        self.assertEqual(errors, [])
        self.assertTrue(any("自动构造" in item for item in warnings))

    def test_invalid_book_contexts_json_reported(self):
        errors, _ = self.load(
            WXREAD_CURL_BASH=CURL, REPORT_BOOK_ID="123",
            WEREAD_API_KEY="wrk-x", REPORT_BOOK_CONTEXTS="{bad")
        self.assertTrue(any("REPORT_BOOK_CONTEXTS" in item for item in errors))

    def test_invalid_book_id_reported(self):
        errors, _ = self.load(
            WXREAD_CURL_BASH=CURL, REPORT_BOOK_ID="has space",
            WEREAD_API_KEY="wrk-x")
        self.assertTrue(any("无效 ID" in item for item in errors))

    def test_pin_book_without_captured_body_reported(self):
        errors, _ = self.load(
            WXREAD_CURL_BASH="curl 'https://weread.qq.com/web/book/read' -H 'cookie: wr_skey=abc; wr_vid=456'",
            PIN_BOOK="1")
        self.assertTrue(any("PIN_BOOK" in item for item in errors))

    def test_read_num_out_of_range(self):
        errors, _ = self.load(WXREAD_CURL_BASH=CURL, READ_NUM="0")
        self.assertTrue(any("READ_NUM" in item for item in errors))

    def test_target_without_api_key_warns(self):
        errors, warnings = self.load(WXREAD_CURL_BASH=CURL, DAILY_TARGET_MINUTES="180")
        self.assertEqual(errors, [])
        self.assertTrue(any("WEREAD_API_KEY" in item for item in warnings))

    def test_partial_smtp_reported(self):
        errors, _ = self.load(WXREAD_CURL_BASH=CURL, SMTP_USER="a@example.com")
        self.assertTrue(any("SMTP" in item for item in errors))


if __name__ == "__main__":
    unittest.main()
