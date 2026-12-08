# -*- coding: utf-8 -*-
"""用 LongMemEval-S 评测记忆服务的检索召回。

每题独立 user_id（lme-<run>-<question_id>），把 haystack 里的 session 写成 memory，
用 question 检索，统计 gold session 的召回。

两个必须处理的现实约束（实测于 2026-12-05）：
  1. bge-m3 单条输入上限 8192 token，60.8% 的 session 超过 8k 字符，
     直接整段写入会被 SiliconFlow 返回 400。默认按 --chunk-chars 切块，
     同一 session 的多个块共享 session_id，检索后按 session_id 聚合去重。
  2. 免费 embedding 额度有 TPM 限制，全量 500 题约 1.11 亿 token（25,112 个 session），
     跑不完。用 --per-type 做分层抽样。

用法：
    python scripts/eval_longmemeval.py --per-type 10 --top-k 10
    python scripts/eval_longmemeval.py --per-type 10 --chunk-chars 0   # 不切块（会大量 400）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from collections import defaultdict
from pathlib import Path

import requests

BASE = os.getenv("MEMSVC_URL", "http://127.0.0.1:8765").rstrip("/")
TIMEOUT = float(os.getenv("MEMSVC_EVAL_TIMEOUT", "180"))
RETRIES = 4


# ---------------- 数据 ----------------

def session_text(date: str, turns: list[dict]) -> str:
    lines = [f"[{date}]"]
    for turn in turns:
        content = (turn.get("content") or "").strip()
        if content:
            lines.append(f"{turn.get('role', 'user')}: {content}")
    return "\n".join(lines)


def split_turns(text: str, limit: int) -> list[str]:
    """按轮切块：保留日期头，块控制在 limit 字符内。"""
    if limit <= 0 or len(text) <= limit:
        return [text]
    head, *body = text.split("\n")
    chunks, buf = [], []
    size = len(head)
    for line in body:
        if size + len(line) + 1 > limit and buf:
            chunks.append(head + "\n" + "\n".join(buf))
            buf, size = [], len(head)
        buf.append(line)
        size += len(line) + 1
    if buf:
        chunks.append(head + "\n" + "\n".join(buf))
    # 单轮本身超长时硬截断
    return [c[:limit] for c in chunks] or [text[:limit]]


def load_data(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        for key in ("data", "questions", "examples"):
            if key in data:
                return list(data[key])
    return list(data)


# ---------------- 服务调用 ----------------

def post(path: str, payload: dict) -> dict:
    last: Exception | None = None
    for attempt in range(RETRIES):
        try:
            resp = requests.post(BASE + path, json=payload, timeout=TIMEOUT)
            if resp.status_code in (429, 500, 502, 503, 504):
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:120]}")
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{path} 重试耗尽: {last}")


def ingest(user_id: str, sessions: list[list[dict]], dates: list[str],
           session_ids: list[str], chunk_chars: int) -> dict:
    items = []
    for idx, turns in enumerate(sessions):
        date = dates[idx] if idx < len(dates) else ""
        sid = session_ids[idx] if idx < len(session_ids) else f"s{idx}"
        for part, chunk in enumerate(split_turns(session_text(date, turns), chunk_chars)):
            items.append(
                {
                    "user_id": user_id,
                    "content": chunk,
                    "kind": "episode",
                    "session_id": sid,
                    "metadata": {"date": date, "session_id": sid,
                                 "index": idx, "part": part},
                    "dedupe_threshold": None,
                }
            )

    started = time.monotonic()
    written = failed = 0
    for start in range(0, len(items), 30):
        batch = items[start:start + 30]
        try:
            written += post("/memories/batch", {"items": batch})["inserted"]
            continue
        except Exception:
            pass
        # 整批失败：逐条重试，仍失败再截半
        for item in batch:
            ok = False
            for limit in (None, 3000, 1200):
                payload = dict(item)
                if limit:
                    payload["content"] = payload["content"][:limit]
                try:
                    post("/memories", payload)
                    ok = True
                    break
                except Exception:
                    continue
            written += 1 if ok else 0
            failed += 0 if ok else 1

    return {
        "sessions": len(sessions),
        "chunks": len(items),
        "written": written,
        "failed": failed,
        "seconds": round(time.monotonic() - started, 2),
    }


def search(
    user_id: str, question: str, top_k: int, min_score: float | None = None,
    hybrid: bool = True,
) -> list[dict]:
    body: dict = {"user_id": user_id, "query": question, "top_k": top_k}
    if min_score is not None:
        body["min_score"] = min_score
    if not hybrid:
        body["hybrid"] = False
    return post("/search", body)["hits"]


def rank_sessions(hits: list[dict]) -> list[str]:
    """按命中顺序去重 session_id，得到 session 级排序。"""
    seen, order = set(), []
    for hit in hits:
        sid = str(hit.get("session_id"))
        if sid not in seen:
            seen.add(sid)
            order.append(sid)
    return order


# ---------------- 评测 ----------------

def evaluate(
    example: dict,
    run_tag: str,
    top_k: int,
    chunk_chars: int,
    *,
    reuse: bool = False,
    min_score: float | None = None,
    hybrid: bool = True,
) -> dict:
    qid = str(example["question_id"])
    user_id = f"lme-{run_tag}-{qid}"
    sessions = example.get("haystack_sessions") or []
    gold = [str(x) for x in (example.get("answer_session_ids") or [])]

    if reuse:
        # 只检索：沿用库里已有向量，不重复写入（省 embedding 费用）
        info = {"sessions": len(sessions), "chunks": 0, "written": 0,
                "failed": 0, "seconds": 0.0, "reused": True}
    else:
        info = ingest(
            user_id, sessions,
            example.get("haystack_dates") or [],
            [str(x) for x in (example.get("haystack_session_ids") or [])],
            chunk_chars,
        )

    started = time.monotonic()
    # 多取一些块，聚合后仍能凑够 top_k 个 session
    hits = search(
        user_id, example["question"], min(50, top_k * 5), min_score, hybrid,
    )
    ranked = rank_sessions(hits)[:top_k]
    search_ms = (time.monotonic() - started) * 1000

    ranks = {g: next((i + 1 for i, sid in enumerate(ranked) if sid == g), None) for g in gold}
    return {
        "question_id": qid,
        "question_type": example.get("question_type", "unknown"),
        **info,
        "search_ms": round(search_ms, 1),
        "gold": gold,
        "top": ranked,
        "ranks": ranks,
        "recall@1": sum(1 for r in ranks.values() if r == 1) / max(1, len(gold)),
        "recall@5": sum(1 for r in ranks.values() if r and r <= 5) / max(1, len(gold)),
        f"recall@{top_k}": sum(1 for r in ranks.values() if r) / max(1, len(gold)),
        "any@1": float(any(r == 1 for r in ranks.values())),
        "any@5": float(any(r and r <= 5 for r in ranks.values())),
    }


def summarize(rows: list[dict], top_k: int) -> dict:
    by_type: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_type[row["question_type"]].append(row)

    def agg(group: list[dict]) -> dict:
        n = len(group)
        if not n:
            return {"n": 0}
        return {
            "n": n,
            "recall@1": round(sum(r["recall@1"] for r in group) / n, 4),
            "recall@5": round(sum(r["recall@5"] for r in group) / n, 4),
            f"recall@{top_k}": round(sum(r[f"recall@{top_k}"] for r in group) / n, 4),
            "any@1": round(sum(r["any@1"] for r in group) / n, 4),
            "any@5": round(sum(r["any@5"] for r in group) / n, 4),
            "avg_sessions": round(sum(r["sessions"] for r in group) / n, 1),
            "avg_chunks": round(sum(r["chunks"] for r in group) / n, 1),
            "avg_search_ms": round(sum(r["search_ms"] for r in group) / n, 1),
        }

    return {
        "overall": agg(rows),
        "by_type": {k: agg(v) for k, v in sorted(by_type.items())},
        "total_chunks": sum(r["chunks"] for r in rows),
        "failed_writes": sum(r["failed"] for r in rows),
        "total_ingest_seconds": round(sum(r["seconds"] for r in rows), 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default=".eval_data/longmemeval_s.json")
    parser.add_argument("--limit", type=int, default=0, help="0 表示不按题数限制")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--per-type", type=int, default=0, help=">0 时每类各取 N 题")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--chunk-chars", type=int, default=6000,
                        help="超过该字符数的 session 切块；0 表示不切")
    parser.add_argument("--out", default="")
    parser.add_argument("--run-tag", default="")
    parser.add_argument("--reuse", action="store_true",
                        help="只检索不写入：复用库里 lme-<run-tag>-* 的既有向量（必须显式给 --run-tag）")
    parser.add_argument("--min-score", type=float, default=None,
                        help="向量软门槛，不传则用服务端默认")
    parser.add_argument("--no-hybrid", action="store_true",
                        help="只走向量路（关掉关键词融合），用于 A/B 对照")
    args = parser.parse_args()

    if args.reuse and not args.run_tag:
        parser.error("--reuse 必须配合 --run-tag（库里已有的那批 user_id 前缀）")

    project = Path(__file__).resolve().parents[3]
    data_path = Path(args.data)
    if not data_path.is_absolute():
        data_path = (project / args.data).resolve()
    rows_all = load_data(data_path)

    if args.per_type > 0:
        picked, seen = [], defaultdict(int)
        for item in rows_all:
            if "_abs" in str(item.get("question_id")):
                continue  # 弃权题没有 gold session
            qtype = item.get("question_type", "unknown")
            if seen[qtype] < args.per_type:
                picked.append(item)
                seen[qtype] += 1
        subset = picked
    else:
        subset = [x for x in rows_all if "_abs" not in str(x.get("question_id"))]
        subset = subset[args.offset: args.offset + args.limit] if args.limit else subset

    run_tag = args.run_tag or uuid.uuid4().hex[:8]
    out_path = Path(args.out) if args.out else data_path.with_name(
        f"lme_eval_{run_tag}_k{args.top_k}.jsonl"
    )
    out_path = out_path if out_path.is_absolute() else (project / out_path)

    print(f"数据集 {data_path.name}：共 {len(rows_all)} 题，本次 {len(subset)} 题")
    print(f"run_tag={run_tag} top_k={args.top_k} chunk_chars={args.chunk_chars}")
    print(f"结果 -> {out_path}")

    done, rows = set(), []
    if out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                rows.append(row)
                done.add(row["question_id"])
        print(f"已完成 {len(done)} 题，跳过")

    started = time.monotonic()
    with out_path.open("a", encoding="utf-8") as fh:
        for i, example in enumerate(subset, 1):
            qid = str(example["question_id"])
            if qid in done:
                continue
            try:
                row = evaluate(
                    example, run_tag, args.top_k, args.chunk_chars,
                    reuse=args.reuse, min_score=args.min_score,
                    hybrid=not args.no_hybrid,
                )
            except Exception as exc:  # noqa: BLE001
                print(f"[{i}/{len(subset)}] {qid} 失败: {exc}", flush=True)
                continue
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
            rows.append(row)
            print(
                f"[{i}/{len(subset)}] {row['question_type']:<24} "
                f"chunks={row['chunks']:<3} fail={row['failed']} "
                f"r@1={row['recall@1']:.2f} r@5={row['recall@5']:.2f} "
                f"search={row['search_ms']:.0f}ms",
                flush=True,
            )

    summary = summarize(rows, args.top_k)
    summary.update({
        "run_tag": run_tag,
        "top_k": args.top_k,
        "chunk_chars": args.chunk_chars,
        "questions": len(rows),
        "elapsed_seconds": round(time.monotonic() - started, 1),
    })
    summary_path = out_path.with_suffix(".summary.json")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n===== 汇总 =====")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\n明细 {out_path}\n汇总 {summary_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
