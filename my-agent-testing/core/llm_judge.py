"""LLM 裁判：用第三方模型判定最终回答是否满足自然语言指令。

为什么不用字符串匹配：判「回答是否基于用户最新偏好」这类问题，
关键词表只能覆盖已想到的说法，模型换个说法就漏；而且会误伤。
裁判模型负责语义判断，代码只负责把证据摊开。
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from . import SETTINGS

JUDGE_SYSTEM = """你是自动化测试的裁判。只做判定，不给建议。
给你：用户问题、Agent 回答、判定指令。
严格按指令判断，不要因为回答写得好就给过。
如果回答里出现指令明确禁止的内容，一律不通过。

只输出 JSON：
{"pass": true/false, "reason": "不超过 80 字，说清哪一条不满足"}
"""


def _endpoint(base_url: str) -> str:
    base = base_url.rstrip("/")
    return base + "/chat/completions" if base.endswith("/v1") else base + "/v1/chat/completions"


def judge(
    actual_reply: str,
    instruction: str,
    *,
    question: str | None = None,
    extra_context: dict[str, Any] | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """返回 {"pass": bool|None, "reason": str, "skipped": bool}。

    pass=None 表示没有配置裁判模型，调用方应跳过而不是判失败。
    """
    if not SETTINGS.judge_base_url or not SETTINGS.judge_api_key:
        return {"pass": None, "reason": "未配置 JUDGE_BASE_URL / JUDGE_API_KEY，跳过裁判", "skipped": True}

    body = {
        "question": question or "",
        "answer": actual_reply[:4000],
        "instruction": instruction,
        "extra": extra_context or {},
    }
    payload = {
        "model": SETTINGS.judge_model,
        "temperature": 0.0,
        "max_tokens": 800,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": JUDGE_SYSTEM},
            {"role": "user", "content": json.dumps(body, ensure_ascii=False)},
        ],
    }
    last_error = ""
    for attempt in range(3):
        try:
            resp = httpx.post(
                _endpoint(SETTINGS.judge_base_url),
                headers={"Authorization": f"Bearer {SETTINGS.judge_api_key}"},
                json=payload,
                timeout=timeout or SETTINGS.judge_timeout,
            )
        except httpx.HTTPError as exc:
            last_error = f"HTTP 异常: {exc!r}"
            time.sleep(1.5 * (attempt + 1))
            continue

        if resp.status_code != 200:
            last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
            time.sleep(1.5 * (attempt + 1))
            continue

        try:
            content = resp.json()["choices"][0]["message"]["content"]
        except (KeyError, IndexError, ValueError):
            last_error = f"响应结构异常: {resp.text[:300]}"
            time.sleep(1.5 * (attempt + 1))
            continue

        data = _parse_json(content)
        if data is None:
            last_error = f"裁判输出不是合法 JSON: {content[:200]}"
            continue

        return {
            "pass": bool(data.get("pass")),
            "reason": str(data.get("reason") or ""),
            "skipped": False,
            "raw": content[:500],
        }

    return {"pass": False, "reason": f"裁判调用失败: {last_error}", "skipped": False}


def _parse_json(text: str) -> dict[str, Any] | None:
    text = (text or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(text[start : end + 1])
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def assert_judged(result: dict[str, Any], reply: str) -> None:
    """把裁判结论转成 AssertionError，失败信息带上原回答。"""
    if result.get("skipped"):
        return
    if not result.get("pass"):
        raise AssertionError(
            f"LLM 裁判判定不通过：{result.get('reason')}\n实际回答:\n{reply[:1200] or '<空>'}"
        )
