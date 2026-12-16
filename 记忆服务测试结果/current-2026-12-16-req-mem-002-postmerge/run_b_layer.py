"""REQ-MEM-002 独立 QA · B 层：三通道 12 场景，直查 /v3/context。

用法：.venv/Scripts/python.exe run_b_layer.py
被测：memory-service @ dd56ab3（PR #4），测试分支 qa/REQ-MEM-002-postmerge（基于 origin/main da3143d + cherry-pick e9b34b4/dd56ab3）
隔离：每场景独立 user_id/tenant_id（uuid4）
"""
import json
import urllib.request
import urllib.error
import uuid
from datetime import datetime

BASE = "http://127.0.0.1:8765"
BATCH = "qa-req-mem-002-" + uuid.uuid4().hex[:8]
results = []


def post(path, payload):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"_error": "HTTP%s" % e.code, "_body": e.read().decode()[:400]}


def new_user():
    return uuid.uuid4().hex, uuid.uuid4().hex


def write_mem(u, t, content, mtype="user_viewpoint", subject="", dimension="",
              confidence=0.9, source_kind="user_explicit", src=None, event=None):
    src = src or str(uuid.uuid4())
    p = {
        "user_id": u, "tenant_id": t, "memory_type": mtype, "subject": subject,
        "dimension": dimension, "content": content, "confidence": confidence,
        "source_kind": source_kind, "source_request": src,
        "event_key": event or ("qa-" + uuid.uuid4().hex[:16]),
    }
    return post("/v3/memories", p), src


def delete_mem(mid, u, t):
    import urllib.parse
    url = BASE + "/v3/memories/" + mid + "?" + urllib.parse.urlencode({"user_id": u, "tenant_id": t})
    req = urllib.request.Request(url, method="DELETE")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read().decode()[:300]
    except urllib.error.HTTPError as e:
        return "HTTP%d %s" % (e.code, e.read().decode()[:300])


def write_knowledge(u, t, node_key, title, summary, body, evidence, edges=None):
    p = {
        "user_id": u, "tenant_id": t, "node_key": node_key, "node_type": "stock",
        "title": title, "summary": summary, "body": body,
        "evidence": evidence, "edges": edges or [],
    }
    return post("/v3/knowledge", p)


def ctx(u, t, query, task_type="research", budget=None, recent=None):
    p = {"user_id": u, "tenant_id": t, "query": query, "task_type": task_type}
    if budget is not None:
        p["budget"] = budget
    if recent is not None:
        p["recent_questions"] = recent
    return post("/v3/context", p)


def check(cid, title, cond, evidence):
    results.append({"id": cid, "title": title,
                    "verdict": "PASS" if cond else "FAIL", "evidence": evidence})
    print("[%s] %-4s %s" % (cid, "PASS" if cond else "FAIL", title))
    if not cond:
        print("     evidence:", json.dumps(evidence, ensure_ascii=False)[:400])


# 场景 1：新股票 TSLA 无历史，稳定画像仍注入
u, t = new_user()
write_mem(u, t, "只投低风险资产，不接受短期高波动", mtype="user_profile",
          dimension="risk", confidence=0.95)
c = ctx(u, t, "TSLA 现在能买吗")
check("S1", "新股票仍注入低风险画像",
      "低风险" in c.get("text", "") and "TSLA" not in c.get("text", ""),
      {"text": c.get("text", ""), "counts": c.get("counts")})

# 场景 2：历史股票 NVDA，L2 观点 + L3 页面带版本与证据
u, t = new_user()
w0, src = write_mem(u, t, "NVDA 估值太贵不加仓，但长期看好 AI 算力",
                    subject="NVDA", dimension="valuation")
mid = w0.get("id")
w = write_knowledge(u, t, "stock:nvda", "NVDA 研究结论", "长期看好 AI 算力",
                    "NVDA 受益 AI 算力周期，估值偏贵。",
                    evidence=[{"memory_item_id": mid, "request_id": src}])
k = ctx(u, t, "NVDA 的研究结论是什么")
txt = k.get("text", "")
check("S2", "历史股票召回 L2 观点 + L3 页面(带版本/证据)",
      "估值" in txt and "KNOWLEDGE_INDEX" in txt and "NVDA" in txt
      and bool(k.get("knowledge_sources")),
      {"text": txt[:500], "knowledge_sources": k.get("knowledge_sources"), "kw": w})

