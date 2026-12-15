"""Shared L2/L4 rules. Unknown names are never converted to guessed tickers."""

import re
from datetime import date

# Only unambiguous names and exchange-qualified aliases belong here.
_NAMES = {
    "600519": ("贵州茅台", "茅台", "600519.SH"),
    "000858": ("五粮液", "000858.SZ"),
    "300750": ("宁德时代", "宁德", "300750.SZ"),
    "002594": ("比亚迪", "002594.SZ"),
    "300308": ("中际旭创", "旭创", "300308.SZ"),
    "300394": ("天孚通信", "300394.SZ"),
    "300502": ("新易盛", "300502.SZ"),
    "300866": ("安克创新", "安克", "300866.SZ"),
    "002475": ("立讯精密", "立讯", "002475.SZ"),
    "00700.HK": ("腾讯控股", "腾讯", "00700"),
    "NVDA": ("英伟达", "NVIDIA"),
    "000001.SH": ("上证指数", "沪指"),
    "000001.SZ": ("平安银行",),
    "AAPL": ("苹果公司",),
    "MSFT": ("微软",),
    "TSLA": ("特斯拉",),
    "腾讯概念": ("腾讯概念股",),
}
_ALIASES = {name: key for key, names in _NAMES.items() for name in (key, *names)}
_ENTITY = re.compile(
    r"(?<![A-Z0-9])(?:\d{6}(?:\.(?:SH|SZ|BJ))?|\d{5}(?:\.HK)?|NVDA|NVIDIA|AAPL|MSFT|TSLA)(?![A-Z0-9]|\.[A-Z0-9]|\s*(?:元|亿|万|[%％]))|"
    + "|".join(sorted((s for s in _ALIASES if not s.isascii()), key=len, reverse=True)),
    re.I,
)


def canonical(subject):
    raw = subject.strip().upper()
    if not raw.isascii():
        return _ALIASES.get(raw, subject.strip())
    if re.fullmatch(r"\d{5}", raw):
        return raw + ".HK"
    return _ALIASES.get(raw, re.sub(r"^((?!000001)\d{6})\.(SH|SZ|BJ)$", r"\1", raw))


def entities(text):
    found = {canonical(m.group()) for m in _ENTITY.finditer(text)}
    if found & {"000001.SH", "000001.SZ"}:
        found.discard("000001")
    return found


def aliases(keys):
    return [name for key in keys for name in (key, *_NAMES.get(key, ()))]


def user_stock_mentions(messages):
    """Return known, explicit user mentions with their first source request."""
    seen = {}
    for row in messages:
        if row.get("role") != "user" or not row.get("request_id"):
            continue
        for key in sorted(entities(str(row.get("content") or ""))):
            if key not in _NAMES or not key.isascii() or key == "000001.SH":
                continue
            seen.setdefault(key, {"subject":key,"title":_NAMES[key][0],"source_request":str(row["request_id"])})
    return list(seen.values())


def dimension_key(dimension):
    name = dimension.strip().lower()
    return {
        "基本面": "fundamental",
        "fundamentals": "fundamental",
        "outlook": "fundamental",
        "overall": "fundamental",
        "看法": "fundamental",
        "估值": "valuation",
        "买入意向": "buy_intent",
        "buy": "buy_intent",
        "trading_intent": "buy_intent",
        "操作意向": "buy_intent",
        "风险": "risk",
        "持有周期": "horizon",
    }.get(name, name)


_METRICS = {
    "毛利率": "毛利率",
    "营业收入": "营收",
    "营收": "营收",
    "净利率": "净利率",
    "归母净利润": "归母净利润",
    "净利润": "净利润",
    "储能收入占比": "储能占比",
    "储能占比": "储能占比",
}
_METRIC = re.compile("|".join(_METRICS))
_QUARTER = re.compile(
    r"(?:(20\d\d|今年|去年)\s*年?\s*)?(?:Q([1-4])|第?([一二三四1234])季(?:度|报))", re.I
)
_AMOUNT = re.compile(r"(?<![\d.])[-+]?\d+(?:\.\d+)?\s*(?:[%％]|(?:万亿|亿|万)元?|元)")


def quarters(text, year=None):
    for match in _QUARTER.finditer(text):
        y, n, cn = match.groups()
        q = n or cn.translate(str.maketrans("一二三四", "1234"))
        if y in ("今年", "去年"):
            y = (year or date.today().year) - int(y == "去年")
        yield f"{y or year or ''}Q{q}"


def numeric_metric(text):
    return bool(_METRIC.search(text) and _AMOUNT.search(text))


def is_question(text):
    return bool(re.search(r"[?？]|是否|是不是|能否|有没有|多少|(?:吗|么|呢)[啊呀吧]?\s*(?:[。，,！!]|$)", text))


