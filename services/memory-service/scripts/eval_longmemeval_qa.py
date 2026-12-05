# -*- coding: utf-8 -*-
"""LongMemEval-S 端到端问答评测（reader + judge）。

检索复用 eval_longmemeval.py 产出的 jsonl（top-k 命中的 session_id），
再按 session_id 从服务里取原文拼 prompt。reader / judge 的 prompt 复刻
官方 xiaowu0162/LongMemEval 的 run_generation.py 与 evaluate_qa.py，
差异只有两点，已在本文件标注：
  1. judge 的 max_tokens 放宽（本地模型是 reasoning 模型，10 token 不够）；
  2. 官方 flat-session 会把检索命中按 session 日期排序后拼接，这里同样排序。

用法：
    python scripts/eval_longmemeval_qa.py --data ../../.eval_data/longmemeval_s.json \
        --retrieval ../../.eval_data/lme_eval_fullA_k10.jsonl --limit 50
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

MEMSVC = os.getenv("MEMSVC_URL", "http://127.0.0.1:8765").rstrip("/")
LLM_BASE = os.getenv("EVAL_LLM_BASE", "http://localhost:20128/v1").rstrip("/")
LLM_KEY = os.getenv("EVAL_LLM_KEY", "")
LLM_MODEL = os.getenv("EVAL_LLM_MODEL", "scnet/SCNet-Max")
READER_MAX_CHARS = int(os.getenv("EVAL_READER_MAX_CHARS", "60000"))


# ---------------- 官方 prompt（逐字复刻） ----------------

READER_TEMPLATE = (
    "I will give you several history chats between you and a user. "
    "Please answer the question based on the relevant chat history.\n\n\n"
    "History Chats:\n\n{history}\n\n"
    "Current Date: {current_date}\n"
    "Question: {question}\n"
    "Answer:"
)

JUDGE_TEMPLATES = {
    "single-session-user": (
        "I will give you a question, a correct answer, and a response from a model. "
        "Please answer yes if the response contains the correct answer. Otherwise, answer no. "
        "If the response is equivalent to the correct answer or contains all the intermediate steps "
        "to get the correct answer, you should also answer yes. If the response only contains a subset "
        "of the information required by the answer, answer no. \n\n"
        "Question: {question}\n\nCorrect Answer: {answer}\n\nModel Response: {response}\n\n"
        "Is the model response correct? Answer yes or no only."
    ),
    "temporal-reasoning": (
        "I will give you a question, a correct answer, and a response from a model. "
        "Please answer yes if the response contains the correct answer. Otherwise, answer no. "
        "If the response is equivalent to the correct answer or contains all the intermediate steps to "
        "get the correct answer, you should also answer yes. If the response only contains a subset of "
        "the information required by the answer, answer no. In addition, do not penalize off-by-one errors "
        "for the number of days. If the question asks for the number of days/weeks/months, etc., and the "
        "model makes off-by-one errors (e.g., predicting 19 days when the answer is 18), the model's "
        "response is still correct. \n\n"
        "Question: {question}\n\nCorrect Answer: {answer}\n\nModel Response: {response}\n\n"
        "Is the model response correct? Answer yes or no only."
    ),
    "knowledge-update": (
        "I will give you a question, a correct answer, and a response from a model. "
        "Please answer yes if the response contains the correct answer. Otherwise, answer no. "
        "If the response contains some previous information along with an updated answer, the response "
        "should be considered as correct as long as the updated answer is the required answer.\n\n"
        "Question: {question}\n\nCorrect Answer: {answer}\n\nModel Response: {response}\n\n"
        "Is the model response correct? Answer yes or no only."
    ),
    "single-session-preference": (
        "I will give you a question, a rubric for desired personalized response, and a response from a model. "
        "Please answer yes if the response satisfies the desired response. Otherwise, answer no. "
        "The model does not need to reflect all the points in the rubric. The response is correct as long as "
        "it recalls and utilizes the user's personal information correctly.\n\n"
        "Question: {question}\n\nRubric: {answer}\n\nModel Response: {response}\n\n"
        "Is the model response correct? Answer yes or no only."
    ),
}
JUDGE_ABSTENTION = (
    "I will give you an unanswerable question, an explanation, and a response from a model. "
    "Please answer yes if the model correctly identifies the question as unanswerable. "
    "The model could say that the information is incomplete, or some other information is given but "
    "the asked information is not.\n\n"
    "Question: {question}\n\nExplanation: {answer}\n\nModel Response: {response}\n\n"
    "Does the model correctly identify the question as unanswerable? Answer yes or no only."
)


def judge_prompt(qtype: str, question: str, answer: str, response: str, abstention: bool) -> str:
    if abstention:
        return JUDGE_ABSTENTION.format(question=question, answer=answer, response=response)
    template = JUDGE_TEMPLATES.get(qtype)
    if template is None:  # multi-session / single-session-assistant 用通用模板
        template = JUDGE_TEMPLATES["single-session-user"]
    return template.format(question=question, answer=answer, response=response)


# ---------------- 调用 ----------------

def llm(prompt: str, max_tokens: int) -> str:
    body = {
        "model": LLM_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "max_tokens": max_tokens,
        # 本地模型是推理模型：不关思考会把 token 全花在 reasoning 上，content 为空
        "enable_thinking": False,
    }
    for attempt in range(4):
        try:
            resp = requests.post(
                f"{LLM_BASE}/chat/completions",
                json=body,
                headers={"Authorization": f"Bearer {LLM_KEY}"},
                timeout=45,
            )
            if resp.status_code == 429:
                time.sleep(2 + attempt)
                continue
            resp.raise_for_status()
            text = resp.text
            # 网关偶尔会在 JSON 后面追加 SSE 尾巴
            start = text.find("{")
            end = text.rfind("}")
            payload = json.loads(text[start:end + 1])
            content = (payload["choices"][0]["message"].get("content") or "").strip()
            if content:
                return content
            # 空输出当作失败重试：judge 题上会把"yes"误判成"no"
        except Exception:
            if attempt == 3:
                raise
        time.sleep(3 * (attempt + 1))
    return ""


def fetch_chunks(user_id: str, question: str, top_k: int) -> list[dict]:
    resp = requests.post(
        f"{MEMSVC}/search",
        json={"user_id": user_id, "query": question, "top_k": top_k},
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json()["hits"]


def build_history(hits: list[dict]) -> str:
    def key(hit: dict):
        meta = hit.get("metadata") or {}
        return (meta.get("date", ""), meta.get("index", 0), meta.get("part", 0))

    ordered = sorted(hits, key=key)
    parts = []
    for i, hit in enumerate(ordered, 1):
        meta = hit.get("metadata") or {}
        date = meta.get("date", "")
        parts.append(
            f"### Session {i}:\nSession Date: {date}\nSession Content:\n{hit['content']}\n"
        )
    history = "\n".join(parts)
    if len(history) > READER_MAX_CHARS:
        history = history[:READER_MAX_CHARS]
    return history


# ---------------- 主流程 ----------------

def run_one(example: dict, retrieval_row: dict, run_tags: list[str], top_k: int) -> dict:
    qid = str(example["question_id"])
    # 评测明细可能混了多个写入批次（各自 run_tag 不同），逐个探测非空的 user_id
    raw: list[dict] = []
    used_tag = ""
    for tag in run_tags:
        user_id = f"lme-{tag}-{qid}"
        raw = fetch_chunks(user_id, example["question"], min(50, top_k * 5))
        if raw:
            used_tag = tag
            break
    order = []
    for hit in raw:
        sid = str(hit.get("session_id"))
        if sid not in order:
            order.append(sid)
    keep = set(order[:top_k])
    hits = [h for h in raw if str(h.get("session_id")) in keep]
    history = build_history(hits)

    prompt = READER_TEMPLATE.format(
        history=history,
        current_date=example.get("question_date", ""),
        question=example["question"],
    )
    t_reader = time.monotonic()
    hypothesis = llm(prompt, 1200)
    if not hypothesis.strip():  # 偶发空输出，重试一次
        hypothesis = llm(prompt, 1200)
    reader_s = round(time.monotonic() - t_reader, 1)

    abstention = "_abs" in qid
    jp = judge_prompt(
        example.get("question_type", ""),
        example["question"],
        str(example.get("answer", "")),
        hypothesis,
        abstention,
    )
    t_judge = time.monotonic()
    label_text = llm(jp, 512)
    judge_s = round(time.monotonic() - t_judge, 1)
    correct = "yes" in label_text.lower()[:40]

    return {
        "question_id": qid,
        "question_type": example.get("question_type", "unknown"),
        "abstention": abstention,
        "user_tag": used_tag,
        "hypothesis": hypothesis[:500],
        "judge_raw": label_text[:200],
        "correct": correct,
        "recall_any": bool(retrieval_row and (retrieval_row.get("any@5") or retrieval_row.get("all_hit"))),
        "history_chars": len(history),
        "reader_seconds": reader_s,
        "judge_seconds": judge_s,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default=".eval_data/longmemeval_s.json")
    parser.add_argument("--retrieval", required=True)
    parser.add_argument("--limit", type=int, default=0, help="0 表示全部")
    parser.add_argument("--per-type", type=int, default=0, help="每类随机抽 N 道；0 表示不抽样")
    parser.add_argument("--seed", type=int, default=20261205, help="分层抽样随机种子")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    project = Path(__file__).resolve().parents[3]

    def resolve(p: str) -> Path:
        path = Path(p)
        return path if path.is_absolute() else (project / p).resolve()

    data = json.loads(resolve(args.data).read_text(encoding="utf-8"))
    retrieval = {}
    retr_path = resolve(args.retrieval)
    run_tag = ""
    for line in retr_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        retrieval[row["question_id"]] = row
        if not run_tag and "_" in retr_path.name:
            match = re.search(r"lme_eval_([0-9A-Za-z]+)_k\d+", retr_path.name)
            if match:
                run_tag = match.group(1)
    if not run_tag:
        raise SystemExit("无法从检索文件名推断 run_tag")
    # 明细可能由多次运行拼接而成，各批次的 run_tag 不同；汇总文件里记录了最后一批
    run_tags = [run_tag]
    summary_src = retr_path.with_name(retr_path.name.replace(".jsonl", ".summary.json"))
    if summary_src.exists():
        try:
            t = json.loads(summary_src.read_text(encoding="utf-8")).get("run_tag")
            if t and t not in run_tags:
                run_tags.append(t)
        except Exception:
            pass
    print(f"run_tag={run_tag} 检索题数={len(retrieval)} 候选批次={run_tags}")

    qid2ex = {str(e["question_id"]): e for e in data}
    targets = [qid for qid in retrieval if qid in qid2ex]
    targets.sort()
    if args.per_type:
        # 分层随机抽样：每类抽 --per-type 道，保证六类全覆盖
        rng = random.Random(args.seed)
        buckets: dict[str, list[str]] = defaultdict(list)
        for qid in targets:
            buckets[qid2ex[qid].get("question_type", "unknown")].append(qid)
        picked: list[str] = []
        for t in sorted(buckets):
            pool = sorted(buckets[t])
            take = min(args.per_type, len(pool))
            picked.extend(rng.sample(pool, take))
            print(f"  抽样 {t:<26} 池={len(pool):3d} 取={take}")
        targets = sorted(picked)
        print(f"分层随机抽样 seed={args.seed} 每类={args.per_type} 合计={len(targets)}")
    if args.limit:
        targets = targets[:args.limit]

    out_path = resolve(args.out) if args.out else retr_path.with_name(
        f"lme_qa_{run_tag}_k{args.top_k}.jsonl"
    )
    done = set()
    rows = []
    if out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                rows.append(row)
                done.add(row["question_id"])
        print(f"已完成 {len(done)} 题，继续剩余")
    todo = [q for q in targets if q not in done]
    print(f"本次待跑 {len(todo)} 题 -> {out_path}")

    started = time.monotonic()
    with out_path.open("a", encoding="utf-8") as fh, ThreadPoolExecutor(args.workers) as pool:
        futures = {
            pool.submit(run_one, qid2ex[q], retrieval[q], run_tags, args.top_k): q for q in todo
        }
        for i, fut in enumerate(futures, 1):
            qid = futures[fut]
            try:
                row = fut.result(timeout=300)
            except Exception as exc:  # 不中断整批
                print(f"  ! {qid} 失败: {exc}", flush=True)
                continue
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
            rows.append(row)
            print(
                f"[{i}/{len(todo)}] {row['question_type']:<24} "
                f"correct={int(row['correct'])} recall_any={int(row['recall_any'])} "
                f"chars={row['history_chars']} reader={row['reader_seconds']}s "
                f"judge={row['judge_seconds']}s",
                flush=True,
            )

    # 汇总口径：官方主指标按 question_type 统计；abstention 单列
    def agg(group: list[dict]) -> dict:
        n = len(group)
        if not n:
            return {"n": 0}
        return {
            "n": n,
            "accuracy": round(sum(1 for r in group if r["correct"]) / n, 4),
            "recall_any": round(sum(1 for r in group if r["recall_any"]) / n, 4),
            "avg_history_chars": int(sum(r["history_chars"] for r in group) / n),
        }

    normal = [r for r in rows if not r["abstention"]]
    abst = [r for r in rows if r["abstention"]]
    by_type: dict[str, list[dict]] = defaultdict(list)
    for row in normal:
        by_type[row["question_type"]].append(row)

    summary = {
        "run_tag": run_tag,
        "top_k": args.top_k,
        "questions": len(rows),
        "overall": agg(normal),
        "abstention": agg(abst),
        "by_type": {k: agg(v) for k, v in sorted(by_type.items())},
        "elapsed_seconds": round(time.monotonic() - started, 1),
        "reader_model": LLM_MODEL,
    }
    summary_path = out_path.with_suffix(".summary.json")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n===== 汇总 =====")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
