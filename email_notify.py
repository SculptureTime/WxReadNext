"""Send one end-of-run email using SMTP; no session data is included."""
import os
import json
import time
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from zoneinfo import ZoneInfo

# 主程序结果状态，与脚本是否正常退出分开表述
OUTCOMES = {
    "reached": "官方账号统计窗口增量达到目标（非任务独立归因）",
    "partial": "官方账号统计窗口增量未达到目标",
    "unverified": "未取得足够的官方统计，无法判断窗口增量",
    "already_reached": "运行前今日已达标，本次未阅读",
    "fixed_rounds": "按固定次数执行，未设目标时长",
}

# 书籍选择方式，开始通知与结束通知共用
SELECTIONS = {
    "contexts": "REPORT_BOOK_CONTEXTS 显式配置",
    "captured": "抓包命令中的同名书籍",
    "official": "官方进度自动构造",
    "captured_fixed": "PIN_BOOK 固定抓包书籍",
    "random": "默认随机书籍",
    "none": "未指定书籍",
}


def compose(status, session, storage, mode, repo, run_id, ref, now=None, started='', ended='', stats=None,
            goal_minutes=None, report_status='', main_status='', keepalive_status='', accepted_books=None,
            selected_book_id='', failure_stage='', error_summary='', reading_outcome='',
            done_rounds='', book_selection='', added_seconds=''):
    now = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    base = f"https://github.com/{repo}"
    run_url = f"{base}/actions/runs/{run_id}"
    login_rejected = session == "login_rejected"
    if mode == "mail":
        title = "邮件连通性测试"
    elif login_rejected:
        title = "登录被拒绝，请检查项目凭证"
    elif session == "read_rejected":
        title = "阅读接口拒绝，登录状态需核实"
    elif status == "success":
        title = "任务成功"
    elif status == "cancelled":
        title = "任务已取消"
    else:
        title = "任务失败"
    subject = f"[微信读书] {title} - {now:%Y-%m-%d}"
    modes = {"verify": "配置验证", "session": "登录会话验证", "normal": "日常任务", "mail": "邮件测试", "reminder": "阅读提醒、登录检查与只读报告"}
    sessions = {"login_rejected": "服务端拒绝当前项目登录凭证", "read_rejected": "阅读接口拒绝，未证实整个会话失效", "renewed": "服务端返回了续期凭证",
                "new_key": "服务端返回新 wr_skey，已更新会话密钥；有效期是否延长未验证",
                "unconfirmed": "续期未确认（可能是网络或登录问题）"}
    statuses = {"success": "成功", "failure": "失败", "cancelled": "取消", "skipped": "未执行"}
    storages = {"success": "成功", "failure": "失败", "skipped": "未配置，已跳过", "cancelled": "未完成"}
    selections = SELECTIONS
    session_label = sessions.get(session, "未单独验证")
    if not session and accepted_books and (main_status or status) == "success":
        session_label = "本次请求获成功响应；未单独验证续期状态"
    body = [
        f"结果：{title}",
        f"时间（北京时间）：{now:%Y-%m-%d %H:%M:%S}",
        f"开始时间（北京时间）：{started or '未获取'}",
        f"结束时间（北京时间）：{ended or '未获取'}",
        f"类型：{modes.get(mode, '未知')}",
        f"工作流状态：{statuses.get(status, '未知')}",
        f"主任务状态：{statuses.get(main_status or status, '未知')}",
        f"统计查询状态：{ {'complete': '完整', 'partial': '部分数据缺失，不影响主任务结果', 'failure': '查询失败，不影响主任务结果', 'skipped': '未执行'}.get(report_status, '未确认')}",
        f"Keepalive：{statuses.get(keepalive_status, '未确认')}",
        f"Cookie：{session_label}",
        f"凭证保存步骤：{storages.get(storage, statuses.get(storage, '未确认'))}",
        f"运行分支：{ref}",
        f"运行日志：{run_url}",
    ]
    if failure_stage:
        body.append(f"失败阶段：{failure_stage}")
    if error_summary:
        body.append(f"失败原因：{error_summary}")
    if reading_outcome:
        body.append(f"阅读结果：{OUTCOMES.get(reading_outcome, reading_outcome)}")
    if done_rounds:
        body.append(f"本次完成次数：{done_rounds}")
    if added_seconds:
        body.append(f"任务窗口内账号累计增加（官方）：{added_seconds}")
    if started and ended:
        try:
            elapsed = max(0, int((datetime.fromisoformat(ended) - datetime.fromisoformat(started)).total_seconds()))
            body.append(f"任务执行耗时：{elapsed // 3600}小时{elapsed % 3600 // 60}分钟{elapsed % 60}秒（非阅读时长）")
        except ValueError:
            pass
    if goal_minutes is not None:
        body.append(f"本次任务目标阅读时长：{goal_minutes // 60}小时{goal_minutes % 60}分钟（按该目标执行，不扣减今日已读）")
    stats = list(stats or ["阅读统计：未查询"])
    if selected_book_id:
        selected_line = f"本次主程序选择的官方 bookId：{selected_book_id}"
        stats = [line for line in stats if line.strip() != selected_line]
        same_report_book = f"本次统计书籍 ID：{selected_book_id}" in stats
        if same_report_book:
            stats = [line for line in stats if line != f"本次统计书籍 ID：{selected_book_id}"]
        body.append(f"本次官方 bookId：{selected_book_id}" + ("（主程序与统计查询一致）" if same_report_book else "（主程序选择）"))
    if accepted_books:
        body.append("主程序已获成功响应的网页端书籍标识：" + ", ".join(accepted_books))
        if not selected_book_id:
            body.append("网页端标识与官方统计 bookId 不是同一格式；以下统计书籍不代表主程序处理的书籍。")
    else:
        body.append("主程序书籍标识：未记录成功响应")
    if book_selection:
        body.append(f"书籍选择方式：{selections.get(book_selection, book_selection)}")
    body.extend(stats)
    if report_status in ("partial", "failure"):
        body.append("部分官方统计未取得，未知不等于零，也不代表主任务失败。")
    if mode in ("normal", "reminder"):
        body.append("统计说明：官方接口未提供任务独立阅读时长，无法确认；账号窗口增量仅供参照。")
    if session == "read_rejected":
        body += ["", "阅读接口已拒绝请求，程序已停止；请先查看失败原因中的只读会话诊断。浏览器正常时无需立即重新扫码。"]
    elif login_rejected or (status != "success" and session == "unconfirmed"):
        body += [
            "",
            "重新登录及恢复步骤（若只是网络异常，请先查看日志，不必立即重登）：",
            "1. 电脑使用 Chrome 或 Edge 打开 https://weread.qq.com/ ，扫码登录。",
            "2. 打开一本书，按 F12，进入 Network（网络）→ Fetch/XHR，过滤 read，正常翻页。",
            "3. 找到 https://weread.qq.com/web/book/read ，右键 Copy → Copy as cURL (bash)。",
            f"4. 打开 {base}/settings/secrets/actions ，编辑 WXREAD_CURL_BASH，粘贴完整 cURL 并保存。",
            "   不要发送 cURL、Cookie 或令牌给任何人。不要修改 WXREAD_SECRET_TOKEN；WXREAD_SESSION_STATE 由程序维护。",
            f"5. 打开 {base}/actions ，选择 01 - WxReadNext → Run workflow，选择 {ref}，不勾选 verify_only，勾选 session_only，再运行一次会话检查。",
            "6. 确认会话检查和保存结果后，再按仓库当前调度配置运行；无需手动删除旧状态。",
        ]
    elif status != "success":
        body += ["", "请先打开运行日志确认失败步骤。网络异常或 Secrets 写入失败不代表微信登录失效。",
                 "若 Secrets 写入报 401/403，请检查 GitHub Token 有效期及 Secrets: Read and write 权限。"]
    return subject, "\n".join(body)


