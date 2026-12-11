/* P_Switcher - веб-консоль: логика страницы (без сборки, обычная раскладка).
   Вкладки повторяют окно настроек: Автозамена, Горячие клавиши,
   Онлайн-проверка, Перевод, Сеть, Веб-консоль, AI-подключения,
   Исключения, Шаблоны, Словари; плюс Состояние и Журнал. */
"use strict";

const TOKEN_KEY = "psw-console-token";
const MAX_LOG_LINES = 500;
const LOG_RANK = { DEBUG: 10, INFO: 20, WARNING: 30, ERROR: 40, CRITICAL: 50 };

const $ = (id) => document.getElementById(id);

/* --- описание вкладок: поля привязаны к путям config.json --- */

const ACTION_LABELS = {
  convert_last_word: "Конвертация последнего слова",
  convert_selection: "Конвертация выделенного текста",
  switch_layout: "Смена раскладки (EN<->RU)",
  toggle_autoreplace: "Вкл/выкл автопереключения",
  check_typos: "Проверка опечаток (офлайн)",
  check_spelling: "Проверка орфографии онлайн",
  ai_correct: "AI-коррекция",
  translate_selection: "Перевод выделенного текста (LLM)",
  ai_convert_last_word: "AI-исправление последнего слова (LLM)",
  clipboard_window: "Буфер обмена и шаблоны",
};

const ENUMS = {
  service: [
    ["yandex", "Яндекс Спеллер"],
    ["languagetool", "LanguageTool"],
  ],
  language: [
    ["auto", "Авто (по буквам)"],
    ["ru", "Русский"],
    ["en", "Английский"],
  ],
  target_lang: [
    ["auto", "Авто (противоположный исходному)"],
    ["ru", "Русский"],
    ["en", "Английский"],
  ],
  right_click: [
    ["off", "Выключено"],
    ["ctrl_right", "Ctrl+ПКМ"],
    ["right", "Любая ПКМ"],
  ],
  provider: [
    ["ollama", "Ollama (локально)"],
    ["openrouter", "OpenRouter"],
    ["groq", "Groq"],
    ["custom", "Свой сервер"],
  ],
  dict_lang: [
    ["auto", "Авто (определит LLM)"],
    ["ru", "Русский"],
    ["en", "Английский"],
  ],
};

const PROFILE_FIELDS = [
  { key: "name", label: "Имя профиля", type: "str" },
  { key: "provider", label: "Провайдер", type: "enum", options: "provider" },
  { key: "base_url", label: "Базовый URL (пусто - пресет провайдера)", type: "str" },
  { key: "model", label: "Модель (пусто - пресет провайдера)", type: "str" },
  { key: "api_key_encrypted", label: "Ключ API (**** - не менять)", type: "password" },
  { key: "fallback_models", label: "Запасные модели (по одной в строке)", type: "lines" },
  { key: "timeout_s", label: "Таймаут, с", type: "float" },
  { key: "proxy", label: "Прокси (http/socks5, пусто - без)", type: "str" },
];

