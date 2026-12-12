# main.py 主逻辑：包括字段拼接、模拟请求
import json
import os
import sys
import time
import random
import logging
import hashlib
import hmac
from http.cookies import SimpleCookie, CookieError
from datetime import datetime, timedelta
import requests
import urllib.parse
from cookie_state import CookieState
from email_notify import send_start
from book_selection import (
    build_context,
    captured_context,
    normalize_context,
    parse_book_ids,
    parse_contexts,
    pick_book,
    verify_chapter,
)
from reading_report import query as query_official
from push import push
from log_utils import setup_logging
from config import (
    data,
    headers,
    cookies,
    READ_NUM,
    PUSH_METHOD,
    book,
    chapter,
    WEREAD_API_KEY,
    DAILY_TARGET_MINUTES,
    PIN_BOOK,
    PIN_DATA,
    MAX_READ_NUM,
)
from readdata import (
    CHINA_TZ,
    ReadDataError,
    format_duration,
    get_today_read_seconds,
    plan_read_rounds,
)


# 加密盐及其它默认值
KEY = "3c5c8717f3daf09iop3423zafeqoi"
READ_URL = "https://weread.qq.com/web/book/read"
RENEW_URL = "https://weread.qq.com/web/login/renewal"
FIX_SYNCKEY_URL = "https://weread.qq.com/web/book/chapterInfos"
COOKIE_DATA_VARIANTS = [{"rq": "%2Fweb%2Fbook%2Fread", "ql": False},{"rq": "%2Fweb%2Fbook%2Fread", "ql": True},{"rq": "%2Fweb%2Fbook%2Fread"},]
REQUEST_TIMEOUT = (10, 30)
SYNCKEY_REPAIR_LIMIT = 3
SYNCKEY_REPAIR_DELAY = 5
AUTH_ERROR_CODES = {-2012, -2013}
# 仅保留给 --check-session 的只读观察使用，正常阅读流程不再定时续期
COOKIE_RENEW_INTERVAL_SECONDS = 45 * 60
# 读接口报错后的会话恢复次数上限，避免同一任务无限重试
SESSION_RECOVERY_LIMIT = 3
SESSION_PROBE_INTERVAL_SECONDS = 10 * 60
SESSION_TEST_MAX_MINUTES = 240
SESSION_PROBE_URL = "https://weread.qq.com/api/user/notebook"
# Run-local HMAC key: fingerprints can be compared within a run only.
DIAG_KEY = os.urandom(32)
DIAG = {"cookie_updates": set(), "changed_cookies": set(), "sent_key": "unknown",
        "renewed": 0, "renewal_attempts": 0, "key_rotated": 0,
        "expiry_extended": 0, "expiry_only": 0}
# 每轮阅读预计计入 30 秒；每 5 轮校准一次；次数上限由 MAX_READ_NUM 控制
SECONDS_PER_ROUND = 30
CHECK_EVERY = 5
READ_FAIL_LIMIT = 3
COOKIE_STATE = CookieState(os.getenv('WXREAD_COOKIE_STATE_FILE'), cookies)
# 当前失败阶段，用于在邮件里指出究竟卡在哪一步
FAILURE_STAGE = ""


