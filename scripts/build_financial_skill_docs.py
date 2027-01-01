"""Generate/check the deployed business Skill bodies from their static script specs."""
from pathlib import Path
import argparse
import sys
import json

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"services/agent-service")]
from agent_service.tools.financial_scripts.runtime import scripts

DESCRIPTIONS={
 "stock-quote":"个股行情：历史日线/收盘/开盘、实时行情、五档盘口买卖价格。",
 "stock-valuation":"个股当前或历史估值 PE/PB、历史分位、行业市盈率、市场估值与股息率。",
 "stock-financial":"指定报告期利润表、资产负债表、现金流量表、个股历史财报、商誉及预约披露。",
 "stock-flow":"沪深港通个股持股、北/南向历史资金流、深港通参考汇率、个股资金流。",
 "stock-holder":"股东户数、十大股东统计和持股变化（不是港股通个股持股）。",
 "stock-board":"新浪行业板块、同花顺概念板块行情、历史指数点位、公司家数。",
 "stock-research":"机构调研统计、分析师年度指数排行；原文研报另用金融原文工作流。",
 "stock-issuance":"新股发行价、打新收益率、申购中签与上市信息。",
 "stock-other":"技术选股创新高名单、前期高点及日期；不替代历史行情。",
}
EXAMPLES={
 "stock-quote":("historical_quote",{"symbol":"600519","start_date":"20240603","fields":["收盘"]}),
 "stock-valuation":("historical_valuation",{"symbol":"600519","start_date":"20240603","measures":["PE_TTM","PB"]}),
 "stock-financial":("period_statement",{"symbol":"600519","date":"20240331","statement":"income","fields":["净利润"]}),
 "stock-flow":("connect_holdings",{"symbol":"00700","direction":"南向持股","start_date":"20261112","fields":["当日收盘价"]}),
 "stock-holder":("shareholder_count",{"symbol":"600519","date":"20240930"}),
 "stock-board":("concept_index",{"concept":"阿里巴巴概念","start_date":"20250321","fields":["开盘价"]}),
 "stock-research":("institution_research",{"symbol":"600519","start_date":"20261101","fields":["接待机构数量"]}),
 "stock-issuance":("ipo_return",{"symbol":"688123","fields":["发行价"]}),
 "stock-other":("technical_breakout",{"symbol":"600519","window":"创月新高","fields":["前期高点"]})
}

def body(skill,entries):
    name,params=EXAMPLES[skill]
    lines=["---",f"name: {skill}",f"description: {DESCRIPTIONS[skill]}","license: MIT","compatibility: AgentScope 2.0.12; governed investment-data MCP","metadata:","  author: invest-research-agent","  version: 1.0.0","---","",
           f"# {DESCRIPTIONS[skill]}","",
           "先读取本 Skill，再通过 run_financial_skill 的 requests 数组调用业务 Script；多项独立需求可合并一批，跨 Skill 先分别激活。不得猜测底层接口或执行任意脚本。","",
           "示例 requests（仅说明格式，不是固定用户数据；请求项可选 offset、limit、refresh）：",json.dumps([{"skill":skill,"script":name,"params":params}],ensure_ascii=False),"",
           "## 可执行业务与参数"]
    for spec in entries.values():
        lines.extend(["",f"### {spec.name}",spec.description,"参数（必填标*）："])
        for key,p in spec.schema["properties"].items():
            typ=p["type"]
            choices=p.get("enum") or (p.get("items") or {}).get("enum")
            detail=("；可选值："+"/".join(map(str,choices))) if choices else ""
            if "default" in p:detail+="；默认 "+repr(p["default"])
            desc=p.get("description") or ""
            lines.append(f"- {key}{'*' if key in spec.schema['required'] else ''}：{typ} {desc}{detail}")
    lines+=["","## 结果规则","- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。","- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。","- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。"]
    return "\n".join(line.rstrip() for line in lines)+"\n"

def main():
    p=argparse.ArgumentParser();p.add_argument("--check",action="store_true");args=p.parse_args();total=0
    for k,entries in scripts().items():
        path=ROOT/"services/agent-service/agent_service/tools/skill"/k/"SKILL.md"
        expected=body(k,entries);total+=len(entries)
        if args.check:
            assert path.read_text("utf8")==expected,k
        else:path.write_text(expected,"utf8")
    print(f"{len(DESCRIPTIONS)} skills, {total} business scripts")

if __name__=="__main__":main()
