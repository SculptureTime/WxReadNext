"""Read-only official WeRead statistics for private email reports."""
import json
import os
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen

from readdata import ReadDataError, format_duration, parse_today_seconds

TZ = timezone(timedelta(hours=8))
URL = "https://i.weread.qq.com/api/agent/gateway"
# 同一本书在不同接口里可能出现的字段名，按优先级依次尝试
PROGRESS_FIELDS = ("progress", "readingProgress", "percent", "readProgress")
TIME_FIELDS = ("readingTime", "totalReadTime")
CHAPTER_NAME_FIELDS = ("chapterName", "chapterTitle", "lastChapterTitle")
FIRST_BOOK_LIMIT = 100


def query(key, api, **params):
    payload = {"api_name": api, "skill_version": "1.0.6", **params}
    req = Request(URL, data=json.dumps(payload).encode(), headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urlopen(req, timeout=15) as response:
        result = json.load(response)
    if not isinstance(result, dict):
        raise ValueError("Invalid response")
    body = result.get("data", result)
    if not isinstance(body, dict):
        raise ValueError("Invalid body")
    for item in (result, body):
        if item.get("errcode", item.get("errCode")) not in (None, 0, "0"):
            raise ValueError("API error")
    return body


def duration(seconds):
    n = max(0, int(seconds))
    return f"{n // 3600}小时{n % 3600 // 60}分钟{n % 60}秒"


def select_book_id(value):
    """取配置中的第一本书，用于主程序未给出选择时的统计兜底

    这里刻意不随机：同一封邮件里的统计必须对应同一本书，
    否则会出现"主程序读 A、邮件统计 B"的错位。
    """
    ids = list(dict.fromkeys(part.strip() for part in value.replace('，', ',').split(',') if part.strip()))
    return ids[0] if ids else ""


def _first_int(source, fields):
    """按候选字段名取第一个可解析为整数的值"""
    if not isinstance(source, dict):
        return None
    for name in fields:
        value = source.get(name)
        if value is None:
            continue
        try:
            return int(float(value))
        except (TypeError, ValueError):
            continue
    return None


def _first_text(source, fields):
    """按候选字段名取第一个非空文本"""
    if not isinstance(source, dict):
        return ""
    for name in fields:
        value = source.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def today_seconds_line(key):
    """今日账号累计时长；查询失败与"零"必须区分开"""
    try:
        data = query(key, "/readdata/detail", mode="weekly", baseTime=0)
        seconds = parse_today_seconds(data)
    except (ReadDataError, ValueError, OSError) as exc:
        return f"今日账号累计阅读时长：查询失败（{type(exc).__name__}）"
    return "今日账号累计阅读/收听时长（官方）：" + duration(seconds)


def recent_book_id(key, limit=FIRST_BOOK_LIMIT):
    """从书架里挑最近读过的一本，仅用于未配置书籍时的账号级统计"""
    books = query(key, "/shelf/sync").get("books", [])
    recent = [b for b in books if isinstance(b, dict) and b.get("bookId") and b.get("readUpdateTime")]
    if not recent:
        return ""
    recent.sort(key=lambda b: int(b["readUpdateTime"]), reverse=True)
    return str(recent[0]["bookId"])


def book_lines(key, book_id, label):
    """书名、进度、累计时长与最后章节；每一项单独容错"""
    lines = []
    try:
        info = query(key, "/book/info", bookId=book_id)
    except (ValueError, OSError):
        return lines + [f"{label}：书名查询失败", f"本次统计书籍 ID：{book_id}"]
    title = info.get("title") or "未知书名"
    lines.append(f"{label}：{title}")
    lines.append(f"本次统计书籍 ID：{book_id}")

    progress = {}
    progress_failed = False
    try:
        progress = query(key, "/book/getprogress", bookId=book_id).get("book", {})
        if not isinstance(progress, dict):
            progress = {}
    except (ValueError, OSError):
        progress_failed = True
        lines.append("最后阅读进度：查询失败")

    percent = _first_int(progress, PROGRESS_FIELDS)
    if percent is not None and 0 <= percent <= 100:
        lines.append(f"最后阅读进度（官方）：{percent}%")
    elif not progress_failed:
        lines.append("最后阅读进度：接口未返回可解析的进度字段")

    seconds = _first_int(progress, TIME_FIELDS)
    if seconds is not None and seconds >= 0:
        lines.append("该书接口阅读时长（官方）：" + duration(seconds))
    else:
        lines.append("该书接口阅读时长（官方）：未获取")
    recorded = _first_int(progress, ("recordReadingTime",))
    if recorded is not None and recorded >= 0:
        lines.append("该书 recordReadingTime（官方）：" + duration(recorded))

    chapter_title = _first_text(progress, CHAPTER_NAME_FIELDS)
    uid = progress.get("chapterUid", progress.get("chapterId"))
    if uid is not None:
        try:
            chapters = query(key, "/book/chapterinfo", bookId=book_id).get("chapters", [])
            chapter = next((c for c in chapters if isinstance(c, dict)
                            and str(c.get("chapterUid", c.get("chapterId"))) == str(uid)), {})
            chapter_title = _first_text(chapter, ("title",)) or chapter_title
            index = _first_int(chapter, ("chapterIdx",))
            if index is not None and isinstance(chapters, list):
                lines.append(f"最后章节序号：{index} / {len(chapters)}（目录条目数）")
        except (ValueError, OSError):
            pass
    if chapter_title:
        lines.append("最后章节：" + chapter_title)
    else:
        lines.append("最后章节：接口未返回章节标题")
    summary = _first_text(progress, ("summary",))
    if summary:
        lines.append("阅读位置摘要：" + summary)
    return lines


def report(key, book_id="", configured="", selected_hint=""):
    """生成只读统计行

    book_id 由主程序给出时优先使用，保证邮件里的统计与主程序处理的是同一本书；
    主程序未给出时退回配置的第一本，最后才用账号最近阅读，全程不再随机。
    """
    if not key:
        return ["官方阅读时长：未查询（未配置 WEREAD_API_KEY）",
                "书名和进度：未查询（未配置 WEREAD_API_KEY）"]
    lines = [today_seconds_line(key)]
    target = str(book_id or "").strip() or select_book_id(configured)
    if target:
        label = "指定统计书籍" if book_id else "配置中的第一本书（主程序未给出选择）"
        lines.extend(book_lines(key, target, label))
        if selected_hint:
            lines.append("本次主程序选择的官方 bookId：" + selected_hint)
        return lines
    try:
        recent = recent_book_id(key)
    except (ValueError, OSError):
        return lines + ["书名及进度：查询失败"]
    if not recent:
        return lines + ["书名及进度：没有最近阅读的电子书记录"]
    return lines + book_lines(key, recent, "最近阅读电子书（账号级）")


def list_books(key):
    if not key:
        return ["书籍 ID 查询：未配置 WEREAD_API_KEY"]
    try:
        books = query(key, "/shelf/sync").get("books", [])
        items = [(str(b["bookId"]), str(b.get("title") or "未知书名"))
                 for b in books if isinstance(b, dict) and b.get("bookId")]
        if not items:
            return ["书架中暂无可查询电子书。"]
        return ["书架电子书 ID（只读；仅发到配置的收件邮箱）：",
                *[f"{title} | {book_id}" for book_id, title in items[:FIRST_BOOK_LIMIT]],
                *([f"仅列前{FIRST_BOOK_LIMIT}本，共{len(items)}本。"] if len(items) > FIRST_BOOK_LIMIT else []),
                "复制目标书籍右侧 ID 到 Repository Variables 的 REPORT_BOOK_ID；多个 ID 用逗号分隔。"]
    except (ValueError, OSError):
        return ["书籍 ID 查询失败，请检查官方 API Key。"]


if __name__ == "__main__":
    key = os.getenv("WEREAD_API_KEY", "")
    if os.getenv("LIST_BOOKS") == "true":
        lines = list_books(key)
    else:
        selected = os.getenv("SELECTED_BOOK_ID", "").strip()
        lines = report(key, selected, os.getenv("REPORT_BOOK_ID", "").strip(), selected)
    with open(os.environ["REPORT_PATH"], "w", encoding="utf-8") as f:
        json.dump(lines, f, ensure_ascii=False)
