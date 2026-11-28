"""架构边界测试：两个服务的代码、ORM、数据库连接和配置必须彼此隔离。

只检查直接 import，不做传递闭包：运行时是否加载对方模块由 import 图保证，
测试负责挡住新加的直接依赖。
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_ROOT = ROOT / "services" / "api-service" / "api_service"
AGENT_ROOT = ROOT / "services" / "agent-service" / "agent_service"
PACKAGES = ROOT / "packages"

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

API_FILES = _files(API_ROOT)
AGENT_FILES = _files(AGENT_ROOT)
PACKAGE_FILES = _files(PACKAGES)

def test_api_service_does_not_import_agent_service():
    offenders = _offenders(
        API_FILES,
        ("agent_service", "agentscope", "app.agent", "app.agent_models"),
    )
    assert offenders == {}

def test_agent_service_does_not_import_api_service():
    offenders = _offenders(
        AGENT_FILES,
        ("api_service", "app.api", "app.api_models"),
    )
    assert offenders == {}

def test_api_service_does_not_implement_agent_execution():
    offenders = _offenders(API_FILES, ("agentscope", "openai", "redis"))
    assert offenders == {}

def test_legacy_shared_app_package_removed():
    assert not (ROOT / "app").exists(), "阶段 5 必须删除共享 app 包，不留双实现"
    offenders = [
        str(path.relative_to(ROOT))
        for path in _files(ROOT / "tests", ROOT / "scripts", API_ROOT, AGENT_ROOT, PACKAGES)
        if any(_matches(module, "app") for module in _direct_imports(path))
    ]
    assert offenders == []

def test_orm_bases_are_not_shared():
    api_models = API_ROOT / "infrastructure" / "database" / "models.py"
    agent_models = AGENT_ROOT / "infrastructure" / "database" / "models.py"
    assert api_models.is_file()
    assert agent_models.is_file()
    api_imports = _direct_imports(api_models)
    agent_imports = _direct_imports(agent_models)
    assert not any(_matches(module, "agent_service") for module in api_imports)
    assert not any(_matches(module, "api_service") for module in agent_imports)

def test_database_engines_are_distinct():
    from api_service.infrastructure.database import session as api_db
    from agent_service.infrastructure.database import session as agent_db

    assert api_db.api_engine is not agent_db.agent_engine
    assert api_db.ApiSessionLocal.kw["bind"] is api_db.api_engine
    assert agent_db.AgentSessionLocal.kw["bind"] is agent_db.agent_engine

def test_database_urls_and_configs_do_not_collapse():
    from api_service.core.config import get_settings as api_settings
    from agent_service.core.config import get_settings as agent_settings

    api = api_settings()
    agent = agent_settings()
    assert api.api_database_url
    assert agent.agent_database_url
    assert api.api_database_url != agent.agent_database_url
    assert not hasattr(api, "agent_database_url")
    assert not hasattr(agent, "api_database_url")

def test_packages_have_no_database_or_service_dependencies():
    offenders = _offenders(
        PACKAGE_FILES,
        ("sqlalchemy", "psycopg", "agentscope", "fastapi", "api_service", "agent_service"),
    )
    assert offenders == {}

def test_migration_directories_are_separate():
    assert (ROOT / "infra" / "sql" / "api" / "001_schema.sql").is_file()
    assert (ROOT / "infra" / "sql" / "agent" / "001_schema.sql").is_file()
    api_tables = (ROOT / "infra" / "sql" / "api" / "001_schema.sql").read_text(encoding="utf-8-sig")
    agent_tables = (ROOT / "infra" / "sql" / "agent" / "001_schema.sql").read_text(encoding="utf-8-sig")
    assert "create table if not exists messages" in api_tables
    assert "create table if not exists chat_runs" in agent_tables
    assert "create table if not exists messages" not in agent_tables
    assert "create table if not exists chat_runs" not in api_tables

def test_three_process_entry_points_exist():
    assert (ROOT / "services" / "api-service" / "api_service" / "main.py").is_file()
    assert (ROOT / "services" / "agent-service" / "agent_service" / "main.py").is_file()
    assert (ROOT / "services" / "agent-service" / "agent_service" / "worker_main.py").is_file()
    assert (ROOT / "services" / "api-service" / "pyproject.toml").is_file()
    assert (ROOT / "services" / "agent-service" / "pyproject.toml").is_file()

def test_agent_api_does_not_start_worker():
    source = (AGENT_ROOT / "main.py").read_text(encoding="utf-8-sig")
    assert "RunWorker" not in source
    worker = (AGENT_ROOT / "worker_main.py").read_text(encoding="utf-8-sig")
    assert "RunWorker" in worker