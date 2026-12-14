"""合并各专项轨迹为交付物 traces.jsonl（去除空行与损坏行）。"""
from __future__ import annotations

import json
from pathlib import Path

from lib_eval import OUT, now_iso

SOURCES = ["traces_main.jsonl", "traces_special.jsonl", "traces_t08.jsonl"]
DEST = OUT / "traces.jsonl"


def main() -> None:
    rows = []
    for name in SOURCES:
        p = OUT / name
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                rows.append({"ts": now_iso(), "phase": "corrupt_trace_line", "source": name, "raw": line[:200]})
    rows.sort(key=lambda r: str(r.get("ts") or ""))
    DEST.write_text("\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in rows) + "\n", encoding="utf-8")
    print(len(rows))


if __name__ == "__main__":
    main()
