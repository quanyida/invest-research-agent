from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
def dotenv_values(path, interpolate=False):
    pairs = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line=line.strip().removeprefix("export ")
        if not line or line.startswith("#") or "=" not in line:
            continue
        k,v=line.split("=",1)
        v=v.strip()
        if v[:1] in {chr(34),chr(39)} and v.count(v[:1])>=2:
            v=v.split(v[:1],2)[1]
        else:
            v=v.split(" #",1)[0].rstrip()
        pairs[k.strip()]=v
    return pairs



def main():
    ap = argparse.ArgumentParser(description="Verify artifacts against local credentials and package private replay evidence.")
    ap.add_argument("--run", required=True, type=Path)
    ap.add_argument("--proof", required=True, type=Path)
    ap.add_argument("--env", required=True, action="append", type=Path)
    ap.add_argument("--zip", required=True, type=Path)
    a = ap.parse_args()
    regex = re.compile(r"(key|token|secret|password|passwd|credential|dsn|database_url|^.*_db_url$)", re.I)
    values = {v.encode() for path in a.env for k, v in dotenv_values(path, interpolate=False).items()
              if regex.search(k) and v and len(v) >= 10 and not v.startswith(("your_", "replace_me"))}
    signatures = re.compile(rb"tvly-[A-Za-z0-9_-]{20,}|-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")
    entries = {}
    def include(path, name):
        data = path.read_bytes()
        if signatures.search(data) or any(v in data for v in values):
            raise SystemExit("potential credential in " + name + "; archive not created")
        entries[name] = data
    for root in ("live", "scores"):
        for arm in ("agent", "baseline"):
            files = [f for f in (a.run / root / arm).rglob("*") if f.is_file() and f.suffix in {".json", ".jsonl"}]
            if not files:
                raise SystemExit(f"missing native records: {root}/{arm}")
            for f in sorted(files):
                include(f, f.relative_to(a.run).as_posix())
    for f in sorted(a.proof.rglob("*")):
        if f.is_file() and f.suffix in {".json", ".jsonl", ".md", ".py"}:
            include(f, "experiment/" + f.relative_to(a.proof).as_posix())
    for name in ("protocol.json", "history-tool-trace.jsonl"):
        file = a.run / name
        if name == "protocol.json" or file.exists():
            include(file, name)
    checksum = "".join(hashlib.sha256(data).hexdigest() + "  " + name + chr(10)
                       for name, data in sorted(entries.items()))
    with ZipFile(a.zip, "x", compression=ZIP_DEFLATED, compresslevel=6) as z:
        for name, data in sorted(entries.items()):
            z.writestr(name, data)
        z.writestr("SHA256SUMS.txt", checksum)
    with ZipFile(a.zip) as z:
        assert z.testzip() is None
        assert len(z.namelist()) == len(entries) + 1
    print(f"verified_files={len(entries)} zip_bytes={a.zip.stat().st_size}")


if __name__ == "__main__":
    main()