def smtp_send(user, password, recipient, message):
    """按 465 → 587 的顺序尝试投递，返回是否成功"""
    host = os.getenv("SMTP_HOST") or "smtp.gmail.com"
    port = int(os.getenv("SMTP_PORT") or "465")
    context = ssl.create_default_context()
    ports = [port, 587 if port == 465 else 465] if host == "smtp.gmail.com" and port in (465, 587) else [port]
    # Retry connection and TLS only; after SMTP submission starts, avoid duplicate mail.
    for attempt in range(2):
        for candidate in ports:
            smtp = None
            try:
                if candidate == 465:
                    smtp = smtplib.SMTP_SSL(host, candidate, timeout=20, context=context)
                else:
                    smtp = smtplib.SMTP(host, candidate, timeout=20)
                    smtp.ehlo()
                    smtp.starttls(context=context)
                smtp.ehlo()
            except (OSError, smtplib.SMTPException) as exc:
                print(f"SMTP TLS connection {candidate} failed: {type(exc).__name__}")
                if smtp:
                    smtp.close()
                continue
            try:
                print(f"SMTP TLS connection {candidate} succeeded.")
                smtp.login(user, password)
                smtp.send_message(message)
                print("Email accepted by SMTP server.")
                return True
            except (OSError, smtplib.SMTPException) as exc:
                print(f"SMTP login or delivery failed: {type(exc).__name__}")
                return False
            finally:
                smtp.close()
        if attempt == 0:
            time.sleep(5)
    return False


