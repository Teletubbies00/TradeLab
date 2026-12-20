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
        dashboard: "總覽 Dashboard",
        chat: "AI 交易助理",
        trades: "交易紀錄",
        journals: "交易日誌",
        strategies: "策略研究",
        backtest: "回測實驗室",
        monitor: "市場監控",
        settings: "系統設定",
      };
      viewTitleEl.textContent = titles[viewName] || "TradeLab";
      if (viewName === "dashboard") loadDashboard();
      if (viewName === "trades") loadTrades();
      if (viewName === "journals") loadJournals();
      if (viewName === "strategies") loadStrategies();
      if (viewName === "backtest") loadBacktestLab();
      if (viewName === "monitor") loadMonitorView();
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
    renderPendingDrafts(
      data.pending_drafts || [],
      data.pending_strategy_drafts || [],
      data.pending_alert_drafts || []
    );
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

  function renderTrace(steps, metaText = "尚無執行紀錄", recoveryEvents = []) {
    traceMetaEl.textContent = metaText;
    traceContentEl.innerHTML = "";

    if ((!steps || steps.length === 0) && (!recoveryEvents || recoveryEvents.length === 0)) {
      traceContentEl.innerHTML =
        '<div class="empty-hint">傳送問題或點選任意 Agent 回覆，即可檢視對應的工具呼叫與執行追蹤。</div>';
      return;
    }

    if (recoveryEvents && recoveryEvents.length > 0) {
      const recCard = document.createElement("div");
      recCard.className = "trace-step";
      recCard.innerHTML = `
        <div class="trace-step-title">Recovery / Guardrail</div>
        <div class="trace-block">
          <pre class="trace-json">${escapeHtml(JSON.stringify(recoveryEvents, null, 2))}</pre>
        </div>
      `;
      traceContentEl.appendChild(recCard);
    }

    steps.forEach((step) => {
      if (step.routing) {
        const routeCard = document.createElement("div");
        routeCard.className = "trace-step";
        const r = step.routing;
        routeCard.innerHTML = `
          <div class="trace-step-title">Intent Router</div>
          <div class="trace-block">
            <div class="trace-block-label">Intents</div>
            <pre class="trace-json">${escapeHtml((r.intents || []).join(", "))}</pre>
            <div class="trace-block-label">Selected Tools (${(r.selected_tools || []).length})</div>
            <pre class="trace-json">${escapeHtml((r.selected_tools || []).join(", ") || "(無工具)")}</pre>
            <div class="trace-block-label">Reason${r.inherited_from_history ? " (繼承前文)" : ""}</div>
            <pre class="trace-json">${escapeHtml(r.reason || "")}</pre>
          </div>
        `;
        traceContentEl.appendChild(routeCard);
      }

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
          `${finalResult.llm_calls} 次 LLM / ${finalResult.elapsed_seconds}s`,
          finalResult.recovery_events || []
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
  function renderPendingDrafts(journalDrafts = [], strategyDrafts = [], alertDrafts = []) {
    pendingDraftsEl.innerHTML = "";
    const hasJournals = journalDrafts && journalDrafts.length > 0;
    const hasStrategies = strategyDrafts && strategyDrafts.length > 0;
    const hasAlerts = alertDrafts && alertDrafts.length > 0;
    if (!hasJournals && !hasStrategies && !hasAlerts) {
      pendingDraftsEl.classList.add("hidden");
      return;
    }
    pendingDraftsEl.classList.remove("hidden");
    const drafts = journalDrafts || [];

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

    (strategyDrafts || []).forEach((item) => {
      const d = item.draft || {};
      const card = document.createElement("div");
      card.className = "draft-card";
      const isUpdate = item.action_type === "update";

      card.innerHTML = `
        <div class="draft-header">
          <strong>${isUpdate ? `待確認策略更新草稿 (#${item.target_note_id})` : "待確認策略研究草稿"}</strong>
          <span class="pill pill-warn">尚未寫入知識庫</span>
        </div>
        <div class="draft-grid">
          <label>標題 <input type="text" class="sf-title" value="${escapeHtml(d.title || "")}" /></label>
          <label>類型
            <select class="sf-type">
              <option value="idea" ${d.note_type === "idea" ? "selected" : ""}>研究想法</option>
              <option value="strategy" ${d.note_type === "strategy" ? "selected" : ""}>策略</option>
              <option value="hypothesis" ${d.note_type === "hypothesis" ? "selected" : ""}>研究假設</option>
              <option value="finding" ${d.note_type === "finding" ? "selected" : ""}>研究發現</option>
            </select>
          </label>
          <label>狀態
            <select class="sf-status">
              <option value="draft" ${d.status === "draft" ? "selected" : ""}>待整理</option>
              <option value="pending_validation" ${d.status === "pending_validation" ? "selected" : ""}>待驗證</option>
              <option value="researching" ${d.status === "researching" ? "selected" : ""}>研究中</option>
              <option value="completed" ${d.status === "completed" ? "selected" : ""}>已完成研究</option>
              <option value="archived" ${d.status === "archived" ? "selected" : ""}>暫停或封存</option>
            </select>
          </label>
          <label>商品 <input type="text" class="sf-symbol" value="${escapeHtml(d.symbol || "")}" /></label>
          <label>策略名稱 <input type="text" class="sf-strategy" value="${escapeHtml(d.strategy_name || "")}" /></label>
          <label>標籤 (逗號分隔) <input type="text" class="sf-tags" value="${escapeHtml((d.tags || []).join(", "))}" /></label>
        </div>
        <label class="full-label">使用者原始敘述（完整保留）
          <textarea class="sf-raw-text draft-raw-box" rows="2">${escapeHtml(d.raw_text || "")}</textarea>
        </label>
        <details class="draft-advanced">
          <summary>展開進階欄位（摘要、假設、規則、研究結果與限制）</summary>
          <div class="draft-grid" style="margin-top: 8px;">
            <label>AI 整理摘要 <input type="text" class="sf-summary" value="${escapeHtml(d.summary || "")}" /></label>
            <label>研究問題 <input type="text" class="sf-question" value="${escapeHtml(d.research_question || "")}" /></label>
            <label>待驗證假設 <input type="text" class="sf-hypothesis" value="${escapeHtml(d.hypothesis || "")}" /></label>
            <label>驗證方式 <input type="text" class="sf-validation" value="${escapeHtml(d.validation_method || "")}" /></label>
            <label>適用條件 <input type="text" class="sf-conditions" value="${escapeHtml(d.market_conditions || "")}" /></label>
            <label>進場規則 <input type="text" class="sf-entry" value="${escapeHtml(d.entry_rules || "")}" /></label>
            <label>出場規則 <input type="text" class="sf-exit" value="${escapeHtml(d.exit_rules || "")}" /></label>
            <label>風險規則 <input type="text" class="sf-risk" value="${escapeHtml(d.risk_rules || "")}" /></label>
            <label>研究結果 <input type="text" class="sf-result" value="${escapeHtml(d.research_result || "")}" /></label>
            <label>證據限制 <input type="text" class="sf-limitations" value="${escapeHtml(d.evidence_limitations || "")}" /></label>
          </div>
        </details>
        <div class="draft-actions">
          <button type="button" class="btn btn-ghost btn-sm sf-cancel-btn">取消草稿</button>
          <button type="button" class="btn btn-primary btn-sm sf-confirm-btn">確認儲存研究</button>
        </div>
      `;

      const confirmBtn = card.querySelector(".sf-confirm-btn");
      const cancelBtn = card.querySelector(".sf-cancel-btn");

      confirmBtn.addEventListener("click", async () => {
        confirmBtn.disabled = true;
        cancelBtn.disabled = true;
        const splitList = (val) => val.split(",").map((s) => s.trim()).filter(Boolean);
        const opt = (sel) => card.querySelector(sel).value.trim() || null;

        const overrides = {
          title: card.querySelector(".sf-title").value.trim(),
          note_type: card.querySelector(".sf-type").value,
          status: card.querySelector(".sf-status").value,
          symbol: opt(".sf-symbol"),
          strategy_name: opt(".sf-strategy"),
          tags: splitList(card.querySelector(".sf-tags").value),
          raw_text: card.querySelector(".sf-raw-text").value.trim(),
          summary: card.querySelector(".sf-summary").value.trim(),
          research_question: opt(".sf-question"),
          hypothesis: opt(".sf-hypothesis"),
          validation_method: opt(".sf-validation"),
          market_conditions: opt(".sf-conditions"),
          entry_rules: opt(".sf-entry"),
          exit_rules: opt(".sf-exit"),
          risk_rules: opt(".sf-risk"),
          research_result: opt(".sf-result"),
          evidence_limitations: opt(".sf-limitations"),
        };

        try {
          const res = await apiFetch(
            `/api/sessions/${state.activeSessionId}/strategy-drafts/${item.draft_id}/confirm`,
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(overrides),
            }
          );
          chatStatusHint.textContent = `已正式儲存策略研究 #${res.note.id}`;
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
            `/api/sessions/${state.activeSessionId}/strategy-drafts/${item.draft_id}/cancel`,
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

    (alertDrafts || []).forEach((item) => {
      const p = item.payload || {};
      const card = document.createElement("div");
      card.className = "draft-card";
      card.innerHTML = `
        <div class="draft-header">
          <strong>待確認市場監控規則草稿</strong>
          <span class="pill pill-warn">尚未寫入監控規則</span>
        </div>
        <div class="draft-grid">
          <label>規則名稱 <input type="text" class="af-name" value="${escapeHtml(p.name || "")}" /></label>
          <label>商品代碼 <input type="text" class="af-symbol" value="${escapeHtml(p.symbol || "")}" /></label>
          <label>週期
            <select class="af-timeframe">
              ${["1m", "5m", "15m", "30m", "1h", "4h", "1d"]
                .map((tf) => `<option value="${tf}" ${p.timeframe === tf ? "selected" : ""}>${tf}</option>`)
                .join("")}
            </select>
          </label>
          <label>FVG 方向
            <select class="af-direction">
              <option value="ALL" ${p.direction === "ALL" ? "selected" : ""}>雙向 (ALL)</option>
              <option value="LONG" ${p.direction === "LONG" ? "selected" : ""}>多頭 (LONG)</option>
              <option value="SHORT" ${p.direction === "SHORT" ? "selected" : ""}>空頭 (SHORT)</option>
            </select>
          </label>
          <label>行情來源
            <select class="af-feed">
              <option value="yahoo_finance" ${p.feed_type === "yahoo_finance" ? "selected" : ""}>Yahoo Finance</option>
              <option value="polling_csv" ${p.feed_type === "polling_csv" ? "selected" : ""}>CSV 輪詢</option>
              <option value="replay" ${p.feed_type === "replay" ? "selected" : ""}>歷史回放</option>
            </select>
          </label>
          <label>通知方式
            <select class="af-channel">
              <option value="telegram" ${p.notify_channel === "telegram" ? "selected" : ""}>Telegram（未設定自動模擬）</option>
              <option value="simulated" ${p.notify_channel === "simulated" ? "selected" : ""}>僅本地模擬</option>
            </select>
          </label>
          <label>最小大小 <input type="number" class="af-min-size" value="${escapeHtml(p.min_size ?? 0)}" min="0" step="0.25" /></label>
          <label>輪詢秒數 <input type="number" class="af-interval" value="${escapeHtml(p.poll_interval_seconds ?? 60)}" min="5" /></label>
          <label>來源識別 <input type="text" class="af-source" value="${escapeHtml(p.source_ref || "")}" /></label>
        </div>
        <label class="full-label">原始需求
          <textarea class="draft-raw-box" rows="2" readonly>${escapeHtml(p.raw_text || "")}</textarea>
        </label>
        <div class="draft-actions">
          <button type="button" class="btn btn-ghost btn-sm af-cancel-btn">取消草稿</button>
          <button type="button" class="btn btn-primary btn-sm af-confirm-btn">確認啟用監控規則</button>
        </div>
      `;

      const confirmBtn = card.querySelector(".af-confirm-btn");
      const cancelBtn = card.querySelector(".af-cancel-btn");

      confirmBtn.addEventListener("click", async () => {
        confirmBtn.disabled = true;
        cancelBtn.disabled = true;
        const overrides = {
          name: card.querySelector(".af-name").value.trim(),
          symbol: card.querySelector(".af-symbol").value.trim(),
          timeframe: card.querySelector(".af-timeframe").value,
          direction: card.querySelector(".af-direction").value,
          feed_type: card.querySelector(".af-feed").value,
          notify_channel: card.querySelector(".af-channel").value,
          min_size: Number(card.querySelector(".af-min-size").value || 0),
          poll_interval_seconds: Number(card.querySelector(".af-interval").value || 60),
          source_ref: card.querySelector(".af-source").value.trim(),
        };
        try {
          const res = await apiFetch(
            `/api/sessions/${state.activeSessionId}/alert-drafts/${item.draft_id}/confirm`,
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(overrides),
            }
          );
          chatStatusHint.textContent = `已正式建立監控規則 #${res.rule.id}`;
          await selectSession(state.activeSessionId);
        } catch (err) {
          chatErrorText.textContent = `確認監控規則失敗：${err.message}`;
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
            `/api/sessions/${state.activeSessionId}/alert-drafts/${item.draft_id}/cancel`,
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

  // ---- M4：Dashboard 本地 SVG 圖表與策略研究知識庫 ----
  const dashSymbolEl = document.getElementById("dash-filter-symbol");
  const dashFromEl = document.getElementById("dash-filter-date-from");
  const dashToEl = document.getElementById("dash-filter-date-to");
  const dashApplyBtn = document.getElementById("dash-apply-btn");
  const dashResetBtn = document.getElementById("dash-reset-btn");
  const dashScopeBadge = document.getElementById("dash-scope-badge");

  function renderLineChartSvg(containerId, points, valueKey, strokeColor, emptyText) {
    const el = document.getElementById(containerId);
    if (!el) return;
    if (!points || points.length === 0) {
      el.innerHTML = `<div class="empty-hint">${escapeHtml(emptyText)}</div>`;
      return;
    }
    const w = 440;
    const h = 175;
    const pad = 28;
    const vals = [0, ...points.map((p) => Number(p[valueKey] || 0))];
    let minV = Math.min(...vals);
    let maxV = Math.max(...vals);
    if (minV === maxV) {
      minV -= 1;
      maxV += 1;
    }
    const xStep = (w - pad * 2) / Math.max(1, vals.length - 1);
    const yScale = (v) => h - pad - ((v - minV) / (maxV - minV)) * (h - pad * 2);
    const coords = vals.map((v, idx) => `${(pad + idx * xStep).toFixed(1)},${yScale(v).toFixed(1)}`);
    const zeroY = yScale(0).toFixed(1);

    el.innerHTML = `
      <svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${escapeHtml(containerId)}">
        <line x1="${pad}" y1="${zeroY}" x2="${w - pad}" y2="${zeroY}" stroke="#30363d" stroke-dasharray="3,3" />
        <polyline fill="none" stroke="${strokeColor}" stroke-width="2.2" points="${coords.join(" ")}" />
        <text x="${pad}" y="14" fill="#8b949e" font-size="11">Max: ${maxV.toFixed(2)}</text>
        <text x="${pad}" y="${h - 6}" fill="#8b949e" font-size="11">Min: ${minV.toFixed(2)} | 最新: ${vals[vals.length - 1].toFixed(2)}</text>
      </svg>
    `;
  }

  function renderBarChartSvg(containerId, groupMap, emptyText) {
    const el = document.getElementById(containerId);
    if (!el) return;
    const entries = Object.entries(groupMap || {});
    if (entries.length === 0) {
      el.innerHTML = `<div class="empty-hint">${escapeHtml(emptyText)}</div>`;
      return;
    }
    const w = 440;
    const h = 175;
    const padX = 28;
    const padY = 26;
    const vals = entries.map(([, m]) => Number(m.total_net_pnl || 0));
    const maxAbs = Math.max(1, ...vals.map((v) => Math.abs(v)));
    const zeroY = h / 2;
    const barSlot = (w - padX * 2) / entries.length;
    const barW = Math.min(40, barSlot * 0.65);

    const bars = entries
      .map(([label, m], idx) => {
        const v = Number(m.total_net_pnl || 0);
        const barH = (Math.abs(v) / maxAbs) * (h / 2 - padY);
        const x = padX + idx * barSlot + (barSlot - barW) / 2;
        const y = v >= 0 ? zeroY - barH : zeroY;
        const color = v >= 0 ? "#22c55e" : "#ef4444";
        const shortLabel = label.length > 7 ? label.slice(0, 5) : label;
        return `
          <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(2, barH).toFixed(1)}" fill="${color}" rx="2" />
          <text x="${(x + barW / 2).toFixed(1)}" y="${h - 6}" fill="#8b949e" font-size="10" text-anchor="middle">${escapeHtml(shortLabel)}</text>
          <text x="${(x + barW / 2).toFixed(1)}" y="${(v >= 0 ? y - 4 : y + barH + 11).toFixed(1)}" fill="#e6edf3" font-size="10" text-anchor="middle">${v}</text>
        `;
      })
      .join("");

    el.innerHTML = `
      <svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${escapeHtml(containerId)}">
        <line x1="${padX}" y1="${zeroY}" x2="${w - padX}" y2="${zeroY}" stroke="#30363d" />
        ${bars}
      </svg>
    `;
  }

  async function loadDashboard() {
    const params = new URLSearchParams();
    if (dashSymbolEl.value) params.set("symbol", dashSymbolEl.value);
    if (dashFromEl.value) params.set("date_from", dashFromEl.value);
    if (dashToEl.value) params.set("date_to", dashToEl.value);

    const data = await apiFetch(`/api/dashboard?${params.toString()}`);

    const curSym = dashSymbolEl.value;
    dashSymbolEl.innerHTML = '<option value="">全部商品</option>';
    (data.available_symbols || []).forEach((sym) => {
      const opt = document.createElement("option");
      opt.value = sym;
      opt.textContent = sym;
      if (sym === curSym) opt.selected = true;
      dashSymbolEl.appendChild(opt);
    });

    const scopeParts = [];
    if (data.filters.symbol) scopeParts.push(`商品: ${data.filters.symbol}`);
    if (data.filters.date_from || data.filters.date_to) {
      scopeParts.push(`日期: ${data.filters.date_from || "起"} ~ ${data.filters.date_to || "止"}`);
    }
    dashScopeBadge.textContent = scopeParts.length ? scopeParts.join(" | ") : "全部資料";

    const ts = data.trade_summary;
    const kpisEl = document.getElementById("dash-kpis");
    const notesEl = document.getElementById("dash-trade-notes");
    if (!ts.has_data) {
      kpisEl.innerHTML = '<div class="empty-hint">目前篩選範圍內無交易紀錄。</div>';
      notesEl.textContent = ts.unit_note || "";
    } else {
      const kpiItems = [
        { label: "總交易筆數", value: ts.total },
        { label: "累積淨損益 (無單位)", value: ts.total_net_pnl },
        { label: "勝率", value: ts.win_rate !== null ? `${ts.win_rate}%` : "未定義" },
        { label: "Expectancy", value: ts.expectancy !== null ? ts.expectancy : "未定義" },
        { label: "平均獲利 / 虧損", value: `${ts.avg_win ?? "無"} / ${ts.avg_loss ?? "無"}` },
        { label: "Profit Factor", value: ts.profit_factor !== null ? ts.profit_factor : "未定義" },
        { label: "最大已實現回撤", value: ts.max_drawdown },
      ];
      kpisEl.innerHTML = kpiItems
        .map((i) => `<div class="perf-box"><div class="label">${escapeHtml(i.label)}</div><div class="value">${escapeHtml(i.value)}</div></div>`)
        .join("");
      const msgs = [ts.unit_note];
      if (ts.profit_factor_note) msgs.push(ts.profit_factor_note);
      if (ts.total < 10) msgs.push(`樣本數僅 ${ts.total} 筆（少於 10 筆），統計僅供參考。`);
      notesEl.textContent = msgs.filter(Boolean).join(" ");
    }

    renderLineChartSvg("chart-equity", data.equity_curve, "cum_pnl", "#3b82f6", "尚無交易資料可繪製損益曲線");
    renderLineChartSvg("chart-drawdown", data.drawdown_curve, "drawdown", "#ef4444", "尚無交易資料可繪製回撤曲線");
    renderBarChartSvg("chart-by-symbol", data.by_symbol, "尚無商品績效資料");
    renderBarChartSvg("chart-by-side", data.by_side, "尚無多空方向資料");
    renderBarChartSvg("chart-by-hour", data.by_entry_hour, "尚無進場時段資料");

    const beh = data.behavior_summary;
    document.getElementById("dash-behavior-summary").innerHTML = `
      <div class="perf-summary-grid">
        <div class="perf-box"><div class="label">日誌總數</div><div class="value">${beh.total_journals} 篇</div></div>
        <div class="perf-box"><div class="label">關聯交易數 / 涵蓋率</div><div class="value">${beh.linked_trades_count} 筆 (${beh.journal_coverage_pct}%)</div></div>
        <div class="perf-box"><div class="label">規則遵循分布</div><div class="value">遵守 ${beh.followed_rules_counts.yes} / 未遵守 ${beh.followed_rules_counts.no} / 未知 ${beh.followed_rules_counts.unknown}</div></div>
      </div>
      <div class="help-text">常見錯誤：${(beh.top_mistakes || []).map((m) => `${escapeHtml(m.mistake)}(${m.count})`).join("、") || "尚無紀錄"}</div>
      <div class="help-text">常見情緒：${Object.entries(beh.by_emotion || {}).map(([k, v]) => `${escapeHtml(k)}(${v})`).join("、") || "尚無紀錄"}</div>
      <div class="status-hint">${escapeHtml(beh.note)}</div>
    `;

    const st = data.strategy_summary;
    const recentHtml = (st.recent_notes || [])
      .map(
        (n) => `<div class="mini-list-item"><span>#${n.id} ${escapeHtml(n.title)}</span><span class="pill pill-muted">${escapeHtml(STRATEGY_STATUS_LABELS[n.status] || n.status)}</span></div>`
      )
      .join("");
    document.getElementById("dash-strategy-summary").innerHTML = `
      <div class="perf-summary-grid">
        <div class="perf-box"><div class="label">研究紀錄總數</div><div class="value">${st.total} 筆</div></div>
        <div class="perf-box"><div class="label">待驗證</div><div class="value">${st.pending_validation}</div></div>
        <div class="perf-box"><div class="label">研究中</div><div class="value">${st.researching}</div></div>
        <div class="perf-box"><div class="label">已完成研究</div><div class="value">${st.completed}</div></div>
      </div>
      <div class="mini-list">${recentHtml || '<div class="status-hint">尚無策略研究紀錄。</div>'}</div>
    `;
  }

  dashApplyBtn.addEventListener("click", loadDashboard);
  dashResetBtn.addEventListener("click", () => {
    dashSymbolEl.value = "";
    dashFromEl.value = "";
    dashToEl.value = "";
    loadDashboard();
  });

  // 策略研究知識庫頁面
  const STRATEGY_TYPE_LABELS = {
    strategy: "策略",
    idea: "研究想法",
    hypothesis: "研究假設",
    finding: "研究發現",
  };
  const STRATEGY_STATUS_LABELS = {
    draft: "待整理",
    pending_validation: "待驗證",
    researching: "研究中",
    completed: "已完成研究",
    archived: "暫停或封存",
  };

  const strategiesListEl = document.getElementById("strategies-list-container");
  const strategiesTotalBadge = document.getElementById("strategies-total-badge");
  const sFilterKeyword = document.getElementById("s-filter-keyword");
  const sFilterSymbol = document.getElementById("s-filter-symbol");
  const sFilterType = document.getElementById("s-filter-type");
  const sFilterStatus = document.getElementById("s-filter-status");
  const sFilterTag = document.getElementById("s-filter-tag");
  const sApplyBtn = document.getElementById("s-apply-filters-btn");
  const sResetBtn = document.getElementById("s-reset-filters-btn");
  const newStrategyBtn = document.getElementById("new-strategy-btn");

  const strategyModal = document.getElementById("strategy-modal");
  const strategyModalTitle = document.getElementById("strategy-modal-title");
  const smCancelBtn = document.getElementById("sm-cancel-btn");
  const smSaveBtn = document.getElementById("sm-save-btn");
  const smErrorEl = document.getElementById("sm-error");
  let editingStrategyId = null;

  async function loadStrategies() {
    const params = new URLSearchParams({ page: "1", page_size: "50" });
    if (sFilterKeyword.value.trim()) params.set("keyword", sFilterKeyword.value.trim());
    if (sFilterSymbol.value.trim()) params.set("symbol", sFilterSymbol.value.trim());
    if (sFilterType.value) params.set("note_type", sFilterType.value);
    if (sFilterStatus.value) params.set("status", sFilterStatus.value);
    if (sFilterTag.value.trim()) params.set("tag", sFilterTag.value.trim());

    const data = await apiFetch(`/api/strategies?${params.toString()}`);
    strategiesTotalBadge.textContent = `${data.total} 筆`;
    strategiesListEl.innerHTML = "";

    if (!data.items || data.items.length === 0) {
      strategiesListEl.innerHTML =
        '<div class="empty-hint">目前沒有策略研究紀錄，可透過聊天建立草稿或點擊「+ 手動新增研究」。</div>';
      return;
    }

    data.items.forEach((n) => {
      const card = document.createElement("div");
      card.className = "journal-card";
      card.innerHTML = `
        <div class="journal-card-head">
          <strong>#${n.id} ${escapeHtml(n.title)}</strong>
          <div class="topbar-right">
            <span class="pill pill-warn">${escapeHtml(STRATEGY_STATUS_LABELS[n.status] || n.status)}</span>
            <button type="button" class="btn btn-ghost btn-xs s-edit-btn">檢視 / 編輯</button>
            <button type="button" class="btn btn-ghost btn-xs s-del-btn">刪除</button>
          </div>
        </div>
        <div class="journal-badges">
          <span class="pill pill-muted">${escapeHtml(STRATEGY_TYPE_LABELS[n.note_type] || n.note_type)}</span>
          ${n.symbol ? `<span class="pill pill-muted">${escapeHtml(n.symbol)}</span>` : ""}
          ${n.strategy_name ? `<span class="pill pill-muted">策略: ${escapeHtml(n.strategy_name)}</span>` : ""}
          ${(n.tags || []).map((t) => `<span class="pill pill-muted">#${escapeHtml(t)}</span>`).join("")}
        </div>
        <div class="journal-raw"><strong>使用者原文：</strong>${escapeHtml(n.raw_text)}</div>
        ${n.summary ? `<div class="help-text"><strong>AI 整理：</strong>${escapeHtml(n.summary)}</div>` : ""}
        ${n.hypothesis ? `<div class="help-text"><strong>待驗證假設：</strong>${escapeHtml(n.hypothesis)}</div>` : ""}
        ${n.research_result ? `<div class="help-text"><strong>研究結果：</strong>${escapeHtml(n.research_result)}</div>` : ""}
        ${n.evidence_limitations ? `<div class="status-hint"><strong>證據限制：</strong>${escapeHtml(n.evidence_limitations)}</div>` : ""}
      `;

      card.querySelector(".s-edit-btn").addEventListener("click", () => openStrategyModal(n));
      card.querySelector(".s-del-btn").addEventListener("click", () => {
        if (!window.confirm(`確定要刪除策略研究「#${n.id} ${n.title}」嗎？`)) return;
        apiFetch(`/api/strategies/${n.id}`, { method: "DELETE" }).then(() => loadStrategies());
      });
      strategiesListEl.appendChild(card);
    });
  }

  function openStrategyModal(existing = null) {
    editingStrategyId = existing ? existing.id : null;
    strategyModalTitle.textContent = existing ? `檢視 / 編輯策略研究 #${existing.id}` : "手動新增策略研究";
    smErrorEl.classList.add("hidden");
    document.getElementById("sm-type").value = existing ? existing.note_type : "idea";
    document.getElementById("sm-status").value = existing ? existing.status : "draft";
    document.getElementById("sm-title").value = existing ? existing.title : "";
    document.getElementById("sm-symbol").value = existing ? (existing.symbol || "") : "";
    document.getElementById("sm-strategy").value = existing ? (existing.strategy_name || "") : "";
    document.getElementById("sm-tags").value = existing ? (existing.tags || []).join(", ") : "";
    document.getElementById("sm-raw-text").value = existing ? existing.raw_text : "";
    document.getElementById("sm-summary").value = existing ? (existing.summary || "") : "";
    document.getElementById("sm-question").value = existing ? (existing.research_question || "") : "";
    document.getElementById("sm-conditions").value = existing ? (existing.market_conditions || "") : "";
    document.getElementById("sm-entry").value = existing ? (existing.entry_rules || "") : "";
    document.getElementById("sm-exit").value = existing ? (existing.exit_rules || "") : "";
    document.getElementById("sm-risk").value = existing ? (existing.risk_rules || "") : "";
    document.getElementById("sm-hypothesis").value = existing ? (existing.hypothesis || "") : "";
    document.getElementById("sm-validation").value = existing ? (existing.validation_method || "") : "";
    document.getElementById("sm-result").value = existing ? (existing.research_result || "") : "";
    document.getElementById("sm-limitations").value = existing ? (existing.evidence_limitations || "") : "";
    document.getElementById("sm-sources").value = existing ? (existing.evidence_sources || []).join(", ") : "";
    strategyModal.classList.remove("hidden");
  }

  newStrategyBtn.addEventListener("click", () => openStrategyModal(null));
  smCancelBtn.addEventListener("click", () => strategyModal.classList.add("hidden"));
  smSaveBtn.addEventListener("click", async () => {
    smErrorEl.classList.add("hidden");
    const splitStr = (v) => v.split(",").map((s) => s.trim()).filter(Boolean);
    const optVal = (id) => document.getElementById(id).value.trim() || null;

    const body = {
      note_type: document.getElementById("sm-type").value,
      status: document.getElementById("sm-status").value,
      title: optVal("sm-title"),
      symbol: optVal("sm-symbol"),
      strategy_name: optVal("sm-strategy"),
      tags: splitStr(document.getElementById("sm-tags").value),
      raw_text: document.getElementById("sm-raw-text").value.trim(),
      summary: document.getElementById("sm-summary").value.trim(),
      research_question: optVal("sm-question"),
      market_conditions: optVal("sm-conditions"),
      entry_rules: optVal("sm-entry"),
      exit_rules: optVal("sm-exit"),
      risk_rules: optVal("sm-risk"),
      hypothesis: optVal("sm-hypothesis"),
      validation_method: optVal("sm-validation"),
      research_result: optVal("sm-result"),
      evidence_limitations: optVal("sm-limitations"),
      evidence_sources: splitStr(document.getElementById("sm-sources").value),
    };

    try {
      if (editingStrategyId) {
        await apiFetch(`/api/strategies/${editingStrategyId}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
      } else {
        await apiFetch("/api/strategies", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
      }
      strategyModal.classList.add("hidden");
      await loadStrategies();
    } catch (err) {
      smErrorEl.textContent = err.message;
      smErrorEl.classList.remove("hidden");
    }
  });

  sApplyBtn.addEventListener("click", loadStrategies);
  sResetBtn.addEventListener("click", () => {
    sFilterKeyword.value = "";
    sFilterSymbol.value = "";
    sFilterType.value = "";
    sFilterStatus.value = "";
    sFilterTag.value = "";
    loadStrategies();
  });

  // ---- M5：回測實驗室（OHLCV 行情管理、FVG 型態研究 K 線圖、策略回測） ----
  const subtabBtns = document.querySelectorAll(".subtab-btn");
  const btTabs = document.querySelectorAll(".bt-tab");
  subtabBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      subtabBtns.forEach((b) => {
        b.classList.remove("active", "btn-secondary");
        b.classList.add("btn-ghost");
      });
      btn.classList.add("active", "btn-secondary");
      btn.classList.remove("btn-ghost");
      btTabs.forEach((t) => t.classList.remove("active"));
      document.getElementById(`bt-tab-${btn.dataset.tab}`).classList.add("active");
    });
  });

  const ohlcvFileEl = document.getElementById("ohlcv-file-input");
  const ohlcvSymbolEl = document.getElementById("ohlcv-symbol");
  const ohlcvTfEl = document.getElementById("ohlcv-timeframe");
  const ohlcvNameEl = document.getElementById("ohlcv-name");
  const ohlcvNotesEl = document.getElementById("ohlcv-notes");
  const ohlcvFeedbackEl = document.getElementById("ohlcv-feedback");
  const ohlcvDatasetsEl = document.getElementById("ohlcv-datasets-container");
  const ohlcvDsCountEl = document.getElementById("ohlcv-ds-count");
  const fvgResDatasetEl = document.getElementById("fvg-res-dataset");
  const btDatasetEl = document.getElementById("bt-dataset");

  async function loadBacktestLab() {
    await loadOhlcvDatasets();
    await loadBacktestHistory();
  }

  async function loadOhlcvDatasets() {
    const datasets = await apiFetch("/api/ohlcv/datasets");
    ohlcvDsCountEl.textContent = `${datasets.length} 個`;
    ohlcvDatasetsEl.innerHTML = "";
    fvgResDatasetEl.innerHTML = "";
    btDatasetEl.innerHTML = "";

    if (datasets.length === 0) {
      ohlcvDatasetsEl.innerHTML = '<div class="empty-hint">尚未匯入 OHLCV 行情資料集，請先上傳或下載合成範例 CSV。</div>';
      const emptyOpt = '<option value="">無可用資料集</option>';
      fvgResDatasetEl.innerHTML = emptyOpt;
      btDatasetEl.innerHTML = emptyOpt;
      return;
    }

    datasets.forEach((ds) => {
      const optHtml = `<option value="${ds.id}">#${ds.id} ${escapeHtml(ds.symbol)} ${escapeHtml(ds.timeframe)} (${ds.bar_count} 根)</option>`;
      fvgResDatasetEl.insertAdjacentHTML("beforeend", optHtml);
      btDatasetEl.insertAdjacentHTML("beforeend", optHtml);

      const card = document.createElement("div");
      card.className = "journal-card";
      card.innerHTML = `
        <div class="journal-card-head">
          <strong>#${ds.id} ${escapeHtml(ds.name)} (${escapeHtml(ds.symbol)} · ${escapeHtml(ds.timeframe)})</strong>
          <button type="button" class="btn btn-ghost btn-xs ds-del-btn">刪除</button>
        </div>
        <div class="help-text">
          K 線數：${ds.bar_count} 根 | 時間範圍：${escapeHtml(ds.start_time || "-")} ~ ${escapeHtml(ds.end_time || "-")} | 時間缺口：${ds.gap_count} 處
        </div>
      `;
      card.querySelector(".ds-del-btn").addEventListener("click", () => {
        if (!window.confirm(`確定要刪除資料集「#${ds.id} ${ds.name}」及所有 K 線嗎？`)) return;
        apiFetch(`/api/ohlcv/datasets/${ds.id}`, { method: "DELETE" }).then(() => loadOhlcvDatasets());
      });
      ohlcvDatasetsEl.appendChild(card);
    });
  }

  document.getElementById("ohlcv-preview-btn").addEventListener("click", async () => {
    const file = ohlcvFileEl.files[0];
    ohlcvFeedbackEl.classList.add("hidden");
    if (!file) {
      ohlcvFeedbackEl.textContent = "請先選擇 OHLCV CSV 檔案。";
      ohlcvFeedbackEl.classList.remove("hidden");
      return;
    }
    const fd = new FormData();
    fd.append("file", file);
    if (ohlcvSymbolEl.value.trim()) fd.append("symbol", ohlcvSymbolEl.value.trim());
    if (ohlcvTfEl.value) fd.append("timeframe", ohlcvTfEl.value);
    try {
      const res = await apiFetch("/api/ohlcv/preview", { method: "POST", body: fd });
      ohlcvFeedbackEl.innerHTML = `預覽驗證通過：<strong>${escapeHtml(res.symbol)} ${escapeHtml(res.timeframe)}</strong>，有效 K 線 ${res.total_valid_rows} 根，檔案內重複 ${res.duplicate_in_file} 筆，時間缺口 ${res.gap_count} 處（${escapeHtml(res.start_time)} ~ ${escapeHtml(res.end_time)}）。`;
      ohlcvFeedbackEl.classList.remove("hidden");
    } catch (err) {
      ohlcvFeedbackEl.textContent = `預覽失敗：${err.message}`;
      ohlcvFeedbackEl.classList.remove("hidden");
    }
  });

  document.getElementById("ohlcv-import-btn").addEventListener("click", async () => {
    const file = ohlcvFileEl.files[0];
    ohlcvFeedbackEl.classList.add("hidden");
    if (!file) {
      ohlcvFeedbackEl.textContent = "請先選擇 OHLCV CSV 檔案。";
      ohlcvFeedbackEl.classList.remove("hidden");
      return;
    }
    const fd = new FormData();
    fd.append("file", file);
    if (ohlcvSymbolEl.value.trim()) fd.append("symbol", ohlcvSymbolEl.value.trim());
    if (ohlcvTfEl.value) fd.append("timeframe", ohlcvTfEl.value);
    if (ohlcvNameEl.value.trim()) fd.append("name", ohlcvNameEl.value.trim());
    if (ohlcvNotesEl.value.trim()) fd.append("notes", ohlcvNotesEl.value.trim());
    try {
      const res = await apiFetch("/api/ohlcv/import", { method: "POST", body: fd });
      ohlcvFeedbackEl.innerHTML = `匯入完成：資料集 #${res.dataset.id}（新增 ${res.inserted} 根，略過重複 ${res.skipped_duplicates} 筆，時間缺口 ${res.gap_count} 處）。`;
      ohlcvFeedbackEl.classList.remove("hidden");
      await loadOhlcvDatasets();
    } catch (err) {
      ohlcvFeedbackEl.textContent = `匯入失敗：${err.message}`;
      ohlcvFeedbackEl.classList.remove("hidden");
    }
  });

  function renderKlineWithFvgSvg(containerId, bars, patterns) {
    const el = document.getElementById(containerId);
    if (!bars || bars.length === 0) {
      el.innerHTML = '<div class="empty-hint">指定範圍內沒有 K 線資料。</div>';
      return;
    }
    // Render bounded window (max 120 bars) for performance
    const viewBars = bars.slice(-120);
    const w = 780;
    const h = 280;
    const padX = 46;
    const padY = 24;
    const minP = Math.min(...viewBars.map((b) => Number(b.low)));
    const maxP = Math.max(...viewBars.map((b) => Number(b.high)));
    const span = Math.max(0.0001, maxP - minP);
    const yScale = (p) => h - padY - ((p - minP) / span) * (h - padY * 2);
    const slot = (w - padX * 2) / viewBars.length;
    const bodyW = Math.max(2, slot * 0.6);

    const tsToIdx = new Map();
    viewBars.forEach((b, idx) => tsToIdx.set(b.timestamp, idx));

    const fvgRects = (patterns || [])
      .filter((p) => tsToIdx.has(p.formed_time))
      .map((p) => {
        const idx = tsToIdx.get(p.formed_time);
        const x = padX + idx * slot;
        const yTop = yScale(Number(p.upper));
        const yBot = yScale(Number(p.lower));
        const rectH = Math.max(2, yBot - yTop);
        const fill = p.direction === "LONG" ? "rgba(34, 197, 94, 0.22)" : "rgba(239, 68, 68, 0.22)";
        const stroke = p.direction === "LONG" ? "#22c55e" : "#ef4444";
        return `<rect x="${x.toFixed(1)}" y="${yTop.toFixed(1)}" width="${Math.max(12, w - padX - x).toFixed(1)}" height="${rectH.toFixed(1)}" fill="${fill}" stroke="${stroke}" stroke-width="0.6" stroke-dasharray="2,2" />`;
      })
      .join("");

    const candles = viewBars
      .map((b, idx) => {
        const cx = padX + idx * slot + slot / 2;
        const isBull = Number(b.close) >= Number(b.open);
        const col = isBull ? "#22c55e" : "#ef4444";
        const yH = yScale(Number(b.high));
        const yL = yScale(Number(b.low));
        const yO = yScale(Number(b.open));
        const yC = yScale(Number(b.close));
        const yTop = Math.min(yO, yC);
        const bodyH = Math.max(1.5, Math.abs(yC - yO));
        return `
          <line x1="${cx.toFixed(1)}" y1="${yH.toFixed(1)}" x2="${cx.toFixed(1)}" y2="${yL.toFixed(1)}" stroke="${col}" stroke-width="1" />
          <rect x="${(cx - bodyW / 2).toFixed(1)}" y="${yTop.toFixed(1)}" width="${bodyW.toFixed(1)}" height="${bodyH.toFixed(1)}" fill="${col}" />
        `;
      })
      .join("");

    el.innerHTML = `
      <svg viewBox="0 0 ${w} ${h}" role="img" aria-label="FVG K-Line Chart">
        <text x="${padX}" y="14" fill="#8b949e" font-size="11">High: ${maxP} | 顯示 ${viewBars.length} 根 K 線（綠框=Bullish FVG / 紅框=Bearish FVG）</text>
        <text x="${padX}" y="${h - 6}" fill="#8b949e" font-size="11">Low: ${minP} | ${escapeHtml(viewBars[0].timestamp)} ~ ${escapeHtml(viewBars[viewBars.length - 1].timestamp)}</text>
        ${fvgRects}
        ${candles}
      </svg>
    `;
  }

  document.getElementById("fvg-res-run-btn").addEventListener("click", async () => {
    const dsId = Number(fvgResDatasetEl.value);
    if (!dsId) return;
    const payload = {
      dataset_id: dsId,
      direction: document.getElementById("fvg-res-direction").value,
      min_size: Number(document.getElementById("fvg-res-min-size").value || 0),
      lookahead_bars: Number(document.getElementById("fvg-res-lookahead").value || 20),
      start_time: document.getElementById("fvg-res-start").value.trim() || null,
      end_time: document.getElementById("fvg-res-end").value.trim() || null,
    };
    const [res, barsRes] = await Promise.all([
      apiFetch("/api/patterns/fvg/research", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
      apiFetch(`/api/ohlcv/datasets/${dsId}/bars?limit=150`),
    ]);

    const sumEl = document.getElementById("fvg-res-summary");
    const notesEl = document.getElementById("fvg-res-notes");
    if (!res.has_data) {
      sumEl.innerHTML = `<div class="empty-hint">${escapeHtml(res.message || "無資料")}</div>`;
      notesEl.textContent = "";
      return;
    }
    const ov = res.overall;
    const cards = [
      { label: "FVG 總數", value: `${res.total_fvg} (多 ${res.direction_distribution.LONG} / 空 ${res.direction_distribution.SHORT})` },
      { label: "首次觸及率", value: `${ov.first_touch_rate ?? "-"}%` },
      { label: "50% 回補率", value: `${ov.fill_50_rate ?? "-"}%` },
      { label: "完全回補率 (排除截尾)", value: `${ov.full_fill_rate ?? "未定義"}%` },
      { label: "截尾樣本數", value: `${ov.censored_count} 筆` },
      { label: "平均完全回補 K 線數", value: ov.avg_bars_to_full_fill ?? "-" },
    ];
    sumEl.innerHTML = cards
      .map((c) => `<div class="perf-box"><div class="label">${escapeHtml(c.label)}</div><div class="value">${escapeHtml(c.value)}</div></div>`)
      .join("");
    notesEl.textContent = `${res.mfe_mae_reference} ${res.censored_note} ${res.research_disclaimer}`;
    renderKlineWithFvgSvg("fvg-kline-chart", barsRes.bars, res.patterns);
  });

  function renderBacktestResult(res) {
    const card = document.getElementById("bt-result-card");
    card.classList.remove("hidden");
    const runId = res.run_id || res.id;
    document.getElementById("bt-result-title").textContent = `回測結果 Run #${runId}（${res.dataset ? res.dataset.symbol : res.symbol}）`;
    document.getElementById("bt-export-csv-link").href = `/api/backtest/runs/${runId}/export`;

    const ov = res.summary.overall;
    const kpiItems = [
      { label: "回測交易筆數", value: ov.total },
      { label: "勝率", value: ov.win_rate !== null ? `${ov.win_rate}%` : "無" },
      { label: "總淨損益", value: ov.total_net_pnl },
      { label: "Expectancy", value: ov.expectancy ?? "無" },
      { label: "Profit Factor", value: ov.profit_factor ?? "未定義" },
      { label: "最大回撤", value: ov.max_drawdown },
      { label: "平均獲利 / 虧損", value: `${ov.avg_win ?? "無"} / ${ov.avg_loss ?? "無"}` },
      { label: "K 線內歧義事件", value: `${res.summary.ambiguous_bar_count} 筆` },
    ];
    document.getElementById("bt-kpis").innerHTML = kpiItems
      .map((i) => `<div class="perf-box"><div class="label">${escapeHtml(i.label)}</div><div class="value">${escapeHtml(i.value)}</div></div>`)
      .join("");
    document.getElementById("bt-limitations").textContent = (res.summary.limitations || []).join(" ");

    renderLineChartSvg("bt-equity-chart", res.summary.equity_curve, "cum_pnl", "#3b82f6", "無回測交易可繪製曲線");
    renderLineChartSvg("bt-drawdown-chart", res.summary.drawdown_curve, "drawdown", "#ef4444", "無回測交易可繪製回撤");

    const trades = res.trades || [];
    const tblEl = document.getElementById("bt-trades-table");
    if (trades.length === 0) {
      tblEl.innerHTML = '<div class="empty-hint">本次回測條件下未觸發任何成交交易。</div>';
      return;
    }
    tblEl.innerHTML = `
      <table>
        <thead>
          <tr><th>#</th><th>方向</th><th>進場時間</th><th>出場時間</th><th>進場價</th><th>出場價</th><th>出場原因</th><th>毛損益</th><th>成本</th><th>淨損益</th><th>單位</th></tr>
        </thead>
        <tbody>
          ${trades.map((t) => `
            <tr>
              <td>${t.id}</td>
              <td>${escapeHtml(t.direction)}</td>
              <td>${escapeHtml(t.entry_time)}</td>
              <td>${escapeHtml(t.exit_time)}</td>
              <td>${t.entry_price}</td>
              <td>${t.exit_price}</td>
              <td>${escapeHtml(t.exit_reason)}</td>
              <td>${t.gross_pnl}</td>
              <td>${t.trading_cost}</td>
              <td class="${t.net_pnl >= 0 ? "pnl-pos" : "pnl-neg"}">${t.net_pnl}</td>
              <td>${escapeHtml(t.pnl_unit)}</td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    `;
  }

  document.getElementById("bt-run-btn").addEventListener("click", async () => {
    const dsId = Number(btDatasetEl.value);
    if (!dsId) return;
    const optNum = (id) => {
      const v = document.getElementById(id).value.trim();
      return v ? Number(v) : null;
    };
    const payload = {
      dataset_id: dsId,
      direction: document.getElementById("bt-direction").value,
      entry_mode: document.getElementById("bt-entry-mode").value,
      entry_level: document.getElementById("bt-entry-level").value,
      reward_risk_ratio: Number(document.getElementById("bt-rr").value || 2.0),
      order_expiry_bars: Number(document.getElementById("bt-expiry").value || 10),
      max_hold_bars: Number(document.getElementById("bt-max-hold").value || 30),
      stop_buffer_ticks: Number(document.getElementById("bt-sl-buf").value || 0),
      tick_size: optNum("bt-tick-size"),
      tick_value: optNum("bt-tick-value"),
      fee_per_side: Number(document.getElementById("bt-fee").value || 0),
      slippage_ticks: Number(document.getElementById("bt-slippage").value || 0),
      strategy_note_id: optNum("bt-strategy-id"),
    };
    const res = await apiFetch("/api/backtest/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    renderBacktestResult(res);
    await loadBacktestHistory();
  });

  async function loadBacktestHistory() {
    const runs = await apiFetch("/api/backtest/runs");
    const listEl = document.getElementById("bt-history-list");
    listEl.innerHTML = "";
    if (!runs || runs.length === 0) {
      listEl.innerHTML = '<div class="empty-hint">尚無歷史回測紀錄。</div>';
      return;
    }
    runs.forEach((r) => {
      const ov = r.summary.overall;
      const card = document.createElement("div");
      card.className = "journal-card";
      card.innerHTML = `
        <div class="journal-card-head">
          <strong>Run #${r.id}｜${escapeHtml(r.symbol)} ${escapeHtml(r.timeframe)} (${escapeHtml(r.strategy_name)})</strong>
          <button type="button" class="btn btn-secondary btn-xs bt-view-btn">檢視明細</button>
        </div>
        <div class="help-text">
          筆數：${ov.total} | 勝率：${ov.win_rate ?? "-"}% | 淨損益：${ov.total_net_pnl} | 最大回撤：${ov.max_drawdown} | 時間：${escapeHtml(r.created_at)}
        </div>
      `;
      card.querySelector(".bt-view-btn").addEventListener("click", async () => {
        const detail = await apiFetch(`/api/backtest/runs/${r.id}`);
        renderBacktestResult(detail);
      });
      listEl.appendChild(card);
    });
  }

  // ---- M6：市場監控與 Telegram 通知 ----
  async function loadMonitorView() {
    try {
      const [statusData, rulesData, alertsData] = await Promise.all([
        apiFetch("/api/monitor/status"),
        apiFetch("/api/monitor/rules"),
        apiFetch("/api/monitor/alerts?limit=50"),
      ]);
      renderMonitorStatus(statusData);
      renderMonitorRules(rulesData.rules || []);
      renderAlertHistory(alertsData.alerts || []);
    } catch (err) {
      const listEl = document.getElementById("mon-rules-list");
      if (listEl) listEl.innerHTML = `<div class="error-banner">${escapeHtml(err.message)}</div>`;
    }
  }

  function renderMonitorStatus(status) {
    const grid = document.getElementById("mon-status-grid");
    if (!grid) return;
    const tg = status.telegram || {};
    const tgLabel = tg.configured
      ? `已設定 (${escapeHtml(tg.chat_id_masked || "***")})`
      : "未設定 Token（使用本地模擬通知）";
    const items = [
      { label: "背景監控 Worker", value: status.running ? "運行中" : "已停止" },
      { label: "啟用中規則", value: `${status.enabled_rules} / ${status.total_rules}` },
      { label: "最後輪詢檢查", value: status.last_loop_at || "尚未執行" },
      { label: "Telegram 狀態", value: tgLabel },
    ];
    grid.innerHTML = items
      .map(
        (item) => `
      <div class="stat-item">
        <div class="stat-label">${escapeHtml(item.label)}</div>
        <div class="stat-value" style="font-size:14px;">${escapeHtml(item.value)}</div>
      </div>
    `
      )
      .join("");
  }

  function resetMonitorForm() {
    document.getElementById("mon-edit-id").value = "";
    document.getElementById("mon-form-title").textContent = "新增監控規則";
    document.getElementById("mon-reset-form-btn").classList.add("hidden");
    document.getElementById("mon-name").value = "";
    document.getElementById("mon-symbol").value = "";
    document.getElementById("mon-timeframe").value = "15m";
    document.getElementById("mon-feed-type").value = "replay";
    document.getElementById("mon-source-ref").value = "";
    document.getElementById("mon-direction").value = "ALL";
    document.getElementById("mon-min-size").value = "0";
    document.getElementById("mon-interval").value = "60";
    document.getElementById("mon-channel").value = "telegram";
    document.getElementById("mon-enabled").checked = true;
  }

  function renderMonitorRules(rules) {
    const listEl = document.getElementById("mon-rules-list");
    if (!listEl) return;
    listEl.innerHTML = "";
    if (!rules.length) {
      listEl.innerHTML = '<div class="empty-hint">尚未建立任何市場監控規則。可在上方新增或透過 AI 交易助理建立草稿。</div>';
      return;
    }
    rules.forEach((r) => {
      const card = document.createElement("div");
      card.className = "journal-card";
      const scanBtnLabel = r.feed_type === "replay" ? "手動回放下一根並掃描" : "手動立即掃描一次";
      const statusBadge = r.enabled
        ? '<span class="pill pill-ok">自動監控開啟</span>'
        : '<span class="pill pill-muted">自動監控關閉（可手動掃描）</span>';
      card.innerHTML = `
        <div class="journal-card-head">
          <div>
            <strong>#${r.id} ${escapeHtml(r.name)}</strong>
            ${statusBadge}
            <span class="pill">${escapeHtml(r.feed_type)}</span>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button type="button" class="btn btn-primary btn-xs mon-scan-btn">${scanBtnLabel}</button>
            <button type="button" class="btn btn-secondary btn-xs mon-toggle-btn">${r.enabled ? "關閉自動監控" : "開啟自動監控"}</button>
            <button type="button" class="btn btn-secondary btn-xs mon-edit-btn">編輯</button>
            <button type="button" class="btn btn-ghost btn-xs mon-del-btn">刪除</button>
          </div>
        </div>
        <div class="help-text">
          商品：${escapeHtml(r.symbol)} | 週期：${escapeHtml(r.timeframe)} | 方向：${escapeHtml(r.direction)} | 最小大小：${r.min_size} | 通知：${escapeHtml(r.notify_channel)} | 來源：${escapeHtml(r.source_ref || "(預設)")}
        </div>
        <div class="help-text">
          狀態：${escapeHtml(r.last_status || "idle")} | 最後檢查：${escapeHtml(r.last_checked_at || "無")} | 基準時間：${escapeHtml(r.last_baseline_time || "未設定")}
          ${r.feed_type === "replay" ? ` | 回放進度：第 ${r.replay_cursor} 根` : ""}
          ${r.last_error ? ` | <span style="color:var(--danger);">錯誤：${escapeHtml(r.last_error)}</span>` : ""}
        </div>
      `;

      card.querySelector(".mon-scan-btn").addEventListener("click", async () => {
        const adv = r.feed_type === "replay" ? "true" : "false";
        const res = await apiFetch(`/api/monitor/rules/${r.id}/scan?advance_replay=${adv}`, {
          method: "POST",
        });
        document.getElementById("mon-form-msg").textContent =
          `規則 #${r.id} 掃描完成（${res.status}），新通知：${(res.new_alerts || []).length} 則`;
        await loadMonitorView();
      });

      card.querySelector(".mon-toggle-btn").addEventListener("click", async () => {
        await apiFetch(`/api/monitor/rules/${r.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: !r.enabled }),
        });
        await loadMonitorView();
      });

      card.querySelector(".mon-edit-btn").addEventListener("click", () => {
        document.getElementById("mon-edit-id").value = String(r.id);
        document.getElementById("mon-form-title").textContent = `編輯監控規則 #${r.id}`;
        document.getElementById("mon-reset-form-btn").classList.remove("hidden");
        document.getElementById("mon-name").value = r.name;
        document.getElementById("mon-symbol").value = r.symbol;
        document.getElementById("mon-timeframe").value = r.timeframe;
        document.getElementById("mon-feed-type").value = r.feed_type;
        document.getElementById("mon-source-ref").value = r.source_ref || "";
        document.getElementById("mon-direction").value = r.direction;
        document.getElementById("mon-min-size").value = String(r.min_size);
        document.getElementById("mon-interval").value = String(r.poll_interval_seconds);
        document.getElementById("mon-channel").value = r.notify_channel;
        document.getElementById("mon-enabled").checked = Boolean(r.enabled);
      });

      card.querySelector(".mon-del-btn").addEventListener("click", () => {
        openConfirmModal(
          "刪除監控規則",
          `確定要刪除監控規則 #${r.id}「${r.name}」嗎？其通知歷史也會一併移除。`,
          async () => {
            await apiFetch(`/api/monitor/rules/${r.id}`, { method: "DELETE" });
            await loadMonitorView();
          }
        );
      });

      listEl.appendChild(card);
    });
  }

  function renderAlertHistory(alerts) {
    const listEl = document.getElementById("mon-alerts-list");
    if (!listEl) return;
    listEl.innerHTML = "";
    if (!alerts.length) {
      listEl.innerHTML = '<div class="empty-hint">尚無型態通知歷史紀錄。</div>';
      return;
    }
    alerts.forEach((a) => {
      const card = document.createElement("div");
      card.className = "journal-card";
      const statusPill =
        a.status === "sent"
          ? '<span class="pill pill-ok">Telegram 已發送</span>'
          : a.status === "simulated"
          ? '<span class="pill pill-warn">本地模擬通知</span>'
          : `<span class="pill pill-danger">${escapeHtml(a.status)}</span>`;
      const modeTag = a.is_replay
        ? '<span class="pill">歷史回放</span>'
        : a.is_synthetic
        ? '<span class="pill">合成資料</span>'
        : '<span class="pill">外部行情</span>';
      card.innerHTML = `
        <div class="journal-card-head">
          <div>
            <strong>#${a.id} ${escapeHtml(a.symbol)} ${escapeHtml(a.timeframe)} ${escapeHtml(a.direction)} FVG</strong>
            ${statusPill}
            ${modeTag}
          </div>
          <span class="help-text">${escapeHtml(a.created_at)}</span>
        </div>
        <div class="help-text">
          成立時間：${escapeHtml(a.formed_time)} | 區間：${a.fvg_lower} ~ ${a.fvg_upper} (大小 ${a.fvg_size}, 50%: ${a.fvg_midpoint})
          ${a.error_detail ? ` | 備註：${escapeHtml(a.error_detail)}` : ""}
        </div>
        <pre style="white-space:pre-wrap;font-size:12px;margin:6px 0 0;color:var(--text-muted);">${escapeHtml(a.message_text)}</pre>
      `;
      listEl.appendChild(card);
    });
  }

  document.getElementById("mon-refresh-btn")?.addEventListener("click", loadMonitorView);
  document.getElementById("mon-worker-start-btn")?.addEventListener("click", async () => {
    await apiFetch("/api/monitor/worker/start", { method: "POST" });
    await loadMonitorView();
  });
  document.getElementById("mon-worker-stop-btn")?.addEventListener("click", async () => {
    await apiFetch("/api/monitor/worker/stop", { method: "POST" });
    await loadMonitorView();
  });
  document.getElementById("mon-test-alert-btn")?.addEventListener("click", async () => {
    const msg = document.getElementById("mon-test-msg").value.trim();
    const forceSim = document.getElementById("mon-test-sim").checked;
    const res = await apiFetch("/api/monitor/test-alert", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: msg || null, force_simulated: forceSim }),
    });
    document.getElementById("mon-test-result").textContent =
      `測試結果：status=${res.status}${res.error ? `（${res.error}）` : ""}`;
  });
  document.getElementById("mon-reset-form-btn")?.addEventListener("click", resetMonitorForm);
  document.getElementById("mon-save-btn")?.addEventListener("click", async () => {
    const msgEl = document.getElementById("mon-form-msg");
    const editId = document.getElementById("mon-edit-id").value.trim();
    const payload = {
      name: document.getElementById("mon-name").value.trim(),
      symbol: document.getElementById("mon-symbol").value.trim(),
      timeframe: document.getElementById("mon-timeframe").value,
      feed_type: document.getElementById("mon-feed-type").value,
      source_ref: document.getElementById("mon-source-ref").value.trim(),
      direction: document.getElementById("mon-direction").value,
      min_size: Number(document.getElementById("mon-min-size").value || 0),
      poll_interval_seconds: Number(document.getElementById("mon-interval").value || 60),
      notify_channel: document.getElementById("mon-channel").value,
      enabled: document.getElementById("mon-enabled").checked,
    };
    try {
      if (editId) {
        await apiFetch(`/api/monitor/rules/${editId}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        msgEl.textContent = `已更新監控規則 #${editId}`;
      } else {
        const created = await apiFetch("/api/monitor/rules", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        msgEl.textContent = `已建立監控規則 #${created.id}`;
      }
      resetMonitorForm();
      await loadMonitorView();
    } catch (err) {
      msgEl.textContent = `儲存失敗：${err.message}`;
    }
  });

  document.getElementById("bt-entry-mode")?.addEventListener("change", (e) => {
    const isOpenMode = e.target.value === "next_bar_open";
    const levelSel = document.getElementById("bt-entry-level");
    const hintEl = document.getElementById("bt-entry-level-hint");
    if (levelSel) levelSel.disabled = isOpenMode;
    if (hintEl) hintEl.textContent = isOpenMode ? "（下一根開盤模式不適用）" : "";
  });

  // 初始化啟動
  (async function init() {
    await refreshSystemStatus();
    await loadSessions();
  })();
})();
