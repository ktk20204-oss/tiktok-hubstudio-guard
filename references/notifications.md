# 飞书 / 微信 / 电话告警配置指南

[notifier.py](../scripts/notifier.py) 纯依赖 Python 标准库，支持同时向多个通道推送告警。在 `watch_config.json` 的 `notifications` 字段中按需启用即可。

---

## 1. 飞书群机器人（最推荐日常消息）

1. 在飞书新建一个值守群（例如“TikTok 投流告警群”）。
2. 群设置 -> 群机器人 -> 添加机器人 -> **自定义机器人**。
3. 复制 Webhook 地址填入 `notifications.feishu.webhook_url`。
4. **推荐开启签名校验**：在机器人安全设置勾选“签名校验”，把密钥填入 `notifications.feishu.secret`，脚本会自动计算 HMAC-SHA256 签名。

---

## 2. 微信通知（三选一或组合）

### 方式 A：企业微信群机器人（最稳、免个人号限制）
- 在企业微信群添加“群机器人”，复制 Webhook 填入 `notifications.wecom.webhook_url`，`enabled` 设为 `true`。

### 方式 B：PushPlus（推送到个人微信）
- 关注 PushPlus 获取 Token，填入 `notifications.pushplus.token`，`enabled` 设为 `true`。

### 方式 C：Server酱（推送到个人微信）
- 获取 SendKey 后填入 `notifications.serverchan.sendkey`，`enabled` 设为 `true`。

---

## 3. 自动打电话通知（达标关停 / 验证码异常时触发）

为避免深夜误骚扰，电话通道只在**重要事件**触发（如“达标执行关停”、“关停二次校验失败”、“遇到验证码/掉登录”），普通信息仅发飞书/微信文字。

### 方式 A：Spug 推送助手（个人最省事，一条 Webhook 拨号）
1. 在 Spug 推送助手配置好绑定手机号的电话通知模板，拿到推送 URL（及可选 `key`/`targets`）。
2. 在 `watch_config.json` 中启用 `spug_call`：
   ```json
   "spug_call": {
     "enabled": true,
     "webhook_url": "https://push.spug.cc/send/你的模板ID",
     "extra_params": {}
   }
   ```

### 方式 B：自定义语音网关 / 云函数（阿里云 / 腾讯云语音通知、飞书企业加急电话）
如果你已有阿里云/腾讯云语音通知网关或自建中转接口，使用 `custom_call_webhook`：
```json
"custom_call_webhook": {
  "enabled": true,
  "url": "https://your-gateway.example.com/voice-call",
  "method": "POST",
  "headers": {
    "Authorization": "Bearer YOUR_TOKEN"
  },
  "body_template": {
    "account": "{account}",
    "title": "{title}",
    "message": "{message}",
    "level": "{level}"
  }
}
```
模板中的 `{account}`、`{title}`、`{message}`、`{level}` 会被安全替换为实际内容（不会破坏 JSON 结构）。

---

## 4. 防刷屏冷却机制（`alert_cooldown_minutes`）

- 当某个账号遇到持续报错（如代理暂时断线、选择器暂时未找到）时，`alert_cooldown_minutes`（默认 `30` 分钟）内不会重复狂轰滥炸发消息/打电话。
- 一旦触发**达标并成功关停**，账号状态会变为 `completed_stopped`，后续轮询自动跳过该账号，直到你次日重新启用或修改目标。

---

## 5. 上线前测试命令

```powershell
# 只测文字渠道（飞书 / 微信）
python scripts/notifier.py --config watch_config.json --test

# 连同电话渠道一起实测（会真的拨打电话！）
python scripts/notifier.py --config watch_config.json --test-call
```
