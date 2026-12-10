from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def _post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    method: str = "POST",
    timeout: float = 15.0,
) -> tuple[bool, str]:
    req_headers = {"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url=url, data=body, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace")
            return 200 <= resp.status < 300, f"HTTP {resp.status}: {text[:300]}"
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="replace")
        return False, f"HTTP {exc.code}: {err_text[:300]}"
    except urllib.error.URLError as exc:
        return False, f"Network error: {exc.reason}"


def _feishu_sign(secret: str, timestamp: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def send_feishu(cfg: dict[str, Any], title: str, message: str, level: str = "info") -> tuple[bool, str]:
    webhook = str(cfg.get("webhook_url", "")).strip()
    if not webhook:
        return False, "feishu webhook_url is empty"

    color_map = {"info": "blue", "success": "green", "warning": "orange", "critical": "red"}
    template = color_map.get(level, "blue")

    payload: dict[str, Any] = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": title},
                "template": template,
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {"tag": "lark_md", "content": message},
                }
            ],
        },
    }
    secret = str(cfg.get("secret", "")).strip()
    if secret:
        ts = str(int(time.time()))
        payload["timestamp"] = ts
        payload["sign"] = _feishu_sign(secret, ts)

    ok, detail = _post_json(webhook, payload)
    if not ok:
        return False, detail
    try:
        parsed = json.loads(detail.split(": ", 1)[1])
        if parsed.get("code", 0) not in (0, None) or parsed.get("StatusCode", 0) not in (0, None):
            return False, f"Feishu rejected payload: {detail}"
    except (IndexError, ValueError):
        pass
    return True, detail


def send_wecom(cfg: dict[str, Any], title: str, message: str, level: str = "info") -> tuple[bool, str]:
    webhook = str(cfg.get("webhook_url", "")).strip()
    if not webhook:
        return False, "wecom webhook_url is empty"

    content = f"### {title}\n{message}"
    payload = {"msgtype": "markdown", "markdown": {"content": content}}
    ok, detail = _post_json(webhook, payload)
    if not ok:
        return False, detail
    try:
        parsed = json.loads(detail.split(": ", 1)[1])
        if parsed.get("errcode", 0) != 0:
            return False, f"WeCom error: {detail}"
    except (IndexError, ValueError):
        pass
    return True, detail


def send_pushplus(cfg: dict[str, Any], title: str, message: str) -> tuple[bool, str]:
    token = str(cfg.get("token", "")).strip()
    if not token:
        return False, "pushplus token is empty"
    payload = {
        "token": token,
        "title": title,
        "content": message.replace("\n", "<br>"),
        "template": "html",
    }
    return _post_json("https://www.pushplus.plus/send", payload)


def send_serverchan(cfg: dict[str, Any], title: str, message: str) -> tuple[bool, str]:
    sendkey = str(cfg.get("sendkey", "")).strip()
    if not sendkey:
        return False, "serverchan sendkey is empty"
    url = f"https://sctapi.ftqq.com/{sendkey}.send"
    payload = {"title": title, "desp": message}
    return _post_json(url, payload)


def send_spug_call(cfg: dict[str, Any], title: str, message: str) -> tuple[bool, str]:
    webhook = str(cfg.get("webhook_url", "")).strip()
    if not webhook:
        return False, "spug_call webhook_url is empty"
    payload: dict[str, Any] = {"title": title, "content": message}
    extra = cfg.get("extra_params")
    if isinstance(extra, dict):
        payload.update(extra)
    return _post_json(webhook, payload)


def _render_template(value: Any, vars_map: dict[str, str]) -> Any:
    if isinstance(value, str):
        rendered = value
        for k, v in vars_map.items():
            rendered = rendered.replace(f"{{{k}}}", v)
        return rendered
    if isinstance(value, dict):
        return {k: _render_template(v, vars_map) for k, v in value.items()}
    if isinstance(value, list):
        return [_render_template(item, vars_map) for item in value]
    return value


def send_custom_call_webhook(
    cfg: dict[str, Any],
    title: str,
    message: str,
    account: str,
    level: str,
) -> tuple[bool, str]:
    url = str(cfg.get("url", "")).strip()
    if not url:
        return False, "custom_call_webhook url is empty"
    method = str(cfg.get("method", "POST")).upper()
    headers = cfg.get("headers") if isinstance(cfg.get("headers"), dict) else {}
    template = cfg.get("body_template")
    if not isinstance(template, dict):
        template = {"account": "{account}", "title": "{title}", "message": "{message}", "level": "{level}"}

    payload = _render_template(
        template,
        {"title": title, "message": message, "account": account, "level": level},
    )
    return _post_json(url, payload, headers={str(k): str(v) for k, v in headers.items()}, method=method)


def notify_all(
    notify_cfg: dict[str, Any],
    title: str,
    message: str,
    level: str = "info",
    account: str = "",
    trigger_call: bool = False,
) -> dict[str, dict[str, Any]]:
    """Send notifications across all enabled channels without letting one failure block others."""
    results: dict[str, dict[str, Any]] = {}

    text_dispatchers = [
        ("feishu", lambda c: send_feishu(c, title, message, level)),
        ("wecom", lambda c: send_wecom(c, title, message, level)),
        ("pushplus", lambda c: send_pushplus(c, title, message)),
        ("serverchan", lambda c: send_serverchan(c, title, message)),
    ]
    call_dispatchers = [
        ("spug_call", lambda c: send_spug_call(c, title, message)),
        ("custom_call_webhook", lambda c: send_custom_call_webhook(c, title, message, account, level)),
    ]

    for name, fn in text_dispatchers:
        cfg = notify_cfg.get(name, {})
        if isinstance(cfg, dict) and cfg.get("enabled"):
            try:
                ok, detail = fn(cfg)
            except Exception as exc:
                ok, detail = False, f"Exception: {exc}"
            results[name] = {"ok": ok, "detail": detail}

    if trigger_call:
        for name, fn in call_dispatchers:
            cfg = notify_cfg.get(name, {})
            if isinstance(cfg, dict) and cfg.get("enabled"):
                try:
                    ok, detail = fn(cfg)
                except Exception as exc:
                    ok, detail = False, f"Exception: {exc}"
                results[name] = {"ok": ok, "detail": detail}

    return results


def _configure_utf8_stdio() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Test or send TikTok Guard notifications")
    parser.add_argument("--config", required=True, help="Path to watch_config.json")
    parser.add_argument("--test", action="store_true", help="Send a test alert to enabled text channels")
    parser.add_argument("--test-call", action="store_true", help="Also trigger enabled phone call channels")
    parser.add_argument("--title", default="[TikTok盯盘测试] 告警通道自检", help="Notification title")
    parser.add_argument(
        "--message",
        default="这是一条测试通知：TikTok HubStudio 投流盯盘通道工作正常。",
        help="Notification body",
    )
    args = parser.parse_args()

    cfg_path = Path(args.config)
    config = json.loads(cfg_path.read_text(encoding="utf-8"))
    notify_cfg = config.get("notifications", {})

    if not args.test and not args.test_call:
        parser.print_help()
        return 1

    res = notify_all(
        notify_cfg=notify_cfg,
        title=args.title,
        message=args.message,
        level="info",
        account="test-account",
        trigger_call=args.test_call,
    )
    print(json.dumps({"channels": res}, ensure_ascii=False, indent=2))
    if not res:
        print("Warning: no notification channels are enabled in config.", file=sys.stderr)
        return 0
    return 0 if all(item["ok"] for item in res.values()) else 2


if __name__ == "__main__":
    raise SystemExit(main())