const TABS = [
  { id: "status", title: "Состояние", static: true },
  {
    id: "autoreplace",
    title: "Автозамена",
    fields: [
      { path: ["autoreplace_enabled"], type: "bool", label: "Автопереключение раскладки (по пробелу)" },
      { path: ["min_word_len"], type: "int", label: "Минимальная длина слова", min: 1, max: 20 },
      { path: ["autostart"], type: "bool", label: "Запускать при входе в Windows" },
      { path: ["excluded_words"], type: "lines", label: "Слова-исключения (детектор их не переключает)" },
    ],
  },
  {
    id: "hotkeys",
    title: "Горячие клавиши",
    note: "Имена клавиш через +, например Shift+Pause, Ctrl+Alt+Insert. Пустое поле - действие выключено.",
    fields: Object.keys(ACTION_LABELS).map((action) => ({
      path: ["hotkeys", action],
      type: "hotkey",
      label: ACTION_LABELS[action],
    })),
  },
  {
    id: "spellcheck",
    title: "Онлайн-проверка",
    fields: [
      { path: ["spellcheck", "service"], type: "enum", label: "Сервис проверки", options: "service" },
      { path: ["spellcheck", "languagetool_url"], type: "str", label: "Базовый URL LanguageTool (свой сервер)" },
      { path: ["spellcheck", "languagetool_disable_style"], type: "bool", label: "Отключать стилистические правила LanguageTool" },
      { path: ["spellcheck", "language"], type: "enum", label: "Язык проверки", options: "language" },
    ],
  },
  {
    id: "translate",
    title: "Перевод",
    fields: [
      { path: ["translate", "enabled"], type: "bool", label: "Смена языка текста через LLM включена" },
      { path: ["translate", "target_lang"], type: "enum", label: "Целевой язык перевода", options: "target_lang" },
      { path: ["translate", "right_click"], type: "enum", label: "Меню перевода по правой кнопке мыши", options: "right_click" },
      { path: ["translate", "right_click_remote_off"], type: "bool", label: "Выключать мышиный хук в удалённых сессиях (RDP)" },
    ],
  },
  {
    id: "network",
    title: "Сеть",
    fields: [
      { path: ["network", "local_network_only"], type: "bool", label: "Только внутренняя сеть (сторонние сервисы запрещены)" },
    ],
  },
  {
    id: "web",
    title: "Веб-консоль",
    fields: [
      { path: ["web_console", "enabled"], type: "bool", label: "Включить веб-консоль" },
      { path: ["web_console", "host"], type: "str", label: "Адрес привязки (127.0.0.1 - только этот ПК, 0.0.0.0 - из сети)" },
      { path: ["web_console", "port"], type: "int", label: "Порт", min: 1, max: 65535 },
      { path: ["web_console", "token"], type: "password", label: "Токен доступа (пусто - без авторизации)" },
    ],
  },
  {
    id: "ai",
    title: "AI-подключения",
    note: "Ключи API хранятся зашифрованными (DPAPI): **** - ключ не меняется, новый текст - ключ заменяется.",
    fields: [
      { path: ["ai", "max_edits_warning"], type: "int", label: "Предупреждение при числе правок", min: 1, max: 1000 },
      { path: ["ai", "log_prompts"], type: "bool", label: "Логировать запросы к LLM (промпты попадают в журнал)" },
      { path: ["ai", "autoreplace_llm"], type: "bool", label: "AI-автозамена слова по пробелу (текст слова отправляется в LLM)" },
    ],
    profiles: true,
  },
  {
    id: "exclusions",
    title: "Исключения",
    fields: [
      { path: ["excluded_apps"], type: "lines", label: "Приложения-исключения (имя exe, строчными, без .exe)" },
    ],
  },
  { id: "templates", title: "Шаблоны", templates: true },
  {
    id: "dicts",
    title: "Словари",
    dictTab: true,
    fields: [
      { path: ["dict_dir"], type: "str", label: "Каталог пользовательских словарей (en.txt / ru.txt, пусто - рядом с config.json)" },
    ],
  },
  { id: "logs", title: "Журнал", static: true },
];

/* --- состояние страницы --- */

let settings = null; // последняя полученная копия настроек (маскированная)
let profileDrafts = [];
let activeProfileName = "";
let templateDrafts = [];
let logPaused = false;
let pendingLogs = [];

/* --- утилиты --- */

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
  $("auth-card").hidden = !visible;
  const err = $("auth-error");
  err.hidden = !message;
  err.textContent = message || "";
  if (visible) {
    setConn("нужен токен", false);
  }
}

function setConn(text, on) {
  const conn = $("conn");
  conn.textContent = text;
  conn.className = "badge " + (on ? "badge-on" : "badge-off");
}

function getPath(obj, path) {
  let cur = obj;
  for (const key of path) {
    if (cur == null) {
      return undefined;
    }
    cur = cur[key];
  }
  return cur;
}

function setPath(obj, path, value) {
  const parent = getPath(obj, path.slice(0, -1));
  if (parent && typeof parent === "object") {
    parent[path[path.length - 1]] = value;
  }
}

function now() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds());
}

function syncSettingValue(path, value) {
  /* Быстрое действие изменило настройку на сервере: держим форму вкладки
     в синхроне, иначе «Сохранить» вернёт устаревшее значение. */
  if (settings) {
    setPath(settings, path, value);
  }
  const el = document.querySelector('[data-path="' + path.join(".") + '"]');
  if (el) {
    if (el.type === "checkbox") {
      el.checked = !!value;
    } else if (el.dataset.type === "lines") {
      el.value = Array.isArray(value) ? value.join("\n") : "";
    } else {
      el.value = value == null ? "" : String(value);
    }
  }
}

/* --- построение вкладок --- */

