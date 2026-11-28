"""架构边界测试：两个服务的代码、ORM 和数据库连接必须彼此隔离。

这些断言只看直接 import，不做传递闭包：运行时是否真的不加载对方模块由
import 图本身保证，测试负责挡住新加的直接依赖。
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"

def _files(*roots: Path) -> list[Path]:
    paths: list[Path] = []
    for root in roots:
        if not root.exists():
            continue
        if root.is_file():
            paths.append(root)
        else:
            paths.extend(sorted(root.rglob("*.py")))
    return [path for path in paths if "__pycache__" not in path.parts]

def _direct_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                continue
            if node.module:
                modules.add(node.module)
                for alias in node.names:
                    modules.add(node.module + "." + alias.name)
    return modules

def _matches(module: str, prefix: str) -> bool:
    return module == prefix or module.startswith(prefix + ".")

def _offenders(paths: list[Path], forbidden: tuple[str, ...]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in paths:
        hits = sorted(
            module
            for module in _direct_imports(path)
            if any(_matches(module, prefix) for prefix in forbidden)
        )
        if hits:
            found[str(path.relative_to(ROOT))] = hits
    return found

API_FILES = _files(APP / "api_main.py", APP / "api", APP / "clients")
AGENT_FILES = _files(
    APP / "agent_service_main.py",
    APP / "agent",
    APP / "tools",
    APP / "llm",
    APP / "search",
    APP / "ingest",
)

def test_api_service_does_not_import_agent_service():
    offenders = _offenders(
        API_FILES,
        ("app.agent", "app.agent_models", "app.agent_service_main"),
    )
    assert offenders == {}

def test_agent_service_does_not_import_api_service():
    offenders = _offenders(
        AGENT_FILES,
        ("app.api", "app.api_models", "app.api_main"),
    )
    assert offenders == {}

def test_api_service_does_not_import_agentscope():
    offenders = {
        str(path.relative_to(ROOT)): sorted(module for module in _direct_imports(path) if _matches(module, "agentscope"))
        for path in API_FILES
        if any(_matches(module, "agentscope") for module in _direct_imports(path))
    }
    assert offenders == {}

def test_orm_bases_are_not_shared():
    api_models = APP / "api_models.py"
    agent_models = APP / "agent_models.py"
    api_imports = _direct_imports(api_models)
    agent_imports = _direct_imports(agent_models)
    assert not any(_matches(module, "app.agent_models") for module in api_imports)
    assert not any(_matches(module, "app.api_models") for module in agent_imports)
    assert not any(_matches(module, "app.models") for module in api_imports | agent_imports)

def test_legacy_shared_models_removed():
    assert not (APP / "models.py").exists(), "app/models.py 必须删除，API/Agent 各用自己的 ORM Base"
    offenders = [
        str(path.relative_to(ROOT))
        for path in _files(APP, ROOT / "scripts", ROOT / "tests")
        if any(_matches(module, "app.models") for module in _direct_imports(path))
    ]
    assert offenders == []

def test_database_engines_are_distinct():
    from app import db

    assert db.api_engine is not db.agent_engine
    assert db.ApiSessionLocal.kw["bind"] is db.api_engine
    assert db.AgentSessionLocal.kw["bind"] is db.agent_engine

def test_database_urls_do_not_collapse():
    from app.config import get_settings

    settings = get_settings()
    assert settings.api_database_url
    assert settings.agent_database_url
    assert settings.api_database_url != settings.agent_database_url

def test_migration_directories_are_separate():
    assert (ROOT / "infra" / "sql" / "api" / "001_schema.sql").is_file()
    assert (ROOT / "infra" / "sql" / "agent" / "001_schema.sql").is_file()
    api_tables = (ROOT / "infra" / "sql" / "api" / "001_schema.sql").read_text(encoding="utf-8-sig")
    agent_tables = (ROOT / "infra" / "sql" / "agent" / "001_schema.sql").read_text(encoding="utf-8-sig")
    assert "create table if not exists messages" in api_tables
    assert "create table if not exists chat_runs" in agent_tables
    assert "create table if not exists messages" not in agent_tables
    assert "create table if not exists chat_runs" not in api_tables