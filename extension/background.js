const ALARM_NAME = "tiktok-guard-poll";

const DEFAULT_SETTINGS = {
  bridgeUrl: "http://127.0.0.1:8765",
  bridgeToken: "",
  accountName: "",
  enabled: false,
  lastStatus: {},
};

let isCycleRunning = false;

async function getSettings() {
  const stored = await chrome.storage.local.get(Object.keys(DEFAULT_SETTINGS));
  return { ...DEFAULT_SETTINGS, ...stored };
}

async function saveSettings(partial) {
  await chrome.storage.local.set(partial);
  return getSettings();
}

async function bridgeFetch(path, options = {}, settingsOverride = null) {
  const settings = settingsOverride || (await getSettings());
  const base = (settings.bridgeUrl || "http://127.0.0.1:8765").replace(/\/+$/, "");
  const headers = {
    Accept: "application/json",
    ...(options.headers || {}),
  };
  if (settings.bridgeToken) {
    headers["X-Guard-Token"] = settings.bridgeToken;
  }
  if (options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json; charset=utf-8";
  }

  const resp = await fetch(`${base}${path}`, {
    ...options,
    headers,
  });
  const text = await resp.text();
  let data = null;
  try {
    data = JSON.parse(text);
  } catch {
    data = { raw: text };
  }
  if (!resp.ok) {
    throw new Error((data && data.error) || `Bridge HTTP ${resp.status}: ${text.slice(0, 200)}`);
  }
  return data;
}

async function syncAlarm(periodMinutes = 5) {
  const settings = await getSettings();
  await chrome.alarms.clear(ALARM_NAME);
  if (!settings.enabled || !settings.accountName) {
    return;
  }
  const minutes = Math.max(1, Number(periodMinutes) || 5);
  chrome.alarms.create(ALARM_NAME, {
    delayInMinutes: minutes,
    periodInMinutes: minutes,
  });
}

function waitForTabComplete(tabId, timeoutMs = 35000) {
  return new Promise((resolve) => {
    let settled = false;
    const timer = setTimeout(() => {
      if (!settled) {
        settled = true;
        chrome.tabs.onUpdated.removeListener(onUpdated);
        resolve(false);
      }
    }, timeoutMs);

    function onUpdated(updatedId, changeInfo) {
      if (updatedId === tabId && changeInfo.status === "complete") {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          chrome.tabs.onUpdated.removeListener(onUpdated);
          resolve(true);
        }
      }
    }

    chrome.tabs.onUpdated.addListener(onUpdated);
    chrome.tabs.get(tabId, (tab) => {
      if (chrome.runtime.lastError) {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          chrome.tabs.onUpdated.removeListener(onUpdated);
          resolve(false);
        }
        return;
      }
      if (tab && tab.status === "complete" && !settled) {
        // Give reload a brief moment if caller just triggered reload
        setTimeout(() => {
          chrome.tabs.get(tabId, (fresh) => {
            if (!settled && fresh && fresh.status === "complete") {
              settled = true;
              clearTimeout(timer);
              chrome.tabs.onUpdated.removeListener(onUpdated);
              resolve(true);
            }
          });
        }, 400);
      }
    });
  });
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function findOrOpenTab(targetUrl, reloadBeforeRead = true) {
  const parsed = new URL(targetUrl);
  const targetHost = parsed.hostname.toLowerCase();
  const targetPath = parsed.pathname.replace(/\/+$/, "").toLowerCase();

  const tabs = await chrome.tabs.query({});
  let matched = null;
  for (const tab of tabs) {
    if (!tab.url) continue;
    try {
      const u = new URL(tab.url);
      if (u.hostname.toLowerCase() === targetHost) {
        const p = u.pathname.replace(/\/+$/, "").toLowerCase();
        if (!targetPath || p.startsWith(targetPath)) {
          matched = tab;
          break;
        }
        if (!matched) {
          matched = tab;
        }
      }
    } catch {
      continue;
    }
  }

  if (!matched) {
    const created = await chrome.tabs.create({ url: targetUrl, active: false });
    await waitForTabComplete(created.id, 35000);
    await sleep(3000);
    return created;
  }

  if (reloadBeforeRead) {
    await chrome.tabs.reload(matched.id);
    await sleep(300);
    await waitForTabComplete(matched.id, 35000);
    await sleep(3000);
  }
  return matched;
}

