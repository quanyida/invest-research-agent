---
name: stock-valuation
description: 个股当前或历史估值 PE/PB、历史分位、行业市盈率、市场估值与股息率。
license: MIT
compatibility: AgentScope 2.0.12; governed investment-data MCP
metadata:
  author: invest-research-agent
  version: 1.0.0
---

# 个股当前或历史估值 PE/PB、历史分位、行业市盈率、市场估值与股息率。

先读取本 Skill，再通过 run_financial_skill 的 requests 数组调用业务 Script；多项独立需求可合并一批，跨 Skill 先分别激活。不得猜测底层接口或执行任意脚本。

示例 requests（仅说明格式，不是固定用户数据；请求项可选 offset、limit、refresh）：
[{"skill": "stock-valuation", "script": "historical_valuation", "params": {"symbol": "600519", "start_date": "20240603", "measures": ["PE_TTM", "PB"]}}]

## 可执行业务与参数

### historical_valuation
个股指定日期或区间估值，PE/PB可在一个请求组合；亿牛网港股PE用 source=eniu、measures=[PE]
参数（必填标*）：
- symbol*：string A股6位、港股5位、美股ticker
- market：string ；可选值：A/HK/US；默认 'A'
- source：string 指定来源必须尊重：A东财，美股/港股百度；亿牛网仅港股；可选值：auto/eastmoney/baidu/eniu；默认 'auto'
- measures：array 所需指标；不填则提供可用原始字段；可选值：PE/PE_TTM/PE_STATIC/PB/PCF/PS/MARKET_CAP/DIVIDEND/ROE
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD

### current_valuation
个股最新可得估值PE/PB，标注源数据日期，非实时保证
参数（必填标*）：
- symbol*：string A股6位、港股5位、美股ticker
- market：string ；可选值：A/HK/US；默认 'A'
- source：string 指定来源必须尊重：A东财，美股/港股百度；亿牛网仅港股；可选值：auto/eastmoney/baidu/eniu；默认 'auto'
- measures：array 所需指标；不填则提供可用原始字段；可选值：PE/PE_TTM/PE_STATIC/PB/PCF/PS/MARKET_CAP/DIVIDEND/ROE

### valuation_percentile
指定历史区间PE/PB分位：完整原始序列、剔除null/非正数、同日冲突拒绝；输出样本和方法（非计算凭证）
参数（必填标*）：
- symbol*：string A股6位、港股5位、美股ticker
- market：string ；可选值：A/HK/US；默认 'A'
- source：string 指定来源必须尊重：A东财，美股/港股百度；亿牛网仅港股；可选值：auto/eastmoney/baidu/eniu；默认 'auto'
- measures：array 所需指标；不填则提供可用原始字段；可选值：PE/PE_TTM/PE_STATIC/PB/PCF/PS/MARKET_CAP/DIVIDEND/ROE
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date*：string YYYYMMDD or YYYY-MM-DD

### industry_valuation
巨潮行业静态市盈率，行业名称和日期，区分加权/中位/算术平均
参数（必填标*）：
- industry*：string 行业名称
- date*：string YYYYMMDD or YYYY-MM-DD
- classification：string ；可选值：证监会行业分类/国证行业分类；默认 '证监会行业分类'
- fields：array 所需指标；不填则提供可用原始字段；可选值：静态市盈率-加权平均/静态市盈率-中位数/静态市盈率-算术平均/公司数量/总市值-静态/净利润-静态

### market_dividend_yield
乐咕乐股A股市场历史股息率，不是个股股息率；market=SH上证A股、SZ深证A股、CHINEXT创业板、STAR科创板
参数（必填标*）：
- market*：string ；可选值：SH/SZ/CHINEXT/STAR
- source：string ；可选值：legu；默认 'legu'
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD

### market_valuation
乐咕乐股主板市场历史PE或PB，不同市场与个股区分
参数（必填标*）：
- market*：string Prefer SH/SZ/CHINEXT/STAR; legacy Chinese names also accepted；可选值：SH/SZ/CHINEXT/STAR/上证/深证/创业板/科创版
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- measure：string ；可选值：PE/PB；默认 'PE'

### valuation_aggregate_valuation
指数及市场级PE/PB、股息率、股债利差、巴菲特和破净统计；不混同个股。适用组合（需填写其参数）：index_dividend_yield/legu/HK: 无其它参数；equity_bond_spread/legu/A: 无其它参数；buffett_indicator/legu/A: 无其它参数；equal_weight_pe/legu/A: 无其它参数；equal_weight_pb/legu/A: 无其它参数；index_pe/legu/A: index；index_pb/legu/A: index；below_book_value/legu/A: scope
参数（必填标*）：
- kind*：string 业务数据类别；可选值：index_dividend_yield/equity_bond_spread/buffett_indicator/equal_weight_pe/equal_weight_pb/index_pe/index_pb/below_book_value
- source：string 数据来源，歧义时必须指定；可选值：legu；默认 'legu'
- market：string 数据适用市场；可选值：HK/A
- index：string 指数名称；可选值：上证50/沪深300/上证380/创业板50/中证500/上证180/深证红利/深证100/中证1000/上证红利/中证100/中证800
- scope：string 目标市场或披露范围；可选值：全部A股/沪深300/上证50/中证500
- fields：array 可选原始字段；不填返回该数据集默认字段

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