function buildTabs() {
  const nav = $("tabs");
  nav.textContent = "";
  const pages = $("pages");
  for (const tab of TABS) {
    const btn = document.createElement("button");
    btn.className = "tab-btn";
    btn.dataset.tab = tab.id;
    btn.textContent = tab.title;
    btn.addEventListener("click", () => selectTab(tab.id));
    nav.appendChild(btn);
    if (!tab.static) {
      pages.appendChild(buildPage(tab));
    }
  }
}

function selectTab(tabId) {
  for (const btn of document.querySelectorAll(".tab-btn")) {
    btn.classList.toggle("active", btn.dataset.tab === tabId);
  }
  for (const page of document.querySelectorAll(".page")) {
    page.hidden = page.id !== "page-" + tabId;
  }
}

function buildPage(tab) {
  const page = document.createElement("section");
  page.className = "page card";
  page.id = "page-" + tab.id;

  const h2 = document.createElement("h2");
  h2.textContent = tab.title;
  page.appendChild(h2);

  if (tab.note) {
    const note = document.createElement("p");
    note.className = "muted";
    note.textContent = tab.note;
    page.appendChild(note);
  }

  for (const field of tab.fields || []) {
    page.appendChild(buildField(field));
  }

  if (tab.profiles) {
    page.appendChild(buildProfilesBox());
  }
  if (tab.templates) {
    page.appendChild(buildTemplatesBox());
  }
  if (tab.dictTab) {
    page.appendChild(buildDictBox());
  }

  const row = document.createElement("div");
  row.className = "row";
  const save = document.createElement("button");
  save.className = "primary";
  save.textContent = "Сохранить";
  save.addEventListener("click", () => saveTab(tab.id, save));
  row.appendChild(save);
  const reload = document.createElement("button");
  reload.textContent = "Перечитать";
  reload.addEventListener("click", () => loadSettings());
  row.appendChild(reload);
  page.appendChild(row);

  const err = document.createElement("p");
  err.className = "save-error error";
  err.hidden = true;
  page.appendChild(err);
  return page;
}

function buildField(field) {
  const wrap = document.createElement("div");
  wrap.className = "field field-" + field.type;
  const label = document.createElement("label");
  label.textContent = field.label;
  if (field.type === "bool") {
    const input = document.createElement("input");
    input.type = "checkbox";
    input.dataset.path = field.path.join(".");
    label.className = "inline";
    label.textContent = "";
    label.appendChild(input);
    label.appendChild(document.createTextNode(" " + field.label));
    wrap.appendChild(label);
    return wrap;
  }
  wrap.appendChild(label);
  let input;
  if (field.type === "enum") {
    input = document.createElement("select");
    for (const [value, name] of ENUMS[field.options]) {
      const opt = document.createElement("option");
      opt.value = value;
      opt.textContent = name;
      input.appendChild(opt);
    }
  } else {
    input = document.createElement("input");
    if (field.type === "int" || field.type === "float") {
      input.type = "number";
      if (field.min !== undefined) {
        input.min = String(field.min);
      }
      if (field.max !== undefined) {
        input.max = String(field.max);
      }
      if (field.type === "float") {
        input.step = "0.5";
      }
    } else if (field.type === "password") {
      input.type = "password";
    } else if (field.type === "lines") {
      input = document.createElement("textarea");
      input.rows = 4;
      input.spellcheck = false;
    } else {
      input.type = "text";
    }
  }
  input.dataset.path = field.path.join(".");
  input.dataset.type = field.type;
  if (input.tagName === "INPUT") {
    input.spellcheck = false;
  }
  wrap.appendChild(input);
  return wrap;
}

function buildProfilesBox() {
  const box = document.createElement("div");
  box.id = "ai-profiles-box";
  const h3 = document.createElement("h3");
  h3.textContent = "Профили подключений";
  box.appendChild(h3);
  const list = document.createElement("div");
  list.id = "ai-profiles";
  box.appendChild(list);
  const row = document.createElement("div");
  row.className = "row";
  const add = document.createElement("button");
  add.textContent = "Добавить профиль";
  add.addEventListener("click", addProfile);
  row.appendChild(add);
  box.appendChild(row);
  return box;
}

function buildTemplatesBox() {
  const box = document.createElement("div");
  box.id = "templates-box";
  const note = document.createElement("p");
  note.className = "muted";
  note.textContent =
    "Шаблоны вставляются из окна буфера обмена (хоткей по умолчанию Ctrl+`). " +
    "Подстановки: {date}, {time}, {datetime}. Пустой хоткей - без своего сочетания.";
  box.appendChild(note);
  const list = document.createElement("div");
  list.id = "templates-list";
  box.appendChild(list);
  const row = document.createElement("div");
  row.className = "row";
  const add = document.createElement("button");
  add.textContent = "Добавить шаблон";
  add.addEventListener("click", addTemplate);
  row.appendChild(add);
  box.appendChild(row);
  return box;
}

