const DEFAULT_CONFIG = {
  autoSubmit: false,
  allowIndependentSubmit: false,
  tabOpenDelayMs: 800,
  tabCloseDelayMs: 500,
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Keep MV3 service worker alive across long 50-100+ tab runs (Chrome idles SW after ~30s).
chrome.alarms.create("keepalive", { periodInMinutes: 0.4 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "keepalive") {
    chrome.storage.local.set({ _keepalive: Date.now() });
  }
});

const loadBundledAnswers = async () => {
  try {
    const resp = await fetch(chrome.runtime.getURL("answers.json"));
    if (resp.ok) {
      return await resp.json();
    }
  } catch (err) {
    console.warn("Could not load bundled answers.json:", err);
  }
  return {};
};

chrome.runtime.onInstalled.addListener(async () => {
  const existing = await chrome.storage.local.get(["answers", "config", "queue"]);
  const updates = {};
  if (!existing.answers) {
    updates.answers = await loadBundledAnswers();
  }
  if (!existing.config) {
    updates.config = DEFAULT_CONFIG;
  }
  if (!existing.queue) {
    updates.queue = [];
  }
  if (Object.keys(updates).length > 0) {
    await chrome.storage.local.set(updates);
  }
  await chrome.action.setBadgeBackgroundColor({ color: "#10b981" });
});

const waitForTabLoad = (tabId, timeoutMs = 15000) =>
  new Promise((resolve) => {
    let settled = false;
    const timer = setTimeout(() => {
      if (!settled) {
        settled = true;
        chrome.tabs.onUpdated.removeListener(listener);
        resolve(false);
      }
    }, timeoutMs);

    const listener = (updatedTabId, changeInfo) => {
      if (updatedTabId === tabId && changeInfo.status === "complete") {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          chrome.tabs.onUpdated.removeListener(listener);
          resolve(true);
        }
      }
    };

    chrome.tabs.onUpdated.addListener(listener);
  });

const sendFillMessage = async (tabId, payload) => {
  const invokeWithTimeout = () =>
    Promise.race([
      chrome.tabs.sendMessage(tabId, payload),
      sleep(10000).then(() => ({ status: "failed", filled: 0, submitted: false, reason: "fill_timeout" })),
    ]);

  try {
    return await invokeWithTimeout();
  } catch (_firstErr) {
    try {
      await chrome.scripting.executeScript({
        target: { tabId },
        files: ["content.js"],
      });
      await sleep(300);
      return await invokeWithTimeout();
    } catch (secondErr) {
      return { status: "failed", filled: 0, submitted: false, reason: String(secondErr) };
    }
  }
};

const appendLog = async (entry) => {
  const { logs = [] } = await chrome.storage.local.get("logs");
  const nextLogs = [...logs, entry].slice(-100);
  await chrome.storage.local.set({ logs: nextLogs });
};

const notifyPopup = (state) => {
  chrome.runtime.sendMessage({ action: "progress", state }).catch(() => {
    // Popup is closed; ignore expected disconnect error.
  });
};

let loopActive = false;

const runQueueLoop = async () => {
  if (loopActive) return;
  loopActive = true;

  try {
    chrome.alarms.create("keepalive", { periodInMinutes: 0.4 });
    const store = await chrome.storage.local.get([
      "queue",
      "answers",
      "profile",
      "config",
    ]);

    const queue = Array.isArray(store.queue) ? store.queue : [];
    const answers = store.answers || (await loadBundledAnswers());
    const profile = store.profile || {};
    const config = { ...DEFAULT_CONFIG, ...(store.config || {}) };

    let appliedCount = 0;
    let skippedCount = 0;
    let failedCount = 0;
    const totalCount = queue.length;

    await chrome.storage.local.set({
      running: true,
      appliedCount: 0,
      skippedCount: 0,
      failedCount: 0,
      totalCount,
    });
    await chrome.action.setBadgeText({ text: totalCount > 0 ? `0/${totalCount}` : "" });

    for (let i = 0; i < queue.length; i += 1) {
      const { running, _panic } = await chrome.storage.local.get(["running", "_panic"]);
      if (!running || _panic) {
        await appendLog(_panic ? `[PANIC] Halted at ${i}/${totalCount}` : `[STOPPED] Halted at ${i}/${totalCount}`);
        break;
      }

      const url = queue[i];
      let tabId = null;

      try {
        const tab = await chrome.tabs.create({ url, active: false });
        tabId = tab.id;
        await waitForTabLoad(tabId, 15000);
        await sleep(500); // Allow React hydration before fill

        const res = await sendFillMessage(tabId, {
          action: "fill",
          answers,
          profile,
          // Independent extension submission is disabled; use guarded Python runner.
          autoSubmit: false,
        });

        const status = res?.status || "filled";
        if (status === "submitted" || res?.submitted) {
          appliedCount += 1;
        } else if (status === "skipped") {
          skippedCount += 1;
        } else if (status === "failed") {
          failedCount += 1;
        } else {
          appliedCount += 1;
        }

        await appendLog(
          `[${i + 1}/${totalCount}] ${status.toUpperCase()} filled=${res?.filled ?? 0} ${url}${
            res?.reason ? ` (${res.reason})` : ""
          }`
        );

        await sleep(Number(config.tabCloseDelayMs) || 500);
      } catch (err) {
        failedCount += 1;
        await appendLog(`[${i + 1}/${totalCount}] ERROR ${url} -> ${String(err)}`);
      } finally {
        if (tabId !== null) {
          try {
            await chrome.tabs.remove(tabId);
          } catch (_closeErr) {
            // Tab may already be closed.
          }
        }
      }

      const progressState = {
        running: true,
        appliedCount,
        skippedCount,
        failedCount,
        totalCount,
      };
      await chrome.storage.local.set(progressState);
      await chrome.action.setBadgeText({ text: `${appliedCount}/${totalCount}` });

      if ((i + 1) % 5 === 0 || i === queue.length - 1) {
        notifyPopup(progressState);
      }

      if (i < queue.length - 1) {
        await sleep(Number(config.tabOpenDelayMs) || 800);
      }
    }

    await chrome.storage.local.set({ running: false });
    notifyPopup({
      running: false,
      appliedCount,
      skippedCount,
      failedCount,
      totalCount,
    });
  } finally {
    loopActive = false;
  }
};

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.action === "start") {
    sendResponse({
      ok: false,
      disabled: true,
      reason: "Independent extension submission is disabled; use the guarded Python runner.",
    });
    return false;
  }

  if (message?.action === "stop" || message?.action === "panic") {
    const updates = { running: false };
    if (message.action === "panic") {
      updates._panic = true;
    }
    chrome.storage.local.set(updates).then(() => {
      sendResponse({ ok: true });
    });
    return true;
  }

  if (message?.action === "getState") {
    chrome.storage.local
      .get(["running", "_panic", "appliedCount", "skippedCount", "failedCount", "totalCount", "logs", "queue"])
      .then((data) => sendResponse(data));
    return true;
  }

  return false;
});
