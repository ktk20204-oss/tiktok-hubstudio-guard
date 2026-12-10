# 模式 B：Chrome 扩展 + 本地桥接模式（免 HubStudio 付费 API / 支持 `Win + L` 锁屏）

当 HubStudio 为**免费版**（Local Open API 返回错误码 `26`），或者这台电脑上有财务系统等敏感信息、下班后**必须真正 `Win + L` 锁屏**时，请使用本模式。

## 为什么这套方案适合你的场景？
1. **0 费用、不碰付费接口**：完全不调用 HubStudio Open API，保留指纹、Cookie 和独立代理 IP。
2. **真 `Win + L` 锁屏依然稳定运行**：监控逻辑以 Manifest V3 扩展运行在 HubStudio 浏览器内部（通过 `chrome.alarms` 定时唤醒、刷新标签页、直接操作 DOM），**不依赖桌面画面与鼠标模拟**。
3. **免装 Playwright**：本地桥接服务 [bridge_server.py](../scripts/bridge_server.py) 仅使用 Python 3.9+ 标准库。
4. **照样“下班前一句话交代给 Antigravity”**：扩展每 5 分钟从本地 `http://127.0.0.1:8765` 读取最新 `watch_config.json` 并上报数据；Agent 改完配置后无需重启浏览器即热生效。

---

## 1. 首次安装步骤（约 3 分钟）

### 第 1 步：启动本地桥接服务
在 Skill 目录下准备好 `watch_config.json` 后运行：
```powershell
python scripts/bridge_server.py --config watch_config.json
```
服务默认监听 `http://127.0.0.1:8765`（只监听本机回环地址，不对外网开放）。

### 第 2 步：在 HubStudio 中加载扩展
在每一个需要盯盘的 HubStudio 浏览器窗口中：
1. 地址栏打开 `chrome://extensions`（若 HubStudio 支持团队全局插件导入，也可在插件中心统一加载 [extension/](../extension/manifest.json) 文件夹）。
2. 打开右上角 **开发者模式（Developer mode）**。
3. 点击 **加载已解压的扩展程序（Load unpacked）**，选择本 Skill 下的 `extension/` 文件夹。
4. 点击扩展图标打开弹窗：
   - 点 **「测试连接并拉取账号」**
   - 在下拉框选择该 HubStudio 窗口对应的账号名（须与 `watch_config.json` 中的 `account_name` 一致）
   - 勾选 **「启用本窗口 5 分钟自动盯盘（锁屏可用）」** 并点 **「保存设置」**。

### 第 3 步：防休眠设置（关键，确保整晚不中断）
1. **Windows 电源设置**：将「接通电源时，睡眠」设为 **从不**（显示器可以自动熄屏，电脑可以直接按 `Win + L` 锁屏）。
2. **浏览器内存节省设置**：在 HubStudio 浏览器打开 `chrome://settings/performance`，关闭 **内存节省程序（Memory Saver）**，或把以下域名加入「始终保持活跃的网站」：
   - `business.tiktok.com`
   - `ads.tiktok.com`
   - `www.tiktok.com`

---

## 2. 首次页面选择器校准（免 Playwright）

1. 在 HubStudio 窗口打开你要监控的 `business.tiktok.com` 页面（若看主页粉丝，先记录好 `profile_url`）。
2. 点击扩展弹窗里的 **「探测当前页元素」**。
3. 探测结果会自动保存到本地 `logs/last_inspect_latest.json`。
4. 让 Antigravity 读取 `logs/last_inspect_latest.json`，对照 [tiktok-business-selectors.md](./tiktok-business-selectors.md) 帮你把选择器写入 `watch_config.json`。
5. 点击扩展弹窗里的 **「立即干跑检测一次」**，核对读数无误后，将 `watch_config.json` 的 `dry_run` 改为 `false`。

---

## 3. 每日下班前流程

1. 手动打开今晚要盯盘的 1～N 个 HubStudio 窗口（确保每个窗口的扩展里已绑定对应账号并开启自动盯盘）。
2. 跟 Antigravity 说今晚的账号、流量/粉丝目标及逻辑（`any` 或 `all`），Antigravity 更新 `watch_config.json` 并确认 `bridge_server.py` 在后台运行。
3. **直接按 `Win + L` 锁屏下班**。达标、关停或遇验证码时，本地服务会同步发飞书/微信并触发语音电话。

---

## 4. 常见问题排查

| 现象 | 可能原因 | 解决方法 |
| :--- | :--- | :--- |
| 点击「测试连接」提示 `Failed to fetch` | `bridge_server.py` 未启动，或该环境代理把 `127.0.0.1` 也走远端代理 | 确认 `bridge_server.py` 已运行；在 HubStudio 代理设置中将 `127.0.0.1,localhost` 加入绕过代理列表 |
| 锁屏后超过 20 分钟收到「扩展心跳超时」告警 | Windows 进入了休眠，或浏览器窗口被关闭/标签页被系统休眠 | 检查电源计划是否关闭睡眠、浏览器是否关闭了内存节省程序 |
| 单页需要同时盯主页粉丝数 | 只打开了 `ad_page_url`，未配置 `profile_url` | 在 `watch_config.json` 填入 `profile_url` 并将 `followers.source` 设为 `"profile"`，扩展会自动在同窗口打开/复用主页标签页 |
