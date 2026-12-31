"""Render the nine AKShare stock Skill indexes from the pinned platform catalog.

Never fetch or register interfaces. Optionally compare a local, official docs
checkout (pinned or current) and print differences without changing the catalog.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/agent-service"))
from agent_service.tools.akshare.catalog import CATALOG_PATH, GROUP_DESCRIPTIONS, GROUP_SKILLS

SKILL_ROOT = ROOT / "services/agent-service/agent_service/tools/skill"
ENDPOINT = re.compile(r"^接口\s*[:：]\s*`?([A-Za-z_]\w*)`?\s*$", re.M)


def clean(value):
    return " ".join(str(value or "").split()).replace("|", "\\|")


def indexes(catalog):
    rows = catalog["interfaces"]
    if len(rows) != 392 or len({r["name"] for r in rows}) != 392:
        raise ValueError("Expected the pinned 392 distinct interfaces")
    mapped = {group: [] for group in GROUP_SKILLS}
    for row in rows:
        if row["doc_file"] not in {f"{g}.md" for g in GROUP_SKILLS}:
            raise ValueError(f"Unknown official documentation: {row['doc_file']}")
        mapped[Path(row["doc_file"]).stem].append(row)
    counts = {x["name"]: x["interface_count"] for x in catalog["files"]}
    for group, group_rows in mapped.items():
        if len(group_rows) != counts[group + ".md"]:
            raise ValueError(f"Missing or duplicate interfaces in {group}")
        title = GROUP_DESCRIPTIONS[group]
        doc_url = f"https://github.com/akfamily/akshare/blob/{catalog['commit']}/docs/data/stock/{group}.md"
        lines = [
            f"# {title}：接口索引（{len(group_rows)} 个）", "",
            f"由金融数据中台锁定目录生成。AKShare {catalog['akshare_version']}；[官方文档]({doc_url})。",
            "接口的用途来自官方目录；字段仅列出目录已声明的示例，不代表完整字段或变体契约。",
            "用接口名或明确的数据需求调用 discover_financial_tools；是否能注册以运行时契约核验为准。",
            "若目录存在但未通过契约核验，不能直接调用；完整参数以当前已注册 Tool Schema 或受控目录说明为准。", "",
            "| 官方接口 | 用途（目录说明） | 官方数据能力 / 字段示例（非完整契约） |",
            "|---|---|---|",
        ]
        for row in group_rows:
            fields = row.get("field_contract", {})
            explicit = fields.get("mode") == "explicit"
            examples = fields.get("fields", [])[:5] if explicit else []
            scope = clean(row["sections"][-1]) + "；" + ("、".join(clean(x) for x in examples) if examples else "字段以真实返回和契约为准")
            if row.get("file_related"):
                scope += "；文档线索需读取原文"
            lines.append(f"| [`{row['name']}`]({doc_url}#L{row['line']}) | {clean(row['description'])} | {scope} |")
        yield group, group_rows, "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--official-docs-dir", type=Path)
    args = parser.parse_args()
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf8"))
    changed = []
    for group, rows, body in indexes(catalog):
        path = SKILL_ROOT / GROUP_SKILLS[group] / "references/interface-index.md"
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf8") != body:
                changed.append(str(path.relative_to(ROOT)))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf8")
        if args.official_docs_dir:
            actual = ENDPOINT.findall((args.official_docs_dir / (group + ".md")).read_text(encoding="utf8"))
            expected = {r["name"] for r in rows}
            print(json.dumps({"group": group, "catalog": len(expected), "official": len(set(actual)),
                              "new_or_moved": sorted(set(actual) - expected),
                              "removed_or_moved": sorted(expected - set(actual)),
                              "duplicate_declarations": len(actual)-len(set(actual))}, ensure_ascii=False))
        else:
            print(group, len(rows))
    if changed:
        raise SystemExit("Outdated skill indexes: " + ", ".join(changed))


if __name__ == "__main__":
    main()