def write_output(name, value):
    """向 GitHub Actions 写出单个结果，统一处理空值"""
    output = os.getenv("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def report_failure(stage, message):
    """记录失败阶段并推送，返回可抛出的异常

    阶段与摘要会写进 GITHUB_OUTPUT，邮件据此展示具体失败环节，
    不再只给一个日志链接和通用排查说明。
    """
    global FAILURE_STAGE
    FAILURE_STAGE = stage
    write_output("failure_stage", stage)
    write_output("error_summary", message.replace("\n", " ")[:300])
    logging.error(message)
    push(message, PUSH_METHOD, is_success=False)
    return RuntimeError(message)


def encode_data(data):
    """数据编码"""
    return '&'.join(f"{k}={urllib.parse.quote(str(data[k]), safe='')}" for k in sorted(data.keys()))


def cal_hash(input_string):
    """计算哈希值"""
    _7032f5 = 0x15051505
    _cc1055 = _7032f5
    length = len(input_string)
    _19094e = length - 1

    while _19094e > 0:
        _7032f5 = 0x7fffffff & (_7032f5 ^ ord(input_string[_19094e]) << (length - _19094e) % 30)
        _cc1055 = 0x7fffffff & (_cc1055 ^ ord(input_string[_19094e - 1]) << _19094e % 30)
        _19094e -= 2

    return hex(_7032f5 + _cc1055)[2:].lower()


def report_session_status(status):
    """Expose only a fixed status enum, never credentials or response content."""
    write_output("session_status", status)


def cookie_fingerprint(value):
    if not value:
        return "missing"
    return hmac.new(DIAG_KEY, str(value).encode("utf-8"), hashlib.sha256).hexdigest()[:12]


def cookie_snapshot():
    expiry = COOKIE_STATE.expiries.get("wr_skey")
    remaining = "未知" if expiry is None else f"{int(expiry - time.time())}秒"
    return f"wr_skey指纹={cookie_fingerprint(cookies.get('wr_skey'))}, 有效期剩余={remaining}"


def observe_cookie_response(response, source):
    """Observe only; do not alter the reading request or accept new credentials here."""
    observed = {}
    for item in getattr(response, "cookies", ()):
        # Only log well-known cookie names; never log values or response bodies.
        if item.name in {"wr_skey", "wr_rt", "wr_vid", "wr_gid", "wr_localvid", "wr_name", "wr_avatar", "RK", "ptcz"}:
            observed[item.name] = item.value
    if source in ("read", "chapterInfos"):
        DIAG["cookie_updates"].update(observed)
        DIAG["changed_cookies"].update(name for name, value in observed.items() if value != cookies.get(name))
    if observed:
        logging.info("会话诊断 [%s] Set-Cookie字段=%s; 与当前值不同=%s", source,
                     ",".join(sorted(observed)),
                     ",".join(sorted(name for name, value in observed.items() if value != cookies.get(name))) or "无")
    if source == "read":
        DIAG["sent_key"] = "unknown"
        prepared = getattr(response, "request", None)
        if prepared is not None:
            try:
                parsed = SimpleCookie()
                parsed.load(prepared.headers.get("Cookie", ""))
                key = parsed.get("wr_skey")
                DIAG["sent_key"] = cookie_fingerprint(key.value if key else None)
            except (CookieError, ValueError, AttributeError):
                pass
        expected = cookie_fingerprint(cookies.get("wr_skey"))
        if DIAG["sent_key"] != "unknown" and DIAG["sent_key"] != expected:
            logging.warning("会话诊断：实际发送的密钥与内存密钥不一致（仅指纹）")


def probe_readonly_session():
    """One independent, read-only check; no renewal or reading retry.

    返回 (结果, 说明, 响应)：结果为 accepted/rejected/unknown，
    响应为 None 表示请求本身没有拿到回包，调用方据此决定是否采纳新密钥。
    """
    try:
        response = requests.get(SESSION_PROBE_URL, headers=headers, cookies=dict(cookies),
                                timeout=REQUEST_TIMEOUT, allow_redirects=False)
    except requests.RequestException as exc:
        return "unknown", type(exc).__name__, None
    observe_cookie_response(response, "probe")
    if response.status_code in (401, 403):
        return "rejected", f"HTTP {response.status_code}", response
    if not 200 <= response.status_code < 300:
        return "unknown", f"HTTP {response.status_code}", response
    try:
        payload = response.json()
    except ValueError:
        return "unknown", "非JSON响应", response
    if isinstance(payload, dict):
        code = payload.get("errCode", payload.get("errcode"))
        if str(code) in {str(x) for x in AUTH_ERROR_CODES}:
            return "rejected", f"错误码 {int(code)}", response
        if code in (None, 0, "0") and isinstance(payload.get("books"), list) and payload["books"]:
            return "accepted", "返回非空个人笔记列表", response
        # An empty list can also be returned without authentication.
        if code in (None, 0, "0") and payload.get("books") == []:
            return "unknown", "空列表无法证明已登录", response
    return "unknown", "返回结构未确认", response


def adopt_readonly_key(response):
    """采纳只读接口下发的新 wr_skey，返回 (是否采纳, 日志说明)

    只读接口成功时可能顺带刷新登录 Cookie。这里只在响应确实带来新的
    wr_skey 时才更新内存与本地状态，说明文本会记录密钥是否发生变化。
    """
    before = cookies.get('wr_skey')
    before_print = cookie_fingerprint(before)
    if response is None:
        return False, "只读接口未取得响应"
    if not getattr(response, "cookies", None):
        return False, "只读接口未返回 Set-Cookie"
    if not COOKIE_STATE.accept_renewal(response):
        return False, "只读接口未返回可用的 wr_skey"
    after = cookies.get('wr_skey')
    if after == before:
        return False, f"只读接口返回的 wr_skey 未变化（指纹 {before_print}）"
    logging.info("只读接口下发新密钥：指纹 %s -> %s，已更新内存与本地状态。",
                 before_print, cookie_fingerprint(after))
    return True, f"只读接口刷新了 wr_skey，指纹 {before_print} -> {cookie_fingerprint(after)}"


def recover_read_session(http_status, error_code):
    """读接口明确报错后的会话恢复

    顺序固定：先看只读接口是否下发了新的 wr_skey，有新值就直接用它重试；
    只读接口返回旧值或失败时，才调用续期接口。返回 (恢复结果, 只读探测结果)：
    new_key/renewed 表示已拿到新密钥，可立即重试读接口；rejected 表示
    登录已被拒绝；failed 表示两条路都没拿到可用密钥。
    """
    result, detail, response = probe_readonly_session()
    probe = (result, detail)
    logging.warning("读接口报错（HTTP %s，错误码 %s）触发会话恢复：只读检查=%s（%s）",
                    http_status, error_code, result, detail)
    if result == "rejected":
        return "rejected", probe
    adopted, note = adopt_readonly_key(response)
    logging.info("只读接口密钥检查：%s。", note)
    if adopted:
        report_session_status("new_key")
        return "new_key", probe
    logging.info("只读接口未提供新密钥，改走续期接口。")
    if refresh_cookie(strict=False):
        return "renewed", probe
    return "failed", probe


def stop_read_rejected(http_status, error_code=None, probe=None):
    """Stop on explicit rejection; distinguish a read rejection from a session rejection."""
    if probe:
        result, detail = probe[:2]
    else:
        result, detail = probe_readonly_session()[:2]
    label = {"accepted": "只读会话检查正常", "rejected": "只读会话检查也被拒绝",
             "unknown": "只读会话检查未确认"}[result]
    code = str(error_code) if str(error_code) in {str(x) for x in AUTH_ERROR_CODES} else "无"
    expected = cookie_fingerprint(cookies.get("wr_skey"))
    sent = DIAG["sent_key"]
    summary = (f"阅读接口拒绝（HTTP {http_status}, 错误码 {code}）；{label}（{detail}）；"
               f"请求轮次={DIAG.get('round', 0)}；运行={int(time.monotonic() - DIAG.get('started', time.monotonic()))}秒；续期成功次数={DIAG['renewed']}；"
               f"普通接口变更Cookie={','.join(sorted(DIAG['changed_cookies'])) or '无'}；"
               f"内存/发送密钥指纹={expected}/{sent}。")
    summary += "；" + renewal_summary()
    logging.warning("会话诊断：%s；%s", summary, cookie_snapshot())
    if result == "rejected":
        report_session_status("login_rejected")
        COOKIE_STATE.invalidate()
    else:
        report_session_status("read_rejected")
    raise report_failure("阅读接口登录校验", summary)


def advance_deadline(deadline, now, interval):
    """Keep a monotonic cadence; skip missed slots instead of accumulating drift."""
    if now < deadline:
        return deadline
    return deadline + (int((now - deadline) // interval) + 1) * interval


def reset_session_diagnostics():
    DIAG.update(cookie_updates=set(), changed_cookies=set(), sent_key="unknown",
                renewed=0, renewal_attempts=0, key_rotated=0, expiry_extended=0,
                expiry_only=0, started=time.monotonic(), round=0)


def renewal_summary():
    return (f"续期请求={DIAG['renewal_attempts']}；接受响应={DIAG['renewed']}；"
            f"密钥轮换={DIAG['key_rotated']}；有效期延长={DIAG['expiry_extended']}；"
            f"仅有效期延长={DIAG['expiry_only']}。")


def renew_session():
    """Accept normal server-issued cookie updates; never bypass login rejection."""
    for cookie_data in COOKIE_DATA_VARIANTS:
        DIAG["renewal_attempts"] += 1
        try:
            response = requests.post(
                RENEW_URL,
                headers=headers,
                cookies=cookies,
                data=json.dumps(cookie_data, separators=(',', ':')),
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            )
            observe_cookie_response(response, "renewal")
            if response.status_code in (401, 403):
                logging.warning("续期接口拒绝登录，停止续期尝试。")
                stop_login_expired()
            try:
                renewal_data = response.json()
            except ValueError:
                renewal_data = None
            if isinstance(renewal_data, dict):
                err_code = renewal_data.get('errCode') or renewal_data.get('errcode')
                if str(err_code) in {str(code) for code in AUTH_ERROR_CODES}:
                    logging.warning("续期接口返回登录失效，停止任务。")
                    stop_login_expired()
            before_value = cookies.get('wr_skey')
            before_expiry = COOKIE_STATE.expiries.get('wr_skey')
            before = cookie_fingerprint(before_value)
            accepted = COOKIE_STATE.accept_renewal(response)
            if not accepted:
                logging.warning("续期接口未下发可用 wr_skey（HTTP %s），wr_skey 未变化（指纹 %s）。",
                                response.status_code, before)
            elif cookies.get('wr_skey') == before_value:
                logging.info("续期接口未轮换 wr_skey，仅刷新有效期；指纹保持 %s。", before)
            if accepted:
                DIAG['renewed'] += 1
                rotated = before_value != cookies.get('wr_skey')
                after_expiry = COOKIE_STATE.expiries.get('wr_skey')
                extended = (before_expiry is not None and after_expiry is not None
                            and after_expiry > before_expiry)
                DIAG['key_rotated'] += int(rotated)
                DIAG['expiry_extended'] += int(extended)
                DIAG['expiry_only'] += int(extended and not rotated)
                logging.info("续期分类：密钥轮换=%s；有效期延长=%s；%s",
                             rotated, extended if before_expiry is not None and after_expiry is not None
                             else "未知", renewal_summary())
                logging.info("会话诊断：续期前指纹=%s；续期后 %s；本地保存=%s", before, cookie_snapshot(), COOKIE_STATE.saved)
                report_session_status('renewed')
                return True
        except requests.RequestException as exc:
            logging.warning("续期网络请求失败：%s", type(exc).__name__)
    report_session_status('unconfirmed')
    return False


def stop_login_expired():
    report_session_status('login_rejected')
    COOKIE_STATE.invalidate()
    message = "微信读书登录已被拒绝，请重新登录并更新 WXREAD_CURL_BASH。"
    raise report_failure("登录续期", message)


def fix_no_synckey(book_id=None):
    response = requests.post(
        FIX_SYNCKEY_URL,
        headers=headers,
        cookies=cookies,
        data=json.dumps({"bookIds":[book_id or "3300060341"]}, separators=(',', ':')),
        timeout=REQUEST_TIMEOUT,
    )
    observe_cookie_response(response, "chapterInfos")
    response.raise_for_status()


def refresh_cookie(strict=True):
    logging.info("刷新 cookie")
    if renew_session():
        logging.info("Cookie 续期成功。")
        return True

    ERROR_CODE = "未取得有效续期凭证（可能是网络或登录问题），终止运行。"
    if strict:
        raise report_failure("登录续期", ERROR_CODE)

    logging.warning("启动时未获取到新密钥，保留现有 cookie 继续尝试阅读。")
    return False


def acquire_today_seconds():
    """查询今日阅读时长，失败时终止运行（避免在未知状态下继续阅读）"""
    try:
        seconds = get_today_read_seconds(WEREAD_API_KEY)
    except ReadDataError as exc:
        raise report_failure("阅读统计查询", f"查询今日阅读时长失败，终止运行：{exc}") from exc
    logging.info("今日已阅读 %s（%d 秒）。", format_duration(seconds), seconds)
    return seconds


def fetch_official_book(api_key, book_id):
    """取官方进度与目录，用于校验章节并构造阅读上下文"""
    progress = query_official(api_key, '/book/getprogress', bookId=book_id)
    if not isinstance(progress, dict):
        raise ValueError('官方进度接口返回异常')
    chapters = query_official(api_key, '/book/chapterinfo', bookId=book_id).get('chapters')
    book_progress = progress.get('book')
    if not isinstance(book_progress, dict):
        book_progress = {}
    return book_progress, chapters


def resolve_selected_book(api_key, payload):
    """确定本次阅读的书籍与阅读位置

    取值顺序：显式 REPORT_BOOK_CONTEXTS → 抓包命令匹配 → 官方进度自动构造。
    因此只配置 REPORT_BOOK_ID 也能运行，不再要求逐本手工提供上下文。
    返回 (book_id, source)。
    """
    ids = parse_book_ids(os.getenv('REPORT_BOOK_ID', ''))
    if not ids:
        return None, 'none'
    if not api_key:
        raise report_failure("书籍选择", "指定书籍需要 WEREAD_API_KEY 校验章节归属。")

    book_id = pick_book(ids)
    try:
        progress, chapters = fetch_official_book(api_key, book_id)
    except (ValueError, OSError) as exc:
        raise report_failure("书籍选择", f"读取书籍 {book_id} 的官方进度或目录失败：{exc}") from exc

    context = None
    source = 'official'
    try:
        explicit = parse_contexts(os.getenv('REPORT_BOOK_CONTEXTS', '')).get(book_id)
        if explicit is not None:
            context = normalize_context(book_id, explicit)
            source = 'contexts'
        if context is None:
            captured = captured_context(book_id, PIN_DATA)
            if captured is not None:
                context = normalize_context(book_id, captured)
                source = 'captured'
        if context is None:
            context = build_context(book_id, progress, chapters, PIN_DATA)
        verify_chapter(book_id, context, chapters)
    except ValueError as exc:
        raise report_failure("书籍选择", f"书籍 {book_id} 的阅读上下文不可用：{exc}") from exc

    payload.update(context)
    write_output("selected_book_id", book_id)
    write_output("book_selection", source)
    sources = {'contexts': '显式配置的阅读上下文', 'captured': '抓包命令中的阅读上下文',
               'official': '官方接口构造的阅读上下文'}
    logging.info("已选择书籍 %s，上下文来源：%s。", book_id, sources.get(source, source))
    return book_id, source


def fetch_book_title(api_key, book_id):
    """查询官方书名；失败返回空串，不影响主流程"""
    if not api_key or not book_id:
        return ""
    try:
        info = query_official(api_key, '/book/info', bookId=book_id)
    except (ValueError, OSError):
        return ""
    return str(info.get('title') or '')


def notify_start(selected_id, selection, target_seconds, planned_rounds, today_seconds):
    """开始阅读前发送一次通知

    包含开始时间、目标时长、预估结束时间与本次书籍。
    通知属于旁路能力，任何异常只告警，不中断阅读任务。
    """
    try:
        book_name = fetch_book_title(WEREAD_API_KEY, selected_id)
        if not book_name and not selected_id:
            book_name = '抓包命令中的书籍' if selection == 'captured_fixed' else '随机书籍/章节'
        started = datetime.now(CHINA_TZ)
        # 每轮除 30 秒节奏外还有一次请求开销，预估时留出余量
        estimate = started + timedelta(seconds=planned_rounds * (SECONDS_PER_ROUND + 1))
        delivered = send_start(
            started=started,
            estimate=estimate,
            target_seconds=target_seconds,
            rounds=planned_rounds,
            book_name=book_name,
            book_id=selected_id or '',
            selection=selection,
            repo=os.getenv('GITHUB_REPOSITORY', ''),
            run_id=os.getenv('GITHUB_RUN_ID', ''),
            ref=os.getenv('GITHUB_REF_NAME', ''),
            today_seconds=today_seconds,
        )
        if delivered:
            logging.info("已发送任务开始通知。")
        else:
            logging.warning("任务开始通知未发送：SMTP 未配置或投递失败。")
    except Exception as exc:
        logging.warning("任务开始通知发送失败，不影响阅读：%s", type(exc).__name__)


def plan_rounds(target_seconds):
    """按本次任务目标时长计算需要阅读的次数，不再扣减今日已读时长"""
    if target_seconds <= 0:
        return READ_NUM
    planned, remaining = plan_read_rounds(
        target_seconds, SECONDS_PER_ROUND, MAX_READ_NUM
    )
    logging.info(
        "本次任务目标 %s，计划阅读 %d 次（每次约 %d 秒）。",
        format_duration(remaining),
        planned,
        SECONDS_PER_ROUND,
    )
    return planned


def read_once(payload, index, planned_rounds, last_time, refresh_print):
    """执行一次阅读请求，返回本次请求时间戳

    返回 None 表示平台已确认当前进度达标、可以提前结束。
    """
    payload.pop('s', None)
    this_time = int(time.time())
    payload['ct'] = this_time
    payload['rt'] = this_time - last_time
    payload['ts'] = int(this_time * 1000) + random.randint(0, 1000)
    payload['rn'] = random.randint(0, 1000)
    payload['sg'] = hashlib.sha256(f"{payload['ts']}{payload['rn']}{KEY}".encode()).hexdigest()
    payload['s'] = cal_hash(encode_data(payload))

    refresh_print(f"阅读进度: 第 {index}/{planned_rounds} 次，已完成 {(index - 1) * 0.5:.1f} 分钟")
    logging.debug("Reading request prepared")
    try:
        response = requests.post(
            READ_URL,
            headers=headers,
            cookies=cookies,
            data=json.dumps(payload, separators=(',', ':')),
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise report_failure("阅读上报", f"阅读请求失败：{exc}") from exc

    DIAG["round"] = index
    observe_cookie_response(response, "read")
    if response.status_code in (401, 403):
        # 不在这里终止，交给主流程统一进入会话恢复：只读接口新密钥 -> 续期接口
        return this_time, response, {"errCode": response.status_code, "errMsg": "HTTP 拒绝"}

    try:
        res_data = response.json()
    except ValueError as exc:
        raise report_failure("阅读上报", f"read 接口返回非 JSON 响应，HTTP {response.status_code}。") from exc

    if not isinstance(res_data, dict):
        raise report_failure("阅读上报", "read 接口返回非对象 JSON，终止运行。")
    logging.debug("response status: %s", response.status_code)
    return this_time, response, res_data


def main():
    refresh_print = setup_logging()

    COOKIE_STATE.load()
    reset_session_diagnostics()
    # 不在启动时续期：只有读接口明确报错后才申请新密钥，减少无谓的登录请求。
    logging.info("启动会话：%s", cookie_snapshot())

    target_seconds = DAILY_TARGET_MINUTES * 60
    # today_seconds 仅作为本次任务的统计基准，不参与阅读轮次计算
    today_seconds = None
    if target_seconds > 0 and WEREAD_API_KEY:
        logging.info("查询今日阅读基准时长（本次目标 %s）...", format_duration(target_seconds))
        today_seconds = acquire_today_seconds()
    baseline_seconds = today_seconds or 0
    planned_rounds = plan_rounds(target_seconds)

    # Explicit allowlist takes precedence over legacy selection.
    payload = dict(data)
    selected_id, selection = resolve_selected_book(WEREAD_API_KEY, payload)
    if not selected_id:
        if PIN_BOOK:
            if not PIN_DATA.get('b') or not PIN_DATA.get('c'):
                raise report_failure(
                    "书籍选择",
                    "已配置 PIN_BOOK=1，但未能从 WXREAD_CURL_BASH 解析到书籍 b/c，"
                    "无法只读指定书籍，终止运行。请重新在目标书籍页面抓包。",
                )
            payload.update(PIN_DATA)
            selection = 'captured_fixed'
            logging.info("已固定书籍：b=%s***，本次不会切换书籍。", str(PIN_DATA['b'])[:6])
        else:
            selection = 'random'
            logging.info("未配置 PIN_BOOK，沿用随机书籍/章节。")
        write_output("book_selection", selection)

    notify_start(selected_id, selection, target_seconds, planned_rounds, today_seconds)

    accepted_books = set()
    index = 1
    last_time = int(time.time()) - 30
    synckey_repair_attempts = 0
    read_fail_attempts = 0
    session_recovery_attempts = 0
    logging.info("一共需要阅读 %d 次。", planned_rounds)

    while index <= planned_rounds:
        if not PIN_BOOK and not selected_id:
            payload['b'] = random.choice(book)
            payload['c'] = random.choice(chapter)
        this_time, response, resData = read_once(
            payload, index, planned_rounds, last_time, refresh_print
        )

        if response.ok and resData.get('succ') == 1:
            if 'synckey' in resData:
                synckey_repair_attempts = 0
                read_fail_attempts = 0
                last_time = this_time
                index += 1
                # Record accepted request IDs for accurate reporting; do not change the payload.
                accepted_books.add(str(payload['b']))
                write_output('accepted_book_ids', json.dumps(sorted(accepted_books), ensure_ascii=True))
                time.sleep(30)
                refresh_print(f"阅读进度: 第 {min(index, planned_rounds + 1) - 1}/{planned_rounds} 次，已完成 {(index - 1) * 0.5:.1f} 分钟")

                # 每阅读 CHECK_EVERY 次校准一次真实时长，达标则提前结束
                if (
                    target_seconds > 0
                    and WEREAD_API_KEY
                    and (index - 1) % CHECK_EVERY == 0
                    and index <= planned_rounds
                ):
                    try:
                        checked_seconds = get_today_read_seconds(WEREAD_API_KEY)
                    except ReadDataError as exc:
                        logging.warning("中途查询今日阅读时长失败：%s", exc)
                    else:
                        added_seconds = max(0, checked_seconds - baseline_seconds)
                        logging.info(
                            "中途校准：今日已读 %s，本次任务新增 %s。",
                            format_duration(checked_seconds),
                            format_duration(added_seconds),
                        )
                        if added_seconds >= target_seconds:
                            logging.info("本次任务目标时长已达标，提前结束阅读。")
                            break
            else:
                synckey_repair_attempts += 1
                if synckey_repair_attempts > SYNCKEY_REPAIR_LIMIT:
                    raise report_failure(
                        "阅读上报", f"连续 {SYNCKEY_REPAIR_LIMIT} 次未恢复 synckey，终止运行。"
                    )

                logging.warning(
                    "无 synckey，尝试修复（%d/%d）...",
                    synckey_repair_attempts,
                    SYNCKEY_REPAIR_LIMIT,
                )
                try:
                    fix_no_synckey(selected_id)
                except requests.RequestException as exc:
                    raise report_failure("阅读上报", f"synckey 修复请求失败：{exc}") from exc
                time.sleep(SYNCKEY_REPAIR_DELAY)
        else:
            err_code = resData.get('errCode') or resData.get('errcode')
            err_msg = resData.get('errMsg')
            logging.warning(
                "read 接口返回异常：HTTP %s，errCode=%s，errMsg=%s",
                response.status_code,
                err_code,
                err_msg,
            )

            # 只有读接口明确报错后才尝试恢复：先只读接口的新密钥，再退回续期接口。
            probe = None
            if session_recovery_attempts < SESSION_RECOVERY_LIMIT:
                session_recovery_attempts += 1
                state, probe = recover_read_session(response.status_code, err_code)
                if state in ("new_key", "renewed"):
                    logging.info("会话恢复成功（%s），使用新 wr_skey 重试 read。", state)
                    continue
                if state == "failed":
                    logging.warning("只读接口与续期接口均未取得新密钥。")

            if (str(err_code) in {str(code) for code in AUTH_ERROR_CODES}
                    or response.status_code in (401, 403)):
                stop_read_rejected(response.status_code, err_code, probe=probe)

            # Unknown failures are not evidence of expired credentials.
            read_fail_attempts += 1
            if read_fail_attempts >= READ_FAIL_LIMIT:
                raise report_failure(
                    "阅读上报", f"连续 {READ_FAIL_LIMIT} 次阅读失败，终止运行（errCode={err_code}）。"
                )
            time.sleep(SYNCKEY_REPAIR_DELAY)

    done_rounds = index - 1
    final_today = None
    if target_seconds > 0 and WEREAD_API_KEY:
        try:
            final_today = get_today_read_seconds(WEREAD_API_KEY)
        except ReadDataError as exc:
            logging.warning("查询最终今日阅读时长失败：%s", exc)

    logging.info("阅读脚本已完成。")

    # 脚本正常退出不代表平台已记录时长，这里给出可区分的结果状态
    added_total = None if final_today is None else max(0, final_today - baseline_seconds)
    reached = added_total is not None and added_total >= target_seconds > 0
    if target_seconds <= 0:
        outcome = "fixed_rounds"
    elif added_total is None:
        outcome = "unverified"
    elif reached:
        outcome = "reached"
    else:
        outcome = "partial"
    write_output("reading_outcome", outcome)
    write_output("done_rounds", str(done_rounds))
    if added_total is not None:
        write_output("added_seconds", format_duration(added_total))

    if target_seconds > 0 and added_total is not None:
        message = (
            f"微信读书自动阅读完成。\n"
            f"本次阅读 {done_rounds} 次，本次任务窗口内账号累计增加约 {format_duration(added_total)}。\n"
            f"本次目标 {format_duration(target_seconds)}，今日累计 {format_duration(final_today)}。"
        )
        if not reached:
            message += "\n本次目标未达标，可再次运行继续补足。"
    elif target_seconds > 0:
        message = (
            f"微信读书自动阅读完成，共 {done_rounds} 次。\n"
            f"未取得官方统计，无法确认平台记录的时长，请以官方数据为准。"
        )
    else:
        message = f"微信读书自动阅读完成。\n阅读时长：{done_rounds * 0.5:.1f} 分钟。"

    if PUSH_METHOD not in (None, ''):
        logging.info("开始推送...")
        push(message, PUSH_METHOD, is_success=True)
    else:
        logging.info("未配置推送渠道，跳过推送。")


def observe_session_for(minutes):
    """Observe normal login state for a fixed elapsed duration, never report reading."""
    start = time.monotonic()
    end = start + minutes * 60
    next_probe = start
    next_renewal = start + COOKIE_RENEW_INTERVAL_SECONDS
    last_renewal = start
    while True:
        now = time.monotonic()
        if now >= next_probe or now >= end:
            result, detail, _ = probe_readonly_session()
            logging.info("会话观察：已运行 %.1f 分钟，状态=%s（%s）；%s",
                         (time.monotonic() - start) / 60, result, detail, renewal_summary())
            if result == "rejected":
                stop_login_expired()
            if result != "accepted":
                report_session_status("unconfirmed")
                raise report_failure("只读会话观察", "只读接口未能确认登录状态，结束观察。")
            if time.monotonic() >= end:
                break
            next_probe = advance_deadline(next_probe, time.monotonic(), SESSION_PROBE_INTERVAL_SECONDS)
        now = time.monotonic()
        expiry = COOKIE_STATE.expiries.get("wr_skey")
        # Respect expiry metadata in the read-only diagnostic; rate-limit refresh attempts.
        near_expiry = (expiry is not None and expiry - time.time() <= 300
                       and now - last_renewal >= SESSION_PROBE_INTERVAL_SECONDS)
        if now >= next_renewal or near_expiry:
            refresh_cookie(strict=True)
            last_renewal = time.monotonic()
            next_renewal = advance_deadline(next_renewal, last_renewal, COOKIE_RENEW_INTERVAL_SECONDS)
        wait = min(end, next_probe, next_renewal) - time.monotonic()
        if wait > 0:
            time.sleep(min(wait, 60))
    logging.info("固定时长只读会话观察完成：%d 分钟；%s", minutes, renewal_summary())


def check_session():
    """Test session renewal and persistence without reporting reading activity."""
    setup_logging()
    reset_session_diagnostics()
    try:
        minutes = int(os.getenv("SESSION_TEST_MINUTES") or "0")
    except ValueError:
        raise SystemExit("SESSION_TEST_MINUTES 必须为整数。") from None
    if not 0 <= minutes <= SESSION_TEST_MAX_MINUTES:
        raise SystemExit("SESSION_TEST_MINUTES 必须在 0 至 240 之间。")
    if not COOKIE_STATE.path:
        raise SystemExit("未配置持久化路径，无法测试会话保存。")
    if not cookies.get("wr_skey") or not cookies.get("wr_vid"):
        raise SystemExit("缺少初始登录凭证。")
    initial = dict(cookies)
    if COOKIE_STATE.load():
        logging.info("跨次读取验证通过：已加载先前保存的登录状态。")
    else:
        logging.info("本次使用初始登录配置，尚未验证跨次读取。")
    if not renew_session():
        raise SystemExit("服务端未返回可接受的续期 Cookie；本次未验证成功。")
    if not COOKIE_STATE.saved:
        raise SystemExit("续期成功，但本地状态写入失败。")
    reloaded = dict(initial)
    if not CookieState(COOKIE_STATE.path, reloaded).load() or reloaded != cookies:
        raise SystemExit("本地状态回读校验失败。")
    logging.info("服务端续期及本地状态回读校验通过（不输出凭证）。")
    if minutes:
        logging.info("开始固定时长只读会话观察：%d 分钟，不读取或上报阅读时长。", minutes)
        observe_session_for(minutes)
        reloaded = dict(initial)
        if not COOKIE_STATE.saved or not CookieState(COOKIE_STATE.path, reloaded).load() or reloaded != cookies:
            raise report_failure("会话保存", "观察结束时会话状态回读失败。")
    write_output("session_check", "ok")
    logging.info("会话验证完成；%s", renewal_summary())


def entrypoint():
    """统一入口：未分类异常也记录阶段，避免邮件只剩日志链接"""
    try:
        main()
    except Exception as exc:
        if not FAILURE_STAGE:
            raise report_failure("未分类", str(exc)) from exc
        raise


if __name__ == "__main__":
    if sys.argv[1:] == ["--check-session"]:
        check_session()
    elif sys.argv[1:]:
        raise SystemExit("不支持的命令行参数。")
    else:
        entrypoint()