// Executed inside page context via chrome.scripting.executeScript
function pageReadAndCheck(params) {
  const resolveNode = (selector) => {
    const sel = String(selector || "").trim();
    if (!sel) return null;
    if (sel.startsWith("xpath=")) {
      const expr = sel.slice(6);
      return document.evaluate(
        expr,
        document,
        null,
        XPathResult.FIRST_ORDERED_NODE_TYPE,
        null
      ).singleNodeValue;
    }
    if (sel.startsWith("text=")) {
      const needle = sel.slice(5).trim().toLowerCase();
      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT);
      let node;
      while ((node = walker.nextNode())) {
        const t = (node.innerText || "").trim().toLowerCase();
        if (t && t.includes(needle) && node.children.length <= 2) {
          return node;
        }
      }
      return null;
    }
    return document.querySelector(sel);
  };

  const parseMetricNumber = (rawText) => {
    if (!rawText) return null;
    const cleaned = String(rawText).trim().replace(/[,$¥€£%\s]/g, "");
    const match = /(-?\d+(?:\.\d+)?)\s*([KMBkmb万亿])?/.exec(cleaned);
    if (!match) return null;
    const base = parseFloat(match[1]);
    if (Number.isNaN(base)) return null;
    const unit = (match[2] || "").toUpperCase();
    const mult = {
      "": 1,
      K: 1e3,
      M: 1e6,
      B: 1e9,
      万: 1e4,
      亿: 1e8,
    };
    return base * (mult[unit] || 1);
  };

  // 1. Check CAPTCHA / login gate first — never bypass
  const lowerUrl = (location.href || "").toLowerCase();
  const authHints = ["/login", "/passport", "/verify", "captcha"];
  for (const h of authHints) {
    if (lowerUrl.includes(h)) {
      return {
        blocked: true,
        reason: `URL redirected to auth/verification gate: ${location.href}`,
        url: location.href,
      };
    }
  }

  const bodyText = ((document.body && document.body.innerText) || "").toLowerCase();
  const keywords = [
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
  ];
  for (const kw of keywords) {
    if (bodyText.includes(kw)) {
      return {
        blocked: true,
        reason: `Detected verification/login prompt keyword: '${kw}'`,
        url: location.href,
      };
    }
  }

  const captchaFrames = document.querySelectorAll(
    'iframe[src*="captcha" i], #captcha-verify-image, [id*="captcha" i][class*="verify" i]'
  );
  for (const el of captchaFrames) {
    const rect = el.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      return {
        blocked: true,
        reason: "Detected visible verification/CAPTCHA element",
        url: location.href,
      };
    }
  }

  // 2. Read configured metrics on this page
  const readings = {};
  const errors = [];
  for (const item of params.metrics || []) {
    try {
      const node = resolveNode(item.selector);
      if (!node) {
        errors.push(`Metric '${item.key}' selector not found: ${item.selector}`);
        continue;
      }
      const rawText = (node.innerText || node.textContent || "").trim();
      let extracted = rawText;
      if (item.regex) {
        const re = new RegExp(item.regex);
        const m = re.exec(rawText);
        if (!m) {
          errors.push(`Metric '${item.key}' regex '${item.regex}' did not match '${rawText}'`);
          continue;
        }
        extracted = m[1] !== undefined ? m[1] : m[0];
      }
      const value = parseMetricNumber(extracted);
      if (value === null) {
        errors.push(`Metric '${item.key}' unparseable text '${rawText}'`);
        continue;
      }
      readings[item.key] = { value, raw: rawText, extracted };
    } catch (err) {
      errors.push(`Metric '${item.key}' error: ${err.message || String(err)}`);
    }
  }

  return {
    blocked: false,
    url: location.href,
    title: document.title,
    readings,
    errors,
  };
}

