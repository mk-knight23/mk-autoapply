const urlsInput = document.getElementById("urls-input");
const answersInput = document.getElementById("answers-input");
const loadUrlsBtn = document.getElementById("load-urls-btn");
const clearUrlsBtn = document.getElementById("clear-urls-btn");
const saveAnswersBtn = document.getElementById("save-answers-btn");
const startBtn = document.getElementById("start-btn");
const stopBtn = document.getElementById("stop-btn");
const panicBtn = document.getElementById("panic-btn");
const autoSubmitToggle = document.getElementById("auto-submit-toggle");
const statusBadge = document.getElementById("status-badge");
const counterDisplay = document.getElementById("counter-display");
const activityLog = document.getElementById("activity-log");
const saveMsg = document.getElementById("save-msg");
const queueFileInput = document.getElementById("queue-file");
const answersFileInput = document.getElementById("answers-file");
const profileFileInput = document.getElementById("profile-file");

const flashMessage = (text, isError = false) => {
  saveMsg.textContent = text;
  saveMsg.style.color = isError ? "#f87171" : "#34d399";
  setTimeout(() => {
    saveMsg.textContent = "";
  }, 2500);
};

const parseQueueLines = (rawText) => {
  const urls = [];
  for (const rawLine of rawText.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) continue;
    if (line.startsWith("{")) {
      try {
        const obj = JSON.parse(line);
        if (obj.url) urls.push(String(obj.url).trim());
      } catch (_err) {
        // Ignore malformed JSON line
      }
    } else if (/^https?:\/\//i.test(line)) {
      urls.push(line);
    }
  }
  return [...new Set(urls)];
};

const renderState = (state) => {
  const running = Boolean(state.running);
  const panic = Boolean(state._panic);
  const applied = Number(state.appliedCount || 0);
  const total = Number(state.totalCount ?? (state.queue ? state.queue.length : 0));

  statusBadge.textContent = panic ? "PANIC" : running ? "RUNNING" : "IDLE";
  statusBadge.className = `badge ${panic ? "badge-panic" : running ? "badge-running" : "badge-idle"}`;
  counterDisplay.textContent = `Applied: ${applied} / Total: ${total}`;

  if (Array.isArray(state.logs) && state.logs.length > 0) {
    activityLog.textContent = state.logs.slice(-20).join("\n");
    activityLog.scrollTop = activityLog.scrollHeight;
  }
};

const loadInitialData = async () => {
  const store = await chrome.storage.local.get([
    "queue",
    "answers",
    "config",
    "running",
    "_panic",
    "appliedCount",
    "totalCount",
    "logs",
  ]);

  if (Array.isArray(store.queue) && store.queue.length > 0) {
    urlsInput.value = store.queue.join("\n");
  }

  let answers = store.answers;
  if (!answers) {
    const resp = await fetch(chrome.runtime.getURL("answers.json"));
    answers = await resp.json();
    await chrome.storage.local.set({ answers });
  }
  answersInput.value = JSON.stringify(answers, null, 2);

  if (store.config && typeof store.config.autoSubmit === "boolean") {
    autoSubmitToggle.checked = store.config.autoSubmit;
  }

  renderState(store);
};

const saveAnswersFromTextarea = async () => {
  try {
    const parsed = JSON.parse(answersInput.value);
    await chrome.storage.local.set({ answers: parsed });
    flashMessage("Answers saved");
  } catch (_err) {
    flashMessage("Invalid JSON", true);
  }
};

loadUrlsBtn.addEventListener("click", async () => {
  const queue = parseQueueLines(urlsInput.value);
  await chrome.storage.local.set({
    queue,
    totalCount: queue.length,
    appliedCount: 0,
  });
  urlsInput.value = queue.join("\n");
  flashMessage(`Loaded ${queue.length} URLs`);
  renderState({ running: false, appliedCount: 0, totalCount: queue.length });
});

clearUrlsBtn.addEventListener("click", async () => {
  urlsInput.value = "";
  await chrome.storage.local.set({ queue: [], totalCount: 0, appliedCount: 0, logs: [] });
  activityLog.textContent = "Queue cleared.";
  renderState({ running: false, appliedCount: 0, totalCount: 0 });
});

answersInput.addEventListener("blur", saveAnswersFromTextarea);
saveAnswersBtn.addEventListener("click", saveAnswersFromTextarea);

autoSubmitToggle.addEventListener("change", async () => {
  const { config = {} } = await chrome.storage.local.get("config");
  await chrome.storage.local.set({
    config: { ...config, autoSubmit: autoSubmitToggle.checked },
  });
  flashMessage(`Auto-submit ${autoSubmitToggle.checked ? "ON" : "OFF"}`);
});

startBtn.addEventListener("click", async () => {
  const { _panic } = await chrome.storage.local.get("_panic");
  if (_panic) {
    if (!window.confirm("PANIC flag is set. Clear it and start?")) return;
    await chrome.storage.local.remove("_panic");
  }
  await saveAnswersFromTextarea();
  const queue = parseQueueLines(urlsInput.value);
  if (queue.length > 0) {
    await chrome.storage.local.set({ queue, totalCount: queue.length });
  }
  await chrome.runtime.sendMessage({ action: "start" });
  renderState({ running: true, _panic: false, appliedCount: 0, totalCount: queue.length });
});

stopBtn.addEventListener("click", async () => {
  await chrome.runtime.sendMessage({ action: "stop" });
  flashMessage("Stopping...");
});

panicBtn.addEventListener("click", async () => {
  await chrome.storage.local.set({ _panic: true, running: false });
  await chrome.runtime.sendMessage({ action: "panic" });
  flashMessage("PANIC — halting", true);
  renderState({ running: false, _panic: true, appliedCount: 0, totalCount: 0 });
});

queueFileInput.addEventListener("change", async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  const text = await file.text();
  urlsInput.value = text;
  loadUrlsBtn.click();
});

answersFileInput.addEventListener("change", async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  const text = await file.text();
  answersInput.value = text;
  await saveAnswersFromTextarea();
});

profileFileInput.addEventListener("change", async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  try {
    const profile = JSON.parse(await file.text());
    await chrome.storage.local.set({ profile });
    flashMessage("Profile imported");
  } catch (_err) {
    flashMessage("Invalid profile JSON", true);
  }
});

chrome.runtime.onMessage.addListener((message) => {
  if (message?.action === "progress" && message.state) {
    chrome.storage.local.get(["logs", "_panic"]).then(({ logs, _panic }) => {
      renderState({ ...message.state, logs, _panic });
    });
  }
});

loadInitialData();
