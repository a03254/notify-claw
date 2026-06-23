# notify-claw

把 **Windows 系统通知**实时转发到**微信**。

借助腾讯官方的 OpenClaw 微信通道（[`@tencent-weixin/openclaw-weixin`](https://www.npmjs.com/package/@tencent-weixin/openclaw-weixin-cli)），
本工具用 WinRT `UserNotificationListener` 捕获本机的 Windows toast 通知，再通过 OpenClaw 把内容发到你的微信。

```
Windows toast 通知
   │  WinRT UserNotificationListener（捕获 应用名 / 标题 / 正文）
   ▼
forwarder.py  ──►  node openclaw message send --channel openclaw-weixin
   │                         │
   │                         ▼
   └────────────────►  OpenClaw Gateway ──►  微信（你本人的会话）
```

- 纯本地运行，后台静默（无窗口），可设开机自启。
- 自动去重、按应用名黑/白名单过滤，默认屏蔽微信自身以防回环。
- 中文 / emoji 正常透传。

> ⚠️ 这会把你的微信登录进腾讯的对话机器人通道。请自行评估并遵守微信相关条款，**使用风险自负**。

---

## 环境要求

- Windows 10 / 11
- [Node.js](https://nodejs.org/) ≥ 22（OpenClaw 需要）
- [Python](https://www.python.org/) ≥ 3.10

---

## 安装

### 1) 安装 OpenClaw 与微信通道

```bash
# 安装 OpenClaw 运行时
npm install -g openclaw

# 安装微信通道插件并扫码登录（按提示用手机微信扫码）
npx -y @tencent-weixin/openclaw-weixin-cli@latest install

# 让 Gateway 常驻并开机自启
openclaw gateway install
openclaw gateway start
```

> 如果上面的一键安装没有进入扫码，可手动执行：
> `openclaw plugins install @tencent-weixin/openclaw-weixin@latest` →
> `openclaw channels login --channel openclaw-weixin` → `openclaw gateway restart`

### 2) 获取本项目

```bash
git clone https://github.com/a03254/notify-claw.git
cd notify-claw
```

### 3) 创建 Python 虚拟环境并安装依赖

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

> 国内装 `winsdk` 若遇镜像 403，可换源：
> `.venv\Scripts\python.exe -m pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/`

### 4) 打开微信推送窗口（重要，见下文）

在微信里给那个 OpenClaw 机器人**发一句话**（如 `你好`）。

### 5) 验证 & 运行

```bat
REM 探测通知访问权限是否正常
.venv\Scripts\python.exe probe_notifications.py

REM 发一条测试消息到微信
start_forwarder.cmd selftest

REM 前台运行（调试，Ctrl+C 退出）
start_forwarder.cmd
```

### 6) 后台运行 + 开机自启

```bat
REM 双击或运行：注册为登录时静默启动
install_autostart.cmd

REM 立即在后台静默启动一次（无需重启）
wscript clawbot-forwarder.vbs
```

取消自启：运行 `uninstall_autostart.cmd`。

---

## ⚠️ 重要：微信推送有“会话窗口”

OpenClaw 微信通道本质是**对话机器人**：它只能在**你最近联系过它的会话窗口内**向你推送。

- **首次**必须由你主动给这个机器人发一条消息，才能开始收到推送。
- 若某天**突然收不到**通知，多半是窗口过期（日志里会出现 `sendMessage ret=-2` 或 `contextToken missing`）。
  **解决办法：在微信里再给机器人发一句话**，立即恢复。

这是该官方通道的机制限制，并非本工具的 bug。

---

## 配置 `config.json`

首次运行会自动生成 `config.json`（也可参考 `config.example.json`）。常用字段：

| 字段 | 说明 |
|---|---|
| `channel` | 通道 ID，固定 `openclaw-weixin` |
| `target` | 发送目标。`"auto"` = 自动识别“你自己”（从 OpenClaw 登录态读取）。也可填某个 `<id>@im.wechat` |
| `poll_interval_seconds` | 轮询通知的间隔（秒） |
| `forward_backlog_on_start` | 启动时是否转发已存在的通知（默认 `false`） |
| `dedup_window_seconds` | 相同内容在该时间窗内只发一次 |
| `max_body_chars` | 正文最大长度，超出截断 |
| `message_template` | 消息模板，占位符 `{app}` `{title}` `{body}` |
| `app_denylist` | 按应用名子串屏蔽（默认含微信/企业微信/OpenClaw，防回环） |
| `app_allowlist` | 非空时**只**转发命中这些名字的应用 |
| `send_retries` / `send_timeout_seconds` | 发送重试次数 / 单次超时 |
| `log_level` | 日志级别 |

改完配置需**重启**转发程序生效（`stop_forwarder.cmd` 后再 `wscript clawbot-forwarder.vbs`）。

---

## 命令

```bat
start_forwarder.cmd            REM 前台运行
start_forwarder.cmd dry        REM 只打印捕获到的通知，不真发
start_forwarder.cmd selftest   REM 发一条测试消息后退出
.venv\Scripts\python.exe forwarder.py whoami   REM 打印自动识别到的“你自己”的目标 ID
stop_forwarder.cmd             REM 停止后台运行
```

查看日志：`type forwarder.log`（或 `tail -f forwarder.log`）。
确认是否在运行：`netstat -ano | findstr 127.0.0.1:48999`（占用即在跑；该端口同时用作单实例锁）。

---

## 工作原理

1. **捕获**：WinRT `UserNotificationListener` 轮询操作中心里的 toast，取出 `应用名 / 标题 / 正文`。
   启动时只对已有通知做“种子”，不会把历史通知刷给你。
2. **过滤 / 去重**：按黑/白名单和内容去重窗。
3. **发送**：用 `node <openclaw 入口> message send --channel openclaw-weixin --target <id> --message <文本> --json`
   发送；中文/emoji 通过 argv 以 UTF-16 正确传递；发送在独立线程里做，带重试。
4. **单实例**：绑定本地端口 `48999` 作为锁，重复启动会自动退出，避免重复发送。

---

## 故障排查

| 现象 | 处理 |
|---|---|
| 微信收不到、日志 `ret=-2` / `contextToken missing` | 会话窗口过期 → 在微信给机器人再发一句话 |
| `notification access not granted` | 设置 → 隐私和安全性 → 通知，允许访问 |
| `Gateway not reachable` / `ECONNREFUSED` | `openclaw gateway start`（或 `restart`），`openclaw gateway status` 查看 |
| `no logged-in WeChat account found` | 先 `openclaw channels login --channel openclaw-weixin` 扫码登录 |
| 找不到 openclaw 入口 | 在 `config.json` 的 `openclaw_entry` 手填 `openclaw.mjs` 绝对路径 |
| 某应用通知没被转发 | 该应用可能不进操作中心，或被“专注助手”静音 |

---

## 卸载

```bat
stop_forwarder.cmd
uninstall_autostart.cmd
openclaw channels logout --channel openclaw-weixin   REM 退出微信（可选）
openclaw gateway uninstall                           REM 卸载 Gateway 服务（可选）
```

---

## License

[MIT](./LICENSE)
