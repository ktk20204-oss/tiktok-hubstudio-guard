from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from notifier import notify_all


def _configure_utf8_stdio() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _safe_slug(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_\u4e00-\u9fff-]+", "_", name).strip("_")
    return slug or "account"


class BridgeContext:
    """Shared thread-safe configuration, state persistence, and logging for the extension bridge."""

    def __init__(self, cfg_path: Path) -> None:
        self.cfg_path = cfg_path
        self.lock = threading.Lock()
        self.started_ts = time.time()
        initial = self.load_config()
        self.logs_dir = self.resolve_logs_dir(initial)
        self.state_path = self.logs_dir / "state.json"
        self.stop_flag = self.logs_dir / "STOP"
        self.logger = self._setup_logger(self.logs_dir)
        self.state = self._load_state()

    def resolve_logs_dir(self, cfg: dict[str, Any]) -> Path:
        raw = Path(cfg.get("logs_dir", "./logs"))
        return raw if raw.is_absolute() else (self.cfg_path.parent / raw)

    def _setup_logger(self, logs_dir: Path) -> logging.Logger:
        logs_dir.mkdir(parents=True, exist_ok=True)
        logger = logging.getLogger("tiktok_guard_bridge")
        logger.setLevel(logging.INFO)
        logger.handlers.clear()
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        fh = logging.FileHandler(logs_dir / "monitor.log", encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(sh)
        logger.addHandler(fh)
        return logger

    def load_config(self) -> dict[str, Any]:
        return json.loads(self.cfg_path.read_text(encoding="utf-8"))

    def _load_state(self) -> dict[str, Any]:
        if self.state_path.exists():
            try:
                loaded = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    loaded.setdefault("accounts", {})
                    return loaded
            except (OSError, json.JSONDecodeError):
                pass
        return {"updated_at": None, "accounts": {}}

    def save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state["updated_at"] = _now_iso()
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_path)

    def get_account_state(self, key: str) -> dict[str, Any]:
        accounts = self.state.setdefault("accounts", {})
        entry = accounts.get(key)
        if not isinstance(entry, dict):
            entry = {
                "status": "watching",
                "last_checked_at": None,
                "last_heartbeat_ts": 0.0,
                "last_metrics": {},
                "last_alert_ts": 0.0,
                "last_error": None,
                "screenshots": [],
            }
            accounts[key] = entry
        return entry

    def find_state_key(self, cfg: dict[str, Any], account_name: str, container_code: str = "") -> str:
        code = str(container_code or "").strip()
        if not code:
            for a in cfg.get("accounts", []):
                if isinstance(a, dict) and str(a.get("account_name", "")) == account_name:
                    code = str(a.get("container_code") or "extension")
                    break
        code = code or "extension"
        return f"{code}::{account_name}"


def _should_send_alert(acct_state: dict[str, Any], cooldown_minutes: float) -> bool:
    last_ts = float(acct_state.get("last_alert_ts") or 0.0)
    return (time.time() - last_ts) >= cooldown_minutes * 60.0


def _format_hits(hits: Any, metrics: Any) -> str:
    if isinstance(hits, list) and hits:
        return "\n".join(f"- {h}" for h in hits)
    if isinstance(metrics, dict) and metrics:
        lines = []
        for v in metrics.values():
            if isinstance(v, dict):
                lines.append(f"- {v.get('label', '')}: {v.get('actual')} / {v.get('target')}")
        if lines:
            return "\n".join(lines)
    return "- (无详细指标)"


