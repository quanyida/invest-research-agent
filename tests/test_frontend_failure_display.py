from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "static/assets/app.js"


def _source() -> str:
    return APP.read_text(encoding="utf-8")


def _between(source: str, start: str, end: str) -> str:
    return source.split(start, 1)[1].split(end, 1)[0]


def _run_js(body: str, extra: str = "") -> None:
    source = _source()
    functions = "\n".join(
        [
            "function renderRetryAction" + _between(source, "function renderRetryAction", "function renderFailure("),
            "function renderFailure(" + _between(source, "function renderFailure(", "async function retryMessage"),
        ]
    )
    script = r"""
const state = { streaming: false };
let retries = 0;
function retryMessage() { retries += 1; }
function removedCitationCount() { return 0; }
class Node {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.className = "";
    this.textContent = "";
    this.dataset = {};
    this.listeners = {};
    this.classList = {
      add: (...names) => { this.className = [...new Set([...String(this.className || "").split(" ").filter(Boolean), ...names])].join(" "); },
      remove: (...names) => { this.className = String(this.className || "").split(" ").filter((name) => !names.includes(name)).join(" "); },
      contains: (name) => String(this.className || "").split(" ").includes(name),
    };
  }
  append(...nodes) {
    for (const node of nodes) {
      node.parent = this;
      this.children.push(node);
    }
  }
  appendChild(node) { this.append(node); return node; }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  querySelector(selector) {
    if (!selector.startsWith(".")) return null;
    const name = selector.slice(1);
    for (const child of this.children) {
      if (String(child.className || "").split(" ").includes(name)) return child;
      const found = child.querySelector(selector);
      if (found) return found;
    }
    return null;
  }
  querySelectorAll(selector) {
    if (!selector.startsWith(".")) return [];
    const name = selector.slice(1);
    const found = [];
    for (const child of this.children) {
      if (String(child.className || "").split(" ").includes(name)) found.push(child);
      found.push(...child.querySelectorAll(selector));
    }
    return found;
  }
  addEventListener(name, listener) { this.listeners[name] = listener; }
  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter((node) => node !== this);
  }
}
const document = {
  createElement: (tag) => new Node(tag),
  createTextNode: (text) => Object.assign(new Node("text"), { textContent: text }),
};
function textOf(node) {
  return node.textContent + node.children.map(textOf).join("");
}
""" + functions + "\n" + extra + "\n" + body
    result = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("status", ["failed", "error", "cancelled"])
def test_failure_and_cancellation_labels(status):
    label, dot = ("已取消", "warn") if status == "cancelled" else ("异常", "err")
    source = _source()
    function = "function statusInfo" + _between(source, "function statusInfo", "async function api")
    _run_js(
        function
        + "\n"
        + f"""
const info = statusInfo("{status}");
if (info.label !== "{label}" || info.dot !== "{dot}") {{
  throw new Error(JSON.stringify(info));
}}
"""
    )


def test_conversation_list_hides_failure_previews():
    source = _source()
    renderer = (
        "const CONVERSATION_STATUS"
        + _between(source, "const CONVERSATION_STATUS", "async function loadConversations")
    )
    _run_js(
        """
const list = new Node("div");
function $(selector) { return selector === "#conversationList" ? list : null; }
function formatTime() { return "11/29 23:17"; }
state.conversations = [{ id: "failed", title: "失败会话", last_message: { status: "failed", preview: "待确认：Error code: 431" } }];
renderConversationList();
if (list.querySelectorAll(".conversation-preview").length !== 0) throw new Error("failure preview must not be displayed");
if (textOf(list).indexOf("异常") < 0) throw new Error("missing abnormal status");
state.conversations.push({ id: "done", title: "完成会话", last_message: { status: "done", preview: "完整回答" } });
renderConversationList();
if (list.querySelectorAll(".conversation-preview").length !== 1) throw new Error("completed preview must remain visible");
if (textOf(list.querySelector(".conversation-preview")) !== "完整回答") throw new Error("wrong completed preview");
""",
        extra=renderer,
    )


