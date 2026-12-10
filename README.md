# TikTok HubStudio 投流盯盘助手（Skill 包）

这是一个可直接拷贝或通过 GitHub 在线加载到另一台电脑使用的 **Antigravity Skill**。部署完成后，那台电脑上的 Antigravity Agent 会自动掌握以下能力：

- 通过 **HubStudio Local Open API** 接管已登录 `https://business.tiktok.com` 的指纹浏览器环境（保留原有指纹、代理和 Cookie，不触发异地/新设备风控）；
- 按用户下班前口头交代的账号与阈值，启动后台 Python 守护进程每 **5 分钟**（带随机抖动）轮询流量与粉丝数；
- 达标后自动点击关闭投流并保留**关停前/后截图**；
- 同步发送 **飞书 / 微信（企业微信、PushPlus、Server酱）** 通知，并支持触发 **语音电话** 告警；
- 遇到验证码或掉登录时**绝不强行绕过**，立即截图并发电话通知人工处理。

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

安装后在该电脑安装 Python 依赖（要求 Python 3.9+）：

```powershell
cd <你的skill目录>\tiktok-hubstudio-guard
pip install -r resources/requirements.txt
```

> **提示**：不需要执行 `playwright install chromium`，因为脚本通过 CDP 直接连接 HubStudio 自带的浏览器进程。

---

## 2. 开跑前的 4 项准备

1. **关闭 Windows 自动休眠**：打开「设置 -> 系统 -> 电源和睡眠」，将“睡眠”改为**从不**（显示器可以自动熄屏，但主机必须保持唤醒）。
2. **打开 HubStudio 并开启 Local API**：确保 HubStudio 客户端保持登录运行，API 地址默认为 `http://127.0.0.1:6873/api/v1`。
3. **准备配置文件**：把 `resources/watch_config.example.json` 复制一份命名为 `watch_config.json`，填入你的通知通道 Webhook（飞书 / 微信 / Spug 电话等）。详细说明见 [references/notifications.md](./references/notifications.md)。
4. **首次校准一次页面元素**：先让 Agent 跑一次干跑模式（`--dry-run --once`）确认读数与开关位置无误，再开启正式自动关停。

---

## 3. 日常下班前怎么对 Antigravity 说话

配置好之后，每天下班前你只需要像下面这样对那台电脑上的 Antigravity 发指令即可：

- **首次自检与校准**：
  > “学习 `tiktok-hubstudio-guard` 技能，先帮我检查 HubStudio 环境列表和飞书通知是否正常，然后干跑测试一下 `美国美妆01` 这个环境。”
- **下班前交代盯盘任务**：
  > “今晚帮我盯这两个号，每 5 分钟看一次：
  > 1) `美国美妆01`：流量到 5 万 或 粉丝到 3000 就关投流；
  > 2) `英国数码02`：粉丝到 1 万关投流。
  > 达标立刻关停并飞书+打电话通知我。”
- **次日早上复盘 / 停止**：
  > “汇报一下昨晚几个账号的盯盘和关停情况，如果没有未完成任务就停止监控脚本。”
