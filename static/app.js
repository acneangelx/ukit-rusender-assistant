const state = {
  project: "all",
  history: [],
  busy: false,
};

const el = {
  kbStats: document.getElementById("kb-stats"),
  projectHint: document.getElementById("project-hint"),
  welcome: document.getElementById("welcome-screen"),
  examplesGrid: document.getElementById("examples-grid"),
  messages: document.getElementById("messages"),
  chatArea: document.getElementById("chat-area"),
  chatForm: document.getElementById("chat-form"),
  chatInput: document.getElementById("chat-input"),
  btnSend: document.getElementById("btn-send"),
  btnNewChat: document.getElementById("btn-new-chat"),
};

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
  out = out.replace(
    /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
  );
  out = out.replace(
    /(^|[\s(>])(https?:\/\/[^\s<)"']+?)([.,!?;:)]*(?=\s|$|<))/g,
    (match, prefix, url, tail) => {
      if (prefix.endsWith('"') || prefix.endsWith("'")) {
        return match;
      }
      return `${prefix}<a href="${url}" target="_blank" rel="noopener noreferrer">${url}</a>${tail}`;
    }
  );
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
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

async function loadStatusAndExamples() {
  try {
    const [statusRes, exRes] = await Promise.all([
      fetch("/api/status"),
      fetch("/api/examples"),
    ]);
    if (statusRes.ok) {
      const status = await statusRes.json();
      el.kbStats.textContent = `${status.total_articles} статей БЗ`;
      el.kbStats.title = `uKit: ${status.ukit_count} | RuSender: ${status.rusender_count}`;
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
    el.projectHint.textContent = "Проект определяется автоматически по вопросу";
  } else if (project === "ukit") {
    el.projectHint.textContent = "Поиск по базе знаний конструктора uKit";
  } else {
    el.projectHint.textContent = "Поиск по базе знаний сервиса рассылок RuSender";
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
    '<div class="typing"><span class="dot"></span><span class="dot"></span><span class="dot"></span><span>Ищу ответ в базе знаний...</span></div>';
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

  if (Array.isArray(data.sources) && data.sources.length > 0) {
    const srcWrap = document.createElement("div");
    srcWrap.className = "sources-box";

    const srcTitle = document.createElement("div");
    srcTitle.className = "sources-title";
    srcTitle.textContent = "Полезные статьи из базы знаний";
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

  footer.appendChild(copyBtn);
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
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: clean,
        project: state.project,
        history: state.history.slice(-6),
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
      answer: `Не удалось получить ответ от сервера (${err.message}). Попробуйте повторить запрос чуть позже.`,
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

loadStatusAndExamples();
