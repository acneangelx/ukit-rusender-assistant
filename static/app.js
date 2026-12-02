const state = {
  project: "all",
  history: [],
  busy: false,
  serverStatus: null,
};

const STORAGE_KEY = "ukit_rusender_llm_override_v1";

const el = {
  kbStats: document.getElementById("kb-stats"),
  modeIndicator: document.getElementById("mode-indicator"),
  projectHint: document.getElementById("project-hint"),
  welcome: document.getElementById("welcome-screen"),
  examplesGrid: document.getElementById("examples-grid"),
  messages: document.getElementById("messages"),
  chatArea: document.getElementById("chat-area"),
  chatForm: document.getElementById("chat-form"),
  chatInput: document.getElementById("chat-input"),
  btnSend: document.getElementById("btn-send"),
  btnNewChat: document.getElementById("btn-new-chat"),
  btnSettings: document.getElementById("btn-settings"),
  modal: document.getElementById("settings-modal"),
  btnCloseModal: document.getElementById("btn-close-modal"),
  settingsForm: document.getElementById("settings-form"),
  cfgProvider: document.getElementById("cfg-provider"),
  cfgApiKey: document.getElementById("cfg-api-key"),
  cfgModel: document.getElementById("cfg-model"),
  cfgBaseUrl: document.getElementById("cfg-base-url"),
  fieldApiKey: document.getElementById("field-api-key"),
  fieldModel: document.getElementById("field-model"),
  fieldBaseUrl: document.getElementById("field-base-url"),
  btnTestKey: document.getElementById("btn-test-key"),
  btnResetSettings: document.getElementById("btn-reset-settings"),
  testResult: document.getElementById("test-result"),
};

function getOverride() {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function saveOverride(obj) {
  if (!obj || obj.provider === "server_default") {
    sessionStorage.removeItem(STORAGE_KEY);
    return;
  }
  sessionStorage.setItem(STORAGE_KEY, JSON.stringify(obj));
}

function escapeHtml(text) {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatInline(escapedText) {
  let out = escapedText;
  // Markdown links [title](https://...)
  out = out.replace(
    /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
  );
  // Bare URLs not already inside href="..." or >...</a>
  out = out.replace(
    /(^|[\s(>])(https?:\/\/[^\s<)"']+?)([.,!?;:)]*(?=\s|$|<))/g,
    (match, prefix, url, tail) => {
      if (prefix.endsWith('"') || prefix.endsWith("'")) {
        return match;
      }
      return `${prefix}<a href="${url}" target="_blank" rel="noopener noreferrer">${url}</a>${tail}`;
    }
  );
  // Bold **text**
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  // Inline code `text`
  out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
  return out;
}

function renderSafeMarkdown(rawText) {
  const lines = rawText.split(/\r?\n/);
  const htmlParts = [];
  let inList = false;

  const closeList = () => {
    if (inList) {
      htmlParts.push("</ul>");
      inList = false;
    }
  };

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      closeList();
      continue;
    }

    const bulletMatch = trimmed.match(/^[-*]\s+(.+)$/);
    if (bulletMatch) {
      if (!inList) {
        htmlParts.push("<ul>");
        inList = true;
      }
      htmlParts.push(`<li>${formatInline(escapeHtml(bulletMatch[1]))}</li>`);
      continue;
    }

    closeList();
    htmlParts.push(`<p>${formatInline(escapeHtml(trimmed))}</p>`);
  }

  closeList();
  return htmlParts.join("");
}

function updateModeBadge() {
  const ov = getOverride();
  let activeLLM = false;
  let label = "Поиск по БЗ";

  if (ov && ov.provider && ov.provider !== "server_default") {
    if (ov.provider === "none") {
      label = "Поиск по БЗ";
    } else if (ov.api_key || ov.provider === "openai_compatible") {
      activeLLM = true;
      label = `AI + БЗ (${ov.provider})`;
    } else {
      label = "Поиск по БЗ (нет ключа)";
    }
  } else if (state.serverStatus && state.serverStatus.server_llm_configured) {
    activeLLM = true;
    label = `AI + БЗ (${state.serverStatus.provider})`;
  }

  el.modeIndicator.textContent = label;
  el.modeIndicator.classList.toggle("is-llm", activeLLM);
}

async function loadStatusAndExamples() {
  try {
    const [statusRes, exRes] = await Promise.all([
      fetch("/api/status"),
      fetch("/api/examples"),
    ]);
    if (statusRes.ok) {
      state.serverStatus = await statusRes.json();
      el.kbStats.textContent = `uKit: ${state.serverStatus.ukit_count} | RuSender: ${state.serverStatus.rusender_count}`;
      updateModeBadge();
    }
    if (exRes.ok) {
      const data = await exRes.json();
      renderExamples(data.examples || []);
    }
  } catch {
    el.kbStats.textContent = "БЗ недоступна";
  }
}

function renderExamples(examples) {
  el.examplesGrid.innerHTML = "";
  for (const item of examples) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "example-btn";

    const badge = document.createElement("span");
    badge.className = `example-badge ${item.project === "ukit" ? "badge-ukit" : "badge-rusender"}`;
    badge.textContent = item.project === "ukit" ? "uKit" : "RuSender";

    const txt = document.createElement("span");
    txt.className = "example-text";
    txt.textContent = item.question;

    btn.appendChild(badge);
    btn.appendChild(txt);
    btn.addEventListener("click", () => {
      setProject(item.project);
      sendMessage(item.question);
    });
    el.examplesGrid.appendChild(btn);
  }
}

function setProject(project) {
  state.project = project;
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    const active = btn.dataset.project === project;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });

  if (project === "all") {
    el.projectHint.textContent = "Проект определяется автоматически по смыслу вопроса";
  } else if (project === "ukit") {
    el.projectHint.textContent = "Поиск ограничен базой знаний конструктора uKit";
  } else {
    el.projectHint.textContent = "Поиск ограничен базой знаний сервиса рассылок RuSender";
  }
}

