"""Audit each deployed MCP family against the actual pinned AKShare source.

Run with the platform's installed Python and the exact upstream source tree.
No external query is performed; this audits source/contract, not availability.
"""
import argparse
import ast
import hashlib
import inspect
import json
from importlib.metadata import version
from functools import lru_cache
from pathlib import Path
import sys

PLATFORM=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PLATFORM))
import akshare
from app.business.common import catalog
from app.business.contracts import FAMILIES, ROUTES, public_request_schema
from app.business.consolidated import GROUPS
from app.business.documents import MAPPING

@lru_cache(maxsize=None)
def read(path):
    return path.read_text("utf8")

@lru_cache(maxsize=None)
def functions(path):
    return {n.name:n for n in ast.walk(ast.parse(read(path))) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}

def audit(source_root):
    raw=json.loads((PLATFORM/"app/providers/catalog.json").read_text("utf8"))
    assert raw["akshare_version"]==version("akshare")==akshare.__version__
    assert raw["commit"] in (PLATFORM/"pyproject.toml").read_text("utf8")
    # The path is the extracted pinned distribution. Verify the installed
    # source file contents, not merely the directory name or version.
    rows=[]
    consolidated={v.interface:(g,v) for g,vs in GROUPS.items() for v in vs}
    for name,entry in sorted(catalog().items()):
        callable_obj=getattr(akshare,name)
        signature=inspect.signature(callable_obj)
        assert list(signature.parameters)==[p["name"] for p in entry["parameters"]],name
        for p in entry["parameters"]:
            actual=signature.parameters[p["name"]]
            assert p["required"]==(actual.default is inspect.Parameter.empty),(name,p)
            if p["default_known"]:assert actual.default==p["default"],(name,p)
        path=source_root/entry["source_file"]
        node=functions(path)[name]
        assert node.lineno==entry["source_line"],(name,node.lineno,entry["source_line"])
        assert read(path)==read(Path(inspect.getsourcefile(inspect.unwrap(callable_obj)))),name
        doc=source_root/"docs/data/stock"/entry["doc_file"]
        line=read(doc).splitlines()[entry["line"]-1]
        assert name in line,(name,line)
        routes=sorted(f"{r.endpoint}/{r.view}" for r in ROUTES if name in r.spec.interfaces)
        routes.extend(f"search_documents/{kind}" for kind,route in MAPPING.items() if route[0]==name)
        assert routes,name
        binding=None
        if name in consolidated:
            group,v=consolidated[name]
            binding={"kind":v.kind,"source":v.source,"market":v.market,
                     "mapped_arguments":[{"upstream":b.raw,"business":b.key,"transform":b.transform} for b in v.bindings]}
        rows.append({"interface":name,"routes":routes,"signature":str(signature),
                     "source_file":entry["source_file"],"source_line":entry["source_line"],
                     "source_sha256":hashlib.sha256(read(path).encode()).hexdigest(),
                     "official_document":f"docs/data/stock/{entry['doc_file']}","document_line":entry["line"],
                     "documented_parameters":[{"name":p["name"],"description":p["description"]} for p in entry["parameters"]],
                     "binding":binding})
    families=[]
    for endpoint,views in FAMILIES.items():
        schema=public_request_schema(endpoint)
        families.append({"tool":endpoint,"views":[{"view":v,"upstreams":sorted(r.spec.interfaces)} for v,r in views.items()],
                         "request_schema_bytes":len(json.dumps(schema,ensure_ascii=False,separators=(",",":")).encode()),
                         "request_schema_sha256":hashlib.sha256(json.dumps(schema,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()})
    families.extend([
        {"tool":"search_documents","views":[{"view":k,"upstreams":[v[0]]} for k,v in MAPPING.items()]},
        {"tool":"download_document","views":[],"upstream":"trusted reference registered by search_documents; no AKShare callable"},
        {"tool":"grep_document","views":[],"upstream":"local parsed document from download_document; no AKShare callable"},
        {"tool":"read_document","views":[],"upstream":"local parsed document from download_document; no AKShare callable"},
    ])
    assert len(rows)==392 and len(families)==41 and len(ROUTES)==93
    return {"akshare_pin":raw["commit"],"akshare_version":raw["akshare_version"],
            "scope":"Installed callable signature, pinned source file equality, official document location, public route association; offline only",
            "tool_count":len(families),"business_view_count":len(ROUTES),"upstream_count":len(rows),
            "tools":families,"interfaces":rows}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--upstream-root",type=Path,required=True)
    parser.add_argument("--output",type=Path,default=PLATFORM/"docs/mcp-schema-upstream-audit.json")
    args=parser.parse_args()
    result=audit(args.upstream_root.resolve())
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n","utf8")
    print(f"{result['tool_count']} tools, {result['business_view_count']} views, {result['upstream_count']} source/signature/doc checks passed")

if __name__=="__main__":
    main()
