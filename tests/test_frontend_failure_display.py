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
    function = "function researchProgressOf() { return null; }\nfunction statusInfo" + _between(source, "function statusInfo", "async function api")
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


def test_research_progress_renders_live_and_historical_snapshots_without_traces():
    source = _source()
    progress = "const RESEARCH_STAGE_STATUS" + _between(
        source, "const RESEARCH_STAGE_STATUS", "function syncLiveAssistant"
    )
    handler = "function applyAgentEvent" + _between(
        source, "function applyAgentEvent", "async function openConversation"
    )
    answer = (ROOT / "static/assets/answer.js").read_text(encoding="utf-8")
    evidence = "function webURL" + _between(answer, "function webURL", "function markdown")
    evidence += "function versionedSource" + _between(answer, "function versionedSource", "function sourceIndex")
    evidence += "window.researchEvidenceLinks" + _between(
        answer, "window.researchEvidenceLinks", "function sourceLink"
    )
    _run_js(
        r"""
function makeView() {
  const body = new Node("div"), textNode = new Node("div");
  body.append(textNode);
  return { body, textNode };
}
const view = makeView();
const current = { id:"m1", status:"running", view, meta:{ request_id:"request-a" }, evidence:[] };
state.currentAssistant = current;
const refs = [
  {id:"E1-1",channel:"web",source_title:"示例公司年报",source_url:"https://example.org/annual.pdf#page=67"},
  {id:"E1-2",channel:"web",source_title:"不安全的资料",source_url:"javascript:alert(1)"},
  {id:"E1-3",channel:"memory",source_title:"PRIVATE_MEMORY",source_url:"https://example.org/private"},
  {id:"E1-4",channel:"web",source_title:"AKTools / index_zh_daily_sina"},
];
function event(name, data) { applyAgentEvent(name, data); }
function snapshot(run, task_status, data_status, title, request_id = "request-a") {
  return {
    version:1, run_id:run, message_id:"m1", request_id, task_status, data_status, attempt: request_id === "request-b" ? 2 : 1,
    answer_status:task_status==="completed" ? "generated" : "not_generated",
    stages:[{ stage_id:"filing", stage_title:title, stage_status:task_status==="running"?"running":"partial",
      activity:[{title:"查阅公告",description:"按年报口径核对合并数据"}],
      findings:[{title:"取得报告原表",description:"已定位合并口径数据",evidence_refs:["E1-1"]}],
      evidence_refs:["E1-1","E1-2","E1-3","E1-4"],
      missing_items:[{title:"行业数据",description:"未取得可用于比较的数据"}]
    }]};
}
event("thinking", {active:true, text:"PRIVATE_TEST_REASONING"});
event("tool_start", {tool:"mcp__aktools__get_data"});
event("tool_end", {status:"error", error_code:"AKTOOLS_UPSTREAM_ERROR"});
if (view.body.querySelector(".run-progress")) throw Error("raw events must not create stages");
event("research_progress", snapshot("r1","running",null,"核查年报"));
let trace = view.body.querySelector(".run-progress");
if (!trace?.open || !trace.querySelector(".run-progress-stage")?.open) throw Error("live stages should be expanded");
trace.querySelector(".run-progress-stage").open = false;
for (const e of refs) event("evidence", {evidence:e});
if (trace.querySelector(".run-progress-stage").open) throw Error("streaming updates reset disclosure preference");
event("research_progress", snapshot("old","running",null,"上一轮内容"));
if (textOf(trace).includes("上一轮内容")) throw Error("mixed runs");
event("research_progress", {...snapshot("r1","running",null,"另一条消息"), message_id:"m2"});
if (textOf(trace).includes("另一条消息")) throw Error("mixed messages");
event("research_progress", snapshot("r1","completed","partial","核查年报"));
if (trace.open) throw Error("completed summary should collapse");
trace.open = true;
if (!textOf(trace).includes("核对合并数据")) throw Error("manual reopening lost details");
event("research_progress", snapshot("r1","running",null,"旧快照"));
if (textOf(trace).includes("旧快照")) throw Error("completed state regressed on replay");
for (const expected of ["研究过程","部分资料缺失","核查年报","研究活动","研究发现",
                      "资料依据","示例公司年报","第 67 页","未取得的资料","行业数据","公开市场数据"]) {
  if (!textOf(trace).includes(expected)) throw Error("missing " + expected);
}
for (const hidden of ["PRIVATE_TEST_REASONING","PRIVATE_MEMORY","mcp__","AKTOOLS_UPSTREAM_ERROR","index_zh_daily_sina"]) {
  if (textOf(trace).includes(hidden)) throw Error("technical or private detail leaked: " + hidden);
}
const all = (node, tag) => [...(node.tag===tag?[node]:[]), ...node.children.flatMap(child=>all(child,tag))];
if (all(trace,"a").length !== 2 || !all(trace,"a").every(a=>a.href==="https://example.org/annual.pdf#page=67")) {
  throw Error("expected correct official-source links only");
}
const claims = [{claim_id:"C001",text:"营业收入增长",evidence_ids:["E1-1"],verification_status:"linked",issues:[]}];
const claim_checks = [{claim_id:"C001",status:"unverified",matched_evidence_ids:[],issues:[]}];
event("verify", {passed:true,removed_citations:0,claims,claim_checks});
event("done", {status:"done",answer:"营业收入增长[E1-1]。"});
if (current.meta.verify.claims[0].claim_id !== "C001" || current.meta.verify.claim_checks[0].status !== "unverified" || textOf(view.textNode) !== "营业收入增长[E1-1]。") {
  throw Error("claim metadata must not change answer rendering");
}
const historical = makeView();
const restored = JSON.parse(JSON.stringify({id:current.id, status:"done", meta:current.meta, evidence:current.evidence}));
renderRunProgress(historical, restored);
const prior = historical.body.querySelector(".run-progress");
if (prior?.open || !textOf(prior).includes("阶段 · 部分资料缺失")) throw Error("historical restoration failed");
const calculation_checks = [{evidence_id:"E1-3",status:"mismatch",receipt_verified:true,actual:"25",expected:"20",actual_unit:"%",expected_unit:"%",issues:[{code:"calculation_value_mismatch"}]}];
event("verify", {passed:false,removed_citations:0,issues:["计算凭证与回答数值不一致"],calculation_checks});
if (current.meta.verify.calculation_checks[0].evidence_id !== "E1-3" || current.meta.verify.claims || current.meta.verify.claim_checks) {
  throw Error("new math-only metadata should replace the prior verify payload");
}
event("meta", {message_id:"m1",request_id:"request-b",run_id:"r2",attempt:2});
if (view.body.querySelector(".run-progress")) throw Error("retry leaked its previous running snapshot");
event("research_progress", snapshot("r1","completed","partial","上一轮内容"));
if (view.body.querySelector(".run-progress")) throw Error("retry replay accepted stale snapshot");
event("research_progress", {...snapshot("r2","completed","unavailable","旧 Worker","request-b"), attempt:1});
if (view.body.querySelector(".run-progress")) throw Error("retry accepted stale worker attempt");
event("research_progress", snapshot("r2","completed","unavailable","重新核查","request-b"));
trace = view.body.querySelector(".run-progress");
if (!textOf(trace).includes("未取得所需资料") || textOf(trace).includes("核查年报")) throw Error("wrong retry outcome");
""",
        extra=r"""
const window = {};
Node.prototype.insertBefore = function(node, target) {
  const index = this.children.indexOf(target);
  if (index === -1) { this.append(node); return; }
  node.parent = this;
  this.children.splice(index, 0, node);
};
function setText(node,text) { node.textContent=text; }
function setAgentStatus() {}
function isFailureStatus(status) { return ["failed","error","cancelled"].includes(status); }
function renderAnswer(node, content) { node.textContent = content; }
function setRowStatus() {}
function renderVerifyLine() {}
function stopResearchTimer() {}
function statusInfo() { return {label:"已完成"}; }
function $(selector) { return null; }
function renderConversationList() {}
""" + progress + evidence + handler,
    )
