## 当前版本行为（fix/cookie-session）

本分支的目标是让配置真正闭环，不再出现"代码写了但没生效"。

- **只填书籍 ID 就能用**：配置 `REPORT_BOOK_ID` 后，程序按 `REPORT_BOOK_CONTEXTS` → 抓包上下文 → 官方进度自动构造 的顺序取阅读上下文。`REPORT_BOOK_CONTEXTS` 变为可选覆盖项，缺少它不会再让任务在选书阶段整体失败。
- **阅读位置跟随真实进度**：自动构造时从 `/book/getprogress` 取当前章节、进度百分比与章节内偏移，read 请求落在你真实读到的地方，不会把进度跳到别的书或别的章节。
- **随机目标真正执行**：`delay` job 在 06:00–09:00 内随机取启动时间，并随机出 120–240 分钟的目标，作为 `DAILY_TARGET_MINUTES` 传给主程序；主程序按该目标直接执行，不扣减今日已读，达标提前结束。
- **超时预算分开**：随机等待独立成 `delay` job（200 分钟），阅读任务 `deploy` 单独给 340 分钟，不会被前面的等待吃掉预算。
- **运行模式生效**：勾选 `session_only` 只执行 `python main.py --check-session`，不发送任何阅读请求；`verify_only` 执行配置预检查与 Secrets 写权限校验。
- **结果可区分**：邮件新增失败阶段、失败原因、阅读结果（平台已确认达标 / 未达标 / 未经平台确认）、本次次数与书籍选择方式。脚本正常退出不再等同于时长已到账。
- **统计更准**：今日时长解析失败不再当成 0；进度字段兼容多种命名；书籍统计固定为同一本，不再另随机。
- **通知有备份**：邮件投递失败时尝试 `PUSH_METHOD` 指定的推送渠道。
- **开始也会发信**：选书完成、开始阅读前先发一封开始通知，包含开始时间、本次目标时长、预计结束时间、本次阅读书籍与预计上报次数；邮件投递失败不影响阅读本身。
- **容器可运行**：Dockerfile 补齐所有模块与依赖，不再因缺少 `book_selection` / `reading_report` 在启动时报 ImportError。

## 指定主程序与统计书籍（历史说明，配置要求已放宽）

`REPORT_BOOK_ID`（Repository Variables）可填写多个官方 bookId，用英文逗号分隔。设置后优先于旧的 PIN_BOOK 配置，每次选择一本；通知使用同一个官方 ID。为避免将一本书的阅读位置误写到另一本书，必须提供与每个 ID 匹配的真实网页请求上下文。若其中一本恰好匹配 WXREAD_CURL_BASH 中的完整书籍上下文，可直接复用；其余书需要在 Repository Secrets 中新增 `REPORT_BOOK_CONTEXTS`，格式为 JSON 对象，键为官方 bookId，值为该书在浏览器正常阅读时 Network → read → Payload 的原始 JSON 对象。仅复制请求体，不复制 Cookie、Authorization 或其他 headers。书籍及章节 ID 经校验，字段缺失或不匹配时停止，不回退到其他书。官方 API Key 必须有效。未设置 REPORT_BOOK_ID 时保留原有选择方式。此处的上下文可能随实际阅读进度变化，需要自行更新。

# 更新第三版，提高读书稳定程度，最大限量保持cookie有效时间，欢迎fork！

## Cookie 会话管理（fix/cookie-session）

- **顺序恢复会话**：只有读接口明确报错后才尝试恢复。顺序固定为：读接口报错 → 调用只读接口 → 若下发新 `wr_skey` 就用它重试读接口 → 重试仍失败或只读接口仍返回旧值/失败时才调用续期接口。不再在启动时和运行中定时续期，每次恢复都会在日志里记明 `wr_skey` 是否变化。
- 明确收到 HTTP 401/403 或已有鉴权错误码时停止并通知重新登录，不尝试绕过服务端注销。
- 可选环境变量 `WXREAD_COOKIE_STATE_FILE`：只在自己控制的持久磁盘使用，例如 `/var/lib/wxread/.wxread-session.json`。文件以原子方式写入（POSIX 权限 0600），启动自动加载；更换初始抓包配置时旧状态不会覆盖新登录。
- Docker 自行构建本分支镜像，并设置：

