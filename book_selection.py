"""选书与阅读上下文：显式抓包优先，缺失时用官方进度构造

read 请求必须携带与"当前真实阅读位置"一致的字段，否则平台可能把进度写到别处。
因此这里分三层取值：REPORT_BOOK_CONTEXTS 显式配置 → 抓包命令匹配 → 官方接口构造。
只配置 REPORT_BOOK_ID 时走第三层，不再要求逐本手工提供上下文。
"""
import hashlib
import json
import random
import re

# read 请求里与"哪本书、哪一章、读到哪"相关的字段
FIELDS = ("b", "c", "ci", "co", "sm", "pr", "ps", "pc")
BOOK_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")


def parse_book_ids(value):
    """解析逗号分隔的书籍 ID，兼容中文逗号、空格与重复项"""
    if not value:
        return []
    return list(dict.fromkeys(
        part.strip() for part in value.replace("，", ",").split(",") if part.strip()
    ))


def parse_contexts(text):
    """解析 REPORT_BOOK_CONTEXTS；空值返回空字典，非法内容直接报错"""
    if not text or not text.strip():
        return {}
    try:
        contexts = json.loads(text)
    except (TypeError, ValueError):
        raise ValueError("REPORT_BOOK_CONTEXTS 必须是 JSON 对象") from None
    if not isinstance(contexts, dict):
        raise ValueError("REPORT_BOOK_CONTEXTS 必须是 JSON 对象")
    return contexts


def web_id(value):
    """Encode public reader identifiers for identity comparison, not authentication."""
    value = str(value)
    if not value:
        raise ValueError("Empty book or chapter ID")
    digest = hashlib.md5(value.encode()).hexdigest()
    if re.fullmatch(r"[0-9]+", value):
        pieces = [format(int(value[i:i+9]), "x") for i in range(0, len(value), 9)]
        kind = "3"
    else:
        pieces = ["".join(format(ord(c), "x") for c in value)]
        kind = "4"
    encoded = digest[:3] + kind + "2" + digest[-2:] + "g".join(
        f"{len(p):02x}{p}" for p in pieces)
    encoded += digest[:max(0, 20-len(encoded))]
    return encoded + hashlib.md5(encoded.encode()).hexdigest()[:3]


def normalize_context(book_id, context):
    """校验上下文归属与字段完整性，返回仅含必要字段的副本"""
    if not isinstance(context, dict):
        raise ValueError(f"书籍 {book_id} 缺少阅读上下文")
    try:
        expected = web_id(book_id)
    except ValueError:
        raise ValueError(f"书籍 {book_id} 的图书 ID 非法") from None
    if context.get("b") != expected:
        raise ValueError(f"书籍 {book_id} 的网页 ID 不匹配")
    missing = [k for k in FIELDS if context.get(k) is None]
    if missing:
        raise ValueError(f"书籍 {book_id} 的上下文缺少字段：{','.join(missing)}")
    if not isinstance(context["c"], str) or not context["c"]:
        raise ValueError(f"书籍 {book_id} 的章节标识无效")
    return {k: context[k] for k in FIELDS}


def pick_book(ids):
    """在已校验的 ID 列表中等概率选一本"""
    return random.choice(ids) if ids else ""


def captured_context(book_id, captured):
    """抓包上下文属于这本书时直接复用，否则返回 None"""
    if not isinstance(captured, dict) or not captured.get("b"):
        return None
    try:
        if captured.get("b") != web_id(book_id):
            return None
    except ValueError:
        return None
    return dict(captured)


def _chapter_uid(chapter):
    """兼容目录里 chapterUid / chapterId 两种字段"""
    uid = chapter.get("chapterUid")
    if uid is None:
        uid = chapter.get("chapterId")
    return uid


def build_context(book_id, progress, chapters, template=None):
    """用官方进度与目录构造阅读上下文

    b/c/ci/co/pr 取官方真实进度，ps/pc 取相邻章节标识，sm 用章节标题填充。
    这样 read 请求落在用户当前阅读位置，不会把进度跳到别处。
    template 为可选的抓包上下文，用于复用已验证过的格式性字段。
    """
    if not isinstance(chapters, list) or not chapters:
        raise ValueError(f"书籍 {book_id} 的官方目录为空，无法构造阅读上下文")
    progress = progress if isinstance(progress, dict) else {}
    template = template if isinstance(template, dict) else {}

    chapter_id = progress.get("chapterUid", progress.get("chapterId"))
    index = 0
    if chapter_id is not None:
        index = next((i for i, c in enumerate(chapters)
                      if isinstance(c, dict) and str(_chapter_uid(c)) == str(chapter_id)), 0)
    index = max(0, min(index, len(chapters) - 1))
    current = chapters[index] if isinstance(chapters[index], dict) else {}
    uid = _chapter_uid(current)
    if uid is None:
        raise ValueError(f"书籍 {book_id} 的当前章节缺少标识")

    # 相邻章节：首章没有上一章时复用当前章，避免产生指向不存在的标识
    previous = chapters[index - 1] if index > 0 else current
    previous_uid = _chapter_uid(previous)
    previous_uid = uid if previous_uid is None else previous_uid

    title = str(current.get("title") or "")
    raw_progress = progress.get("progress")
    try:
        percent = int(raw_progress)
    except (TypeError, ValueError):
        percent = 0
    percent = max(0, min(100, percent))
    try:
        offset = int(progress.get("chapterOffset") or 0)
    except (TypeError, ValueError):
        offset = 0

    context = {
        "b": web_id(book_id),
        "c": web_id(uid),
        "ci": index,
        "co": max(0, offset),
        "sm": title or str(template.get("sm") or ""),
        "pr": percent,
        "ps": web_id(previous_uid),
        "pc": web_id(uid),
    }
    return normalize_context(book_id, context)


def verify_chapter(book_id, context, chapters):
    """Require the captured chapter to belong to the official catalog."""
    if not isinstance(chapters, list) or not any(
        isinstance(c, dict) and _chapter_uid(c) is not None
        and web_id(_chapter_uid(c)) == context["c"] for c in chapters
    ):
        raise ValueError(f"书籍 {book_id} 的章节无法在官方目录中确认")
    return True


def choose_context(ids, contexts_json, captured):
    """显式配置优先的单本选择，任何一本缺上下文都直接报错

    保留此函数用于"严格模式"：调用方已确定必须使用手工上下文时使用。
    """
    candidates = parse_book_ids(ids)
    if not candidates:
        return None, None
    contexts = parse_contexts(contexts_json)
    available = {}
    for book_id in candidates:
        if not BOOK_ID_PATTERN.fullmatch(book_id):
            raise ValueError("REPORT_BOOK_ID 含无效书籍 ID")
        context = contexts.get(book_id)
        if context is None:
            context = captured_context(book_id, captured)
        if context is None:
            raise ValueError(f"书籍 {book_id} 缺少匹配的网页阅读上下文，请配置 REPORT_BOOK_CONTEXTS")
        available[book_id] = normalize_context(book_id, context)
    selected = pick_book(candidates)
    return selected, available[selected]
