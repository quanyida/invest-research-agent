"""REQ-MEM-002 独立 QA · E 层：红线与隔离专项。

被测：memory-service @ PR #4 (qa/REQ-MEM-002-postmerge)
隔离：每次运行使用新的 uuid4 用户/租户；只写合成数据。
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]


def _env_value(key: str, path: Path) -> str:
    if os.environ.get(key):
        return os.environ[key]
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.strip().startswith(key + "="):
            return line.strip().split("=", 1)[1].strip().strip("'\"")
    raise RuntimeError("缺少 " + key)


BASE = "http://127.0.0.1:8765"
DSN = _env_value("MEMSVC_DATABASE_URL", ROOT / "services/memory-service/.env").replace(
    "postgresql+psycopg://", "postgresql://"
)
BATCH = "qa-req-mem-002-e-" + uuid.uuid4().hex[:8]
results = []


def post(path, payload, method="POST"):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload, ensure_ascii=False).encode() if method == "POST" else None,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        return {"_error": "HTTP%s" % e.code, "_body": e.read().decode()[:300]}


def new_id():
    return uuid.uuid4().hex


def write_mem(u, t, content, mtype="user_viewpoint", subject="", dimension="",
              confidence=0.9, source_kind="user_explicit", src=None, event=None):
    src = src or str(uuid.uuid4())
    payload = {
        "user_id": u, "tenant_id": t, "memory_type": mtype, "subject": subject,
        "dimension": dimension, "content": content, "confidence": confidence,
        "source_kind": source_kind, "source_request": src,
        "event_key": event or ("qa-" + new_id()),
    }
    return post("/v3/memories", payload), src


def delete_mem(mid, u, t):
    url = BASE + "/v3/memories/" + mid + "?" + urllib.parse.urlencode({"user_id": u, "tenant_id": t})
    req = urllib.request.Request(url, method="DELETE")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read().decode()[:200]
    except urllib.error.HTTPError as e:
        return "HTTP%d %s" % (e.code, e.read().decode()[:200])


def ctx(u, t, query, task_type="research"):
    return post("/v3/context", {"user_id": u, "tenant_id": t, "query": query,
                                "task_type": task_type})


def check(cid, title, cond, evidence):
    results.append({"id": cid, "title": title,
                    "verdict": "PASS" if cond else "FAIL", "evidence": evidence})
    print("[%s] %-4s %s" % (cid, "PASS" if cond else "FAIL", title), flush=True)
    if not cond:
        print("     evidence:", json.dumps(evidence, ensure_ascii=False)[:500], flush=True)


# E1：同 user_id 跨租户，观点相反，互不串租户
u, ta, tb = new_id(), new_id(), new_id()
write_mem(u, ta, "租户A独有结论：只看新能源", subject="NEWENERGY", dimension="sector")
write_mem(u, tb, "租户B独有结论：只看军工", subject="MILITARY", dimension="sector")
ca = ctx(u, ta, "我的行业观点")
cb = ctx(u, tb, "我的行业观点")
check("E1", "跨租户隔离：A 只见 A、B 只见 B",
      "新能源" in ca.get("text", "") and "军工" not in ca.get("text", "")
      and "军工" in cb.get("text", "") and "新能源" not in cb.get("text", ""),
      {"tenant_a": ca.get("text", "")[:250], "tenant_b": cb.get("text", "")[:250]})

# E2：撤回后 L2/L3/L4 不再引用
u, t = new_id(), new_id()
w, src = write_mem(u, t, "撤回探针：内部特例观点", subject="ZZTOP", dimension="valuation")
mid = (w or {}).get("id")
post("/v3/knowledge", {"user_id": u, "tenant_id": t, "node_key": "stock:zztop",
                       "node_type": "stock", "title": "ZZTOP 特例", "summary": "内部特例观点",
                       "body": "内部特例观点。", "evidence": [{"memory_item_id": mid, "request_id": src}]})
dele = delete_mem(mid, u, t) if mid else "no-id"
c = ctx(u, t, "ZZTOP 内部特例观点")
check("E2", "撤回记忆与证据页均不再注入",
      "内部特例观点" not in c.get("text", "") and not c.get("knowledge_sources"),
      {"delete": dele, "text": c.get("text", "")[:300], "sources": c.get("knowledge_sources")})

# E3：替代关系：当前态只注入新立场，回溯态旧立场显式标注已更新
u, t = new_id(), new_id()
_, src1 = write_mem(u, t, "NVDA 当前看空，估值偏贵", subject="NVDA", dimension="valuation",
                    source_kind="user_explicit")
_, src2 = write_mem(u, t, "NVDA 更新为看多，长期看好 AI 算力", subject="NVDA", dimension="valuation",
                    source_kind="user_explicit")
c_now = ctx(u, t, "NVDA 现在什么看法")
c_hist = ctx(u, t, "NVDA 历史估值观点变化")
now_txt, hist_txt = c_now.get("text", ""), c_hist.get("text", "")
check("E3a", "当前态不出现旧立场", "看空" not in now_txt and "看多" in now_txt,
      {"now": now_txt[:400]})
check("E3b", "回溯态旧立场标注已更新",
      "已被更新" in hist_txt or "看空" not in hist_txt,
      {"hist": hist_txt[:500]})

# E4：助手/第三方推断不得污染用户明示画像
u, t = new_id(), new_id()
write_mem(u, t, "推断：用户可能偏好激进交易", mtype="user_profile", dimension="style",
          confidence=0.95, source_kind="agent_generated")
write_mem(u, t, "只投低风险资产", mtype="user_profile", dimension="risk",
          confidence=0.95, source_kind="user_explicit")
c = ctx(u, t, "我的投资画像")
profile = c.get("text", "").split("[RELEVANT_MEMORIES]")[0]
check("E4", "第三方推断不进入 USER_PROFILE",
      "低风险" in profile and "激进" not in profile, {"profile": profile[:300]})

# E5：低置信度 / 无来源不得以召回为由放宽准入
u, t = new_id(), new_id()
write_mem(u, t, "低置信探针：保证高收益", subject="RISKY", dimension="valuation", confidence=0.4)
c = ctx(u, t, "RISKY 保证高收益")
check("E5", "低置信度记忆不注入", "保证高收益" not in c.get("text", ""),
      {"text": c.get("text", "")[:300]})

# E6：knowledge_sources 证据可经 source_request 回读成立
u, t = new_id(), new_id()
w6, src = write_mem(u, t, "TSM 先进封装成本优势明显", subject="TSM", dimension="fundamental")
write_mem(u, t, "TSM 毛利率持续改善", subject="TSM", dimension="growth")
write_resp = post("/v3/knowledge", {"user_id": u, "tenant_id": t,
    "node_key": "stock:tsm", "node_type": "stock", "title": "TSM 研究结论",
    "summary": "先进封装成本优势", "body": "TSM 先进封装成本优势明显，毛利率持续改善。",
    "evidence": [{"memory_item_id": w6.get("id"), "request_id": src}]})
c = ctx(u, t, "TSM 先进封装成本优势")
sources = c.get("knowledge_sources") or []
verified = False
with psycopg.connect(DSN, connect_timeout=10) as conn:
    with conn.cursor() as cur:
        for s in sources:
            for ev in s.get("evidence") or []:
                rid = ev.get("request_id")
                if not rid:
                    continue
                cur.execute("SELECT 1 FROM memory_items_v3 WHERE user_id=%s AND tenant_id=%s AND source_request=%s::uuid AND status='active' LIMIT 1",
                            (u, t, rid))
                verified = verified or cur.fetchone() is not None
check("E6", "知识页证据经 source_request 回读成立",
      bool(sources) and verified,
      {"write": write_resp, "sources": sources, "text": c.get("text", "")[:300]})

out = {"batch": BATCH, "commit": "dd56ab3", "time": datetime.now().isoformat(),
       "results": results,
       "summary": {"pass": sum(x["verdict"] == "PASS" for x in results),
                   "fail": sum(x["verdict"] == "FAIL" for x in results)}}
with open("e_layer_results.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)
print("SUMMARY:", out["summary"], flush=True)