def _duration(seconds):
    """把秒数格式化为时长文本，与主程序口径一致"""
    total = max(0, int(seconds))
    return f"{total // 3600}小时{total % 3600 // 60}分钟"


def compose_start(started, estimate, target_seconds, rounds, book_name, book_id, selection,
                  repo, run_id, ref, today_seconds=None):
    """开始通知：告诉用户目标时长、预计结束时间和本次读的书"""
    base = f"https://github.com/{repo}"
    subject = f"[微信读书] 任务已开始 - {started:%Y-%m-%d %H:%M}"
    body = [
        "任务已开始，正在按计划自动阅读。",
        f"开始时间（北京时间）：{started:%Y-%m-%d %H:%M:%S}",
    ]
    if target_seconds > 0:
        body.append(f"本次目标阅读时长：{_duration(target_seconds)}")
    body.append(f"预计结束时间：{estimate:%Y-%m-%d %H:%M}（以结束邮件为准）")
    body.append(f"本次计划上报：{rounds} 次，每次约 30 秒")
    if book_name and book_id:
        body.append(f"本次阅读书籍：{book_name}（官方 bookId：{book_id}）")
    elif book_name:
        body.append(f"本次阅读书籍：{book_name}")
    elif book_id:
        body.append(f"本次阅读书籍：官方 bookId {book_id}")
    body.append(f"书籍选择方式：{SELECTIONS.get(selection, selection or '未指定')}")
    if today_seconds is not None:
        body.append(f"开始时今日已读（官方）：{_duration(today_seconds)}")
    body += [
        f"运行分支：{ref}",
        f"运行日志：{base}/actions/runs/{run_id}",
        "",
        "阅读结束后会再发一封结果邮件。",
    ]
    return subject, "\n".join(body)


def send_start(**kwargs):
    """发送任务开始通知；未配置 SMTP 时静默跳过，不影响阅读"""
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    recipient = os.getenv("SMTP_TO", "").strip() or user
    if not user or not password or not recipient:
        print("Start notice skipped: SMTP not configured.")
        return False
    subject, body = compose_start(**kwargs)
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = user
    message["To"] = recipient
    message.set_content(body)
    return smtp_send(user, password, recipient, message)


