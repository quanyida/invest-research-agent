"""把仓库里的 Skill 目录打包上传到 Nacos AI Registry 并发布。

用法::

    python scripts/register_web_search_skill.py                    # 发布 web-search
    python scripts/register_web_search_skill.py --name ifind-finance-data
    python scripts/register_web_search_skill.py --dry-run          # 只打包并打印元数据

Nacos 侧走 ``POST /v3/admin/ai/skills/upload``：zip 内 ``SKILL.md`` 位于根目录，
``autoPublishIfNew=true`` 让首次上传直接上线，``overwrite=true`` 覆盖已存在的草稿。
"""
from __future__ import annotations

import argparse
import io
import os
import sys
import zipfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from packages.env import load_dotenv  # noqa: E402
from packages.nacos_client import NacosClient  # noqa: E402


def _zip_dir(directory: Path) -> bytes:
    """把目录打包成 zip，SKILL.md 置于 zip 根，其余文件按相对路径保存。"""

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(directory.rglob("*")):
            if not path.is_file():
                continue
            if "__pycache__" in path.parts:
                continue
            archive.write(path, path.relative_to(directory).as_posix())
    return buffer.getvalue()


def _front_matter(directory: Path) -> dict[str, str]:
    text = (directory / "SKILL.md").read_text(encoding="utf-8-sig")
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    block = text[3:end]
    fields: dict[str, str] = {}
    for line in block.splitlines():
        if ":" in line and not line.startswith((" ", "\t", "#")):
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip().strip('"').strip("'")
    return fields


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default="web-search")
    parser.add_argument("--dir", default="")
    parser.add_argument("--version", default="")
    parser.add_argument("--commit-msg", default="sync from repository")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    directory = Path(args.dir) if args.dir else ROOT / "skills" / args.name
    if not (directory / "SKILL.md").is_file():
        raise SystemExit(f"SKILL.md missing in {directory}")

    meta = _front_matter(directory)
    payload = _zip_dir(directory)
    print(f"skill   {meta.get('name') or args.name}  zip={len(payload)}B  dir={directory}")
    if args.dry_run:
        return 0

    load_dotenv(ROOT / ".env")
    client = NacosClient(
        os.getenv("NACOS_SERVER_ADDR", "127.0.0.1:8848"),
        context_path=os.getenv("NACOS_CONTEXT_PATH", "/nacos"),
        namespace=os.getenv("NACOS_NAMESPACE", ""),
        username=os.getenv("NACOS_USERNAME", ""),
        password=os.getenv("NACOS_PASSWORD", ""),
        access_token=os.getenv("NACOS_ACCESS_TOKEN", ""),
        timeout=10.0,
    )
    token = client.login()
    namespace = client.namespace or "public"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    params = {"accessToken": token} if token else {}

    data = {
        "namespaceId": namespace,
        "overwrite": "true",
        "autoPublishIfNew": "true",
        "commitMsg": args.commit_msg,
    }
    if args.version:
        data["targetVersion"] = args.version

    response = httpx.post(
        f"{client.base_url}/v3/admin/ai/skills/upload",
        params=params,
        headers=headers,
        data=data,
        files={"file": (f"{args.name}.zip", payload, "application/zip")},
        timeout=30.0,
    )
    if response.status_code >= 300:
        print(f"fail    http={response.status_code} {response.text[:300]}")
        return 1
    print(f"upload  {response.text[:200]}")

    # 已存在的 skill 上传后只是草稿，autoPublishIfNew 只对首次创建生效。
    # 草稿状态不是 reviewing，普通 publish 会被拒绝，这里直接 force-publish 并更新 latest。
    version = args.version or meta.get("version") or ""
    if version:
        publish = httpx.post(
            f"{client.base_url}/v3/admin/ai/skills/force-publish",
            params=params,
            headers=headers,
            data={"namespaceId": namespace, "skillName": args.name, "version": version},
            timeout=30.0,
        )
        print(f"publish v{version} http={publish.status_code} {publish.text[:200]}")
        if publish.status_code >= 300:
            return 1

    listing = client.get(
        "/v3/admin/ai/skills/list",
        params={"pageNo": 1, "pageSize": 100, "namespaceId": namespace},
    )
    data = listing.get("data") if isinstance(listing, dict) else None
    items = (data or {}).get("pageItems") or []
    hit = [item for item in items if str(item.get("name")) == args.name]
    if not hit:
        print(f"check   {args.name} not found in admin list")
        return 1
    for item in hit:
        print(
            f"check   {item.get('name')} v{item.get('version')} "
            f"enable={item.get('enable')} labels={item.get('labels')}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