```yaml
environment:
  WXREAD_COOKIE_STATE_FILE: /state/.wxread-session.json
volumes:
  - ./wxread-state:/state
```

请将宿主机状态目录放在仓库之外，限制访问权限。Windows 请自行设置文件 ACL。不要提交状态文件、上传 artifact 或保存到 GitHub Actions cache。托管模式使用下述 Secrets 方案。
- GitHub 托管 Actions：可选使用 GitHub Actions Secrets 跨次保存会话。请先审查本分支的代码和工作流；默认不启用持久化。
  1. 在 GitHub Settings → Developer settings → Personal access tokens → Fine-grained tokens 新建令牌，Resource owner 选择自己的账号，Repository access 仅选择本仓库，Repository permissions 中仅授予 Secrets: Read and write（Metadata 自动只读），设置有效期。
  2. 在本仓库 Settings → Secrets and variables → Actions → Repository secrets 中添加 `WXREAD_SECRET_TOKEN`（上述令牌）及原有 `WXREAD_CURL_BASH`。不要把令牌或 Cookie 发给他人。
  3. `WXREAD_SESSION_STATE` 由工作流自动创建或更新，不需要手动填写。工作流只在独立保存步骤使用令牌，不把令牌传给阅读脚本。
  4. 令牌过期、被撤销或权限不足时持久化步骤会失败，需要更新令牌。平台明确拒绝登录后仍需重新登录、更新初始配置。
  5. 定时触发仅从默认分支运行；在测试分支验证后由仓库所有者决定是否合并。不要自动合并上游更新；拥有仓库写权限的代码可能访问 Actions Secrets。
- 服务端撤销登录或凭证强制到期时，仍必须重新登录；脚本并不能保证永久有效。
- 本地离线测试：`python -m unittest discover -s tests -v`。

## 邮件通知（GitHub Actions）

日常任务及手动验证结束后发送一次邮件，包含运行状态、Cookie 续期状态、Secrets 保存步骤及日志链接。登录明确被拒绝时附上扫码、复制 cURL、更新 Secret、会话检查及恢复定时任务步骤。邮件不包含任何凭证值。网络异常与登录拒绝分别处理，邮件不会将脚本成功误称为平台阅读时长已确认。

在 Settings → Secrets and variables → Actions 的 Repository secrets 中设置：

| Secret | 用途 |
| --- | --- |
| SMTP_USER | 发件邮箱完整地址 |
| SMTP_PASSWORD | 邮箱 SMTP 专用授权码 / 应用密码，不是网页登录密码 |
| SMTP_TO | 收件邮箱，可省略（默认发给 SMTP_USER） |

Variables 中可选设置 SMTP_HOST 和 SMTP_PORT，默认 smtp.gmail.com / 465（SSL）；587 使用 STARTTLS。使用其他邮箱请按该邮箱官方 SMTP 配置填写。Gmail 应用密码需要开启两步验证：https://myaccount.google.com/apppasswords 。建议使用单独的通知邮箱，避免给持有仓库写权限的人暴露主邮箱权限。

邮件由独立的 notify Job 发送，在 deploy 与 keepalive-job 完成或失败后尝试执行。Gmail 默认 465，TLS 连接失败可切换 587，均失败后重试一次；SMTP 接收成功不代表收件箱一定收到。测试工作流 Gmail SMTP connectivity 已实测两个端口均可完成 TLS 握手。

配置后手动运行 wxread 工作流，选择测试分支，勾选 mail_test 即可单独测试邮件，不调用微信读书接口；也可以保持 mail_test=false、verify_only=false、session_only=true，同时测试真实会话和邮件。

