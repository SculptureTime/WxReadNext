import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from reading_report import book_lines, report, select_book_id, today_seconds_line
from readdata import CHINA_TZ


def reader(data):
    """构造一个按 api 名称返回固定内容的 query 替身"""
    def mock_query(key, api, **params):
        if api not in data:
            raise ValueError(f"unexpected api {api}")
        value = data[api]
        if isinstance(value, Exception):
            raise value
        return value
    return mock_query


BASE = {
    "/book/info": {"title": "示例书籍"},
    "/book/getprogress": {"book": {"progress": 42, "chapterUid": 1, "recordReadingTime": 3600}},
    "/book/chapterinfo": {"chapters": [{"chapterUid": 1, "title": "第一章"}]},
}


class BookSelectionTest(unittest.TestCase):
    def test_blank(self):
        self.assertEqual(select_book_id(" , ， "), "")

    def test_single(self):
        self.assertEqual(select_book_id(" 00123 "), "00123")

    def test_first_configured_is_deterministic(self):
        # 同一封邮件的统计必须固定同一本书，不能每次随机
        self.assertEqual(select_book_id("123, 456，123,,789"), "123")
        self.assertEqual(select_book_id("789,456,123"), "789")


class ReportTest(unittest.TestCase):
    def test_today_seconds_uses_shared_parser(self):
        now = datetime.now(CHINA_TZ)
        stamp = int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        with patch("reading_report.query", side_effect=reader({"/readdata/detail": {"readTimes": {str(stamp): 1800}}})):
            line = today_seconds_line("key")
        self.assertIn("0小时30分钟0秒", line)

    def test_today_seconds_failure_is_not_zero(self):
        with patch("reading_report.query", side_effect=reader({"/readdata/detail": ValueError("boom")})):
            line = today_seconds_line("key")
        self.assertIn("查询失败", line)
        self.assertNotIn("0小时0分钟0秒", line)

    def test_selected_book_wins(self):
        with patch("reading_report.query", side_effect=reader({**BASE, "/readdata/detail": {"readTimes": {}}})):
            lines = report("key", "456", "123,456", "456")
        self.assertIn("指定统计书籍：示例书籍", lines)
        self.assertIn("本次统计书籍 ID：456", lines)
        self.assertIn("最后阅读进度（官方）：42%", lines)
        self.assertIn("最后章节：第一章", lines)
        self.assertIn("本次主程序选择的官方 bookId：456", lines)

    def test_configured_first_book_when_selection_missing(self):
        with patch("reading_report.query", side_effect=reader({**BASE, "/readdata/detail": {"readTimes": {}}})):
            lines = report("key", "", "123,456")
        self.assertIn("配置中的第一本书（主程序未给出选择）：示例书籍", lines)
        self.assertIn("本次统计书籍 ID：123", lines)

    def test_progress_field_alias(self):
        data = {**BASE, "/book/getprogress": {"book": {"readingProgress": "55"}}}
        with patch("reading_report.query", side_effect=reader({**data, "/readdata/detail": {"readTimes": {}}})):
            lines = report("key", "123")
        self.assertIn("最后阅读进度（官方）：55%", lines)

    def test_progress_missing_field_is_reported(self):
        data = {**BASE, "/book/getprogress": {"book": {"chapterUid": 1}}}
        with patch("reading_report.query", side_effect=reader({**data, "/readdata/detail": {"readTimes": {}}})):
            lines = report("key", "123")
        self.assertIn("最后阅读进度：接口未返回可解析的进度字段", lines)

    def test_progress_query_failure_is_distinct(self):
        data = {**BASE, "/book/getprogress": OSError("boom")}
        with patch("reading_report.query", side_effect=reader({**data, "/readdata/detail": {"readTimes": {}}})):
            lines = report("key", "123")
        self.assertIn("最后阅读进度：查询失败", lines)

    def test_distinct_time_fields_and_blank_chapter_title(self):
        data = {
            **BASE,
            "/book/getprogress": {"book": {"progress": 0, "chapterUid": 1,
                "readingTime": 11748, "recordReadingTime": 0, "summary": "位置摘要示例"}},
            "/book/chapterinfo": {"chapters": [{"chapterUid": 1, "chapterIdx": 1, "title": ""},
                                             {"chapterUid": 2, "chapterIdx": 2, "title": ""}]},
        }
        with patch("reading_report.query", side_effect=reader(data)):
            lines = book_lines("key", "123", "指定统计书籍")
        self.assertIn("最后阅读进度（官方）：0%", lines)
        self.assertIn("该书接口阅读时长（官方）：3小时15分钟48秒", lines)
        self.assertIn("该书 recordReadingTime（官方）：0小时0分钟0秒", lines)
        self.assertIn("最后章节序号：1 / 2（目录条目数）", lines)
        self.assertIn("最后章节：接口未返回章节标题", lines)
        self.assertIn("阅读位置摘要：位置摘要示例", lines)

    def test_no_key_reports_skipped_without_guessing(self):
        lines = report("")
        self.assertTrue(all("未配置 WEREAD_API_KEY" in line for line in lines))

    def test_book_lines_returns_id_even_if_info_fails(self):
        with patch("reading_report.query", side_effect=reader({"/book/info": ValueError("boom")})):
            lines = book_lines("key", "123", "指定统计书籍")
        self.assertIn("指定统计书籍：书名查询失败", lines)
        self.assertIn("本次统计书籍 ID：123", lines)


if __name__ == "__main__":
    unittest.main()