function buildDictBox() {
  const box = document.createElement("div");
  box.id = "dict-box";
  const h3 = document.createElement("h3");
  h3.textContent = "Новое слово (отбор через LLM)";
  box.appendChild(h3);
  const note = document.createElement("p");
  note.className = "muted";
  note.textContent =
    "LLM проверяет, настоящее ли это слово и к какому языку относится; " +
    "подтверждённое слово попадает в en.txt или ru.txt и детектор сразу его знает.";
  box.appendChild(note);
  const row = document.createElement("div");
  row.className = "row";
  const word = document.createElement("input");
  word.id = "dict-word";
  word.placeholder = "слово";
  word.spellcheck = false;
  row.appendChild(word);
  const lang = document.createElement("select");
  lang.id = "dict-lang";
  for (const [value, name] of ENUMS.dict_lang) {
    const opt = document.createElement("option");
    opt.value = value;
    opt.textContent = name;
    lang.appendChild(opt);
  }
  row.appendChild(lang);
  const add = document.createElement("button");
  add.id = "btn-dict";
  add.className = "primary";
  add.textContent = "Добавить";
  add.addEventListener("click", addDictWord);
  row.appendChild(add);
  box.appendChild(row);
  const status = document.createElement("p");
  status.id = "dict-status";
  status.className = "muted";
  box.appendChild(status);
  return box;
}

/* --- заполнение полей из настроек --- */

function fillInputs(root) {
  for (const input of root.querySelectorAll("[data-path]")) {
    const value = getPath(settings, input.dataset.path.split("."));
    const type = input.dataset.type;
    if (input.type === "checkbox") {
      input.checked = !!value;
    } else if (type === "lines") {
      input.value = Array.isArray(value) ? value.join("\n") : "";
    } else if (type === "hotkey") {
      input.value = value == null ? "" : String(value);
      input.placeholder = "выключено";
    } else if (type === "password") {
      input.value = value ? String(value) : "";
    } else {
      input.value = value == null ? "" : String(value);
    }
  }
}

function loadProfiles() {
  const ai = (settings && settings.ai) || { profiles: [], active_profile: "" };
  profileDrafts = (ai.profiles || []).map((p) => ({
    name: p.name || "",
    provider: p.provider || "ollama",
    base_url: p.base_url || "",
    model: p.model || "",
    api_key_encrypted: p.api_key_encrypted || "",
    fallback_models: Array.isArray(p.fallback_models) ? p.fallback_models : [],
    timeout_s: typeof p.timeout_s === "number" ? p.timeout_s : 30,
    proxy: p.proxy || "",
  }));
  activeProfileName = ai.active_profile || "";
  renderProfiles();
}

function renderProfiles() {
  const list = $("ai-profiles");
  list.textContent = "";
  profileDrafts.forEach((draft, idx) => {
    list.appendChild(buildProfileCard(draft, idx));
  });
}

