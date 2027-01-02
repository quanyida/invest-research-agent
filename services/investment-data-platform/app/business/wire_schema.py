"""Exact model-facing contracts derived from the deployed business views.

The route schemas remain the source of truth for field names, types, defaults,
and consolidated AKShare selector variants. The additional constraints below
describe semantic planners' finite cross-field rules; dates/identities and
data-dependent restrictions still require server-side validation.
"""
from copy import deepcopy
from itertools import product
from collections import defaultdict

from . import financial, valuation, semantic_quotes as quotes
from .common import catalog

def _enum(values):
    values = list(values)
    return {"const": values[0]} if len(values) == 1 else {"enum": values}

def _case(props, selections=None, *, required=(), forbidden=(), extra=None):
    """A selector omission is valid only when its actual default is allowed."""
    conditions = {}
    keys = list(required)
    for key, values in (selections or {}).items():
        if isinstance(values, str):
            values = (values,)
        else:
            values = tuple(values)
        conditions[key] = _enum(values)
        if props[key].get("default") not in values and key not in keys:
            keys.append(key)
    for key in forbidden:
        conditions[key] = False
    conditions.update(extra or {})
    out = {"properties": conditions}
    if keys:
        out["required"] = keys
    return out

def _matrix(props, dimensions, fixed_count, accepts):
    """Project finite selector constraints from the actual no-I/O planner.

    Group identical suffix constraints, retaining the exact legal combinations
    rather than publishing the Cartesian product of independent enum values.
    """
    values = [props[k]["enum"] for k in dimensions]
    grouped = defaultdict(list)
    for fixed in product(*values[:fixed_count]):
        valid = defaultdict(list)
        for rest in product(*values[fixed_count:]):
            q = dict(zip(dimensions, fixed + rest))
            if accepts(q):
                valid[rest[:-1]].append(rest[-1])
        for prefix, last in valid.items():
            grouped[(fixed, tuple(last))].append(prefix)
    cases = []
    for (fixed, last), prefixes in grouped.items():
        # For these matrices there are exactly two suffix selector dimensions.
        assert all(len(p) == 1 for p in prefixes)
        selection = dict(zip(dimensions[:fixed_count], fixed))
        selection[dimensions[-2]] = [p[0] for p in prefixes]
        selection[dimensions[-1]] = list(last)
        cases.append(_case(props, selection))
    return cases

def _quote_cases(view, props):
    from ..data import DataError
    if view == "history":
        def accepts(q):
            market = q["market"]
            symbol = ("689009" if q["instrument"] == "cdr" else
                      {"A":"600519","HK":"00700","US":"MSFT","STAR":"688001",
                       "B":"900901","AH":"00700"}[market])
            try:
                quotes.history_plan(symbol, "20240930", **q)
            except (DataError, ValueError, KeyError, TypeError):
                return False
            return True
        return _matrix(props, ("market","source","instrument","frequency","adjustment"), 3, accepts)
    if view == "minute_bars":
        def accepts(q):
            symbol = {"A":"600519","HK":"00700","US":"MSFT","B":"900901"}[q["market"]]
            try:
                quotes.minute_plan(symbol,"2024-09-30 09:30:00","2024-09-30 15:00:00",**q)
            except (DataError, ValueError, KeyError, TypeError):
                return False
            return True
        return _matrix(props, ("market","source","frequency","adjustment"), 2, accepts)
    return []

def _financial_cases(props):
    def c(selections, required=(), forbidden=()):
        return _case(props,selections,required=required,forbidden=forbidden)
    base = {"market":"A","listing_status":"listed"}
    em = {"source":("auto","eastmoney"),**base}
    return [
        c({**em,"period_basis":("reported","annual")},forbidden=("quarter","metric_name")),
        c({**em,"period_basis":"single_quarter","statement":tuple(financial.QUARTER)},forbidden=("quarter","metric_name")),
        c({"source":("auto","eastmoney"),"market":"HK","listing_status":"listed","period_basis":("reported","annual")},forbidden=("quarter",)),
        c({"source":("auto","eastmoney"),"market":"US","listing_status":"listed","period_basis":("annual","single_quarter","cumulative")},forbidden=("quarter",)),
        c({"source":("auto","eastmoney"),"market":"A","listing_status":"delisted","period_basis":"reported"},forbidden=("quarter","metric_name")),
        c({"source":"sina",**base,"period_basis":"reported"},forbidden=("quarter","metric_name")),
        c({"source":"ths",**base,"period_basis":("reported","annual")},forbidden=("quarter",)),
        c({"source":("auto","ths"),**base,"period_basis":"reported"},required=("quarter",)),
    ]

def _period_snapshot_cases(props):
    cases=[]
    for market, statement, interface in [
        *(("A",key,name) for key,name in financial.TABLES.items()),
        ("BJ","balance","stock_zcfz_bj_em"),
    ]:
        raw={f["name"] for f in catalog()[interface]["response_fields"]}
        allowed=[f for f in props["fields"]["items"]["enum"]
                 if financial.CANONICAL.get(interface,{}).get(financial.ALIASES.get(f,f),financial.ALIASES.get(f,f)) in raw]
        cases.append(_case(props,{"market":market,"statement":statement},
                           extra={"fields":{"items":{"enum":allowed}}} if allowed else {"fields":False}))
    return cases

