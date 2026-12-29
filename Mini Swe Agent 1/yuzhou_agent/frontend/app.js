(() => {
  "use strict";

  const params = new URLSearchParams(window.location.search);
  const API_BASE = (
    window.YUZHOU_API_BASE ||
    window.MINI_SWE_API_BASE ||
    params.get("api") ||
    ""
  ).replace(/\/$/, "");

  const state = {
    sessionId: "default",
    sessions: [],
    mode: localStorage.getItem("yuzhou_mode") === "chat" ? "chat" : "agent",
    provider: localStorage.getItem("yuzhou_provider") || "local",
    providers: {
      local: { id: "local", label: "本地 Ollama", model: "qwen3.5:4b-q8_0", context_budget: 8192 },
      cloud: { requires_env_key: true, id: "cloud", label: "云端 API", model: "qwen4-max", context_budget: 32768 },
    },
    hasCloudApiKey: false, choices: {}, installed: [],
    ollamaOnline: false,
    model: "qwen3.5:4b-q8_0",
    contextBudget: 8192,
    chatContextBudget: 2048,
    chatMaxOutputTokens: 384,
    maxSteps: 10,
    safeRoot: "D:\\FileOrganizerTest",
    currentDir: ".",
    isBusy: false,
    drawerOpen: false,
    mcpStatus: null,
  };

  const el = {
    statusDot: document.getElementById("statusDot"),
    statusText: document.getElementById("statusText"),
    mcpBtn: document.getElementById("mcpBtn"),
    mcpDot: document.getElementById("mcpDot"),
    mcpText: document.getElementById("mcpText"),
    sessionSelect: document.getElementById("sessionSelect"),
    newSessionBtn: document.getElementById("newSessionBtn"),
    clearSessionBtn: document.getElementById("clearSessionBtn"),
    toggleFilesBtn: document.getElementById("toggleFilesBtn"),
    desktopBtn: document.getElementById("desktopBtn"),
    desktopDot: document.getElementById("desktopDot"),
    desktopModal: document.getElementById("desktopModal"),
    desktopModalMeta: document.getElementById("desktopModalMeta"),
    desktopUndoBtn: document.getElementById("desktopUndoBtn"),
    closeDesktopBtn: document.getElementById("closeDesktopBtn"),
    desktopAuthBadge: document.getElementById("desktopAuthBadge"),
    realDesktopPath: document.getElementById("realDesktopPath"),
    activeDesktopPath: document.getElementById("activeDesktopPath"),
    onedriveTag: document.getElementById("onedriveTag"),
    allowSnippetCheck: document.getElementById("allowSnippetCheck"),
    authRealBtn: document.getElementById("authRealBtn"),
    revokeAuthBtn: document.getElementById("revokeAuthBtn"),
    scanDesktopBtn: document.getElementById("scanDesktopBtn"),
    mockRootInput: document.getElementById("mockRootInput"),
    authMockBtn: document.getElementById("authMockBtn"),
    scanStatsText: document.getElementById("scanStatsText"),
    quickPlanInput: document.getElementById("quickPlanInput"),
    quickPlanBtn: document.getElementById("quickPlanBtn"),
    desktopScanPreview: document.getElementById("desktopScanPreview"),
    desktopPlanSection: document.getElementById("desktopPlanSection"),
    desktopPlanHost: document.getElementById("desktopPlanHost"),
    historyCountText: document.getElementById("historyCountText"),
    desktopHistoryList: document.getElementById("desktopHistoryList"),
    sandboxBadge: document.getElementById("sandboxBadge"),
    emptyState: document.getElementById("emptyState"),
    emptySubtitle: document.getElementById("emptySubtitle"),
    toolStarters: document.getElementById("toolStarters"),
    messageList: document.getElementById("messageList"),
    chatScroll: document.getElementById("chatScroll"),
    chatForm: document.getElementById("chatForm"),
    webButton: document.getElementById("webSearchBtn"),
    webNote: document.getElementById("webNote"),
    messageInput: document.getElementById("messageInput"),
    sendBtn: document.getElementById("sendBtn"),
    sendIcon: document.querySelector(".send-icon"),
    btnSpinner: document.querySelector(".btn-spinner"),
    apiBanner: document.getElementById("apiBanner"),
    settingsToggle: document.getElementById("settingsToggle"),
    settingsPopover: document.getElementById("settingsPopover"),
    providerSwitch: document.getElementById("providerSwitch"),
    modeSwitch: document.getElementById("modeSwitch"),
    modelInput: document.getElementById("modelInput"),
    contextBudgetLabel: document.getElementById("contextBudgetLabel"),
    maxStepsInput: document.getElementById("maxStepsInput"),
    activeModelLabel: document.getElementById("activeModelLabel"),
    activeStepsLabel: document.getElementById("activeStepsLabel"),
    filesDrawer: document.getElementById("filesDrawer"),
    drawerPathLabel: document.getElementById("drawerPathLabel"),
    breadcrumbBar: document.getElementById("breadcrumbBar"),
    filesList: document.getElementById("filesList"),
    refreshFilesBtn: document.getElementById("refreshFilesBtn"),
    closeFilesBtn: document.getElementById("closeFilesBtn"),
    previewModal: document.getElementById("previewModal"),
    previewTitle: document.getElementById("previewTitle"),
    previewMeta: document.getElementById("previewMeta"),
    previewContent: document.getElementById("previewContent"),
    closePreviewBtn: document.getElementById("closePreviewBtn"),
    mcpModal: document.getElementById("mcpModal"),
    mcpModalMeta: document.getElementById("mcpModalMeta"),
    mcpModalBody: document.getElementById("mcpModalBody"),
    reloadMcpBtn: document.getElementById("reloadMcpBtn"),
    closeMcpBtn: document.getElementById("closeMcpBtn"),
  };

  const toolSubtitle = el.emptySubtitle.textContent.trim();
  const toolPlaceholder = el.messageInput.placeholder;

  function apiUrl(path) {
    return `${API_BASE}${path}`;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderMarkdownLite(raw) {
    const text = String(raw ?? "");
    if (!text) return "";

    const blocks = text.split(/(```[\s\S]*?```)/g);
    return blocks
      .map((block) => {
        if (block.startsWith("```") && block.endsWith("```")) {
          const inner = block.slice(3, -3).replace(/^[a-zA-Z0-9_-]+\n/, "");
          return `<pre><code>${escapeHtml(inner)}</code></pre>`;
        }
        return block
          .split(/\n{2,}/)
          .map((p) => p.trim())
          .filter(Boolean)
          .map((p) => {
            let html = escapeHtml(p);
            html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
            html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
            html = html.replace(/\n/g, "<br>");
            return `<p>${html}</p>`;
          })
          .join("");
      })
      .join("");
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function summarizeArgs(args) {
    if (!args || typeof args !== "object") return "";
    if (args.src_path && args.dst_path) return `${args.src_path} → ${args.dst_path}`;
    const target = args.file_path || args.dir_path || args.src_path || "";
    if (target) return String(target);
    return Object.keys(args).length ? JSON.stringify(args) : "";
  }

  function setStatus(kind, label) {
    el.statusDot.className = `status-dot ${kind}`;
    el.statusText.textContent = label;
  }

  function updateMcpPill(mcp) {
    state.mcpStatus = mcp || null;
    if (!mcp) {
      el.mcpDot.className = "status-dot";
      el.mcpText.textContent = "MCP";
      return;
    }
    const ok = Boolean(mcp.connected);
    el.mcpDot.className = `status-dot ${ok ? "ok" : "err"}`;
    el.mcpText.textContent = `MCP · ${mcp.tool_count ?? 0} 工具`;
  }

  function setBusy(busy) {
    state.isBusy = busy;
    el.webButton.disabled = busy;
    el.settingsToggle.disabled = busy;
    for (const btn of document.querySelectorAll(".seg-btn")) btn.disabled = busy;
    el.sendBtn.disabled = busy;
    el.messageInput.disabled = busy;
    el.sendIcon.classList.toggle("hidden", busy);
    el.btnSpinner.classList.toggle("hidden", !busy);
  }

  function scrollToBottom() {
    el.chatScroll.scrollTop = el.chatScroll.scrollHeight;
  }

  function syncSettingsLabels() {
    const chatting = state.mode === "chat";
    el.activeModelLabel.textContent = state.model;
    el.settingsToggle.title = "选择模型 · " + state.model;
    el.activeStepsLabel.textContent = chatting
      ? `回复上限 ${state.chatMaxOutputTokens} tokens`
      : `最多 ${state.maxSteps} 步`;
    el.modelInput.value = state.model;
    el.contextBudgetLabel.value = String(chatting ? state.chatContextBudget : state.contextBudget);
    el.maxStepsInput.value = String(state.maxSteps);
    el.maxStepsInput.disabled = chatting;
    el.messageInput.placeholder = chatting ? "聊点什么…" : toolPlaceholder;
    el.messageInput.setAttribute("aria-label", chatting ? "输入聊天消息" : "输入指令");
    el.emptySubtitle.textContent = chatting ? "按住 F8 说话，或输入你想聊的话题" : toolSubtitle;
    el.toolStarters.classList.toggle("hidden", chatting);
    el.modeSwitch.querySelectorAll(".seg-btn").forEach((btn) => {
      const active = btn.dataset.mode === state.mode;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    if (el.providerSwitch) {
      el.providerSwitch.querySelectorAll(".seg-btn").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.provider === state.provider);
        btn.setAttribute("aria-pressed",String(btn.dataset.provider === state.provider));
      });
    }
  }


// Each source remembers its model. Keys are scoped to a single page and model.
  const byId = id => document.getElementById(id);
  const keys = new Map(), rejected = new Set();
  const keyDialog = byId("keyDialog");
  const slot = (model = state.model) => JSON.stringify([state.provider, model]);
  const needsKey = (name = state.model) => !keys.has(slot(name)) &&
    (rejected.has(slot(name)) || (state.providers[state.provider].requires_env_key && !state.hasCloudApiKey));
  const isLocalPage = () => ["127.0.0.1", "localhost"].includes(location.hostname) &&
    new URL(apiUrl("/api/chat/stream"), location.href).origin === location.origin;

  function updateReadyBanner() {
    el.apiBanner.classList.add("hidden");
    const local = state.provider === "local";
    if (local && !state.ollamaOnline) {
      setStatus("warn", "本地服务离线");
      el.apiBanner.textContent = "未连接到 Ollama。仍可使用离线听写，启动 Ollama 后即可进行本地对话。";
      el.apiBanner.classList.remove("hidden");
    } else if (needsKey()) {
      setStatus("warn", "发送时填写密钥");
    } else {
      setStatus("ok", local ? "本地已就绪" : "云端已配置");
    }
  }

  function switchProvider(pid) {
    if (!state.providers[pid] || state.isBusy) return;
    state.provider = pid;
    localStorage.setItem("yuzhou_provider", pid);
    const prof = state.providers[pid];
    state.model = state.choices[pid] || prof.model;
    state.contextBudget = prof.context_budget;
    syncSettingsLabels();
    updateReadyBanner();
  }

  const keyBox = byId("sessionKey");
  function requestKey(model, action) {
    if (keyDialog.open) return Promise.resolve(false);
    const id = slot(model);
    const profile = state.providers[state.provider];
    byId("keyModel").textContent = model;
    byId("keyHost").textContent = "接收服务  ·  " + (profile.host || profile.label);
    byId("keyError").textContent = rejected.has(id) ? "上次认证失败，请检查密钥与模型权限。" : "";
    byId("keyConfirm").textContent = action;
    keyBox.value = "";
    keyDialog.showModal();
    keyBox.focus();
    return new Promise(resolve => {
      let accepted = false;
      byId("keyForm").onsubmit = event => {
        event.preventDefault();
        const value = keyBox.value.trim();
        if (!/^[!-~]{1,2048}$/.test(value)) {
          byId("keyError").textContent = "密钥不能为空或含有空格。";
          return;
        }
        keys.set(id, value);
        rejected.delete(id);
        accepted = true;
        keyDialog.close();
      };
      keyDialog.addEventListener("close", () => {
        keyBox.value = "";
        byId("keyForm").onsubmit = null;
        updateReadyBanner();
        resolve(accepted);
      }, {once: true});
    });
  }

  async function modelHeaders(action) {
    const headers = {"Content-Type": "application/json"};
    if ((needsKey() || keys.has(slot())) && !isLocalPage()) {
      el.apiBanner.textContent = "请从本机 Yuzhou 窗口使用临时密钥。";
      el.apiBanner.classList.remove("hidden");
      return null;
    }
    if (needsKey() && !await requestKey(state.model, action)) return null;
    if (keys.has(slot())) {
      headers["X-Yuzhou-Key"] = keys.get(slot());
      headers["X-Yuzhou-Provider"] = state.provider;
    }
    return headers;
  }

  function refreshAccess() {
    const name = el.modelInput.value.trim();
    const temporary = keys.has(slot(name));
    byId("accessHint").textContent = temporary ? "已使用临时密钥" : needsKey(name) ?
      "首次发送时填写 API Key" : state.provider === "cloud" ? "已配置环境密钥" : "默认无需密钥";
    byId("editKey").textContent = temporary ? "更换密钥" : "设置密钥";
    byId("forgetKey").hidden = !temporary;
    byId("editKey").disabled = !name || !isLocalPage();
    for (const button of byId("installedModels").children)
      button.setAttribute("aria-pressed", String(button.textContent === name));
  }

  function openModels() {
    if (state.isBusy) return;
    syncSettingsLabels();
    const p = state.providers[state.provider];
    const local = state.provider === "local";
    byId("modelService").textContent = (local ? "本地 Ollama" : "云端 API") + "  ·  " + (p.host || p.label);
    byId("modelError").textContent = "";
    const options = byId("installedModels");
    options.replaceChildren();
    const models = local && state.installed.length ? state.installed : [p.model];
    for (const model of new Set([state.model, ...models])) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = model;
      button.onclick = () => { el.modelInput.value = model; refreshAccess(); };
      options.append(button);
    }
    refreshAccess();
    el.settingsPopover.showModal();
    el.settingsToggle.setAttribute("aria-expanded", "true");
  }

  el.settingsToggle.onclick = openModels;
  el.settingsPopover.onclose = () => el.settingsToggle.setAttribute("aria-expanded", "false");
  for (const button of document.querySelectorAll(".close-dialog"))
    button.onclick = () => button.closest("dialog").close();
  el.modelInput.oninput = refreshAccess;
  byId("editKey").onclick = async () => {
    await requestKey(el.modelInput.value.trim(), "仅本窗口使用");
    refreshAccess();
  };
  byId("forgetKey").onclick = () => {
    keys.delete(slot(el.modelInput.value.trim()));
    refreshAccess();
    updateReadyBanner();
  };
  byId("modelForm").onsubmit = async event => {
    event.preventDefault();
    const model = el.modelInput.value.trim();
    const provider = state.provider;
    const btn = event.submitter || byId("modelForm").querySelector(".primary");
    btn.disabled = true;
    try {
      const data = await fetchJson("/api/model-choice", {
        method: "POST", redirect: "error", mode: "same-origin",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify({provider, model})
      });
      state.choices = data.model_choices;
      state.maxSteps = Number(el.maxStepsInput.value);
      switchProvider(provider);
      el.settingsPopover.close();
      el.messageInput.focus();
    } catch (err) {
      byId("modelError").textContent = err.message;
    } finally { btn.disabled = false; }
  };
  window.addEventListener("pagehide", () => { keys.clear(); keyBox.value = ""; });


  function autoResizeInput() {
    el.messageInput.style.height = "auto";
    el.messageInput.style.height = `${Math.min(el.messageInput.scrollHeight, 180)}px`;
  }

  function updateEmptyState() {
    el.emptyState.classList.toggle("hidden", el.messageList.children.length > 0);
  }

  function createStepCard(stepData, running = false) {
    const card = document.createElement("details");
    card.className = `step-card${stepData.is_error ? " is-error" : ""}`;
    if (running || stepData.is_error) card.open = true;

    const dotClass = running ? "running" : stepData.is_error ? "err" : "ok";
    const badgeClass = running ? "running" : stepData.is_error ? "err" : "ok";
    const badgeText = running ? "执行中" : stepData.is_error ? "失败" : "完成";
    const duration = !running && typeof stepData.duration_ms === "number"
      ? `${stepData.duration_ms} ms`
      : "";
    const serverLabel = stepData.server ? `mcp:${stepData.server}` : "mcp";

    const summary = document.createElement("summary");
    summary.innerHTML = `
      <div class="step-summary-left">
        <span class="step-dot ${dotClass}"></span>
        <span class="step-index">#${escapeHtml(stepData.step)}</span>
        <span class="step-name">${escapeHtml(stepData.name)}</span>
        <span class="step-server">${escapeHtml(serverLabel)}</span>
        <span class="step-arg-preview">${escapeHtml(summarizeArgs(stepData.args))}</span>
      </div>
      <div class="step-summary-right">
        <span class="step-duration">${escapeHtml(duration)}</span>
        <span class="step-badge ${badgeClass}">${badgeText}</span>
      </div>
    `;

    const body = document.createElement("div");
    body.className = "step-body";
    body.innerHTML = `
      <div>
        <div class="step-section-label">MCP 调用参数</div>
        <pre class="step-code step-args-code">${escapeHtml(JSON.stringify(stepData.args ?? {}, null, 2))}</pre>
      </div>
      <div class="step-result-section${running ? " hidden" : ""}">
        <div class="step-section-label">MCP 返回结果</div>
        <pre class="step-code step-result-code">${escapeHtml(stepData.result ?? "")}</pre>
      </div>
    `;

    card.appendChild(summary);
    card.appendChild(body);
    return card;
  }

  function updateStepCardResult(card, data) {
    const dot = card.querySelector(".step-dot");
    const badge = card.querySelector(".step-badge");
    const durationEl = card.querySelector(".step-duration");
    const serverEl = card.querySelector(".step-server");
    const resultSection = card.querySelector(".step-result-section");
    const resultCode = card.querySelector(".step-result-code");
    const argsCode = card.querySelector(".step-args-code");
    const argPreview = card.querySelector(".step-arg-preview");

    const isErr = Boolean(data.is_error);
    card.classList.toggle("is-error", isErr);
    dot.className = `step-dot ${isErr ? "err" : "ok"}`;
    badge.className = `step-badge ${isErr ? "err" : "ok"}`;
    badge.textContent = isErr ? "失败" : "完成";
    durationEl.textContent = typeof data.duration_ms === "number" ? `${data.duration_ms} ms` : "";
    if (serverEl && data.server) serverEl.textContent = `mcp:${data.server}`;
    if (argsCode) argsCode.textContent = JSON.stringify(data.args ?? {}, null, 2);
    if (argPreview) argPreview.textContent = summarizeArgs(data.args);
    if (resultCode) resultCode.textContent = data.result ?? "";
    if (resultSection) resultSection.classList.remove("hidden");
    if (!isErr) card.open = false;
  }

  function appendUserMessage(content) {
    const row = document.createElement("div");
    row.className = "msg-row user";
    const bubble = document.createElement("div");
    bubble.className = "user-bubble";
    bubble.textContent = content;
    row.appendChild(bubble);
    el.messageList.appendChild(row);
    updateEmptyState();
    scrollToBottom();
  }

  function createAssistantMessage(meta = {}) {
    const row = document.createElement("div");
    row.className = "msg-row assistant";

    const header = document.createElement("div");
    header.className = "assistant-header";
    header.innerHTML = `<span class="assistant-name">Yuzhou Agent</span><span class="proto-tag">MCP</span><span class="assistant-model">${escapeHtml(meta.model || state.model)}</span>`;

    const stepsGroup = document.createElement("div");
    stepsGroup.className = "steps-group";

    const textBox = document.createElement("div");
    textBox.className = "assistant-text";

    row.appendChild(header);
    row.appendChild(stepsGroup);
    row.appendChild(textBox);
    el.messageList.appendChild(row);
    updateEmptyState();
    return { row, stepsGroup, textBox };
  }

  function renderAnswer(view, item) {
    if (item.protocol !== "web" || !item.sources?.length) {
      view.textBox.innerHTML = renderMarkdownLite(item.content);
      return;
    }
    view.row.querySelector(".proto-tag").textContent = "联网搜索";
    view.textBox.innerHTML = renderMarkdownLite(item.summary);
    const list = document.createElement("div");
    list.className = "search-sources";
    item.sources.forEach((source, i) => {
      let url;
      try { url = new URL(source.url); } catch { return; }
      if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) return;
      const link = document.createElement("a");
      link.href = url.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "[" + (i + 1) + "] " + source.title;
      const detail = document.createElement("div");
      detail.textContent = url.hostname + (source.snippet ? " · " + source.snippet : "");
      list.append(link, detail);
    });
    view.textBox.append(list);
  }

  function renderHistory(history) {
    el.messageList.innerHTML = "";
    for (const item of history || []) {
      if (item.role === "user") {
        appendUserMessage(item.content);
      } else if (item.role === "assistant") {
        const view = createAssistantMessage({ model: item.model });
        for (const step of item.steps || []) {
          view.stepsGroup.appendChild(createStepCard(step, false));
        }
        if (item.status === "error") {
          view.textBox.classList.add("error-box");
          view.textBox.textContent = item.content || "执行出错";
        } else if (item.status === "max_steps") {
          view.textBox.classList.add("warn-box");
          view.textBox.textContent = item.content;
        } else {
          renderAnswer(view, item);
        }
        if (item.desktop && item.desktop.type === "plan" && item.desktop.data) {
          view.row.appendChild(createPlanCard(item.desktop.data));
        }
      }
    }
    updateEmptyState();
    scrollToBottom();
  }

  async function fetchJson(path, options = {}) {
    const res = await fetch(apiUrl(path), options);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
    return data;
  }

  async function checkHealth() {
    try {
      const data = await fetchJson("/api/health");
      state.safeRoot = data.safe_root || state.safeRoot;
      if (Array.isArray(data.providers)) {
        for (const p of data.providers) {
          state.providers[p.id] = p;
        }
      }
      state.hasCloudApiKey = Boolean(data.has_api_key);
      state.choices = data.model_choices || {};
      state.installed = data.ollama?.models || [];
      state.ollamaOnline = Boolean(data.ollama && data.ollama.online);
      state.chatContextBudget = data.chat_context_budget || state.chatContextBudget;
      state.chatMaxOutputTokens = data.chat_max_output_tokens || state.chatMaxOutputTokens;

      if (!state.providers[state.provider]) {
        state.provider = data.default_provider || "local";
      }
      const prof = state.providers[state.provider];
      if (prof) {
        state.model = state.choices[state.provider] || prof.model;
        state.contextBudget = prof.context_budget || state.contextBudget;
      }
      if (!el.maxStepsInput.dataset.touched && data.max_steps) state.maxSteps = data.max_steps;
      syncSettingsLabels();
      updateMcpPill(data.mcp);
      updateDesktopStatusDot(data.desktop);
      el.sandboxBadge.textContent = "工作区  ·  " + state.safeRoot;
      updateReadyBanner();
    } catch (err) {
      setStatus("err", "后端离线");
      updateMcpPill(null);
      el.apiBanner.textContent = `无法连接后端服务：${err.message}`;
      el.apiBanner.classList.remove("hidden");
    }
  }

  function updateDesktopStatusDot(ds) {
    if (!el.desktopDot) return;
    if (!ds) {
      el.desktopDot.className = "status-dot";
      return;
    }
    el.desktopDot.className = `status-dot ${ds.authorized ? "ok" : "warn"}`;
  }

  function createPlanCard(plan) {
    const card = document.createElement("div");
    card.className = "plan-card";

    const isPending = plan.status === "pending_confirmation";
    const statusMap = {
      pending_confirmation: { cls: "running", txt: "待确认" },
      executed: { cls: "ok", txt: "已执行" },
      cancelled: { cls: "", txt: "已取消" },
      failed: { cls: "err", txt: "失败" },
    };
    const st = statusMap[plan.status] || { cls: "", txt: plan.status };
    const moves = plan.moves || [];
    const needsReview = plan.needs_review || [];
    const matched = plan.matched_files || [];
    const protectedProjects = plan.protected_projects || [];

    const head = document.createElement("div");
    head.className = "plan-head";
    head.innerHTML = `
      <div>
        <div class="plan-title">整理计划 · ${escapeHtml(plan.summary || "待确认")}</div>
        <div class="plan-sub">目录：${escapeHtml(plan.desktop_root)} · 规划方式：${plan.planner_mode === "llm" ? "LLM 语义分类" : "本地语义规则兜底"}</div>
      </div>
      <span class="step-badge ${st.cls}">${escapeHtml(st.txt)}</span>
    `;
    card.appendChild(head);

    if (matched.length) {
      const box = document.createElement("div");
      box.className = "plan-note-box";
      box.innerHTML = `<strong>匹配文件（${matched.length}）</strong>：` + matched
        .map((m) => `<code>${escapeHtml(m.name)}</code>（${escapeHtml(m.reason)}）`)
        .join("、");
      card.appendChild(box);
    }

    const movesWrap = document.createElement("div");
    movesWrap.className = "plan-moves";
    if (!moves.length) {
      movesWrap.innerHTML = `<div class="drawer-empty">当前没有建议移动的文件</div>`;
    } else {
      for (const mv of moves) {
        const row = document.createElement("div");
        row.className = "plan-move-row";
        row.dataset.moveId = mv.id;
        row.innerHTML = `
          <div class="plan-move-top">
            <label class="plan-check-label">
              <input type="checkbox" class="move-enable" ${mv.enabled !== false ? "checked" : ""} ${isPending ? "" : "disabled"} />
              <span>${escapeHtml(mv.name)}</span>
            </label>
            <div style="display:flex;align-items:center;gap:6px;">
              <span class="step-index">→</span>
              <input type="text" class="plan-folder-input" value="${escapeHtml(mv.target_folder)}" ${isPending ? "" : "disabled"} aria-label="目标分类文件夹" />
              ${mv.will_conflict ? `<span class="step-badge running">同名自动重命名</span>` : ""}
            </div>
          </div>
          <div class="plan-reason">${escapeHtml(mv.reason || "语义分类")} · 原路径：<code>${escapeHtml(mv.rel_path)}</code></div>
        `;
        movesWrap.appendChild(row);
      }
    }
    card.appendChild(movesWrap);

    if (needsReview.length) {
      const box = document.createElement("div");
      box.className = "plan-note-box";
      box.innerHTML = `<strong>待人工确认（保持原位，${needsReview.length}）</strong>：` + needsReview
        .map((n) => `<code>${escapeHtml(n.name)}</code>（${escapeHtml(n.reason)}）`)
        .join("、");
      card.appendChild(box);
    }

    if (protectedProjects.length) {
      const box = document.createElement("div");
      box.className = "plan-note-box";
      box.innerHTML = `<strong>已保护项目目录（不拆分）</strong>：` + protectedProjects
        .map((p) => `<code>${escapeHtml(p.name)}</code>`)
        .join("、");
      card.appendChild(box);
    }

    const progressBox = document.createElement("div");
    progressBox.className = "plan-progress hidden";
    progressBox.innerHTML = `
      <div class="progress-track"><div class="progress-fill"></div></div>
      <div class="plan-reason progress-text">准备执行…</div>
      <pre class="step-code progress-log hidden"></pre>
    `;
    card.appendChild(progressBox);

    if (isPending && moves.length) {
      const footer = document.createElement("div");
      footer.className = "plan-footer";
      footer.innerHTML = `
        <span class="plan-reason">未点击确认前不会移动任何文件，可自由修改目标分类或取消勾选。</span>
        <div class="plan-actions">
          <button class="ghost-btn border-btn plan-cancel-btn" type="button">取消</button>
          <button class="primary-btn plan-exec-btn" type="button">确认执行整理</button>
        </div>
      `;
      card.appendChild(footer);

      const badge = head.querySelector(".step-badge");
      const execBtn = footer.querySelector(".plan-exec-btn");
      const cancelBtn = footer.querySelector(".plan-cancel-btn");

      cancelBtn.addEventListener("click", async () => {
        try {
          await fetchJson(`/api/desktop/plans/${encodeURIComponent(plan.plan_id)}/cancel`, { method: "POST" });
          badge.className = "step-badge";
          badge.textContent = "已取消";
          footer.remove();
          card.querySelectorAll("input").forEach((inp) => { inp.disabled = true; });
        } catch (err) {
          alert(`取消失败：${err.message}`);
        }
      });

      execBtn.addEventListener("click", async () => {
        const updates = Array.from(card.querySelectorAll(".plan-move-row")).map((row) => ({
          id: row.dataset.moveId,
          enabled: row.querySelector(".move-enable").checked,
          target_folder: row.querySelector(".plan-folder-input").value.trim() || "其他",
        }));
        execBtn.disabled = true;
        cancelBtn.disabled = true;
        progressBox.classList.remove("hidden");
        const fill = progressBox.querySelector(".progress-fill");
        const pText = progressBox.querySelector(".progress-text");
        const pLog = progressBox.querySelector(".progress-log");
        pLog.classList.remove("hidden");
        pLog.textContent = "";

        try {
          await fetchJson(`/api/desktop/plans/${encodeURIComponent(plan.plan_id)}/update`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ moves: updates }),
          });

          const response = await fetch(apiUrl(`/api/desktop/plans/${encodeURIComponent(plan.plan_id)}/execute/stream`), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ confirmed: true }),
          });
          if (!response.ok) {
            const errData = await response.json().catch(() => ({}));
            throw new Error(errData.error || `执行失败 (${response.status})`);
          }

          const reader = response.body.getReader();
          const decoder = new TextDecoder("utf-8");
          let buf = "";
          while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buf += decoder.decode(value, { stream: true });
            let sep;
            while ((sep = buf.indexOf("\n\n")) !== -1) {
              const blk = buf.slice(0, sep).replace(/\r/g, "");
              buf = buf.slice(sep + 2);
              let evt = "message";
              const lines = [];
              for (const ln of blk.split("\n")) {
                if (ln.startsWith("event:")) evt = ln.slice(6).trim();
                else if (ln.startsWith("data:")) lines.push(ln.slice(5).trim());
              }
              if (!lines.length) continue;
              const data = JSON.parse(lines.join("\n"));
              if (evt === "item_done") {
                const pct = data.total ? Math.round((data.current / data.total) * 100) : 100;
                fill.style.width = `${pct}%`;
                pText.textContent = `执行进度 ${data.current} / ${data.total}（${pct}%）`;
                const note = data.item.note || data.item.error || "";
                pLog.textContent += `[${data.item.status}] ${data.item.name} ${note}\n`;
              } else if (evt === "done") {
                const stats = data.batch.stats;
                badge.className = data.batch.status === "completed" ? "step-badge ok" : "step-badge running";
                badge.textContent = data.batch.status === "completed" ? "已完成" : "部分完成";
                pText.textContent = `完成：移动 ${stats.moved}，重命名避让 ${stats.renamed}，跳过 ${stats.skipped}，失败 ${stats.failed}` +
                  (data.batch.report_path ? ` · 报告：${data.batch.report_path}` : "");
                footer.remove();
                card.querySelectorAll("input").forEach((inp) => { inp.disabled = true; });
                refreshDesktopPanel();
              } else if (evt === "error") {
                pText.textContent = `错误：${data.error}`;
                execBtn.disabled = false;
                cancelBtn.disabled = false;
              }
            }
          }
        } catch (err) {
          pText.textContent = `执行出错：${err.message}`;
          execBtn.disabled = false;
          cancelBtn.disabled = false;
        }
      });
    }

    return card;
  }

  async function refreshDesktopPanel() {
    try {
      const ds = await fetchJson("/api/desktop/status");
      updateDesktopStatusDot(ds);
      el.realDesktopPath.textContent = ds.real_desktop_path;
      el.activeDesktopPath.textContent = ds.active_root;
      el.onedriveTag.classList.toggle("hidden", !ds.is_onedrive_redirected);
      el.allowSnippetCheck.checked = Boolean(ds.allow_content_preview);
      if (ds.mock_root && !el.mockRootInput.value) el.mockRootInput.value = ds.mock_root;

      el.desktopAuthBadge.className = `step-badge ${ds.authorized ? "ok" : "running"}`;
      el.desktopAuthBadge.textContent = ds.authorized
        ? (ds.mode === "mock" ? "已授权（模拟桌面）" : "已授权（真实桌面）")
        : "未授权";
      el.revokeAuthBtn.classList.toggle("hidden", !ds.authorized);
      el.desktopModalMeta.textContent = ds.authorized
        ? `当前操作范围：${ds.active_root}`
        : "请先授权访问桌面或指定模拟桌面目录后使用";

      const histData = await fetchJson("/api/desktop/history");
      const history = histData.history || [];
      el.historyCountText.textContent = `${history.length} 条`;
      if (!history.length) {
        el.desktopHistoryList.innerHTML = `<div class="drawer-empty">暂无桌面整理记录</div>`;
      } else {
        el.desktopHistoryList.innerHTML = "";
        for (const h of history) {
          const canUndo = (h.status === "completed" || h.status === "partial") &&
            (h.operations || []).some((op) => op.status === "moved" && !op.undone);
          const row = document.createElement("div");
          row.className = "history-card";
          const s = h.stats || {};
          row.innerHTML = `
            <div class="history-meta">
              <div class="history-title">${escapeHtml(h.batch_id)} · ${escapeHtml(h.status)}</div>
              <div class="history-sub">移动 ${s.moved ?? 0} · 重命名 ${s.renamed ?? 0} · 跳过 ${s.skipped ?? 0} · 失败 ${s.failed ?? 0}</div>
            </div>
            ${canUndo ? `<button class="ghost-btn border-btn" type="button">撤销此批</button>` : `<span class="step-badge">${h.status === "undone" ? "已撤销" : "不可撤销"}</span>`}
          `;
          if (canUndo) {
            row.querySelector("button").addEventListener("click", () => handleDesktopUndo(h.batch_id));
          }
          el.desktopHistoryList.appendChild(row);
        }
      }
    } catch (err) {
      el.desktopModalMeta.textContent = `加载失败：${err.message}`;
    }
  }

  async function openDesktopModal() {
    el.desktopModal.classList.remove("hidden");
    await refreshDesktopPanel();
  }

  async function handleDesktopUndo(batchId = null) {
    try {
      const res = await fetchJson("/api/desktop/undo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(batchId ? { batch_id: batchId } : {}),
      });
      el.desktopModalMeta.textContent = `撤销完成：恢复 ${res.restored} 个，冲突保留 ${res.conflicts} 个，缺失 ${res.missing} 个`;
      await refreshDesktopPanel();
    } catch (err) {
      el.desktopModalMeta.textContent = `撤销失败：${err.message}`;
    }
  }

  async function runDesktopScan() {
    el.scanStatsText.textContent = "扫描中…";
    try {
      const res = await fetchJson("/api/desktop/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const s = res.stats;
      el.scanStatsText.textContent = `可见 ${s.total_visible}（文件 ${s.files} / 保护项目 ${s.projects_protected}）· 跳过 ${s.skipped_count}`;
      el.desktopScanPreview.classList.remove("hidden");
      const rows = (res.items || []).map(
        (it) => `<div class="scan-item-row"><span class="scan-item-name">${it.is_dir ? "📁" : "📄"} ${escapeHtml(it.name)}</span><span class="file-meta">${it.is_project ? "已保护项目" : (it.is_dir ? "目录" : escapeHtml(formatBytes(it.size)))}</span></div>`,
      );
      el.desktopScanPreview.innerHTML = rows.length ? rows.join("") : `<div class="drawer-empty">目录为空</div>`;
    } catch (err) {
      el.scanStatsText.textContent = err.message;
      el.desktopScanPreview.classList.add("hidden");
    }
  }

  async function runQuickPlan() {
    const headers = await modelHeaders("确认并规划");
    if (!headers) return;
    const inst = el.quickPlanInput.value.trim() || "帮我整理一下桌面";
    el.quickPlanBtn.disabled = true;
    el.quickPlanBtn.textContent = "规划中…";
    try {
      const plan = await fetchJson("/api/desktop/plan", {
        method: "POST", redirect: "error", headers,
        body: JSON.stringify({
          instruction: inst,
          provider: state.provider,
          model: state.model,
        }),
      });
      el.desktopPlanSection.classList.remove("hidden");
      el.desktopPlanHost.innerHTML = "";
      el.desktopPlanHost.appendChild(createPlanCard(plan));
    } catch (err) {
      el.desktopModalMeta.textContent = `规划失败：${err.message}`;
    } finally {
      el.quickPlanBtn.disabled = false;
      el.quickPlanBtn.textContent = "生成整理计划";
    }
  }

  function renderMcpModal(data) {
    const status = data.status || {};
    const tools = data.tools || [];
    const servers = status.servers || [];
    updateMcpPill(status);

    el.mcpModalMeta.textContent = `协议版本 ${status.protocol_version || "2024-11-05"} · 传输方式 stdio JSON-RPC 2.0 · 共 ${tools.length} 个工具`;

    const serversHtml = servers
      .map((s) => {
        const badgeCls = s.connected ? "ok" : "err";
        const badgeTxt = s.connected ? "已连接" : "未连接";
        const version = s.server_info?.version ? `v${s.server_info.version}` : "";
        return `
          <div class="mcp-server-card">
            <div class="mcp-row-head">
              <span class="mcp-name">${escapeHtml(s.name)} ${escapeHtml(version)}</span>
              <span class="step-badge ${badgeCls}">${badgeTxt}</span>
            </div>
            <div class="mcp-desc">传输：${escapeHtml(s.transport)} · 协议：${escapeHtml(s.protocol_version)} · 工具数：${escapeHtml(s.tool_count)}</div>
            ${s.error ? `<pre class="step-code">${escapeHtml(s.error)}</pre>` : ""}
          </div>
        `;
      })
      .join("");

    const toolsHtml = tools.length
      ? tools
          .map(
            (t) => `
          <div class="mcp-tool-card">
            <div class="mcp-row-head">
              <span class="mcp-name">${escapeHtml(t.name)}</span>
              <span class="step-server">mcp:${escapeHtml(t.server)}</span>
            </div>
            <div class="mcp-desc">${escapeHtml(t.description || "无描述")}</div>
            <pre class="step-code">${escapeHtml(JSON.stringify(t.inputSchema || {}, null, 2))}</pre>
          </div>
        `,
          )
          .join("")
      : `<div class="drawer-empty">尚未发现 MCP 工具</div>`;

    el.mcpModalBody.innerHTML = `
      <div>
        <div class="mcp-section-title">已配置 MCP 服务</div>
        <div class="mcp-list">${serversHtml}</div>
      </div>
      <div>
        <div class="mcp-section-title">动态发现的工具（tools/list）</div>
        <div class="mcp-list">${toolsHtml}</div>
      </div>
    `;
  }

  async function openMcpModal() {
    el.mcpModal.classList.remove("hidden");
    el.mcpModalMeta.textContent = "加载中…";
    el.mcpModalBody.innerHTML = `<div class="drawer-empty">正在读取 MCP 状态…</div>`;
    try {
      const data = await fetchJson("/api/mcp/tools");
      renderMcpModal(data);
    } catch (err) {
      el.mcpModalMeta.textContent = "获取失败";
      el.mcpModalBody.innerHTML = `<div class="drawer-empty">${escapeHtml(err.message)}</div>`;
    }
  }

  async function reloadMcpTools() {
    el.reloadMcpBtn.disabled = true;
    el.reloadMcpBtn.textContent = "发现中…";
    try {
      const data = await fetchJson("/api/mcp/reload", { method: "POST" });
      renderMcpModal(data);
    } catch (err) {
      el.mcpModalMeta.textContent = `重载失败：${err.message}`;
    } finally {
      el.reloadMcpBtn.disabled = false;
      el.reloadMcpBtn.textContent = "重新发现";
    }
  }

  function renderSessionOptions() {
    el.sessionSelect.innerHTML = "";
    for (const s of state.sessions) {
      const opt = document.createElement("option");
      opt.value = s.session_id;
      opt.textContent = s.title || "新对话";
      if (s.session_id === state.sessionId) opt.selected = true;
      el.sessionSelect.appendChild(opt);
    }
  }

  async function loadSessions(preferredId = null) {
    const data = await fetchJson("/api/sessions");
    state.sessions = data.sessions || [];
    if (preferredId) {
      state.sessionId = preferredId;
    } else if (state.sessions.length && !state.sessions.some((s) => s.session_id === state.sessionId)) {
      state.sessionId = state.sessions[0].session_id;
    }
    renderSessionOptions();
  }

  async function loadSessionDetail(sessionId) {
    const data = await fetchJson(`/api/sessions/${encodeURIComponent(sessionId)}`);
    state.sessionId = data.session_id;
    renderHistory(data.history || []);
    renderSessionOptions();
  }

  async function createNewSession() {
    if (state.isBusy) return;
    const data = await fetchJson("/api/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        provider: state.provider,
        model: state.model,
        mode: state.mode,
        max_steps: state.maxSteps,
      }),
    });
    await loadSessions(data.session_id);
    renderHistory([]);
    el.messageInput.focus();
  }

  async function clearCurrentSession() {
    if (state.isBusy) return;
    await fetchJson(`/api/sessions/${encodeURIComponent(state.sessionId)}/clear`, {
      method: "POST",
    });
    await loadSessions(state.sessionId);
    renderHistory([]);
    el.messageInput.focus();
  }

  async function streamChat(message, fromDraft = false) {
    if (state.isBusy || keyDialog.open) return;
    const headers = await modelHeaders("确认并发送");
    if (!headers || state.isBusy) return;
    if (fromDraft) {
      el.messageInput.value = "";
      el.messageInput.dispatchEvent(new Event("input", { bubbles: true }));
    }
    let authFailure = false;
    const mode = state.mode;
    appendUserMessage(message);
    const view = createAssistantMessage({ model: state.model });
    const thinking = document.createElement("div");
    thinking.className = "thinking-line";
    thinking.innerHTML = `<span class="thinking-dot"></span><span></span>`;
    const statusText = thinking.querySelector("span:last-child");
    statusText.textContent = mode === "chat" ? "正在回复…" : "正在思考…";
    view.textBox.appendChild(thinking);
    scrollToBottom();

    const stepCards = new Map();
    let mutatedFiles = false;
    let receivedFinal = false;

    setBusy(true);
    try {
      const response = await fetch(apiUrl("/api/chat/stream"), {
        method: "POST", redirect: "error", headers,
        body: JSON.stringify({
          session_id: state.sessionId,
          message,
          provider: state.provider,
          mode,
          model: state.model,
          max_steps: state.maxSteps,
        }),
      });

      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error(errData.error || `请求失败 (${response.status})`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      const handleEvent = (eventName, payload) => {
        if (eventName === "web_search") {
          view.row.querySelector(".proto-tag").textContent = "联网搜索";
          statusText.textContent = payload.phase === "searching" ? "正在搜索 DuckDuckGo…" : "找到 " + payload.count + " 条结果，正在整理摘要…";
        } else if (eventName === "step_start") {
          if (mode === "agent") {
            statusText.textContent = `第 ${payload.step} / ${payload.max_steps} 步处理中…`;
          }
        } else if (eventName === "tool_call") {
          const card = createStepCard(payload, true);
          stepCards.set(payload.id, card);
          view.stepsGroup.appendChild(card);
          scrollToBottom();
        } else if (eventName === "tool_result") {
          const card = stepCards.get(payload.id);
          if (card) updateStepCardResult(card, payload);
          else view.stepsGroup.appendChild(createStepCard(payload, false));
          scrollToBottom();
        } else if (eventName === "assistant") {
          receivedFinal = true;
          view.textBox.classList.remove("error-box", "warn-box");
          if (payload.status === "max_steps") {
            view.textBox.classList.add("warn-box");
            view.textBox.textContent = payload.content || "";
          } else {
            renderAnswer(view, payload);
          }
          scrollToBottom();
        } else if (eventName === "error") {
          receivedFinal = true;
          view.textBox.classList.add("error-box");
          view.textBox.textContent = payload.error || "执行失败";
          authFailure = /认证失败 \[(401|403)\]/.test(payload.error || "");
          scrollToBottom();
        } else if (eventName === "desktop_plan") {
          view.row.appendChild(createPlanCard(payload));
          scrollToBottom();
        } else if (eventName === "desktop_status") {
          updateDesktopStatusDot(payload);
        } else if (eventName === "done") {
          mutatedFiles = Boolean(payload.mutated_files);
          if (!receivedFinal && view.textBox.contains(thinking)) {
            view.textBox.textContent = "已完成。";
          }
        }
      };

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let sepIndex;
        while ((sepIndex = buffer.indexOf("\n\n")) !== -1) {
          const rawBlock = buffer.slice(0, sepIndex).replace(/\r/g, "");
          buffer = buffer.slice(sepIndex + 2);
          if (!rawBlock.trim()) continue;

          let eventName = "message";
          const dataLines = [];
          for (const line of rawBlock.split("\n")) {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
          }
          if (dataLines.length) {
            try {
              handleEvent(eventName, JSON.parse(dataLines.join("\n")));
            } catch {
              // 忽略碎片
            }
          }
        }
      }

      await loadSessions(state.sessionId);
      if (mutatedFiles && state.drawerOpen) loadDirectory(state.currentDir);
    } catch (err) {
      view.textBox.classList.add("error-box");
      view.textBox.textContent = err.message || "发送失败";
    } finally {
      setBusy(false);
      if (authFailure) {
        keys.delete(slot());
        rejected.add(slot());
        updateReadyBanner();
        if (fromDraft && !mutatedFiles && stepCards.size === 0 && !el.messageInput.value) {
          el.messageInput.value = message;
          el.messageInput.dispatchEvent(new Event("input", { bubbles: true }));
        }
        if (isLocalPage()) await requestKey(state.model, "更新密钥");
      }
      el.messageInput.focus();
      scrollToBottom();
    }
  }

  function renderBreadcrumbs(dirPath) {
    el.breadcrumbBar.innerHTML = "";
    const parts = dirPath === "." ? [] : dirPath.split("/").filter(Boolean);

    const rootBtn = document.createElement("button");
    rootBtn.type = "button";
    rootBtn.className = `crumb-btn${parts.length === 0 ? " current" : ""}`;
    rootBtn.textContent = "根目录";
    rootBtn.addEventListener("click", () => loadDirectory("."));
    el.breadcrumbBar.appendChild(rootBtn);

    let acc = "";
    parts.forEach((seg, idx) => {
      const sep = document.createElement("span");
      sep.textContent = "/";
      el.breadcrumbBar.appendChild(sep);

      acc = acc ? `${acc}/${seg}` : seg;
      const target = acc;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `crumb-btn${idx === parts.length - 1 ? " current" : ""}`;
      btn.textContent = seg;
      btn.addEventListener("click", () => loadDirectory(target));
      el.breadcrumbBar.appendChild(btn);
    });
  }

  async function loadDirectory(dirPath = ".") {
    el.filesList.innerHTML = `<div class="drawer-empty">正在读取…</div>`;
    try {
      const data = await fetchJson(`/api/files?path=${encodeURIComponent(dirPath)}`);
      state.currentDir = data.path || ".";
      el.drawerPathLabel.textContent = state.currentDir === "." ? state.safeRoot : state.currentDir;
      renderBreadcrumbs(state.currentDir);

      const entries = data.entries || [];
      el.filesList.innerHTML = "";
      if (!entries.length) {
        el.filesList.innerHTML = `<div class="drawer-empty">目录为空</div>`;
        return;
      }

      for (const item of entries) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "file-row";
        if (!item.safe) btn.disabled = true;

        const isDir = item.type === "dir";
        const iconSvg = isDir
          ? `<svg class="file-icon" viewBox="0 0 16 16" fill="none"><path d="M2.25 4.25C2.25 3.698 2.698 3.25 3.25 3.25H6.2L7.7 4.75H12.75C13.302 4.75 13.75 5.198 13.75 5.75V11.75C13.75 12.302 13.302 12.75 12.75 12.75H3.25C2.698 12.75 2.25 12.302 2.25 11.75V4.25Z" stroke="currentColor" stroke-width="1.3"/></svg>`
          : `<svg class="file-icon" viewBox="0 0 16 16" fill="none"><path d="M4 2.5H9.5L12.5 5.5V13.5H4V2.5Z" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>`;

        const rightTag = !item.safe
          ? `<span class="file-tag-blocked">受限</span>`
          : isDir
            ? `<span class="file-meta">目录</span>`
            : `<span class="file-meta">${escapeHtml(formatBytes(item.size))}</span>`;

        btn.innerHTML = `
          <span class="file-row-left">
            ${iconSvg}
            <span class="file-name">${escapeHtml(item.name)}</span>
          </span>
          ${rightTag}
        `;

        if (item.safe) {
          btn.addEventListener("click", () => {
            if (isDir) loadDirectory(item.path);
            else openFilePreview(item.path);
          });
        }
        el.filesList.appendChild(btn);
      }
    } catch (err) {
      el.filesList.innerHTML = `<div class="drawer-empty">${escapeHtml(err.message)}</div>`;
    }
  }

  async function openFilePreview(filePath) {
    el.previewTitle.textContent = filePath;
    el.previewMeta.textContent = "加载中…";
    el.previewContent.textContent = "";
    el.previewModal.classList.remove("hidden");

    try {
      const data = await fetchJson(`/api/file?path=${encodeURIComponent(filePath)}`);
      el.previewMeta.textContent = `${data.full_path} · ${formatBytes(data.size)}`;
      el.previewContent.textContent = data.content;
    } catch (err) {
      el.previewMeta.textContent = "无法预览";
      el.previewContent.textContent = err.message;
    }
  }

  function setDrawerOpen(open) {
    state.drawerOpen = open;
    el.filesDrawer.classList.toggle("open", open);
    el.toggleFilesBtn.classList.toggle("active", open);
    el.toggleFilesBtn.setAttribute("aria-expanded", String(open));
    if (open) loadDirectory(state.currentDir);
  }

  const webPrefix = /^\s*(?:\/search(?=$|[\s:：])|(?:请(?:你)?|帮我|请帮我)?(?:联网搜索|联网查一下|联网搜一下|上网搜一下|上网搜索|搜索网页|网上查一下))[\s:：]*/i;
  function syncWebButton() {
    const active = webPrefix.test(el.messageInput.value);
    el.webButton.setAttribute("aria-pressed", String(active));
    el.webNote.classList.toggle("hidden", !active);
    el.webButton.title = active ? "取消本次联网搜索" : "添加 /search 前缀，发送后仅将本次关键词交给 DuckDuckGo";
  }
  el.webButton.addEventListener("click", () => {
    const value = el.messageInput.value;
    el.messageInput.value = webPrefix.test(value) ? value.replace(webPrefix, "") : "/search " + value.trimStart();
    syncWebButton();
    autoResizeInput();
    el.messageInput.focus();
  });
  el.messageInput.addEventListener("input", syncWebButton);

  el.chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    if (state.isBusy) return;
    const text = el.messageInput.value.trim();
    if (!text) return;
    streamChat(text, true);
  });

  el.messageInput.addEventListener("input", autoResizeInput);
  el.messageInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      el.chatForm.requestSubmit();
    }
  });

  document.querySelectorAll(".starter-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      if (state.isBusy || state.mode !== "agent") return;
      const prompt = chip.dataset.prompt || "";
      if (prompt) streamChat(prompt);
    });
  });

  el.sessionSelect.addEventListener("change", () => {
    if (!state.isBusy) loadSessionDetail(el.sessionSelect.value);
  });

  el.newSessionBtn.addEventListener("click", createNewSession);
  el.clearSessionBtn.addEventListener("click", clearCurrentSession);
  el.toggleFilesBtn.addEventListener("click", () => setDrawerOpen(!state.drawerOpen));
  el.closeFilesBtn.addEventListener("click", () => setDrawerOpen(false));
  el.refreshFilesBtn.addEventListener("click", () => loadDirectory(state.currentDir));

  el.mcpBtn.addEventListener("click", openMcpModal);
  el.reloadMcpBtn.addEventListener("click", reloadMcpTools);
  el.closeMcpBtn.addEventListener("click", () => el.mcpModal.classList.add("hidden"));
  el.mcpModal.addEventListener("click", (e) => {
    if (e.target === el.mcpModal) el.mcpModal.classList.add("hidden");
  });

  el.desktopBtn.addEventListener("click", openDesktopModal);
  el.closeDesktopBtn.addEventListener("click", () => el.desktopModal.classList.add("hidden"));
  el.desktopModal.addEventListener("click", (e) => {
    if (e.target === el.desktopModal) el.desktopModal.classList.add("hidden");
  });
  el.authRealBtn.addEventListener("click", async () => {
    await fetchJson("/api/desktop/authorize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        authorized: true,
        mode: "real",
        allow_content_preview: el.allowSnippetCheck.checked,
      }),
    });
    await refreshDesktopPanel();
  });
  el.revokeAuthBtn.addEventListener("click", async () => {
    await fetchJson("/api/desktop/authorize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ authorized: false, mode: "real" }),
    });
    await refreshDesktopPanel();
  });
  el.authMockBtn.addEventListener("click", async () => {
    const mockRoot = el.mockRootInput.value.trim();
    if (!mockRoot) {
      el.desktopModalMeta.textContent = "请先填写模拟桌面目录路径";
      return;
    }
    try {
      await fetchJson("/api/desktop/authorize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          authorized: true,
          mode: "mock",
          mock_root: mockRoot,
          allow_content_preview: el.allowSnippetCheck.checked,
        }),
      });
      await refreshDesktopPanel();
    } catch (err) {
      el.desktopModalMeta.textContent = `切换模拟桌面失败：${err.message}`;
    }
  });
  el.allowSnippetCheck.addEventListener("change", async () => {
    const ds = await fetchJson("/api/desktop/status");
    await fetchJson("/api/desktop/authorize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        authorized: ds.authorized,
        mode: ds.mode,
        mock_root: ds.mock_root || undefined,
        allow_content_preview: el.allowSnippetCheck.checked,
      }),
    });
    await refreshDesktopPanel();
  });
  el.scanDesktopBtn.addEventListener("click", runDesktopScan);
  el.quickPlanBtn.addEventListener("click", runQuickPlan);
  el.desktopUndoBtn.addEventListener("click", () => handleDesktopUndo(null));

  if (el.providerSwitch) {
    el.providerSwitch.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchProvider(btn.dataset.provider));
    });
  }

  el.modeSwitch.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.mode = btn.dataset.mode;
      localStorage.setItem("yuzhou_mode", state.mode);
      syncSettingsLabels();
    });
  });

  el.closePreviewBtn.addEventListener("click", () => el.previewModal.classList.add("hidden"));
  el.previewModal.addEventListener("click", (e) => {
    if (e.target === el.previewModal) el.previewModal.classList.add("hidden");
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !document.querySelector("dialog[open]")) {
      el.previewModal.classList.add("hidden");
      el.mcpModal.classList.add("hidden");
      el.desktopModal.classList.add("hidden");
      el.settingsPopover.close();
      el.settingsToggle.setAttribute("aria-expanded", "false");
    }
  });

  async function init() {
    syncSettingsLabels();
    await checkHealth();
    try {
      await loadSessions("default");
      await loadSessionDetail(state.sessionId);
    } catch {
      // 忽略离线时的初始化异常
    }
    el.messageInput.focus();
  }

  init();
})();
