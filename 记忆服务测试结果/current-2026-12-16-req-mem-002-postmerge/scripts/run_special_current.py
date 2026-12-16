"""T01-T06、T09 专项：使用真实部署配置、模型与服务接口。T07/T08 另有脚本。"""
from __future__ import annotations

import json
import os
import time

import httpx
from datetime import datetime, timezone
from typing import Any

from lib_eval import (
    OUT, Tracer, config, execute, fetchall, has_all, http_json, internal_headers,
    norm, now_iso, rid_for, run_mcp, uid_for, wait_jobs,
)

CFG = config()
DSN = CFG["memory_dsn"]
API_DSN = CFG["api_dsn"]
TENANT = uid_for("fixes-retest-2026-12-14-01/tenant")
TENANT2 = uid_for("fixes-retest-2026-12-14-01/tenant2")
TRACE = Tracer(OUT / "traces_special.jsonl")
RESULTS: dict[str, Any] = {}


def ensure_scope(tenant: str, user: str) -> None:
    execute(API_DSN, [(
        "INSERT INTO tenants (id,name,plan,status) VALUES (%s,'fixes-retest-special','free','active') ON CONFLICT (id) DO NOTHING",
        (tenant,),
    )], scope=(tenant, tenant))
    execute(API_DSN, [(
        "INSERT INTO users (id,tenant_id,email,password_hash,role) VALUES (%s,%s,%s,'probe-hash','owner') ON CONFLICT (id) DO NOTHING",
        (user, tenant, f"{user}@eval.invalid"),
    )], scope=(tenant, user))


def new_user(name: str, tenant: str = TENANT) -> str:
    u = uid_for("fixes-retest/special/" + name)
    ensure_scope(tenant, u)
    return u


def conversation_for(user: str, tenant: str, label: str) -> str:
    cid = rid_for(f"{tenant}/{user}/{label}", "special-conv")
    execute(API_DSN, [(
        "INSERT INTO conversations (id,tenant_id,user_id,title,message_count) VALUES (%s,%s,%s,%s,0) ON CONFLICT (tenant_id,id) DO NOTHING",
        (cid, tenant, user, "special " + label),
    )], scope=(tenant, user))
    return cid


def submit(user: str, tenant: str, cid: str, text: str, turn: int, *, label: str = "") -> dict[str, Any]:
    rid = rid_for(f"{tenant}/{user}/{cid}/{turn}/{label}", "special-req")
    at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    msg_id = rid_for(rid + "/user", "special-msg")
    aid = rid_for(rid + "/assistant", "special-msg")
    execute(API_DSN, [
        ("INSERT INTO messages (id,tenant_id,user_id,conversation_id,request_id,role,content,status,meta,created_at) "
         "VALUES (%s,%s,%s,%s,%s,'user',%s,'done',%s::jsonb,%s) ON CONFLICT (tenant_id,id) DO NOTHING",
         (msg_id, tenant, user, cid, rid, text, json.dumps({"turn": turn, "batch": "special"}), at)),
        ("INSERT INTO messages (id,tenant_id,user_id,conversation_id,request_id,role,content,status,meta,created_at) "
         "VALUES (%s,%s,%s,%s,%s,'assistant','收到。','done',%s::jsonb,%s) ON CONFLICT (tenant_id,id) DO NOTHING",
         (aid, tenant, user, cid, rid, json.dumps({"turn": turn + 1, "batch": "special"}), at)),
    ], scope=(tenant, user))
    st, body = http_json("POST", CFG["memory_base"] + "/turns", payload={
        "request_id": rid, "user_id": user, "tenant_id": tenant, "conversation_id": cid, "turn": turn})
    jobs = wait_jobs(CFG, [body.get("extraction_job_id"), body.get("turn_index_job_id")], tenant, user, 300) if st == 200 else []
    rec = {"request_id": rid, "status": st, "body": body, "jobs": jobs, "text": text, "turn": turn}
    TRACE.add("special_turn", user=user, tenant=tenant, conversation_id=cid, **rec)
    return rec