def financial_facts(text, year, anchor=None):
    """Carry omitted labels only within one statement. Never infer a value."""
    for sentence in re.split(r"[。；;\n]", text):
        if re.search(
            r"[?？]|是否|假设|如果|预计|预测|可能|传闻|据说|目标|高于|低于|大于|小于|[<>]",
            sentence,
        ):
            continue
        if is_question(sentence):
            continue
        company, period, metric = anchor, None, None
        for part in re.split(r"[,，、]", sentence):
            if re.search(r"不是|并非|有误|错误|原为|此前", part):
                continue
            names = entities(part)
            # Only a label/value continuation can inherit a company. A new
            # unrecognized prefix invalidates the anchor for subsequent clauses.
            if company and not names:
                prefix = _QUARTER.sub("", part).strip()
                if prefix and not (_METRIC.match(prefix) or re.match(
                    r"^(?:去年同期|更正为|改为|其中|同期|[:：])", prefix
                )):
                    company = None
            periods = list(quarters(part, year))
            metrics = _METRIC.findall(part)
            amounts = _AMOUNT.findall(part)
            if max(map(len, (names, periods, metrics, amounts))) > 1:
                company = period = metric = None
                continue
            if (
                not names
                and amounts
                and not periods
                and not metrics
                and not re.match(r"\s*(?:去年同期|更正为|改为)", part)
            ):
                continue
            if names:
                company = next(iter(names))
            if periods:
                period = periods[0]
            if "去年同期" in part and period and not periods:
                period = str(int(period[:4]) - 1) + period[4:]
            if metrics:
                metric = _METRICS[metrics[0]]
            if not (company and period and metric and amounts) or re.search(
                r"同比|环比|增长|增速|下降|提升|下滑", part
            ):
                continue
            value = amounts[0].replace("％", "%")
            if value.endswith("%") != metric.endswith(("率", "占比")):
                continue
            label = _NAMES.get(company, (company,))[0]
            yield dict(
                memory_type="fact",
                subject=company,
                dimension=f"report:{period}:{metric}",
                source_kind="user_explicit",
                confidence=0.95,
                quote=part.strip(),
                content=f"用户记录的历史值：{label} {period} {metric} {value}",
            )


def wants_history(query):
    return bool(re.search(r"之前|曾经|改口|历史观点|态度.*变|观点.*变|反转", query))


class Scope:
    def __init__(self, query):
        self.keys = entities(query)
        self.periods = set(quarters(query))
        self.metrics = {_METRICS[m] for m in _METRIC.findall(query)}
        if "同比" in query:
            self.periods.update(
                {str(int(p[:4]) - 1) + p[4:] for p in self.periods if len(p) == 6}
            )
        self.previous = "去年同期" in query and not self.periods
        if "去年同期" in query and self.periods and "同比" not in query:
            self.periods = {
                str((int(p[:4]) if len(p) == 6 else date.today().year) - 1) + p[-2:]
                for p in self.periods
            }
        self.personal = bool(re.search(r"我(?!国|们国家)|本人", query))
        self.theme = (
            re.search(
                r"我(?:对|怎么看)([\u4e00-\u9fffA-Za-z]{2,16}?)(?:的(?:观点|看法|判断|态度)|怎么看|是什么态度|[?？]?$)",
                query,
            )
            if not self.keys
            else None
        )
        self.attribute = re.search(r"持仓成本|成本价|止损位|目标价|持仓数量", query)
        self.position = bool(re.search(r"减仓|仓位|持仓.*多少|买.*了吗", query))
        self.profile = bool(
            re.search(r"偏好|筛选|选股|风险承受|投资风格|持有周期|投资期限", query)
        )
        self.criteria_reference = bool(
            re.search(
                r"(?:这|那)(?:个|些|套|几条|几个|三条|三个)?(?:逻辑|条件|标准|要求)"
                r"|(?:之前|前面|上次|刚才|此前).{0,16}(?:逻辑|条件|标准)"
                r"|(?:我|我们).{0,8}(?:筛选|选股|投资)(?:条件|标准|逻辑)",
                query,
            )
        )
        self.profile = self.profile or self.criteria_reference
        self.dimension = None
        if self.personal:
            dims = [
                d
                for d, pattern in (
                    ("valuation", "估值"),
                    ("fundamental", "基本面"),
                    ("buy_intent", "想买|打算买|会买|加仓|持仓打算"),
                )
                if re.search(pattern, query)
            ]
            if len(dims) == 1:
                self.dimension = dims[0]
        self.strict = bool(
            self.keys
            or self.periods
            or self.metrics
            or self.attribute
            or self.personal
            or self.position
            or self.previous
        )

    def matches(self, row):
        subject = canonical(row["subject"])
        if self.keys and subject not in self.keys:
            return False
        if self.keys and entities(row["content"]) - self.keys:
            return False
        if (
            self.theme
            and self.theme.group(1).upper() not in (subject + row["content"]).upper()
        ):
            return False
        if self.position and (
            row["memory_type"] != "fact"
            or not re.search(
                "持仓|仓位|持有|加了|减了|买了|卖了|买入|卖出|加仓|减仓|增持|减持|清仓|减半|建仓",
                row["content"],
            )
        ):
            return False
        if self.personal and row["source_kind"] not in (
            "user_explicit",
            "user_inferred",
        ):
            return False
        content = row["content"]
        if self.attribute:
            attr = self.attribute.group()
            pattern = "持仓成本|成本价|买入成本" if "成本" in attr else attr
            if row["memory_type"] != "fact" or not re.search(pattern, content):
                return False
        dim = row["dimension"]
        transaction = (
            self.dimension == "buy_intent"
            and row["memory_type"] == "fact"
            and re.search("减仓|减了|减持|清仓|增持|买了|买入|加仓|卖了|卖出", content)
        )
        if self.dimension and not transaction and dimension_key(dim) != self.dimension:
            return False
        if self.periods or self.metrics or self.previous:
            if (
                self.metrics
                and not self.profile
                and row["memory_type"] in ("user_profile", "investment_preference")
            ):
                return False
            periods = list(quarters(content))
            metrics = {_METRICS[m] for m in _METRIC.findall(content)}
            if self.periods and (
                not periods
                or not all(any(p.endswith(q) for q in self.periods) for p in periods)
            ):
                return False
            if self.metrics and (not metrics or not metrics <= self.metrics):
                return False
            if self.previous and (
                len(periods) != 1
                or not periods[0].startswith(str(date.today().year - 1))
            ):
                return False
        return True
