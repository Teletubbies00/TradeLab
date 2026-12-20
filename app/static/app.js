(() => {
  "use strict";

  const state = {
    currentView: "chat",
    sessions: [],
    activeSessionId: null,
    isSending: false,
    isComposing: false,
    lastFailedMessage: null,
    tradesPage: 1,
    tradesPageSize: 15,
    pendingDeleteSessionId: null,
    pendingRenameSessionId: null,
  };

  // DOM 參照
  const workspaceEl = document.querySelector(".workspace");
  const navItems = document.querySelectorAll(".nav-item");
  const views = document.querySelectorAll(".view");
  const viewTitleEl = document.getElementById("view-title");
  const activeSessionBadge = document.getElementById("active-session-badge");
  const modelStatusPill = document.getElementById("model-status-pill");
  const toggleTraceBtn = document.getElementById("toggle-trace-btn");

  const sessionListEl = document.getElementById("session-list");
  const newSessionBtn = document.getElementById("new-session-btn");
  const chatMessagesEl = document.getElementById("chat-messages");
  const pendingDraftsEl = document.getElementById("pending-drafts-container");
  const chatInputEl = document.getElementById("chat-input");
  const sendBtn = document.getElementById("send-btn");
  const chatStatusHint = document.getElementById("chat-status-hint");
  const chatErrorBanner = document.getElementById("chat-error-banner");
  const chatErrorText = document.getElementById("chat-error-text");
  const chatRetryBtn = document.getElementById("chat-retry-btn");

  const traceMetaEl = document.getElementById("trace-meta");
  const traceContentEl = document.getElementById("trace-content");

  // Modal 元素
  const confirmModal = document.getElementById("confirm-modal");
  const modalTitleEl = document.getElementById("modal-title");
  const modalMessageEl = document.getElementById("modal-message");
  const modalCancelBtn = document.getElementById("modal-cancel-btn");
  const modalConfirmBtn = document.getElementById("modal-confirm-btn");

  const renameModal = document.getElementById("rename-modal");
  const renameInput = document.getElementById("rename-input");
  const renameCancelBtn = document.getElementById("rename-cancel-btn");
  const renameConfirmBtn = document.getElementById("rename-confirm-btn");

  // 交易紀錄元素
  const csvFileInput = document.getElementById("csv-file-input");
  const previewCsvBtn = document.getElementById("preview-csv-btn");
  const confirmImportBtn = document.getElementById("confirm-import-btn");
  const importFeedbackEl = document.getElementById("import-feedback");
  const importPreviewEl = document.getElementById("import-preview-container");
  const filterSymbolEl = document.getElementById("filter-symbol");
  const filterSideEl = document.getElementById("filter-side");
  const filterDateFromEl = document.getElementById("filter-date-from");
  const filterDateToEl = document.getElementById("filter-date-to");
  const sortByEl = document.getElementById("sort-by");
  const sortDirEl = document.getElementById("sort-dir");
  const applyFiltersBtn = document.getElementById("apply-filters-btn");
  const resetFiltersBtn = document.getElementById("reset-filters-btn");
  const tradesTableEl = document.getElementById("trades-table-container");
  const tradesTotalBadge = document.getElementById("trades-total-badge");
  const prevPageBtn = document.getElementById("prev-page-btn");
  const nextPageBtn = document.getElementById("next-page-btn");
  const pageInfoEl = document.getElementById("page-info");

  // 系統設定元素
  const refreshStatusBtn = document.getElementById("refresh-status-btn");
  const systemStatusGrid = document.getElementById("system-status-grid");
  const systemErrorBox = document.getElementById("system-error-box");

  // 安全跳脫 HTML（防 XSS）
  function escapeHtml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatInlineMarkdown(escapedLine) {
    return escapedLine
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>");
  }

  // 安全 Markdown 渲染：先做 HTML Escape，再解析標題/表格/列表/程式碼/分隔線
  function renderSafeMarkdown(rawText) {
    let escaped = escapeHtml(rawText || "").replace(/\r\n/g, "\n");
    const codeBlocks = [];
    escaped = escaped.replace(/```[^\n]*\n?([\s\S]*?)```/g, (_, code) => {
      const idx = codeBlocks.length;
      codeBlocks.push(`<pre><code>${code.trim()}</code></pre>`);
      return `\n@@CODEBLOCK_${idx}@@\n`;
    });

    const lines = escaped.split("\n");
    const out = [];
    let i = 0;

    const isTableSep = (line) =>
      /^\s*\|?(\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$/.test(line);

    const splitTableRow = (line) =>
      line
        .trim()
        .replace(/^\|/, "")
        .replace(/\|$/, "")
        .split("|")
        .map((c) => formatInlineMarkdown(c.trim()));

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        i += 1;
        continue;
      }

      const cbMatch = trimmed.match(/^@@CODEBLOCK_(\d+)@@$/);
      if (cbMatch) {
        out.push(codeBlocks[Number(cbMatch[1])]);
        i += 1;
        continue;
      }

      if (/^(-{3,}|\*{3,})$/.test(trimmed)) {
        out.push("<hr />");
        i += 1;
        continue;
      }

      const hMatch = trimmed.match(/^(#{1,4})\s+(.*)$/);
      if (hMatch) {
        const level = hMatch[1].length;
        out.push(`<h${level}>${formatInlineMarkdown(hMatch[2])}</h${level}>`);
        i += 1;
        continue;
      }

      // Markdown table
      if (
        trimmed.includes("|") &&
        i + 1 < lines.length &&
        isTableSep(lines[i + 1])
      ) {
        const headers = splitTableRow(trimmed);
        i += 2;
        const bodyRows = [];
        while (i < lines.length && lines[i].trim().includes("|")) {
          bodyRows.push(splitTableRow(lines[i]));
          i += 1;
        }
        const thHtml = headers.map((h) => `<th>${h}</th>`).join("");
        const tbHtml = bodyRows
          .map(
            (row) =>
              `<tr>${row.map((cell) => `<td>${cell}</td>`).join("")}</tr>`
          )
          .join("");
        out.push(
          `<div class="md-table-wrap"><table><thead><tr>${thHtml}</tr></thead><tbody>${tbHtml}</tbody></table></div>`
        );
        continue;
      }

      // Unordered list
      if (/^[-*]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
          items.push(
            `<li>${formatInlineMarkdown(lines[i].trim().replace(/^[-*]\s+/, ""))}</li>`
          );
          i += 1;
        }
        out.push(`<ul>${items.join("")}</ul>`);
        continue;
      }

      // Ordered list
      if (/^\d+\.\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
          items.push(
            `<li>${formatInlineMarkdown(lines[i].trim().replace(/^\d+\.\s+/, ""))}</li>`
          );
          i += 1;
        }
        out.push(`<ol>${items.join("")}</ol>`);
        continue;
      }

      // Paragraph
      const paraLines = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^(#{1,4}\s+|[-*]\s+|\d+\.\s+|@@CODEBLOCK_\d+@@|(-{3,}|\*{3,})$)/.test(
          lines[i].trim()
        ) &&
        !(
          lines[i].trim().includes("|") &&
          i + 1 < lines.length &&
          isTableSep(lines[i + 1])
        )
      ) {
        paraLines.push(formatInlineMarkdown(lines[i].trim()));
        i += 1;
      }
      out.push(`<p>${paraLines.join("<br>")}</p>`);
    }

    return out.join("");
  }

  async function apiFetch(url, options = {}) {
    const response = await fetch(url, options);
    let data = null;
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      data = await response.json();
    } else {
      data = await response.text();
    }
    if (!response.ok) {
      const detail = (data && data.detail) ? data.detail : `請求失敗 (${response.status})`;
      throw new Error(detail);
    }
    return data;
  }

  // 切換左側視圖
  function switchView(viewName, featureLabel = "") {
    state.currentView = viewName;
    navItems.forEach((btn) => {
      const isMatch = btn.dataset.view === viewName && viewName !== "coming-soon";
      btn.classList.toggle("active", isMatch);
    });
    views.forEach((v) => v.classList.remove("active"));

    if (viewName === "coming-soon") {
      document.getElementById("view-coming-soon").classList.add("active");
      viewTitleEl.textContent = featureLabel || "功能尚未開放";
      document.getElementById("coming-soon-title").textContent = `${featureLabel} — 尚未開放`;
    } else {
      document.getElementById(`view-${viewName}`).classList.add("active");
      const titles = {
        chat: "AI 交易助理",
        trades: "交易紀錄",
        journals: "交易日誌",
        settings: "系統設定",
      };
      viewTitleEl.textContent = titles[viewName] || "TradeLab";
      if (viewName === "trades") loadTrades();
      if (viewName === "journals") loadJournals();
      if (viewName === "settings") refreshSystemStatus();
    }
  }

  navItems.forEach((btn) => {
    btn.addEventListener("click", () => {
      switchView(btn.dataset.view, btn.dataset.feature || "");
    });
  });

  toggleTraceBtn.addEventListener("click", () => {
    const collapsed = workspaceEl.classList.toggle("trace-collapsed");
    toggleTraceBtn.textContent = collapsed ? "展開 Trace" : "收合 Trace";
  });

  // 系統狀態
  async function refreshSystemStatus() {
    try {
      const status = await apiFetch("/api/system/status");
      if (status.ollama_connected && status.model_available) {
        modelStatusPill.className = "pill pill-ok";
        modelStatusPill.textContent = `${status.model} 已連線`;
      } else {
        modelStatusPill.className = "pill pill-err";
        modelStatusPill.textContent = `${status.model} 離線 / 未就緒`;
      }

      if (systemStatusGrid) {
        const items = [
          { label: "系統版本", value: status.version },
          { label: "LLM 模型", value: status.model },
          { label: "Ollama 位址", value: status.ollama_url },
          {
            label: "Ollama 連線狀態",
            value: status.ollama_connected
              ? (status.model_available ? "正常連線且模型可用" : "已連線但缺少模型")
              : "未連線",
          },
          { label: "資料庫狀態", value: status.db_connected ? "正常" : "異常" },
          { label: "資料庫路徑", value: status.db_path },
          { label: "交易紀錄總數", value: `${status.trade_count} 筆` },
          { label: "對話 Session 數", value: `${status.session_count} 個` },
        ];
        systemStatusGrid.innerHTML = items
          .map(
            (i) =>
              `<div class="status-box"><div class="label">${escapeHtml(i.label)}</div><div class="value">${escapeHtml(i.value)}</div></div>`
          )
          .join("");
      }

      if (status.error) {
        systemErrorBox.textContent = status.error;
        systemErrorBox.classList.remove("hidden");
      } else {
        systemErrorBox.classList.add("hidden");
      }
    } catch (err) {
      modelStatusPill.className = "pill pill-err";
      modelStatusPill.textContent = "系統檢查失敗";
      if (systemErrorBox) {
        systemErrorBox.textContent = err.message;
        systemErrorBox.classList.remove("hidden");
      }
    }
  }

  refreshStatusBtn.addEventListener("click", refreshSystemStatus);

  // Session 管理
  async function loadSessions(preferSessionId = null) {
    state.sessions = await apiFetch("/api/sessions");
    if (state.sessions.length === 0) {
      const created = await apiFetch("/api/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: "新對話" }),
      });
      state.sessions = [created];
    }

    const targetId =
      preferSessionId && state.sessions.some((s) => s.id === preferSessionId)
        ? preferSessionId
        : (state.activeSessionId && state.sessions.some((s) => s.id === state.activeSessionId)
            ? state.activeSessionId
            : state.sessions[0].id);

    renderSessions();
    await selectSession(targetId);
  }

  function renderSessions() {
    sessionListEl.innerHTML = "";
    state.sessions.forEach((s) => {
      const row = document.createElement("div");
      row.className = `session-item ${s.id === state.activeSessionId ? "active" : ""}`;

      const titleSpan = document.createElement("span");
      titleSpan.className = "session-title";
      titleSpan.textContent = s.title;
      titleSpan.title = s.title;

      const actionsDiv = document.createElement("div");
      actionsDiv.className = "session-actions";

      const renameBtn = document.createElement("button");
      renameBtn.className = "icon-btn";
      renameBtn.type = "button";
      renameBtn.title = "重新命名";
      renameBtn.textContent = "改名";
      renameBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openRenameModal(s.id, s.title);
      });

      const delBtn = document.createElement("button");
      delBtn.className = "icon-btn danger";
      delBtn.type = "button";
      delBtn.title = "刪除對話";
      delBtn.textContent = "刪除";
      delBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openDeleteModal(s.id, s.title);
      });

      actionsDiv.appendChild(renameBtn);
      actionsDiv.appendChild(delBtn);
      row.appendChild(titleSpan);
      row.appendChild(actionsDiv);
      row.addEventListener("click", () => {
        switchView("chat");
        selectSession(s.id);
      });
      sessionListEl.appendChild(row);
    });
  }

  async function selectSession(sessionId) {
    state.activeSessionId = sessionId;
    renderSessions();
    const active = state.sessions.find((s) => s.id === sessionId);
    activeSessionBadge.textContent = active ? active.title : "對話";

    const data = await apiFetch(`/api/sessions/${sessionId}/messages`);
    renderMessages(data.messages || []);
    renderPendingDrafts(data.pending_drafts || []);
  }

  function downloadTextFile(filename, content) {
    const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  function renderMessages(messages) {
    chatMessagesEl.innerHTML = "";
    const visible = messages.filter((m) => m.role === "user" || m.role === "assistant");
    let latestTrace = null;
    let latestTraceMeta = "尚無執行紀錄";

    if (visible.length === 0) {
      chatMessagesEl.innerHTML =
        '<div class="empty-hint">開始提問吧！例如：「我的所有交易紀錄總淨損益是多少？」或「MNQ的交易績效如何？」</div>';
      renderTrace(null, latestTraceMeta);
      return;
    }

    let lastUserText = "";
    visible.forEach((m) => {
      if (m.role === "user") {
        lastUserText = m.content || "";
      }
      if (m.role === "assistant" && !m.content && m.tool_calls && m.tool_calls.length > 0) {
        return; // 中間工具呼叫步驟已記錄於 Trace，不重複顯示空泡泡
      }
      const row = document.createElement("div");
      row.className = `msg-row ${m.role}`;

      const meta = document.createElement("div");
      meta.className = "msg-meta";
      meta.textContent = m.role === "user" ? "使用者" : "TradeLab Agent";

      const bubble = document.createElement("div");
      bubble.className = "msg-bubble";
      if (m.role === "user") {
        bubble.textContent = m.content;
      } else {
        bubble.innerHTML = renderSafeMarkdown(m.content);
        if (m.trace && m.trace.length > 0) {
          bubble.classList.add("selectable");
          bubble.title = "點選查看此回覆的 Agent Trace";
          bubble.addEventListener("click", () => {
            document.querySelectorAll(".selected-trace").forEach((el) => el.classList.remove("selected-trace"));
            bubble.classList.add("selected-trace");
            renderTrace(m.trace, `${m.trace.length} 步`);
          });
          latestTrace = m.trace;
          latestTraceMeta = `${m.trace.length} 步`;
        }
      }

      row.appendChild(meta);
      row.appendChild(bubble);

      if (m.role === "assistant" && m.content) {
        const actionsBar = document.createElement("div");
        actionsBar.className = "msg-actions-bar";

        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "msg-act-btn";
        copyBtn.textContent = "複製";
        copyBtn.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(m.content);
            copyBtn.textContent = "已複製";
            setTimeout(() => { copyBtn.textContent = "複製"; }, 1200);
          } catch (_) {
            copyBtn.textContent = "複製失敗";
          }
        });

        const upBtn = document.createElement("button");
        upBtn.type = "button";
        upBtn.className = `msg-act-btn ${m.rating === "up" ? "active-up" : ""}`;
        upBtn.textContent = "讚";

        const downBtn = document.createElement("button");
        downBtn.type = "button";
        downBtn.className = `msg-act-btn ${m.rating === "down" ? "active-down" : ""}`;
        downBtn.textContent = "倒讚";

        const handleRate = async (targetRating) => {
          if (!m.id || !state.activeSessionId) return;
          const nextRating = m.rating === targetRating ? "none" : targetRating;
          const res = await apiFetch(
            `/api/sessions/${state.activeSessionId}/messages/${m.id}/feedback`,
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ rating: nextRating }),
            }
          );
          m.rating = res.rating;
          upBtn.classList.toggle("active-up", m.rating === "up");
          downBtn.classList.toggle("active-down", m.rating === "down");
        };
        upBtn.addEventListener("click", () => handleRate("up"));
        downBtn.addEventListener("click", () => handleRate("down"));

        const regenBtn = document.createElement("button");
        regenBtn.type = "button";
        regenBtn.className = "msg-act-btn";
        regenBtn.textContent = "重新生成";
        const promptForRegen = lastUserText;
        regenBtn.addEventListener("click", () => {
          if (promptForRegen && !state.isSending) {
            sendChatMessage(promptForRegen, { regenerate: true });
          }
        });

        const moreBtn = document.createElement("button");
        moreBtn.type = "button";
        moreBtn.className = "msg-act-btn";
        moreBtn.textContent = "更多 ▾";

        const moreMenu = document.createElement("div");
        moreMenu.className = "msg-more-menu hidden";

        const exportMdBtn = document.createElement("button");
        exportMdBtn.type = "button";
        exportMdBtn.textContent = "匯出 Markdown";
        exportMdBtn.addEventListener("click", () => {
          moreMenu.classList.add("hidden");
          downloadTextFile(`tradelab-reply-${m.id || "msg"}.md`, m.content);
        });

        const exportTxtBtn = document.createElement("button");
        exportTxtBtn.type = "button";
        exportTxtBtn.textContent = "匯出純文字";
        exportTxtBtn.addEventListener("click", () => {
          moreMenu.classList.add("hidden");
          downloadTextFile(`tradelab-reply-${m.id || "msg"}.txt`, m.content);
        });

        moreMenu.appendChild(exportMdBtn);
        moreMenu.appendChild(exportTxtBtn);

        if ("speechSynthesis" in window) {
          const speakBtn = document.createElement("button");
          speakBtn.type = "button";
          speakBtn.textContent = "朗讀回答";
          speakBtn.addEventListener("click", () => {
            moreMenu.classList.add("hidden");
            if (window.speechSynthesis.speaking) {
              window.speechSynthesis.cancel();
              speakBtn.textContent = "朗讀回答";
              return;
            }
            const utter = new SpeechSynthesisUtterance(m.content);
            utter.lang = "zh-TW";
            utter.onend = () => { speakBtn.textContent = "朗讀回答"; };
            utter.onerror = () => { speakBtn.textContent = "朗讀回答"; };
            speakBtn.textContent = "停止朗讀";
            window.speechSynthesis.speak(utter);
          });
          moreMenu.appendChild(speakBtn);
        }

        moreBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          document.querySelectorAll(".msg-more-menu").forEach((el) => {
            if (el !== moreMenu) el.classList.add("hidden");
          });
          moreMenu.classList.toggle("hidden");
        });

        actionsBar.appendChild(copyBtn);
        actionsBar.appendChild(upBtn);
        actionsBar.appendChild(downBtn);
        actionsBar.appendChild(regenBtn);
        actionsBar.appendChild(moreBtn);
        actionsBar.appendChild(moreMenu);
        row.appendChild(actionsBar);
      }

      chatMessagesEl.appendChild(row);
    });

    renderTrace(latestTrace, latestTraceMeta);
    chatMessagesEl.scrollTop = chatMessagesEl.scrollHeight;
  }

  document.addEventListener("click", () => {
    document.querySelectorAll(".msg-more-menu").forEach((el) => el.classList.add("hidden"));
  });

  function renderTrace(steps, metaText = "尚無執行紀錄") {
    traceMetaEl.textContent = metaText;
    traceContentEl.innerHTML = "";

    if (!steps || steps.length === 0) {
      traceContentEl.innerHTML =
        '<div class="empty-hint">傳送問題或點選任意 Agent 回覆，即可檢視對應的工具呼叫與執行追蹤。</div>';
      return;
    }

    steps.forEach((step) => {
      const card = document.createElement("div");
      card.className = "trace-step";

      const title = document.createElement("div");
      title.className = "trace-step-title";
      title.textContent = `Agent Step ${step.step}`;
      card.appendChild(title);

      if (step.tool_calls && step.tool_calls.length > 0) {
        step.tool_calls.forEach((tc) => {
          const block = document.createElement("div");
          block.className = "trace-block";
          block.innerHTML = `
            <div class="trace-block-label">Tool Call</div>
            <pre class="trace-json">${escapeHtml(tc.name)}</pre>
            <div class="trace-block-label">Arguments</div>
            <pre class="trace-json">${escapeHtml(JSON.stringify(tc.arguments, null, 2))}</pre>
            <div class="trace-block-label">Observation</div>
            <pre class="trace-json">${escapeHtml(JSON.stringify(tc.observation, null, 2))}</pre>
          `;
          if (tc.error) {
            block.innerHTML += `<div class="trace-block-label">Error</div><pre class="trace-json">${escapeHtml(tc.error)}</pre>`;
          }
          card.appendChild(block);
        });
      } else {
        const finalBlock = document.createElement("div");
        finalBlock.className = "trace-block";
        finalBlock.innerHTML = `
          <div class="trace-block-label">Final Answer</div>
          <pre class="trace-json">${escapeHtml(step.assistant_content || "")}</pre>
        `;
        card.appendChild(finalBlock);
      }

      traceContentEl.appendChild(card);
    });
  }

  newSessionBtn.addEventListener("click", async () => {
    const created = await apiFetch("/api/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: "新對話" }),
    });
    switchView("chat");
    await loadSessions(created.id);
  });

  // Modal 控制
  function openDeleteModal(sessionId, title) {
    state.pendingDeleteSessionId = sessionId;
    modalTitleEl.textContent = "確認刪除對話";
    modalMessageEl.textContent = `確定要刪除對話「${title}」嗎？此操作將一併移除該對話的所有歷史訊息且無法復原。`;
    confirmModal.classList.remove("hidden");
  }

  modalCancelBtn.addEventListener("click", () => {
    state.pendingDeleteSessionId = null;
    confirmModal.classList.add("hidden");
  });

  modalConfirmBtn.addEventListener("click", async () => {
    if (!state.pendingDeleteSessionId) return;
    const target = state.pendingDeleteSessionId;
    confirmModal.classList.add("hidden");
    state.pendingDeleteSessionId = null;
    await apiFetch(`/api/sessions/${target}`, { method: "DELETE" });
    if (state.activeSessionId === target) {
      state.activeSessionId = null;
    }
    await loadSessions();
  });

  function openRenameModal(sessionId, currentTitle) {
    state.pendingRenameSessionId = sessionId;
    renameInput.value = currentTitle;
    renameModal.classList.remove("hidden");
    renameInput.focus();
  }

  renameCancelBtn.addEventListener("click", () => {
    state.pendingRenameSessionId = null;
    renameModal.classList.add("hidden");
  });

  renameConfirmBtn.addEventListener("click", async () => {
    const title = renameInput.value.trim();
    if (!title || !state.pendingRenameSessionId) return;
    const sid = state.pendingRenameSessionId;
    renameModal.classList.add("hidden");
    state.pendingRenameSessionId = null;
    await apiFetch(`/api/sessions/${sid}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    });
    await loadSessions(sid);
  });

  // 送出聊天訊息（即時顯示使用者訊息、思考動畫、真實 SSE 後端狀態與 Session 隔離）
  async function sendChatMessage(overrideText = null, options = {}) {
    if (state.isSending || !state.activeSessionId) return;
    const text = (overrideText !== null ? overrideText : chatInputEl.value).trim();
    if (!text) return;

    const requestSessionId = state.activeSessionId;
    const isRegenerate = Boolean(options.regenerate);

    state.isSending = true;
    state.lastFailedMessage = null;
    chatErrorBanner.classList.add("hidden");
    sendBtn.disabled = true;
    chatInputEl.disabled = true;
    chatStatusHint.textContent = "正在處理問題...";
    if (overrideText === null) chatInputEl.value = "";

    // 1. 立即清除空提示並顯示使用者訊息
    const emptyHint = chatMessagesEl.querySelector(".empty-hint");
    if (emptyHint) emptyHint.remove();

    const userRow = document.createElement("div");
    userRow.className = "msg-row user";
    userRow.innerHTML = '<div class="msg-meta">使用者</div>';
    const userBubble = document.createElement("div");
    userBubble.className = "msg-bubble";
    userBubble.textContent = text;
    userRow.appendChild(userBubble);
    chatMessagesEl.appendChild(userRow);

    // 2. 立即顯示 AI 思考中動畫與真實狀態列
    const thinkingRow = document.createElement("div");
    thinkingRow.className = "msg-row assistant";
    thinkingRow.innerHTML = '<div class="msg-meta">TradeLab Agent</div>';
    const thinkingBubble = document.createElement("div");
    thinkingBubble.className = "msg-bubble";
    thinkingBubble.innerHTML = `
      <div class="thinking-row">
        <div class="typing-dots"><span></span><span></span><span></span></div>
        <span class="thinking-status-text">正在處理問題...</span>
      </div>
    `;
    thinkingRow.appendChild(thinkingBubble);
    chatMessagesEl.appendChild(thinkingRow);
    chatMessagesEl.scrollTop = chatMessagesEl.scrollHeight;

    const updateStatusText = (msg) => {
      if (state.activeSessionId !== requestSessionId) return;
      const el = thinkingBubble.querySelector(".thinking-status-text");
      if (el) el.textContent = msg;
      chatStatusHint.textContent = msg;
    };

    try {
      const response = await fetch(`/api/sessions/${requestSessionId}/chat/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text, regenerate: isRegenerate }),
      });

      if (!response.ok) {
        let errDetail = `請求失敗 (${response.status})`;
        try {
          const errJson = await response.json();
          if (errJson && errJson.detail) errDetail = errJson.detail;
        } catch (_) {}
        throw new Error(errDetail);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";
      let finalResult = null;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const events = buffer.split("\n\n");
        buffer = events.pop() || "";

        for (const rawEvt of events) {
          if (!rawEvt.trim()) continue;
          let evtName = "message";
          let dataLine = "";
          for (const ln of rawEvt.split("\n")) {
            if (ln.startsWith("event:")) evtName = ln.slice(6).trim();
            if (ln.startsWith("data:")) dataLine += ln.slice(5).trim();
          }
          if (!dataLine) continue;
          const payload = JSON.parse(dataLine);
          if (evtName === "status" && payload.message) {
            updateStatusText(payload.message);
          } else if (evtName === "error") {
            throw new Error(payload.detail || "處理失敗");
          } else if (evtName === "result") {
            finalResult = payload;
          }
        }
      }

      if (state.activeSessionId === requestSessionId && finalResult) {
        await loadSessions(requestSessionId);
        renderTrace(
          finalResult.steps,
          `${finalResult.llm_calls} 次 LLM / ${finalResult.elapsed_seconds}s`
        );
        chatStatusHint.textContent = `完成（${finalResult.elapsed_seconds}s，LLM 呼叫 ${finalResult.llm_calls} 次）`;
      }
    } catch (err) {
      if (state.activeSessionId === requestSessionId) {
        thinkingRow.remove();
        state.lastFailedMessage = text;
        chatErrorText.textContent = err.message;
        chatErrorBanner.classList.remove("hidden");
        chatStatusHint.textContent = "發生錯誤";
      }
    } finally {
      state.isSending = false;
      sendBtn.disabled = false;
      chatInputEl.disabled = false;
      chatInputEl.focus();
    }
  }

  chatInputEl.addEventListener("compositionstart", () => {
    state.isComposing = true;
  });
  chatInputEl.addEventListener("compositionend", () => {
    state.isComposing = false;
  });
  chatInputEl.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      if (e.isComposing || state.isComposing || e.keyCode === 229) {
        return;
      }
      e.preventDefault();
      sendChatMessage();
    }
  });
  sendBtn.addEventListener("click", () => sendChatMessage());
  chatRetryBtn.addEventListener("click", () => {
    if (state.lastFailedMessage) {
      sendChatMessage(state.lastFailedMessage);
    }
  });

  // 交易紀錄與 CSV 匯入
  previewCsvBtn.addEventListener("click", async () => {
    const file = csvFileInput.files[0];
    importFeedbackEl.classList.add("hidden");
    importPreviewEl.classList.add("hidden");
    confirmImportBtn.classList.add("hidden");

    if (!file) {
      importFeedbackEl.textContent = "請先選擇要預覽的 CSV 檔案。";
      importFeedbackEl.classList.remove("hidden");
      return;
    }

    const formData = new FormData();
    formData.append("file", file);

    try {
      const preview = await apiFetch("/api/trades/preview", {
        method: "POST",
        body: formData,
      });
      importFeedbackEl.innerHTML =
        `驗證通過：共 <strong>${preview.total_rows}</strong> 筆資料，預計新增 <strong>${preview.new_rows}</strong> 筆，重複略過 <strong>${preview.duplicate_rows}</strong> 筆。` +
        (preview.truncated ? "（僅預覽前 50 筆）" : "");
      importFeedbackEl.classList.remove("hidden");

      const rowsHtml = preview.preview_rows
        .map(
          (r) => `
            <tr>
              <td>${r.is_duplicate ? '<span class="pill pill-warn">重複</span>' : '<span class="pill pill-ok">新增</span>'}</td>
              <td>${escapeHtml(r.symbol)}</td>
              <td>${escapeHtml(r.side)}</td>
              <td>${escapeHtml(r.entry_time)}</td>
              <td>${escapeHtml(r.exit_time)}</td>
              <td>${escapeHtml(r.quantity)}</td>
              <td>${escapeHtml(r.entry_price)}</td>
              <td>${escapeHtml(r.exit_price)}</td>
              <td class="${r.net_pnl >= 0 ? "pnl-pos" : "pnl-neg"}">${escapeHtml(r.net_pnl)}</td>
            </tr>
          `
        )
        .join("");

      importPreviewEl.innerHTML = `
        <table>
          <thead>
            <tr>
              <th>狀態</th><th>商品</th><th>方向</th><th>進場時間</th><th>出場時間</th>
              <th>數量</th><th>進場價</th><th>出場價</th><th>淨損益</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      `;
      importPreviewEl.classList.remove("hidden");
      confirmImportBtn.classList.remove("hidden");
    } catch (err) {
      importFeedbackEl.textContent = `預覽失敗：${err.message}`;
      importFeedbackEl.classList.remove("hidden");
    }
  });

  confirmImportBtn.addEventListener("click", async () => {
    const file = csvFileInput.files[0];
    if (!file) return;
    const formData = new FormData();
    formData.append("file", file);

    try {
      const res = await apiFetch("/api/trades/import", {
        method: "POST",
        body: formData,
      });
      importFeedbackEl.innerHTML =
        `匯入完成：共檢查 ${res.total_rows} 筆，實際新增 <strong>${res.inserted}</strong> 筆，略過重複 <strong>${res.skipped_duplicates}</strong> 筆。`;
      importFeedbackEl.classList.remove("hidden");
      confirmImportBtn.classList.add("hidden");
      importPreviewEl.classList.add("hidden");
      state.tradesPage = 1;
      await loadTrades();
      await refreshSystemStatus();
    } catch (err) {
      importFeedbackEl.textContent = `匯入失敗：${err.message}`;
      importFeedbackEl.classList.remove("hidden");
    }
  });

  async function loadTrades() {
    const params = new URLSearchParams({
      page: String(state.tradesPage),
      page_size: String(state.tradesPageSize),
      sort_by: sortByEl.value,
      sort_dir: sortDirEl.value,
    });
    if (filterSymbolEl.value) params.set("symbol", filterSymbolEl.value);
    if (filterSideEl.value) params.set("side", filterSideEl.value);
    if (filterDateFromEl.value) params.set("date_from", filterDateFromEl.value);
    if (filterDateToEl.value) params.set("date_to", filterDateToEl.value);

    const data = await apiFetch(`/api/trades?${params.toString()}`);

    // 載入客觀績效摘要
    const perfParams = new URLSearchParams();
    if (filterSymbolEl.value) perfParams.set("symbol", filterSymbolEl.value);
    if (filterSideEl.value) perfParams.set("side", filterSideEl.value);
    if (filterDateFromEl.value) perfParams.set("date_from", filterDateFromEl.value);
    if (filterDateToEl.value) perfParams.set("date_to", filterDateToEl.value);
    try {
      const perf = await apiFetch(`/api/analytics/performance?${perfParams.toString()}`);
      renderTradesPerfSummary(perf.overall);
    } catch (_) {
      document.getElementById("trades-perf-summary").innerHTML = "";
    }

    // 更新商品篩選選項
    const currentSymbol = filterSymbolEl.value;
    filterSymbolEl.innerHTML = '<option value="">全部商品</option>';
    (data.available_symbols || []).forEach((sym) => {
      const opt = document.createElement("option");
      opt.value = sym;
      opt.textContent = sym;
      if (sym === currentSymbol) opt.selected = true;
      filterSymbolEl.appendChild(opt);
    });

    tradesTotalBadge.textContent = `${data.total} 筆`;
    pageInfoEl.textContent = `第 ${data.page} / ${data.total_pages} 頁`;
    prevPageBtn.disabled = data.page <= 1;
    nextPageBtn.disabled = data.page >= data.total_pages;

    if (!data.items || data.items.length === 0) {
      tradesTableEl.innerHTML =
        '<div class="empty-hint">目前沒有符合條件的交易紀錄，請先上傳匯入 CSV 或調整篩選條件。</div>';
      return;
    }

    const bodyRows = data.items
      .map(
        (t) => `
        <tr>
          <td>${escapeHtml(t.symbol)}</td>
          <td>${escapeHtml(t.side)}</td>
          <td>${escapeHtml(t.entry_time)}</td>
          <td>${escapeHtml(t.exit_time)}</td>
          <td>${escapeHtml(t.quantity)}</td>
          <td>${escapeHtml(t.entry_price)}</td>
          <td>${escapeHtml(t.exit_price)}</td>
          <td class="${t.net_pnl >= 0 ? "pnl-pos" : "pnl-neg"}">${escapeHtml(t.net_pnl)}</td>
          <td>${escapeHtml(t.notes || "")}</td>
        </tr>
      `
      )
      .join("");

    tradesTableEl.innerHTML = `
      <table>
        <thead>
          <tr>
            <th>商品</th><th>方向</th><th>進場時間</th><th>出場時間</th>
            <th>數量</th><th>進場價</th><th>出場價</th><th>淨損益</th><th>備註</th>
          </tr>
        </thead>
        <tbody>${bodyRows}</tbody>
      </table>
    `;
  }

  applyFiltersBtn.addEventListener("click", () => {
    state.tradesPage = 1;
    loadTrades();
  });
  resetFiltersBtn.addEventListener("click", () => {
    filterSymbolEl.value = "";
    filterSideEl.value = "";
    filterDateFromEl.value = "";
    filterDateToEl.value = "";
    sortByEl.value = "exit_time";
    sortDirEl.value = "desc";
    state.tradesPage = 1;
    loadTrades();
  });
  prevPageBtn.addEventListener("click", () => {
    if (state.tradesPage > 1) {
      state.tradesPage -= 1;
      loadTrades();
    }
  });
  nextPageBtn.addEventListener("click", () => {
    state.tradesPage += 1;
    loadTrades();
  });

  // ---- M3：日誌草稿確認卡片、績效摘要與交易日誌管理 ----
  function renderPendingDrafts(drafts) {
    pendingDraftsEl.innerHTML = "";
    if (!drafts || drafts.length === 0) {
      pendingDraftsEl.classList.add("hidden");
      return;
    }
    pendingDraftsEl.classList.remove("hidden");

    drafts.forEach((item) => {
      const d = item.draft || {};
      const card = document.createElement("div");
      card.className = "draft-card";

      const candidates = item.candidate_trades || [];
      const selectedIds = new Set(d.trade_ids || []);
      const candidateHtml =
        candidates.length > 0
          ? candidates
              .map(
                (t) => `
              <label class="candidate-item">
                <input type="checkbox" class="draft-trade-cb" value="${t.id}" ${selectedIds.has(t.id) ? "checked" : ""} />
                <span>#${t.id} ${escapeHtml(t.symbol)} ${escapeHtml(t.side)} (${escapeHtml(t.exit_time)}) 淨損益: ${escapeHtml(t.net_pnl)}</span>
              </label>
            `
              )
              .join("")
          : '<div class="status-hint">查無相符候選交易，可直接儲存為未關聯日誌，或之後於「交易日誌」頁面補關聯。</div>';

      card.innerHTML = `
        <div class="draft-header">
          <strong>待確認交易日誌草稿</strong>
          <span class="pill pill-warn">尚未寫入資料庫</span>
        </div>
        <div class="draft-grid">
          <label>標題 <input type="text" class="df-title" value="${escapeHtml(d.title || "")}" /></label>
          <label>類型
            <select class="df-type">
              <option value="single_trade" ${d.journal_type === "single_trade" ? "selected" : ""}>單筆交易</option>
              <option value="daily" ${d.journal_type === "daily" ? "selected" : ""}>每日日誌</option>
              <option value="reflection" ${d.journal_type === "reflection" ? "selected" : ""}>自由反思</option>
            </select>
          </label>
          <label>日期 <input type="date" class="df-date" value="${escapeHtml(d.journal_date || "")}" /></label>
          <label>商品 <input type="text" class="df-symbol" value="${escapeHtml(d.symbol || "")}" /></label>
          <label>策略 <input type="text" class="df-strategy" value="${escapeHtml(d.strategy_name || "")}" /></label>
          <label>情緒 <input type="text" class="df-emotion" value="${escapeHtml(d.emotion_state || "")}" /></label>
          <label>遵守規則
            <select class="df-rules">
              <option value="unknown" ${d.followed_rules === "unknown" ? "selected" : ""}>未知</option>
              <option value="yes" ${d.followed_rules === "yes" ? "selected" : ""}>有遵守</option>
              <option value="no" ${d.followed_rules === "no" ? "selected" : ""}>未遵守</option>
            </select>
          </label>
          <label>錯誤 (逗號分隔) <input type="text" class="df-mistakes" value="${escapeHtml((d.mistakes || []).join(", "))}" /></label>
          <label>標籤 (逗號分隔) <input type="text" class="df-tags" value="${escapeHtml((d.tags || []).join(", "))}" /></label>
        </div>
        <label class="full-label">原始敘述（完整保留）
          <textarea class="df-raw-text draft-raw-box" rows="2">${escapeHtml(d.raw_text || "")}</textarea>
        </label>
        <details class="draft-advanced">
          <summary>展開進階欄位（AI 摘要、進出場理由、反思）</summary>
          <div class="draft-grid" style="margin-top: 8px;">
            <label>AI 整理摘要 <input type="text" class="df-summary" value="${escapeHtml(d.summary || "")}" /></label>
            <label>進場理由 <input type="text" class="df-entry-reason" value="${escapeHtml(d.entry_reason || "")}" /></label>
            <label>出場理由 <input type="text" class="df-exit-reason" value="${escapeHtml(d.exit_reason || "")}" /></label>
          </div>
          <label class="full-label">反思與改善方向
            <textarea class="df-reflection draft-raw-box" rows="2">${escapeHtml(d.reflection || "")}</textarea>
          </label>
        </details>
        <div class="candidates-box">
          <div class="trace-block-label">候選關聯交易（可複選或留空）：</div>
          ${candidateHtml}
        </div>
        <div class="draft-actions">
          <button type="button" class="btn btn-ghost btn-sm df-cancel-btn">取消草稿</button>
          <button type="button" class="btn btn-primary btn-sm df-confirm-btn">確認儲存日誌</button>
        </div>
      `;

      const confirmBtn = card.querySelector(".df-confirm-btn");
      const cancelBtn = card.querySelector(".df-cancel-btn");

      confirmBtn.addEventListener("click", async () => {
        confirmBtn.disabled = true;
        cancelBtn.disabled = true;
        const checkedTradeIds = Array.from(
          card.querySelectorAll(".draft-trade-cb:checked")
        ).map((el) => Number(el.value));

        const splitList = (val) =>
          val
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean);

        const overrides = {
          title: card.querySelector(".df-title").value.trim(),
          journal_type: card.querySelector(".df-type").value,
          journal_date: card.querySelector(".df-date").value,
          symbol: card.querySelector(".df-symbol").value.trim() || null,
          strategy_name: card.querySelector(".df-strategy").value.trim() || null,
          emotion_state: card.querySelector(".df-emotion").value.trim() || null,
          followed_rules: card.querySelector(".df-rules").value,
          mistakes: splitList(card.querySelector(".df-mistakes").value),
          tags: splitList(card.querySelector(".df-tags").value),
          raw_text: card.querySelector(".df-raw-text").value.trim(),
          summary: card.querySelector(".df-summary").value.trim(),
          entry_reason: card.querySelector(".df-entry-reason").value.trim() || null,
          exit_reason: card.querySelector(".df-exit-reason").value.trim() || null,
          reflection: card.querySelector(".df-reflection").value.trim() || null,
          trade_ids: checkedTradeIds,
        };

        try {
          const res = await apiFetch(
            `/api/sessions/${state.activeSessionId}/drafts/${item.draft_id}/confirm`,
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(overrides),
            }
          );
          chatStatusHint.textContent = `已正式儲存交易日誌 #${res.journal.id}`;
          await selectSession(state.activeSessionId);
        } catch (err) {
          chatErrorText.textContent = `確認儲存失敗：${err.message}`;
          chatErrorBanner.classList.remove("hidden");
          confirmBtn.disabled = false;
          cancelBtn.disabled = false;
        }
      });

      cancelBtn.addEventListener("click", async () => {
        confirmBtn.disabled = true;
        cancelBtn.disabled = true;
        try {
          await apiFetch(
            `/api/sessions/${state.activeSessionId}/drafts/${item.draft_id}/cancel`,
            { method: "POST" }
          );
          await selectSession(state.activeSessionId);
        } catch (err) {
          chatErrorText.textContent = `取消草稿失敗：${err.message}`;
          chatErrorBanner.classList.remove("hidden");
          confirmBtn.disabled = false;
          cancelBtn.disabled = false;
        }
      });

      pendingDraftsEl.appendChild(card);
    });
  }

  function renderTradesPerfSummary(overall) {
    const container = document.getElementById("trades-perf-summary");
    if (!container) return;
    if (!overall || !overall.has_data) {
      container.innerHTML = "";
      return;
    }
    const items = [
      { label: "勝率", value: overall.win_rate !== null ? `${overall.win_rate}%` : "-" },
      { label: "總淨損益 (原始數值)", value: overall.total_net_pnl },
      { label: "平均獲利", value: overall.avg_win !== null ? overall.avg_win : "-" },
      { label: "平均虧損", value: overall.avg_loss !== null ? overall.avg_loss : "-" },
      { label: "期望值 (Expectancy)", value: overall.expectancy !== null ? overall.expectancy : "-" },
      { label: "Profit Factor", value: overall.profit_factor !== null ? overall.profit_factor : "未定義" },
      { label: "最大回撤", value: overall.max_drawdown },
      { label: "最大連勝 / 連敗", value: `${overall.max_consecutive_wins} / ${overall.max_consecutive_losses}` },
    ];
    container.innerHTML = items
      .map(
        (i) =>
          `<div class="perf-box"><div class="label">${escapeHtml(i.label)}</div><div class="value">${escapeHtml(i.value)}</div></div>`
      )
      .join("");
  }

  // 交易日誌頁面 CRUD
  const journalsListEl = document.getElementById("journals-list-container");
  const journalsTotalBadge = document.getElementById("journals-total-badge");
  const jFilterSymbol = document.getElementById("j-filter-symbol");
  const jFilterType = document.getElementById("j-filter-type");
  const jFilterRules = document.getElementById("j-filter-rules");
  const jFilterStrategy = document.getElementById("j-filter-strategy");
  const jFilterTag = document.getElementById("j-filter-tag");
  const jFilterDateFrom = document.getElementById("j-filter-date-from");
  const jFilterDateTo = document.getElementById("j-filter-date-to");
  const jApplyFiltersBtn = document.getElementById("j-apply-filters-btn");
  const jResetFiltersBtn = document.getElementById("j-reset-filters-btn");
  const newJournalBtn = document.getElementById("new-journal-btn");

  const journalModal = document.getElementById("journal-modal");
  const journalModalTitle = document.getElementById("journal-modal-title");
  const jmCancelBtn = document.getElementById("jm-cancel-btn");
  const jmSaveBtn = document.getElementById("jm-save-btn");
  const jmErrorEl = document.getElementById("jm-error");
  let editingJournalId = null;

  const TYPE_LABELS = {
    single_trade: "單筆交易",
    daily: "每日日誌",
    reflection: "自由反思",
  };
  const RULE_LABELS = {
    yes: { text: "有遵守規則", cls: "pill-ok" },
    no: { text: "未遵守規則", cls: "pill-err" },
    unknown: { text: "規則遵守未知", cls: "pill-muted" },
  };

  async function loadJournals() {
    const params = new URLSearchParams({ page: "1", page_size: "50" });
    if (jFilterSymbol.value.trim()) params.set("symbol", jFilterSymbol.value.trim());
    if (jFilterType.value) params.set("journal_type", jFilterType.value);
    if (jFilterRules.value) params.set("followed_rules", jFilterRules.value);
    if (jFilterStrategy.value.trim()) params.set("strategy_name", jFilterStrategy.value.trim());
    if (jFilterTag.value.trim()) params.set("tag", jFilterTag.value.trim());
    if (jFilterDateFrom.value) params.set("date_from", jFilterDateFrom.value);
    if (jFilterDateTo.value) params.set("date_to", jFilterDateTo.value);

    const data = await apiFetch(`/api/journals?${params.toString()}`);
    journalsTotalBadge.textContent = `${data.total} 篇`;
    journalsListEl.innerHTML = "";

    if (!data.items || data.items.length === 0) {
      journalsListEl.innerHTML =
        '<div class="empty-hint">目前沒有符合條件的交易日誌，請透過「AI 交易助理」聊天建立或手動新增。</div>';
      return;
    }

    data.items.forEach((j) => {
      const card = document.createElement("div");
      card.className = "journal-card";
      const ruleInfo = RULE_LABELS[j.followed_rules] || RULE_LABELS.unknown;
      const linkedHtml = (j.linked_trades || [])
        .map(
          (t) =>
            `<span class="pill pill-muted">#${t.id} ${escapeHtml(t.symbol)} ${escapeHtml(t.side)} (${escapeHtml(t.net_pnl)})</span>`
        )
        .join("");

      card.innerHTML = `
        <div class="journal-card-head">
          <strong>#${j.id} ${escapeHtml(j.title)}</strong>
          <div class="topbar-right">
            <span class="status-hint">${escapeHtml(j.journal_date)}</span>
            <button type="button" class="btn btn-ghost btn-xs j-edit-btn">編輯</button>
            <button type="button" class="btn btn-ghost btn-xs j-del-btn">刪除</button>
          </div>
        </div>
        <div class="journal-badges">
          <span class="pill pill-muted">${escapeHtml(TYPE_LABELS[j.journal_type] || j.journal_type)}</span>
          <span class="pill ${ruleInfo.cls}">${ruleInfo.text}</span>
          ${j.symbol ? `<span class="pill pill-muted">${escapeHtml(j.symbol)}</span>` : ""}
          ${j.strategy_name ? `<span class="pill pill-muted">策略: ${escapeHtml(j.strategy_name)}</span>` : ""}
          ${j.emotion_state ? `<span class="pill pill-warn">情緒: ${escapeHtml(j.emotion_state)}</span>` : ""}
          ${(j.mistakes || []).map((m) => `<span class="pill pill-err">錯誤: ${escapeHtml(m)}</span>`).join("")}
          ${(j.tags || []).map((t) => `<span class="pill pill-muted">#${escapeHtml(t)}</span>`).join("")}
        </div>
        <div class="journal-raw">${escapeHtml(j.raw_text)}</div>
        ${j.summary ? `<div class="help-text">AI 摘要：${escapeHtml(j.summary)}</div>` : ""}
        ${j.entry_reason ? `<div class="help-text">進場理由：${escapeHtml(j.entry_reason)}</div>` : ""}
        ${j.exit_reason ? `<div class="help-text">出場理由：${escapeHtml(j.exit_reason)}</div>` : ""}
        ${j.reflection ? `<div class="help-text">反思：${escapeHtml(j.reflection)}</div>` : ""}
        ${linkedHtml ? `<div class="journal-badges">關聯交易：${linkedHtml}</div>` : ""}
      `;

      card.querySelector(".j-edit-btn").addEventListener("click", () => openJournalModal(j));
      card.querySelector(".j-del-btn").addEventListener("click", () => {
        if (!window.confirm(`確定要刪除日誌「#${j.id} ${j.title}」嗎？`)) return;
        apiFetch(`/api/journals/${j.id}`, { method: "DELETE" }).then(() => loadJournals());
      });

      journalsListEl.appendChild(card);
    });
  }

  function openJournalModal(existing = null) {
    editingJournalId = existing ? existing.id : null;
    journalModalTitle.textContent = existing ? `編輯交易日誌 #${existing.id}` : "手動新增交易日誌";
    jmErrorEl.classList.add("hidden");
    document.getElementById("jm-type").value = existing ? existing.journal_type : "single_trade";
    document.getElementById("jm-date").value = existing ? existing.journal_date : new Date().toISOString().slice(0, 10);
    document.getElementById("jm-title").value = existing ? existing.title : "";
    document.getElementById("jm-symbol").value = existing ? (existing.symbol || "") : "";
    document.getElementById("jm-strategy").value = existing ? (existing.strategy_name || "") : "";
    document.getElementById("jm-emotion").value = existing ? (existing.emotion_state || "") : "";
    document.getElementById("jm-rules").value = existing ? existing.followed_rules : "unknown";
    document.getElementById("jm-mistakes").value = existing ? (existing.mistakes || []).join(", ") : "";
    document.getElementById("jm-tags").value = existing ? (existing.tags || []).join(", ") : "";
    document.getElementById("jm-trade-ids").value = existing ? (existing.trade_ids || []).join(", ") : "";
    document.getElementById("jm-raw-text").value = existing ? existing.raw_text : "";
    document.getElementById("jm-summary").value = existing ? (existing.summary || "") : "";
    document.getElementById("jm-entry-reason").value = existing ? (existing.entry_reason || "") : "";
    document.getElementById("jm-exit-reason").value = existing ? (existing.exit_reason || "") : "";
    document.getElementById("jm-reflection").value = existing ? (existing.reflection || "") : "";
    journalModal.classList.remove("hidden");
  }

  newJournalBtn.addEventListener("click", () => openJournalModal(null));
  jmCancelBtn.addEventListener("click", () => journalModal.classList.add("hidden"));
  jmSaveBtn.addEventListener("click", async () => {
    jmErrorEl.classList.add("hidden");
    const splitStr = (v) => v.split(",").map((s) => s.trim()).filter(Boolean);
    const tradeIdTokens = splitStr(document.getElementById("jm-trade-ids").value);
    const tradeIds = [];
    for (const tok of tradeIdTokens) {
      const n = Number(tok);
      if (!Number.isInteger(n) || n <= 0) {
        jmErrorEl.textContent = "關聯交易 ID 必須為正整數";
        jmErrorEl.classList.remove("hidden");
        return;
      }
      tradeIds.push(n);
    }

    const body = {
      journal_type: document.getElementById("jm-type").value,
      journal_date: document.getElementById("jm-date").value || null,
      title: document.getElementById("jm-title").value.trim() || null,
      symbol: document.getElementById("jm-symbol").value.trim() || null,
      strategy_name: document.getElementById("jm-strategy").value.trim() || null,
      emotion_state: document.getElementById("jm-emotion").value.trim() || null,
      followed_rules: document.getElementById("jm-rules").value,
      mistakes: splitStr(document.getElementById("jm-mistakes").value),
      tags: splitStr(document.getElementById("jm-tags").value),
      trade_ids: tradeIds,
      raw_text: document.getElementById("jm-raw-text").value.trim(),
      summary: document.getElementById("jm-summary").value.trim(),
      entry_reason: document.getElementById("jm-entry-reason").value.trim() || null,
      exit_reason: document.getElementById("jm-exit-reason").value.trim() || null,
      reflection: document.getElementById("jm-reflection").value.trim() || null,
    };

    try {
      if (editingJournalId) {
        await apiFetch(`/api/journals/${editingJournalId}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
      } else {
        await apiFetch("/api/journals", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
      }
      journalModal.classList.add("hidden");
      await loadJournals();
    } catch (err) {
      jmErrorEl.textContent = err.message;
      jmErrorEl.classList.remove("hidden");
    }
  });

  jApplyFiltersBtn.addEventListener("click", loadJournals);
  jResetFiltersBtn.addEventListener("click", () => {
    jFilterSymbol.value = "";
    jFilterType.value = "";
    jFilterRules.value = "";
    jFilterStrategy.value = "";
    jFilterTag.value = "";
    jFilterDateFrom.value = "";
    jFilterDateTo.value = "";
    loadJournals();
  });

  // 初始化啟動
  (async function init() {
    await refreshSystemStatus();
    await loadSessions();
  })();
})();