def test_failure_card_renders_only_retry_without_duplicate_controls():
    _run_js(
        """
const body = new Node("div");
const textNode = new Node("div");
textNode.className = "answer-text";
textNode.textContent = "不完整的旧回答";
const view = { body, textNode };
const current = { id: "message-1", meta: { error: { code: "WORKER_LOST", message: "执行中断" } } };
renderFailure(view, current);
if (textOf(textNode) !== "" || !textNode.classList.contains("answer-empty") || textNode.classList.contains("answer-text")) {
  throw new Error("incomplete answer must not remain visible");
}
renderFailure(view, current);
if (textOf(body) !== "重试") throw new Error("failure details must not be displayed");
if (current.meta.error.message !== "执行中断") throw new Error("metadata must remain intact");
if (body.querySelectorAll(".answer-error").length !== 0) throw new Error("unexpected reason");
if (body.querySelectorAll(".answer-retry").length !== 1) throw new Error("duplicate retry");
if (textOf(body.querySelector(".answer-retry")) !== "重试") throw new Error("wrong retry label");
body.querySelector(".answer-retry").listeners.click();
if (retries !== 1) throw new Error("retry did not use original message");
"""
    )


def test_all_failure_paths_use_shared_failure_card():
    source = _source()
    assert "重新提问" not in source
    assert 'if (status === "failed" || status === "error") {' in source
    assert 'failed: { label: "异常", tone: "fail" }' in source
    assert 'error: { label: "异常", tone: "fail" }' in source
    assert 'cancelled: { label: "已取消", tone: "warn" }' in source
    assert "failureReason" not in source
    assert "answer-error" not in source
    assert "showError(reason)" not in source
    assert "renderFailure(view, current);" in source
    assert "renderFailure(current.view, current);" in source
    assert "renderFailure(view, state.currentAssistant);" in source
    assert "function renderFailure(view, current)" in source
    css = (ROOT / "static/assets/app.css").read_text(encoding="utf-8")
    assert "answer-error" not in css


def test_research_progress_groups_events_without_exposing_internal_content():
    source = _source()
    progress = "const RESEARCH_STAGES" + _between(
        source, "const RESEARCH_STAGES", "function syncLiveAssistant"
    )
    handler = "function applyAgentEvent" + _between(
        source, "function applyAgentEvent", "async function openConversation"
    )
    _run_js(
        """
const current = {view: {progress: createRunProgress()}, evidence: []};
state.currentAssistant = current;
const progress = current.view.progress;
const trace = progress.details;
function event(name, data) { applyAgentEvent(name, data); }
event("thinking", {active:true, chars:12345, text:"PRIVATE_TEST_REASONING"});
for (const tool of ["mcp__aktools__search_interfaces","mcp__aktools__describe_interface"]) {
  event("tool_start", {tool});
  event("tool_end", {tool, status:"ok", latency_ms:312});
}
event("tool_start", {tool:"mcp__aktools__get_data"});
event("tool_end", {tool:"mcp__aktools__get_data", status:"error", error_code:"AKTOOLS_UPSTREAM_ERROR"});
if (!textOf(trace).includes("这轮资料查询没有取得结果")) throw Error("missing query failure");
event("tool_start", {tool:"mcp__aktools__get_data"});
event("tool_end", {tool:"mcp__aktools__get_data", status:"ok"});
event("tool_start", {tool:"read_filing_pdf"});
event("evidence", {evidence:{id:"E1",source_title:"官方财报 PDF · 第 67 页",source_url:"https://static.cninfo.com.cn/finalpage/test.PDF#page=67"}});
event("tool_end", {tool:"read_filing_pdf", status:"ok"});
event("tool_start", {tool:"unknown_internal_tool", tool_call_id:"last"});
event("tool_start", {tool:"unknown_internal_tool", tool_call_id:"last"});
if (progress.steps.filter(s=>s.id==="last").length!==1) throw Error("duplicate replay event");
finishRunProgress(current, "done");
const words = textOf(trace);
for (const expected of ["研究进展", "已查看可用的资料入口", "已摘录原文第 67 页", "有查询未成功"]) {
  if (!words.includes(expected)) throw Error("missing " + expected + ": " + words);
}
for (const hidden of ["PRIVATE_TEST_REASONING","12345","mcp__","AKTOOLS_UPSTREAM_ERROR","read_filing_pdf","unknown_internal_tool","312"]) {
  if (words.includes(hidden)) throw Error("technical detail leaked: " + hidden);
}
if (trace.querySelectorAll(".run-step").length !== 3) throw Error("repeated tools should form three phases");
if (trace.open) throw Error("completed summary should collapse");
""",
        extra="""
const window={setTimeout:()=>0,clearTimeout:()=>{}};
function setText(node,text) { node.textContent=text; }
function setAgentStatus() {}
function isFailureStatus(status) { return ["failed","error","cancelled"].includes(status); }
function renderAnswer() {}
""" + progress + handler,
    )
