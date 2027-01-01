"""Single source of truth for the deployed business API and client manifest."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Literal, Union
from pydantic import ConfigDict, Field, create_model, model_validator
from jsonschema import Draft202012Validator, ValidationError
from ..data import DataError
from . import quote, valuation, financial, flow, holder, board, research, issuance, other, extra, consolidated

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

ROUTES=tuple(Route(skill,*MAPPINGS[s.name],s) for skill,module in PACKS for s in module.SCRIPTS)+tuple(Route(*x) for x in extra.EXTRA)+tuple(Route(*x) for x in consolidated.ROUTE_SPECS)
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
        ann=Literal.__getitem__(tuple(schema["enum"]))
        return Annotated[ann,Field(description=schema["description"])] if schema.get("description") else ann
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
        model_fields={"view":(Annotated[Literal.__getitem__((view,)),Field(description=route.spec.description)], ...)}
        schema=route.spec.schema
        for key,prop in schema["properties"].items():
            ann=_annotation(prop)
            model_fields[key]=(ann,...) if key in schema["required"] else (Union[ann,None],prop.get("default"))
        cls=create_model(endpoint.title().replace("_","")+view.title().replace("_",""),
                         __config__=ConfigDict(extra="forbid",strict=True),**model_fields)
        variants.append(cls)
    return variants[0] if len(variants)==1 else Annotated[Union.__getitem__(tuple(variants)),Field(discriminator="view")]


def _merge_property(specs):
    """Compact family input schema; exact view/variant validation is separate.
    No raw parameter bag, no endpoints selected dynamically by a model.
    """
    t=specs[0]["type"]
    if any(s["type"]!=t for s in specs):raise RuntimeError("incompatible family field types")
    if all(s==specs[0] for s in specs):return specs[0]
    out={"type":t}
    descriptions=list(dict.fromkeys(s.get("description","") for s in specs if s.get("description")))
    if descriptions:out["description"]="；".join(descriptions)[:220]
    if all("enum" in s for s in specs):
        out["enum"]=list(dict.fromkeys(v for s in specs for v in s["enum"]))
    elif t=="array":
        out["items"]=_merge_property([s["items"] for s in specs])
        if all("maxItems" in s for s in specs):out["maxItems"]=max(s["maxItems"] for s in specs)
        if all("minItems" in s for s in specs):out["minItems"]=min(s["minItems"] for s in specs)
    elif t=="string":
        if all("maxLength" in s for s in specs):out["maxLength"]=max(s["maxLength"] for s in specs)
        if all("minLength" in s for s in specs):out["minLength"]=min(s["minLength"] for s in specs)
    elif t=="integer":
        if all("minimum" in s for s in specs):out["minimum"]=min(s["minimum"] for s in specs)
        if all("maximum" in s for s in specs):out["maximum"]=max(s["maximum"] for s in specs)
    return out

def family_description(endpoint):
    lines=[]
    for view,r in FAMILIES[endpoint].items():
        spec=r.spec
        group=next((vs for g,vs in consolidated.GROUPS.items() if (g[1],g[2])==(endpoint,view)),None)
        if group is None:
            required=",".join(spec.schema["required"]) or "无"
            optional=",".join(k for k in spec.schema["properties"] if k not in spec.schema["required"])
            lines.append(f"{view}: {spec.description}；必填[{required}]；可选[{optional}]")
        else:
            # Same parameter shape is documented once across multiple sources;
            # no raw AKShare name, no loss of the business selector.
            combos={}
            for v in group:
                keys=",".join(b.key for b in v.bindings if b.key) or "-"
                combos.setdefault(keys,[]).append(f"{v.kind}/{v.source}/{v.market}")
            title=spec.description.split("。适用组合",1)[0]
            detail=";".join(",".join(sel)+"=>"+keys for keys,sel in combos.items())
            filter_hint="；支持时filter_symbol筛个股" if "filter_symbol" in spec.schema["properties"] else ""
            lines.append(f"{view}: {title}；kind/source/market=>所需参数: {detail}{filter_hint}")
    return "金融业务接口。view选择口径，只填该view/组合的参数；fields为所需原始字段；offset/limit过滤后分页。"+chr(10)+chr(10).join(lines)

def _compact_wire_schema(schema):
    # JSON-schema annotations duplicated by Pydantic are not useful to a model.
    # Do not remove validation constraints. Null isn't a legal explicit view
    # field (it is only the model's omitted-field default), so avoid suggesting it.
    def visit(x):
        if isinstance(x,list):
            for v in x:visit(v)
        elif isinstance(x,dict):
            for k in list(x):
                if k=="title" or k=="default" and x[k] is None:x.pop(k,None)
                else:visit(x[k])
            if isinstance(x.get("anyOf"),list) and len(x["anyOf"])==2:
                nonnull=[v for v in x["anyOf"] if v!={"type":"null"}]
                if len(nonnull)==1:
                    x.pop("anyOf")
                    for k,v in nonnull[0].items():x.setdefault(k,v)
    visit(schema)

@lru_cache(maxsize=None)
def native_request_type(endpoint):
    """Single compact typed family schema. The per-view validator is still
    mandatory and rejects wrong-view fields even when their family type fits.
    """
    views=FAMILIES[endpoint]
    fields={}
    for r in views.values():
        for k,v in r.spec.schema["properties"].items():fields.setdefault(k,[]).append(v)
    models={"view":(Literal.__getitem__(tuple(views)), ...)}
    required=set.intersection(*(set(r.spec.schema["required"]) for r in views.values()))
    for k,ss in fields.items():
        ann=_annotation(_merge_property(ss))
        models[k]=(ann,...) if k in required else (Union[ann,None],None)
    @model_validator(mode="after")
    def exact(self):
        q=self.model_dump(exclude_unset=True)
        route=views[q.pop("view")]
        try:validate_request(route.spec,q)
        except DataError as exc:raise ValueError(exc.detail) from exc
        # For consolidated views, also validate the actual kind/source/market
        # and argument mapping without invoking provider or network.
        group=next((vs for g,vs in consolidated.GROUPS.items() if (g[1],g[2])==(endpoint,route.view)),None)
        if group is not None:
            try:consolidated._request(consolidated.choose_variant(group,q),q)
            except (DataError,ValueError) as exc:raise ValueError(str(exc)) from exc
        return self
    return create_model(endpoint.title().replace("_","")+"Request",
                        __config__=ConfigDict(extra="forbid",strict=True,json_schema_extra=_compact_wire_schema),
                        __validators__={"_validate_view":exact},**models)