function buildProfileCard(draft, idx) {
  const card = document.createElement("div");
  card.className = "profile-card";
  const head = document.createElement("div");
  head.className = "profile-head";
  const radioLabel = document.createElement("label");
  radioLabel.className = "inline";
  const radio = document.createElement("input");
  radio.type = "radio";
  radio.name = "active-profile";
  radio.checked = draft.name === activeProfileName;
  radio.addEventListener("change", () => {
    activeProfileName = draft.name;
  });
  radioLabel.appendChild(radio);
  radioLabel.appendChild(document.createTextNode(" активный"));
  head.appendChild(radioLabel);
  const mark = document.createElement("span");
  mark.className = "profile-index muted";
  mark.textContent = "#" + (idx + 1);
  head.appendChild(mark);
  const remove = document.createElement("button");
  remove.className = "danger";
  remove.textContent = "Удалить";
  remove.addEventListener("click", () => {
    profileDrafts.splice(idx, 1);
    if (activeProfileName === draft.name) {
      activeProfileName = profileDrafts.length ? profileDrafts[0].name : "";
    }
    renderProfiles();
  });
  head.appendChild(remove);
  card.appendChild(head);

  for (const spec of PROFILE_FIELDS) {
    const wrap = document.createElement("div");
    wrap.className = "field field-" + spec.type;
    const label = document.createElement("label");
    label.textContent = spec.label;
    let input;
    if (spec.type === "enum") {
      input = document.createElement("select");
      for (const [value, name] of ENUMS[spec.options]) {
        const opt = document.createElement("option");
        opt.value = value;
        opt.textContent = name;
        input.appendChild(opt);
      }
    } else if (spec.type === "lines") {
      input = document.createElement("textarea");
      input.rows = 2;
      input.spellcheck = false;
    } else {
      input = document.createElement("input");
      input.type = spec.type === "password" ? "password" : spec.type === "float" ? "number" : "text";
      input.step = spec.type === "float" ? "0.5" : undefined;
      input.spellcheck = false;
    }
    if (spec.type === "lines") {
      input.value = draft[spec.key].join("\n");
      input.addEventListener("input", () => {
        draft[spec.key] = splitLines(input.value);
      });
    } else if (spec.type === "float") {
      input.value = String(draft[spec.key]);
      input.addEventListener("input", () => {
        const num = parseFloat(input.value);
        draft[spec.key] = isNaN(num) ? 30 : num;
      });
    } else {
      input.value = draft[spec.key] == null ? "" : String(draft[spec.key]);
      input.addEventListener("input", () => {
        draft[spec.key] = input.value;
        if (spec.key === "name" && radio.checked) {
          activeProfileName = input.value;
        }
      });
    }
    wrap.appendChild(label);
    wrap.appendChild(input);
    card.appendChild(wrap);
  }
  return card;
}

function addProfile() {
  profileDrafts.push({
    name: "Профиль " + (profileDrafts.length + 1),
    provider: "ollama",
    base_url: "",
    model: "",
    api_key_encrypted: "",
    fallback_models: [],
    timeout_s: 30,
    proxy: "",
  });
  renderProfiles();
}

/* --- шаблоны --- */

function initTemplates() {
  templateDrafts = ((settings && settings.templates) || []).map((t) => ({
    name: t.name || "",
    body: t.body || "",
    hotkey: t.hotkey || null,
  }));
  renderTemplates();
}

function renderTemplates() {
  const list = $("templates-list");
  list.textContent = "";
  templateDrafts.forEach((draft, idx) => {
    list.appendChild(buildTemplateRow(draft, idx));
  });
}

function buildTemplateRow(draft, idx) {
  const card = document.createElement("div");
  card.className = "profile-card";
  const head = document.createElement("div");
  head.className = "profile-head";
  const name = document.createElement("input");
  name.type = "text";
  name.value = draft.name || "";
  name.placeholder = "имя шаблона";
  name.spellcheck = false;
  name.addEventListener("input", () => {
    draft.name = name.value;
  });
  head.appendChild(name);
  const hotkey = document.createElement("input");
  hotkey.type = "text";
  hotkey.value = draft.hotkey || "";
  hotkey.placeholder = "хоткей, например Ctrl+Shift+1";
  hotkey.spellcheck = false;
  hotkey.addEventListener("input", () => {
    draft.hotkey = hotkey.value.trim() || null;
  });
  head.appendChild(hotkey);
  const remove = document.createElement("button");
  remove.className = "danger";
  remove.textContent = "Удалить";
  remove.addEventListener("click", () => {
    templateDrafts.splice(idx, 1);
    renderTemplates();
  });
  head.appendChild(remove);
  card.appendChild(head);
  const body = document.createElement("textarea");
  body.rows = 2;
  body.placeholder = "текст шаблона";
  body.spellcheck = false;
  body.value = draft.body || "";
  body.addEventListener("input", () => {
    draft.body = body.value;
  });
  card.appendChild(body);
  return card;
}

function addTemplate() {
  templateDrafts.push({ name: "", body: "", hotkey: null });
  renderTemplates();
}

/* --- сохранение вкладки --- */

function splitLines(text) {
  return String(text || "")
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
}

