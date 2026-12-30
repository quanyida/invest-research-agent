(() => {
  "use strict";
  const md = window.markdownit({ html: false, breaks: true }).disable("image");

  // CommonMark treats a closing Chinese bracket followed by Han text as an open delimiter.
  md.inline.ruler.before("emphasis", "cjk_strong", (state, silent) => {
    if (!state.src.startsWith("**", state.pos)) return false;
    const match = /^\*\*([^*\n]+[）】》”])\*\*(?=\p{Script=Han})/u.exec(state.src.slice(state.pos));
    if (!match) return false;
    if (!silent) {
      state.push("strong_open", "strong", 1);
      state.push("text", "", 0).content = match[1];
      state.push("strong_close", "strong", -1);
    }
    state.pos += match[0].length;
    return true;
  });

  function webURL(value) {
    try {
      const url = new URL(value);
      if (/^https?:$/.test(url.protocol) && !url.username && !url.password) return url;
    } catch { /* malformed upstream URL */ }
    return null;
  }

  function link(url, title) {
    const a = document.createElement("a");
    a.href = url.href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = title;
    return a;
  }

  function markdown(text) {
    const template = document.createElement("template");
    template.innerHTML = md.render(text);
    // Only retain text formatting and validated links, never upstream attributes.
    for (const el of template.content.querySelectorAll("*")) {
      if (el.tagName === "A") {
        const url = webURL(el.getAttribute("href"));
        if (url) {
          const a = link(url, "");
          a.append(...el.childNodes);
          el.replaceWith(a);
        } else el.replaceWith(...el.childNodes);
      } else if (/^(H[1-6]|P|BR|HR|B|STRONG|EM|S|UL|OL|LI|PRE|CODE|BLOCKQUOTE|TABLE|THEAD|TBODY|TR|TH|TD)$/.test(el.tagName)) {
        for (const attr of [...el.attributes]) {
          if (el.tagName !== "OL" || attr.name !== "start") el.removeAttribute(attr.name);
        }
      } else el.remove();
    }
    return template.content;
  }

  function versionedSource(e) {
    return e.source_identity_version === 1 && typeof e.source_id === "string" && e.source_id &&
      ["file", "web", "api"].includes(e.source_type);
  }

  function validRef(value) {
    return typeof value === "string" && /^E\d+-\d+$/.test(value);
  }

  function documentSource(e, versioned) {
    const location = e.file_location;
    const located = location && typeof location === "object" && !Array.isArray(location) &&
      Boolean(segmentLocation(location));
    const documentId = e.document_id || e._file_reference;
    const hasDocumentId = typeof documentId === "string" && /^doc_[a-f0-9]{64}$/.test(documentId);
    const integrity = typeof e.file_sha256 === "string" && /^[a-f0-9]{64}$/i.test(e.file_sha256) &&
      Number.isInteger(e.file_version) && e.file_version > 0;
    const governed = e.channel === "mcp" && e.source_interface === "read_document";
    const url = webURL(e.source_document_url) || webURL(e.source_url);
    if (!(versioned && e.source_type === "file") &&
        !(governed && (located || e.presentation?.type === "document") &&
          (url || hasDocumentId))) return null;
    if (url) url.hash = "";
    // Legacy rows have no source ID. Do not collapse sources with unknown versions
    // on URL alone. A governed document ID is content-versioned by the platform.
    const origin = url?.href || (hasDocumentId && documentId);
    const identity = integrity ? [origin, e.file_sha256.toLowerCase(), e.file_version]
      : hasDocumentId ? [origin, documentId] : [origin, e.citation_id || e.id];
    const key = versioned ? "source:" + e.source_id : JSON.stringify(["document", ...identity]);
    if (!url && !located) return null;
    const page = location?.page;
    const target = url && Number.isInteger(page) && page > 0 ? new URL(url.href) : null;
    if (target) target.hash = "page=" + page;
    return {key, url, target: target || webURL(e.source_url) || url, location: segmentLocation(location)};
  }

  function platformTable(e) {
    return e.channel === "mcp" && e.source_kind === "structured" &&
      String(e.source_provider || "").toLowerCase() === "akshare" &&
      /^[a-z][a-z0-9_]{1,127}$/.test(e.source_interface || "") && e.presentation?.type === "table";
  }

  function evidenceURL(e, item, file) {
    // Old persisted/live event rows may still carry an official-doc example.
    // Don't let source_items or a stale URL bypass the verified query-link marker.
    if (!file && e.channel === "mcp" && e.source_kind === "structured" &&
        String(e.source_provider || "").toLowerCase() === "akshare" && e.source_interface !== "read_document") {
      return e.source_link_kind === "query_subject" ? webURL(e.source_url) : null;
    }
    return file?.target || webURL(item.url || e.source_url);
  }

  function publicEvidence(e, versioned, file = documentSource(e, versioned), table = platformTable(e)) {
    if (["memory", "internal"].includes(e.source_kind) || ["memory", "internal"].includes(e.channel)) return false;
    if (e.empty_result || e.error_code || (e.status && !["ok", "success"].includes(e.status))) return false;
    return Boolean(file || table || (versioned && e.source_type === "api") ||
      (e.channel === "web" && e.source_kind !== "api"));
  }

  function sourceTitle(value, fallback = "") {
    const title = String(value || fallback);
    return /^AKTools\s*\//i.test(title) ? "公开市场数据" : title;
  }

  function segmentLocation(location) {
    if (!location || typeof location !== "object") return "";
    if (location.page) return "PDF 第 " + location.page + " 页";
    if (location.slide) return "幻灯片 " + location.slide;
    if (location.sheet) return [location.sheet, location.cells || location.range].filter(Boolean).join(" · ");
    if (location.paragraph) return "段落 " + location.paragraph;
    if (location.line) return "第 " + location.line + (location.end_line && location.end_line !== location.line
      ? "–" + location.end_line : "") + " 行";
    return "";
  }

  function sourceIndex(evidence) {
    const sources = new Map(), ids = new Map();
    for (const e of evidence) {
      if (!e || typeof e !== "object") continue;
      const id = e.citation_id || e.id;
      if (!validRef(id)) continue;
      const versioned = versionedSource(e);
      const file = documentSource(e, versioned), table = platformTable(e);
      if (!publicEvidence(e, versioned, file, table)) continue;
      const items = Array.isArray(e.source_items) && e.source_items.length ? e.source_items : [{}];
      for (const item of items) {
        if (!item || typeof item !== "object") continue;
        const url = evidenceURL(e, item, file);
        if (!url && !file && !table && !(versioned && e.source_type === "api")) continue;
        const key = file?.key || (versioned ? "source:" + e.source_id
          : table ? "investment-data:" + id : "url:" + url.href);
        if (!sources.has(key)) sources.set(key, {
          key, url: file ? file.url : url, segments: new Map(), used: new Set(),
        });
        const source = sources.get(key);
        source.url ||= file ? file.url : url;
        source.title ||= sourceTitle(e.source_document_title || item.title || e.source_title,
          e.source_name || e.source_provider);
        source.date ||= String(item.published_at || e.source_published_at || "").replace(/^(\d{4}-\d\d-\d\d)T.*$/, "$1");
        const excerpt = item.snippet || e.raw_excerpt || "";
        const presentation = e.presentation?.type === "article" && item.snippet
          ? {...e.presentation, title: item.title || e.presentation.title, text: item.snippet}
          : e.presentation;
        const legacyApi = e.source_type === "api" || /^AKTools\s*\//i.test(String(e.source_title || ""));
        const segmentKey = id + "\n" + (url?.href || "");
        if (!source.segments.has(segmentKey)) {
          source.segments.set(segmentKey, {
            source, id, url, excerpt, presentation, legacyApi, detail: Boolean(file || versioned || table), location: file?.location || "",
          });
        }
        const segment = source.segments.get(segmentKey);
        for (const ref of [id, ...(Array.isArray(e.facts) ? e.facts.map(f => f?.fact_id) : [])]) {
          if (!validRef(ref)) continue;
          if (!ids.has(ref)) ids.set(ref, new Map());
          ids.get(ref).set(segment, {excerpt, presentation, legacyApi});
        }
      }
    }
    return {ids};
  }

  // Research stages resolve only existing, citation-safe evidence; never parse upstream HTML.
  window.researchEvidenceLinks = (ref, evidence) => {
    const links = [];
    const seen = new Set();
    for (const e of evidence) {
      if (!e || typeof e !== "object") continue;
      const versioned = versionedSource(e);
      const file = documentSource(e, versioned);
      if ((e.citation_id || e.id) !== ref || !publicEvidence(e, versioned, file)) continue;
      for (const item of e.source_items?.length ? e.source_items : [{}]) {
        const url = evidenceURL(e, item, file);
        const title = sourceTitle(item.title || e.source_document_title || e.source_title, url?.hostname || "已取得的资料");
        const page = url?.hash.match(/^#page=([1-9]\d*)$/)?.[1];
        const key = url?.href || title;
        if (seen.has(key)) continue;
        seen.add(key);
        const date = String(item.published_at || e.source_published_at || "").match(/^\d{4}-\d\d-\d\d/)?.[0];
        const location = file?.location || "";
        const label = [title, location || (page && !title.includes("第 " + page + " 页") ? "第 " + page + " 页" : ""), date, ref].filter(Boolean).join(" · ");
        if (url) links.push(link(url, label));
        else {
          const span = document.createElement("span");
          span.textContent = label;
          links.push(span);
        }
      }
    }
    return links;
  };

  function sourceLink(source) {
    const row = document.createElement("div");
    row.className = "source-row";
    const meta = document.createElement("small");
    meta.textContent = [source.url?.hostname, source.date].filter(Boolean).join(" · ");
    const title = source.title || source.url?.hostname || "已取得的资料";
    row.append(source.number + ". ", source.url ? link(source.url, title) : title, meta);
    return row;
  }

  function evidenceContent(p, excerpt, legacyApi) {
    p = p && typeof p === "object" ? p : {};
    const panel = document.createElement("div");
    panel.className = "evidence-content";
    const meta = document.createElement("div");
    meta.className = "evidence-metadata";
    for (const [label, value] of [["提供方", p.provider], ["接口", p.interface], ["获取时间", p.fetched_at]]) {
      if (typeof value !== "string" || !value) continue;
      const span = document.createElement("span");
      span.textContent = label + "：" + value;
      meta.append(span);
    }
    if (meta.children.length) panel.append(meta);
    if (p.type === "table" && Array.isArray(p.columns) && p.columns.length && Array.isArray(p.rows)) {
      const viewport = document.createElement("div");
      viewport.className = "evidence-table-scroll";
      viewport.tabIndex = 0;
      viewport.setAttribute("role", "region");
      viewport.setAttribute("aria-label", "证据数据表（可横向滚动）");
      const table = document.createElement("table");
      const headers = table.createTHead().insertRow();
      for (const column of p.columns) {
        const th = document.createElement("th");
        th.scope = "col";
        th.textContent = column.label || column.key;
        headers.append(th);
      }
      const rows = table.createTBody();
      for (const record of p.rows) if (Array.isArray(record)) {
        const row = rows.insertRow();
        p.columns.forEach((_, i) => { row.insertCell().textContent = record[i] == null ? "—" : String(record[i]); });
      }
      viewport.append(table);
      panel.append(viewport);
      const note = document.createElement("div");
      note.className = "evidence-table-note";
      const counts = ["展示 " + rows.rows.length + " 行"];
      if (Number.isInteger(p.returned_rows)) counts.push("本次返回 " + p.returned_rows + " 行");
      if (Number.isInteger(p.total_rows)) counts.push("来源共 " + p.total_rows + " 行");
      if (p.total_columns > p.columns.length) counts.push("展示 " + p.columns.length + " / " + p.total_columns + " 列");
      note.textContent = counts.join(" · ") + (p.truncated ? "（预览已截断）" : "");
      panel.append(note);
    } else if (p.type === "json" && typeof p.json === "string" && p.json) {
      const pre = document.createElement("pre");
      pre.textContent = p.json;
      panel.append(pre);
      if (p.truncated) {
        const note = document.createElement("div");
        note.className = "evidence-table-note";
        note.textContent = "预览已截断";
        panel.append(note);
      }
    } else {
      const text = typeof p.text === "string" ? p.text : String(excerpt || "");
      if (text) {
        const preview = document.createElement("p");
        preview.textContent = legacyApi && !p.type && /^\s*[\[{]/.test(text) ? "历史接口结果没有保存表格预览。"
          : p.type || text.length <= 260 ? text : text.slice(0, 260) + "…";
        panel.append(preview);
      }
    }
    return panel;
  }

  function evidenceSegment(segment) {
    const {id, url, excerpt, location, presentation, legacyApi} = segment;
    const row = document.createElement("div");
    row.className = "source-segment";
    const label = [id, location].filter(Boolean).join(" · ");
    row.append(url ? link(url, label) : label);
    if (presentation?.title) row.append(" · " + presentation.title);
    row.append(evidenceContent(presentation, excerpt, legacyApi));
    return row;
  }

  function pill(entries) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "citation-pill";
    button.textContent = [...new Set([...entries.keys()].map(s => (s.source || s).number))].join(", ");
    button.setAttribute("aria-label", "查看来源 " + button.textContent);
    button.onclick = () => {
      const popup = document.createElement("div");
      popup.popover = "auto";
      popup.className = "source-popup";
      const shown = new Set();
      for (const [entry, preview] of entries) {
        const source = entry.source;
        if (!shown.has(source)) popup.append(sourceLink(source));
        shown.add(source);
        if (entry.detail) popup.append(evidenceSegment(entry));
        else popup.append(evidenceContent(preview.presentation, preview.excerpt, preview.legacyApi));
      }
      popup.addEventListener("toggle", () => {
        if (!popup.matches(":popover-open")) popup.remove();
      });
      button.after(popup);
      popup.showPopover();
      const box = button.getBoundingClientRect();
      popup.style.left = Math.max(8, Math.min(box.left, innerWidth - popup.offsetWidth - 12)) + "px";
      popup.style.top = (box.bottom + popup.offsetHeight + 12 < innerHeight
        ? box.bottom + 6 : Math.max(8, box.top - popup.offsetHeight - 6)) + "px";
    };
    return button;
  }

  function citations(fragment, index) {
    const ordered = new Set();
    const walker = document.createTreeWalker(fragment, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (!node.parentElement?.closest("code, pre, a")) nodes.push(node);
    }
    for (const node of nodes) {
      const parts = [];
      let last = 0;
      for (const match of node.data.matchAll(/\[\s*(?:(?:fact_id|citation_id)\s*[:：]\s*)?(E\d+-\d+)\s*\]/g)) {
        parts.push(node.data.slice(last, match.index));
        const entries = index.ids.get(match[1]);
        if (entries) {
          for (const entry of entries.keys()) {
            const source = entry.source;
            ordered.add(source);
            source.number ||= ordered.size;
            source.used.add(entry);
          }
          parts.push(pill(entries));
        }
        last = match.index + match[0].length;
      }
      if (last) node.replaceWith(...parts, node.data.slice(last));
    }
    return [...ordered];
  }

  function renderSources(body, sources) {
    const old = body.querySelector(".answer-sources");
    const expanded = old?.querySelector("button")?.getAttribute("aria-expanded") === "true";
    const openGroups = new Set([...old?.querySelectorAll(".source-segments[open]") || []]
      .map(node => node.dataset.sourceGroup));
    old?.remove();
    if (!sources.length) return;
    const section = document.createElement("section");
    section.className = "answer-sources";
    const title = document.createElement("strong");
    title.textContent = "参考来源 · " + sources.length;
    section.append(title);
    const rows = sources.map(source => {
      const row = sourceLink(source);
      const label = document.createElement("span");
      label.textContent = "正文已引用";
      label.className = "cited";
      row.append(label);
      const usedSegments = [...source.used].filter(segment => segment.detail);
      if (usedSegments.length) {
        const details = document.createElement("details");
        details.className = "source-segments";
        details.dataset.sourceGroup = source.key;
        details.open = openGroups.has(source.key);
        const summary = document.createElement("summary");
        summary.textContent = "证据片段 · " + usedSegments.length;
        details.append(summary);
        for (const segment of usedSegments) details.append(evidenceSegment(segment));
        row.append(details);
      }
      section.append(row);
      return row;
    });
    if (rows.length > 3) {
      const toggle = document.createElement("button");
      toggle.type = "button";
      function expand(open) {
        for (const row of rows.slice(3)) row.hidden = !open;
        toggle.textContent = open ? "收起来源" : "展开全部来源";
        toggle.setAttribute("aria-expanded", String(open));
      }
      toggle.onclick = () => expand(rows[3].hidden);
      expand(expanded);
      section.append(toggle);
    }
    body.insertBefore(section, body.querySelector(".message-actions, .answer-retry"));
  }

  window.renderAnswer = (node, content, evidence = []) => {
    const fragment = markdown(content || "");
    const sources = citations(fragment, sourceIndex(evidence));
    node.className = content ? "answer-text" : "answer-empty";
    node.replaceChildren(fragment);
    renderSources(node.parentElement, sources);
  };
})();
