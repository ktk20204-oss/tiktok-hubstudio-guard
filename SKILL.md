---
name: tiktok-hubstudio-guard
description: >-
  Monitor TikTok ad delivery on business.tiktok.com inside HubStudio fingerprint
  browsers, poll traffic and follower metrics every 5 minutes, automatically pause
  ads when targets are reached, and send Feishu, WeChat, and phone call alerts.
  Supports BOTH Mode B (free HubStudio + Win+L lock-screen safe Chrome MV3
  extension + local Python bridge) and Mode A (paid HubStudio Open API +
  Playwright). Activate when the user asks to watch TikTok ad accounts, set
  before-leaving-work thresholds, calibrate page selectors, or manage the guard.
---

# TikTok HubStudio 投流盯盘与达标关停 Skill

本 Skill 用于让装有 **HubStudio 指纹浏览器** 的电脑上的 Antigravity Agent 接管日常盯盘工作：
接收用户下班前口头交代的账号与指标（流量、粉丝数等）→ 在不脱离 HubStudio 指纹与代理的前提下每 5 分钟轮询 `https://business.tiktok.com` → 达标后自动关闭投流并触发飞书 / 微信 / 电话告警。

---

## 两种运行模式（自动分流）

1. **模式 B（免费版 HubStudio / 需 `Win + L` 锁屏保护财务电脑 — 优先推荐）**
   - 组件：[extension/manifest.json](./extension/manifest.json)（内置浏览器扩展）+ [bridge_server.py](./scripts/bridge_server.py)（纯标准库本地桥接服务）。
   - 特点：**不需要 HubStudio 付费 Open API**、**不需要安装 Playwright**、**支持下班按 `Win + L` 真正锁屏**（扩展在浏览器内部通过 `chrome.alarms` 驱动，不依赖桌面画面与鼠标模拟）。
   - 详细指引：[extension-mode.md](./references/extension-mode.md)。
2. **模式 A（已升级 HubStudio Open API 付费套餐可选）**
   - 组件：[hubstudio_api.py](./scripts/hubstudio_api.py) + [monitor.py](./scripts/monitor.py) + [inspect_page.py](./scripts/inspect_page.py)。
   - 特点：由本地 Playwright 通过 CDP 自动拉起和接管环境窗口，适合已开通付费 API 的团队。

> **分流原则**：如果用户使用 HubStudio 免费版（`hubstudio_api.py --list` 返回错误码 `26`），或明确要求下班后必须 `Win + L` 锁屏保护财务系统，**立即采用模式 B**，切勿反复提示升级付费或让用户改用假锁屏。

---

## 核心红线（必须严格遵守）

1. **严禁脱离 HubStudio 登录 TikTok**
   - 绝不使用 Antigravity 内置浏览器、普通 Chrome 或无头新环境登录 `business.tiktok.com`。
   - 模式 B 运行在用户手动打开的 HubStudio 窗口内；模式 A 必须经 HubStudio Local API 获取 CDP 端口接管原有环境。
2. **严禁绕过验证码或登录风控**
   - 如果页面跳转到登录页或出现滑块/图片验证，脚本与扩展 **绝不能**尝试自动破解或绕过。
   - 必须立刻记录状态并发送高优先级告警及电话通知，等待用户人工介入。
3. **先干跑校验，再开启自动关停**
   - 新接入账号或首次校准页面选择器时，必须先在 `dry_run: true` 下完成单次检测，把读取到的指标数值与开关定位展示给用户确认。
   - 只有用户确认读数和开关定位准确后，才可将配置中的 `dry_run` 设为 `false`。
4. **禁止让 AI 每 5 分钟截图死循环盯盘**
   - 5 分钟轮询必须由本地扩展（模式 B）或守护进程（模式 A）承担；Agent 负责解析用户口头指令、校准选择器、维护 `watch_config.json`、启停本地服务与次日复盘。

---

## 目录与文件索引

- 安装说明：[README.md](./README.md)
- 模式 B（扩展 + 锁屏方案）手册：[extension-mode.md](./references/extension-mode.md)
- 模式 A（HubStudio API）参考：[hubstudio-api.md](./references/hubstudio-api.md)
- 页面选择器与数值校准：[tiktok-business-selectors.md](./references/tiktok-business-selectors.md)
- 飞书 / 微信 / 电话告警配置：[notifications.md](./references/notifications.md)
- 依赖清单（仅模式 A 需要）：[requirements.txt](./resources/requirements.txt)
- 配置模板：[watch_config.example.json](./resources/watch_config.example.json)
- 浏览器扩展入口（模式 B）：[manifest.json](./extension/manifest.json)
- 本地桥接服务（模式 B，纯标准库）：[bridge_server.py](./scripts/bridge_server.py)
- 通知发送脚本（纯标准库）：[notifier.py](./scripts/notifier.py)
- HubStudio 控制脚本（模式 A）：[hubstudio_api.py](./scripts/hubstudio_api.py)
- 页面探测脚本（模式 A）：[inspect_page.py](./scripts/inspect_page.py)
- 5 分钟轮询进程（模式 A）：[monitor.py](./scripts/monitor.py)

---

## 标准操作流程（SOP）

