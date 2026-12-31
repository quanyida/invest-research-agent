"""Generate/check the Agent-facing contracts and audited provider mapping."""
from pathlib import Path
import argparse
import json
import sys

PLATFORM=Path(__file__).resolve().parents[1]
ROOT=PLATFORM.parents[1]
sys.path.insert(0,str(PLATFORM))
from app.business.contracts import client_manifest,FAMILIES,ROUTES
from app.business.common import catalog

DOC_ROUTES={"stock_research_report_em","stock_zh_a_disclosure_report_cninfo","stock_zh_a_disclosure_relation_cninfo"}

def inventory():
    for name,entry in catalog().items():
        routes=sorted(f"{r.endpoint}/{r.view}" for r in ROUTES if name in r.spec.interfaces)
        if name in DOC_ROUTES:routes.append("search_documents")
        yield {"interface":name,"category":entry.get("data_category"),"routes":routes,
               "status":"mapped" if routes else "internal_only",
               "reason":None if routes else "Not exposed until a compatible business field/parameter/period contract is verified"}

def main():
    parser=argparse.ArgumentParser();parser.add_argument("--check",action="store_true");args=parser.parse_args()
    rows=list(inventory())
    outputs={ROOT/"services/agent-service/agent_service/tools/financial_scripts/business_contracts.json":client_manifest(),
             PLATFORM/"docs/business-interface-inventory.json":rows}
    for path,content in outputs.items():
        expected=json.dumps(content,ensure_ascii=False,indent=2)+"\n"
        if args.check:assert path.read_text("utf8")==expected,path
        else:path.write_text(expected,"utf8")
    print(f"{len(FAMILIES)+4} MCP tools; {len(ROUTES)} typed views; {sum(r['status']=='mapped' for r in rows)}/{len(rows)} raw adapters mapped; remaining internal only")

if __name__=="__main__":main()
