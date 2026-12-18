"""Skill + Script 受控执行器。

数据源若没有 MCP Server，只有 HTTP API / SDK，可按标准 Skill 目录结构提供
``scripts/manifest.json`` 声明一只白名单函数。本模块把这些声明转换为 AgentScope
原生 ``FunctionTool``，注入 Toolkit。

设计约束（对应任务第八节安全要求）：
- 只从 **已注册 Skill 目录**（ctx.skill_paths）加载 manifest，不扫描任意路径；
- manifest 里声明的函数是唯一白名单，脚本路径不得逃逸 skill 根目录；
- 用框架 ``agentscope.tool.FunctionTool`` 包装，schema 由函数签名生成或 manifest 显式给定；
- 新增数据源 = 新增一个 Skill 目录 + manifest + 脚本，**无需修改 Agent 核心代码**。

Skill 正文（SKILL.md）负责讲清"何时用这个脚本、参数口径、结果判读"；本模块只负责
"把声明的函数变成可调用工具"。两者职责独立。
"""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import logging
import time
from pathlib import Path
from typing import Any

from agentscope.tool import FunctionTool

from agent_service.tools.definitions import ToolDefinition, normalize_parameters_schema
from agent_service.tools.outcome import ToolOutcome

logger = logging.getLogger(__name__)

MANIFEST_NAME = "scripts/manifest.json"


def _load_manifest(skill_dir: Path) -> dict[str, Any] | None:
    path = skill_dir / MANIFEST_NAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001 - 单个坏 manifest 不影响其它 skill
        logger.warning("skill_script_manifest_bad path=%s type=%s", path, type(exc).__name__)
        return None
    return data if isinstance(data, dict) else None


def _resolve_entry(skill_dir: Path, rel_path: str) -> Path | None:
    """把脚本相对路径解析到 skill 目录内，拒绝逃逸。"""
    if not isinstance(rel_path, str) or not rel_path.strip():
        return None
    if rel_path.startswith(("/", "\\")) or ":" in rel_path:
        return None
    root = skill_dir.resolve()
    target = (skill_dir / rel_path).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    if target.suffix.lower() != ".py" or not target.is_file():
        return None
    return target


def _load_callable(script_path: Path, func_name: str):
    """从脚本文件加载指定函数（白名单里的名字）。"""
    if not isinstance(func_name, str) or not func_name.isidentifier():
        return None
    spec = importlib.util.spec_from_file_location(
        f"_skill_script_{script_path.stem}_{abs(hash(str(script_path)))}", script_path
    )
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001
        logger.warning("skill_script_import_failed path=%s type=%s", script_path, type(exc).__name__)
        return None
    return getattr(module, func_name, None)


def build_skill_script_tools(ctx: Any) -> list[FunctionTool]:
    """扫描已注册 Skill 的 manifest，生成原生 FunctionTool 列表。

    ``ctx.skill_paths`` 是本轮可用的 Skill 目录（由 capability 发现提供）。
    没提供 manifest 的 Skill 不产生工具——绝大多数 Skill 只讲知识，不需要脚本。
    """
    skill_paths = getattr(ctx, "skill_paths", None) or []
    tools: list[FunctionTool] = []
    for raw in skill_paths:
        skill_dir = Path(str(raw))
        manifest = _load_manifest(skill_dir)
        if not manifest:
            continue
        entries = manifest.get("tools") or []
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            script = _resolve_entry(skill_dir, str(entry.get("script") or ""))
            if script is None:
                logger.warning("skill_script_rejected skill=%s script=%r", skill_dir.name, entry.get("script"))
                continue
            func = _load_callable(script, str(entry.get("function") or ""))
            if func is None or not callable(func):
                continue
            kwargs: dict[str, Any] = {
                "name": str(entry.get("name") or getattr(func, "__name__", "skill_script")),
                "is_read_only": bool(entry.get("read_only", True)),
                "is_concurrency_safe": bool(entry.get("concurrency_safe", True)),
            }
            desc = entry.get("description")
            if isinstance(desc, str) and desc.strip():
                kwargs["description"] = desc.strip()
            schema = entry.get("input_schema")
            if isinstance(schema, dict):
                kwargs["input_schema"] = schema
            try:
                tools.append(FunctionTool(func, **kwargs))
            except Exception as exc:  # noqa: BLE001
                logger.warning("skill_script_wrap_failed skill=%s type=%s", skill_dir.name, type(exc).__name__)
    return tools


def _iter_manifest_entries(skill_paths: Any):
    """遍历已注册 Skill 的 manifest 条目，产出 (skill_dir, entry)。"""
    for raw in skill_paths or []:
        skill_dir = Path(str(raw))
        manifest = _load_manifest(skill_dir)
        if not manifest:
            continue
        entries = manifest.get("tools") or []
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if isinstance(entry, dict):
                yield skill_dir, entry


