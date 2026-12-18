"""Skill+Script 受控执行器测试。

验证任务第六节"方式二：Skill + Script"：新增数据源只需 Skill 目录 + manifest，
无需修改 Agent 核心代码；同时验证白名单与路径逃逸防护。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_service.tools.skill_script_tools import (
    _resolve_entry,
    build_skill_script_tools,
)


def _make_skill(tmp_path: Path, manifest: dict | None = None) -> Path:
    skill = tmp_path / "demo-source"
    (skill / "scripts").mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo-source\ndescription: test\n---\nbody", encoding="utf-8")
    (skill / "scripts" / "calc.py").write_text(
        "def double(x: int) -> dict:\n"
        "    return {'value': x * 2}\n",
        encoding="utf-8",
    )
    if manifest is not None:
        (skill / "scripts" / "manifest.json").write_text(
            json.dumps(manifest), encoding="utf-8"
        )
    return skill


def test_no_manifest_yields_no_tools(tmp_path):
    skill = _make_skill(tmp_path, manifest=None)
    tools = build_skill_script_tools(SimpleNamespace(skill_paths=[str(skill)]))
    assert tools == []


def test_manifest_declares_tool_and_is_callable(tmp_path):
    skill = _make_skill(
        tmp_path,
        manifest={
            "version": "1.0.0",
            "tools": [
                {
                    "name": "demo_double",
                    "script": "scripts/calc.py",
                    "function": "double",
                    "description": "double a number",
                    "read_only": True,
                    "input_schema": {
                        "type": "object",
                        "properties": {"x": {"type": "integer"}},
                        "required": ["x"],
                    },
                }
            ],
        },
    )
    tools = build_skill_script_tools(SimpleNamespace(skill_paths=[str(skill)]))
    assert len(tools) == 1
    tool = tools[0]
    assert tool.name == "demo_double"
    assert tool.is_read_only is True
    assert tool.input_schema["required"] == ["x"]


@pytest.mark.asyncio
async def test_declared_function_executes(tmp_path):
    skill = _make_skill(
        tmp_path,
        manifest={
            "tools": [
                {
                    "name": "demo_double",
                    "script": "scripts/calc.py",
                    "function": "double",
                }
            ]
        },
    )
    tools = build_skill_script_tools(SimpleNamespace(skill_paths=[str(skill)]))
    result = await tools[0](x=21)
    text = "".join(
        block.text for block in result.content if getattr(block, "text", None) is not None
    )
    assert "42" in text


def test_path_traversal_rejected(tmp_path):
    skill = _make_skill(tmp_path, manifest=None)
    outside = tmp_path / "outside.py"
    outside.write_text("x=1", encoding="utf-8")
    assert _resolve_entry(skill, "../outside.py") is None
    assert _resolve_entry(skill, "/etc/passwd") is None
    assert _resolve_entry(skill, "scripts/calc.py") == skill / "scripts" / "calc.py"


def test_manifest_with_no_tools_yields_no_tools(tmp_path):
    skill = _make_skill(tmp_path, manifest={"version": "1.0.0", "tools": []})
    tools = build_skill_script_tools(SimpleNamespace(skill_paths=[str(skill)]))
    assert tools == []
