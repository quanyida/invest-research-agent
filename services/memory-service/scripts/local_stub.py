# -*- coding: utf-8 -*-
"""本地记忆服务桩：只为验证 agent-service 的写入/检索链路。

实现 /memories、/memories/batch、/search、/health，把收到的请求原样追加到
memory_stub.log，并在内存里做最小的「同实体同维度反向观点 → supersede」判定。
不连数据库、不算 embedding。
"""
from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LOG = Path(__file__).with_suffix(".log")
STORE: list[dict] = []
POLARITY = {"bullish": 1, "bearish": -1}


def _bucket(meta: dict) -> tuple[str, str]:
    entity = str(meta.get("ticker") or meta.get("entity") or meta.get("theme") or "").upper()
    return entity, str(meta.get("dimension") or "")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 静音标准日志
        return

    def _read(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    def _send(self, payload: dict, code: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _note(self, path: str, payload: dict) -> None:
        record = {
            "at": datetime.now(timezone.utc).isoformat(),
            "path": path,
            "body": payload,
        }
        with LOG.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(record, ensure_ascii=False) + "\n")

    # ---------------- 路由 ----------------

    def do_GET(self):
        if self.path.startswith("/health"):
            self._send({"ok": True, "model": "stub", "dim": 1024})
            return
        self._send({"error": "not found"}, 404)

    def do_POST(self):
        payload = self._read()
        path = self.path.split("?")[0]
        self._note(path, payload)

        if path == "/memories":
            self._send(self._add(payload))
            return
        if path == "/memories/batch":
            results = [self._add(item) for item in payload.get("items") or []]
            self._send({"total": len(results), "results": results})
            return
        if path == "/search":
            self._send(self._search(payload))
            return
        self._send({"error": "not found"}, 404)

    # ---------------- 业务 ----------------

    def _add(self, payload: dict) -> dict:
        meta = payload.get("metadata") or {}
        entity, dimension = _bucket(meta)
        polarity = POLARITY.get(str(meta.get("sentiment") or ""), 0)
        superseded = []
        if entity and dimension and polarity:
            for row in STORE:
                row_entity, row_dim = _bucket(row.get("metadata") or {})
                row_polarity = POLARITY.get(str((row.get("metadata") or {}).get("sentiment") or ""), 0)
                if row_entity == entity and row_dim == dimension and row_polarity and row_polarity != polarity:
                    row["valid_until"] = datetime.now(timezone.utc).isoformat()
                    superseded.append(row["id"])

        new_id = str(uuid.uuid4())
        STORE.append(
            {
                "id": new_id,
                "content": payload.get("content"),
                "kind": payload.get("kind"),
                "metadata": meta,
                "importance": payload.get("importance"),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "valid_until": None,
            }
        )
        return {
            "id": new_id,
            "action": "supersede" if superseded else "insert",
            "reason": "stub",
            "superseded": superseded,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "deduped": False,
        }

    def _search(self, payload: dict) -> dict:
        query = str(payload.get("query") or "")
        hits = []
        for row in reversed(STORE):
            if row.get("valid_until"):
                continue
            hits.append(
                {
                    "id": row["id"],
                    "content": row["content"],
                    "kind": row["kind"],
                    "metadata": row["metadata"],
                    "importance": row["importance"],
                    "score": 0.9,
                }
            )
        return {"query": query, "count": len(hits), "hits": hits[: int(payload.get("top_k") or 5)]}


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    LOG.write_text("", encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"memory stub listening on 127.0.0.1:{port}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
