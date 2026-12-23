"""Fail fast on the actual Tavily upstream plan limit, never substitute sources."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

PATTERN = re.compile(rb'HTTP Request: POST https://api\.tavily\.com/search "HTTP/\d(?:\.\d)? 432\b')


class SearchQuotaExhausted(RuntimeError):
    pass


async def guard_collection(collection, log: Path, *, threshold: int = 3, interval: float = 1.0):
    """Stop a running pair batch on repeated explicit 432s from the configured provider."""
    count, offset, pending = 0, 0, b""
    task = asyncio.create_task(collection)
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=interval)
            if not log.is_file():
                continue
            with log.open("rb") as reader:
                reader.seek(offset)
                pending += reader.read()
                offset = reader.tell()
            *lines, pending = pending.split(b"\n")
            count += sum(bool(PATTERN.search(line)) for line in lines)
            if count >= threshold:
                raise SearchQuotaExhausted(f"Tavily plan returned HTTP 432 {count} times; pair batch not certifiable")
        return await task
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
