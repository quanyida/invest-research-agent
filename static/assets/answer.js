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

  function sourceIndex(evidence) {
    const urls = new Map(), ids = new Map();
    for (const e of evidence) {
      if (e.channel !== "web" || ["memory", "api", "internal"].includes(e.source_kind)) continue;
      if (e.empty_result || e.error_code || (e.status && !["ok", "success"].includes(e.status))) continue;
      for (const item of e.source_items?.length ? e.source_items : [{}]) {
        const url = webURL(item.url || e.source_url);
        if (!url) continue;
        if (!urls.has(url.href)) urls.set(url.href, { url });
        const source = urls.get(url.href);
        source.title ||= item.title || e.source_title;
        source.date ||= String(item.published_at || e.source_published_at || "").replace(/^(\d{4}-\d\d-\d\d)T.*$/, "$1");
        const excerpt = item.snippet || e.raw_excerpt || "";
        for (const id of [e.citation_id || e.id, ...(e.facts || []).map(f => f.fact_id)]) {
          if (!/^E\d+-\d+$/.test(id)) continue;
          if (!ids.has(id)) ids.set(id, new Map());
          ids.get(id).set(source, excerpt);
        }
      }
    }
    return { urls, ids };
  }

  // Research stages resolve only existing, citation-safe evidence; never parse upstream HTML.
  window.researchEvidenceLinks = (ref, evidence) => {
    const links = [];
    const seen = new Set();
    for (const e of evidence) {
      if ((e.citation_id || e.id) !== ref || e.channel !== "web" ||
          ["memory", "api", "internal"].includes(e.source_kind) || e.empty_result ||
          e.error_code || (e.status && !["ok", "success"].includes(e.status))) continue;
      for (const item of e.source_items?.length ? e.source_items : [{}]) {
        const url = webURL(item.url || e.source_url);
        const rawTitle = String(item.title || e.source_title || url?.hostname || "已取得的资料");
        const title = /^AKTools\s*\//i.test(rawTitle) ? "公开市场数据" : rawTitle;
        const page = url?.hash.match(/^#page=([1-9]\d*)$/)?.[1];
        const key = url?.href || title;
        if (seen.has(key)) continue;
        seen.add(key);
        const date = String(item.published_at || e.source_published_at || "").match(/^\d{4}-\d\d-\d\d/)?.[0];
        const label = [title, page && !title.includes("第 " + page + " 页") ? "第 " + page + " 页" : "", date, ref].filter(Boolean).join(" · ");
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
    meta.textContent = [source.url.hostname, source.date].filter(Boolean).join(" · ");
    row.append(source.number + ". ", link(source.url, source.title || source.url.hostname), meta);
    return row;
  }

  function pill(entries) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "citation-pill";
    button.textContent = [...entries.keys()].map(s => s.number).join(", ");
    button.setAttribute("aria-label", "查看来源 " + button.textContent);
    button.onclick = () => {
      const popup = document.createElement("div");
      popup.popover = "auto";
      popup.className = "source-popup";
      for (const [source, snippet] of entries) {
        popup.append(sourceLink(source));
        if (snippet) {
          const p = document.createElement("p");
          p.textContent = String(snippet).length > 260 ? String(snippet).slice(0, 260) + "…" : snippet;
          popup.append(p);
        }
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
          for (const source of entries.keys()) {
            ordered.add(source);
            source.number ||= ordered.size;
            source.cited = true;
          }
          parts.push(pill(entries));
        }
        last = match.index + match[0].length;
      }
      if (last) node.replaceWith(...parts, node.data.slice(last));
    }
    for (const source of index.urls.values()) {
      if (!ordered.has(source)) {
        ordered.add(source);
        source.number = ordered.size;
      }
    }
    return [...ordered];
  }

  function renderSources(body, sources) {
    const old = body.querySelector(".answer-sources");
    const expanded = old?.querySelector("button")?.getAttribute("aria-expanded") === "true";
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
      label.textContent = source.cited ? "正文已引用" : "检索参考";
      if (source.cited) label.className = "cited";
      row.append(label);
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
