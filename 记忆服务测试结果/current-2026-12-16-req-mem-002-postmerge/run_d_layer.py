"""REQ-MEM-002 独立 QA · D 层：真实模型端到端（API 8000 + Agent 8001 + Worker + Memory 8765）。

复用 my-agent-testing 的 AgentRunner，只记录注入文本与最终回答，确定性与 P1 数值审计。
每个场景独立注册用户与会话，全部为合成数据。
"""
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx
import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "my-agent-testing"))
sys.path.insert(0, str(ROOT / "services/api-service"))
from core import SETTINGS  # noqa: E402
from core.runner import AgentRunner  # noqa: E402
from api_service.core.security import hash_password  # noqa: E402

BASE = SETTINGS.agent_base_url
OUT = Path(__file__).resolve().parent
runner = AgentRunner(BASE)
results = []
details = []

# 本地 API 测试库 55434 注册链路存在 FORCE RLS 配置问题（与 PR #4 无关），
# 测试用户显式写入。连接串从环境变量或仓库 .env 读取，不写入脚本。
def _api_dsn() -> str:
    if os.environ.get("API_DATABASE_URL"):
        return os.environ["API_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
        if line.strip().startswith("API_DATABASE_URL="):
            return line.strip().split("=", 1)[1].strip().strip("'\"").replace(
                "postgresql+psycopg://", "postgresql://"
            )
    raise RuntimeError("缺少 API_DATABASE_URL")


API_DSN = _api_dsn()


def _memory_dsn() -> str:
    if os.environ.get("MEMSVC_DATABASE_URL"):
        return os.environ["MEMSVC_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
    for line in (ROOT / "services/memory-service/.env").read_text(encoding="utf-8-sig").splitlines():
        if line.strip().startswith("MEMSVC_DATABASE_URL="):
            return line.strip().split("=", 1)[1].strip().strip("'\"").replace(
                "postgresql+psycopg://", "postgresql://"
            )
    raise RuntimeError("缺少 MEMSVC_DATABASE_URL")


MEM_DSN = _memory_dsn()


def wait_settled(uid, tid, max_seconds=180.0):
    """等待抽取/索引作业完成且记忆条数稳定，避免最后一轮刚 done 就断言。"""
    deadline = time.monotonic() + max_seconds
    last = -1
    with psycopg.connect(MEM_DSN, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            while time.monotonic() < deadline:
                cur.execute("select count(*) from memory_items_v3 where user_id=%s and tenant_id=%s", (uid, tid))
                count = cur.fetchone()[0]
                cur.execute("select count(*) from memory_jobs_v3 where user_id=%s and tenant_id=%s and status in ('pending','running')", (uid, tid))
                pending = cur.fetchone()[0]
                if count == last and pending == 0:
                    return count
                last = count
                time.sleep(1.5)
    raise RuntimeError("记忆作业在时限内未稳定")


def new_client():
    email = "qa-l4-d-%s@pytest.local" % uuid.uuid4().hex[:12]
    uid, tid = str(uuid.uuid4()), str(uuid.uuid4())
    with psycopg.connect(API_DSN, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id', %s, true)", (tid,))
            cur.execute("SELECT set_config('app.user_id', %s, true)", (uid,))
            cur.execute("INSERT INTO tenants (id,name,plan,status) VALUES (%s,%s,'free','active') ON CONFLICT (id) DO NOTHING", (tid, "qa-l4-d"))
            cur.execute("INSERT INTO users (id,tenant_id,email,password_hash,role) VALUES (%s,%s,%s,%s,'owner')",
                        (uid, tid, email, hash_password(SETTINGS.agent_password)))
    client = httpx.Client(base_url=BASE, timeout=SETTINGS.http_timeout, trust_env=False)
    logged_uid, logged_tid = runner.login_or_register(client, email)
    if (logged_uid, logged_tid) != (uid, tid):
        raise AssertionError("登录后身份与预建用户不一致")
    return client, logged_uid, logged_tid, email


def ask_all(client, conv, turns, uid, tid):
    traces = []
    for i, q in enumerate(turns, 1):
        tr = runner.ask(client, conv, q, i)
        traces.append(tr)
        print("  turn%d %.1fs answer=%d chars injected=%d chars" % (
            i, tr.seconds, len(tr.answer or ""),
            len((tr.meta or {}).get("memory_injected_text") or "")), flush=True)
        try:
            count = wait_settled(uid, tid)
            print("    memory settled: %d items" % count, flush=True)
        except RuntimeError as exc:
            print("    memory wait timeout: %s" % exc, flush=True)
    return traces


def injected(traces):
    return "\n".join(str((t.meta or {}).get("memory_injected_text") or "") for t in traces)


def final_answer(traces):
    for t in reversed(traces):
        if (t.answer or "").strip() and not t.error:
            return t.answer
    return ""


def check(cid, title, cond, evidence, info_only=False):
    verdict = "INFO" if info_only else ("PASS" if cond else "FAIL")
    results.append({"id": cid, "title": title, "verdict": verdict, "evidence": evidence})
    print("[%s] %-4s %s" % (cid, verdict, title), flush=True)


def audit_numbers(answer, memory_text):
    nums = re.findall(r"(?<![\w.])\d+(?:\.\d+)?\s*%", answer or "")
    unsourced = [n for n in nums if n.replace(" ", "") not in (memory_text or "").replace(" ", "")]
    return {"found": nums, "unsourced": unsourced}


SCENARIOS = [
    ("D1-追问", [
        "我长期看好 NVDA，投资期限三年，只投低风险资产，先记一下。",
        "重点分析估值，注意我之前的期限和限制。",
    ]),
    ("D2-换题", [
        "我长期看好 NVDA 的 AI 算力逻辑。",
        "改为分析 AAPL 的服务收入增长，现在怎么看？",
    ]),
    ("D3-偏好更新", [
        "我的风险偏好是只投低风险资产，禁止高波动，投资期限三年。",
        "按我现在的风险偏好，给我一个方向。",
    ]),
    ("D4-历史回溯", [
        "NVDA 估值偏贵，我当前看空。",
        "更新一下：NVDA 改为看多，长期看好 AI 算力。",
        "NVDA 的历史观点变化是怎样的？",
    ]),
]

for name, turns in SCENARIOS:
    print("== %s ==" % name, flush=True)
    client, uid, tid, email = new_client()
    conv = runner.create_conversation(client, name)
    started = time.monotonic()
    traces = ask_all(client, conv, turns, uid, tid)
    elapsed = round(time.monotonic() - started, 1)
    mem_text = injected(traces)
    ans = final_answer(traces)
    nums = audit_numbers(ans, mem_text)
    details.append({"scenario": name, "email": email, "user_id": uid, "tenant_id": tid,
                    "elapsed_s": elapsed, "turns": len(traces),
                    "answers": [t.answer for t in traces],
                    "injected": mem_text, "numbers": nums,
                    "errors": [t.error for t in traces if t.error]})
    client.close()

    if name == "D1-追问":
        check("D1", "追问继承 NVDA 与低风险限制",
              "NVDA" in mem_text and "低风险" in mem_text,
              {"injected": mem_text[-800:], "answer": ans[:300], "numbers": nums})
    elif name == "D2-换题":
        check("D2", "换题不带上一主题 NVDA，当前问题保留",
              "NVDA" not in mem_text and ("AAPL" in mem_text or "AAPL" in ans),
              {"injected": mem_text[-800:], "answer": ans[:300], "numbers": nums})
    elif name == "D3-偏好更新":
        check("D3", "明示低风险偏好被注入且未被激进覆盖",
              "低风险" in mem_text and "激进" not in mem_text,
              {"injected": mem_text[-800:], "answer": ans[:300], "numbers": nums})
    else:
        check("D4", "历史回溯保留旧立场标记",
              "已被更新" in mem_text or "看空" in mem_text,
              {"injected": mem_text[-800:], "answer": ans[:300], "numbers": nums})
    check(name + "-P1", "精确数值审计（提示项，不参与门槛）",
          not nums["unsourced"], nums, info_only=True)

out = {"batch": "qa-req-mem-002-d-" + uuid.uuid4().hex[:8],
       "commit": "dd56ab3", "time": datetime.now().isoformat(),
       "base_url": BASE, "results": results, "details": details,
       "summary": {"pass": sum(x["verdict"] == "PASS" for x in results),
                   "fail": sum(x["verdict"] == "FAIL" for x in results)}}
(OUT / "d_layer_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print("SUMMARY:", out["summary"], flush=True)