function collectField(fresh, input) {
  const path = input.dataset.path.split(".");
  const type = input.dataset.type;
  if (input.type === "checkbox") {
    setPath(fresh, path, input.checked);
    return;
  }
  if (type === "lines") {
    setPath(fresh, path, splitLines(input.value));
    return;
  }
  if (type === "hotkey") {
    const text = input.value.trim();
    setPath(fresh, path, text ? text : null);
    return;
  }
  if (type === "int") {
    const num = parseInt(input.value, 10);
    if (isNaN(num)) {
      throw new Error("Поле \"" + input.dataset.path + "\": нужно целое число");
    }
    setPath(fresh, path, num);
    return;
  }
  if (type === "float") {
    const num = parseFloat(input.value);
    if (isNaN(num)) {
      throw new Error("Поле \"" + input.dataset.path + "\": нужно число");
    }
    setPath(fresh, path, num);
    return;
  }
  const text = input.value;
  if (type === "password" && !text) {
    setPath(fresh, path, null);
  } else {
    setPath(fresh, path, text);
  }
}

function collectProfiles(fresh) {
  const profiles = profileDrafts.map((d) => ({
    name: String(d.name || "").trim() || "Профиль",
    provider: d.provider,
    base_url: String(d.base_url || "").trim(),
    model: String(d.model || "").trim(),
    api_key_encrypted: d.api_key_encrypted ? String(d.api_key_encrypted) : null,
    fallback_models: d.fallback_models,
    timeout_s: typeof d.timeout_s === "number" ? d.timeout_s : 30,
    proxy: String(d.proxy || "").trim() || null,
  }));
  fresh.ai = fresh.ai || {};
  fresh.ai.profiles = profiles;
  const activeOk = profiles.some((p) => p.name === activeProfileName);
  fresh.ai.active_profile = activeOk
    ? activeProfileName
    : profiles.length
      ? profiles[0].name
      : "";
}

function collectTemplates(fresh) {
  fresh.templates = templateDrafts.map((d) => ({
    name: String(d.name || "").trim(),
    body: String(d.body || ""),
    hotkey: d.hotkey ? String(d.hotkey) : null,
  }));
}

async function saveTab(tabId, button) {
  const page = $("page-" + tabId);
  const err = page.querySelector(".save-error");
  err.hidden = true;
  err.className = "save-error error";
  button.disabled = true;
  try {
    const fresh = await api("/api/settings");
    const tab = TABS.find((t) => t.id === tabId);
    for (const input of page.querySelectorAll("[data-path]")) {
      collectField(fresh, input);
    }
    if (tab.profiles) {
      collectProfiles(fresh);
    }
    if (tab.templates) {
      collectTemplates(fresh);
    }
    if (tab.dictTab) {
      const dir = page.querySelector("input[data-path=\"dict_dir\"]");
      if (dir) {
        fresh.dict_dir = dir.value.trim();
      }
    }
    const data = await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(fresh),
    });
    settings = data.settings;
    loadProfiles();
    fillInputs(document);
    err.hidden = false;
    err.className = "save-error muted";
    err.textContent = "Сохранено и применено без перезапуска.";
    setTimeout(() => {
      err.hidden = true;
      err.className = "save-error error";
    }, 4000);
  } catch (e) {
    if (e.message !== "401") {
      err.hidden = false;
      err.textContent = e.message;
    }
  } finally {
    button.disabled = false;
  }
}

/* --- состояние --- */

function renderStatus(s) {
  $("version").textContent = "v" + s.version;
  $("autoreplace").checked = !!s.autoreplace;
  $("layout").textContent = s.layout ? s.layout.toUpperCase() : "-";
  $("hook").textContent = s.hook_running ? "работает" : "остановлен";
  const rmbNames = { off: "выключено", ctrl_right: "Ctrl+ПКМ", right: "любая ПКМ" };
  $("rmb").textContent = rmbNames[s.right_click] || s.right_click;
  $("net").textContent = s.network_local_only ? "только внутренняя" : "обычная";
  renderProfilesSelect(s.ai_profiles || [], s.ai_profile);
}

function renderProfilesSelect(profiles, active) {
  const select = $("ai-profile");
  const current = select.value;
  const needRebuild = select.dataset.signature !== profiles.join(",");
  if (needRebuild) {
    select.dataset.signature = profiles.join(",");
    select.textContent = "";
    for (const name of profiles) {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = name;
      select.appendChild(option);
    }
  }
  if (profiles.includes(active)) {
    select.value = active;
  } else if (profiles.includes(current)) {
    select.value = current;
  }
}

/* --- журнал --- */

function appendLog(record) {
  if (logPaused) {
    pendingLogs.push(record);
    if (pendingLogs.length > MAX_LOG_LINES) {
      pendingLogs.shift();
    }
    return;
  }
  renderLogRecord(record);
}

