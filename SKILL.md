---
name: tiktok-hubstudio-guard
description: >-
  Monitor TikTok ad delivery on business.tiktok.com via HubStudio fingerprint
  browser Local Open API, poll traffic and follower metrics every 5 minutes,
  automatically pause ads when targets are reached, and send Feishu, WeChat,
  and phone call alerts. Activate when the user asks to watch TikTok ad
  accounts, set before-leaving-work traffic/follower stop thresholds, inspect
  HubStudio TikTok pages, or manage the overnight ad-guard daemon.
---

# TikTok HubStudio 投流盯盘与达标关停 Skill

本 Skill 用于让另一台装有 **HubStudio 指纹浏览器** 的电脑上的 Antigravity Agent 快速接管日常盯盘工作：
接收用户下班前口头交代的账号与指标（流量、粉丝数等）→ 通过 HubStudio Local API 挂载对应浏览器环境 → 启动后台守护进程每 5 分钟轮询 `https://business.tiktok.com` → 达标后自动关闭投流并触发飞书/微信/电话告警。

---

## 核心红线（必须严格遵守）

1. **严禁脱离 HubStudio 登录 TikTok**
   - 绝不使用内置浏览器、普通 Chrome 或无头新环境登录 `business.tiktok.com`。
   - 所有操作必须通过 [hubstudio_api.py](./scripts/hubstudio_api.py) 获取指定环境的 CDP 调试端口并接管原有浏览器会话，完整保留指纹、代理 IP 与登录态。
2. **严禁绕过验证码或登录风控**
   - 如果页面跳转到登录页或出现滑块/图片验证，脚本与 Agent **绝不能**尝试自动破解或绕过。
   - 必须立刻截图留证、记录状态，并发送高优先级告警及电话通知，等待用户人工介入。
3. **先干跑校验，再开启自动关停**
   - 新接入账号或首次校准页面选择器时，必须先运行 `--dry-run --once`，把读取到的指标数值与开关定位截图展示给用户确认。
   - 只有用户确认读数和开关定位准确后，才可将配置中的 `dry_run` 设为 `false`。
4. **禁止让 AI 每 5 分钟截图死循环盯盘**
   - 5 分钟轮询必须由本地守护进程 [monitor.py](./scripts/monitor.py) 后台执行，避免长周期轮询消耗模型额度或中断。
   - Agent 负责：解析用户口头指令、匹配 `containerCode`、维护 `watch_config.json`、启停监控进程与排查异常。

---

## 目录与文件索引

- 安装说明：[README.md](./README.md)
- HubStudio API 参考：[hubstudio-api.md](./references/hubstudio-api.md)
- 页面选择器与数值校准：[tiktok-business-selectors.md](./references/tiktok-business-selectors.md)
- 飞书 / 微信 / 电话告警配置：[notifications.md](./references/notifications.md)
- 依赖清单：[requirements.txt](./resources/requirements.txt)
- 配置模板：[watch_config.example.json](./resources/watch_config.example.json)
- HubStudio 控制脚本：[hubstudio_api.py](./scripts/hubstudio_api.py)
- 通知发送脚本：[notifier.py](./scripts/notifier.py)
- 页面元素探测脚本：[inspect_page.py](./scripts/inspect_page.py)
- 5 分钟轮询守护进程：[monitor.py](./scripts/monitor.py)

---

## 标准操作流程（SOP）

### Workflow 1：首次部署与环境自检

当在新电脑首次使用本 Skill 时执行：

1. 检查 Python（需 3.9+）与 Playwright 是否就绪：
   ```powershell
   python --version
   python -c "import playwright; print('ok')"
   ```
   若未安装 Playwright，执行：
   ```powershell
   pip install -r resources/requirements.txt
   ```
   （无需执行 `playwright install chromium`，脚本通过 CDP 连接 HubStudio 内置浏览器内核。）
2. 提醒用户将 Windows 电源计划设为「从不自动睡眠/休眠」（可关闭显示器，但主机不能休眠）。
3. 复制 [watch_config.example.json](./resources/watch_config.example.json) 为 `watch_config.json`（建议放在 Skill 根目录或当前工作区目录，并在运行命令时用 `--config` 明确指定路径）。
4. 验证 HubStudio 客户端已登录且开启 Local Open API（默认 `http://127.0.0.1:6873/api/v1`）：
   ```powershell
   python scripts/hubstudio_api.py --list
   ```