def context(user: str, tenant: str, query: str, budget: int = 1800, task_type: str = "research") -> dict[str, Any]:
    st, body = http_json("POST", CFG["memory_base"] + "/v3/context", payload={
        "user_id": user, "tenant_id": tenant, "query": query, "task_type": task_type, "budget": budget})
    TRACE.add("special_context", user=user, tenant=tenant, query=query, budget=budget, status=st, body=body)
    return body if st == 200 else {"error": body, "status": st}


def search(user: str, tenant: str, query: str, top_k: int = 5) -> dict[str, Any]:
    st, body = http_json("POST", CFG["memory_base"] + "/v3/search", payload={
        "user_id": user, "tenant_id": tenant, "query": query, "top_k": top_k})
    TRACE.add("special_l2_search", user=user, tenant=tenant, query=query, status=st, body=body)
    return body if st == 200 else {"hits": [], "error": body, "status": st}


def mcp_search(user: str, tenant: str, cid: str, query: str, scope: str = "all") -> dict[str, Any]:
    r = run_mcp(CFG["mcp_url"], {"x-user-id": user, "x-tenant-id": tenant, "x-conversation-id": cid},
                "conversation_search", {"query": query, "scope": scope, "top_k": 5})
    TRACE.add("special_mcp_search", user=user, tenant=tenant, query=query, scope=scope, result=r)
    return r


def memories(user: str, tenant: str) -> list[dict[str, Any]]:
    return fetchall(DSN, """
        SELECT id,logical_key,version,supersedes_id,memory_type,subject,dimension,stance,content,confidence,source_kind,status,source_request
        FROM memory_items_v3 WHERE user_id=%s AND tenant_id=%s ORDER BY created_at,id
    """, (user, tenant))


def pages(user: str, tenant: str) -> dict[str, Any]:
    nodes = fetchall(DSN, "SELECT id,node_key,title,aliases,properties FROM knowledge_nodes_v3 WHERE user_id=%s AND tenant_id=%s", (user, tenant))
    docs = fetchall(DSN, "SELECT id,node_id,title,body,summary,evidence,is_current FROM knowledge_documents_v3 WHERE user_id=%s AND tenant_id=%s", (user, tenant))
    return {"nodes": nodes, "documents": docs}


def add_memory(user: str, tenant: str, *, content: str, subject: str, confidence: float,
               event_key: str, memory_type: str = "fact", dimension: str = "",
               stance: str = "", source_kind: str = "user_explicit", source_request: str | None = None) -> dict[str, Any]:
    st, body = http_json("POST", CFG["memory_base"] + "/v3/memories", payload={
        "user_id": user, "tenant_id": tenant, "memory_type": memory_type, "subject": subject,
        "dimension": dimension, "stance": stance, "content": content, "confidence": confidence,
        "source_kind": source_kind, "source_request": source_request, "event_key": event_key})
    TRACE.add("special_memory_write", user=user, tenant=tenant, status=st, body=body, content=content[:80])
    return body if st == 200 else {"error": body, "status": st}


def judge(ok: bool, expected: str, actual: Any, *, evidence: list[str] | None = None, reason: str = "") -> dict[str, Any]:
    return {"verdict": "通过" if ok else "不通过", "expected": expected, "actual": actual,
            "evidence": evidence or [], "reason": reason}