function renderLogRecord(record) {
  const minRank = LOG_RANK[$("log-level").value] || 0;
  if ((LOG_RANK[record.level] || 0) < minRank) {
    return;
  }
  const logs = $("logs");
  const line = document.createElement("p");
  line.className = "log-line log-" + record.level;
  const time = document.createElement("span");
  time.className = "log-time";
  time.textContent = "[" + record.time + "] ";
  line.appendChild(time);
  line.appendChild(document.createTextNode(record.level + " " + record.message));
  const autoscroll = $("log-autoscroll").checked;
  const atBottom =
    logs.scrollTop + logs.clientHeight >= logs.scrollHeight - 30;
  logs.appendChild(line);
  while (logs.childNodes.length > MAX_LOG_LINES) {
    logs.removeChild(logs.firstChild);
  }
  const count = $("log-count");
  count.textContent = "строк: " + logs.childNodes.length;
  if (autoscroll && atBottom) {
    logs.scrollTop = logs.scrollHeight;
  }
}

function toggleLogPause() {
  logPaused = !logPaused;
  const btn = $("btn-log-pause");
  btn.textContent = logPaused ? "Продолжить" : "Пауза";
  btn.classList.toggle("paused", logPaused);
  if (!logPaused) {
    for (const record of pendingLogs.splice(0)) {
      renderLogRecord(record);
    }
    $("logs").scrollTop = $("logs").scrollHeight;
  }
}

/* --- словарь: слово через LLM --- */

let dictPollTimer = null;

function renderDictStatus(s) {
  const el = $("dict-status");
  if (s.state === "idle") {
    el.textContent = "";
    el.className = "muted";
  } else if (s.state === "pending") {
    el.textContent = "Запрос к LLM выполняется, до 30 секунд...";
    el.className = "muted";
  } else if (s.state === "done") {
    const lang = s.lang ? " (словарь " + String(s.lang).toUpperCase() + ")" : "";
    el.textContent = (s.ok ? "Готово: " : "Не добавлено: ") + (s.detail || "") + lang;
    el.className = s.ok ? "muted" : "error";
  }
}

async function pollDictStatus() {
  try {
    const s = await api("/api/word/dict");
    renderDictStatus(s);
    if (s.state === "pending") {
      dictPollTimer = setTimeout(pollDictStatus, 1500);
    }
  } catch (e) {
    /* нет соединения - статус появится при следующей попытке */
  }
}

async function addDictWord() {
  const word = $("dict-word").value.trim();
  if (!word) {
    return;
  }
  const btn = $("btn-dict");
  btn.disabled = true;
  try {
    await api("/api/word/dict", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ word, lang: $("dict-lang").value }),
    });
    $("dict-word").value = "";
    if (dictPollTimer) {
      clearTimeout(dictPollTimer);
    }
    pollDictStatus();
  } catch (e) {
    if (e.message !== "401") {
      const el = $("dict-status");
      el.hidden = false;
      el.className = "error";
      el.textContent = e.message;
    }
  } finally {
    btn.disabled = false;
  }
}

/* --- быстрые действия на вкладке Состояние --- */

async function toggleAutoreplace() {
  // смена не по клику чекбокса: сначала спрашиваем сервер, затем рисуем ответ
  const box = $("autoreplace");
  box.checked = !box.checked;
  const enabled = box.checked;
  box.checked = !enabled;
  try {
    const data = await api("/api/autoreplace", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
    box.checked = data.autoreplace;
    syncSettingValue(["autoreplace_enabled"], data.autoreplace);
  } catch (e) {
    if (e.message !== "401") {
      appendLog({ time: now(), level: "ERROR", message: e.message });
    }
  }
}

async function switchLayout() {
  const btn = $("btn-layout");
  btn.disabled = true;
  try {
    await api("/api/layout", { method: "POST" });
  } catch (e) {
    if (e.message !== "401") {
      appendLog({ time: now(), level: "ERROR", message: e.message });
    }
  } finally {
    btn.disabled = false;
  }
}

async function activateProfile() {
  const name = $("ai-profile").value;
  if (!name) {
    return;
  }
  try {
    const data = await api("/api/ai/profile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    activeProfileName = name;
    syncSettingValue(["ai", "active_profile"], name);
  } catch (e) {
    if (e.message !== "401") {
      appendLog({ time: now(), level: "ERROR", message: e.message });
    }
  }
}

async function excludeWord() {
  const word = $("word").value.trim();
  const note = $("word-error");
  note.hidden = true;
  if (!word) {
    return;
  }
  try {
    const data = await api("/api/word/exclude", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ word }),
    });
    $("word").value = "";
    syncSettingValue(["excluded_words"], data.excluded_words);
    note.hidden = false;
    note.className = "muted";
    note.textContent = "Слово \"" + word + "\" добавлено в исключения.";
    setTimeout(() => {
      note.hidden = true;
      note.className = "error";
    }, 4000);
  } catch (e) {
    if (e.message !== "401") {
      note.hidden = false;
      note.textContent = e.message;
    }
  }
}