// Executed inside page context via chrome.scripting.executeScript
async function pageExecuteStop(stopCfg) {
  const resolveNode = (selector) => {
    const sel = String(selector || "").trim();
    if (!sel) return null;
    if (sel.startsWith("xpath=")) {
      return document.evaluate(
        sel.slice(6),
        document,
        null,
        XPathResult.FIRST_ORDERED_NODE_TYPE,
        null
      ).singleNodeValue;
    }
    return document.querySelector(sel);
  };

  const checkStopped = () => {
    const checkSel = String(stopCfg.stopped_check_selector || "").trim();
    if (!checkSel) return null;
    const node = resolveNode(checkSel);
    if (!node) return null;
    const attr = String(stopCfg.stopped_attribute || "aria-checked").trim();
    const expected = String(stopCfg.stopped_value || "false").trim().toLowerCase();
    const actual =
      attr === "text"
        ? (node.innerText || node.textContent || "").trim().toLowerCase()
        : String(node.getAttribute(attr) || "").trim().toLowerCase();
    return actual === expected;
  };

  const waitMs = (ms) => new Promise((r) => setTimeout(r, ms));

  // Pre-check: never click if already stopped!
  const already = checkStopped();
  if (already === true) {
    return {
      ok: true,
      alreadyStopped: true,
      detail: "Target ad switch was already in stopped state; skipped toggle click.",
    };
  }

  const toggleSel = String(stopCfg.toggle_selector || "").trim();
  if (!toggleSel) {
    return { ok: false, alreadyStopped: false, detail: "stop_action.toggle_selector is empty" };
  }

  const toggleNode = resolveNode(toggleSel);
  if (!toggleNode) {
    return { ok: false, alreadyStopped: false, detail: `Toggle selector not found: ${toggleSel}` };
  }

  toggleNode.click();

  const confirmSel = String(stopCfg.confirm_selector || "").trim();
  if (confirmSel) {
    await waitMs(800);
    const confirmNode = resolveNode(confirmSel);
    if (confirmNode) {
      confirmNode.click();
    } else {
      return { ok: false, alreadyStopped: false, detail: `Confirm button not found: ${confirmSel}` };
    }
  }

  const waitSec = Math.max(Number(stopCfg.wait_after_click_seconds || 3), 1);
  await waitMs(waitSec * 1000);

  const verified = checkStopped();
  if (verified === false) {
    return {
      ok: false,
      alreadyStopped: false,
      detail: "Clicked stop toggle, but post-click state check still shows active!",
    };
  }
  if (verified === true) {
    return {
      ok: true,
      alreadyStopped: false,
      detail: "Clicked stop toggle and verified paused state.",
    };
  }
  return {
    ok: true,
    alreadyStopped: false,
    detail: "Clicked stop toggle (no stopped_check_selector configured to verify).",
  };
}

// Executed inside active page context for selector calibration
function pageInspectDom() {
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

  const switches = [];
  const switchNodes = document.querySelectorAll(
    '[role="switch"], input[type="checkbox"], button, [data-testid*="switch" i], [class*="switch" i]'
  );
  for (const el of switchNodes) {
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) continue;
    const text = cleanText(el);
    const role = el.getAttribute("role") || "";
    const cls = String(el.className || "");
    const looksRelevant =
      role === "switch" ||
      el.type === "checkbox" ||
      /pause|stop|off|active|toggle|switch|关闭|暂停|投放|开启/i.test(
        `${text} ${cls} ${el.getAttribute("aria-label") || ""}`
      );
    if (!looksRelevant) continue;
    switches.push({
      tag: el.tagName.toLowerCase(),
      role,
      type: el.type || "",
      aria_checked: el.getAttribute("aria-checked"),
      checked: typeof el.checked === "boolean" ? el.checked : null,
      text: text.slice(0, 80),
      id: el.id || "",
      data_testid: el.getAttribute("data-testid") || "",
      class_name: cls.slice(0, 120),
      suggested_selector: buildHint(el),
    });
    if (switches.length >= 30) break;
  }

  const metricCandidates = [];
  const seen = new Set();
  const numPattern = /^[$¥€£]?\s*\d[\d,.]*\s*(?:[KMBkmb万亿]|%)?$/;
  for (const el of document.querySelectorAll("td, span, strong, div, p, a")) {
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
    switches,
    metric_candidates: metricCandidates,
  };
}

