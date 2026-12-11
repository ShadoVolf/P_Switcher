/* P_Switcher - веб-консоль: логика страницы (без сборки, обычная раскладка). */
"use strict";

const TOKEN_KEY = "psw-console-token";
const MAX_LOG_LINES = 500;

const $ = (id) => document.getElementById(id);

const el = {
  conn: $("conn"),
  version: $("version"),
  authCard: $("auth-card"),
  token: $("token"),
  authError: $("auth-error"),
  autoreplace: $("autoreplace"),
  layout: $("layout"),
  hook: $("hook"),
  rmb: $("rmb"),
  net: $("net"),
  aiProfile: $("ai-profile"),
  btnLayout: $("btn-layout"),
  word: $("word"),
  btnExclude: $("btn-exclude"),
  wordError: $("word-error"),
  settings: $("settings"),
  saveError: $("save-error"),
  logs: $("logs"),
  logCount: $("log-count"),
};

let logLines = 0;

function getToken() {
  return localStorage.getItem(TOKEN_KEY) || "";
}

function setToken(token) {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

async function api(path, options = {}) {
  const headers = options.headers || {};
  const token = getToken();
  if (token) {
    headers["X-PSW-Token"] = token;
  }
  const response = await fetch(path, { ...options, headers });
  if (response.status === 401) {
    showAuth(true, "Неверный или пустой токен.");
    throw new Error("401");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = data && data.detail ? String(data.detail) : "ошибка " + response.status;
    throw new Error(detail);
  }
  return data;
}

function showAuth(visible, message) {
  el.authCard.hidden = !visible;
  el.authError.hidden = !message;
  el.authError.textContent = message || "";
  if (visible) {
    el.conn.textContent = "нужен токен";
    el.conn.className = "badge badge-off";
  }
}

function setConn(text, on) {
  el.conn.textContent = text;
  el.conn.className = "badge " + (on ? "badge-on" : "badge-off");
}

function renderStatus(s) {
  el.version.textContent = "v" + s.version;
  el.autoreplace.checked = !!s.autoreplace;
  el.layout.textContent = s.layout ? s.layout.toUpperCase() : "-";
  el.hook.textContent = s.hook_running ? "работает" : "остановлен";
  const rmbNames = { off: "выключено", ctrl_right: "Ctrl+ПКМ", right: "любая ПКМ" };
  el.rmb.textContent = rmbNames[s.right_click] || s.right_click;
  el.net.textContent = s.network_local_only ? "только внутренняя" : "обычная";
  renderProfiles(s.ai_profiles || [], s.ai_profile);
}

function renderProfiles(profiles, active) {
  const current = el.aiProfile.value;
  const needRebuild = el.aiProfile.dataset.signature !== profiles.join(",");
  if (needRebuild) {
    el.aiProfile.dataset.signature = profiles.join(",");
    el.aiProfile.textContent = "";
    for (const name of profiles) {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = name;
      el.aiProfile.appendChild(option);
    }
  }
  if (profiles.includes(active)) {
    el.aiProfile.value = active;
  } else if (profiles.includes(current)) {
    el.aiProfile.value = current;
  }
}

function appendLog(record) {
  const line = document.createElement("p");
  line.className = "log-line log-" + record.level;
  const time = document.createElement("span");
  time.className = "log-time";
  time.textContent = "[" + record.time + "] ";
  line.appendChild(time);
  line.appendChild(document.createTextNode(record.level + " " + record.message));
  const atBottom =
    el.logs.scrollTop + el.logs.clientHeight >= el.logs.scrollHeight - 30;
  el.logs.appendChild(line);
  logLines += 1;
  while (logLines > MAX_LOG_LINES && el.logs.firstChild) {
    el.logs.removeChild(el.logs.firstChild);
    logLines -= 1;
  }
  el.logCount.textContent = "строк: " + logLines;
  if (atBottom) {
    el.logs.scrollTop = el.logs.scrollHeight;
  }
}

async function loadSettings() {
  const data = await api("/api/settings");
  el.settings.value = JSON.stringify(data, null, 2);
  el.saveError.hidden = true;
}

async function saveSettings() {
  let payload;
  try {
    payload = JSON.parse(el.settings.value);
  } catch (err) {
    el.saveError.hidden = false;
    el.saveError.textContent = "JSON не разобран: " + err.message;
    return;
  }
  try {
    const data = await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    el.settings.value = JSON.stringify(data.settings, null, 2);
    el.saveError.hidden = false;
    el.saveError.className = "muted";
    el.saveError.textContent = "Сохранено и применено без перезапуска.";
    setTimeout(() => {
      el.saveError.hidden = true;
      el.saveError.className = "error";
    }, 4000);
  } catch (err) {
    if (err.message !== "401") {
      el.saveError.hidden = false;
      el.saveError.textContent = err.message;
    }
  }
}

async function toggleAutoreplace() {
  // смена не по клику чекбокса: сначала спрашиваем сервер, затем рисуем ответ
  el.autoreplace.checked = !el.autoreplace.checked;
  const enabled = el.autoreplace.checked;
  el.autoreplace.checked = !enabled;
  try {
    const data = await api("/api/autoreplace", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
    el.autoreplace.checked = data.autoreplace;
  } catch (err) {
    if (err.message !== "401") {
      appendLog({ time: now(), level: "ERROR", message: err.message });
    }
  }
}

function now() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds());
}

