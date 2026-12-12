import os
import unittest
from datetime import datetime
from unittest.mock import patch
from email_notify import compose, compose_start, send_start


class EmailNotificationTest(unittest.TestCase):
    def compose(self, status, session, storage, mode="normal"):
        return compose(status, session, storage, mode, "example/wxread", "123", "main",
                       now=datetime(2026, 12, 9, 1, 30))

    def test_success(self):
        subject, body = self.compose("success", "renewed", "success")
        self.assertIn("任务成功", subject)
        self.assertIn("凭证保存步骤：成功", body)
        self.assertIn("https://github.com/example/wxread/actions/runs/123", body)
        self.assertNotIn("重新登录及恢复步骤", body)

    def test_readonly_key_update(self):
        subject, body = self.compose("success", "new_key", "success")
        self.assertIn("任务成功", subject)
        self.assertIn("Cookie：服务端返回新 wr_skey，已更新会话密钥；有效期是否延长未验证", body)
        self.assertNotIn("未单独验证续期状态", body)
        self.assertNotIn("重新登录及恢复步骤", body)

    def test_timing_and_statistics(self):
        subject, body = compose("success", "renewed", "success", "normal",
                                "example/wxread", "123", "main",
                                now=datetime(2026, 12, 9, 9, 30),
                                started="2026-12-09 07:00:00",
                                ended="2026-12-09 09:30:00",
                                stats=["指定统计书籍：示例", "最后阅读进度（官方）：42%"])
        self.assertIn("开始时间（北京时间）：2026-12-09 07:00:00", body)
        self.assertIn("结束时间（北京时间）：2026-12-09 09:30:00", body)
        self.assertIn("2小时30分钟0秒（非阅读时长）", body)
        self.assertIn("42%", body)
        self.assertIn("无法确认", body)

    def test_incomplete_report_does_not_fail_successful_task(self):
        subject, body = compose("success", "renewed", "success", "normal",
                                "example/wxread", "123", "main",
                                stats=["最后阅读进度：未知"],
                                report_status="partial", main_status="success",
                                keepalive_status="success")
        self.assertIn("任务成功", subject)
        self.assertIn("主任务状态：成功", body)
        self.assertIn("部分数据缺失，不影响主任务结果", body)
        self.assertNotIn("重新登录及恢复步骤", body)

    def test_failed_report_does_not_hide_failed_task(self):
        subject, body = compose("failure", "renewed", "success", "normal",
                                "example/wxread", "123", "main",
                                report_status="failure", main_status="failure")
        self.assertIn("任务失败", subject)
        self.assertIn("主任务状态：失败", body)
        self.assertIn("查询失败，不影响主任务结果", body)

    def test_actual_book_identifiers_are_distinct_from_report_book(self):
        subject, body = compose("success", "renewed", "success", "normal",
                                "example/wxread", "123", "main",
                                accepted_books=["web-book-a", "web-book-b"],
                                stats=["指定统计书籍：示例", "本次统计书籍 ID：123"])
        self.assertIn("web-book-a, web-book-b", body)
        self.assertIn("以下统计书籍不代表主程序处理的书籍", body)
        self.assertIn("本次统计书籍 ID：123", body)

    def test_summary_deduplicates_matching_book_and_qualifies_statistics(self):
        _, body = compose("success", "", "success", "normal",
                          "example/wxread", "123", "main",
                          main_status="success", accepted_books=["web-a"],
                          selected_book_id="23245351", reading_outcome="reached",
                          stats=["指定统计书籍：示例", "本次统计书籍 ID：23245351",
                                 "本次主程序选择的官方 bookId：23245351",
                                 "最后阅读进度（官方）：0%"])
        self.assertEqual(body.count("23245351"), 1)
        self.assertIn("主程序与统计查询一致", body)
        self.assertIn("未单独验证续期状态", body)
        self.assertIn("官方账号统计窗口增量达到目标", body)
        self.assertIn("最后阅读进度（官方）：0%", body)
        self.assertNotIn("平台已确认本次任务达标", body)

    def test_different_report_book_is_preserved(self):
        _, body = compose("success", "", "success", "normal",
                          "example/wxread", "123", "main",
                          selected_book_id="111", stats=["本次统计书籍 ID：222"])
        self.assertIn("本次官方 bookId：111（主程序选择）", body)
        self.assertIn("本次统计书籍 ID：222", body)
        self.assertNotIn("主程序与统计查询一致", body)
        self.assertIn("Cookie：未单独验证", body)

    def test_login_rejection(self):
        subject, body = self.compose("failure", "login_rejected", "success")
        self.assertIn("请检查项目凭证", subject)
        for part in ("https://weread.qq.com/", "Copy as cURL (bash)", "WXREAD_CURL_BASH",
                     "https://github.com/example/wxread/settings/secrets/actions",
                     "session_only", "当前调度配置"):
            self.assertIn(part, body)

    def test_read_rejection_does_not_require_rescan(self):
        subject, body = self.compose("failure", "read_rejected", "success")
        self.assertIn("阅读接口拒绝", subject)
        self.assertIn("无需立即重新扫码", body)
        self.assertNotIn("重新登录及恢复步骤", body)

    def test_storage_failure(self):
        subject, body = self.compose("failure", "renewed", "failure")
        self.assertIn("任务失败", subject)
        self.assertIn("Secrets: Read and write", body)
        self.assertNotIn("重新登录及恢复步骤", body)

    def test_uncertain_renewal(self):
        subject, body = self.compose("failure", "unconfirmed", "skipped", "session")
        self.assertIn("任务失败", subject)
        self.assertIn("不必立即重登", body)