function compareValue(actual, operator, target) {
  const op = String(operator || ">=").trim();
  if (op === ">=") return actual >= target;
  if (op === ">") return actual > target;
  if (op === "<=") return actual <= target;
  if (op === "<") return actual < target;
  if (op === "==") return actual === target;
  throw new Error(`Unsupported operator: ${op}`);
}

async function runCheckCycle({ forceDryRun = false } = {}) {
  if (isCycleRunning) {
    return { ok: false, error: "Check cycle already in progress" };
  }
  isCycleRunning = true;
  const settings = await getSettings();

  try {
    if (!settings.accountName) {
      return { ok: false, error: "未绑定账号名称（accountName）" };
    }
    const cfgResp = await bridgeFetch(
      `/config?account=${encodeURIComponent(settings.accountName)}`,
      { method: "GET" },
      settings
    );

    const globalCfg = cfgResp.global || {};
    const acct = cfgResp.account;
    const acctState = cfgResp.state || {};

    if (globalCfg.poll_interval_seconds) {
      await syncAlarm(Math.max(1, Math.round(Number(globalCfg.poll_interval_seconds) / 60)));
    }

    if (!acct) {
      const msg = `在 watch_config.json 中未找到账号: ${settings.accountName}`;
      await saveSettings({
        lastStatus: { time: new Date().toLocaleString(), status: "error", detail: msg },
      });
      return { ok: false, error: msg };
    }
    if (!acct.enabled) {
      const msg = "该账号在 watch_config.json 中处于 enabled=false 状态，本轮跳过。";
      await saveSettings({
        lastStatus: { time: new Date().toLocaleString(), status: "paused", detail: msg },
      });
      return { ok: true, skipped: true, detail: msg };
    }
    if (acctState.status === "completed_stopped" && !forceDryRun) {
      const msg = "该账号已完成关停（completed_stopped），停止重复检测。";
      await saveSettings({
        lastStatus: { time: new Date().toLocaleString(), status: "completed_stopped", detail: msg },
      });
      return { ok: true, skipped: true, detail: msg };
    }

    const adUrl = String(acct.ad_page_url || "").trim();
    if (!adUrl) {
      throw new Error("ad_page_url 为空");
    }
    const profileUrl = String(acct.profile_url || "").trim();
    const reloadBeforeRead = acct.reload_before_read !== false;
    const matchMode = String(acct.match_mode || "any").toLowerCase();
    const dryRun = Boolean(forceDryRun || globalCfg.dry_run || acct.dry_run);

    const metricsObj = acct.metrics || {};
    const adMetrics = [];
    const profileMetrics = [];
    for (const [key, mCfg] of Object.entries(metricsObj)) {
      if (!mCfg || !mCfg.enabled) continue;
      const item = { key, ...mCfg };
      if (String(mCfg.source || "ad_page").toLowerCase() === "profile") {
        profileMetrics.push(item);
      } else {
        adMetrics.push(item);
      }
    }

    if (adMetrics.length === 0 && profileMetrics.length === 0) {
      throw new Error("没有启用任何指标（metrics.*.enabled）");
    }

    // Read ad_page (always needed for CAPTCHA check & stop action)
    const adTab = await findOrOpenTab(adUrl, reloadBeforeRead);
    const [adExec] = await chrome.scripting.executeScript({
      target: { tabId: adTab.id },
      func: pageReadAndCheck,
      args: [{ metrics: adMetrics }],
    });
    const adRes = adExec && adExec.result;
    if (!adRes) {
      throw new Error("无法在投放页面执行检测脚本");
    }
    if (adRes.blocked) {
      await bridgeFetch(
        "/report",
        {
          method: "POST",
          body: JSON.stringify({
            account_name: acct.account_name,
            container_code: acct.container_code || "extension",
            status: "blocked_auth_or_captcha",
            error: adRes.reason,
            url: adRes.url,
          }),
        },
        settings
      );
      await saveSettings({
        lastStatus: { time: new Date().toLocaleString(), status: "blocked_auth_or_captcha", detail: adRes.reason },
      });
      return { ok: false, blocked: true, error: adRes.reason };
    }

    const allReadings = { ...(adRes.readings || {}) };
    const allErrors = [...(adRes.errors || [])];

    if (profileMetrics.length > 0) {
      if (!profileUrl) {
        throw new Error("指标配置了 source='profile'，但 profile_url 为空");
      }
      const pTab = await findOrOpenTab(profileUrl, reloadBeforeRead);
      const [pExec] = await chrome.scripting.executeScript({
        target: { tabId: pTab.id },
        func: pageReadAndCheck,
        args: [{ metrics: profileMetrics }],
      });
      const pRes = pExec && pExec.result;
      if (!pRes) {
        throw new Error("无法在主页标签页执行检测脚本");
      }
      if (pRes.blocked) {
        await bridgeFetch(
          "/report",
          {
            method: "POST",
            body: JSON.stringify({
              account_name: acct.account_name,
              container_code: acct.container_code || "extension",
              status: "blocked_auth_or_captcha",
              error: pRes.reason,
              url: pRes.url,
            }),
          },
          settings
        );
        await saveSettings({
          lastStatus: { time: new Date().toLocaleString(), status: "blocked_auth_or_captcha", detail: pRes.reason },
        });
        return { ok: false, blocked: true, error: pRes.reason };
      }
      Object.assign(allReadings, pRes.readings || {});
      allErrors.push(...(pRes.errors || []));
    }

    if (allErrors.length > 0) {
      const errMsg = allErrors.join("; ");
      await bridgeFetch(
        "/report",
        {
          method: "POST",
          body: JSON.stringify({
            account_name: acct.account_name,
            container_code: acct.container_code || "extension",
            status: "error",
            error: errMsg,
          }),
        },
        settings
      );
      await saveSettings({
        lastStatus: { time: new Date().toLocaleString(), status: "error", detail: errMsg },
      });
      return { ok: false, error: errMsg };
    }

    const formattedMetrics = {};
    const hits = [];
    const totalEnabled = adMetrics.length + profileMetrics.length;
    for (const item of [...adMetrics, ...profileMetrics]) {
      const r = allReadings[item.key];
      const op = String(item.operator || ">=");
      const target = Number(item.target || 0);
      const matched = compareValue(r.value, op, target);
      const label = String(item.label || item.key);
      formattedMetrics[item.key] = {
        label,
        actual: r.value,
        raw: r.raw,
        operator: op,
        target,
        matched,
      };
      if (matched) {
        hits.push(`${label}: ${r.value} ${op} ${target} (原文: ${r.raw})`);
      }
    }

    const shouldStop = matchMode === "any" ? hits.length > 0 : hits.length === totalEnabled;

    if (!shouldStop) {
      await bridgeFetch(
        "/report",
        {
          method: "POST",
          body: JSON.stringify({
            account_name: acct.account_name,
            container_code: acct.container_code || "extension",
            status: "watching",
            metrics: formattedMetrics,
            dry_run: dryRun,
          }),
        },
        settings
      );
      await saveSettings({
        lastStatus: {
          time: new Date().toLocaleString(),
          status: "watching",
          metrics: formattedMetrics,
          detail: `监控正常 (dry_run=${dryRun})`,
        },
      });
      return { ok: true, status: "watching", metrics: formattedMetrics };
    }

    if (dryRun) {
      await bridgeFetch(
        "/report",
        {
          method: "POST",
          body: JSON.stringify({
            account_name: acct.account_name,
            container_code: acct.container_code || "extension",
            status: "dry_run_hit",
            metrics: formattedMetrics,
            hits,
            dry_run: true,
          }),
        },
        settings
      );
      await saveSettings({
        lastStatus: {
          time: new Date().toLocaleString(),
          status: "dry_run_hit",
          metrics: formattedMetrics,
          detail: `干跑达标未关停: ${hits.join("; ")}`,
        },
      });
      return { ok: true, status: "dry_run_hit", hits, metrics: formattedMetrics };
    }

    // Real stop action inside adTab
    const [stopExec] = await chrome.scripting.executeScript({
      target: { tabId: adTab.id },
      func: pageExecuteStop,
      args: [acct.stop_action || {}],
    });
    const stopRes = (stopExec && stopExec.result) || { ok: false, detail: "No stop result returned" };
    const finalStatus = stopRes.ok ? "completed_stopped" : "stop_failed";

    await bridgeFetch(
      "/report",
      {
        method: "POST",
        body: JSON.stringify({
          account_name: acct.account_name,
          container_code: acct.container_code || "extension",
          status: finalStatus,
          metrics: formattedMetrics,
          hits,
          stop_detail: stopRes.detail,
          error: stopRes.ok ? null : stopRes.detail,
        }),
      },
      settings
    );

    await saveSettings({
      lastStatus: {
        time: new Date().toLocaleString(),
        status: finalStatus,
        metrics: formattedMetrics,
        detail: stopRes.detail,
      },
    });
    return { ok: stopRes.ok, status: finalStatus, detail: stopRes.detail, hits };
  } catch (err) {
    const errMsg = err.message || String(err);
    try {
      await bridgeFetch(
        "/report",
        {
          method: "POST",
          body: JSON.stringify({
            account_name: settings.accountName || "unknown",
            container_code: "extension",
            status: "error",
            error: errMsg,
          }),
        },
        settings
      );
    } catch {
      // Ignore secondary bridge error
    }
    await saveSettings({
      lastStatus: { time: new Date().toLocaleString(), status: "error", detail: errMsg },
    });
    return { ok: false, error: errMsg };
  } finally {
    isCycleRunning = false;
  }
}