5. 验证通知通道（先测文字通知，按需再测电话）：
   ```powershell
   python scripts/notifier.py --config watch_config.json --test
   python scripts/notifier.py --config watch_config.json --test-call
   ```

---

### Workflow 2：首次页面选择器校准

针对 `business.tiktok.com` 不同语言、版本或账户视图，先校准一次 CSS/XPath 选择器：

1. 先让用户在 HubStudio 中打开目标环境，并停留到要监控的投放页面（如 Ads Manager 列表或商务中心投放页）；若粉丝数需在账号主页查看，可再记录 `profile_url`。
2. 运行探测脚本导出当前页面的开关候选节点、数值候选节点和截图：
   ```powershell
   python scripts/inspect_page.py --container-code <containerCode>
   ```
   如需自动跳转到指定 URL 再探测，可加 `--url "https://business.tiktok.com/..."`。
3. 对照 [tiktok-business-selectors.md](./references/tiktok-business-selectors.md) 与探测输出的 JSON/截图，挑选稳定的选择器填入 `watch_config.json` 中对应账号的：
   - `metrics.traffic.selector` / `metrics.followers.selector`
   - `stop_action.toggle_selector`、`confirm_selector`、`stopped_check_selector`
4. 执行单次干跑（不点击关闭）：
   ```powershell
   python scripts/monitor.py --config watch_config.json --once --dry-run --account "<account_name>"
   ```
5. 检查 `logs/state.json` 和 `logs/screenshots/`，向用户汇报读到的真实数值和将要点击的开关位置，确认无误后再把该账号（或全局）的 `dry_run` 设为 `false`。

---

### Workflow 3：每日下班前接单与启动盯盘

当用户在下班前发来类似“今晚帮我盯 A 账号（流量到 5 万或粉丝到 3000 关停）和 B 账号（粉丝到 1 万关停）”的消息时：

1. **提取任务要素**（若用户缺少关键信息如具体阈值或“任一达标/全部达标”，用简短提问确认）：
   - 账号名 / 环境备注名
   - 监控指标与阈值（如 `traffic >= 50000`、`followers >= 3000`）
   - 组合逻辑：`match_mode` 为 `"any"`（任一达标即关，默认推荐）或 `"all"`（全部达标才关）
2. **映射 HubStudio `containerCode`**：
   ```powershell
   python scripts/hubstudio_api.py --list --search "<账号关键字>"
   ```
3. **更新 `watch_config.json`**：
   - 将今晚需要监控的账号 `enabled` 设为 `true`，更新对应指标 `target` 和 `match_mode`；不需要监控的旧账号设 `enabled: false`。
   - 确认 `poll_interval_seconds` 为 `300`（5 分钟），`poll_jitter_seconds` 为 `30`。
4. **启动或热重载守护进程**：
   - 若 `monitor.py` 尚未在后台运行，使用工具启动后台守护进程（并确保工作目录固定，不存在残留的 `logs/STOP` 文件）：
     ```powershell
     python scripts/monitor.py --config watch_config.json
     ```
   - 若 `monitor.py` 已在运行，`monitor.py` 会在下一个 5 分钟周期自动热重载 `watch_config.json`，无需重启进程；如需立刻验证新配置生效，可查看 `logs/monitor.log`。
5. **向用户回执确认**：
   列出已加入今晚监控的账号、`containerCode`、目标阈值、达标逻辑（`any`/`all`）、`dry_run` 状态及已启用的告警渠道（飞书/微信/电话）。

---

### Workflow 4：运行中巡检、优雅停止与次日复盘

1. **查看实时状态**：读取 `logs/state.json`（每个账号的最新读数、状态 `watching` / `completed_stopped` / `blocked_auth_or_captcha` / `error`、最近检查时间、截图路径）以及 `logs/monitor.log` 末尾日志。
2. **临时改阈值或增减账号**：直接修改 `watch_config.json` 保存即可，下一轮轮询自动生效；若某个已关停账号需要重新监控，只需改完配置后把 `logs/state.json` 里对应账号重置或修改 `enabled`。
3. **优雅停止监控**：在 `logs/` 目录下创建空文件 `STOP`（即 `logs/STOP`），`monitor.py` 会在 1 秒内清理退出；下次启动前删除该文件（或启动脚本会自动提示清理）。
4. **次日复盘**：读取 `logs/state.json` 与 `logs/screenshots/` 下的关停前后对比截图，向用户汇报昨晚关停时间、触发指标、通知送达情况及异常记录。