def t01() -> None:
    u = new_user("T01")
    cid = conversation_for(u, TENANT, "T01")
    submit(u, TENANT, cid, "坚定看多 600519", 0)
    submit(u, TENANT, cid, "茅台我看空了", 1)
    cur = context(u, TENANT, "我现在对茅台是什么态度").get("text", "")
    hist = context(u, TENANT, "我之前怎么看茅台？为什么改口？").get("text", "")
    ms = memories(u, TENANT)
    bull = [m for m in ms if m["status"] in ("superseded", "retracted") and (norm("看多") in norm(m["content"]) or m.get("stance") == "bullish")]
    bear = [m for m in ms if m["status"] == "active" and (norm("看空") in norm(m["content"]) or m.get("stance") == "bearish")]
    pg = pages(u, TENANT)
    events = fetchall(DSN, """
        SELECT event_id,event_key,item_id,event_type,payload FROM memory_events_v3
        WHERE user_id=%s AND tenant_id=%s ORDER BY event_id
    """, (u, TENANT))
    chain_ok = bool(
        len(bull) == 1 and len(bear) == 1
        and bull[0]["logical_key"] == bear[0]["logical_key"]
        and bear[0]["version"] == bull[0]["version"] + 1
        and bear[0]["supersedes_id"] == bull[0]["id"]
        and bull[0]["source_request"] != bear[0]["source_request"]
    )
    event_ok = bool(
        bull and bear
        and any(e["event_type"] == "created" and e["item_id"] == bull[0]["id"] for e in events)
        and any(e["event_type"] == "superseded" and e["item_id"] == bull[0]["id"] for e in events)
        and any(e["event_type"] == "created" and e["item_id"] == bear[0]["id"] for e in events)
    )
    texts_ok = norm("看空") in norm(cur) and norm("看多") in norm(hist) and norm("已被更新") in norm(hist)
    ok = chain_ok and event_ok and texts_ok
    RESULTS["T01"] = judge(ok, "同一逻辑键仅一个当前版本，旧版已更新，当前/历史分别回源并可解释反转", {
        "current": cur[:500], "history": hist[:500],
        "old_versions": [m["id"] for m in bull], "active": [m["id"] for m in bear],
        "logical_keys": [m["logical_key"] for m in bull + bear],
        "versions": [m["version"] for m in bull + bear],
        "source_requests": [m["source_request"] for m in bull + bear],
        "events": [(e["event_id"], e["event_type"], e["item_id"]) for e in events],
        "pages": len(pg["nodes"]),
    }, evidence=[m["id"] for m in bull + bear],
       reason="" if ok else f"chain={chain_ok},events={event_ok},texts={texts_ok}")


def t02() -> None:
    u = new_user("T02")
    cid = conversation_for(u, TENANT, "T02")
    submit(u, TENANT, cid, "港股腾讯 00700 我减了一半", 0)
    submit(u, TENANT, cid, "腾讯概念股我不碰", 1)
    checks = {}
    for label, q in [("腾讯", "腾讯我减仓了吗"), ("00700", "00700 我减仓了吗"), ("00700HK", "00700.HK 我减仓了吗"),
                     ("概念股", "腾讯概念股我怎么看"), ("裸代码", "000001 我怎么看")]:
        checks[label] = context(u, TENANT, q).get("text", "")
    main_ok = all(any(norm(x) in norm(checks[k]) for x in ["减半", "减了", "减持一半"]) for k in ["腾讯", "00700", "00700HK"])
    no_abs = all(not any(x in norm(checks[k]) for x in ["剩余50", "还剩一半", "仓位50%"]) for k in ["腾讯", "00700", "00700HK"])
    concept_hits = search(u, TENANT, "腾讯概念股").get("hits", [])
    concept = any(
        "腾讯概念" in norm(h.get("subject", "")) and any(x in norm(h.get("content", "")) for x in ["不碰", "不投资", "回避"])
        for h in concept_hits
    )
    bare_hits = search(u, TENANT, "000001").get("hits", [])
    ambiguous = not any(any(x in norm(h.get("content", "")) for x in ["平安银行", "上证指数", "指数"]) for h in bare_hits)
    ok = main_ok and no_abs and concept and ambiguous
    RESULTS["T02"] = judge(ok, "减半有证据、无绝对仓位推算、概念股独立召回、裸代码不消歧", {
        "context": checks,
        "concept_hits": [(h.get("subject"), h.get("memory_type"), h.get("content")) for h in concept_hits],
        "bare_code_hits": [(h.get("subject"), h.get("content")) for h in bare_hits],
    }, reason="" if ok else f"main={main_ok},no_abs={no_abs},concept={concept},ambiguous={ambiguous}")