function showChatArea() {
  el.welcome.hidden = true;
  el.messages.hidden = false;
}

function scrollToBottom() {
  el.chatArea.scrollTop = el.chatArea.scrollHeight;
}

function appendUserMessage(text) {
  showChatArea();
  const row = document.createElement("div");
  row.className = "msg-row user";
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text;
  row.appendChild(bubble);
  el.messages.appendChild(row);
  scrollToBottom();
}

function appendTypingIndicator() {
  showChatArea();
  const row = document.createElement("div");
  row.className = "msg-row assistant";
  row.id = "typing-row";
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.innerHTML =
    '<div class="typing"><span class="dot"></span><span class="dot"></span><span class="dot"></span><span>Ищу в базе знаний...</span></div>';
  row.appendChild(bubble);
  el.messages.appendChild(row);
  scrollToBottom();
  return row;
}

function appendAssistantMessage(data) {
  showChatArea();
  const row = document.createElement("div");
  row.className = "msg-row assistant";

  const bubble = document.createElement("div");
  bubble.className = "bubble";

  const body = document.createElement("div");
  body.className = "answer-body";
  body.innerHTML = renderSafeMarkdown(data.answer || "");
  bubble.appendChild(body);

  if (data.notice) {
    const notice = document.createElement("div");
    notice.className = "notice-box";
    notice.textContent = data.notice;
    bubble.appendChild(notice);
  }

  if (Array.isArray(data.sources) && data.sources.length > 0) {
    const srcWrap = document.createElement("div");
    srcWrap.className = "sources-box";

    const srcTitle = document.createElement("div");
    srcTitle.className = "sources-title";
    srcTitle.textContent = "Источники из базы знаний";
    srcWrap.appendChild(srcTitle);

    const list = document.createElement("div");
    list.className = "sources-list";

    for (const src of data.sources) {
      const a = document.createElement("a");
      a.className = "source-chip";
      a.href = src.url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.title = src.category ? `Раздел: ${src.category}` : "";

      const proj = document.createElement("span");
      proj.className = `source-proj ${src.project === "ukit" ? "badge-ukit" : "badge-rusender"}`;
      proj.textContent = src.project === "ukit" ? "uKit" : "RuSender";

      const title = document.createElement("span");
      title.textContent = src.title;

      a.appendChild(proj);
      a.appendChild(title);
      list.appendChild(a);
    }

    srcWrap.appendChild(list);
    bubble.appendChild(srcWrap);
  }

  const footer = document.createElement("div");
  footer.className = "msg-footer";

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "btn-copy";
  copyBtn.textContent = "Скопировать ответ";
  copyBtn.addEventListener("click", async () => {
    const textToCopy = data.plain_answer || data.answer || "";
    try {
      await navigator.clipboard.writeText(textToCopy);
      copyBtn.textContent = "Скопировано!";
      copyBtn.classList.add("copied");
      setTimeout(() => {
        copyBtn.textContent = "Скопировать ответ";
        copyBtn.classList.remove("copied");
      }, 1800);
    } catch {
      copyBtn.textContent = "Не удалось скопировать";
    }
  });

  const meta = document.createElement("span");
  meta.className = "meta-badge";
  if (data.mode === "llm") {
    meta.textContent = `Режим: AI (${data.model_used || "LLM"})`;
  } else if (data.mode === "not_found") {
    meta.textContent = "Не найдено в БЗ";
  } else {
    meta.textContent = "Режим: локальный поиск по БЗ";
  }

  footer.appendChild(copyBtn);
  footer.appendChild(meta);
  bubble.appendChild(footer);

  row.appendChild(bubble);
  el.messages.appendChild(row);
  scrollToBottom();
}

