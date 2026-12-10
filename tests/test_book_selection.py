import json
import unittest
from unittest.mock import patch
from book_selection import (
    build_context,
    captured_context,
    choose_context,
    normalize_context,
    parse_book_ids,
    parse_contexts,
    verify_chapter,
    web_id,
)


def context(book_id, chapter_uid):
    return dict(b=web_id(book_id), c=web_id(chapter_uid), ci=0, co=0,
                sm="", pr=0, ps="example", pc="example")


def catalog(*uids):
    return [{"chapterUid": uid, "title": f"第 {uid} 章"} for uid in uids]


class BookContextTest(unittest.TestCase):
    def test_known_reader_id(self):
        self.assertEqual(web_id("43208843"), "c9c321c07293508bc9c79df")
        self.assertEqual(web_id("2"), "c81322c012c81e728d9d180")

    def test_no_ids_preserve_legacy(self):
        self.assertEqual(choose_context("", "", {}), (None, None))

    def test_single_matching_capture(self):
        c = context("123", "2")
        self.assertEqual(choose_context("123", "", c), ("123", c))

    def test_multi_book_selects_whole_context(self):
        a, b = context("123", "2"), context("456", "119")
        with patch("book_selection.random.choice", return_value="456") as choice:
            self.assertEqual(choose_context("123,456，123", json.dumps({"456": b}), a), ("456", b))
            choice.assert_called_once_with(["123", "456"])

    def test_strict_mode_still_fails_closed(self):
        with self.assertRaises(ValueError):
            choose_context("123,456", "", context("123", "2"))

    def test_mismatched_context_rejected(self):
        with self.assertRaises(ValueError):
            choose_context("123", json.dumps({"123": context("456", "2")}), {})

    def test_chapter_must_match_catalog(self):
        c = context("123", "2")
        verify_chapter("123", c, [{"chapterUid": 2}])
        with self.assertRaises(ValueError):
            verify_chapter("123", c, [{"chapterUid": 119}])


class ParseHelperTest(unittest.TestCase):
    def test_ids_deduplicated(self):
        self.assertEqual(parse_book_ids(" 1, 2，1 ,, "), ["1", "2"])

    def test_empty_contexts(self):
        self.assertEqual(parse_contexts(""), {})
        self.assertEqual(parse_contexts("   "), {})

    def test_invalid_contexts_json(self):
        for text in ("[]", "{bad", '"text"'):
            with self.assertRaises(ValueError):
                parse_contexts(text)

    def test_captured_context_only_for_matching_book(self):
        c = context("123", "2")
        self.assertEqual(captured_context("123", c), c)
        self.assertIsNone(captured_context("456", c))
        self.assertIsNone(captured_context("123", None))

    def test_normalize_rejects_missing_fields(self):
        c = context("123", "2")
        c.pop("sm")
        with self.assertRaises(ValueError):
            normalize_context("123", c)


class BuildContextTest(unittest.TestCase):
    """只配置书籍 ID 时，用官方进度构造阅读上下文"""

    def test_uses_real_chapter_and_progress(self):
        chapters = catalog(11, 12, 13)
        progress = {"chapterUid": 12, "progress": 37, "chapterOffset": 250}
        c = build_context("43208843", progress, chapters)
        self.assertEqual(c["b"], web_id("43208843"))
        self.assertEqual(c["c"], web_id(12))
        self.assertEqual(c["ci"], 1)
        self.assertEqual(c["co"], 250)
        self.assertEqual(c["pr"], 37)
        self.assertEqual(c["ps"], web_id(11))
        self.assertEqual(c["pc"], web_id(12))
        self.assertEqual(c["sm"], "第 12 章")

    def test_first_chapter_has_no_previous(self):
        c = build_context("43208843", {"chapterUid": 11}, catalog(11, 12))
        self.assertEqual(c["ci"], 0)
        self.assertEqual(c["ps"], web_id(11))

    def test_missing_progress_starts_from_first_chapter(self):
        c = build_context("43208843", {}, catalog(11, 12))
        self.assertEqual(c["c"], web_id(11))
        self.assertEqual(c["pr"], 0)

    def test_unknown_chapter_falls_back_to_first(self):
        c = build_context("43208843", {"chapterUid": 999}, catalog(11, 12))
        self.assertEqual(c["c"], web_id(11))

    def test_progress_bounds_clamped(self):
        c = build_context("43208843", {"chapterUid": 11, "progress": 250, "chapterOffset": -5},
                          catalog(11))
        self.assertEqual(c["pr"], 100)
        self.assertEqual(c["co"], 0)

    def test_string_progress_accepted(self):
        c = build_context("43208843", {"chapterUid": "11", "progress": "42"}, catalog(11))
        self.assertEqual(c["pr"], 42)

    def test_chapter_id_alias(self):
        chapters = [{"chapterId": 21, "title": "别名章节"}]
        c = build_context("43208843", {"chapterId": 21}, chapters)
        self.assertEqual(c["c"], web_id(21))
        self.assertEqual(c["sm"], "别名章节")

    def test_empty_catalog_rejected(self):
        with self.assertRaises(ValueError):
            build_context("43208843", {}, [])

    def test_generated_context_passes_chapter_verification(self):
        chapters = catalog(11, 12)
        c = build_context("43208843", {"chapterUid": 12}, chapters)
        self.assertTrue(verify_chapter("43208843", c, chapters))


if __name__ == "__main__":
    unittest.main()
