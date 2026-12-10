function sendMsg(payload) {
  return new Promise((resolve) => {
    chrome.runtime.sendMessage(payload, (resp) => {
      if (chrome.runtime.lastError) {
        resolve({ ok: false, error: chrome.runtime.lastError.message });
        return;
      }
      resolve(resp || { ok: false, error: "Empty response" });
    });
  });
}

function renderStatus(statusObj, extraText = "") {
  const box = document.getElementById("statusBox");
  const lines = [];
  if (extraText) lines.push(extraText);
  if (statusObj && statusObj.status) {
    lines.push(`状态: ${statusObj.status} (${statusObj.time || "-"})`);
    if (statusObj.detail) lines.push(`说明: ${statusObj.detail}`);
    if (statusObj.metrics) {
      for (const m of Object.values(statusObj.metrics)) {
        lines.push(`- ${m.label}: ${m.actual} / 目标 ${m.target} (${m.matched ? "已达标" : "监控中"})`);
      }
    }
  } else if (!extraText) {
    lines.push("尚未运行检测。请先连接本地 bridge_server.py 并绑定账号。");
  }
  box.textContent = lines.join("\n");
}

function populateAccounts(names, current) {
  const select = document.getElementById("accountSelect");
  select.innerHTML = '<option value="">-- 选择 watch_config.json 中的账号 --</option>';
  for (const name of names || []) {
    const opt = document.createElement("option");
    opt.value = name;
    opt.textContent = name;
    if (name === current) opt.selected = true;
    select.appendChild(opt);
  }
}

async function init() {
  const res = await sendMsg({ type: "GET_SETTINGS" });
  if (!res.ok) {
    renderStatus(null, `读取设置失败: ${res.error}`);
    return;
  }
  const s = res.settings;
  document.getElementById("bridgeUrl").value = s.bridgeUrl || "http://127.0.0.1:8765";
  document.getElementById("bridgeToken").value = s.bridgeToken || "";
  document.getElementById("accountName").value = s.accountName || "";
  document.getElementById("enabledCheckbox").checked = Boolean(s.enabled);
  renderStatus(s.lastStatus);
}

document.getElementById("accountSelect").addEventListener("change", (e) => {
  if (e.target.value) {
    document.getElementById("accountName").value = e.target.value;
  }
});

document.getElementById("testBridgeBtn").addEventListener("click", async () => {
  renderStatus(null, "正在连接本地 bridge_server.py ...");
  const res = await sendMsg({
    type: "TEST_BRIDGE",
    bridgeUrl: document.getElementById("bridgeUrl").value.trim(),
    bridgeToken: document.getElementById("bridgeToken").value.trim(),
  });
  if (!res.ok) {
    renderStatus(null, `连接失败: ${res.error}`);
    return;
  }
  populateAccounts(res.accountNames, document.getElementById("accountName").value.trim());
  renderStatus(
    null,
    `连接成功! 已启用账号数: ${(res.health && res.health.enabled_accounts && res.health.enabled_accounts.length) || 0}\n可选账号: ${(res.accountNames || []).join(", ") || "无"}`
  );
});

document.getElementById("saveBtn").addEventListener("click", async () => {
  const res = await sendMsg({
    type: "SAVE_SETTINGS",
    bridgeUrl: document.getElementById("bridgeUrl").value.trim(),
    bridgeToken: document.getElementById("bridgeToken").value.trim(),
    accountName: document.getElementById("accountName").value.trim(),
    enabled: document.getElementById("enabledCheckbox").checked,
  });
  if (!res.ok) {
    renderStatus(null, `保存失败: ${res.error}`);
    return;
  }
  renderStatus(
    res.settings.lastStatus,
    res.settings.enabled
      ? `已保存并启用「${res.settings.accountName}」5 分钟定时盯盘（Win+L 锁屏可继续运行）。`
      : "已保存设置（当前未勾选启用自动盯盘）。"
  );
});

document.getElementById("inspectBtn").addEventListener("click", async () => {
  renderStatus(null, "正在探测当前活动标签页 DOM 元素...");
  const res = await sendMsg({ type: "INSPECT_ACTIVE_TAB" });
  if (!res.ok) {
    renderStatus(null, `探测失败: ${res.error}`);
    return;
  }
  const swCount = (res.inspected && res.inspected.switches && res.inspected.switches.length) || 0;
  const mCount =
    (res.inspected && res.inspected.metric_candidates && res.inspected.metric_candidates.length) || 0;
  renderStatus(
    null,
    `探测完成并已写入: ${(res.saved && res.saved.path) || "logs/last_inspect_latest.json"}\n找到开关候选 ${swCount} 个，数值候选 ${mCount} 个。\n现在可以让 Antigravity 读取该文件为你生成选择器。`
  );
});

document.getElementById("dryRunBtn").addEventListener("click", async () => {
  renderStatus(null, "正在执行单次干跑检测（不点击关闭开关）...");
  const res = await sendMsg({ type: "RUN_DRY_CHECK" });
  const settings = res.settings || {};
  if (!res.ok) {
    renderStatus(settings.lastStatus, `检测未通过: ${res.error || "请检查配置"}`);
    return;
  }
  renderStatus(settings.lastStatus, "单次干跑检测完成！");
});

init();