chrome.runtime.onInstalled.addListener(() => {
  syncAlarm(5);
});

chrome.runtime.onStartup.addListener(() => {
  syncAlarm(5);
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === ALARM_NAME) {
    runCheckCycle({ forceDryRun: false });
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    if (msg.type === "GET_SETTINGS") {
      sendResponse({ ok: true, settings: await getSettings() });
      return;
    }

    if (msg.type === "SAVE_SETTINGS") {
      const updated = await saveSettings({
        bridgeUrl: msg.bridgeUrl,
        bridgeToken: msg.bridgeToken,
        accountName: msg.accountName,
        enabled: Boolean(msg.enabled),
      });
      await syncAlarm(5);
      sendResponse({ ok: true, settings: updated });
      return;
    }

    if (msg.type === "TEST_BRIDGE") {
      const settings = await saveSettings({
        bridgeUrl: msg.bridgeUrl,
        bridgeToken: msg.bridgeToken,
      });
      const health = await bridgeFetch("/health", { method: "GET" }, settings);
      const cfg = await bridgeFetch("/config", { method: "GET" }, settings);
      sendResponse({
        ok: true,
        health,
        accountNames: cfg.account_names || [],
      });
      return;
    }

    if (msg.type === "RUN_DRY_CHECK") {
      const res = await runCheckCycle({ forceDryRun: true });
      sendResponse({ ...res, settings: await getSettings() });
      return;
    }

    if (msg.type === "INSPECT_ACTIVE_TAB") {
      const settings = await getSettings();
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!tab || !tab.id) {
        sendResponse({ ok: false, error: "未找到当前活动标签页" });
        return;
      }
      const [execRes] = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: pageInspectDom,
      });
      const inspected = execRes && execRes.result;
      if (!inspected) {
        sendResponse({ ok: false, error: "页面脚本未返回探测结果（请确认当前页是普通网页而非 chrome://）" });
        return;
      }
      const saved = await bridgeFetch(
        "/inspect",
        {
          method: "POST",
          body: JSON.stringify({
            account_name: settings.accountName || "active_tab",
            inspected,
          }),
        },
        settings
      );
      sendResponse({ ok: true, saved, inspected });
      return;
    }

    sendResponse({ ok: false, error: `Unknown message type: ${msg.type}` });
  })().catch((err) => {
    sendResponse({ ok: false, error: err.message || String(err) });
  });
  return true;
});
