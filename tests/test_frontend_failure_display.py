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
def test_failure_statuses_are_displayed_as_abnormal(status):
    source = _source()
    function = "function statusInfo" + _between(source, "function statusInfo", "async function api")
    _run_js(
        function
        + "\n"
        + f"""
const info = statusInfo("{status}");
if (info.label !== "异常" || info.dot !== "err") {{
  throw new Error(JSON.stringify(info));
}}
"""
    )


def test_verify_line_hides_context_rebuild_notice():
    source = _source()
    renderer = "function renderVerifyLine" + _between(source, "function renderVerifyLine", "function appendMessage")
    _run_js(
        """
function formatTurnRange(turns) { return turns.join("-"); }
const body = new Node("div");
renderVerifyLine({ body }, { meta: { agent_state_rebuilt: true, agent_state_summary_turns: [1, 2] } });
if (textOf(body) !== "") throw new Error("context rebuild notice must not be displayed");
renderVerifyLine({ body }, { meta: { agent_state_gap_turns: [2] } });
if (textOf(body).indexOf("上下文缺失第 2 轮") < 0) throw new Error("context gap notice must remain visible");
""",
        extra=renderer,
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
    assert 'if (status === "failed" || status === "error" || status === "cancelled") {' in source
    assert 'failed: { label: "异常", tone: "fail" }' in source
    assert 'error: { label: "异常", tone: "fail" }' in source
    assert 'cancelled: { label: "异常", tone: "fail" }' in source
    assert "failureReason" not in source
    assert "answer-error" not in source
    assert "showError(reason)" not in source
    assert "renderFailure(view, current);" in source
    assert "renderFailure(current.view, current);" in source
    assert "renderFailure(view, state.currentAssistant);" in source
    assert "function renderFailure(view, current)" in source
    css = (ROOT / "static/assets/app.css").read_text(encoding="utf-8")
    assert "answer-error" not in css