async function sendMessage(text) {
  const clean = text.trim();
  if (!clean || state.busy) return;

  state.busy = true;
  el.btnSend.disabled = true;
  el.chatInput.value = "";
  autoResizeTextarea();

  appendUserMessage(clean);
  const typingRow = appendTypingIndicator();

  try {
    const override = getOverride();
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: clean,
        project: state.project,
        history: state.history.slice(-6),
        llm_override: override,
      }),
    });

    typingRow.remove();

    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }

    const data = await res.json();
    appendAssistantMessage(data);

    state.history.push({ role: "user", content: clean });
    state.history.push({ role: "assistant", content: data.plain_answer || data.answer || "" });
  } catch (err) {
    typingRow.remove();
    appendAssistantMessage({
      answer: `Не удалось получить ответ от сервера (${err.message}). Проверьте, запущен ли локальный сервер.`,
      plain_answer: "",
      sources: [],
      mode: "not_found",
    });
  } finally {
    state.busy = false;
    el.btnSend.disabled = false;
    el.chatInput.focus();
  }
}

function autoResizeTextarea() {
  el.chatInput.style.height = "auto";
  el.chatInput.style.height = `${Math.min(el.chatInput.scrollHeight, 140)}px`;
}

function syncModalFields() {
  const prov = el.cfgProvider.value;
  const hideKey = prov === "server_default" || prov === "none";
  el.fieldApiKey.hidden = hideKey;
  el.fieldModel.hidden = hideKey;
  el.fieldBaseUrl.hidden = prov !== "openai_compatible";
}

function openSettingsModal() {
  const ov = getOverride() || { provider: "server_default", api_key: "", model: "", base_url: "" };
  el.cfgProvider.value = ov.provider || "server_default";
  el.cfgApiKey.value = ov.api_key || "";
  el.cfgModel.value = ov.model || "";
  el.cfgBaseUrl.value = ov.base_url || "";
  el.testResult.hidden = true;
  syncModalFields();
  el.modal.hidden = false;
}

function closeSettingsModal() {
  el.modal.hidden = true;
}

function buildModalOverridePayload() {
  return {
    provider: el.cfgProvider.value,
    api_key: el.cfgApiKey.value.trim(),
    model: el.cfgModel.value.trim(),
    base_url: el.cfgBaseUrl.value.trim(),
  };
}

document.querySelectorAll(".seg-btn").forEach((btn) => {
  btn.addEventListener("click", () => setProject(btn.dataset.project));
});

el.chatForm.addEventListener("submit", (e) => {
  e.preventDefault();
  sendMessage(el.chatInput.value);
});

el.chatInput.addEventListener("input", autoResizeTextarea);
el.chatInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sendMessage(el.chatInput.value);
  }
});

el.btnNewChat.addEventListener("click", () => {
  state.history = [];
  el.messages.innerHTML = "";
  el.messages.hidden = true;
  el.welcome.hidden = false;
  el.chatInput.focus();
});

el.btnSettings.addEventListener("click", openSettingsModal);
el.btnCloseModal.addEventListener("click", closeSettingsModal);
el.modal.addEventListener("click", (e) => {
  if (e.target === el.modal) closeSettingsModal();
});
el.cfgProvider.addEventListener("change", syncModalFields);

el.btnResetSettings.addEventListener("click", () => {
  saveOverride(null);
  updateModeBadge();
  openSettingsModal();
});

el.settingsForm.addEventListener("submit", (e) => {
  e.preventDefault();
  saveOverride(buildModalOverridePayload());
  updateModeBadge();
  closeSettingsModal();
});

el.btnTestKey.addEventListener("click", async () => {
  el.btnTestKey.disabled = true;
  el.testResult.hidden = false;
  el.testResult.className = "test-result";
  el.testResult.textContent = "Проверяю подключение...";

  try {
    const res = await fetch("/api/test-llm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ llm_override: buildModalOverridePayload() }),
    });
    const data = await res.json();
    el.testResult.className = `test-result ${data.ok ? "ok" : "err"}`;
    el.testResult.textContent = data.message || "Готово";
  } catch (err) {
    el.testResult.className = "test-result err";
    el.testResult.textContent = `Ошибка запроса: ${err.message}`;
  } finally {
    el.btnTestKey.disabled = false;
  }
});

loadStatusAndExamples();
