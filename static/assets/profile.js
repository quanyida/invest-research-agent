/* 我的投资画像页面。
 *
 * 前端只负责"把服务端存的东西摆出来 + 让用户改"，不做任何推断。
 * 保存时按字段做 diff，只提交真正变化的字段，服务端据此生成变更事件。
 */
(() => {
  "use strict";

  const SCHEMA = [
    {
      key: "investment_basics",
      label: "投资基本属性",
      fields: [
        { key: "markets", label: "投资市场", type: "multi", options: [["A", "A股"], ["HK", "港股"], ["US", "美股"]] },
        { key: "experience", label: "投资经验", type: "single", options: [["novice", "新手"], ["intermediate", "有一定经验"], ["professional", "专业投资者"]] },
        { key: "investment_horizon", label: "投资期限", type: "single", options: [["short", "短期"], ["medium", "中期"], ["long", "长期"]] },
        { key: "asset_types", label: "主要资产", type: "multi", options: [["stock", "股票"], ["etf", "ETF"], ["bond", "债券"], ["fund", "基金"], ["option", "期权"]] },
      ],
    },
    {
      key: "investment_style",
      label: "投资风格与策略",
      fields: [
        { key: "styles", label: "投资风格", type: "multi", options: [["value", "价值"], ["growth", "成长"], ["trend", "趋势"], ["dividend", "红利"], ["quant", "量化"], ["contrarian", "逆向"]] },
        { key: "analysis_approach", label: "分析方式", type: "multi", options: [["fundamental", "基本面"], ["technical", "技术面"], ["quantitative", "量化"]] },
        { key: "portfolio_style", label: "组合方式", type: "single", options: [["concentrated", "集中"], ["balanced", "均衡"], ["diversified", "分散"]] },
        { key: "style_by_market", label: "分市场风格", type: "market_map", hint: "不同市场可以不同打法，例如 A 股做趋势、美股做价值" },
      ],
    },
    {
      key: "risk_preferences",
      label: "风险偏好",
      fields: [
        { key: "risk_tolerance", label: "风险承受", type: "single", options: [["low", "低"], ["medium", "中"], ["high", "高"]] },
        { key: "drawdown_tolerance", label: "可接受回撤", type: "text", placeholder: "如 20%" },
        { key: "volatility_tolerance", label: "波动容忍度", type: "single", options: [["low", "低"], ["medium", "中"], ["high", "高"]] },
        { key: "leverage_attitude", label: "对杠杆", type: "single", options: [["avoid", "回避"], ["cautious", "谨慎"], ["acceptable", "可接受"]] },
        { key: "capital_safety_priority", label: "本金安全", type: "single", options: [["high", "最重要"], ["medium", "一般"], ["low", "可为收益让步"]] },
      ],
    },
    {
      key: "research_preferences",
      label: "投资关注偏好",
      fields: [
        { key: "industries", label: "关注行业", type: "multi", allowCustom: true, options: [["AI", "人工智能"], ["semiconductor", "半导体"], ["new_energy", "新能源"], ["consumer", "消费"], ["healthcare", "医药"]] },
        { key: "markets", label: "重点市场", type: "multi", allowCustom: true, options: [["A", "A股"], ["HK", "港股"], ["US", "美股"]] },
        { key: "company_types", label: "偏好公司", type: "multi", allowCustom: true, options: [["leader", "龙头"], ["growth_small", "成长小盘"], ["turnaround", "困境反转"], ["dividend", "高分红"]] },
        { key: "financial_metrics", label: "重点指标", type: "multi", allowCustom: true, options: [["free_cash_flow", "自由现金流"], ["roic", "ROIC"], ["capex", "资本开支"], ["gross_margin", "毛利率"], ["revenue_growth", "营收增速"], ["debt_ratio", "资产负债率"]] },
        { key: "valuation_methods", label: "估值方法", type: "multi", allowCustom: true, options: [["dcf", "DCF"], ["pe", "PE"], ["ps", "PS"], ["pb", "PB"], ["ev_ebitda", "EV/EBITDA"]] },
      ],
    },
    {
      key: "interaction_preferences",
      label: "投研交互偏好",
      fields: [
        { key: "answer_style", label: "回答风格", type: "single", options: [["concise", "简洁"], ["detailed", "详细"]] },
        { key: "prefer_conclusion_first", label: "先给结论", type: "bool", hint: "结论放在推理前面" },
        { key: "prefer_data_charts", label: "要数据图表", type: "bool" },
        { key: "require_bull_bear_analysis", label: "要多空对比", type: "bool" },
        { key: "require_risk_disclosure", label: "要风险提示", type: "bool" },
      ],
    },
  ];

  const state = { profile: {}, version: 0, updatedAt: null, dirty: false };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  async function api(url, options = {}) {
    const response = await fetch(url, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    let payload = null;
    try { payload = await response.json(); } catch (err) { payload = null; }
    if (response.status === 401) {
      location.href = "/ui/login";
      throw new Error("未登录");
    }
    if (!response.ok) {
      const detail = payload && payload.detail;
      const message = (detail && (detail.message || detail.code))
        || (payload && payload.message)
        || ("请求失败 (" + response.status + ")");
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  function fieldOptions(field) {
    // 直接用 [value, label] 数组，避免 Map.forEach(value, key) 的签名差异
    return field.options || [];
  }

  function renderChip(group, value, labelText, active, onClick) {
    const chip = el("button", "chip", labelText);
    chip.type = "button";
    chip.dataset.value = value;
    chip.setAttribute("aria-pressed", active ? "true" : "false");
    chip.addEventListener("click", onClick);
    group.appendChild(chip);
    return chip;
  }

  function makeCustomChip(group, value, before) {
    const chip = renderChip(group, value, value, true, () => {});
    chip.classList.add("custom");
    chip.addEventListener("click", (e) => {
      e.stopPropagation();
      chip.remove();
      markDirty();
    });
    if (before && before.parentNode === group) group.insertBefore(chip, before);
    return chip;
  }

  function renderField(dimKey, field, current) {
    const row = el("div", "field-row");
    const label = el("div", "field-label");
    label.appendChild(document.createTextNode(field.label));
    if (field.hint) {
      const hint = el("div", "dim-meta", field.hint);
      hint.style.marginTop = "2px";
      label.appendChild(hint);
    }
    const body = el("div", "field-body");
    body.dataset.field = dimKey + "." + field.key;

    const opts = fieldOptions(field);

    if (field.type === "multi") {
      const selected = Array.isArray(current) ? [...current] : [];
      const known = new Set(opts.map(([value]) => value));
      opts.forEach(([value, text]) => {
        renderChip(body, value, text, selected.includes(value), (e) => {
          const chip = e.currentTarget;
          chip.setAttribute("aria-pressed", chip.getAttribute("aria-pressed") === "true" ? "false" : "true");
          markDirty();
        });
      });
      selected.filter((v) => !known.has(v)).forEach((value) => makeCustomChip(body, value));
      if (field.allowCustom) {
        const input = el("input", "chip-add");
        input.type = "text";
        input.placeholder = "＋ 自定义";
        input.maxLength = 48;
        input.addEventListener("keydown", (e) => {
          if (e.key !== "Enter") return;
          e.preventDefault();
          const value = input.value.trim();
          input.value = "";
          if (!value) return;
          if ($$(".chip", body).some((c) => c.dataset.value === value)) return;
          makeCustomChip(body, value, input);
          markDirty();
        });
        body.appendChild(input);
      }
    } else if (field.type === "single") {
      opts.forEach(([value, text]) => {
        renderChip(body, value, text, current === value, (e) => {
          const chip = e.currentTarget;
          const on = chip.getAttribute("aria-pressed") === "true";
          $$(".chip", body).forEach((c) => c.setAttribute("aria-pressed", "false"));
          if (!on) chip.setAttribute("aria-pressed", "true");
          markDirty();
        });
      });
    } else if (field.type === "bool") {
      const wrap = el("label", "toggle");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = current === true;
      input.addEventListener("change", markDirty);
      wrap.appendChild(input);
      wrap.appendChild(document.createTextNode("是"));
      body.appendChild(wrap);
    } else if (field.type === "text") {
      const input = el("input", "field-text");
      input.type = "text";
      input.value = current || "";
      input.placeholder = field.placeholder || "";
      input.maxLength = 48;
      input.addEventListener("input", markDirty);
      body.appendChild(input);
    } else if (field.type === "market_map") {
      const list = el("div", "market-map");
      const entries = current && typeof current === "object" ? Object.entries(current) : [];
      entries.forEach(([market, style]) => list.appendChild(renderMapRow(market, style)));
      const add = el("button", "btn btn-quiet", "＋ 添加一行");
      add.type = "button";
      add.style.alignSelf = "flex-start";
      add.style.padding = "2px 8px";
      add.addEventListener("click", () => {
        list.insertBefore(renderMapRow("", ""), add);
        markDirty();
      });
      list.appendChild(add);
      body.appendChild(list);
    }

    row.appendChild(label);
    row.appendChild(body);
    return row;
  }

  function renderMapRow(market, style) {
    const row = el("div", "map-row");
    const m = document.createElement("input");
    m.placeholder = "A / US";
    m.value = market || "";
    m.maxLength = 8;
    m.addEventListener("input", markDirty);
    const s = document.createElement("input");
    s.placeholder = "trend / value";
    s.value = style || "";
    s.maxLength = 24;
    s.addEventListener("input", markDirty);
    const remove = el("button", "map-remove", "×");
    remove.type = "button";
    remove.title = "删除这一行";
    remove.addEventListener("click", () => {
      row.remove();
      markDirty();
    });
    row.appendChild(m);
    row.appendChild(s);
    row.appendChild(remove);
    return row;
  }

  function hasValue(value) {
    if (value === null || value === undefined) return false;
    if (Array.isArray(value)) return value.length > 0;
    if (typeof value === "object") return Object.keys(value).length > 0;
    if (typeof value === "boolean") return true;
    return String(value).trim() !== "";
  }

  function renderDimensions() {
    const host = $("#dimensions");
    host.textContent = "";
    SCHEMA.forEach((dim) => {
      const card = el("section", "profile-dimension");
      const head = el("div", "dim-head");
      head.appendChild(el("h2", "dim-title", dim.label));
      const filled = dim.fields.filter((f) => hasValue((state.profile[dim.key] || {})[f.key])).length;
      head.appendChild(el("span", "dim-meta", filled + "/" + dim.fields.length));
      card.appendChild(head);
      dim.fields.forEach((field) => {
        card.appendChild(renderField(dim.key, field, (state.profile[dim.key] || {})[field.key]));
      });
      host.appendChild(card);
    });
  }

  function readField(dimKey, field) {
    const body = $('.field-body[data-field="' + dimKey + "." + field.key + '"]');
    if (!body) return undefined;
    if (field.type === "multi") {
      return $$('.chip[aria-pressed="true"]', body).map((c) => c.dataset.value);
    }
    if (field.type === "single") {
      const chip = $('.chip[aria-pressed="true"]', body);
      return chip ? chip.dataset.value : "";
    }
    if (field.type === "bool") {
      const input = $('input[type="checkbox"]', body);
      return input ? input.checked : false;
    }
    if (field.type === "text") {
      const input = $("input", body);
      return input ? input.value.trim() : "";
    }
    if (field.type === "market_map") {
      const out = {};
      $$(".map-row", body).forEach((row) => {
        const inputs = $$("input", row);
        const market = ((inputs[0] && inputs[0].value) || "").trim();
        const style = ((inputs[1] && inputs[1].value) || "").trim();
        if (market && style) out[market] = style;
      });
      return out;
    }
    return undefined;
  }

  function normalize(value) {
    if (value === null || value === undefined || value === "") return null;
    if (Array.isArray(value)) return value.length ? value : null;
    if (typeof value === "object") return Object.keys(value).length ? value : null;
    return value;
  }

  function buildPatch() {
    const patch = {};
    SCHEMA.forEach((dim) => {
      const fields = {};
      dim.fields.forEach((field) => {
        const next = normalize(readField(dim.key, field));
        const prev = normalize((state.profile[dim.key] || {})[field.key]);
        if (JSON.stringify(next) !== JSON.stringify(prev)) fields[field.key] = next;
      });
      if (Object.keys(fields).length) patch[dim.key] = fields;
    });
    return patch;
  }

  function markDirty() {
    state.dirty = true;
    $("#saveButton").textContent = "保存修改 •";
  }

  function showBanner(message, kind) {
    const banner = kind === "error" ? $("#errorBanner") : $("#saveHint");
    const other = kind === "error" ? $("#saveHint") : $("#errorBanner");
    other.hidden = true;
    banner.textContent = message;
    banner.hidden = false;
    if (kind !== "error") {
      clearTimeout(showBanner._timer);
      showBanner._timer = setTimeout(() => { banner.hidden = true; }, 4000);
    }
  }

  function formatTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    const pad = (n) => String(n).padStart(2, "0");
    return pad(d.getMonth() + 1) + "-" + pad(d.getDate()) + " " + pad(d.getHours()) + ":" + pad(d.getMinutes());
  }

  function renderVersion() {
    const parts = [];
    if (state.version) parts.push("v" + state.version);
    if (state.updatedAt) parts.push("上次更新 " + formatTime(state.updatedAt));
    $("#versionNote").textContent = parts.join(" · ");
  }

  async function load(silent) {
    try {
      const data = await api("/api/v1/profile");
      state.profile = data.profile || {};
      state.version = data.version || 0;
      state.updatedAt = data.updated_at;
      state.dirty = false;
      $("#saveButton").textContent = "保存修改";
      renderDimensions();
      renderVersion();
      if (!silent) await loadEvents();
    } catch (error) {
      showBanner(error.message, "error");
    }
  }

  async function save() {
    const patch = buildPatch();
    if (!Object.keys(patch).length) {
      showBanner("没有需要保存的修改。");
      return;
    }
    const btn = $("#saveButton");
    btn.disabled = true;
    try {
      await api("/api/v1/profile", {
        method: "PATCH",
        body: JSON.stringify({ patch: patch, expected_version: state.version }),
      });
      showBanner("已保存。下一轮对话会按新的画像回答。");
      await load();
    } catch (error) {
      if (error.status === 409) {
        showBanner("画像在别处被改过，已刷新为最新版本，请重新修改。", "error");
        await load();
      } else {
        showBanner(error.message, "error");
      }
    } finally {
      btn.disabled = false;
    }
  }

  const PATH_LABELS = {};
  SCHEMA.forEach((dim) => {
    dim.fields.forEach((field) => {
      PATH_LABELS[dim.key + "." + field.key] = dim.label + " · " + field.label;
    });
  });

  function describeValue(value) {
    if (value === null || value === undefined) return "（清空）";
    if (Array.isArray(value)) return value.length ? value.join("、") : "（清空）";
    if (typeof value === "object") {
      const entries = Object.entries(value);
      return entries.length ? entries.map(([k, v]) => k + ": " + v).join("、") : "（清空）";
    }
    if (typeof value === "boolean") return value ? "是" : "否";
    return String(value);
  }

  async function loadEvents() {
    try {
      const data = await api("/api/v1/profile/events?limit=20");
      const list = $("#eventList");
      list.textContent = "";
      const items = data.items || [];
      $("#eventCount").textContent = items.length ? "(" + items.length + ")" : "";
      if (!items.length) {
        list.appendChild(el("li", "", "还没有变更记录。"));
        return;
      }
      items.forEach((item) => {
        const li = el("li");
        li.appendChild(el("span", "event-time", formatTime(item.created_at)));
        li.appendChild(el("span", "event-path", PATH_LABELS[item.field_path] || item.field_path));
        li.appendChild(el("span", "event-value", describeValue(item.new_value)));
        list.appendChild(li);
      });
    } catch (error) {
      /* 变更记录是附加信息，失败不打扰 */
    }
  }

  async function init() {
    $("#saveButton").addEventListener("click", save);
    window.addEventListener("beforeunload", (e) => {
      if (!state.dirty) return;
      e.preventDefault();
      e.returnValue = "";
    });
    try {
      const me = await api("/api/v1/auth/me");
      $("#userEmail").textContent = me.user.email;
      $("#userTenant").textContent = me.tenant.name;
    } catch (error) {
      return;
    }
    await load();
  }

  init();
})();
