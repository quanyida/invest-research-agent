from __future__ import annotations
import argparse
import json
from pathlib import Path


def fmt(v, digits=2):
    return "N/A" if v is None else f"{v:.{digits}f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("summary", type=Path)
    ap.add_argument("report", type=Path)
    ap.add_argument("observed", type=Path)
    args = ap.parse_args()
    data = json.loads(args.summary.read_text(encoding="utf8"))
    sections = json.loads(args.observed.read_text(encoding="utf8"))
    cur, hist = data["current"], data["historical"]
    def triple(p):
        return "N/A" if not p["n"] else f'{p["wins"]}/{p["ties"]}/{p["losses"]}'
    def raw(p):
        return "/".join(fmt(p.get(k)) for k in ("agent", "baseline"))
    def delta(p):
        return "N/A" if not p["n"] else f'{p["delta"]:+.2f}'
    chart = ["| 题组 | 有效配对 | 本次：投研 / 普通 | 本次差值 | 历史：投研 / 普通 | 历史差值 | 本次胜/平/负 |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for k,label in (("all","全部"),("A","A 固定数据"),("B","B 联网研究"),("C","C 固定数据 + 联网")):
        m,n=cur[k]["pair"],hist[k]["pair"]
        chart.append(f'| {label} | {m["n"]} | {raw(m)} | {delta(m)} | {raw(n)} | {delta(n)} | {triple(m)} |')
    bootstrap=cur["all"]["historical_bootstrap_definition_interval"]
    if bootstrap:
        chart.extend(["", f"沿用历史配对 Bootstrap 口径，当前 95% 区间 [{bootstrap[0]:+.2f}, {bootstrap[1]:+.2f}]。"
                      "若区间跨 0，不能把样本均分领先当成稳定优势。"])
    common=data["common_pair_comparison"]
    if common["excluded"]:
        x=common["historical"]["all"]["pair"]
        chart.extend(["",f"仅比较本次可打分的 {common['n']} 对，历史同题差值 {delta(x)}；未纳入："
                      +"，".join(common["excluded"])+"。缺失不计 0 分或平局。"])
    chart.extend(["", "| 同场景分项 | 本次投研 / 普通 | 历史投研 / 普通 |", "|---|---:|---:|"])
    for k,row in data["scenes"].items():
        chart.append(f'| {k} | {raw(row["current"])} | {raw(row["historical"])} |')
    chart.extend(["", "| 原评分维度 | 有效对 | 本次投研 / 普通 | 历史投研 / 普通 |", "|---|---:|---:|---:|"])
    for k,row in cur["all"]["directions"].items():
        chart.append(f'| {k} | {row["n"]} | {raw(row)} | {raw(hist["all"]["directions"][k])} |')
    eff = ["| 指标 | 投研 Agent | 普通 Agent |", "|---|---:|---:|"]
    a,b=[cur["all"]["arm"][k] for k in ("agent","baseline")]
    def get(row,k,m="sum",unit=1,digits=0):
        v=row[k][m]
        return fmt(v/unit if v is not None else None,digits)
    for name,k,m,u,d in (
       ("输入 Token 总计","prompt_tokens","sum",1,0),
       ("输出 Token 总计","completion_tokens","sum",1,0),
       ("模型报告总 Token","answer_tokens","sum",1,0),
       ("每题平均 Token","answer_tokens","mean",1,1),
       ("响应 P50（秒）","wall_ms","p50",1000,2),
       ("响应 P95（秒）","wall_ms","p95",1000,2),
       ("工具调用总计","tool_calls","sum",1,0),
       ("其中 web_search 调用","search_calls","sum",1,0),
       ("答题模型调用","llm_calls","sum",1,0),
       ("执行期间评审 Token（含冻结 A）","judge_tokens","sum",1,0)):
        eff.append(f"| {name} | {get(a,k,m,u,d)} | {get(b,k,m,u,d)} |")
    eff.extend(["| 单题实付金额 | N/A | N/A |", "| 总实付金额 | N/A | N/A |", "",
                "用量以答题观测记录为准，评审独立列出；不包含未纳入结果的试跑或服务后台开销。"
                "没有账单、缓存计费和网关的逐题实付回执，不从 Token 猜金额。P50/P95 含本地排队、工具、推理与收集轮询；"
                "两臂各分三路采集，不能视作无并发时的基准。"])
    sections["RESULT_TABLE"]=chr(10).join(chart)
    sections["RESULT_EFFICIENCY"]=chr(10).join(eff)+chr(10)+chr(10)+sections.get("RESULT_EFFICIENCY","")
    text=args.report.read_text(encoding="utf8")
    for k in ("RESULT_HEAD","RESULT_TABLE","RESULT_MEMORY","RESULT_FAILURES","RESULT_EFFICIENCY"):
        if text.count(k)!=1 or not sections.get(k):
            raise SystemExit("missing unique section " + k)
        text=text.replace(k,sections[k])
    args.report.write_text(text,encoding="utf8")


if __name__=="__main__":
    main()
