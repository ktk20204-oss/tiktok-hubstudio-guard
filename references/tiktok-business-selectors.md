# `business.tiktok.com` 选择器校准与数值解析指南

由于 TikTok Business Center / Ads Manager 页面会随语言（中文/英文）和界面改版变化，新账号首次上线前必须用 [inspect_page.py](../scripts/inspect_page.py) 探测页面节点，再填写 `watch_config.json`。

---

## 1. 两种页面布局模式

### 模式 A：单页模式（指标与关闭开关在同一页）
适合流量（展示/曝光/点击/消耗）和新增关注（或转化粉丝）都在 Ads Manager 同一张报表里展示的场景：
- 配置 `ad_page_url`（如 `https://business.tiktok.com/...` 或关联的 `https://ads.tiktok.com/...`）。
- `profile_url` 留空 `""`。
- `metrics.traffic.source` 与 `metrics.followers.source` 都填 `"ad_page"`。

### 模式 B：双页联动模式（投放页关停 + 主页读总粉丝数）
适合你在 `business.tiktok.com` / Ads Manager 投流，但想盯 **TikTok 账号主页实时总粉丝数** 的场景：
- `ad_page_url` 填广告投放后台页面（用于读取流量或执行关闭投流开关）。
- `profile_url` 填 TikTok 账号主页（如 `https://www.tiktok.com/@your_handle`）。
- 在同一个 HubStudio 指纹浏览器里，`monitor.py` 会自动维护两个标签页：`metrics.followers.source` 设为 `"profile"`，其余指标设为 `"ad_page"`。

---

## 2. 使用 `inspect_page.py` 快速定位选择器

1. 先在 HubStudio 打开目标环境，切到你想盯盘的具体视图（建议提前筛选好目标广告计划或日期范围为“今天”）。
2. 运行：
   ```powershell
   python scripts/inspect_page.py --container-code <containerCode>
   ```
3. 脚本会输出：
   - `switches`：页面上所有开关（`[role="switch"]`、`input[type="checkbox"]`、含 pause/stop/关闭/暂停 的按钮），带 `aria-checked`、文本与建议选择器；
   - `metric_candidates`：页面中带数字/K/M/万的节点及其邻近表头文字；
   - 同时在 `logs/screenshots/` 保存一张当前页面截图，方便核对位置。

**选择器编写建议**：
- 优先使用稳定属性：`[data-e2e="followers-count"]`、`[data-testid="..."]`、或表头/行关键字定位的 XPath，例如：
  - `xpath=//tr[contains(., 'Campaign_A')]//span[@role='switch']`
  - `xpath=//strong[@data-e2e='followers-count']`
- 尽量避免依赖哈希随机类名（如 `.css-1a2b3c4`），界面一更新就容易失效。

---

## 3. 数值归一化解析规则

[monitor.py](../scripts/monitor.py) 内置 `parse_metric_number()`，会自动处理以下常见格式：

| 页面原文 | 解析后数值 | 说明 |
| :--- | :--- | :--- |
| `12,345` | `12345.0` | 自动移除千分位逗号 |
| `1.5K` / `1.5k` | `1500.0` | 自动乘以 `1000` |
| `2.3M` | `2300000.0` | 自动乘以 `1000000` |
| `1.2万` | `12000.0` | 自动乘以 `10000` |
| `$128.50` | `128.5` | 自动去除常见货币符号 |

如果目标单元格包含多余文字（例如 `"粉丝 3,240 人"` 或 `"3.2K (↑12%)"`），可在对应指标下配置 `regex`，用正则第 1 个捕获组精准提取数字，例如：
```json
"regex": "([0-9.,]+\\s*[KMBkmb万亿]?)"
```

---

## 4. 安全关停校验（防止反向误开启！）

网页上的投流开关通常是**拨动开关（Toggle）**，如果已经处于关闭状态再点一次，反而会把它重新打开！因此 `stop_action` 必须遵循以下保护逻辑：

1. **点击前状态检查**：
   - 在 `stop_action` 中配置 `stopped_check_selector`、`stopped_attribute`（如 `"aria-checked"` 或 `"text"`）与 `stopped_value`（如 `"false"` 或 `"Paused"`）。
   - 如果读取到当前已经是关闭状态，`monitor.py` 会**跳过点击**，只记录状态并通知用户“目标已处于关闭状态”。
2. **点击前/后截图留证**：
   - 执行点击前自动保存 `before_stop_*.png`。
   - 点击 `toggle_selector`（若存在二次确认弹窗则再点击 `confirm_selector`），等待 `wait_after_click_seconds`（默认 `3` 秒）。
   - 再次校验是否已变为关闭状态并保存 `after_stop_*.png`；若校验未生效，立刻发告警+打电话要求人工复核。

---

## 5. 验证码与登录失效处理原则

当页面 URL 包含 `login` / `passport` / `verify` / `captcha`，或页面出现以下关键词时：
- `drag the slider` / `verify to continue` / `captcha`
- `滑动验证` / `安全验证` / `请登录` / `账号已退出`

`monitor.py` **绝不尝试自动过验证**，而是立即截图并发送高优先级告警（可触发电话），把账号标记为 `blocked_auth_or_captcha` 等待用户处理。用户在 HubStudio 人工过完验证后，在 `watch_config.json` 或 `logs/state.json` 重置状态即可恢复。