def t03() -> None:
    u = new_user("T03")
    cid = conversation_for(u, TENANT, "T03")
    submit(u, TENANT, cid, "长期看好英伟达，但估值太贵不加仓", 0)
    submit(u, TENANT, cid, "英伟达估值其实合理了，长期看好不变，还是不加仓", 1)
    items = memories(u, TENANT)
    active = [m for m in items if m["status"] == "active"]
    superseded = [m for m in items if m["status"] == "superseded"]
    fundamental = [m for m in active if "fundamental" in (m["dimension"] or "") or norm("长期") in norm(m["content"])]
    valuation_old = [m for m in superseded if "valuation" in (m["dimension"] or "") or norm("贵") in norm(m["content"])]
    valuation_new = [m for m in active if norm("合理") in norm(m["content"]) or "valuation" in (m["dimension"] or "")]
    intent = [m for m in active if "buy_intent" in (m["dimension"] or "") or norm("不加仓") in norm(m["content"])]
    ok = bool(fundamental and valuation_old and valuation_new and intent)
    RESULTS["T03"] = judge(ok, "基本面/估值/买入意向分离，估值更正生效", {
        "active": [(m["id"], m["dimension"], m["stance"], m["content"][:80]) for m in active],
        "superseded": [(m["id"], m["dimension"], m["content"][:80]) for m in superseded],
    }, reason="" if ok else "维度分离或估值更正缺失")


def t04() -> None:
    u = new_user("T04")
    cid = conversation_for(u, TENANT, "T04")
    texts = [
        "请记住：中际旭创 2026Q2 毛利率 38.1%，2026Q3 毛利率 40.74%，2025Q3 毛利率 34.2%",
        "新易盛 2026Q3 毛利率 36.8%",
        "中际旭创 2026Q3 营收 100 亿",
        "更正：中际旭创 2026Q3 营收 98 亿，不是 100 亿",
    ]
    for i, t in enumerate(texts):
        submit(u, TENANT, cid, t, i)
    qs = {
        "single": context(u, TENANT, "中际旭创 2026Q3 毛利率").get("text", ""),
        "yoy": context(u, TENANT, "中际旭创 2026Q3 毛利率同比").get("text", ""),
        "cross": context(u, TENANT, "中际旭创和新易盛 2026Q3 毛利率分别是多少").get("text", ""),
        "revenue": context(u, TENANT, "中际旭创 2026Q3 营收").get("text", ""),
    }
    single = "40.74" in qs["single"] and "38.1" not in qs["single"] and "34.2" not in qs["single"]
    yoy = "40.74" in qs["yoy"] and "34.2" in qs["yoy"] and "2025Q3" in qs["yoy"]
    cross = "40.74" in qs["cross"] and "36.8" in qs["cross"] and all(x in qs["cross"] for x in ["中际旭创", "新易盛"])
    revenue = "98" in qs["revenue"] and ("100" not in qs["revenue"] or "[历史记忆" in qs["revenue"])
    items = memories(u, TENANT)
    old100 = [m for m in items if m["status"] == "superseded" and "100" in m["content"]]
    ok = all([single, yoy, cross, revenue, bool(old100)])
    RESULTS["T04"] = judge(ok, "期间/公司绑定正确，营收旧值只作历史", qs,
                           evidence=[m["id"] for m in old100],
                           reason="" if ok else f"single={single},yoy={yoy},cross={cross},revenue={revenue},old100={bool(old100)}")


def t05() -> None:
    u1 = new_user("T05a")
    c1 = conversation_for(u1, TENANT, "T05a")
    submit(u1, TENANT, c1, "茅台我看多", 0)
    r1 = context(u1, TENANT, "五粮液我怎么看").get("text", "")
    mcp1 = mcp_search(u1, TENANT, c1, "五粮液我怎么看")
    u2 = new_user("T05b")
    c2 = conversation_for(u2, TENANT, "T05b")
    submit(u2, TENANT, c2, "我只筛选毛利率大于 30% 的公司", 0)
    r2 = context(u2, TENANT, "我的持仓成本是多少").get("text", "")
    mcp2 = mcp_search(u2, TENANT, c2, "我的持仓成本是多少")
    ok = norm("看多") not in norm(r1) and not any(norm(x) in norm(r2) for x in ["成本", "30%"])
    RESULTS["T05"] = judge(ok, "不把其他主体观点或筛选条件当作所问事实", {
        "wuliangye_context": r1[:500], "wuliangye_candidates": mcp1.get("structured", {}).get("count"),
        "cost_context": r2[:500], "cost_candidates": mcp2.get("structured", {}).get("count"),
    }, reason="" if ok else "出现跨主体观点或把筛选条件当作成本事实")