async function switchLayout() {
  el.btnLayout.disabled = true;
  try {
    await api("/api/layout", { method: "POST" });
  } catch (err) {
    if (err.message !== "401") {
      appendLog({ time: now(), level: "ERROR", message: err.message });
    }
  } finally {
    el.btnLayout.disabled = false;
  }
}

async function activateProfile() {
  const name = el.aiProfile.value;
  if (!name) {
    return;
  }
  try {
    await api("/api/ai/profile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
  } catch (err) {
    if (err.message !== "401") {
      appendLog({ time: now(), level: "ERROR", message: err.message });
    }
  }
}

async function excludeWord() {
  const word = el.word.value.trim();
  el.wordError.hidden = true;
  if (!word) {
    return;
  }
  try {
    await api("/api/word/exclude", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ word }),
    });
    el.word.value = "";
    el.wordError.hidden = false;
    el.wordError.className = "muted";
    el.wordError.textContent = "Слово \"" + word + "\" добавлено в исключения.";
    setTimeout(() => {
      el.wordError.hidden = true;
      el.wordError.className = "error";
    }, 4000);
  } catch (err) {
    if (err.message !== "401") {
      el.wordError.hidden = false;
      el.wordError.textContent = err.message;
    }
  }
}

async function tryLogin() {
  setToken(el.token.value.trim());
  try {
    await api("/api/status");
    showAuth(false, "");
    startWs();
  } catch (err) {
    showAuth(true, "Неверный токен.");
  }
}

let ws = null;

function startWs() {
  if (ws) {
    ws.close();
  }
  const proto = location.protocol === "https:" ? "wss://" : "ws://";
  const token = getToken();
  const suffix = token ? "?token=" + encodeURIComponent(token) : "";
  ws = new WebSocket(proto + location.host + "/ws" + suffix);
  ws.onopen = () => setConn("соединено", true);
  ws.onclose = () => setConn("нет соединения", false);
  ws.onmessage = (event) => {
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch (err) {
      return;
    }
    if (msg.type === "status") {
      renderStatus(msg.data);
    } else if (msg.type === "log") {
      appendLog(msg.record);
    }
  };
}

async function init() {
  el.autoreplace.addEventListener("change", toggleAutoreplace);
  el.btnLayout.addEventListener("click", switchLayout);
  el.aiProfile.addEventListener("change", activateProfile);
  el.btnExclude.addEventListener("click", excludeWord);
  el.word.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      excludeWord();
    }
  });
  $("btn-save").addEventListener("click", saveSettings);
  $("btn-reload").addEventListener("click", () => {
    loadSettings().catch((err) => {
      if (err.message !== "401") {
        el.saveError.hidden = false;
        el.saveError.textContent = err.message;
      }
    });
  });
  $("btn-clear").addEventListener("click", () => {
    el.logs.textContent = "";
    logLines = 0;
    el.logCount.textContent = "";
  });
  $("btn-login").addEventListener("click", tryLogin);
  el.token.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      tryLogin();
    }
  });

  try {
    const status = await api("/api/status");
    renderStatus(status);
    showAuth(false, "");
    await loadSettings();
    startWs();
  } catch (err) {
    if (err.message === "401") {
      el.token.value = getToken();
      return; // карточка входа уже показана в api()
    }
    setConn("ошибка: " + err.message, false);
  }
}

init();