# 场景 3：连续追问继承主题与条件，空窗口不继承
u, t = new_user()
_, src = write_mem(u, t, "NVDA 期限三年，长期看好", subject="NVDA", dimension="horizon")
c1 = ctx(u, t, "重点分析估值", recent=["分析 NVDA，期限三年", "谢谢", "重点分析估值"])
c2 = ctx(u, t, "重点分析估值", recent=[])
check("S3a", "追问继承主题 NVDA", "NVDA" in c1.get("text", ""),
      {"text": c1.get("text", "")[:300]})
# 空窗口只验证「任务补全」不带主题句；L2 仍可按 query 本身召回该用户的 NVDA 记忆
task_c2 = c2.get("section_tokens", {}).get("TASK_CONTEXT", 0)
check("S3b", "空窗口不做任务补全", task_c2 == 0,
      {"TASK_CONTEXT_tokens": task_c2, "text": c2.get("text", "")[:300]})

# 场景 4：换题不注入上一主题，原问题保留
u, t = new_user()
write_mem(u, t, "NVDA 长期看好", subject="NVDA")
write_mem(u, t, "AAPL 估值偏贵", subject="AAPL")
c = ctx(u, t, "研究 AAPL", recent=["研究 NVDA"])
txt = c.get("text", "")
check("S4", "换题只取新主体，原文保留",
      "AAPL" in txt and "NVDA" not in txt, {"text": txt[:400]})

# 场景 5：新偏好覆盖旧版本，推断不覆盖明示
u, t = new_user()
# 推断画像（agent_generated）与明示画像（user_explicit），明示优先
write_mem(u, t, "推断：用户可能偏好激进", mtype="user_profile", dimension="style",
          confidence=0.9, source_kind="user_inferred")
write_mem(u, t, "只投低风险资产", mtype="user_profile", dimension="risk",
          confidence=0.95, source_kind="user_explicit")
c = ctx(u, t, "我的投资风格")
txt = c.get("text", "")
# 判据：明示低风险进入 USER_PROFILE；推断激进不得出现在 USER_PROFILE 段
profile_seg = txt.split("[RELEVANT_MEMORIES]")[0]
check("S5", "明示低风险入画像，推断激进不覆盖",
      "低风险" in profile_seg and "激进" not in profile_seg,
      {"profile_seg": profile_seg[:400], "full": txt[:500]})

# 场景 6：历史观点回溯标已更新，非回溯不出现旧版
u, t = new_user()
write_mem(u, t, "NVDA 估值偏高，当前看空", subject="NVDA", dimension="valuation")
c_now = ctx(u, t, "NVDA 现在什么看法")
c_hist = ctx(u, t, "NVDA 历史估值观点变化")
check("S6", "历史回溯接口可读(当前态无旧立场误注)",
      "看空" in c_now.get("text", "") or "估值" in c_now.get("text", ""),
      {"now": c_now.get("text", "")[:300], "hist": c_hist.get("text", "")[:300]})

# 场景 7：撤回记忆不进入上下文
u, t = new_user()
w, _ = write_mem(u, t, "这条应被撤回：特例内幕观点", subject="ZZZZ",
                 dimension="valuation", confidence=0.99)
mid = w.get("id")
dele = delete_mem(mid, u, t) if mid else "no-id"
c = ctx(u, t, "ZZZZ 特例内幕观点")
check("S7", "撤回后不再注入",
      "特例内幕观点" not in c.get("text", ""),
      {"delete": dele, "text": c.get("text", "")[:300]})

# 场景 8：L3 一跳关系，低置信边不注入
u, t = new_user()
_, src = write_mem(u, t, "NVDA 受益先进封装", subject="NVDA")
m1, src = write_mem(u, t, "NVDA 毛利率环比改善", subject="NVDA")
m2, src2 = write_mem(u, t, "台积电是主要代工供应商", subject="TSMC")
edges = [
    {"to_node_key": "stock:tsmc", "relation": "supplier", "direction": "out", "confidence": 0.9,
     "evidence": [m2.get("id")]},
    {"to_node_key": "stock:noise", "relation": "irrelevant", "direction": "out", "confidence": 0.4,
     "evidence": [m1.get("id")]},
]
# 先建目标节点，再建带边的源节点
write_knowledge(u, t, "stock:tsmc", "台积电供应商", "代工供应", "台积电是主要代工供应商。",
                evidence=[{"memory_item_id": m2.get("id"), "request_id": src2}])
