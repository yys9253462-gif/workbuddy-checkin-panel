# WorkBuddy 自动签到管理面板（国内版）

一款面向服务器自托管的 **零容器轻量一键安装** 网页管理面板，**只专注于国内版签到与成长中心自动任务**，自带独立后台定时调度、在线短信验证码登录、多账号令牌保险库、实时日志追踪与故障告警。

> **上游开源致谢**：底层国内版签到执行与短信登录协议完整源自开源项目 [L0NE-6/WorkBuddy-Daily](https://github.com/L0NE-6/WorkBuddy-Daily)（MIT 开源许可协议）。本项目为其外围独立封装的服务器管理面板与一键安装器，免费开源，非上游官方发布渠道，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

---

## 核心特性

- **极简零容器直装**：仅依赖系统自带的 Python 3.10+ 与单个轻量库 `requests`，通过 `systemd` 托管常驻，内存占用约 30 兆，512 兆内存低配小机也能秒装稳跑。
- **浏览器内短信登录添加账号**：直接在网页填写国内版手机号接收短信验证码，自动校验令牌结构与签发域并安全入库，告别手工抓包和剪贴板粘贴出错。
- **本地单真相令牌保险库**：以服务器本地受限目录（权限 `0600`）作为唯一凭证库，单实例互斥执行并原子回写轮换后的新刷新令牌，彻底杜绝环境变量旧令牌反复覆写新令牌的经典事故。
- **杜绝“死号假绿”**：精准解析逐账号执行报告与未授权报错，准确区分「全部成功」「部分失败」「执行失败」「已中止」，配合「仅失败时推送」策略实现平时零打扰、故障即时告警。
- **北京时间可视化定时**：默认内置 `07:00`、`12:00`、`23:30`（覆盖 23:00–08:00 夜猫子任务窗口）三档计划，支持在面板自由增删改。
- **生产级一键运维脚本**：支持交互与全参数非交互双模式、端口自动避让、复用宿主 Caddy 自动签发 HTTPS 证书（改配置前自动备份、校验、失败回滚）、健康门禁升级与一键卸载。

---

## 服务器一键安装（在目标 Linux 服务器上执行）

推荐使用「先下载落地、校验语法后再执行」的安全姿势：

```bash
curl -fsSL --proto '=https' --tlsv1.2 \
  https://raw.githubusercontent.com/yys9253462-gif/workbuddy-checkin-panel/main/install.sh \
  -o /tmp/wb-checkin-install.sh && bash -n /tmp/wb-checkin-install.sh && bash /tmp/wb-checkin-install.sh
```

> 若使用普通用户登录服务器，请在最后一段前加上 `sudo`；若服务器精简镜像本身就是管理员（`root`）登录且无 `sudo`，直接运行即可。

### 非交互全自动示例

```bash
# 按默认端口自动避让安装（不绑域名）
bash /tmp/wb-checkin-install.sh --yes --port auto

# 绑定域名并复用宿主机已有的 Caddy 自动配置 HTTPS
bash /tmp/wb-checkin-install.sh --yes --domain checkin.example.com --port auto
```

---

## 日常运维命令

安装完成后，脚本会自动在安装目录保存一份永久可用的副本（默认 `/opt/workbuddy-checkin-panel/install.sh`）：

| 场景 | 命令 |
| :--- | :--- |
| 查看运行状态与日志 | `bash /opt/workbuddy-checkin-panel/install.sh --status` |
| 原地升级（带健康门禁与自动回滚） | `bash /opt/workbuddy-checkin-panel/install.sh --upgrade` |
| 重置面板管理员密码 | `bash /opt/workbuddy-checkin-panel/install.sh --reset-password` |
| 安全卸载（默认保留账号数据） | `bash /opt/workbuddy-checkin-panel/install.sh --uninstall` |
| 彻底卸载并清空全部数据 | `bash /opt/workbuddy-checkin-panel/install.sh --uninstall --yes --purge` |

---

## 进面板后的使用顺序

1. 打开安装完成页显示的面板地址，输入初始随机密码登录；
2. 点击左侧 **「账号与凭据」→「短信验证码登录添加」**，输入国内版手机号收验证码完成接入（也支持批量粘贴旧凭据导入）；
3. 返回 **「总览仪表盘」** 点击 **「立即全流程签到」**，观察实时日志与账号积分同步是否正常；
4. 前往 **「推送与系统」** 配置一个常用告警通道（微信推送 / 苹果端推送 / 企业微信 / 钉钉等），点击「发送测试通知」确认连通。

---

## 安全与隐私说明

- 面板仅保存你主动添加的账号凭据在服务器本地受限目录（权限 `0700` / 文件 `0600`），网页界面与运行日志全程对手机号与令牌脱敏，不回传任何令牌明文。
- 管理员密码采用加盐 `scrypt` 摘要存储，服务端会话可随时一键全部注销，内置登录防爆破限流与跨站请求校验。
- 卸载时默认保留 `data/` 目录；如重装到相同目录，原有账号与历史日志会自动恢复。

---

## 许可协议

本项目面板与一键安装脚本采用 [MIT 开源许可协议](LICENSE)；内嵌的上游国内版签到引擎遵循原作者 `L0NE-6` 的 MIT 许可协议，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 [engine/UPSTREAM_LICENSE](engine/UPSTREAM_LICENSE)。