def make_handler(ctx: BridgeContext) -> type[BaseHTTPRequestHandler]:
    class BridgeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Suppress noisy default stderr HTTP access logs; monitor.log records meaningful events
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Guard-Token")
            self.end_headers()
            self.wfile.write(raw)

        def _check_auth(self, cfg: dict[str, Any]) -> bool:
            expected = str(cfg.get("bridge", {}).get("auth_token", "")).strip()
            if not expected:
                return True
            got = str(self.headers.get("X-Guard-Token", "")).strip()
            if got != expected:
                self._send_json(401, {"ok": False, "error": "Invalid or missing X-Guard-Token"})
                return False
            return True

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            parsed = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("JSON body must be an object")
            return parsed

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Guard-Token")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            try:
                cfg = ctx.load_config()
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"Failed to read watch_config.json: {exc}"})
                return

            if not self._check_auth(cfg):
                return

            if parsed.path == "/health":
                enabled_names = [
                    str(a.get("account_name"))
                    for a in cfg.get("accounts", [])
                    if isinstance(a, dict) and a.get("enabled")
                ]
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "mode": "extension_bridge",
                        "time": _now_iso(),
                        "enabled_accounts": enabled_names,
                    },
                )
                return

            if parsed.path == "/config":
                qs = parse_qs(parsed.query)
                req_name = (qs.get("account") or [""])[0].strip()
                accounts = [a for a in cfg.get("accounts", []) if isinstance(a, dict)]
                account_names = [str(a.get("account_name", "")) for a in accounts if a.get("account_name")]

                matched = None
                if req_name:
                    for a in accounts:
                        if str(a.get("account_name", "")).strip() == req_name:
                            matched = a
                            break

                acct_state = None
                if matched:
                    with ctx.lock:
                        key = ctx.find_state_key(cfg, req_name, str(matched.get("container_code", "")))
                        acct_state = ctx.get_account_state(key)

                self._send_json(
                    200,
                    {
                        "ok": True,
                        "account_names": account_names,
                        "global": {
                            "poll_interval_seconds": cfg.get("poll_interval_seconds", 300),
                            "dry_run": bool(cfg.get("dry_run", True)),
                        },
                        "account": matched,
                        "state": acct_state,
                    },
                )
                return

            self._send_json(404, {"ok": False, "error": f"Not found: {parsed.path}"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                cfg = ctx.load_config()
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"Failed to read watch_config.json: {exc}"})
                return

            if not self._check_auth(cfg):
                return

            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": f"Invalid JSON body: {exc}"})
                return

            if parsed.path == "/inspect":
                acct_name = str(body.get("account_name") or "active_tab")
                slug = _safe_slug(acct_name)
                ctx.logs_dir.mkdir(parents=True, exist_ok=True)
                ts_path = ctx.logs_dir / f"last_inspect_{slug}.json"
                latest_path = ctx.logs_dir / "last_inspect_latest.json"
                serialized = json.dumps(body, ensure_ascii=False, indent=2)
                ts_path.write_text(serialized, encoding="utf-8")
                latest_path.write_text(serialized, encoding="utf-8")
                ctx.logger.info("[bridge] Saved DOM inspection for %s -> %s", acct_name, latest_path)
                self._send_json(200, {"ok": True, "path": str(latest_path.resolve())})
                return

            if parsed.path == "/report":
                acct_name = str(body.get("account_name") or "").strip() or "unknown"
                code = str(body.get("container_code") or "extension").strip()
                status = str(body.get("status") or "watching").strip()
                metrics = body.get("metrics") if isinstance(body.get("metrics"), dict) else None
                hits = body.get("hits")
                error_msg = body.get("error")
                stop_detail = body.get("stop_detail")
                notify_cfg = cfg.get("notifications", {})
                cooldown_min = float(cfg.get("alert_cooldown_minutes", 30))

                with ctx.lock:
                    key = ctx.find_state_key(cfg, acct_name, code)
                    acct_state = ctx.get_account_state(key)
                    prev_status = acct_state.get("status")
                    acct_state["last_checked_at"] = _now_iso()
                    acct_state["last_heartbeat_ts"] = time.time()
                    if metrics is not None:
                        acct_state["last_metrics"] = metrics
                    acct_state["last_error"] = error_msg

                    if status == "dry_run_hit":
                        acct_state["status"] = "watching"
                    else:
                        acct_state["status"] = status

                    summary = ""
                    if metrics:
                        summary = ", ".join(
                            f"{v.get('label', k)}={v.get('actual')}/{v.get('target')}"
                            for k, v in metrics.items()
                            if isinstance(v, dict)
                        )

                    if status == "watching":
                        ctx.logger.info("[bridge:%s] Checked: %s", acct_name, summary or "ok")
                    elif status == "dry_run_hit":
                        ctx.logger.info("[bridge:%s] DRY-RUN threshold matched: %s", acct_name, summary)
                        if _should_send_alert(acct_state, cooldown_min):
                            notify_all(
                                notify_cfg,
                                title=f"[干跑达标提醒] {acct_name} 已达预设阈值",
                                message=(
                                    f"账号: {acct_name}\n"
                                    f"模式: 浏览器扩展 dry_run=true（仅提醒，未点击关停）\n"
                                    f"达标项:\n{_format_hits(hits, metrics)}"
                                ),
                                level="warning",
                                account=acct_name,
                                trigger_call=False,
                            )
                            acct_state["last_alert_ts"] = time.time()
                    elif status == "completed_stopped":
                        ctx.logger.info("[bridge:%s] STOP SUCCEEDED: %s", acct_name, stop_detail or "")
                        if prev_status != "completed_stopped" or _should_send_alert(acct_state, cooldown_min):
                            notify_all(
                                notify_cfg,
                                title=f"[已自动关停投流] {acct_name}",
                                message=(
                                    f"账号: {acct_name}\n"
                                    f"模式: 浏览器扩展后台（Win+L 锁屏运行中）\n"
                                    f"达标触发:\n{_format_hits(hits, metrics)}\n"
                                    f"执行结果: {stop_detail or '已关停'}"
                                ),
                                level="success",
                                account=acct_name,
                                trigger_call=True,
                            )
                            acct_state["last_alert_ts"] = time.time()
                    elif status == "stop_failed":
                        ctx.logger.error("[bridge:%s] STOP FAILED: %s", acct_name, stop_detail or error_msg)
                        if _should_send_alert(acct_state, cooldown_min):
                            notify_all(
                                notify_cfg,
                                title=f"[紧急: 关停失败] {acct_name} 请立即人工检查",
                                message=(
                                    f"账号: {acct_name}\n"
                                    f"达标触发:\n{_format_hits(hits, metrics)}\n"
                                    f"失败原因: {stop_detail or error_msg}"
                                ),
                                level="critical",
                                account=acct_name,
                                trigger_call=True,
                            )
                            acct_state["last_alert_ts"] = time.time()
                    elif status == "blocked_auth_or_captcha":
                        ctx.logger.warning("[bridge:%s] Auth/CAPTCHA gate: %s", acct_name, error_msg)
                        if _should_send_alert(acct_state, cooldown_min):
                            notify_all(
                                notify_cfg,
                                title=f"[需人工处理] {acct_name} 遇到登录/验证码拦截",
                                message=(
                                    f"账号: {acct_name}\n"
                                    f"原因: {error_msg}\n"
                                    f"页面: {body.get('url', '')}\n"
                                    f"请到 HubStudio 客户端手动完成登录或验证。"
                                ),
                                level="critical",
                                account=acct_name,
                                trigger_call=True,
                            )
                            acct_state["last_alert_ts"] = time.time()
                    else:
                        ctx.logger.warning("[bridge:%s] Error reported: %s", acct_name, error_msg)
                        if _should_send_alert(acct_state, cooldown_min):
                            notify_all(
                                notify_cfg,
                                title=f"[盯盘异常] {acct_name}",
                                message=f"账号: {acct_name}\n错误信息: {error_msg}",
                                level="warning",
                                account=acct_name,
                                trigger_call=False,
                            )
                            acct_state["last_alert_ts"] = time.time()

                    ctx.save_state()

                self._send_json(200, {"ok": True})
                return

            self._send_json(404, {"ok": False, "error": f"Not found: {parsed.path}"})

    return BridgeHandler


