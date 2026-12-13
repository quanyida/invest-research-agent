# -*- coding: utf-8 -*-
"""剧本测试用的假 api-service。

只实现 agent 侧真正会打的两个内部接口：

- ``GET  /internal/v1/conversations/{cid}/history``  按游标翻页拉会话
- ``POST /internal/v1/messages/by-ids``              按 message_id / request_id 取原话

真实 api-service 起不来（库里没有 invest_api、55432 隧道没起），
但这两个接口的契约是稳定的，用内存字典顶替不影响被测逻辑。
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class _Handler(BaseHTTPRequestHandler):
    messages: list[dict] = []

    def log_message(self, *args):  # noqa: D102 - 静音
        pass

    def _json(self, code: int, body: dict) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    # ---------------------------------------------------------------- read
    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if not parsed.path.endswith("/history"):
            self._json(404, {})
            return
        qs = parse_qs(parsed.query)
        exclude = (qs.get("exclude_request_id") or [""])[0]
        after = (qs.get("after_message_id") or [""])[0]
        limit = int((qs.get("limit") or ["100"])[0])

        rows = [m for m in self.messages if m.get("request_id") != exclude]
        rows.sort(key=lambda m: (m["created_at"], m["turn"], m["role"]))
        if after:
            ids = [m["message_id"] for m in rows]
            rows = rows[ids.index(after) + 1:] if after in ids else rows

        page = rows[:limit]
        has_more = len(rows) > limit
        self._json(200, {
            "items": page,
            "next_after_message_id": page[-1]["message_id"] if has_more and page else None,
            "has_more": has_more,
        })

    # --------------------------------------------------------------- write
    def do_POST(self) -> None:
        n = int(self.headers.get("content-length") or 0)
        payload = json.loads(self.rfile.read(n) or b"{}")
        if not self.path.endswith("/messages/by-ids"):
            self._json(404, {})
            return

        ids = set(payload.get("message_ids") or [])
        rids = set(payload.get("request_ids") or [])
        limit = int(payload.get("limit") or 20)
        picked = [
            m for m in self.messages
            if m["message_id"] in ids or m.get("request_id") in rids
        ]
        items = [
            {
                "id": m["message_id"],
                "role": m["role"],
                "content": m["content"],
                "turn": m["turn"],
                "created_at": m["created_at"],
                "request_id": m.get("request_id"),
            }
            for m in picked[:limit]
        ]
        self._json(200, {"count": len(items), "items": items})


def serve(messages: list[dict], port: int = 8000) -> ThreadingHTTPServer:
    """起一个后台假 api-service，返回 server（调用方负责 shutdown）。"""
    handler = type("BoundHandler", (_Handler,), {"messages": messages})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server