邮件包括开始、结束及执行耗时（北京时间）。如配置官方 WEREAD_API_KEY，独立只读查询当日账号阅读/收听累计时长、最近阅读电子书书名及官方章节/进度。可选 Variables: REPORT_BOOK_ID 指定一本或多本书（逗号分隔，每次随机选择一本查询），不写入书架或更新阅读进度。官方统计不提供任务级归因，不把任务执行耗时当作实际阅读时间。未配置或接口不可用时明确标注。两者都未配置时跳过邮件；若仅配置部分字段则报错。SMTP 发送失败显示在 Actions 日志中；请另行启用 GitHub 原生失败通知作为备用。定时工作流只在默认分支生效，未经验证不自动合并。

## 每日阅读提醒（北京时间）

本分支每日计划于北京时间 06:00 启动 GitHub Actions，随机选择 06:00–09:00 之间的提醒时间，进行登录会话检查与官方只读统计，并在邮件里给出 120–240 分钟的实际阅读建议目标。该目标不传入阅读上报脚本，不自动增加阅读时长，不改变书籍进度。GitHub 排队、限流或服务故障可能使提醒迟到；随机等待本身占用 Runner 执行时间。定时任务仅在默认分支启用。

指定统计书籍：在 GitHub Actions 手动运行 wxread（勾选 mail_test），邮件将附上官方书架中最多 100 本电子书的名称及 bookId。将所需 ID 添加到 Repository Variables 的 REPORT_BOOK_ID，例如 `123,456,789`（示例 ID）。兼容中文逗号、空格、重复 ID，去重后等概率选择一本；邮件会显示本次选中的 ID，同一次报告始终查询同一本书。连续两天可能选中同一本。若未填写，默认查询最近阅读电子书。书架列表不打印到公开日志。此模式只测试邮件和查询书架，不调用阅读上报接口。

## 项目介绍 📚

这个脚本主要是为了在微信读书的阅读**挑战赛中刷时长**和**保持天数**。由于本人偶尔看书时未能及时签到，导致入场费打了水漂。网上找了一些，发现高赞的自动阅读需要挂阅读器模拟或者用ADB模拟，实现一点也不优雅。因此，我决定编写一个自动化脚本。通过对官网接口的抓包和JS逆向分析实现。

该脚本具备以下功能：

- **阅读时长调节**：默认计入排行榜和挑战赛，时长可调节，默认 20 分钟（40 次）。
- **按传入时长执行**：配置官方 Skill API Key 后，今日累计时长只作为统计基准，不再从本次目标里扣减；传多少就读多少。
- **固定书籍（可选）**：配置 `PIN_BOOK=1` 后，只读抓包命令里的那本书，不再随机切换；默认 `0` 仍保持原来的随机书籍/章节逻辑。
- **失败通知**：固定书籍时若解析不到书籍信息，或连续 3 次阅读失败，脚本会报错并推送通知，而不是静默继续。
- **定时运行推送**：可部署在GitHub Action/服务器上，支持每天定时运行并推送结果到微信。
- **Cookie自动更新**：尝试接收服务端续期结果；登录失效时仍需手动重新登录。
- **轻量化设计**：本脚本实现了轻量化的编写，部署服务器/GIthub action后到点运行，无需额外硬件。

***
## 操作步骤 🛠️

### 抓包准备

