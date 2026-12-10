from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class HubStudioAPIError(RuntimeError):
    """Raised when HubStudio Local Open API returns an error or is unreachable."""


class HubStudioClient:
    """Thin stdlib-only client for HubStudio Local Open API."""

    def __init__(self, base_url: str = "http://127.0.0.1:6873/api/v1", timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {"Accept": "application/json"}
        data: bytes | None = None

        if method.upper() == "GET" and payload:
            query = urllib.parse.urlencode({k: v for k, v in payload.items() if v is not None})
            if query:
                url = f"{url}?{query}"
        elif payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        req = urllib.request.Request(url=url, data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise HubStudioAPIError(f"HTTP {exc.code} calling {url}: {body}") from exc
        except urllib.error.URLError as exc:
            raise HubStudioAPIError(
                f"Cannot reach HubStudio Local API at {url}: {exc.reason}. "
                "Please ensure HubStudio is running and Local Open API is enabled."
            ) from exc

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise HubStudioAPIError(f"Invalid JSON from {url}: {raw[:300]}") from exc

        if isinstance(parsed, dict):
            code = parsed.get("code")
            success = parsed.get("success")
            if success is False or (code is not None and code not in (0, 200, "0", "200")):
                msg = parsed.get("msg") or parsed.get("message") or raw[:300]
                raise HubStudioAPIError(f"HubStudio API error ({code}) on {path}: {msg}")

        return parsed

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", path, payload)

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._request("GET", path, params)

    def list_envs(self, current: int = 1, size: int = 100, search: str | None = None) -> list[dict[str, Any]]:
        """List browser profiles and optionally filter by name/remark/containerCode."""
        resp = self._post("/env/list", {"current": current, "size": size})
        data = resp.get("data", resp)
        items: list[dict[str, Any]] = []
        if isinstance(data, list):
            items = [x for x in data if isinstance(x, dict)]
        elif isinstance(data, dict):
            for key in ("list", "records", "rows", "items", "envs"):
                val = data.get(key)
                if isinstance(val, list):
                    items = [x for x in val if isinstance(x, dict)]
                    break

        if search:
            needle = search.strip().lower()
            filtered: list[dict[str, Any]] = []
            for item in items:
                haystack = " ".join(
                    str(item.get(k, ""))
                    for k in ("containerCode", "containerName", "name", "remark", "tagName", "groupName")
                ).lower()
                if needle in haystack:
                    filtered.append(item)
            return filtered
        return items

    def get_browser_status(self, container_codes: list[str]) -> dict[str, Any]:
        """Query running status for one or more container codes."""
        return self._post("/browser/all-browser-status", {"containerCodes": container_codes})

    def start_browser(
        self,
        container_code: str,
        is_headless: bool = False,
        should_close_tabs_on_open: bool = False,
        container_tabs: list[str] | None = None,
    ) -> dict[str, Any]:
        """Launch a HubStudio browser profile and return the API response."""
        payload: dict[str, Any] = {
            "containerCode": str(container_code),
            "isHeadless": is_headless,
            "shouldCloseTabsOnOpen": should_close_tabs_on_open,
        }
        if container_tabs:
            payload["containerTabs"] = container_tabs
        return self._post("/browser/start", payload)

    def stop_browser(self, container_code: str) -> dict[str, Any]:
        """Stop a running HubStudio browser profile."""
        return self._post("/browser/stop", {"containerCode": str(container_code)})

    @classmethod
    def extract_cdp_endpoint(cls, payload: Any, container_code: str | None = None) -> str | None:
        """Resiliently extract a Playwright-compatible CDP HTTP or WS endpoint from API payloads."""
        if isinstance(payload, dict):
            if container_code and str(payload.get("containerCode", "")) not in ("", str(container_code)):
                # Still search nested structures below, but skip mismatched leaf records
                pass
            else:
                for key in ("http", "cdpUrl", "debuggerAddress", "ws", "wsEndpoint"):
                    val = payload.get(key)
                    if isinstance(val, str) and val.strip():
                        text = val.strip()
                        if text.startswith(("http://", "https://", "ws://", "wss://")):
                            return text
                        if ":" in text:
                            return f"http://{text}"
                for key in ("debuggingPort", "debugPort", "port"):
                    port = payload.get(key)
                    if isinstance(port, (int, str)) and str(port).isdigit() and int(port) > 0:
                        return f"http://127.0.0.1:{int(port)}"

            for val in payload.values():
                if isinstance(val, (dict, list)):
                    found = cls.extract_cdp_endpoint(val, container_code=container_code)
                    if found:
                        return found
        elif isinstance(payload, list):
            for item in payload:
                if isinstance(item, dict) and container_code:
                    code_val = item.get("containerCode")
                    if code_val is not None and str(code_val) != str(container_code):
                        continue
                found = cls.extract_cdp_endpoint(item, container_code=container_code)
                if found:
                    return found
        return None

    def ensure_browser_cdp(
        self,
        container_code: str,
        initial_urls: list[str] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Reuse an already running browser profile if available, otherwise start it."""
        code = str(container_code)
        try:
            status_resp = self.get_browser_status([code])
            endpoint = self.extract_cdp_endpoint(status_resp, container_code=code)
            if endpoint:
                return endpoint, status_resp
        except HubStudioAPIError:
            pass

        start_resp = self.start_browser(
            container_code=code,
            is_headless=False,
            should_close_tabs_on_open=False,
            container_tabs=initial_urls,
        )
        endpoint = self.extract_cdp_endpoint(start_resp, container_code=code)
        if not endpoint:
            raise HubStudioAPIError(
                f"Browser started for {code}, but no debuggingPort/CDP endpoint was found in response: "
                f"{json.dumps(start_resp, ensure_ascii=False)}"
            )
        return endpoint, start_resp


def _configure_utf8_stdio() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    _configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="HubStudio Local Open API CLI helper")
    parser.add_argument("--base-url", default="http://127.0.0.1:6873/api/v1", help="HubStudio Local API base URL")
    parser.add_argument("--timeout", type=float, default=30.0, help="HTTP timeout in seconds")
    parser.add_argument("--list", action="store_true", help="List HubStudio browser environments")
    parser.add_argument("--search", default=None, help="Filter listed environments by keyword")
    parser.add_argument("--size", type=int, default=100, help="Page size for --list")
    parser.add_argument("--status", default=None, help="Check status for containerCode")
    parser.add_argument("--start", default=None, help="Start browser and print CDP endpoint for containerCode")
    parser.add_argument("--stop", default=None, help="Stop browser for containerCode")
    args = parser.parse_args()

    client = HubStudioClient(base_url=args.base_url, timeout=args.timeout)

    try:
        if args.list:
            envs = client.list_envs(current=1, size=args.size, search=args.search)
            compact = [
                {
                    "containerCode": e.get("containerCode"),
                    "containerName": e.get("containerName") or e.get("name"),
                    "remark": e.get("remark"),
                    "groupName": e.get("groupName"),
                }
                for e in envs
            ]
            print(json.dumps({"count": len(compact), "envs": compact}, ensure_ascii=False, indent=2))
            return 0

        if args.status:
            resp = client.get_browser_status([args.status])
            endpoint = client.extract_cdp_endpoint(resp, container_code=args.status)
            print(json.dumps({"cdp_endpoint": endpoint, "raw": resp}, ensure_ascii=False, indent=2))
            return 0

        if args.start:
            endpoint, resp = client.ensure_browser_cdp(args.start)
            print(json.dumps({"cdp_endpoint": endpoint, "raw": resp}, ensure_ascii=False, indent=2))
            return 0

        if args.stop:
            resp = client.stop_browser(args.stop)
            print(json.dumps(resp, ensure_ascii=False, indent=2))
            return 0

        parser.print_help()
        return 1
    except HubStudioAPIError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
