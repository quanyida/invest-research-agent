(() => {
  "use strict";

  const page = document.body.dataset.page;
  const state = {
    user: null,
    conversations: [],
    activeId: null,
    messages: [],
    evidenceTurns: [],
    openTurns: {},
    liveTurn: null,
    streaming: false,
    currentAssistant: null,
    mode: "chat",
    pollToken: 0,
    researchClock: null,
  };

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  function setText(node, value) {
    if (node) node.textContent = value == null ? "" : String(value);
  }

  function showError(message) {
    const banner = $("#errorBanner");
    if (!banner) return;
    banner.textContent = message || "请求失败";
    banner.classList.add("show");
  }

  function hideError() {
    const banner = $("#errorBanner");
    if (!banner) return;
    banner.textContent = "";
    banner.classList.remove("show");
  }

  function formatNumber(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return "—";
    return new Intl.NumberFormat("zh-CN").format(number);
  }

  function formatMs(value) {
    const number = Number(value);
    if (!Number.isFinite(number) || number <= 0) return "—";
    if (number < 1000) return Math.round(number) + " ms";
    return (number / 1000).toFixed(1) + " s";
  }

  function formatTime(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  }

  function formatDay(value) {
    if (!value) return "—";
    return String(value).slice(5);
  }

  function newRequestId() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") return window.crypto.randomUUID();
    return "req-" + Date.now() + "-" + Math.random().toString(16).slice(2);
  }

  function removedCitationCount(message) {
    const verify = message && message.meta && message.meta.verify;
    const count = verify ? Number(verify.removed_citations) : 0;
    return Number.isFinite(count) && count > 0 ? count : 0;
  }

  function statusInfo(status, message) {
    if (removedCitationCount(message) > 0 && status === "done") {
      return { label: "部分引用无法核实", dot: "warn" };
    }
    if (status === "done") return { label: "已完成", dot: "ok" };
    if (status === "cancelled") return { label: "已取消", dot: "warn" };
    if (status === "failed" || status === "error") {
      return { label: "异常", dot: "err" };
    }
    if (status === "queued") return { label: "排队中", dot: "" };
    if (status === "running") return { label: "进行中", dot: "" };
    return { label: status || "—", dot: "" };
  }

  async function api(url, options = {}) {
    const redirect401 = options.redirect401 !== false;
    const fetchOptions = { ...options };
    delete fetchOptions.redirect401;
    let response;
    try {
      // 证据面板等数据每次都真实请求接口，不走浏览器 HTTP 缓存。
      response = await fetch(url, { credentials: "same-origin", ...fetchOptions, cache: "no-store" });
    } catch (error) {
      throw new Error("网络连接失败，请确认本地服务已启动。");
    }
    const contentType = response.headers.get("content-type") || "";
    let payload = null;
    if (contentType.includes("application/json")) {
      try { payload = await response.json(); } catch (error) { payload = null; }
    }
    if (!response.ok) {
      if (response.status === 401 && redirect401 && page !== "login") {
        location.href = "/ui/login";
      }
      let message = payload && payload.message;
      if (!message && payload && payload.detail && payload.detail.message) message = payload.detail.message;
      if (!message && payload && Array.isArray(payload.detail) && payload.detail[0]) message = payload.detail[0].msg;
      if (!message) message = "请求失败 (" + response.status + ")";
      const error = new Error(message);
      error.status = response.status;
      error.payload = payload;
      throw error;
    }
    return payload;
  }

  function applyUser(user) {
    state.user = user;
    setText($("#userEmail"), user && user.user ? user.user.email : "");
    setText($("#userTenant"), user && user.tenant ? user.tenant.name : "");
  }

  async function logout() {
    try {
      await api("/api/v1/auth/logout", { method: "POST", redirect401: false });
    } catch (error) {
    } finally {
      location.href = "/ui/login";
    }
  }

  async function initLogin() {
    let mode = "login";
    const form = $("#authForm");
    const errorBox = $("#formError");
    const submit = $("#submitButton");
    const tenantField = $("#tenantField");
    const tenantInput = $("#tenantName");
    const switchButton = $("#switchMode");

    function setMode(next) {
      mode = next;
      const registering = mode === "register";
      tenantField.hidden = !registering;
      tenantInput.required = false;
      setText($("#authTitle"), registering ? "创建工作区" : "登录工作区");
      setText($("#authSub"), registering ? "一个邮箱对应一个独立租户。" : "使用已注册的邮箱继续。");
      setText($("#switchCopy"), registering ? "已经有账号？" : "还没有账号？");
      setText(switchButton, registering ? "返回登录" : "注册工作区");
      setText(submit, registering ? "创建工作区" : "登录");
      errorBox.classList.remove("show");
    }

    switchButton.addEventListener("click", () => setMode(mode === "login" ? "register" : "login"));
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      errorBox.classList.remove("show");
      const email = $("#email").value.trim();
      const password = $("#password").value;
      if (!email || !password) {
        errorBox.textContent = "请填写邮箱和密码。";
        errorBox.classList.add("show");
        return;
      }
      submit.disabled = true;
      submit.textContent = "请稍候…";
      const body = { email, password };
      if (mode === "register" && tenantInput.value.trim()) body.tenant_name = tenantInput.value.trim();
      try {
        await api("/api/v1/auth/" + mode, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
          redirect401: false,
        });
        location.href = "/ui/";
      } catch (error) {
        errorBox.textContent = error.message || "登录失败";
        errorBox.classList.add("show");
        submit.disabled = false;
        setText(submit, mode === "register" ? "创建工作区" : "登录");
      }
    });

    try {
      await api("/api/v1/auth/me", { redirect401: false });
      location.href = "/ui/";
    } catch (error) {
      // A signed-out visitor should see the form.
    }
  }
  function updateTitle(title, subtitle) {
    setText($("#pageTitle"), title || "研究工作台");
    setText($("#pageSub"), subtitle || "用自然语言提问，得到带证据编号的答案。");
  }

  const CONVERSATION_STATUS = {
    running: { label: "运行中", tone: "running" },
    queued: { label: "排队中", tone: "running" },
    done: { label: "完成", tone: "done" },
    failed: { label: "异常", tone: "fail" },
    error: { label: "异常", tone: "fail" },
    cancelled: { label: "已取消", tone: "warn" },
  };

  function renderConversationList() {
    const list = $("#conversationList");
    if (!list) return;
    list.replaceChildren();
    if (!state.conversations.length) {
      const empty = document.createElement("div");
      empty.className = "evidence-empty";
      empty.textContent = "还没有会话。提第一个问题即可开始。";
      list.appendChild(empty);
      return;
    }
    for (const item of state.conversations) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "conversation-item" + (item.id === state.activeId ? " active" : "");
      button.dataset.id = item.id;

      const head = document.createElement("span");
      head.className = "conversation-head";
      const title = document.createElement("span");
      title.className = "conversation-title";
      title.textContent = item.title || "未命名会话";
      head.appendChild(title);

      const last = item.last_message || null;
      const statusInfo = last ? CONVERSATION_STATUS[last.status] : null;
      if (statusInfo) {
        const badge = document.createElement("span");
        badge.className = "conversation-status";
        badge.dataset.tone = statusInfo.tone;
        badge.textContent = statusInfo.label;
        head.appendChild(badge);
      }

      const nodes = [head];
      const preview = last && statusInfo?.tone !== "fail" && last.preview ? String(last.preview).replace(/\s+/g, " ").trim() : "";
      if (preview) {
        const previewNode = document.createElement("span");
        previewNode.className = "conversation-preview";
        previewNode.textContent = preview;
        nodes.push(previewNode);
      }

      const date = document.createElement("span");
      date.className = "conversation-date";
      const total = Number(item.message_count || 0);
      date.textContent = (total ? total + " 条 · " : "") + formatTime(item.updated_at || item.created_at);
      nodes.push(date);

      button.append(...nodes);
      button.addEventListener("click", () => {
        if (!state.streaming) openConversation(item.id);
      });
      list.appendChild(button);
    }
  }

  async function loadConversations() {
    const data = await api("/api/v1/conversations?limit=50");
    state.conversations = Array.isArray(data.items) ? data.items : [];
    renderConversationList();
  }

  function setBusy(busy) {
    state.streaming = busy;
    const input = $("#questionInput");
    const send = $("#sendButton");
    const label = $("#sendLabel");
    if (input) input.disabled = busy;
    if (send) send.disabled = busy;
    if (label) label.textContent = busy ? "处理中…" : (state.mode === "research" ? "开始研究" : "发送");
  }

  function setAgentStatus(value) {
    setText($("#agentStatus"), value);
  }

  function sleep(ms) {
    return new Promise((resolve) => window.setTimeout(resolve, ms));
  }

  function startResearchTimer(view, startedAt) {
    stopResearchTimer();
    if (!view || !view.body) return;
    const node = document.createElement("div");
    node.className = "research-timer";
    view.body.appendChild(node);
    const started = Number(startedAt) || Date.now();
    const update = () => {
      if (!node.isConnected) {
        stopResearchTimer();
        return;
      }
      const seconds = Math.max(0, Math.floor((Date.now() - started) / 1000));
      node.textContent = "正在研究… 已用时 " + seconds + " 秒";
    };
    update();
    const timer = window.setInterval(update, 5000);
    state.researchClock = { timer, node };
  }

  function stopResearchTimer() {
    const clock = state.researchClock;
    if (!clock) return;
    if (clock.timer) window.clearInterval(clock.timer);
    if (clock.node) clock.node.remove();
    state.researchClock = null;
  }

  const TOOL_PROGRESS_LABELS = {
    "ifind.stock_quote": "iFinD 行情",
    "ifind.stock_summary": "iFinD 概况",
    "ifind.stock_financials": "iFinD 财报",
    "ifind.stock_performance": "iFinD 行情",
    "ifind.stock_holders": "iFinD 股东",
    "ifind.stock_events": "iFinD 事件",
    "ifind.stock_risk": "iFinD 风险",
    "ifind.notice_search": "iFinD 公告",
    "ifind.news_search": "iFinD 资讯",
    "ifind.macro": "iFinD 宏观",
    "ifind.index": "iFinD 指数",
    "ifind.screen": "iFinD 选股",
    "ifind.global_profile": "iFinD 概况",
    "ifind.global_quotes": "iFinD 行情",
    "ifind.global_financials": "iFinD 财报",
    "ifind.global_events": "iFinD 事件",
    "ifind.global_screen": "iFinD 选股",
    "web.search": "网页搜索",
    "web_search": "Tavily 网页搜索",
    "memory_search": "检索记忆",
    "knowledge_search": "检索知识页",
    "memory_page": "读取知识页",
    "conversation_search": "查找历史消息",
    "conversation_read": "回读原文",
    "session_overview": "查询会话概览",
  };

  function progressLabelForTool(tool) {
    const key = String(tool || "").trim();
    return TOOL_PROGRESS_LABELS[key] || key || "工具";
  }

  function clearRunProgressTimers(progress) {
    if (!progress) return;
    for (const timer of progress.timers || []) window.clearTimeout(timer);
    progress.timers = [];
  }

  function updateRunProgressSummary(progress) {
    if (!progress) return;
    const total = progress.steps.length;
    const failed = progress.steps.filter((step) => step.status === "failed").length;
    const running = progress.steps.some((step) => step.status === "running");
    let text;
    if (!total) {
      text = progress.finished ? "已结束" : "准备中";
    } else if (progress.finished) {
      if (isFailureStatus(progress.finalStatus)) text = total + " 步 · 已中断";
      else text = total + " 步" + (failed ? " · " + failed + " 步失败" : " · 已完成");
    } else {
      const parts = [total + " 步"];
      if (running) parts.push("进行中");
      if (failed) parts.push(failed + " 步失败");
      text = parts.join(" · ");
    }
    setText(progress.meta, text);
  }

  function createRunProgress() {
    const details = document.createElement("details");
    details.className = "run-progress";
    details.open = true;
    const summary = document.createElement("summary");
    summary.className = "run-progress-summary";
    const title = document.createElement("span");
    title.className = "run-progress-title";
    title.textContent = "执行过程";
    const meta = document.createElement("span");
    meta.className = "run-progress-meta";
    summary.append(title, meta);
    const body = document.createElement("div");
    body.className = "run-progress-body";
    const empty = document.createElement("div");
    empty.className = "run-progress-empty";
    empty.textContent = "Agent 正在分析并选择工具…";
    body.appendChild(empty);
    const hint = document.createElement("div");
    hint.className = "run-progress-hint";
    hint.hidden = true;
    details.append(summary, body, hint);
    const progress = {
      details,
      meta,
      body,
      empty,
      hint,
      steps: [],
      phase: null,
      finished: false,
      finalStatus: "",
      timers: [],
    };
    progress.timers.push(
      window.setTimeout(() => {
        if (progress.finished || !progress.details.isConnected) return;
        hint.textContent = "本次分析较复杂，仍在进行中…";
        hint.hidden = false;
      }, 30000)
    );
    progress.timers.push(
      window.setTimeout(() => {
        if (progress.finished || !progress.details.isConnected) return;
        hint.textContent = "深度分析需要较长时间，请稍候…";
        hint.hidden = false;
      }, 60000)
    );
    updateRunProgressSummary(progress);
    return progress;
  }

  function appendRunProgressStep(progress, tool) {
    const label = progressLabelForTool(tool);
    const row = document.createElement("div");
    row.className = "run-step";
    row.dataset.state = "running";
    row.dataset.tool = String(tool || "");
    const mark = document.createElement("span");
    mark.className = "run-step-mark";
    mark.textContent = "…";
    const copy = document.createElement("span");
    copy.className = "run-step-copy";
    copy.textContent = "正在取数 · " + label;
    const time = document.createElement("span");
    time.className = "run-step-time";
    row.append(mark, copy, time);
    progress.body.appendChild(row);
    const step = {
      tool: String(tool || ""),
      label,
      status: "running",
      row,
      mark,
      copy,
      time,
    };
    progress.steps.push(step);
    if (progress.empty) {
      progress.empty.remove();
      progress.empty = null;
    }
    updateRunProgressSummary(progress);
    return step;
  }

  function startRunProgressStep(current, data) {
    const progress = current && current.view && current.view.progress;
    if (!progress || progress.finished) return;
    if (progress.phase) {
      progress.phase.remove();
      progress.phase = null;
    }
    appendRunProgressStep(progress, data && data.tool);
  }

  function finishRunProgressStep(current, data) {
    const progress = current && current.view && current.view.progress;
    if (!progress || progress.finished) return;
    const tool = String((data && data.tool) || "");
    let step = null;
    for (let index = progress.steps.length - 1; index >= 0; index -= 1) {
      const item = progress.steps[index];
      if (item.status === "running" && item.tool === tool) {
        step = item;
        break;
      }
    }
    if (!step) step = appendRunProgressStep(progress, tool);
    const ok = data && (data.status === "ok" || data.status === "success");
    step.status = ok ? "ok" : "failed";
    step.row.dataset.state = step.status;
    step.mark.textContent = ok ? "✓" : "!"; // taste-skill-ignore: checkmark marks a completed step
    step.copy.textContent = (ok ? "已取回" : "取数失败") + " · " + step.label;
    const parts = [formatMs(data && data.latency_ms)];
    if (data && data.cached) parts.push("缓存");
    if (!ok && data && data.error_code) parts.push(String(data.error_code));
    step.time.textContent = parts.filter(Boolean).join(" · ");
    updateRunProgressSummary(progress);
  }

  function setRunProgressPhase(current, text) {
    const progress = current && current.view && current.view.progress;
    if (!progress || progress.finished) return;
    if (progress.phase) {
      progress.phase.textContent = text;
      return;
    }
    const phase = document.createElement("div");
    phase.className = "run-progress-phase";
    phase.textContent = text;
    progress.body.appendChild(phase);
    progress.phase = phase;
  }

  function finishRunProgress(current, status) {
    const progress = current && current.view && current.view.progress;
    if (!progress || progress.finished) return;
    progress.finished = true;
    progress.finalStatus = status || "";
    clearRunProgressTimers(progress);
    progress.hint.hidden = true;
    if (progress.phase) {
      progress.phase.remove();
      progress.phase = null;
    }
    for (const step of progress.steps) {
      if (step.status !== "running") continue;
      step.status = "failed";
      step.row.dataset.state = "failed";
      step.mark.textContent = "!";
      step.copy.textContent = "未返回结果 · " + step.label;
      step.time.textContent = "—";
    }
    if (!progress.steps.length) {
      progress.details.remove();
      return;
    }
    progress.details.open = false;
    progress.details.classList.add("is-complete");
    updateRunProgressSummary(progress);
  }

  function resetRunProgress(current) {
    const old = current && current.view && current.view.progress;
    if (old) {
      clearRunProgressTimers(old);
      old.details.remove();
    }
    if (!current || !current.view || !current.view.body || !current.view.textNode) return;
    const progress = createRunProgress();
    current.view.progress = progress;
    current.view.body.insertBefore(progress.details, current.view.textNode);
  }

  function syncLiveAssistant(current) {
    if (!current) return;
    const index = current.id
      ? state.messages.findIndex((item) => item.id === current.id)
      : state.messages.length - 1;
    const last = index >= 0 ? state.messages[index] : state.messages[state.messages.length - 1];
    if (!last || last.role !== "assistant") return;
    if (current.id) last.id = current.id;
    last.content = current.content || "";
    last.status = current.status || last.status;
    last.evidence = Array.isArray(current.evidence) ? current.evidence.slice() : [];
    last.meta = { ...(current.meta || {}) };
    const turn = current.view && current.view.row ? Number(current.view.row.dataset.turn) : null;
    if (Number.isInteger(turn) && turn > 0) last.turn = turn;
  }

  function createMessageRow(message, options = {}) {
    const row = document.createElement("article");
    row.className = "message " + (message.role === "assistant" ? "assistant" : "user");
    if (message.id) row.dataset.messageId = message.id;
    const messageTurn = message.role === "assistant" ? Number(message.turn) : null;
    if (Number.isInteger(messageTurn) && messageTurn > 0) row.dataset.turn = String(messageTurn);

    const meta = document.createElement("div");
    meta.className = "message-meta";
    const role = document.createElement("span");
    role.className = "role";
    role.textContent = message.role === "assistant" ? "研究助手" : "你";
    meta.appendChild(role);
    const time = document.createElement("span");
    time.textContent = formatTime(message.created_at || new Date().toISOString());
    meta.appendChild(time);

    let statusLabelNode = null;
    let statusDotNode = null;
    if (message.role === "assistant") {
      const status = document.createElement("span");
      status.className = "message-status";
      statusDotNode = document.createElement("span");
      const info = statusInfo(message.status, message);
      statusDotNode.className = "status-dot " + info.dot;
      statusLabelNode = document.createElement("span");
      statusLabelNode.textContent = info.label;
      status.append(statusDotNode, statusLabelNode);
      meta.appendChild(status);
    }

    const body = document.createElement("div");
    body.className = "message-body";
    let progress = null;
    if (message.role === "assistant" && options.live) {
      progress = createRunProgress();
      body.appendChild(progress.details);
    }
    let textNode = null;
    if (message.role === "assistant") {
      textNode = document.createElement("div");
      if (message.content) {
        textNode.className = "answer-text";
        renderAnswer(textNode, message.content, message.evidence || [], message.meta);
      } else {
        textNode.className = "answer-empty";
        textNode.textContent = message.status === "running" ? "正在取数与组织答案…" : "暂无回答";
      }
      body.appendChild(textNode);
    } else {
      textNode = document.createElement("div");
      textNode.textContent = message.content || "";
      body.appendChild(textNode);
    }

    row.append(meta, body);
    const view = { row, textNode, statusLabelNode, statusDotNode, body, progress };
    renderVerifyLine(view, message);
    if (message.role === "assistant" && isFailureStatus(message.status)) {
      renderFailure(view, message);
    }
    return view;
  }

  function renderVerifyLine(view, message) {
    if (!view || !view.body) return;
    view.body.querySelectorAll(".verify-line").forEach((node) => node.remove());
    const meta = (message && message.meta) || {};
    const verify = meta.verify;
    const lines = [];
    if (verify) {
      if (verify.removed_citations > 0) {
        lines.push(
          "部分引用无法核实 · 已移除 " +
            verify.removed_citations +
            " 条无效引用，对应内容缺少证据支撑"
        );
      } else if (verify.passed === false) {
        lines.push("部分信息待核实" + (verify.issues && verify.issues.length ? " · " + verify.issues[0] : ""));
      }
    }
    if (!lines.length) return;
    for (const text of lines) {
      const line = document.createElement("div");
      line.className = "tool-line verify-line";
      line.textContent = text;
      view.body.appendChild(line);
    }
  }

  function appendMessage(message, options = {}) {
    const messages = $("#messages");
    const view = createMessageRow(message, options);
    if (messages) messages.appendChild(view.row);
    const empty = $("#emptyState");
    if (empty) empty.hidden = true;
    return view;
  }

  function setRowStatus(view, status, label) {
    if (!view) return;
    const info = statusInfo(status);
    if (view.statusDotNode) view.statusDotNode.className = "status-dot " + info.dot;
    if (view.statusLabelNode) view.statusLabelNode.textContent = label || info.label;
  }

  const ANSWER_SECTIONS = [
    { key: "conclusion", label: "结论", marker: "结论：" },
    { key: "evidence", label: "依据", marker: "依据：" },
    { key: "numbers", label: "关键数据", marker: "关键数据：" },
    { key: "pending", label: "待确认", marker: "待确认：" },
  ];

  const LEGACY_SECTIONS = [
    { key: "conclusion", label: "结论", marker: "结论：" },
    { key: "numbers", label: "关键数字", marker: "关键数字：" },
    { key: "evidence", label: "正文", marker: "正文：" },
    { key: "pending", label: "边界", marker: "边界：" },
  ];

  function sectionRegex(label) {
    const escaped = String(label).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return new RegExp(
      "^[ \\t]*(?:#{1,6}[ \\t]*)?(?:\\*\\*)?(?:" + escaped + ")(?:\\*\\*)?[ \\t]*(?:[:：][ \\t]*(?:\\*\\*)?|$)",
      "m",
    );
  }

  function collectSections(raw, definitions) {
    const found = [];
    for (const section of definitions) {
      const match = sectionRegex(section.label).exec(raw);
      if (!match) return null;
      found.push({ ...section, index: match.index, start: match.index + match[0].length });
    }
    found.sort((left, right) => left.index - right.index);
    if (found.map((item) => item.key).join(",") !== definitions.map((item) => item.key).join(",")) {
      return null;
    }
    const sections = {};
    for (let index = 0; index < found.length; index += 1) {
      const end = index + 1 < found.length ? found[index + 1].index : raw.length;
      sections[found[index].key] = raw.slice(found[index].start, end).trim();
    }
    return sections;
  }

  // Legacy-friendly path. Answers that still carry the old four-section
  // headings render as sections; mostly historical messages. New answers
  // usually have no headings and fall through to the Markdown renderer.
  function parseAnswerSections(text) {
    const raw = String(text || "");
    return collectSections(raw, ANSWER_SECTIONS) || collectSections(raw, LEGACY_SECTIONS);
  }

  const SUBHEAD_RE = /^[\u4e00-\u9fa5A-Za-z0-9（）()·“”\- ]{2,24}：$/;

  function channelInfo(evidence) {
    const key = String((evidence && evidence.channel) || "").toLowerCase();
    const kind = String((evidence && evidence.channel_kind) || "unknown").toLowerCase();
    const label = (evidence && evidence.channel_label) || "\u672a\u77e5\u6765\u6e90";
    const kindLabel = (evidence && (evidence.source_kind_label || evidence.channel_kind_label)) || "";
    return {
      key: key || "unknown",
      cls: kind.replace(/[^a-z0-9_-]/g, "") || "unknown",
      label,
      kindLabel,
    };
  }

  const CITATION_ID_RE = /^E\d+-\d+$/;

  function citationIdOf(evidence) {
    if (!evidence) return "";
    const explicit = String(evidence.citation_id || "");
    if (CITATION_ID_RE.test(explicit)) return explicit;
    const legacy = String(evidence.id || "");
    return CITATION_ID_RE.test(legacy) ? legacy : "";
  }

  function evidenceLocator(evidence) {
    return String((evidence && evidence.id) || (evidence && evidence.citation_id) || "");
  }

  function buildCitationIndex(evidences) {
    const map = new Map();
    for (const evidence of evidences || []) {
      for (const fact of evidence.facts || []) {
        if (fact && fact.fact_id && !map.has(fact.fact_id)) map.set(fact.fact_id, evidence);
      }
      const citationId = citationIdOf(evidence);
      if (citationId && !map.has(citationId)) map.set(citationId, evidence);
    }
    return map;
  }

  function turnForCitation(id) {
    const match = /^E(\d+)-\d+$/.exec(String(id || ""));
    return match ? Number(match[1]) : null;
  }

  function turnOfMessage(message) {
    const value = Number(message && message.turn);
    if (Number.isInteger(value) && value > 0) return value;
    for (const evidence of (message && message.evidence) || []) {
      const turn = turnForCitation(citationIdOf(evidence));
      if (turn) return turn;
    }
    return null;
  }

  function evidenceTurnEntry(turn) {
    if (!turn) return null;
    return state.evidenceTurns.find((item) => item.turn === turn) || null;
  }

  function citationCounts(content) {
    const counts = {};
    const pattern = /[\[（(〔](E\d+-\d+)[\]）)〕]/g;
    let match = pattern.exec(String(content || ""));
    while (match) {
      counts[match[1]] = (counts[match[1]] || 0) + 1;
      match = pattern.exec(String(content || ""));
    }
    return counts;
  }

  function dedupeEvidence(evidenceList) {
    const seen = new Set();
    const items = [];
    for (const evidence of evidenceList || []) {
      const key = citationIdOf(evidence) || evidence.id || "";
      if (!key || seen.has(key)) continue;
      seen.add(key);
      items.push(evidence);
    }
    return items;
  }

  function collectEvidenceTurns(messages) {
    const turns = [];
    let question = "";
    for (const message of messages || []) {
      if (!message) continue;
      if (message.role === "user") {
        question = String(message.content || "").replace(/\s+/g, " ").trim();
        continue;
      }
      if (message.role !== "assistant") continue;
      const evidence = dedupeEvidence(message.evidence);
      if (!evidence.length) continue;
      const turn = turnOfMessage(message);
      if (!turn) continue;
      turns.push({
        turn,
        evidence,
        counts: citationCounts(message.content),
        hint: question.slice(0, 28),
        messageId: message.id || "",
      });
    }
    return turns.sort((left, right) => left.turn - right.turn);
  }

  function focusTurnQuestion(turn) {
    const number = Number(turn);
    if (!Number.isInteger(number) || number <= 0) return;
    const assistant = document.querySelector('#messages article.assistant[data-turn="' + number + '"]');
    if (!assistant) return;
    let target = assistant.previousElementSibling;
    while (target && !target.classList.contains("user")) target = target.previousElementSibling;
    if (!target) target = assistant;
    target.scrollIntoView({ block: "center", behavior: "smooth" });
  }

  function focusCitation(citationId) {
    const turn = turnForCitation(citationId);
    if (!turn) return;
    const group = document.querySelector('#evidenceList .evidence-group[data-turn="' + turn + '"]');
    const card = group && group.querySelector('[data-citation-id="' + citationId + '"]');
    if (!card) return;
    group.open = true;
    state.openTurns[turn] = true;
    requestAnimationFrame(() => {
      card.scrollIntoView({ block: "center", behavior: "smooth" });
      card.classList.remove("fact-flash", "is-focused");
      void card.offsetWidth;
      card.classList.add("fact-flash", "is-focused");
      window.setTimeout(() => card.classList.remove("is-focused"), 1800);
    });
  }

  function questionHint() {
    for (let index = state.messages.length - 1; index >= 0; index -= 1) {
      const message = state.messages[index];
      if (message && message.role === "user") {
        return String(message.content || "").replace(/\s+/g, " ").trim().slice(0, 28);
      }
    }
    return "";
  }

  function registerLiveEvidence(current, evidence) {
    const turn = turnForCitation(citationIdOf(evidence));
    if (!turn) return;
    let entry = evidenceTurnEntry(turn);
    if (!entry) {
      entry = { turn, evidence: [], counts: {}, hint: questionHint(), messageId: "" };
      state.evidenceTurns.push(entry);
      state.evidenceTurns.sort((left, right) => left.turn - right.turn);
    }
    if (current && current.id) entry.messageId = current.id;
    const key = citationIdOf(evidence) || evidence.id || "";
    if (key && !entry.evidence.some((item) => (citationIdOf(item) || item.id || "") === key)) {
      entry.evidence.push(evidence);
    }
    if (current) current.evidence = entry.evidence.slice();
    state.liveTurn = turn;
    renderEvidencePanel();
    if (current && current.view && current.view.row) current.view.row.dataset.turn = String(turn);
  }

  function refreshLiveCounts(current) {
    const entry = evidenceTurnEntry(state.liveTurn);
    if (entry && current) entry.counts = citationCounts(current.content);
    renderEvidencePanel();
  }
  function sourceInfoOf(evidence, fallbackId) {
    const info = channelInfo(evidence);
    if (!evidence) {
      return { key: "missing:" + String(fallbackId || ""), name: info.label, cls: info.cls };
    }
    const name = String(evidence.source_name || info.label || "\u672a\u77e5\u6765\u6e90");
    const key = String(evidence.source_key || ((evidence.channel || "unknown") + ":" + name));
    return { key, name, cls: info.cls };
  }

  function appendCitationPill(node, raw, ids, source) {
    const primary = String((ids && ids[0]) || "");
    const pill = document.createElement("button");
    pill.type = "button";
    pill.className = "citation-pill " + source.cls;
    pill.dataset.sourceId = primary;
    pill.dataset.raw = raw;
    pill.dataset.sourceKey = source.key;
    const suffix = ids && ids.length > 1 ? "\uff08\u5171 " + ids.length + " \u6761\u5f15\u7528\uff09" : "";
    pill.title = "\u67e5\u770b\u6765\u6e90 " + source.name + suffix + " " + raw;
    pill.textContent = source.name;
    pill.addEventListener("click", () => focusCitation(primary));
    node.appendChild(pill);
  }

  function extractCitations(text, citationIndex) {
    const raw = String(text || "");
    const index = citationIndex || new Map();
    const tokenPattern = /[\[（(〔](E\d+-\d+)[\]）)〕]/g;
    const blockPattern = /[\[（(〔]E\d+-\d+[\]）)〕](?:[ \t]*[，,、;；]?[ \t]*(?:以及|和|与)?[ \t]*[\[（(〔]E\d+-\d+[\]）)〕])*/g;
    const seen = new Set();
    const sources = new Map();
    let token = tokenPattern.exec(raw);
    while (token) {
      const id = token[1];
      if (!seen.has(id)) {
        seen.add(id);
        const source = sourceInfoOf(index.get(id), id);
        if (!sources.has(source.key)) {
          sources.set(source.key, { source, ids: [], raws: [] });
        }
        const group = sources.get(source.key);
        group.ids.push(id);
        group.raws.push(token[0]);
      }
      token = tokenPattern.exec(raw);
    }
    let textOnly = raw.replace(blockPattern, "");
    if (seen.size) {
      textOnly = textOnly.replace(/[ \t]+([，,。；;：:！？!?、])/g, "$1");
      textOnly = textOnly.replace(/[ \t]{2,}/g, " ");
      textOnly = textOnly.trim();
    }
    return { text: textOnly, groups: Array.from(sources.values()) };
  }

  function appendCitationPills(node, groups) {
    if (!groups || !groups.length) return;
    const wrap = document.createElement("span");
    wrap.className = "answer-citations";
    for (const group of groups) {
      appendCitationPill(wrap, group.raws.join(""), group.ids, group.source);
    }
    node.appendChild(wrap);
  }

  const MD_UL_RE = /^\s*[-*+]\s+/;
  const MD_OL_RE = /^\s*([0-9]{1,2})[.)]\s+/;
  const LEGACY_LIST_RE = /^\s*(?:[0-9]{1,2}、|(?:[（(][0-9]{1,2}[）)]|[一二三四五六七八九十]+、))\s*/;
  const FENCE_RE = /^\s*```/;

  function appendInlineMarkdown(node, text) {
    const value = String(text || "");
    const pattern = /`([^`\n]*)`|\*\*([^*\n]*)\*\*|\*([^*\n]*)\*/g;
    let last = 0;
    let match = pattern.exec(value);
    while (match) {
      if (match.index > last) {
        node.appendChild(document.createTextNode(value.slice(last, match.index)));
      }
      if (match[1] !== undefined) {
        const code = document.createElement("code");
        code.className = "answer-code";
        code.textContent = match[1];
        node.appendChild(code);
      } else if (match[2] !== undefined) {
        const strong = document.createElement("strong");
        strong.textContent = match[2];
        node.appendChild(strong);
      } else {
        const em = document.createElement("em");
        em.textContent = match[3];
        node.appendChild(em);
      }
      last = match.index + match[0].length;
      match = pattern.exec(value);
    }
    if (last < value.length) {
      node.appendChild(document.createTextNode(value.slice(last)));
    }
  }

  function appendCitedText(node, text, citationIndex) {
    const extracted = extractCitations(text, citationIndex);
    if (extracted.text) appendInlineMarkdown(node, extracted.text);
    appendCitationPills(node, extracted.groups);
  }

  function appendPlainCitedText(node, text, citationIndex) {
    const extracted = extractCitations(text, citationIndex);
    if (extracted.text) node.appendChild(document.createTextNode(extracted.text));
    appendCitationPills(node, extracted.groups);
  }

  function parseMarkdownBlocks(text) {
    const normalized = String(text || "")
      .replace(/\r\n?/g, "\n")
      .replace(
        /([。；;！？!?])\s*(?=(?:[0-9]{1,2}[.、)）](?![0-9])|[（(][0-9]{1,2}[）)]|[一二三四五六七八九十]+、)\s*)/g,
        "$1\n",
      );
    const lines = normalized.split("\n");
    const blocks = [];
    let index = 0;
    while (index < lines.length) {
      const line = lines[index];
      const trimmed = line.trim();
      if (!trimmed) {
        index += 1;
        continue;
      }
      if (FENCE_RE.test(line)) {
        index += 1;
        const plain = [];
        while (index < lines.length && !FENCE_RE.test(lines[index])) {
          if (lines[index].trim()) plain.push(lines[index].trim());
          index += 1;
        }
        if (index < lines.length) index += 1;
        if (plain.length) blocks.push({ type: "plain", text: plain.join("\n") });
        continue;
      }
      const heading = /^(#{1,6})\s+(.*)$/.exec(trimmed);
      if (heading) {
        blocks.push({ type: "heading", text: heading[2].trim() });
        index += 1;
        continue;
      }
      if (/^>\s?/.test(trimmed)) {
        const quotes = [];
        while (index < lines.length && /^\s*>\s?/.test(lines[index])) {
          const quoted = lines[index].replace(/^\s*>\s?/, "").trim();
          if (quoted) quotes.push(quoted);
          index += 1;
        }
        if (quotes.length) blocks.push({ type: "quote", lines: quotes });
        continue;
      }
      if (MD_UL_RE.test(line)) {
        const items = [];
        while (index < lines.length && MD_UL_RE.test(lines[index])) {
          items.push(lines[index].replace(MD_UL_RE, "").trim());
          index += 1;
        }
        blocks.push({ type: "ul", items });
        continue;
      }
      if (MD_OL_RE.test(line)) {
        const startMatch = MD_OL_RE.exec(line);
        const start = Number(startMatch[1]) || 1;
        const items = [];
        while (index < lines.length) {
          const match = MD_OL_RE.exec(lines[index]);
          if (!match) break;
          items.push(lines[index].replace(MD_OL_RE, "").trim());
          index += 1;
        }
        blocks.push({ type: "ol", start, items });
        continue;
      }
      if (LEGACY_LIST_RE.test(trimmed)) {
        blocks.push({ type: "legacy-item", text: trimmed });
        index += 1;
        continue;
      }
      if (SUBHEAD_RE.test(trimmed)) {
        blocks.push({ type: "heading", text: trimmed.replace(/：$/, "") });
        index += 1;
        continue;
      }
      const paragraph = [];
      while (index < lines.length) {
        const current = lines[index];
        const currentTrimmed = current.trim();
        if (!currentTrimmed) break;
        if (FENCE_RE.test(current)) break;
        if (/^(#{1,6})\s+/.test(currentTrimmed)) break;
        if (/^>\s?/.test(currentTrimmed)) break;
        if (MD_UL_RE.test(current) || MD_OL_RE.test(current)) break;
        if (LEGACY_LIST_RE.test(currentTrimmed)) break;
        if (SUBHEAD_RE.test(currentTrimmed)) break;
        paragraph.push(currentTrimmed);
        index += 1;
      }
      blocks.push({ type: "paragraph", text: paragraph.join("\n") });
    }
    return blocks;
  }

  function appendMarkdown(container, text, citationIndex) {
    for (const block of parseMarkdownBlocks(text)) {
      if (block.type === "ul" || block.type === "ol") {
        const list = document.createElement(block.type === "ul" ? "ul" : "ol");
        list.className = "answer-list";
        if (block.type === "ol" && block.start > 1) list.start = block.start;
        for (const itemText of block.items) {
          const item = document.createElement("li");
          appendCitedText(item, itemText, citationIndex);
          list.appendChild(item);
        }
        container.appendChild(list);
        continue;
      }
      if (block.type === "quote") {
        const quote = document.createElement("blockquote");
        quote.className = "answer-quote";
        for (const quoteText of block.lines) {
          const para = document.createElement("p");
          para.className = "answer-paragraph";
          appendCitedText(para, quoteText, citationIndex);
          quote.appendChild(para);
        }
        container.appendChild(quote);
        continue;
      }
      if (block.type === "heading") {
        const head = document.createElement("h4");
        head.className = "answer-subhead";
        appendCitedText(head, block.text, citationIndex);
        container.appendChild(head);
        continue;
      }
      const para = document.createElement("p");
      para.className = block.type === "legacy-item"
        ? "answer-paragraph answer-list-item"
        : "answer-paragraph";
      if (block.type === "plain") appendPlainCitedText(para, block.text, citationIndex);
      else appendCitedText(para, block.text, citationIndex);
      container.appendChild(para);
    }
  }

  function renderAnswer(textNode, content, evidences, meta) {
    if (!textNode) return;
    const text = String(content || "");
    textNode.classList.remove("answer-empty");
    textNode.classList.add("answer-text");
    textNode.replaceChildren();
    const sections = parseAnswerSections(text);
    const citationIndex = buildCitationIndex(evidences);
    if (!sections) {
      appendMarkdown(textNode, text, citationIndex);
      return;
    }
    for (const section of ANSWER_SECTIONS) {
      const block = document.createElement("section");
      block.className = "answer-section answer-" + section.key;
      const label = document.createElement("div");
      label.className = "answer-label";
      label.textContent = section.label;
      block.appendChild(label);
      const value = sections[section.key];
      appendMarkdown(block, value, citationIndex);
      textNode.appendChild(block);
    }
  }

  function buildEvidenceCard(evidence, citeCount) {
    const card = document.createElement("article");
    card.className = "evidence-card";
    card.dataset.evidenceId = evidence.id || "";
    card.dataset.citationId = citationIdOf(evidence);
    const head = document.createElement("div");
    head.className = "evidence-head";
    const id = document.createElement("span");
    id.className = "evidence-id";
    id.textContent = citationIdOf(evidence) || evidence.id || ("E" + (evidence.seq || ""));
    const tool = document.createElement("span");
    tool.className = "evidence-tool";
    tool.textContent = evidence.tool || evidence.server || "unknown";
    tool.title = tool.textContent;
    const quality = document.createElement("span");
    quality.className = "evidence-quality";
    const q = Number(evidence.parse_quality);
    quality.textContent = Number.isFinite(q) ? Math.round(q * 100) + "%" : "";
    const info = channelInfo(evidence);
    const badge = document.createElement("span");
    badge.className = "channel-badge " + info.cls;
    badge.textContent = info.label;
    head.append(id, badge, tool);
    if (Number(citeCount) > 1) {
      const refs = document.createElement("span");
      refs.className = "evidence-ref-count";
      refs.textContent = "引用 " + citeCount + " 次";
      head.appendChild(refs);
    }
    head.appendChild(quality);

    const meta = document.createElement("div");
    meta.className = "evidence-meta";
    const bits = [];
    if (info.kindLabel) bits.push(info.kindLabel);
    if (evidence.as_of_label) bits.push(evidence.as_of_label);
    else if (evidence.fetched_at) bits.push("取数 " + formatTime(evidence.fetched_at));
    if (evidence.query_text) bits.push(evidence.query_text.slice(0, 48));
    meta.textContent = bits.join(" · ");
    card.append(head, meta);

    const sourceItems = Array.isArray(evidence.source_items) ? evidence.source_items : [];
    if (sourceItems.length) {
      const sourceList = document.createElement("div");
      sourceList.className = "source-items";
      for (const item of sourceItems.slice(0, 6)) {
        const row = document.createElement(item.url ? "a" : "div");
        row.className = "source-item";
        if (item.url) {
          row.href = item.url;
          row.target = "_blank";
          row.rel = "noreferrer noopener";
        }
        const title = document.createElement("span");
        title.className = "source-item-title";
        title.textContent = item.title || item.url || "未命名来源";
        row.appendChild(title);
        const subText = [item.site || "", item.published_at || ""].filter(Boolean).join(" · ");
        if (subText) {
          const sub = document.createElement("span");
          sub.className = "source-item-meta";
          sub.textContent = subText;
          row.appendChild(sub);
        }
        sourceList.appendChild(row);
      }
      card.appendChild(sourceList);
    } else if (evidence.source_title || evidence.source_url) {
      const row = document.createElement(evidence.source_url ? "a" : "div");
      row.className = "source-item";
      if (evidence.source_url) {
        row.href = evidence.source_url;
        row.target = "_blank";
        row.rel = "noreferrer noopener";
      }
      const title = document.createElement("span");
      title.className = "source-item-title";
      title.textContent = evidence.source_title || evidence.source_url;
      row.appendChild(title);
      const subText = [evidence.source_publisher || "", evidence.source_published_at || ""]
        .filter(Boolean)
        .join(" · ");
      if (subText) {
        const sub = document.createElement("span");
        sub.className = "source-item-meta";
        sub.textContent = subText;
        row.appendChild(sub);
      }
      card.appendChild(row);
    }

    const facts = Array.isArray(evidence.facts) ? evidence.facts : [];
    if (facts.length) {
      const factList = document.createElement("div");
      factList.className = "fact-list";
      for (const fact of facts.slice(0, 10)) {
        const factRow = document.createElement("div");
        factRow.className = "fact-row";
        factRow.dataset.factId = fact.fact_id || "";
        const factId = document.createElement("span");
        factId.className = "fact-id";
        factId.textContent = fact.fact_id || "";
        const metric = document.createElement("span");
        metric.className = "fact-metric";
        metric.textContent = [fact.metric || "记录", fact.period].filter(Boolean).join(" · ");
        metric.title = metric.textContent;
        const value = document.createElement("span");
        value.className = "fact-value";
        value.textContent = String(fact.value == null ? "—" : fact.value) + (fact.unit && fact.unit !== "text" ? fact.unit : "");
        factRow.append(factId, metric, value);
        factList.appendChild(factRow);
      }
      const total = Number(evidence.facts_total || facts.length);
      if (total > 10) {
        const more = document.createElement("div");
        more.className = "fact-more";
        more.textContent = "另有 " + (total - 10) + " 条事实未展开";
        factList.appendChild(more);
      }
      card.appendChild(factList);
    } else if (
      !sourceItems.length &&
      !evidence.source_title &&
      !evidence.source_url &&
      evidence.raw_excerpt
    ) {
      const excerpt = document.createElement("div");
      excerpt.className = "evidence-excerpt";
      excerpt.textContent = "原文片段：" + String(evidence.raw_excerpt).slice(0, 240);
      card.appendChild(excerpt);
    }
    return card;
  }

  function renderEvidencePanel() {
    const list = $("#evidenceList");
    if (!list) return;
    const turns = state.evidenceTurns;
    const total = turns.reduce((sum, item) => sum + item.evidence.length, 0);
    setText($("#evidenceCount"), total ? total + " 条" : "0 条");
    list.replaceChildren();
    if (!turns.length) {
      const empty = document.createElement("div");
      empty.className = "evidence-empty";
      empty.textContent = "提问后，这里会按轮次列出证据。";
      list.appendChild(empty);
      return;
    }
    for (const entry of turns) {
      const group = document.createElement("details");
      group.className = "evidence-group";
      group.dataset.turn = String(entry.turn);
      group.open = Boolean(state.openTurns[entry.turn]);
      const summary = document.createElement("summary");
      summary.className = "evidence-group-summary";
      const title = document.createElement("span");
      title.className = "evidence-group-title";
      title.textContent = "第 " + entry.turn + " 轮";
      const count = document.createElement("span");
      count.className = "evidence-group-count";
      count.textContent = entry.evidence.length + " 条";
      const hint = document.createElement("span");
      hint.className = "evidence-group-hint";
      hint.textContent = entry.hint || "";
      hint.title = entry.hint || "";
      summary.append(title, count, hint);
      const body = document.createElement("div");
      body.className = "evidence-group-body";
      for (const evidence of entry.evidence) {
        body.appendChild(buildEvidenceCard(evidence, entry.counts[citationIdOf(evidence)] || 0));
      }
      summary.title = "定位到左侧第 " + entry.turn + " 轮提问";
      summary.addEventListener("click", () => focusTurnQuestion(entry.turn));
      group.append(summary, body);
      group.addEventListener("toggle", () => {
        if (group.open) state.openTurns[entry.turn] = true;
        else delete state.openTurns[entry.turn];
      });
      list.appendChild(group);
    }
  }
  function renderHistory() {
    const messages = $("#messages");
    if (messages) messages.replaceChildren();
    const empty = $("#emptyState");
    if (empty) empty.hidden = state.messages.length > 0;
    for (const message of state.messages) appendMessage(message);
    state.evidenceTurns = collectEvidenceTurns(state.messages);
    renderEvidencePanel();
    scrollBottom();
  }

  function clearConversationView() {
    if (state.streaming) return;
    state.pollToken += 1;
    stopResearchTimer();
    state.activeId = null;
    state.messages = [];
    state.evidenceTurns = [];
    state.openTurns = {};
    state.liveTurn = null;
    state.currentAssistant = null;
    const messages = $("#messages");
    if (messages) messages.replaceChildren();
    const empty = $("#emptyState");
    if (empty) empty.hidden = false;
    renderEvidencePanel();
    updateTitle("研究工作台");
    renderConversationList();
    hideError();
    setAgentStatus("准备就绪");
    const input = $("#questionInput");
    if (input) input.focus();
  }

  const FAILURE_STATUSES = new Set(["failed", "error", "cancelled"]);

  function isFailureStatus(status) {
    return FAILURE_STATUSES.has(String(status || ""));
  }

  function applyAgentEvent(eventName, data) {
    const current = state.currentAssistant;
    if (!current) return;
    const view = current.view;
    if (eventName === "meta") {
      if (data.conversation_id && !state.activeId) {
        state.activeId = data.conversation_id;
        renderConversationList();
      }
      if (data.message_id) {
        current.id = data.message_id;
        if (view && view.row) view.row.dataset.messageId = data.message_id;
      }
      current.meta = { ...(current.meta || {}), ...data };
      if (state.streaming && current.id && data.request_id && $("#sendButton")) {
        $("#sendButton").disabled = false;
        setText($("#sendLabel"), "取消");
      }
      if (Number(data.attempt) > 1) {
        current.content = "";
        current.evidence = [];
        if (state.liveTurn) {
          state.evidenceTurns = state.evidenceTurns.filter((item) => item.turn !== state.liveTurn);
          delete state.openTurns[state.liveTurn];
          state.liveTurn = null;
        }
        renderEvidencePanel();
        if (view) {
          view.textNode.textContent = "";
          view.textNode.classList.add("answer-empty");
          view.textNode.classList.remove("answer-text");
        }
        resetRunProgress(current);
        setAgentStatus("正在重试…");
      }
      return;
    }
    if (eventName === "plan") {
      if (data.mode === "agentscope_auto") {
        const allowed = Array.isArray(data.allowed) ? data.allowed.length : 0;
        setAgentStatus("Agent 自主选择工具" + (allowed ? " · 可用 " + allowed + " 个" : ""));
      } else {
        const tools = Array.isArray(data.tools) ? data.tools.map((item) => item.name).join("、") : "";
        setAgentStatus("已规划 · " + (data.intent || "unknown") + (tools ? " · " + tools : ""));
      }
      return;
    }
    if (eventName === "tool_start") {
      startRunProgressStep(current, data);
      setAgentStatus("正在取数 · " + progressLabelForTool(data.tool));
      return;
    }
    if (eventName === "tool_end") {
      const ok = data.status === "ok" || data.status === "success";
      finishRunProgressStep(current, data);
      setAgentStatus((ok ? "已取回" : "取数失败") + " · " + progressLabelForTool(data.tool) + " · " + formatMs(data.latency_ms));
      return;
    }
    if (eventName === "evidence") {
      const evidence = data && data.evidence;
      if (evidence) registerLiveEvidence(current, evidence);
      return;
    }
    if (eventName === "thinking") {
      // 推理模型先思考后出正文；这段不推 delta，只推思考进度，避免界面长时间无反应。
      const chars = Number((data && data.chars) || 0);
      if (data && data.active === false) {
        setRunProgressPhase(current, "正在组织答案…");
        return;
      }
      setRunProgressPhase(current, "模型正在思考… 已产出 " + formatNumber(chars) + " 字");
      setAgentStatus("模型正在思考…");
      return;
    }
    if (eventName === "delta") {
      setRunProgressPhase(current, "正在组织答案…");
      if (data && typeof data.text === "string") appendDelta(current, data.text);
      return;
    }
    if (eventName === "snapshot") {
      // 快照是全文：整体替换，不能追加（重连时可能与已渲染内容重叠）
      if (!data || typeof data.text !== "string") return;
      current.content = data.text;
      current.shown = data.text.length;
      current.typing = false;
      if (view) {
        if (data.text) {
          view.textNode.classList.remove("answer-empty");
          view.textNode.classList.add("answer-text");
          view.textNode.textContent = data.text;
        } else {
          view.textNode.classList.add("answer-empty");
          view.textNode.classList.remove("answer-text");
        }
      }
      setRunProgressPhase(current, "正在组织答案…");
      scrollBottom();
      return;
    }
    if (eventName === "run_detached") {
      // 服务端主动断开观战；任务仍在跑，前端改走消息级回放接口。
      const messageId = data && data.message_id;
      const lastSeq = Number((data && data.last_seq) || 0);
      setAgentStatus("仍在生成，可离开页面");
      if (messageId) resumeRunStream(messageId, lastSeq, current);
      return;
    }
    if (eventName === "delta_reset") {
      current.content = "";
      current.shown = 0;
      current.typing = false;
      if (view) {
        view.textNode.textContent = "";
        view.textNode.classList.add("answer-empty");
        view.textNode.classList.remove("answer-text");
      }
      return;
    }
    if (eventName === "verify") {
      current.meta = { ...(current.meta || {}), verify: data };
      setRunProgressPhase(current, "正在核对引用…");
      const label =
        data.removed_citations > 0
          ? "部分引用无法核实 · 已移除 " + data.removed_citations + " 条"
          : (data.passed ? "引用检查完成" : "部分信息待核实");
      if (view) setRowStatus(view, "running", label);
      return;
    }
    if (eventName === "usage") {
      current.meta = { ...(current.meta || {}), budget: data };
      setAgentStatus("已完成 · " + formatNumber(data.tools_used || 0) + " 个工具 · " + formatMs(data.elapsed_ms));
      return;
    }
    if (eventName === "done") {
      current.status = data.status || "done";
      if (isFailureStatus(current.status)) current.content = "";
      else if (typeof data.answer === "string") current.content = data.answer;
      stopResearchTimer();
      if (view) {
        renderAnswer(view.textNode, current.content, current.evidence, current.meta);
        refreshLiveCounts(current);
        renderVerifyLine(view, current);
      }
      finishRunProgress(current, current.status);
      if (view) setRowStatus(view, current.status, statusInfo(current.status, current.meta).label);
      setAgentStatus(
        current.status === "cancelled" ? "已取消" : isFailureStatus(current.status)
          ? "异常"
          : "完成 · " + statusInfo(current.status, current.meta).label
      );
      if (isFailureStatus(current.status)) {
        renderFailure(view, current);
      }
      return;
    }
    if (eventName === "error") {
      current.status = "failed";
      current.content = "";
      stopResearchTimer();
      finishRunProgress(current, "failed");
      if (view) setRowStatus(view, "failed");
      current.meta = {
        ...(current.meta || {}),
        error: data || { code: "EXECUTION_ERROR" },
      };
      renderFailure(view, current);
      setAgentStatus("异常");
      return;
    }
    if (eventName === "ping") {
      if (data && data.remaining_ms) setAgentStatus("仍在取数 · 剩余约 " + Math.ceil(data.remaining_ms / 1000) + " 秒");
    }
  }

  async function openConversation(id) {
    if (state.streaming || !id) return;
    state.pollToken += 1;
    const pollToken = state.pollToken;
    stopResearchTimer();
    hideError();
    state.activeId = id;
    renderConversationList();
    try {
      const data = await api("/api/v1/conversations/" + encodeURIComponent(id) + "/messages");
      state.messages = Array.isArray(data.items) ? data.items : [];
      state.openTurns = {};
      const conversation = data.conversation || {};
      updateTitle(conversation.title || "研究工作台", "会话记录 · " + state.messages.length + " 条消息");
      renderHistory();
      const pending = [...state.messages].reverse().find((item) => item.role === "assistant");
      if (pending && pending.id && (pending.status === "running" || pending.status === "queued")) {
        const resumed = await replayRun(pending.id, pending, pollToken);
        if (resumed) return;
        pollUntilSettled(id, pending.id, pending.created_at, pollToken);
      }
    } catch (error) {
      showError(error.message);
    }
  }

  async function replayRun(messageId, pending, pollToken) {
    const live = state.messages.find((item) => item.id === pending.id);
    if (!live) return false;
    // renderHistory 已建好节点，重新挂到 currentAssistant 上供 applyAgentEvent 消费。
    const row = document.querySelector('[data-message-id="' + CSS.escape(pending.id) + '"]');
    if (!row) return false;
    const textNode = row.querySelector(".answer-text, .answer-empty");
    const body = row.querySelector(".message-body");
    if (!textNode || !body) return false;
    // 历史渲染不建执行过程卡片，回放要补一个，否则 tool_start 无处可写。
    let progress = null;
    const existing = row.querySelector(".run-progress");
    if (existing) {
      progress = {
        details: existing,
        meta: existing.querySelector(".run-progress-meta"),
        body: existing.querySelector(".run-progress-body"),
        empty: existing.querySelector(".run-progress-empty"),
        hint: existing.querySelector(".run-progress-hint"),
        steps: [],
        phase: null,
        finished: false,
        timers: [],
      };
    } else {
      progress = createRunProgress();
      body.insertBefore(progress.details, body.firstChild);
    }
    state.currentAssistant = {
      ...pending,
      content: "",
      shown: 0,
      typing: false,
      evidence: pending.evidence || [],
      meta: pending.meta || {},
      view: { row, textNode, body, progress },
    };
    try {
      await streamChat(null, (eventName, data) => {
        if (pollToken !== state.pollToken) return;
        applyAgentEvent(eventName, data);
      }, {
        method: "GET",
        url: "/api/v1/messages/" + encodeURIComponent(messageId) + "/events?after_seq=0",
      });
      return true;
    } catch (error) {
      state.currentAssistant = null;
      return false;
    }
  }

  async function resumeRunStream(messageId, afterSeq, current) {
    // 服务端断开观战后接管：从 last_seq 续上，任务本身一直在 worker 里跑。
    if (!messageId || state.streaming) return;
    stopResearchTimer();
    try {
      await streamChat(null, (eventName, data) => {
        if (state.currentAssistant !== current) return;
        applyAgentEvent(eventName, data);
      }, {
        method: "GET",
        url: "/api/v1/messages/" + encodeURIComponent(messageId) + "/events?after_seq=" + afterSeq,
      });
    } catch (error) {
      // 续接失败就退回轮询，用户仍能看到最终结果
      if (current && current.id) {
        pollUntilSettled(state.activeId, current.id, current.created_at, state.pollToken);
      }
    }
  }

  function renderRetryAction(view, current) {
    if (!view || !view.body) return;
    if (view.body.querySelector(".answer-retry")) return;   // 幂等
    const button = document.createElement("button");
    button.type = "button";
    button.className = "answer-retry";
    button.textContent = "重试";
    button.addEventListener("click", () => {
      if (state.streaming || !current.id) return;
      retryMessage(current.id);
    });
    view.body.appendChild(button);
  }

  function renderFailure(view, current) {
    if (!current) return;
    if (view && view.textNode) {
      view.textNode.textContent = "";
      view.textNode.classList.remove("answer-text");
      view.textNode.classList.add("answer-empty");
    }
    renderRetryAction(view, current);
  }

  async function retryMessage(messageId) {
    if (!messageId || state.streaming) return;
    const index = state.messages.findIndex((item) => item.id === messageId && item.role === "assistant");
    if (index < 0) return;
    const original = state.messages[index];
    hideError();
    setBusy(true);
    renderHistory();
    const row = document.querySelector('[data-message-id="' + CSS.escape(messageId) + '"]');
    const body = row && row.querySelector(".message-body");
    if (!row || !body) {
      setBusy(false);
      showError("无法定位原消息，请刷新会话后重试。");
      return;
    }
    row.querySelectorAll(".answer-retry").forEach((node) => node.remove());
    const view = {
      row,
      body,
      textNode: body.querySelector(".answer-text, .answer-empty"),
      statusDotNode: row.querySelector(".status-dot"),
      statusLabelNode: row.querySelector(".message-status span:last-child"),
    };
    const current = { ...original, status: "running", evidence: [], view };
    state.currentAssistant = current;
    setRowStatus(view, "running", "正在重试");
    setAgentStatus("正在重新执行原任务…");
    applyAgentEvent("delta_reset", { reason: "user_retry" });
    resetRunProgress(current);
    let lastEventId = 0;
    let submissionUnknown = false;
    const handle = (eventName, data, eventId) => {
      if (state.currentAssistant !== current) return;
      if (Number.isInteger(eventId)) lastEventId = Math.max(lastEventId, eventId);
      applyAgentEvent(eventName, data);
    };
    const resume = async () => {
      if (!current.id) return;
      await streamChat(null, handle, {
        method: "GET",
        url: "/api/v1/messages/" + encodeURIComponent(current.id) + "/events?after_seq=" + lastEventId,
      });
    };
    try {
      const created = await api("/api/v1/messages/" + encodeURIComponent(messageId) + "/retry", {
        method: "POST",
      });
      current.id = created.message_id || messageId;
      current.meta = { ...(current.meta || {}), run_type: (current.meta || {}).run_type };
      if (created.conversation_id) state.activeId = created.conversation_id;
      if (created.submission_status === "unknown") {
        submissionUnknown = true;
        current.status = "queued";
        throw new Error("任务尚在恢复中，请稍后刷新。");
      }
      if (!created.stream_url) throw new Error(created.message || "任务尚在恢复中，请稍后刷新。");
      if ((current.meta || {}).run_type === "research") startResearchTimer(view, Date.now());
      await streamChat(null, handle, { method: "GET", url: created.stream_url });
      for (let attempt = 0; attempt < 20 && current.status === "running"; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, Math.min(1000 * (attempt + 1), 5000)));
        await resume();
      }
      if (current.status === "running") throw new Error("连接恢复失败，请刷新会话查看结果。");
    } catch (error) {
      if (submissionUnknown) {
        showError(error.message || "任务尚在恢复中");
        setAgentStatus("任务投递确认中");
      } else if (current.id && current.status === "running") {
        try {
          await resume();
        } catch (resumeError) {
          current.status = "failed";
          current.content = "";
        }
      } else {
        current.status = "failed";
        current.content = "";
      }
      if (current.status === "failed") {
        finishRunProgress(current, "failed");
        renderFailure(current.view, current);
        setAgentStatus("异常");
      }
    } finally {
      syncLiveAssistant(current);
      state.currentAssistant = null;
      renderHistory();
      setBusy(false);
      stopResearchTimer();
      try {
        await loadConversations();
      } catch (error) {
        showError(error.message);
      }
    }
  }

  async function pollUntilSettled(conversationId, messageId, _startedAt, pollToken) {
    const intervalMs = 3000;
    const maxMs = 10 * 60 * 1000;
    let elapsed = 0;
    const cancelled = () => pollToken !== state.pollToken || state.activeId !== conversationId || state.streaming;
    while (true) {
      if (cancelled() || elapsed > maxMs) return;
      await sleep(intervalMs);
      if (cancelled()) return;
      if (document.hidden) continue;
      elapsed += intervalMs;
      let data = null;
      try {
        data = await api("/api/v1/conversations/" + encodeURIComponent(conversationId) + "/messages");
      } catch (error) {
        continue;
      }
      if (cancelled()) return;
      const items = Array.isArray(data.items) ? data.items : [];
      const target = items.find((item) => item.id === messageId);
      if (target && (target.status === "running" || target.status === "queued")) continue;
      state.messages = items;
      const conversation = data.conversation || {};
      updateTitle(conversation.title || "研究工作台", "会话记录 · " + state.messages.length + " 条消息");
      renderHistory();
      try {
        await loadConversations();
      } catch (error) {
        /* 轮询收尾时列表刷新失败可忽略 */
      }
      return;
    }
  }

  function scrollBottom() {
    const panel = $("#conversationPanel");
    if (!panel) return;
    requestAnimationFrame(() => { panel.scrollTop = panel.scrollHeight; });
  }

  async function streamChat(payload, onEvent, options = {}) {
    const method = options.method || "POST";
    const url = options.url || "/api/v1/chat";
    const headers = { Accept: "text/event-stream", ...(options.headers || {}) };
    if (method !== "GET") headers["Content-Type"] = "application/json";
    let response;
    try {
      response = await fetch(url, {
        method,
        credentials: "same-origin",
        headers,
        body: method === "GET" ? undefined : JSON.stringify(payload),
      });
    } catch (error) {
      throw new Error("无法连接问答服务，请确认本地服务已启动。");
    }
    if (!response.ok) {
      if (response.status === 401) location.href = "/ui/login";
      let detail = null;
      try { detail = await response.json(); } catch (error) { detail = null; }
      const message = detail && (detail.message || (detail.detail && detail.detail.message)) || "提问失败 (" + response.status + ")";
      throw new Error(message);
    }
    if (!response.body) throw new Error("当前浏览器不支持流式响应。");

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    const emit = (block) => {
      let eventName = "message";
      let eventId = null;
      const dataLines = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("id:")) {
          const parsed = Number(line.slice(3).trim());
          if (Number.isInteger(parsed)) eventId = parsed;
        } else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (!dataLines.length) return;
      let data = null;
      try { data = JSON.parse(dataLines.join("\n")); } catch (error) { return; }
      onEvent(eventName, data, eventId);
    };

    while (true) {
      const result = await reader.read();
      if (result.done) break;
      buffer += decoder.decode(result.value, { stream: true });
      buffer = buffer.replace(/\r\n/g, "\n");
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const block = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        if (block.trim()) emit(block);
        boundary = buffer.indexOf("\n\n");
      }
    }
    buffer += decoder.decode();
    buffer = buffer.replace(/\r\n/g, "\n");
    if (buffer.trim()) emit(buffer);
  }

  function appendDelta(assistant, text) {
    if (!assistant || !assistant.view) return;
    if (!assistant.content) {
      assistant.view.textNode.classList.remove("answer-empty");
      assistant.view.textNode.classList.add("answer-text");
      assistant.view.textNode.textContent = "";
    }
    assistant.content += text;
    assistant.view.textNode.textContent = assistant.content;
    scrollBottom();
  }

  async function sendQuestion(rawQuestion) {
    const question = String(rawQuestion || "").trim().slice(0, 2000);
    if (!question || state.streaming) return;
    hideError();
    setBusy(true);
    state.currentAssistant = null;
    const input = $("#questionInput");
    if (input) input.value = "";
    if (input) input.style.height = "auto";

    const userMessage = { role: "user", content: question, status: "done", created_at: new Date().toISOString() };
    const assistant = {
      role: "assistant",
      content: "",
      status: "running",
      created_at: new Date().toISOString(),
      evidence: [],
      meta: {},
    };
    state.messages.push(userMessage, assistant);
    appendMessage(userMessage);
    const view = appendMessage(assistant, { live: true });
    state.currentAssistant = { ...assistant, view };
    setAgentStatus("Agent 正在分析并选择工具…");
    scrollBottom();

    let lastEventId = 0;
    const handle = (eventName, data, eventId) => {
      if (Number.isInteger(eventId)) lastEventId = Math.max(lastEventId, eventId);
      applyAgentEvent(eventName, data);
    };

    const resume = async () => {
      const current = state.currentAssistant;
      if (!current || !current.id) return false;
      await streamChat(null, handle, {
        method: "GET",
        url: "/api/v1/messages/" + encodeURIComponent(current.id) + "/events?after_seq=" + lastEventId,
      });
      return true;
    };

    try {
      if (state.mode === "research") {
        const created = await api("/api/v1/research", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            conversation_id: state.activeId,
            client_request_id: newRequestId(),
            message: question,
            mode: state.mode,
          }),
        });
        if (created.conversation_id && !state.activeId) {
          state.activeId = created.conversation_id;
          renderConversationList();
        }
        if (created.message_id) {
          state.currentAssistant.id = created.message_id;
          if (view && view.row) view.row.dataset.messageId = created.message_id;
        }
        setAgentStatus("已提交研究任务，正在处理…");
        startResearchTimer(view, Date.now());
        await streamChat(null, handle, { method: "GET", url: created.stream_url });
      } else {
        // 普通聊天也投队列：POST 返回的是 SSE（服务端观战 30 秒后断开）
        await streamChat(
          {
            conversation_id: state.activeId,
            client_request_id: newRequestId(),
            message: question,
            mode: "chat",
          },
          handle,
        );
      }
      let attempts = 0;
      while (state.currentAssistant && state.currentAssistant.status === "running" && state.currentAssistant.id && attempts < 20) {
        attempts += 1;
        await new Promise((resolve) => setTimeout(resolve, Math.min(1000 * attempts, 5000)));
        await resume();
      }
      if (state.currentAssistant && state.currentAssistant.status === "running") {
        state.currentAssistant.status = "failed";
        finishRunProgress(state.currentAssistant, "failed");
        setRowStatus(view, "failed");
        renderFailure(view, state.currentAssistant);
        setAgentStatus("异常");
      }
    } catch (error) {
      let recovered = false;
      if (state.currentAssistant && state.currentAssistant.status === "running" && state.currentAssistant.id) {
        try {
          recovered = await resume();
        } catch (resumeError) {
          recovered = false;
        }
      }
      if (!recovered) {
        state.currentAssistant.status = "failed";
        finishRunProgress(state.currentAssistant, "failed");
        setRowStatus(view, "failed");
        renderFailure(view, state.currentAssistant);
        setAgentStatus("异常");
      }
    } finally {
      stopResearchTimer();
      const live = state.currentAssistant;
      const keepLive = Boolean(live && live.id && live.view && live.status !== "running");
      if (keepLive) syncLiveAssistant(live);
      setBusy(false);
      try {
        await loadConversations();
        if (state.activeId && !keepLive) await openConversation(state.activeId);
      } catch (error) {
        showError(error.message);
      }
      const box = $("#questionInput");
      if (box) box.focus();
    }
  }

  async function initChat() {
    try {
      const me = await api("/api/v1/auth/me");
      applyUser(me);
    } catch (error) {
      return;
    }

    const logoutButton = $("#logoutButton");
    if (logoutButton) logoutButton.addEventListener("click", logout);
    const newButton = $("#newConversation");
    if (newButton) newButton.addEventListener("click", clearConversationView);

    const form = $("#questionForm");
    const input = $("#questionInput");
    const examples = $("#exampleList");

    const modeButtons = $$(".mode-option");
    const setMode = (mode) => {
      state.mode = mode === "research" ? "research" : "chat";
      for (const btn of modeButtons) {
        const active = btn.dataset.mode === state.mode;
        btn.setAttribute("aria-checked", String(active));
        btn.classList.toggle("is-active", active);
        btn.tabIndex = active ? 0 : -1;
      }
      if (!state.streaming) {
        const label = $("#sendLabel");
        if (label) label.textContent = state.mode === "research" ? "开始研究" : "发送";
      }
      const note = $("#researchNote");
      if (note) note.hidden = state.mode !== "research";
    };
    for (const btn of modeButtons) {
      btn.addEventListener("click", () => setMode(btn.dataset.mode));
    }
    const modeGroup = $(".composer-modes");
    if (modeGroup && modeButtons.length) {
      modeGroup.addEventListener("keydown", (event) => {
        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
        event.preventDefault();
        const focusedIndex = modeButtons.indexOf(document.activeElement);
        const baseIndex = focusedIndex === -1
          ? modeButtons.findIndex((btn) => btn.dataset.mode === state.mode)
          : focusedIndex;
        const step = event.key === "ArrowRight" ? 1 : -1;
        const nextIndex = (baseIndex + step + modeButtons.length) % modeButtons.length;
        const next = modeButtons[nextIndex];
        if (next) {
          setMode(next.dataset.mode);
          next.focus();
        }
      });
    }
    setMode(state.mode);

    if (examples) {
      examples.addEventListener("click", (event) => {
        const button = event.target.closest("[data-question]");
        if (!button || !input || state.streaming) return;
        input.value = button.dataset.question || "";
        input.focus();
        input.dispatchEvent(new Event("input"));
      });
    }
    if (input) {
      input.addEventListener("input", () => {
        input.style.height = "auto";
        input.style.height = Math.min(input.scrollHeight, 160) + "px";
      });
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
          event.preventDefault();
          if (form) form.requestSubmit();
        }
      });
    }
    if (form) {
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        if (state.streaming) {
          const current = state.currentAssistant;
          if (!current?.id || !current.meta?.request_id) return;
          const button = $("#sendButton");
          button.disabled = true;
          api("/api/v1/messages/" + encodeURIComponent(current.id) + "/cancel?request_id=" +
            encodeURIComponent(current.meta.request_id), { method: "POST" }).catch((error) => {
              if (state.currentAssistant === current && state.streaming) {
                button.disabled = false;
                showError(error.message);
              }
            });
          return;
        }
        if (input) sendQuestion(input.value);
      });
    }

    const note = $("#headNote");
    if (note) note.textContent = "EVIDENCE LEDGER · " + new Date().toLocaleDateString("zh-CN");
    try {
      await loadConversations();
      if (state.conversations.length) await openConversation(state.conversations[0].id);
    } catch (error) {
      showError(error.message);
    }
  }
  async function initUsage() {
    try {
      const me = await api("/api/v1/auth/me");
      applyUser(me);
    } catch (error) {
      return;
    }
    const logoutButton = $("#logoutButton");
    if (logoutButton) logoutButton.addEventListener("click", logout);
    try {
      const data = await api("/api/v1/usage?days=7");
      const today = data.today || {};
      setText($("#todayTools"), formatNumber(today.tool_calls || 0));
      setText($("#todayTokens"), formatNumber((today.prompt_tokens || 0) + (today.completion_tokens || 0)));
      setText($("#todayModels"), formatNumber(today.llm_calls || 0));
      setText($("#modelName"), data.model || "—");
      setText($("#usageSub"), "最近 7 天 · " + (data.model || "当前模型"));

      const rows = $("#usageRows");
      if (rows) {
        rows.replaceChildren();
        const items = Array.isArray(data.items) ? data.items : [];
        if (!items.length) {
          const tr = document.createElement("tr");
          const td = document.createElement("td");
          td.colSpan = 8;
          td.className = "empty-row";
          td.textContent = "暂无用量记录";
          tr.appendChild(td);
          rows.appendChild(tr);
        } else {
          for (const item of items) {
            const tr = document.createElement("tr");
            const cells = [
              item.day || "—",
              formatNumber(item.questions || 0),
              formatNumber(item.tool_calls || 0),
              formatNumber(item.llm_calls || 0),
              formatNumber(item.failed || 0),
              formatNumber(item.prompt_tokens || 0),
              formatNumber(item.completion_tokens || 0),
              formatMs(item.total_latency_ms || 0),
            ];
            for (const cell of cells) {
              const td = document.createElement("td");
              td.textContent = cell;
              tr.appendChild(td);
            }
            rows.appendChild(tr);
          }
        }
      }

      const limits = data.limits || {};
      const limitList = $("#limitList");
      if (limitList) {
        limitList.replaceChildren();
        const pairs = [
          ["每日提问", formatNumber(today.questions || 0) + " / " + formatNumber(limits.questions_per_day) + " 次"],
        ];
        for (const pair of pairs) {
          const item = document.createElement("div");
          item.className = "limit-item";
          const label = document.createElement("span");
          label.textContent = pair[0];
          const value = document.createElement("span");
          value.textContent = pair[1];
          item.append(label, value);
          limitList.appendChild(item);
        }
      }
    } catch (error) {
      showError(error.message);
    }
  }

  if (page === "login") initLogin();
  else if (page === "chat") initChat();
  else if (page === "usage") initUsage();
})();
