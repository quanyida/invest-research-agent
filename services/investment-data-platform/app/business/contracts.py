"""Single source of truth for the deployed business API and client manifest."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Literal, Union
from pydantic import ConfigDict, Field, create_model
from jsonschema import Draft202012Validator, ValidationError
from app.data import DataError
from app.business import quote, valuation, financial, flow, holder, board, research, issuance, other, extra

# A view is an explicitly typed business variant. No upstream endpoint or
# arbitrary params are accepted from the caller.
MAPPINGS={
    "historical_quote":("get_quotes","history"),"current_quote":("get_quotes","latest"),
    "order_book":("get_order_book","level"),
    "historical_valuation":("get_valuation","history"),"current_valuation":("get_valuation","latest"),
    "valuation_percentile":("get_valuation","percentile"),"industry_valuation":("get_valuation","industry"),
    "market_dividend_yield":("get_valuation","market_dividend_yield"),"market_valuation":("get_valuation","market"),
    "period_statement":("get_financial_statements","period_snapshot"),"company_statement":("get_financial_statements","company_history"),
    "goodwill":("get_financial_indicators","goodwill"),"disclosure_schedule":("get_earnings_updates","schedule"),
    "connect_holdings":("get_connect_holdings","holdings"),"connect_flow":("get_capital_flow","connect"),
    "exchange_rate":("get_exchange_rates","connect_reference"),"individual_flow":("get_capital_flow","individual"),
    "shareholder_count":("get_shareholders","count"),"holder_statistics":("get_shareholders","holding_statistics"),
    "concept_index":("get_quotes","concept_history"),"concept_snapshot":("get_boards","concept_profile"),
    "industry_quote":("get_quotes","industry_latest"),"industry_history":("get_quotes","industry_history"),
    "institution_research":("get_research_activity","institution_visit"),"analyst_rank":("get_research_activity","analyst_rank"),
    "ipo_return":("get_corporate_events","ipo_return"),"ipo_subscription":("get_corporate_events","ipo_subscription"),
    "technical_breakout":("get_market_signals","technical_breakout"),
}
PACKS=(("stock-quote",quote),("stock-valuation",valuation),("stock-financial",financial),
       ("stock-flow",flow),("stock-holder",holder),("stock-board",board),("stock-research",research),
       ("stock-issuance",issuance),("stock-other",other))

@dataclass(frozen=True)
class Route:
    skill:str
    endpoint:str
    view:str
    spec:object

ROUTES=tuple(Route(skill,*MAPPINGS[s.name],s) for skill,module in PACKS for s in module.SCRIPTS)+tuple(Route(*x) for x in extra.EXTRA)
FAMILIES={}
for route in ROUTES:
    views=FAMILIES.setdefault(route.endpoint,{})
    if route.view in views:raise RuntimeError("duplicate business view")
    views[route.view]=route
    Draft202012Validator.check_schema(route.spec.schema)

def validate_request(spec, params):
    try:Draft202012Validator(spec.schema).validate(params)
    except ValidationError as exc:raise DataError("INVALID_ARGUMENTS","Business view arguments do not match its contract") from exc
    return params

def client_manifest():
    return [{"skill":r.skill,"name":r.spec.name,"endpoint":r.endpoint,"view":r.view,
             "description":r.spec.description,"schema":r.spec.schema} for r in ROUTES]

def _annotation(schema):
    if "enum" in schema:
        return Literal.__getitem__(tuple(schema["enum"]))
    kind=schema["type"]
    if kind=="array":
        base=list[_annotation(schema["items"])]
    else:
        base={"string":str,"integer":int,"number":float,"boolean":bool}[kind]
    constraints={}
    for a,b in (("pattern","pattern"),("minLength","min_length"),("maxLength","max_length"),
                ("minItems","min_length"),("maxItems","max_length"),("minimum","ge"),("maximum","le"),
                ("description","description")):
        if a in schema:constraints[b]=schema[a]
    return Annotated[base,Field(**constraints)] if constraints else base

@lru_cache(maxsize=None)
def request_type(endpoint):
    variants=[]
    for view,route in FAMILIES[endpoint].items():
        model_fields={"view":(Literal.__getitem__((view,)), ...)}
        schema=route.spec.schema
        for key,prop in schema["properties"].items():
            ann=_annotation(prop)
            model_fields[key]=(ann,...) if key in schema["required"] else (Union[ann,None],prop.get("default"))
        cls=create_model(endpoint.title().replace("_","")+view.title().replace("_",""),
                         __config__=ConfigDict(extra="forbid",strict=True),**model_fields)
        variants.append(cls)
    return variants[0] if len(variants)==1 else Annotated[Union.__getitem__(tuple(variants)),Field(discriminator="view")]
