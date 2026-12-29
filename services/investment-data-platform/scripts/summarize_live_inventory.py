"""Convert local per-interface live results into a scrubbed, reproducible acceptance report."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re


PLATFORM = Path(__file__).resolve().parents[1]
CATALOG = PLATFORM / "app/providers/catalog.json"
REPORT = PLATFORM / "docs/live-interface-test-report.md"
EVIDENCE = PLATFORM / "docs/live-interface-test-results.jsonl"
STATUSES = ("nonempty", "empty", "error", "blocked", "timeout", "not_run")
SAFE_WORD = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,78}$")
SAFE_TS = re.compile(r"^[0-9TZ:+. -]{10,40}$")
SAFE_HASH = re.compile(r"^[0-9a-f]{64}$")
NUM_FIELDS = ("column_count", "documented_field_count", "documented_field_overlap", "missing_documented_field_count", "common_documented_field_count",
              "common_documented_field_overlap", "common_missing_documented_field_count", "total_rows", "duration_ms")
LABELS = {
    "nonempty": "非空响应", "empty": "空结果", "error": "失败",
    "blocked": "受阻", "timeout": "超时", "not_run": "未运行",
}


def read_catalog(path):
    data = path.read_bytes()
    return json.loads(data), hashlib.sha256(data).hexdigest()


def identity(data):
    return {
        r["name"]: (r["example_params"], r["example_origin"], r["callable"], r["source_file"], r["source_line"])
        for r in data["interfaces"]
    }


def scrub(row, interfaces, commit, known_digests, *, stage):
    name = row.get("interface")
    status = row.get("status")
    digest = row.get("catalog_sha256")
    if name not in interfaces or status not in STATUSES[:-1] or digest not in known_digests or not SAFE_HASH.fullmatch(digest):
        raise ValueError("Invalid interface, outcome or catalog identity")
    if row.get("commit") != commit or row.get("case_origin") != interfaces[name]["example_origin"]:
        raise ValueError(f"Live evidence mismatch for {name}")
    out = {
        "interface": name,
        "stage": stage,
        "status": status,
        "commit": commit,
        "catalog_sha256": digest,
        "case_origin": row.get("case_origin"),
    }
    if SAFE_TS.fullmatch(row.get("started_at", "")):
        out["started_at"] = row["started_at"]
    for field in ("output_type", "error_code", "upstream_type", "error_type", "envelope_status",
                  "expected_response_type", "observed_response_type", "type_contract_status",
                  "field_contract_mode", "field_contract_status", "common_field_status"):
        val = row.get(field)
        if isinstance(val, str) and SAFE_WORD.fullmatch(val):
            out[field] = val
    for field in NUM_FIELDS:
        val = row.get(field)
        if type(val) is int and val >= 0:
            out[field] = val
    return out


def read_records(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if len({row.get("interface") for row in rows}) != len(rows):
        raise ValueError(f"Duplicate interface in one run: {path.name}")
    return rows


def aggregate(catalog, digest, additional, result_paths, legacy):
    rows = catalog["interfaces"]
    interfaces = {r["name"]: r for r in rows}
    known = {digest}
    for source in additional:
        equivalent, alternative_digest = read_catalog(source)
        if equivalent["commit"] != catalog["commit"] or identity(equivalent) != identity(catalog):
            raise ValueError("Earlier catalog does not have identical callable cases")
        known.add(alternative_digest)
    old_rows = {r["interface"]: r for r in read_records(legacy)} if legacy else {}
    all_attempts = defaultdict(list)
    retained = set()
    for batch, path in enumerate(result_paths):
        for row in read_records(path):
            n = row["interface"]
            if batch == 0 and n in old_rows:
                if row != old_rows[n]:
                    raise ValueError("Original report prefix was changed")
                phase = "isolated_process"
                retained.add(n)
            else:
                phase = "warm_process" if batch == 0 and old_rows else "initial" if batch == 0 else f"rerun_{batch}"
            all_attempts[n].append(scrub(row, interfaces, catalog["commit"], known, stage=phase))
    if old_rows.keys() != retained:
        raise ValueError("Not all originally completed records survived the resume")
    results = []
    for entry in rows:
        attempts = all_attempts.get(entry["name"], [])
        results.append(dict(
            interface=entry["name"], doc_file=entry["doc_file"], case_origin=entry["example_origin"],
            status=attempts[-1]["status"] if attempts else "not_run", attempts=attempts,
        ))
    return results


def render(catalog, results, evidence_name="live-interface-test-results.jsonl"):
    rows = catalog["interfaces"]
    outcomes = Counter(row["status"] for row in results)
    total = len(rows)
    attempted = total - outcomes["not_run"]
    first_pass = Counter(r["attempts"][0]["status"] if r["attempts"] else "not_run" for r in results)
    collected = sum(len(result["attempts"]) for result in results)
    started = sorted(attempt["started_at"] for result in results for attempt in result["attempts"] if "started_at" in attempt)
    case_failures = Counter()
    hashes = set()
    stages = Counter()
    for row in results:
        for attempt in row["attempts"]:
            hashes.add(attempt["catalog_sha256"])
            stages[attempt["stage"]] += 1
        if row["attempts"] and row["status"] in {"error", "blocked", "timeout"}:
            last = row["attempts"][-1]
            case_failures[(row["status"], last.get("error_code", "UNCLASSIFIED"),
                           last.get("upstream_type") or last.get("error_type") or "—")] += 1
    lines = [
        "# AKShare 股票接口真实调用验收", "",
        f"- 官方固定版本：\x60{catalog['akshare_version']}\x60；提交 \x60{catalog['commit']}\x60。",
        f"- 目录：{len(catalog['files'])} 个文件，{total} 个接口；{attempted}/{total} 有真实验收进程记录，"
        f"共 {collected} 次执行记录。未运行不计作真实通过。",
        f"- 非空且通过 Envelope、实际接口、缓存绕过与分页结构校验：{outcomes['nonempty']}/{attempted}"
        + (f"（{outcomes['nonempty'] / attempted:.1%}）。" if attempted else "（无运行，不计算比率）。"),
    ]
    attempts_with_contract = [a for r in results for a in r["attempts"][-1:] if "envelope_status" in a]
    if attempts_with_contract:
        types = Counter(a.get("type_contract_status") for a in attempts_with_contract)
        fields = Counter(a.get("field_contract_status") for a in attempts_with_contract)
        full_match = sum(a.get("type_contract_status") == "match" and a.get("field_contract_status") == "match"
                         for a in attempts_with_contract)
        flagged = sum(a.get("type_contract_status") == "mismatch" or a.get("field_contract_status") == "mismatch" or a.get("common_field_status") == "mismatch"
                      for a in attempts_with_contract)
        lines.extend([
            f"- 通过通用 Envelope 的接口：{len(attempts_with_contract)}（包含空结果）。",
            "- 实际类型对照：" + "，".join(f"{k} {v}" for k, v in sorted(types.items())) + "。",
            "- 文档字段对照：" + "，".join(f"{k} {v}" for k, v in sorted(fields.items())) + "。",
            f"- 类型和明确字段均匹配：{full_match}；类型、选定字段或公共字段不匹配：{flagged}。",
            f"- 无法确定或没有文档化字段的变体：{fields['unresolved_variant']}；不计入字段通过数。",
            "- 未能确定变体时，仅单独检查公共字段，结果不升级为变体匹配。动态字段及无列空结果也不推断通过。",
            "- 每个不匹配项的已声明字段数、命中数和缺失数见脱敏证据。这些是结构变化提示，不代表财务数字错误。",
        ])
    if any(len(result["attempts"]) > 1 for result in results):
        lines.append("- 首轮结果（保留原始状态）：" + "，".join(f"{LABELS[s]} {first_pass[s]}" for s in STATUSES) + "。")
    if started:
        lines.append(f"- UTC 开始时间范围：{started[0]} 至 {started[-1]}。")
    if stages:
        lines.append("- 执行阶段：" + "，".join(f"\x60{stage}\x60 {n}" for stage, n in sorted(stages.items())) + "。")
    if stages.get("isolated_process"):
        lines.append("- 首轮前段单独启动 Python；后段使用不超过 3 个复用进程、每接口 22 秒上限。"
                     "首次 Windows 临时目录阻塞保留原样，只在后续单独复核，不纳入运行速度对比。")
    lines.extend([
        "- 使用 AKShare 固定源码和项目实际 DataService，官方示例或源码默认参数，绕过缓存，仅验证一行预览。"
        " 空返回、上游异常、环境受阻和绝对超时分别统计，不冒充成功。",
        "- 本报告只记录接口名、状态、类型、行列数量、耗时、错误分类。"
        f" [逐接口证据]({evidence_name}) 不包含真实响应、查询参数、账户资料或密钥。",
        "- [本地覆盖台账](akshare-stock-api-inventory.md) 的 392 个独立离线合约用例用于签名和路由核验；"
        "离线通过不计入真实通过率。",
        "", "## 按官方文档汇总", "",
        "| 官方文档 | 接口数 | " + " | ".join(LABELS[s] for s in STATUSES) + " |",
        "|---|---:|" + "---:|" * len(STATUSES),
    ])
    by_file = defaultdict(Counter)
    for row in results:
        by_file[row["doc_file"]][row["status"]] += 1
    for fi in catalog["files"]:
        counts = by_file[fi["name"]]
        lines.append(f"| {fi['name']} | {fi['interface_count']} | " +
                     " | ".join(str(counts[s]) for s in STATUSES) + " |")
    lines.append(f"| **汇总** | **{total}** | " + " | ".join(f"**{outcomes[s]}**" for s in STATUSES) + " |")
    lines.extend(["", "## 失败与受阻分类", "", "| 结果 | 错误代码 | 异常类型 | 数量 |", "|---|---|---|---:|"])
    for (status, code, err), n in case_failures.most_common():
        lines.append(f"| {LABELS[status]} | \x60{code}\x60 | \x60{err}\x60 | {n} |")
    if not case_failures:
        lines.append("| — | — | — | 0 |")
    lines.extend([
        "", "上游限流、不返回数据和本机权限需要分别处理。不能由一个异常类型推定 HTTP 状态，"
        "也不能用重试抹去先前失败；重跑只改变该接口汇总的最终状态，所有执行记录保留。",
        "", "## 复现", "",
        "\x60\x60\x60powershell",
        "python scripts/run_live_inventory.py --source <解压后的固定官方源码> --workers 3 --timeout 22 --report <结果JSONL>",
        "python scripts/summarize_live_inventory.py --results <结果JSONL> --report <新报告.md> --evidence <新脱敏记录.jsonl>",
        "\x60\x60\x60",
        "",
        "续跑加 \x60--resume\x60；只对本机环境受阻的接口再次验收时，"
        "使用独立结果文件及 \x60--retry-blocked-from\x60，不反复请求明确限流的接口。"
        "最终报告可用多个 \x60--results\x60 合并，原始冷启动阶段可用 \x60--legacy-results\x60 证实未覆盖原结果。",
        "静态元数据改善而可调用映射、源码、案例不变时，用 \x60--equivalent-catalog\x60 传入此前目录；"
        "工具拒绝混用不同固定提交、接口集或案例。列数量与字段重合度以各次执行记录的目录哈希为准。",
    ])
    if hashes:
        lines.extend(["", "已参与真实运行的目录 SHA-256：", ""] + [f"- \x60{h}\x60" for h in sorted(hashes)])
    return "\n".join(lines) + "\n"


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--catalog", type=Path, default=CATALOG)
    args.add_argument("--equivalent-catalog", type=Path, action="append", default=[])
    args.add_argument("--results", type=Path, action="append", required=True)
    args.add_argument("--legacy-results", type=Path)
    args.add_argument("--report", type=Path, required=True)
    args.add_argument("--evidence", type=Path, required=True)
    opts = args.parse_args()
    catalog, digest = read_catalog(opts.catalog)
    results = aggregate(catalog, digest, opts.equivalent_catalog, opts.results, opts.legacy_results)
    for output in (opts.report, opts.evidence):
        output.parent.mkdir(parents=True, exist_ok=True)
    opts.report.write_text(render(catalog, results, opts.evidence.name), encoding="utf-8", newline="\n")
    opts.evidence.write_text("\n".join(json.dumps(row, ensure_ascii=False, sort_keys=True) for row in results) + "\n",
                             encoding="utf-8", newline="\n")
    print(dict(sorted(Counter(r["status"] for r in results).items())))


if __name__ == "__main__":
    main()