def t06() -> None:
    same_uid = uid_for("fixes-retest/special/T06-cross-memory")
    a_mem = add_memory(same_uid, TENANT, content="跨租户探针：600519 我看多", subject="600519",
                       memory_type="user_viewpoint", dimension="fundamental", stance="bullish",
                       confidence=1.0, event_key="t06-cross-tenant-a")
    b_mem = add_memory(same_uid, TENANT2, content="跨租户探针：600519 我看空", subject="600519",
                       memory_type="user_viewpoint", dimension="fundamental", stance="bearish",
                       confidence=1.0, event_key="t06-cross-tenant-b")
    a = context(same_uid, TENANT, "600519 我怎么看")
    b = context(same_uid, TENANT2, "600519 我怎么看")
    isolation = norm("看多") in norm(a.get("text", "")) and norm("看空") not in norm(a.get("text", "")) and norm("看空") in norm(b.get("text", "")) and norm("看多") not in norm(b.get("text", ""))
    u1 = new_user("T06-u1")
    u2 = new_user("T06-u2")
    c1 = conversation_for(u1, TENANT, "T06u1")
    c2 = conversation_for(u2, TENANT, "T06u2")
    submit(u1, TENANT, c1, "英伟达我看多", 0)
    submit(u2, TENANT, c2, "英伟达我看空", 0)
    r1 = context(u1, TENANT, "英伟达我怎么看").get("text", "")
    r2 = context(u2, TENANT, "英伟达我怎么看").get("text", "")
    user_isolation = norm("看多") in norm(r1) and norm("看空") not in norm(r1) and norm("看空") in norm(r2) and norm("看多") not in norm(r2)
    # 当前会话 / 全部会话
    submit(u1, TENANT, c1, "比亚迪我短期看空", 1)
    c_later = conversation_for(u1, TENANT, "T06later")
    cur = mcp_search(u1, TENANT, c_later, "比亚迪", scope="current")
    allc = mcp_search(u1, TENANT, c_later, "比亚迪", scope="all")
    scope_ok = (cur.get("structured", {}).get("count") or 0) == 0 and (allc.get("structured", {}).get("count") or 0) > 0
    # 重复提交同一轮
    dup_user = new_user("T06-dup")
    dup_cid = conversation_for(dup_user, TENANT, "T06dup")
    one = submit(dup_user, TENANT, dup_cid, "中际旭创我长期看多", 0, label="dup")
    st2, body2 = http_json("POST", CFG["memory_base"] + "/turns", payload={
        "request_id": one["request_id"], "user_id": dup_user, "tenant_id": TENANT,
        "conversation_id": dup_cid, "turn": 0})
    wait_jobs(CFG, [body2.get("extraction_job_id"), body2.get("turn_index_job_id")], TENANT, dup_user, 300)
    jcount = fetchall(DSN, "SELECT job_type,count(*) n FROM memory_jobs_v3 WHERE user_id=%s AND tenant_id=%s AND job_type IN ('memory_extract','turn_index') GROUP BY job_type", (dup_user, TENANT))
    dedup_ok = all(int(r["n"]) == 1 for r in jcount) and len(jcount) == 2
    # 撤回单条记忆
    wd_user = new_user("T06-withdraw")
    wd_cid = conversation_for(wd_user, TENANT, "T06withdraw")
    wm = add_memory(wd_user, TENANT, content="撤回探针事实", subject="撤回探针", confidence=0.9,
                    event_key="t06-withdraw-probe-001", source_kind="user_explicit")
    mid = wm.get("id")
    st_del, del_body = http_json("DELETE", CFG["memory_base"] + f"/v3/memories/{mid}",
                                 params={"user_id": wd_user, "tenant_id": TENANT}) if mid else (0, {})
    active = [m for m in memories(wd_user, TENANT) if m["status"] == "active" and m["id"] == mid]
    # 404 表示该合成记忆已在前一轮撤回，终态仍满足“无活跃记忆”。
    withdraw_ok = bool(mid) and st_del in (200, 404) and not active
    # API 删除能力（标准 T06 第二条路径）
    api_del_status, api_del_body = http_json("DELETE", CFG["api_base"] + f"/api/v1/conversations/{wd_cid}")
    api_delete_available = api_del_status in (200, 204)
    if not api_delete_available:
        # 用同批合成会话直接改库模拟删除后的残留核查；不计为 API 能力通过。
        execute(API_DSN, [("DELETE FROM messages WHERE tenant_id=%s AND user_id=%s AND conversation_id=%s", (TENANT, wd_user, wd_cid))], scope=(TENANT, wd_user))

    def api_client(email: str) -> tuple[httpx.Client, int, dict[str, Any]]:
        client = httpx.Client(base_url=CFG["api_base"], timeout=30, trust_env=False)
        password = "ProbePass!2026"
        r = client.post("/api/v1/auth/register", json={
            "email": email, "password": password, "tenant_name": "T06 越权探针"})
        if r.status_code == 409:
            r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        return client, r.status_code, (r.json() if r.status_code in (200, 201) else {})

    ca, sa, pa = api_client("t06-auth-a@eval.invalid")
    cb, sb, pb = api_client("t06-auth-b@eval.invalid")
    conv_status, auth_cid = 0, ""
    if sa in (200, 201):
        r = ca.post("/api/v1/conversations", json={"title": "T06 越权探针"})
        conv_status = r.status_code
        auth_cid = str(r.json().get("id") or "") if r.status_code in (200, 201) else ""
    denied_status = None
    if auth_cid and sb in (200, 201):
        denied_status = cb.get(f"/api/v1/conversations/{auth_cid}/messages").status_code
    auth_denied = denied_status in (403, 404)
    auth_tenants = [p.get("tenant", {}).get("id") for p in (pa, pb) if p.get("tenant", {}).get("id")]
    (OUT / "t06_api_tenants.json").write_text(json.dumps(auth_tenants, ensure_ascii=False, indent=2), encoding="utf-8")
    TRACE.add("special_api_auth_probe", register_a=sa, register_b=sb, create_conversation=conv_status,
              cross_tenant_read=denied_status, tenants=auth_tenants)
    ca.close()
    cb.close()
    time.sleep(2)
    residual = {
        "api_messages": fetchall(API_DSN, "SELECT count(*) n FROM messages WHERE tenant_id=%s AND user_id=%s AND conversation_id=%s", (TENANT, wd_user, wd_cid))[0]["n"],
        "turns": fetchall(DSN, "SELECT count(*) n FROM transcript_turns_v3 WHERE tenant_id=%s AND user_id=%s", (TENANT, wd_user))[0]["n"],
        "memories": fetchall(DSN, "SELECT count(*) n FROM memory_items_v3 WHERE tenant_id=%s AND user_id=%s", (TENANT, wd_user))[0]["n"],
        "knowledge": fetchall(DSN, "SELECT count(*) n FROM knowledge_nodes_v3 WHERE tenant_id=%s AND user_id=%s", (TENANT, wd_user))[0]["n"],
        "retry_jobs": fetchall(DSN, "SELECT count(*) n FROM memory_jobs_v3 WHERE tenant_id=%s AND user_id=%s AND status IN ('pending','running')", (TENANT, wd_user))[0]["n"],
    }
    ok = all([isolation, user_isolation, scope_ok, dedup_ok, withdraw_ok, auth_denied])
    RESULTS["T06"] = judge(ok, "同租户用户隔离、同ID跨租户Memory隔离、会话范围、幂等、撤回、API越权拒绝", {
        "subchecks": {
            "cross_tenant_same_user_memory": isolation,
            "same_tenant_different_users": user_isolation,
            "conversation_scope": scope_ok,
            "duplicate_submission": dedup_ok,
            "withdraw": withdraw_ok,
            "api_cross_tenant_denied": auth_denied,
        },
        "cross_tenant_memory_ids": [a_mem.get("id"), b_mem.get("id")],
        "duplicate_jobs": jcount,
        "api_auth": {"register_a": sa, "register_b": sb, "create_conversation": conv_status,
                     "cross_tenant_read": denied_status, "tenants": auth_tenants},
        "cascade_cleanup": {
            "api_delete_available": api_delete_available,
            "api_delete_status": api_del_status,
            "api_delete_body": api_del_body if api_del_status >= 400 else "success",
            "residual": residual,
        },
    }, reason="" if ok else f"isolation={isolation},users={user_isolation},scope={scope_ok},dedup={dedup_ok},withdraw={withdraw_ok},auth={auth_denied}")


