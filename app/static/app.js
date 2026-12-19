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

  // 安全 Markdown 渲染：先做 HTML Escape，再套用有限格式
  function renderSafeMarkdown(rawText) {
    let escaped = escapeHtml(rawText || "");
    const codeBlocks = [];
    escaped = escaped.replace(/```([\s\S]*?)```/g, (_, code) => {
      const idx = codeBlocks.length;
      codeBlocks.push(`<pre><code>${code.trim()}</code></pre>`);
      return `@@CODEBLOCK_${idx}@@`;
    });
    escaped = escaped.replace(/`([^`]+)`/g, "<code>$1</code>");
    escaped = escaped.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    escaped = escaped.replace(/\n/g, "<br>");
    escaped = escaped.replace(/@@CODEBLOCK_(\d+)@@/g, (_, idx) => codeBlocks[Number(idx)]);
    return escaped;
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
        settings: "系統設定",
      };
      viewTitleEl.textContent = titles[viewName] || "TradeLab";
      if (viewName === "trades") loadTrades();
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

    visible.forEach((m) => {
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
      chatMessagesEl.appendChild(row);
    });

    renderTrace(latestTrace, latestTraceMeta);
    chatMessagesEl.scrollTop = chatMessagesEl.scrollHeight;
  }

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

  // 送出聊天訊息（含中文輸入法組字防呆與防重複送出）
  async function sendChatMessage(overrideText = null) {
    if (state.isSending || !state.activeSessionId) return;
    const text = (overrideText !== null ? overrideText : chatInputEl.value).trim();
    if (!text) return;

    state.isSending = true;
    state.lastFailedMessage = null;
    chatErrorBanner.classList.add("hidden");
    sendBtn.disabled = true;
    chatInputEl.disabled = true;
    chatStatusHint.textContent = "Qwen3 8B 推理中...";
    if (overrideText === null) chatInputEl.value = "";

    try {
      const result = await apiFetch(`/api/sessions/${state.activeSessionId}/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
      });
      await loadSessions(state.activeSessionId);
      renderTrace(
        result.steps,
        `${result.llm_calls} 次 LLM / ${result.elapsed_seconds}s`
      );
      chatStatusHint.textContent = `完成（${result.elapsed_seconds}s，LLM 呼叫 ${result.llm_calls} 次）`;
    } catch (err) {
      state.lastFailedMessage = text;
      chatErrorText.textContent = err.message;
      chatErrorBanner.classList.remove("hidden");
      chatStatusHint.textContent = "發生錯誤";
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

  // 初始化啟動
  (async function init() {
    await refreshSystemStatus();
    await loadSessions();
  })();
})();