/* --- загрузка настроек и вход --- */

async function loadSettings() {
  const data = await api("/api/settings");
  settings = data;
  fillInputs(document);
  loadProfiles();
  initTemplates();
}

async function loadLogHistory() {
  try {
    const data = await api("/api/logs?limit=200");
    for (const record of data.logs || []) {
      appendLog(record);
    }
  } catch (e) {
    /* журнал появится при следующих записях */
  }
}

async function tryLogin() {
  setToken($("token").value.trim());
  try {
    await api("/api/status");
    showAuth(false, "");
    await loadSettings();
    $("tabs").hidden = false;
    $("pages").hidden = false;
    startWs();
    loadLogHistory();
    pollDictStatus();
  } catch (e) {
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
    } catch (e) {
      return;
    }
    if (msg.type === "status") {
      renderStatus(msg.data);
    } else if (msg.type === "log") {
      appendLog(msg.record);
    } else if (msg.type === "metrics") {
      renderMetrics(msg.data);
    }
  };
}

function fmtBytes(n) {
  const num = Number(n);
  if (!isFinite(num) || num < 0) {
    return "-";
  }
  const units = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
  let v = num;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return (i === 0 ? v : v.toFixed(1)) + " " + units[i];
}

function fmtUptime(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h > 0) {
    return h + " ч " + m + " мин";
  }
  if (m > 0) {
    return m + " мин";
  }
  return s + " с";
}

function renderMetrics(m) {
  const note = $("metrics-note");
  if (!note || !$("metrics")) {
    return;
  }
  if (!m || !m.available) {
    note.hidden = false;
    note.textContent = "Метрики недоступны: не установлен psutil (pip install psutil).";
    for (const id of ["m-proc-cpu", "m-proc-rss", "m-proc-threads", "m-proc-uptime", "m-sys-cpu", "m-sys-ram"]) {
      $(id).textContent = "-";
    }
    return;
  }
  note.hidden = true;
  $("m-proc-cpu").textContent = Number(m.process.cpu).toFixed(1) + " %";
  $("m-proc-rss").textContent = fmtBytes(m.process.rss);
  $("m-proc-threads").textContent = String(m.process.threads);
  $("m-proc-uptime").textContent = fmtUptime(m.process.uptime_s);
  $("m-sys-cpu").textContent = Number(m.system.cpu).toFixed(1) + " %";
  $("m-sys-ram").textContent =
    fmtBytes(m.system.ram_used) + " / " + fmtBytes(m.system.ram_total) +
    " (" + Number(m.system.ram_percent).toFixed(0) + " %)";
}

async function init() {
  buildTabs();
  selectTab("status");
  $("autoreplace").addEventListener("change", toggleAutoreplace);
  $("btn-layout").addEventListener("click", switchLayout);
  $("ai-profile").addEventListener("change", activateProfile);
  $("btn-exclude").addEventListener("click", excludeWord);
  $("word").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      excludeWord();
    }
  });
  $("btn-clear").addEventListener("click", () => {
    $("logs").textContent = "";
    $("log-count").textContent = "";
  });
  $("btn-log-pause").addEventListener("click", toggleLogPause);
  $("log-level").addEventListener("change", () => {
    // перерисовать хвост буфера под новый фильтр невозможно: показать только новые
    $("log-count").textContent = "строк: " + $("logs").childNodes.length;
  });
  $("btn-dict").addEventListener("click", addDictWord);
  $("dict-word").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      addDictWord();
    }
  });
  $("btn-login").addEventListener("click", tryLogin);
  $("token").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      tryLogin();
    }
  });

  try {
    const status = await api("/api/status");
    renderStatus(status);
    showAuth(false, "");
    await loadSettings();
    $("tabs").hidden = false;
    $("pages").hidden = false;
    startWs();
    loadLogHistory();
    pollDictStatus();
  } catch (e) {
    if (e.message === "401") {
      $("token").value = getToken();
      return; // карточка входа уже показана в api()
    }
    setConn("ошибка: " + e.message, false);
  }
}

init();