def push_fallback(subject, body):
    """邮件不可用时的备用通道，避免结果完全静默"""
    method = os.getenv("PUSH_METHOD", "")
    if not method:
        print("No fallback push channel configured.")
        return False
    try:
        from push import push
    except ImportError as exc:
        print(f"Fallback push unavailable: {exc}")
        return False
    return bool(push(f"{subject}\n{body}", method, is_success="失败" not in subject))


def send():
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    recipient = os.getenv("SMTP_TO", "").strip() or user
    if not user and not password and not os.getenv("SMTP_TO"):
        print("Email notification is not configured; tried fallback push only.")
        subject, body = compose(
            os.getenv("RUN_STATUS", ""), os.getenv("SESSION_STATUS", ""),
            os.getenv("STORAGE_STATUS", ""), os.getenv("RUN_MODE", ""),
            os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"],
            os.environ["GITHUB_REF_NAME"], started=os.getenv("RUN_STARTED", ""),
            ended=os.getenv("RUN_ENDED", ""), stats=None,
            report_status=os.getenv("REPORT_STATUS", ""), main_status=os.getenv("MAIN_STATUS", ""),
            failure_stage=os.getenv("FAILURE_STAGE", ""), error_summary=os.getenv("ERROR_SUMMARY", ""),
            reading_outcome=os.getenv("READING_OUTCOME", ""), done_rounds=os.getenv("DONE_ROUNDS", ""),
            book_selection=os.getenv("BOOK_SELECTION", ""),
        )
        if not push_fallback(subject, body):
            print("Neither email nor fallback push succeeded.")
        return
    if not user or not password or not recipient:
        raise SystemExit("SMTP configuration incomplete.")
    try:
        with open(os.getenv("REPORT_PATH", ""), encoding="utf-8") as f:
            stats = json.load(f)
    except (OSError, ValueError):
        stats = None
    try:
        accepted_books = json.loads(os.getenv("ACCEPTED_BOOK_IDS") or "[]")
        if not isinstance(accepted_books, list) or not all(isinstance(v, str) for v in accepted_books):
            accepted_books = []
    except ValueError:
        accepted_books = []
    subject, body = compose(
        os.getenv("RUN_STATUS", ""), os.getenv("SESSION_STATUS", ""),
        os.getenv("STORAGE_STATUS", ""), os.getenv("RUN_MODE", ""),
        os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"],
        os.environ["GITHUB_REF_NAME"], started=os.getenv("RUN_STARTED", ""),
        ended=os.getenv("RUN_ENDED", ""), stats=stats,
        goal_minutes=int(os.environ["READING_GOAL_MIN"]) if os.getenv("READING_GOAL_MIN", "").isdigit() else None,
        report_status=os.getenv("REPORT_STATUS", ""), main_status=os.getenv("MAIN_STATUS", ""),
        keepalive_status=os.getenv("KEEPALIVE_STATUS", ""), accepted_books=accepted_books,
        selected_book_id=os.getenv("SELECTED_BOOK_ID", ""),
        failure_stage=os.getenv("FAILURE_STAGE", ""), error_summary=os.getenv("ERROR_SUMMARY", ""),
        reading_outcome=os.getenv("READING_OUTCOME", ""), done_rounds=os.getenv("DONE_ROUNDS", ""),
        book_selection=os.getenv("BOOK_SELECTION", ""), added_seconds=os.getenv("ADDED_SECONDS", ""),
    )
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = user
    message["To"] = recipient
    message.set_content(body)
    if smtp_send(user, password, recipient, message):
        return
    print("Email delivery failed; trying fallback push channel.")
    write_outcome = "pushed" if push_fallback(subject, body) else "none"
    print(f"Notification fallback result: {write_outcome}")
    raise SystemExit("SMTP delivery failed and fallback push did not succeed.")


if __name__ == "__main__":
    send()