### Workflow 1：首次部署与模式判定

1. 检查 Python（需 3.9+）是否可用：
   ```powershell
   python --version
   ```
2. 提醒用户做好防休眠设置：
   - Windows 电源计划设为「从不自动睡眠/休眠」（显示器可关闭，电脑可按 `Win + L` 锁屏）。
   - 若走模式 B，同时提醒用户在 HubStudio 浏览器 `chrome://settings/performance` 关闭「内存节省程序」（或将 `business.tiktok.com`、`ads.tiktok.com`、`www.tiktok.com` 加入始终活跃列表）。
3. 复制 [watch_config.example.json](./resources/watch_config.example.json) 为 `watch_config.json`。
4. 测试通知通道（先测文字，按需测电话）：
   ```powershell
   python scripts/notifier.py --config watch_config.json --test
   python scripts/notifier.py --config watch_config.json --test-call
   ```
5. 判定运行模式：
   - 若用户要求免费版或需 `Win + L` 锁屏（或 `hubstudio_api.py --list` 返回错误码 `26`），直接启用 **模式 B**：启动 `python scripts/bridge_server.py --config watch_config.json`，并按 [extension-mode.md](./references/extension-mode.md) 引导用户在 HubStudio 中加载 `extension/` 文件夹。
   - 若用户已开通 HubStudio Open API 且确认无需锁屏依赖，可按模式 A 安装 `pip install -r resources/requirements.txt`。

---

### Workflow 2：首次页面选择器校准

针对 `business.tiktok.com` 不同语言、版本或账户视图，先校准一次 CSS/XPath 选择器：

- **模式 B（浏览器扩展）**：
  1. 让用户在 HubStudio 窗口打开目标投放页面，点击扩展弹窗里的 **「探测当前页元素」**。
  2. 读取扩展上报保存的 `logs/last_inspect_latest.json`，对照 [tiktok-business-selectors.md](./references/tiktok-business-selectors.md) 挑选稳定选择器写入 `watch_config.json`（注意 `dry_run` 保持 `true`）。
  3. 让用户在扩展弹窗点击 **「立即干跑检测一次」**，核对 `logs/state.json` 或弹窗显示的读数无误后，再将 `dry_run` 改为 `false`。
- **模式 A（Paid Open API）**：
  1. 运行 `python scripts/inspect_page.py --container-code <containerCode>` 导出节点与截图。
  2. 写入 `watch_config.json` 后运行 `python scripts/monitor.py --config watch_config.json --once --dry-run --account "<account_name>"` 核对，再开启 `dry_run: false`。

---

### Workflow 3：每日下班前接单与启动盯盘

当用户在下班前发来类似“今晚帮我盯 A 账号（流量到 5 万或粉丝到 3000 关停）和 B 账号（粉丝到 1 万关停）”的消息时：

1. **提取任务要素**（若缺少关键阈值或“任一达标/全部达标”，简短确认）：
   - 账号名（对应 `watch_config.json` 的 `account_name`）
   - 监控指标与阈值（如 `traffic >= 50000`、`followers >= 3000`）
   - 组合逻辑：`match_mode` 为 `"any"`（任一达标即关，默认推荐）或 `"all"`（全部达标才关）
2. **更新 `watch_config.json`**：
   - 将今晚需要监控的账号 `enabled` 设为 `true`，更新对应指标 `target` 和 `match_mode`；不需要监控的账号设 `enabled: false`。
   - 若某账号昨晚曾标记为 `completed_stopped`，提醒或协助重置其 `logs/state.json` 状态以便今晚重新盯盘。
3. **确认后台服务在运行**：
   - **模式 B**：确认 `python scripts/bridge_server.py --config watch_config.json` 在后台运行（确保不存在残留的 `logs/STOP` 文件）；提醒用户今晚要盯的 HubStudio 窗口保持打开且插件已绑定对应账号，配置会自动热生效，然后即可 **`Win + L` 锁屏下班**。
   - **模式 A**：通过 `hubstudio_api.py --list` 确认 `containerCode`，确保 `monitor.py` 在后台运行（支持热重载）。
4. **向用户回执确认**：
   列出已加入今晚监控的账号、目标阈值、达标逻辑（`any`/`all`）、`dry_run` 状态及已启用的告警渠道（飞书/微信/电话）。

---

### Workflow 4：运行中巡检、优雅停止与次日复盘

1. **查看实时状态**：读取 `logs/state.json`（每个账号的最新读数、状态 `watching` / `completed_stopped` / `blocked_auth_or_captcha` / `error`、最近检查时间与心跳时间）以及 `logs/monitor.log` 末尾日志。
2. **临时改阈值或增减账号**：直接修改 `watch_config.json` 保存即可，下一轮轮询（5 分钟内）自动热生效。
3. **优雅停止后台服务**：在 `logs/` 目录下创建空文件 `STOP`（即 `logs/STOP`），`bridge_server.py` / `monitor.py` 会自动安全退出；下次启动前记得删除该文件。
4. **次日复盘**：读取 `logs/state.json` 与 `logs/monitor.log`（及模式 A 的 `logs/screenshots/`），向用户汇报昨晚关停时间、触发指标、通知送达情况及异常记录。
