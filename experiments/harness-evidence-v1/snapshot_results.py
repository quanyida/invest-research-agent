"""Copy verified public summaries only; never copy local credentials or raw evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scratch", type=Path)
    ap.add_argument("output", type=Path)
    a = ap.parse_args()
    source = a.scratch
    manifest = json.loads((source / "protocol.json").read_text(encoding="utf8"))
    RELEASE = ("pairs.jsonl", "summary.json", "report.md")
    if not manifest.get("live_collection_complete"):
        raise SystemExit("not a complete collection")
    for arm, expected in manifest["live_observation_sha256"].items():
        obs = source / "live" / arm / "observations.jsonl"
        if hashlib.sha256(obs.read_bytes()).hexdigest() != expected:
            raise SystemExit("collection trace changed")
    allowed = [source / "release" / name for name in RELEASE] + [source / "protocol.json"]
    secret_signature = re.compile(rb"tvly-[A-Za-z0-9_-]{16,}|-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")
    if any(secret_signature.search(item.read_bytes()) for item in allowed):
        raise SystemExit("credential signature found")
    a.output.mkdir(parents=True, exist_ok=False)
    for item in allowed:
        shutil.copyfile(item, a.output / item.name)


if __name__ == "__main__":
    main()