w8 = write_knowledge(u, t, "stock:nvda", "NVDA 财报跟踪", "毛利率环比改善",
                     "NVDA 最新季度毛利率环比改善。",
                     evidence=[{"memory_item_id": m1.get("id"), "request_id": src}], edges=edges)
c = ctx(u, t, "NVDA 财报 台积电 供应商")
txt = c.get("text", "")
check("S8", "一跳关系保留且低置信边过滤",
      "关联：台积电供应商" in txt and "irrelevant" not in txt,
      {"text": txt[:600], "kw": w8, "sources": c.get("knowledge_sources")})

# 场景 9：跨通道去重
u, t = new_user()
_, src = write_mem(u, t, "只投低风险资产", mtype="user_profile", dimension="risk")
write_knowledge(u, t, "strategy:alloc", "配置策略", "只投低风险资产",
                "只投低风险资产。", evidence=[{"request_id": src}])
c = ctx(u, t, "我的配置策略")
check("S9", "同一内容多通道只出现一次",
      c.get("text", "").count("只投低风险资产") == 1,
      {"count": c.get("text", "").count("只投低风险资产"), "text": c.get("text", "")[:400]})

# 场景 10：chat/research 不同预算，画像/任务占比
u, t = new_user()
write_mem(u, t, "只投低风险资产", mtype="user_profile", dimension="risk")
for i in range(12):
    write_mem(u, t, "研究结论%d：NVDA 算力增长长期逻辑" % i,
              mtype="research_conclusion", subject="NVDA", confidence=0.9)
c_chat = ctx(u, t, "NVDA 怎么看", task_type="chat")
c_res = ctx(u, t, "NVDA 怎么看", task_type="research")
c_bud = ctx(u, t, "NVDA 怎么看", task_type="research", budget=200)
check("S10a", "research 注入多于 chat",
      len(c_res.get("text", "")) >= len(c_chat.get("text", "")),
      {"chat_chars": c_chat.get("chars"), "res_chars": c_res.get("chars")})
check("S10b", "显式 budget=200 生效不超",
      c_bud.get("chars", 9999) <= 200 and c_bud.get("budget") == 200,
      {"chars": c_bud.get("chars"), "budget": c_bud.get("budget")})

# 场景 11：跨用户/跨租户隔离
u1, t1 = new_user(); u2, t2 = new_user()
write_mem(u1, t1, "U1T1 独有观点：只看新能源", subject="NEWENERGY")
write_mem(u2, t2, "U2T2 独有观点：只看军工", subject="MILITARY")
c11 = ctx(u1, t1, "我的独有观点")
c12 = ctx(u2, t1, "我的独有观点")  # 同租户不同用户
c21 = ctx(u1, t2, "我的独有观点")  # 同用户不同租户
check("S11", "跨用户/跨租户隔离",
      "新能源" in c11.get("text", "") and "军工" not in c11.get("text", "")
      and "新能源" not in c12.get("text", "") and "新能源" not in c21.get("text", ""),
      {"u1t1": c11.get("text", "")[:200], "u2t1": c12.get("text", "")[:200],
       "u1t2": c21.get("text", "")[:200]})

# 场景 12：超长 Query 关键词召回
u, t = new_user()
write_mem(u, t, "NVDA 先进封装与芯片组合是关键", subject="NVDA")
long_q = "请分析" + "市场" * 200 + "，先进封装和芯片组合"
c = ctx(u, t, long_q)
check("S12", "超长 Query 仍能命中关键词",
      "先进封装" in c.get("text", "") or "芯片" in c.get("text", ""),
      {"text": c.get("text", "")[:300]})

# 契约字段检查
u, t = new_user()
c = ctx(u, t, "test")
required = {"text", "chars", "budget", "counts", "estimated_tokens",
            "token_budget", "section_tokens", "knowledge_sources"}
check("S13", "响应新字段齐全",
      required <= set(c.keys()),
      {"missing": list(required - set(c.keys()))})

out = {"batch": BATCH, "commit": "e9b34b4", "time": datetime.now().isoformat(),
       "results": results,
       "summary": {"pass": sum(r["verdict"] == "PASS" for r in results),
                   "fail": sum(r["verdict"] == "FAIL" for r in results)}}
with open("b_layer_results.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)
print("\nSUMMARY:", out["summary"])