脚本逻辑还是比较简单的，`main.py`与`push.py`代码不需要改动。在微信阅读官网 [微信读书](https://weread.qq.com/) 搜索【三体】点开阅读点击下一页进行抓包，抓到`read`接口 `https://weread.qq.com/web/book/read`，如果返回格式正常（如：

```json
{
  "succ": 1,
  "synckey": 564589834
}
```
右键复制为Bash格式。

> **书籍提示**：默认保持原来的随机书籍/章节逻辑；若设置 `PIN_BOOK=1`，脚本只使用这条 curl 请求里的 `b`（书籍）和 `c`（章节），不会读取其他书。此时请先在**你想固定的那本书**的阅读页面抓包；想换书时，重新在该书页面抓一次 `read` 请求并更新 `WXREAD_CURL_BASH` 即可。若 `PIN_BOOK=1` 但 curl 中解析不到 `b`/`c`，脚本会报错并推送通知，不会继续阅读。

### 方法一： GitHub Action部署运行（GitHub运行）


- Fork这个仓库后，先打开 fork 的 **Actions** 页面，启用 `wxread` workflow；公开仓库 fork 后，定时 workflow 默认不会自动启用。
- 在仓库 **Settings** -> 左侧列表中的 **Secrets and variables** -> **Actions**，然后在右侧的 **Repository secrets** 中添加如下值：
  - `WXREAD_CURL_BASH`：上面抓read接口后转换为curl_bash的数据。
  - `WEREAD_API_KEY`（可选）：微信读书官方 Skill API Key（`wrk-` 开头），配置后启用“今日阅读时长”判断。
  - `PUSH_METHOD`：推送方法，4选1推送方式（pushplus、wxpusher、telegram、serverChan）。
  - `PUSHPLUS_TOKEN` or `WXPUSHER_SPT` or `TELEGRAM_BOT_TOKEN`&`TELEGRAM_CHAT_ID` or `SERVERCHAN_SPT`: 选择推送后填写对应token。
  
- 在 **Variables** 部分，最下方添加变量：
  - `READ_NUM`：设定每次阅读的目标次数（未启用今日时长目标时使用）。
  - `DAILY_TARGET_MINUTES`：本次任务目标阅读时长（分钟），`0` 表示不启用（走 `READ_NUM`）。
  - `PIN_BOOK`：是否只读抓包里的书，`0`=随机书籍（默认），`1`=只读抓包书。


- 基本释义：

| key                        | Value                               | 说明                                                         | 属性      |
| ------------------------- | ---------------------------------- | ------------------------------------------------------------ | --------- |
| `WXREAD_CURL_BASH`         | `read` 接口 `curl_bash`数据 | **必填**，必须提供有效指令                                   | secrets   |
| `READ_NUM`                 | 阅读次数（每次 30 秒）              | **可选**，阅读时长，默认 20 分钟                           | variables |
| `WEREAD_API_KEY`           | `wrk-` 开头的 API Key              | **可选**，官方 Skill Key；配置后启用今日时长判断 | secrets   |
| `DAILY_TARGET_MINUTES`     | 分钟数，如 `30`                     | **可选**，本次任务目标时长，不扣减今日已读，`0`=不启用 | variables |
| `PIN_BOOK`                 | `0` / `1`                          | **可选**，`0`=随机书籍（默认），`1`=只读抓包里的书 | variables |
| `REPORT_BOOK_ID`           | `123,456`                          | **可选**，指定阅读与统计使用的官方 bookId；不填则随机或固定抓包书 | variables |
| `REPORT_BOOK_CONTEXTS`     | JSON 对象                          | **可选**，显式提供每本书的网页阅读上下文；缺失时用官方进度自动构造 | secrets   |
| `GOAL_MIN_MINUTES`         | `120`                              | **可选**，随机目标下限（分钟），默认 120 | variables |
| `GOAL_MAX_MINUTES`         | `240`                              | **可选**，随机目标上限（分钟），默认 240 | variables |
| `PUSH_METHOD`              | `pushplus`/`wxpusher`/`telegram`/`serverchan`    | **可选**，推送方式，4选1，默认不推送                                       |    secrets     |
| `PUSHPLUS_TOKEN`           | PushPlus 的 token                   | 当 `PUSH_METHOD=pushplus` 时必填，[获取地址](https://www.pushplus.plus/uc.html) | secrets   |
| `WXPUSHER_SPT`             | WxPusher 的token                    | 当 `PUSH_METHOD=wxpusher` 时必填，[获取地址](https://wxpusher.zjiecode.com/docs/#/?id=获取spt) | secrets   |
| `TELEGRAM_BOT_TOKEN`  <br>`TELEGRAM_CHAT_ID`   <br>`http_proxy`/`https_proxy`（可选）| 群组id以及机器人token                 | 当 `PUSH_METHOD=telegram` 时必填，[配置文档](https://www.nodeseek.com/post-22475-1) | secrets   |
| `SERVERCHAN_SPT`          | serverchan 的 SendKey               | 当 `PUSH_METHOD=serverchan` 时必填，[获取地址](https://sct.ftqq.com/sendkey) | secrets   |

**重要：除了按上表标注配置在 variables 的项，其它都配置在 secrets 里；需要推送时 `PUSH_METHOD` 是必填的。**

**阅读时长说明：** 该功能通过微信读书官方 Skill 接口（`/readdata/detail`）查询今日累计阅读/收听时长，仅用于统计基准与中途校准。只配置 `WEREAD_API_KEY` 不会改变行为；还需要把 `DAILY_TARGET_MINUTES` 设为大于 0。定时任务里 `DAILY_TARGET_MINUTES` 由工作流按随机目标注入，不需要手动填写。本次任务按传入的目标时长直接执行，不会因为今天已经读过而少读；中途校准只看本次任务窗口内的增量。每次阅读按 30 秒估算，每 5 次重新校准一次。

**固定书籍说明：** 默认 `PIN_BOOK=0`，保持原来的随机书籍/章节逻辑；设置 `PIN_BOOK=1` 后每次请求都使用 `WXREAD_CURL_BASH` 里的 `b`/`c`。若 curl 中解析不到书籍信息，启动即报错并推送；若固定书目连续 3 次阅读接口失败，也会报错并推送，不会静默继续。

### 视频教程

[![视频教程](https://github.com/user-attachments/assets/ec144869-3dbb-40fe-9bc5-f8bf1b5fce3c)](https://www.bilibili.com/video/BV1kJ6gY3En3/ "点击查看视频")


### 方法二： 服务器运行（docker部署）

**步骤1：** 创建 docker-compose.yml 文件

```yaml
services:
  wxread:
    image: ghcr.io/sculpturetime/wxread_plus:latest
    container_name: wxread_plus
    restart: unless-stopped

    environment:
      TZ: "Asia/Shanghai"
      
      # 阅读次数（每次 30 秒），默认40为20分钟
      READ_NUM: 40

      # 官方 Skill API Key（可选）；配合 DAILY_TARGET_MINUTES 使用
      WEREAD_API_KEY: ""
      # 今日目标阅读时长（分钟），0=不启用
      DAILY_TARGET_MINUTES: 0
      # 只读抓包里的书：0=随机（默认），1=只读 curl 里的书（解析不到会报错推送）
      PIN_BOOK: 0
      
      # 微信读书 curl bash 命令（必需）
      # 默认随机书籍；PIN_BOOK=1 时只读这条 curl 里的书，换书请重新抓包
      # 使用 | 表示多行字符串，下一行开始粘贴完整的 curl 命令
      WXREAD_CURL_BASH: |
        curl 'https://weread.qq.com/web/book/read' \
        -H 'accept: application/json, text/plain, */*' \
        .....
      
      # 定时任务时间（Cron 表达式）
      CRON_SCHEDULE: "0 1 * * *"
      
      # 可选配置：推送方式 (pushplus/wxpusher/telegram/serverchan)
      PUSH_METHOD: ""
      # PushPlus 推送配置
      PUSHPLUS_TOKEN: ""
      # Telegram 推送配置
      TELEGRAM_BOT_TOKEN: ""
      TELEGRAM_CHAT_ID: ""
      # WxPusher 推送配置
      WXPUSHER_SPT: ""
      # ServerChan 推送配置
      SERVERCHAN_SPT: ""
```

**Cron 定时任务配置：**
- `0 1 * * *` - 每天凌晨1点（默认）
- `0 */6 * * *` - 每6小时
- `30 8 * * *` - 每天早上8:30

**步骤2：** 启动容器

```bash
docker-compose up -d
```

**步骤3：** 查看日志和测试

```bash
# 查看日志
docker-compose logs -f

# 测试运行
docker-compose exec wxread python /app/main.py
```

**Docker 说明：**
- 镜像地址：`ghcr.io/sculpturetime/wxread_plus:latest`（由仓库自带的 docker-publish 工作流构建）
- 支持多架构：linux/amd64 和 linux/arm64
- 推送代码到仓库会自动构建最新镜像

***
## Attention 📢

1. **签到次数调整**：只需签到完成挑战赛可以将`num`次数从120调整为2，每次`num`为30秒，200即100分钟。
   
2. **解决阅读时间问题**：对于issue中提出的“阅读时间没有增加”，“增加时间与刷的时间不对等”建议保留`config.py`中的【data】字段，默认阅读三体，其它书籍自行测试。

3. **GitHub Action部署/本地部署**：主要配置config.py即可，Action部署使用环境变量，本地部署修改config.py里的阅读次数、headers、cookies即可。

4. **推送**：pushplus推送偶尔出问题，猜测是GitHub action环境问题，增加重试机制。并增加wxpusher的极简推送方式。

5. **官方 Skill API Key**：在微信读书 App「我 → 设置 → 微信读书 Skill」或 [这里](https://weread.qq.com/r/weread-skills) 获取，形如 `wrk-xxxx`。官方接口仅提供阅读数据查询，不提供上报阅读时长，因此刷时长仍依赖 `WXREAD_CURL_BASH` 中的 cookie。

6. **固定书籍/换书**：默认随机书籍/章节，行为与旧版一致。设置 `PIN_BOOK=1` 后，书籍完全来自 `WXREAD_CURL_BASH` 的请求 body；想换书就打开目标书、抓一条新的 `read` 请求替换原变量。若 `PIN_BOOK=1` 但解析不到 `b`/`c`，或固定书目连续 3 次阅读失败，会报错并推送通知。


***
## 字段解释 🔍

| 字段 | 示例值 | 解释 |
| --- | --- | --- |
| `appId` | `"wbxxxxxxxxxxxxxxxxxxxxxxxx"` | 应用的唯一标识符。 |
| `b` | `"ce032b305a9bc1ce0b0dd2a"` | 书籍或章节的唯一标识符。 |
| `c` | `"0723244023c072b030ba601"` | 内容的唯一标识符，可能是页面或具体段落。 |
| `ci` | `60` | 章节或部分的索引。 |
| `co` | `336` | 内容的具体位置或页码。 |
| `sm` | `"[插图]威慑纪元61年，执剑人在一棵巨树"` | 当前阅读的内容描述或摘要。 |
| `pr` | `65` | 页码或段落索引。 |
| `rt` | `88` | 阅读时长或阅读进度。 |
| `ts` | `1727580815581` | 时间戳，表示请求发送的具体时间（毫秒级）。 |
| `rn` | `114` | 随机数或请求编号，用于标识唯一的请求。 |
| `sg` | `"bfdf7de2fe1673546ca079e2f02b79b937901ef789ed5ae16e7b43fb9e22e724"` | 安全签名，用于验证请求的合法性和完整性。 |
| `ct` | `1727580815` | 时间戳，表示请求发送的具体时间（秒级）。 |
| `ps` | `"xxxxxxxxxxxxxxxxxxxxxxxx"` | 用户标识符或会话标识符，用于追踪用户或会话。 |
| `pc` | `"xxxxxxxxxxxxxxxxxxxxxxxx"` | 设备标识符或客户端标识符，用于标识用户的设备或客户端。 |
| `s` | `"fadcb9de"` | 校验和或哈希值，用于验证请求数据的完整性。 |


