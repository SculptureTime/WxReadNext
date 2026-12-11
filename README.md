# WxReadNext

微信读书个人会话检查、阅读数据统计与通知工具，同时包含历史版本继承的自动阅读模块。

支持 GitHub Actions、Docker 和本地 Python 环境。建议优先使用官方支持的接口进行只读查询，并遵守微信读书服务协议。

## 功能

- 登录会话检查及状态诊断
- 官方阅读数据、书架与进度查询
- 邮件通知及可选第三方消息推送
- GitHub Secrets 会话状态保存
- Docker 多架构镜像（amd64 / arm64）
- 离线回归测试

## GitHub Actions

仓库的 Actions 页面包含以下工作流：

| 工作流 | 用途 |
| --- | --- |
| 01 - WxReadNext | 主任务及会话、邮件、配置检查 |
| Notification regression | 离线单元测试与配置检查 |
| Build and Push Docker Image | 构建并发布 Docker 镜像 |
| Star History | 每日更新星标统计图 |

主工作流文件为 `deploy.yml`。主任务内置 Cron 当前已关闭。

### 检查模式

在主工作流的 Run workflow 页面选择所需检查模式：

| 参数 | 用途 |
| --- | --- |
| `verify_only` | 检查配置及 Secrets 写入权限 |
| `session_only` | 只读登录会话检查 |
| `mail_test` | 邮件通知测试 |

### 配置

在 Settings → Secrets and variables → Actions 中管理配置。

| Secret | 说明 |
| --- | --- |
| `WEREAD_API_KEY` | 官方 Skill API Key，用于只读阅读数据查询 |
| `WXREAD_CURL_BASH` | 现有网页会话配置，属于敏感凭证 |
| `WXREAD_SECRET_TOKEN` | 可选，专用于本仓库的会话状态保存令牌 |
| `WXREAD_SESSION_STATE` | 工作流管理的会话状态，无需手动填写 |
| `SMTP_USER` | 发件邮箱 |
| `SMTP_PASSWORD` | SMTP 应用密码或授权码 |
| `SMTP_TO` | 收件邮箱，可省略 |

可选 Variables：`SMTP_HOST`、`SMTP_PORT`、`REPORT_BOOK_ID`。其他历史模块配置参见 `.env.example` 和源码。

官方 Skill 入口：[微信读书 Skill](https://weread.qq.com/r/weread-skills)。

邮件默认使用 Gmail SMTP（465），其他邮箱请按服务商的官方配置填写。

## Docker

镜像：`ghcr.io/sculpturetime/wxreadnext:latest`。

更名后需先成功运行 Docker 构建工作流，才能使用新镜像地址。

仓库提供 `Dockerfile` 和 `docker-compose.yml`，支持 Linux amd64 / arm64。部署前请审查配置及默认启动行为，不要把真实凭证提交到仓库。

## 本地测试

Python 3.10：

```bash
python -m pip install requests==2.32.3
python -m unittest discover -s tests -v
```

## 安全说明

- 不要公开 Cookie、API Key、SMTP 密码或会话状态文件。
- 保存会话状态的 GitHub Fine-grained Token 应仅授权本仓库，权限限于 Secrets Read and write 及 Metadata Read。
- 服务端明确撤销授权后，应通过官方方式重新登录。
- 公开仓库的 Actions 日志对外可见，请避免输出凭证及个人敏感信息。
- 会话检查成功不等于阅读时长已经获得平台确认。

## 致谢与来源

本项目基于 [findmover/wxread](https://github.com/findmover/wxread) 改造，感谢原作者及贡献者。WxReadNext 为独立维护的衍生项目，并非原作者或微信读书官方发布。

## 许可证

原项目目前未声明明确的开源许可证。本仓库不擅自为继承的代码授予新的许可证；相关权利仍归原权利人所有。

## Star History

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/star-history/dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/star-history/light.svg">
  <img alt="Star History" src="assets/star-history/light.svg" width="780">
</picture>
