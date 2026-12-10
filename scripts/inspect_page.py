from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from hubstudio_api import HubStudioAPIError, HubStudioClient

INSPECT_JS = r"""
() => {
  const cleanText = (el) => (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
  const buildHint = (el) => {
    const tag = el.tagName.toLowerCase();
    const attrs = [];
    for (const k of ["data-e2e", "data-testid", "data-col", "role", "id", "name", "aria-label"]) {
      const v = el.getAttribute(k);
      if (v) attrs.push(`[${k}="${v.replace(/"/g, '\\"')}"]`);
    }
    return attrs.length ? `${tag}${attrs.slice(0, 2).join("")}` : tag;
  };

  const switchCandidates = [];
  const switchNodes = document.querySelectorAll(
    '[role="switch"], input[type="checkbox"], button, [data-testid*="switch" i], [class*="switch" i]'
  );
  for (const el of switchNodes) {
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) continue;
    const text = cleanText(el);
    const aria = el.getAttribute("aria-checked");
    const role = el.getAttribute("role");
    const cls = String(el.className || "");
    const looksRelevant =
      role === "switch" ||
      el.type === "checkbox" ||
      /pause|stop|off|active|toggle|switch|关闭|暂停|投放|开启/i.test(`${text} ${cls} ${el.getAttribute("aria-label") || ""}`);
    if (!looksRelevant) continue;
    switchCandidates.push({
      tag: el.tagName.toLowerCase(),
      role: role || "",
      type: el.type || "",
      aria_checked: aria,
      checked: typeof el.checked === "boolean" ? el.checked : null,
      text: text.slice(0, 80),
      id: el.id || "",
      data_testid: el.getAttribute("data-testid") || "",
      class_name: cls.slice(0, 120),
      suggested_selector: buildHint(el),
    });
    if (switchCandidates.length >= 30) break;
  }

  const metricCandidates = [];
  const seen = new Set();
  const numPattern = /^[$¥€£]?\s*\d[\d,.]*\s*(?:[KMBkmb万亿]|%)?$/;
  const allNodes = document.querySelectorAll("td, span, strong, div, p, a");
  for (const el of allNodes) {
    if (el.children.length > 1) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) continue;
    const text = cleanText(el);
    if (!text || text.length > 32 || !numPattern.test(text)) continue;
    const parentText = el.parentElement ? cleanText(el.parentElement).slice(0, 100) : "";
    const rowEl = el.closest("tr, [role='row']");
    const rowText = rowEl ? cleanText(rowEl).slice(0, 140) : "";
    const key = `${text}|${buildHint(el)}|${parentText}`;
    if (seen.has(key)) continue;
    seen.add(key);
    metricCandidates.push({
      text,
      suggested_selector: buildHint(el),
      data_e2e: el.getAttribute("data-e2e") || "",
      data_col: el.getAttribute("data-col") || "",
      parent_text: parentText,
      row_preview: rowText,
    });
    if (metricCandidates.length >= 50) break;
  }

  return {
    url: location.href,
    title: document.title,
    switches: switchCandidates,
    metric_candidates: metricCandidates,
  };
}
"""


def _configure_utf8_stdio() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Inspect a HubStudio TikTok page to calibrate selectors")
    parser.add_argument("--container-code", required=True, help="HubStudio environment containerCode")
    parser.add_argument("--base-url", default="http://127.0.0.1:6873/api/v1", help="HubStudio Local API URL")
    parser.add_argument("--url", default="", help="Optional URL to navigate to before inspecting")
    parser.add_argument("--match-url", default="", help="Prefer existing tab containing this substring")
    parser.add_argument("--logs-dir", default="./logs", help="Directory to save screenshot")
    args = parser.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(
            json.dumps(
                {"ok": False, "error": "Playwright is not installed. Run: pip install -r resources/requirements.txt"},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2

    client = HubStudioClient(base_url=args.base_url)
    try:
        endpoint, _ = client.ensure_browser_cdp(args.container_code)
    except HubStudioAPIError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    screenshots_dir = Path(args.logs_dir) / "screenshots"
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    shot_path = screenshots_dir / f"inspect_{args.container_code}_{ts}.png"

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(endpoint)
        context = browser.contexts[0] if browser.contexts else browser.new_context()
        pages = context.pages

        target_page = None
        hint = (args.match_url or args.url or "tiktok.com").lower()
        for p in pages:
            if hint in (p.url or "").lower():
                target_page = p
                break
        if target_page is None:
            target_page = pages[0] if pages else context.new_page()

        if args.url:
            target_page.goto(args.url, wait_until="domcontentloaded", timeout=45000)
            target_page.wait_for_timeout(3000)

        target_page.bring_to_front()
        target_page.screenshot(path=str(shot_path), full_page=False)
        inspected: dict[str, Any] = target_page.evaluate(INSPECT_JS)

        result = {
            "ok": True,
            "container_code": args.container_code,
            "cdp_endpoint": endpoint,
            "open_tabs": [{"title": p.title(), "url": p.url} for p in context.pages],
            "screenshot": str(shot_path.resolve()),
            "inspected": inspected,
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
