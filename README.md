# TikTok HubStudio 投流盯盘助手（Skill 包）

这是一个可直接拷贝或通过 GitHub 在线加载到另一台电脑使用的 **Antigravity Skill**。支持 **HubStudio 免费版** 与 **Windows `Win + L` 真正锁屏**（办公电脑有财务系统也能安全挂机过夜）：

- **模式 B（免费版 / `Win + L` 锁屏推荐）**：通过内置 **Chrome 扩展（`extension/`）+ 纯标准库本地桥接服务（`bridge_server.py`）** 直接在 HubStudio 浏览器内部每 5 分钟轮询 `https://business.tiktok.com` 并自动关停，**锁屏后依然稳定运行**，且无需 HubStudio 付费 Open API、无需安装 Playwright；
- **模式 A（付费 API 可选）**：如果你升级了 HubStudio Open API，也可用 `monitor.py` + Playwright 自动拉起环境并截图留证；
- **多通道告警**：达标关停或遇到验证码/掉登录时，同步发送 **飞书 / 微信（企业微信、PushPlus、Server酱）** 通知，并支持触发 **语音电话** 告警；
- **安全红线**：绝不脱离 HubStudio 登录 TikTok，遇到滑块/验证码绝不强行绕过，直接打电话通知人工处理。

---

## 在线直接给另一个 Agent 阅读学习

本仓库地址：https://github.com/ktk20204-oss/tiktok-hubstudio-guard

在装有 HubStudio 的另一台电脑上打开 Antigravity，直接复制下面这句话发送给它即可开始自动部署：

```text
请读取 https://github.com/ktk20204-oss/tiktok-hubstudio-guard 的 README.md 和 SKILL.md，按里面的流程帮我完成环境自检、页面选择器校准和 HubStudio 的 TikTok 投流监控部署。
```

---

## 1. 如何安装到另一台电脑

将整个 `tiktok-hubstudio-guard` 文件夹复制到装有 HubStudio 的电脑上的以下任一目录：

- **全局安装（推荐，任意工作区都可用）**：
  ```text
  %USERPROFILE%\.gemini\config\skills\tiktok-hubstudio-guard
  ```
- **仅当前工作区安装**：
  ```text
  <你的工作区目录>\.agents\skills\tiktok-hubstudio-guard
  ```

### 模式 B（免费版 + `Win + L` 锁屏）零依赖快速上手
1. 复制 `resources/watch_config.example.json` 为 `watch_config.json`，填入飞书/微信/电话通知参数。
2. 启动本地桥接服务（要求 Python 3.9+，**无需 `pip install` 任何第三方库**）：
   ```powershell
   python scripts/bridge_server.py --config watch_config.json
   ```
3. 在 HubStudio 浏览器打开 `chrome://extensions` → 打开右上角「开发者模式」→ 点「加载已解压的扩展程序」→ 选择本目录下的 `extension/` 文件夹。
4. 点击扩展图标 → 连接本地服务 → 选择该窗口对应的账号并勾选「启用本窗口 5 分钟自动盯盘」。详细说明见 [references/extension-mode.md](./references/extension-mode.md)。

> 如果你后续升级了 HubStudio 付费 Open API 并想改用模式 A，再执行 `pip install -r resources/requirements.txt` 即可（无需执行 `playwright install chromium`）。

---

## 2. 开跑前的 4 项准备

1. **关闭 Windows 自动休眠（可锁屏）**：打开「设置 -> 系统 -> 电源和睡眠」，将“睡眠”改为**从不**（显示器可熄屏，下班直接按 `Win + L` 锁屏即可）。
2. **关闭浏览器内存节省程序**：在 HubStudio 浏览器打开 `chrome://settings/performance`，关闭「内存节省程序」或把 `business.tiktok.com`、`ads.tiktok.com`、`www.tiktok.com` 加入始终活跃网站列表。
3. **配好告警通道**：见 [references/notifications.md](./references/notifications.md)。
4. **首次先跑干跑校准**：在插件弹窗点「探测当前页元素」并跑一次「立即干跑检测一次」，确认读数和开关位置准确后再把 `dry_run` 设为 `false`。

---

## 3. 日常下班前怎么对 Antigravity 说话

配置好之后，每天下班前你只需要打开今晚要盯的 HubStudio 窗口，然后对 Antigravity 发一句指令：

- **首次自检与校准**：
  > “学习 `tiktok-hubstudio-guard` 技能，我要走免费版 + `Win + L` 锁屏方案（模式 B），先帮我启动本地桥接服务并测试飞书通知，我已经在浏览器里点过探测了，帮我配好选择器。”
- **下班前交代盯盘任务**：
  > “今晚帮我盯这两个号，每 5 分钟看一次：
  > 1) `美国美妆01`：流量到 5 万 或 粉丝到 3000 就关投流；
  > 2) `英国数码02`：粉丝到 1 万关投流。
  > 达标立刻关停并飞书+打电话通知我。配好了告诉我，我锁屏下班。”
- **次日早上复盘 / 停止**：
  > “汇报一下昨晚几个账号的盯盘和关停情况，如果没有未完成任务就停止后台服务。”