def watchdog_loop(ctx: BridgeContext, server: ThreadingHTTPServer, stop_event: threading.Event) -> None:
    """Monitor logs/STOP and detect silent extension heartbeats."""
    while not stop_event.wait(30.0):
        if ctx.stop_flag.exists():
            ctx.logger.info("[bridge] Found STOP file at %s; shutting down.", ctx.stop_flag)
            server.shutdown()
            return

        try:
            cfg = ctx.load_config()
        except Exception:
            continue

        hb_limit_min = float(cfg.get("bridge", {}).get("heartbeat_alert_minutes", 20))
        if hb_limit_min <= 0:
            continue

        cooldown_min = float(cfg.get("alert_cooldown_minutes", 30))
        notify_cfg = cfg.get("notifications", {})
        now = time.time()

        with ctx.lock:
            changed = False
            for acct in cfg.get("accounts", []):
                if not isinstance(acct, dict) or not acct.get("enabled"):
                    continue
                name = str(acct.get("account_name") or "").strip()
                if not name:
                    continue
                key = ctx.find_state_key(cfg, name, str(acct.get("container_code", "")))
                st = ctx.get_account_state(key)
                if st.get("status") == "completed_stopped":
                    continue

                last_hb = float(st.get("last_heartbeat_ts") or 0.0)
                ref_ts = last_hb if last_hb > 0 else ctx.started_ts
                silent_min = (now - ref_ts) / 60.0
                if silent_min >= hb_limit_min and _should_send_alert(st, cooldown_min):
                    ctx.logger.warning(
                        "[bridge:%s] Heartbeat silent for %.1f minutes (limit=%.1f).",
                        name,
                        silent_min,
                        hb_limit_min,
                    )
                    notify_all(
                        notify_cfg,
                        title=f"[扩展心跳超时] {name} 已超过 {int(silent_min)} 分钟未上报",
                        message=(
                            f"账号: {name}\n"
                            f"已连续 {int(silent_min)} 分钟未收到浏览器扩展汇报。\n"
                            f"请检查该 HubStudio 窗口是否被关闭、电脑是否休眠，或内存节省程序是否休眠了标签页。"
                        ),
                        level="warning",
                        account=name,
                        trigger_call=False,
                    )
                    st["last_alert_ts"] = now
                    changed = True
            if changed:
                ctx.save_state()


