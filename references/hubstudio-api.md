# HubStudio Local Open API 参考说明

本文档说明 [hubstudio_api.py](../scripts/hubstudio_api.py) 与 [monitor.py](../scripts/monitor.py) 如何通过 HubStudio 本地开放接口接管指纹浏览器。

## 1. 默认服务地址与前提

- **Base URL**: `http://127.0.0.1:6873/api/v1`
- **前提条件**:
  1. HubStudio 客户端已启动并登录团队账号。
  2. HubStudio 设置中已开启 Local API 服务（默认监听 `127.0.0.1:6873`；如端口有调整，在 `watch_config.json` 的 `hubstudio.base_url` 中同步修改）。

---

## 2. 核心接口一览

### ① 获取环境列表：`POST /api/v1/env/list`
用于根据账号名或备注查找对应的 `containerCode`（环境唯一 ID）。

请求示例：
```json
{
  "current": 1,
  "size": 50
}
```
关键返回字段：
- `containerCode`：环境编号（后续启动、查询、关闭都依赖此字段）
- `containerName` / `remark`：环境名称与备注

### ② 批量查询浏览器状态：`POST /api/v1/browser/all-browser-status`
用于检查某个环境是否已在运行，避免重复启动。

请求示例：
```json
{
  "containerCodes": ["1937102286"]
}
```

### ③ 启动环境并获取调试端口：`POST /api/v1/browser/start`
请求示例：
```json
{
  "containerCode": "1937102286",
  "isHeadless": false,
  "shouldCloseTabsOnOpen": false
}
```
关键返回字段（随客户端版本可能位于 `data` 顶层或嵌套字段中）：
- `debuggingPort`：本地 CDP 调试端口（如 `54321`）
- `ws` / `http`：WebSocket 或 HTTP 调试地址（例如 `http://127.0.0.1:54321`）

### ④ 关闭环境：`GET` / `POST /api/v1/browser/stop`
- `POST` JSON: `{"containerCode": "1937102286"}`
- **注意**：5 分钟轮询盯盘期间**不要每轮关闭浏览器**！保持环境常驻并复用标签页刷新数据，既省时间又避免频繁冷启动触发风控。

---

## 3. Playwright CDP 接管策略

拿到 `debuggingPort` 后，使用 Playwright 的 `connect_over_cdp` 接入：

```python
browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
context = browser.contexts[0]
```

**复用标签页原则**：
1. 遍历 `context.pages`，优先查找域名/路径已经匹配 `ad_page_url` 或 `profile_url` 的标签页，避免每 5 分钟新开一个标签页把内存撑爆。
2. 只有在当前没有任何匹配标签页时，才新建标签页打开目标 URL。
3. 每次断开的是 Python 的 CDP 客户端连接，不要关闭浏览器进程本身。

---

## 4. 常见故障排查

| 现象 | 可能原因 | 处理方式 |
| :--- | :--- | :--- |
| 连接 `127.0.0.1:6873` 拒绝连接 | HubStudio 未启动或未开启 Local API | 打开 HubStudio 客户端，检查开放 API 设置与端口号 |
| `/browser/start` 返回成功但无 `debuggingPort` | 客户端版本差异或环境正在启动中 | 先用 `hubstudio_api.py --status <code >` 复查，必要时查看完整返回 JSON |
| 启动后网页打不开或超时 | 该环境绑定的代理 IP 离线 | 检查 HubStudio 环境代理状态，确认后重试 |
| 凌晨后日志长时间无记录 | Windows 自动进入睡眠/休眠 | 将系统电源计划「睡眠」设为「从不」 |
