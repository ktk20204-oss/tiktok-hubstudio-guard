from __future__ import annotations

import argparse
import json
import logging
import random
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from hubstudio_api import HubStudioAPIError, HubStudioClient
from notifier import notify_all

NUMBER_TOKEN_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*([KMBkmb万亿])?")

AUTH_OR_CAPTCHA_KEYWORDS = (
    "verify to continue",
    "drag the slider",
    "captcha",
    "security verification",
    "log in to tiktok",
    "滑动验证",
    "安全验证",
    "请完成验证",
    "请登录",
    "账号已退出",
)

AUTH_URL_HINTS = ("/login", "/passport", "/verify", "captcha")


def _configure_utf8_stdio() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def parse_metric_number(raw_text: str) -> float | None:
    """Parse formatted counts like '12,345', '1.5K', '2.3M', '1.2万', '$120.50'."""
    if not raw_text:
        return None
    cleaned = raw_text.strip()
    for ch in (",", "$", "¥", "€", "£", "%", " "):
        cleaned = cleaned.replace(ch, "")
    match = NUMBER_TOKEN_RE.search(cleaned)
    if not match:
        return None
    base = float(match.group(1))
    unit = (match.group(2) or "").upper()
    multipliers = {
        "": 1.0,
        "K": 1_000.0,
        "M": 1_000_000.0,
        "B": 1_000_000_000.0,
        "万": 10_000.0,
        "亿": 100_000_000.0,
    }
    return base * multipliers.get(unit, 1.0)


def compare_value(actual: float, operator: str, target: float) -> bool:
    op = operator.strip()
    if op == ">=":
        return actual >= target
    if op == ">":
        return actual > target
    if op == "<=":
        return actual <= target
    if op == "<":
        return actual < target
    if op == "==":
        return actual == target
    raise ValueError(f"Unsupported operator: {operator!r}")