def _valuation_cases(view,props):
    cases=[]
    for market in ("A","HK","US"):
        for source in ("auto","eastmoney","baidu","eniu"):
            try:
                resolved=valuation.source_for(market,source)
            except ValueError:
                continue
            allowed=list({"eastmoney":valuation.EM,"baidu":valuation.BAIDU,"eniu":valuation.ENIU}[resolved])
            if view=="percentile":
                allowed=[x for x in allowed if x in ("PE","PE_TTM","PE_STATIC","PB")]
            # The percentile handler defaults to PE_TTM, which Eniu does not
            # expose. Explicit PE/PB input is necessary for that combination.
            required=("measures",) if view=="percentile" and resolved=="eniu" else ()
            cases.append(_case(props,{"market":market,"source":source},
                               required=required,extra={"measures":{"items":{"enum":allowed}}}))
    return cases

def _semantic_constraints(endpoint,view,props):
    constraints=[]
    if endpoint=="get_quotes" and view in ("history","minute_bars"):
        constraints.append({"anyOf":_quote_cases(view,props)})
        if view=="history":
            constraints.append({
                "if":{"properties":{"adjustment":{"enum":["forward_factor","backward_factor"]}},"required":["adjustment"]},
                "then":{"properties":{"fields":{"items":{"not":{"enum":list(dict.fromkeys([*quotes.quote.QUOTE_FIELDS,*quotes.quote.A_FIELDS]))}}}}}
            })
    elif (endpoint,view)==("get_trade_ticks","transactions"):
        constraints.append({"anyOf":[
            _case(props,{"source":("auto","sina")},required=("trade_date",)),
            _case(props,{"source":("auto","eastmoney","tencent")},forbidden=("trade_date",)),
        ]})
    elif (endpoint,view)==("get_board_quotes","history"):
        constraints.append({"anyOf":[
            _case(props,{"frequency":quotes.MIN_FREQ,"source":("auto","eastmoney"),"adjustment":"none"}),
            _case(props,{"frequency":tuple(quotes.FREQ),"source":("auto","eastmoney")},required=("start_date",)),
            _case(props,{"frequency":"day","source":"ths","adjustment":"none"},required=("start_date",)),
        ],"dependentRequired":{"end_date":["start_date"]}})
    elif (endpoint,view)==("get_financial_statements","company_history"):
        constraints.append({"anyOf":_financial_cases(props)})
    elif (endpoint,view)==("get_financial_statements","period_snapshot"):
        constraints.append({"anyOf":_period_snapshot_cases(props)})
    elif endpoint=="get_valuation":
        constraints.append({"anyOf":_valuation_cases(view,props)})
    elif (endpoint,view)==("get_market_statistics","exchange_summary"):
        constraints.append({"oneOf":[
            _case(props,{"exchange":"SH"},forbidden=("date",)),
            _case(props,{"exchange":"SZ"},required=("date",)),
        ]})
    elif (endpoint,view)==("get_connect_holdings","holdings"):
        constraints.append({"oneOf":[
            _case(props,{"direction":"south","market":("AH","HK")}),
            _case(props,{"direction":("north","sh","sz"),"market":("AH","A")}),
        ]})
    return constraints

def _clean(value):
    if isinstance(value,list):
        return [_clean(x) for x in value]
    if isinstance(value,dict):
        return {k:_clean(v) for k,v in value.items() if k!="title" and not (k=="description" and not v)}
    return value

def view_schema(endpoint,view,route):
    spec=route.spec
    schema=deepcopy(spec.schema)
    props=schema["properties"]
    props["view"]={"type":"string","const":view}
    schema["required"]=["view",*schema["required"]]
    # At the family boundary every view has its exact field definition.
    # The nested provider branch needs only selector values and differences
    # from the enclosing view. An empty property still marks an allowed field;
    # its type/limits remain enforced by the encompassing view.
    if "oneOf" in schema:
        for variant in schema["oneOf"]:
            variant["properties"]={
                key:({} if value==props.get(key) else value)
                for key,value in variant["properties"].items()
            }
            variant["properties"]["view"]={}
            variant["required"]=["view",*variant["required"]]
            # Foreign view/variant fields must not be accepted.
            variant["additionalProperties"]=False
    constraints=_semantic_constraints(endpoint,view,props)
    if constraints:
        schema["allOf"]=constraints
    # Keep argument order and descriptions meaningful to the calling model.
    schema["properties"]={"view":props.pop("view"),**props}
    return _clean(schema)

def request_schema(endpoint,views):
    branches=[view_schema(endpoint,view,route) for view,route in views.items()]
    if len(branches)==1:
        return branches[0]
    return {"type":"object","properties":{"view":{"type":"string","enum":list(views)}},
            "required":["view"],"oneOf":branches}