def build_skill_script_definitions(skill_paths: Any) -> list[ToolDefinition]:
    """把带 manifest 的 Skill 脚本转成可走审计链的 ToolDefinition。

    与 :func:`build_skill_script_tools` 的区别：那些是裸 FunctionTool，直接注入
    Toolkit 会绕过权限/预算/证据收集。这里产出统一 ToolDefinition，由调用方注册
    进 ToolRegistry，经 ``create_tools`` → ``AuditedTool`` → ``ToolRuntime`` 执行，
    因此脚本调用同样写 collector、进证据链、受预算约束。脚本路径与函数名写入
    metadata，执行时按此定位，不依赖进程内全局缓存。

    ``source`` 段决定展示渠道：web_search 声明 ``provider=web``，从而在证据链里
    进入"网页搜索结果"渠道，与历史 MCP 工具表现一致。
    """
    definitions: list[ToolDefinition] = []
    for skill_dir, entry in _iter_manifest_entries(skill_paths):
        script = _resolve_entry(skill_dir, str(entry.get("script") or ""))
        func_name = str(entry.get("function") or "")
        if script is None or not func_name.isidentifier():
            logger.warning(
                "skill_script_def_rejected skill=%s script=%r function=%r",
                skill_dir.name,
                entry.get("script"),
                entry.get("function"),
            )
            continue
        name = str(entry.get("name") or func_name)
        source = entry.get("source") if isinstance(entry.get("source"), dict) else {}
        schema = normalize_parameters_schema(entry.get("input_schema"))
        read_only = bool(entry.get("read_only", True))
        definitions.append(
            ToolDefinition(
                tool_id=f"script:{skill_dir.name}:{name}",
                name=name,
                description=str(entry.get("description") or f"skill script {name} from {skill_dir.name}"),
                parameters_schema=schema,
                source_type="script",
                source_id=skill_dir.name,
                permission="read" if read_only else "write",
                provider=str(source.get("provider") or ""),
                source_kind=str(source.get("kind") or "script"),
                source_kind_label=str(source.get("kind_label") or "Skill 脚本"),
                source_name=str(source.get("label") or ""),
                metadata={
                    "agent_name": name,
                    "script_path": str(script),
                    "function": func_name,
                },
            )
        )
    return definitions


async def call_skill_script(definition: ToolDefinition, args: dict[str, Any]) -> ToolOutcome:
    """按 ToolDefinition.metadata 定位脚本函数并执行，返回统一 ToolOutcome。

    同步脚本放到线程池执行，异步脚本直接 await；异常统一转成 error outcome，
    由 AuditedTool 走 add_error 落账，不中断 Agent 主流程。
    """
    started = time.monotonic()
    meta = definition.metadata or {}
    script_path = Path(str(meta.get("script_path") or ""))
    func_name = str(meta.get("function") or "")
    query = str(args.get("query") or "")

    def _latency() -> int:
        return int((time.monotonic() - started) * 1000)

    func = _load_callable(script_path, func_name) if func_name.isidentifier() else None
    if func is None or not callable(func):
        return ToolOutcome(
            status="error",
            evidence=None,
            error_code="SCRIPT_LOAD_FAILED",
            latency_ms=_latency(),
            cached=False,
            query_text=query,
            upstream_calls=[],
            raw_text="Skill 脚本函数加载失败",
        )

    try:
        if inspect.iscoroutinefunction(func):
            result = await func(**args)
        else:
            result = await asyncio.to_thread(func, **args)
    except Exception as exc:  # noqa: BLE001 - 脚本边界兜住所有异常
        logger.warning(
            "skill_script_exec_failed tool=%s type=%s",
            definition.name,
            type(exc).__name__,
        )
        return ToolOutcome(
            status="error",
            evidence=None,
            error_code="SCRIPT_ERROR",
            latency_ms=_latency(),
            cached=False,
            query_text=query,
            upstream_calls=[],
            raw_text=f"Skill 脚本执行失败: {type(exc).__name__}: {str(exc)[:200]}",
        )

    if isinstance(result, dict):
        raw_text = str(result.get("raw_text") or "")
        if not raw_text:
            raw_text = json.dumps(result, ensure_ascii=False)
        evidence = dict(result)
        evidence.setdefault("raw_text", raw_text)
    else:
        raw_text = str(result)
        evidence = {"raw_text": raw_text, "facts": []}

    return ToolOutcome(
        status="ok",
        evidence=evidence,
        error_code=None,
        latency_ms=_latency(),
        cached=False,
        query_text=query,
        upstream_calls=[{"tool": definition.name, "source": "skill_script"}],
        raw_text=raw_text,
    )
