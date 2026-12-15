"""配置驱动测试框架的公共设施：配置注入 + 单轮 trace 数据结构。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env.testing"


def _load_env_file() -> None:
    """把 .env.testing 里的键值灌进 os.environ（不覆盖已存在的真实环境变量）。"""
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_env_file()


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


def _env_int(key: str, default: int) -> int:
    try:
        return int(os.environ.get(key, "") or default)
    except ValueError:
        return default


def _env_float(key: str, default: float) -> float:
    try:
        return float(os.environ.get(key, "") or default)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """所有第三方地址与密钥都从环境变量注入，代码里不出现任何硬编码值。"""

    agent_base_url: str = field(default_factory=lambda: _env("AGENT_BASE_URL", "http://127.0.0.1:8000"))
    agent_password: str = field(default_factory=lambda: _env("AGENT_PASSWORD", "pytest_pass_123"))
    agent_tenant_name: str = field(default_factory=lambda: _env("AGENT_TENANT_NAME", "pytest"))

    memory_dsn: str = field(default_factory=lambda: _env("MEMORY_DB_DSN"))
    api_dsn: str = field(default_factory=lambda: _env("API_DB_DSN"))
    memory_table: str = field(default_factory=lambda: _env("MEMORY_TABLE", "memory_items_v3"))
    memory_user_column: str = field(default_factory=lambda: _env("MEMORY_USER_COLUMN", "user_id"))

    judge_base_url: str = field(default_factory=lambda: _env("JUDGE_BASE_URL"))
    judge_api_key: str = field(default_factory=lambda: _env("JUDGE_API_KEY"))
    judge_model: str = field(default_factory=lambda: _env("JUDGE_MODEL", "qwen3.6-flash"))
    judge_timeout: float = field(default_factory=lambda: _env_float("JUDGE_TIMEOUT", 45.0))

    http_timeout: float = field(default_factory=lambda: _env_float("AGENT_HTTP_TIMEOUT", 600.0))
    busy_retries: int = field(default_factory=lambda: _env_int("AGENT_BUSY_RETRIES", 4))
    max_context_turns: int = field(default_factory=lambda: _env_int("DEFAULT_MAX_CONTEXT_TURNS", 3))


SETTINGS = Settings()


@dataclass
class TurnTrace:
    """一轮对话的全部可观测证据。断言模块只依赖这个对象，不直接摸 HTTP 细节。"""

    turn: int
    question: str
    answer: str
    seconds: float
    conversation_id: str
    message_id: str | None = None
    request_id: str | None = None
    meta: dict = field(default_factory=dict)
    usage: dict = field(default_factory=dict)
    tools: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def context(self) -> dict:
        return self.meta.get("context") or {}

    def _meta_or_context(self, key: str, default=None):
        """服务端字段位置不统一：history_turns/history_complete 在 meta 顶层，
        window/trigger 在 context 里。这里两个位置都查，避免再踩一次。"""
        if key in self.meta:
            return self.meta.get(key)
        return self.context.get(key, default)

    @property
    def history_turns(self) -> list[int]:
        value = self._meta_or_context("history_turns") or []
        return [int(x) for x in value] if isinstance(value, list) else []

    @property
    def history_complete(self) -> bool | None:
        value = self._meta_or_context("history_complete")
        return None if value is None else bool(value)

    @property
    def memory_hits_known(self) -> bool:
        """agent_loop 分支不上报 memory_hits（只有快路 meta 里有）。
        用它区分「真的 0 条」和「服务端没说」。"""
        return "memory_hits" in self.meta or "memory_hits" in self.context

    @property
    def memory_hits(self) -> int:
        try:
            return int(self._meta_or_context("memory_hits") or 0)
        except (TypeError, ValueError):
            return 0

    @property
    def memory_recall_chars(self) -> int:
        """本轮注入层的真实体积（服务端自报），0 表示没注进去。

        这条证据比"调没调工具"更贴近设计意图：v2 的 L4 就是让模型
        不用先查也能拿到跨会话结论。
        """
        for source in (self.meta, self.context):
            value = source.get("memory_recall_chars")
            if value is not None:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return 0
        return 0

    @property
    def memory_injected(self) -> bool:
        return self.memory_recall_chars > 0 or self.memory_hits > 0 or bool(self.memory_tools)

    @property
    def memory_tools(self) -> list[str]:
        """从 tool_start 事件里挑出记忆类工具。"""
        known = {
            "memory_search",
            "conversation_search",
            "conversation_read",
            "session_overview",
            "memory_page",
        }
        out: list[str] = []
        for raw in self.tools:
            name = str(raw).replace("mcp__memory__", "").replace("mcp__", "")
            if name in known:
                out.append(name)
        return out

    @property
    def ok(self) -> bool:
        return bool(self.answer) and self.error is None


def summarize_trace(trace: TurnTrace) -> str:
    """统一失败信息格式，Debug 时直接贴到 issue 里。"""
    return (
        f"\n--- turn {trace.turn} ---\n"
        f"Q: {trace.question}\n"
        f"A: {trace.answer[:800] or '<空>'}\n"
        f"route: {(trace.meta.get('route') or {}).get('kind') if isinstance(trace.meta.get('route'), dict) else trace.meta.get('route')}\n"
        f"history_turns: {trace.history_turns}  window: {trace.context.get('window')}  "
        f"memory_hits: {trace.memory_hits}{'' if trace.memory_hits_known else '(未上报)'}  "
        f"history_complete: {trace.history_complete}\n"
        f"tools: {trace.tools}\n"
        f"usage: {trace.usage}\n"
        f"meta: {trace.meta}\n"
        f"error: {trace.error}"
    )