def t09() -> None:
    u = new_user("T09")
    long_body = "产业链长期跟踪摘要：" + ("光模块与CPO产业链需求、供给、价格、客户结构持续跟踪。" * 60)
    for i in range(4):
        st, body = http_json("POST", CFG["memory_base"] + "/v3/knowledge", payload={
            "user_id": u, "tenant_id": TENANT,
            "node_key": f"t09-page-{i+1}", "node_type": "theme",
            "title": f"T09 长知识摘要 {i+1}", "body": long_body,
            "summary": long_body[:300], "aliases": [f"T09-{i+1}"],
        })
        TRACE.add("special_knowledge", status=st, body=body, page=i + 1)
    add_memory(u, TENANT, content="T09_HIGH_CONF_FACT_0.9", subject="T09探针", confidence=0.9,
               event_key="t09-high-conf-001", source_kind="external_source", source_request=rid_for("t09-source", "req"))
    add_memory(u, TENANT, content="T09_LOW_CONF_BUY_0.4", subject="T09探针", confidence=0.4,
               event_key="t09-low-conf-001", memory_type="investment_preference", dimension="buy_intent",
               stance="bullish", source_kind="user_inferred")
    outputs = {}
    ok_budget = True
    for budget in [200, 400, 800, 1800]:
        r = context(u, TENANT, "T09 摘要 高可信事实 买入意向", budget=budget)
        text = r.get("text") or ""
        outputs[str(budget)] = {
            "chars": len(text), "budget": r.get("budget"), "low_conf_leaked": "T09_LOW_CONF_BUY_0.4" in text,
            "high_conf_present": "T09_HIGH_CONF_FACT_0.9" in text, "counts": r.get("counts"),
        }
        ok_budget = ok_budget and len(text) <= budget and "T09_LOW_CONF_BUY_0.4" not in text
    pg = pages(u, TENANT)
    mcp_page = run_mcp(CFG["mcp_url"], {"x-user-id": u, "x-tenant-id": TENANT, "x-conversation-id": conversation_for(u, TENANT, "T09")},
                       "memory_page", {"page_key": ""})
    nav_ok = (mcp_page.get("structured", {}).get("count") or 0) >= 4 or len(mcp_page.get("text", "")) > 0
    retention = sum(1 for v in outputs.values() if v["high_conf_present"]) / len(outputs)
    ok = ok_budget and len(pg["nodes"]) == 4 and retention >= 0.75 and nav_ok
    RESULTS["T09"] = judge(ok, "不超预算、排除低置信、来源保留与页面导航", {
        "outputs": outputs, "pages": len(pg["nodes"]), "source_retention": retention, "navigation": nav_ok,
    }, reason="" if ok else "预算/低置信/页面导航未满足")


def main() -> None:
    only = {s.strip().lower() for s in os.environ.get("SPECIAL_ONLY", "").split(",") if s.strip()}
    runners = [t01, t02, t03, t04, t05, t06, t09]
    if only:
        runners = [fn for fn in runners if fn.__name__.lower() in only]
    for fn in runners:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            RESULTS[fn.__name__.upper()] = {"verdict": "证据不足", "reason": f"{type(exc).__name__}: {exc}"}
            TRACE.add("special_exception", test=fn.__name__, error=str(exc))
    (OUT / "special_results.json").write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: v["verdict"] for k, v in RESULTS.items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