def _safe_slug(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_\u4e00-\u9fff-]+", "_", name).strip("_")
    return slug or "account"


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class StateStore:
    """Persist per-account monitor state and alert cooldown timestamps in logs/state.json."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, Any] = {"updated_at": None, "accounts": {}}
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data = loaded
                    self.data.setdefault("accounts", {})
            except (OSError, json.JSONDecodeError):
                pass

    def get_account(self, key: str) -> dict[str, Any]:
        accounts = self.data.setdefault("accounts", {})
        entry = accounts.get(key)
        if not isinstance(entry, dict):
            entry = {
                "status": "watching",
                "last_checked_at": None,
                "last_metrics": {},
                "last_alert_ts": 0.0,
                "last_error": None,
                "screenshots": [],
            }
            accounts[key] = entry
        return entry

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data["updated_at"] = _now_iso()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)


def setup_logger(logs_dir: Path) -> logging.Logger:
    logs_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("tiktok_guard")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(fmt)
    file_handler = logging.FileHandler(logs_dir / "monitor.log", encoding="utf-8")
    file_handler.setFormatter(fmt)

    logger.addHandler(stream_handler)
    logger.addHandler(file_handler)
    return logger


def detect_captcha_or_login(page: Any) -> str | None:
    """Detect login expiry or CAPTCHA gates without ever attempting to bypass them."""
    url = (page.url or "").lower()
    for hint in AUTH_URL_HINTS:
        if hint in url:
            return f"URL redirected to auth/verification gate: {page.url}"

    try:
        body_text = page.locator("body").inner_text(timeout=3000).lower()
    except Exception:
        return None

    for kw in AUTH_OR_CAPTCHA_KEYWORDS:
        if kw in body_text:
            return f"Detected verification/login prompt keyword: {kw!r}"

    for sel in ('iframe[src*="captcha" i]', '#captcha-verify-image', '[id*="captcha" i][class*="verify" i]'):
        try:
            if page.locator(sel).count() > 0 and page.locator(sel).first.is_visible():
                return f"Detected visible verification element: {sel}"
        except Exception:
            continue
    return None


def find_or_open_tab(context: Any, target_url: str, reload_before_read: bool) -> Any:
    """Reuse an existing matching tab inside the HubStudio browser to prevent tab accumulation."""
    parsed = urlparse(target_url)
    host = parsed.netloc.lower()
    path_prefix = parsed.path.rstrip("/").lower()

    matched = None
    for page in context.pages:
        cur = (page.url or "").lower()
        if host and host in cur:
            if not path_prefix or path_prefix in cur:
                matched = page
                break
            if matched is None:
                matched = page

    if matched is None:
        matched = context.new_page()
        matched.goto(target_url, wait_until="domcontentloaded", timeout=45000)
        matched.wait_for_timeout(3000)
    elif reload_before_read:
        matched.reload(wait_until="domcontentloaded", timeout=45000)
        matched.wait_for_timeout(2500)

    return matched


def read_metric(page: Any, metric_cfg: dict[str, Any]) -> tuple[float, str]:
    selector = str(metric_cfg.get("selector", "")).strip()
    if not selector:
        raise ValueError("Metric selector is empty")

    locator = page.locator(selector).first
    locator.wait_for(state="visible", timeout=15000)
    raw_text = locator.inner_text(timeout=5000).strip()

    extracted = raw_text
    pattern = str(metric_cfg.get("regex", "")).strip()
    if pattern:
        m = re.search(pattern, raw_text)
        if not m:
            raise ValueError(f"Regex {pattern!r} did not match text {raw_text!r}")
        extracted = m.group(1) if m.groups() else m.group(0)

    value = parse_metric_number(extracted)
    if value is None:
        raise ValueError(f"Unable to parse numeric metric from {raw_text!r} (extracted={extracted!r})")
    return value, raw_text


def _is_already_stopped(page: Any, stop_cfg: dict[str, Any]) -> bool | None:
    check_sel = str(stop_cfg.get("stopped_check_selector", "")).strip()
    if not check_sel:
        return None
    attr = str(stop_cfg.get("stopped_attribute", "aria-checked")).strip()
    expected = str(stop_cfg.get("stopped_value", "false")).strip().lower()

    locator = page.locator(check_sel).first
    if locator.count() == 0:
        return None

    if attr == "text":
        actual = locator.inner_text(timeout=5000).strip().lower()
    else:
        raw_attr = locator.get_attribute(attr, timeout=5000)
        actual = (raw_attr or "").strip().lower()

    return actual == expected


def execute_stop_action(
    page: Any,
    stop_cfg: dict[str, Any],
    screenshots_dir: Path,
    slug: str,
) -> tuple[bool, str, list[str]]:
    """Safely pause ad delivery: pre-check state, capture before/after screenshots, and verify."""
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    shots: list[str] = []

    already = _is_already_stopped(page, stop_cfg)
    if already is True:
        shot = str((screenshots_dir / f"already_stopped_{slug}_{ts}.png").resolve())
        page.screenshot(path=shot, full_page=False)
        shots.append(shot)
        return True, "Target ad switch was already in stopped state; skipped toggle click.", shots

    toggle_sel = str(stop_cfg.get("toggle_selector", "")).strip()
    if not toggle_sel:
        return False, "stop_action.toggle_selector is empty", shots

    before_shot = str((screenshots_dir / f"before_stop_{slug}_{ts}.png").resolve())
    page.bring_to_front()
    page.screenshot(path=before_shot, full_page=False)
    shots.append(before_shot)

    toggle = page.locator(toggle_sel).first
    toggle.wait_for(state="visible", timeout=15000)
    toggle.click(timeout=10000)

    confirm_sel = str(stop_cfg.get("confirm_selector", "")).strip()
    if confirm_sel:
        confirm = page.locator(confirm_sel).first
        confirm.wait_for(state="visible", timeout=8000)
        confirm.click(timeout=8000)

    wait_sec = float(stop_cfg.get("wait_after_click_seconds", 3))
    page.wait_for_timeout(int(max(wait_sec, 1.0) * 1000))

    after_shot = str((screenshots_dir / f"after_stop_{slug}_{ts}.png").resolve())
    page.screenshot(path=after_shot, full_page=False)
    shots.append(after_shot)

    verified = _is_already_stopped(page, stop_cfg)
    if verified is False:
        return False, "Clicked stop toggle, but post-click state check still shows active!", shots
    if verified is True:
        return True, "Clicked stop toggle and verified paused state.", shots
    return True, "Clicked stop toggle (no stopped_check_selector configured to verify).", shots


def _should_send_alert(acct_state: dict[str, Any], cooldown_minutes: float) -> bool:
    last_ts = float(acct_state.get("last_alert_ts") or 0.0)
    return (time.time() - last_ts) >= cooldown_minutes * 60.0


def evaluate_account(
    pw: Any,
    client: HubStudioClient,
    account: dict[str, Any],
    global_cfg: dict[str, Any],
    state_store: StateStore,
    logger: logging.Logger,
    force_dry_run: bool,
) -> None:
    name = str(account.get("account_name") or account.get("container_code"))
    code = str(account.get("container_code", "")).strip()
    state_key = f"{code}::{name}"
    acct_state = state_store.get_account(state_key)
    slug = _safe_slug(f"{code}_{name}")
    logs_dir = Path(global_cfg.get("logs_dir", "./logs"))
    shots_dir = logs_dir / "screenshots"
    notify_cfg = global_cfg.get("notifications", {})
    cooldown_min = float(global_cfg.get("alert_cooldown_minutes", 30))

    if acct_state.get("status") == "completed_stopped":
        logger.info("[%s] Already completed_stopped; skipping.", name)
        return

    if not code:
        logger.error("[%s] Missing container_code in config.", name)
        return

    ad_url = str(account.get("ad_page_url", "")).strip()
    profile_url = str(account.get("profile_url", "")).strip()
    if not ad_url:
        logger.error("[%s] Missing ad_page_url in config.", name)
        return

    dry_run = bool(force_dry_run or global_cfg.get("dry_run", True) or account.get("dry_run", False))
    reload_before_read = bool(account.get("reload_before_read", True))
    match_mode = str(account.get("match_mode", "any")).lower()

    try:
        endpoint, _ = client.ensure_browser_cdp(code, initial_urls=[ad_url])
        browser = pw.chromium.connect_over_cdp(endpoint)
        context = browser.contexts[0] if browser.contexts else browser.new_context()

        ad_page = find_or_open_tab(context, ad_url, reload_before_read=reload_before_read)
        gate_reason = detect_captcha_or_login(ad_page)
        if gate_reason:
            shots_dir.mkdir(parents=True, exist_ok=True)
            shot = str((shots_dir / f"blocked_{slug}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png").resolve())
            ad_page.screenshot(path=shot, full_page=False)
            acct_state["status"] = "blocked_auth_or_captcha"
            acct_state["last_checked_at"] = _now_iso()
            acct_state["last_error"] = gate_reason
            acct_state["screenshots"] = [shot]
            if _should_send_alert(acct_state, cooldown_min):
                notify_all(
                    notify_cfg,
                    title=f"[需人工处理] {name} 遇到登录/验证码拦截",
                    message=f"账号: {name} ({code})\n原因: {gate_reason}\n截图: {shot}\n请到 HubStudio 客户端手动过验证。",
                    level="critical",
                    account=name,
                    trigger_call=True,
                )
                acct_state["last_alert_ts"] = time.time()
            logger.warning("[%s] %s", name, gate_reason)
            return

        profile_page = None
        metrics_cfg = account.get("metrics", {})
        enabled_metrics = {k: v for k, v in metrics_cfg.items() if isinstance(v, dict) and v.get("enabled")}
        if not enabled_metrics:
            logger.warning("[%s] No enabled metrics configured; skipping.", name)
            return

        readings: dict[str, Any] = {}
        hits: list[str] = []

        for metric_key, m_cfg in enabled_metrics.items():
            src = str(m_cfg.get("source", "ad_page")).lower()
            target_page = ad_page
            if src == "profile":
                if not profile_url:
                    raise ValueError(f"Metric {metric_key!r} requires profile_url, but profile_url is empty")
                if profile_page is None:
                    profile_page = find_or_open_tab(context, profile_url, reload_before_read=reload_before_read)
                    p_gate = detect_captcha_or_login(profile_page)
                    if p_gate:
                        raise RuntimeError(f"Profile page blocked: {p_gate}")
                target_page = profile_page

            actual, raw = read_metric(target_page, m_cfg)
            op = str(m_cfg.get("operator", ">="))
            target = float(m_cfg.get("target", 0))
            matched = compare_value(actual, op, target)
            label = str(m_cfg.get("label") or metric_key)
            readings[metric_key] = {
                "label": label,
                "actual": actual,
                "raw": raw,
                "operator": op,
                "target": target,
                "matched": matched,
            }
            if matched:
                hits.append(f"{label}: {actual:g} {op} {target:g} (页面原文: {raw})")

        acct_state["last_checked_at"] = _now_iso()
        acct_state["last_metrics"] = readings
        acct_state["last_error"] = None

        summary_line = ", ".join(
            f"{v['label']}={v['actual']:g}/{v['target']:g}" for v in readings.values()
        )
        logger.info("[%s] Checked (%s): %s | dry_run=%s", name, match_mode, summary_line, dry_run)

        should_stop = bool(hits) if match_mode == "any" else (len(hits) == len(enabled_metrics))
        if not should_stop:
            acct_state["status"] = "watching"
            return

        hit_text = "\n".join(f"- {h}" for h in hits)
        if dry_run:
            acct_state["status"] = "watching"
            logger.info("[%s] DRY-RUN threshold matched, not clicking stop.\n%s", name, hit_text)
            if _should_send_alert(acct_state, cooldown_min):
                notify_all(
                    notify_cfg,
                    title=f"[干跑达标提醒] {name} 已达预设阈值",
                    message=f"账号: {name} ({code})\n模式: dry_run=true（仅提醒，未点击关停）\n达标项:\n{hit_text}",
                    level="warning",
                    account=name,
                    trigger_call=False,
                )
                acct_state["last_alert_ts"] = time.time()
            return

        stop_cfg = account.get("stop_action", {})
        ok, detail, shots = execute_stop_action(ad_page, stop_cfg, shots_dir, slug)
        acct_state["screenshots"] = shots
        if ok:
            acct_state["status"] = "completed_stopped"
            logger.info("[%s] STOP SUCCEEDED: %s", name, detail)
            notify_all(
                notify_cfg,
                title=f"[已自动关停投流] {name}",
                message=f"账号: {name} ({code})\n达标触发:\n{hit_text}\n执行结果: {detail}\n截图: {', '.join(shots)}",
                level="success",
                account=name,
                trigger_call=True,
            )
            acct_state["last_alert_ts"] = time.time()
        else:
            acct_state["status"] = "error"
            acct_state["last_error"] = detail
            logger.error("[%s] STOP FAILED: %s", name, detail)
            if _should_send_alert(acct_state, cooldown_min):
                notify_all(
                    notify_cfg,
                    title=f"[紧急: 关停失败] {name} 请立即人工检查",
                    message=f"账号: {name} ({code})\n达标触发:\n{hit_text}\n失败原因: {detail}\n截图: {', '.join(shots)}",
                    level="critical",
                    account=name,
                    trigger_call=True,
                )
                acct_state["last_alert_ts"] = time.time()

    except (HubStudioAPIError, Exception) as exc:
        acct_state["status"] = "error"
        acct_state["last_checked_at"] = _now_iso()
        acct_state["last_error"] = str(exc)
        logger.exception("[%s] Error during poll cycle: %s", name, exc)
        if _should_send_alert(acct_state, cooldown_min):
            notify_all(
                notify_cfg,
                title=f"[盯盘异常] {name}",
                message=f"账号: {name} ({code})\n错误信息: {exc}",
                level="warning",
                account=name,
                trigger_call=False,
            )
            acct_state["last_alert_ts"] = time.time()


def sleep_with_stop_check(seconds: float, stop_flag_path: Path) -> bool:
    """Sleep in 1-second slices so STOP file or Ctrl+C interrupts promptly. Returns True if stopped."""
    deadline = time.time() + max(seconds, 0.0)
    while time.time() < deadline:
        if stop_flag_path.exists():
            return True
        time.sleep(min(1.0, max(0.1, deadline - time.time())))
    return stop_flag_path.exists()


def main() -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="5-minute TikTok HubStudio ad monitor & auto-stopper")
    parser.add_argument("--config", required=True, help="Path to watch_config.json")
    parser.add_argument("--once", action="store_true", help="Run a single poll cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run mode (never click stop)")
    parser.add_argument("--account", default="", help="Only check account matching name or container_code")
    args = parser.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(
            "Playwright is not installed. Run: pip install -r resources/requirements.txt",
            file=sys.stderr,
        )
        return 2

    cfg_path = Path(args.config).resolve()
    if not cfg_path.exists():
        print(f"Config file not found: {cfg_path}", file=sys.stderr)
        return 2

    initial_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    logs_dir = Path(initial_cfg.get("logs_dir", "./logs"))
    if not logs_dir.is_absolute():
        logs_dir = cfg_path.parent / logs_dir
    logger = setup_logger(logs_dir)
    stop_flag = logs_dir / "STOP"
    state_store = StateStore(logs_dir / "state.json")

    logger.info("TikTok HubStudio Guard started. config=%s once=%s dry_run=%s", cfg_path, args.once, args.dry_run)

    with sync_playwright() as pw:
        while True:
            if stop_flag.exists():
                logger.info("Found STOP file at %s; exiting gracefully.", stop_flag)
                break

            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                logger.error("Failed to reload config %s: %s", cfg_path, exc)
                if args.once:
                    return 2
                if sleep_with_stop_check(30, stop_flag):
                    break
                continue

            cfg_logs_dir = Path(cfg.get("logs_dir", "./logs"))
            if not cfg_logs_dir.is_absolute():
                cfg_logs_dir = cfg_path.parent / cfg_logs_dir
            cfg["logs_dir"] = str(cfg_logs_dir)

            hs_cfg = cfg.get("hubstudio", {})
            client = HubStudioClient(
                base_url=str(hs_cfg.get("base_url", "http://127.0.0.1:6873/api/v1")),
                timeout=float(hs_cfg.get("timeout_seconds", 30)),
            )

            accounts = cfg.get("accounts", [])
            for acct in accounts:
                if stop_flag.exists():
                    break
                if not isinstance(acct, dict) or not acct.get("enabled", False):
                    continue
                if args.account:
                    needle = args.account.strip().lower()
                    hay = f"{acct.get('account_name', '')} {acct.get('container_code', '')}".lower()
                    if needle not in hay:
                        continue
                evaluate_account(pw, client, acct, cfg, state_store, logger, force_dry_run=args.dry_run)
                state_store.save()

            if args.once:
                logger.info("Single poll cycle completed (--once).")
                break

            base_interval = float(cfg.get("poll_interval_seconds", 300))
            jitter = float(cfg.get("poll_jitter_seconds", 30))
            wait_sec = max(15.0, base_interval + random.uniform(-jitter, jitter))
            logger.info("Sleeping %.1f seconds before next poll cycle...", wait_sec)
            if sleep_with_stop_check(wait_sec, stop_flag):
                logger.info("Found STOP file at %s; exiting gracefully.", stop_flag)
                break

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