class StartNoticeTest(unittest.TestCase):
    """开始通知：不含凭证，但要说清楚目标时长、预计结束与本次书籍"""

    def compose(self, **kwargs):
        base = dict(started=datetime(2026, 12, 9, 18, 5, 12),
                    estimate=datetime(2026, 12, 9, 20, 42),
                    target_seconds=2 * 3600 + 37 * 60,
                    rounds=314, book_name="示例书籍", book_id="123",
                    selection="official", repo="example/wxread",
                    run_id="456", ref="fix/cookie-session")
        base.update(kwargs)
        return compose_start(**base)

    def test_contains_goal_and_book(self):
        subject, body = self.compose(today_seconds=720)
        self.assertIn("任务已开始", subject)
        self.assertIn("开始时间（北京时间）：2026-12-09 18:05:12", body)
        self.assertIn("本次目标阅读时长：2小时37分钟", body)
        self.assertIn("预计结束时间：2026-12-09 20:42", body)
        self.assertIn("本次阅读书籍：示例书籍（官方 bookId：123）", body)
        self.assertIn("书籍选择方式：官方进度自动构造", body)
        self.assertIn("开始时今日已读（官方）：0小时12分钟", body)
        self.assertIn("actions/runs/456", body)

    def test_random_book_without_id(self):
        subject, body = self.compose(book_name="随机书籍/章节", book_id="", selection="random")
        self.assertIn("本次阅读书籍：随机书籍/章节", body)
        self.assertNotIn("bookId", body)
        self.assertIn("书籍选择方式：默认随机书籍", body)

    def test_fixed_rounds_without_target(self):
        subject, body = self.compose(target_seconds=0, book_name="", book_id="")
        self.assertNotIn("本次目标阅读时长", body)

    def test_send_start_skips_without_smtp(self):
        with patch.dict(os.environ, {"SMTP_USER": "", "SMTP_PASSWORD": "", "SMTP_TO": ""}):
            self.assertFalse(send_start(
                started=datetime(2026, 12, 9, 18, 0), estimate=datetime(2026, 12, 9, 19, 0),
                target_seconds=60, rounds=2, book_name="", book_id="", selection="random",
                repo="example/wxread", run_id="1", ref="main"))


if __name__ == "__main__":
    unittest.main()