def main() -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Local HTTP bridge server for TikTok HubStudio Guard Chrome extension")
    parser.add_argument("--config", required=True, help="Path to watch_config.json")
    parser.add_argument("--host", default="", help="Override bridge host (default from config or 127.0.0.1)")
    parser.add_argument("--port", type=int, default=0, help="Override bridge port (default from config or 8765)")
    args = parser.parse_args()

    cfg_path = Path(args.config).resolve()
    if not cfg_path.exists():
        print(f"Config file not found: {cfg_path}", file=sys.stderr)
        return 2

    ctx = BridgeContext(cfg_path)
    cfg = ctx.load_config()
    bridge_cfg = cfg.get("bridge", {}) if isinstance(cfg.get("bridge"), dict) else {}
    host = args.host or str(bridge_cfg.get("host", "127.0.0.1"))
    port = args.port or int(bridge_cfg.get("port", 8765))

    server = ThreadingHTTPServer((host, port), make_handler(ctx))
    stop_event = threading.Event()
    wd_thread = threading.Thread(target=watchdog_loop, args=(ctx, server, stop_event), daemon=True)
    wd_thread.start()

    ctx.logger.info("Extension bridge server listening on http://%s:%d (config=%s)", host, port, cfg_path)
    try:
        server.serve_forever(poll_interval=1.0)
    except KeyboardInterrupt:
        ctx.logger.info("KeyboardInterrupt received; shutting down bridge server.")
    finally:
        stop_event.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
