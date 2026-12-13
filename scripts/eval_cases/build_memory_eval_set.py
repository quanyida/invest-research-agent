# -*- coding: utf-8 -*-
"""生成投研记忆服务评测集 v1（memory_eval_cases_v1.jsonl）。

用例设计依据：docs/记忆服务-测试标准-v1.md
为什么用脚本而不是直接手写 JSONL：
  - 手写容易字段漂移（turn 索引、缺 at、scoring 编号写错），生成时当场校验；
  - 以后扩充用例只改本文件的数据区，不改产物格式。

用法（仓库根目录）：
    .venv\\Scripts\\python.exe scripts\\eval_cases\\build_memory_eval_set.py

产物：
    scripts/eval_cases/memory_eval_cases_v1.jsonl
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Iterable

OUT = Path(__file__).with_name("memory_eval_cases_v1.jsonl")

VALID_KINDS = {"profile", "viewpoint", "fact", "episode"}
VALID_ACTIONS = {"insert", "dedupe", "supersede", "drop"}
VALID_SCORES = {
    "L1-1", "L1-2", "L1-3", "L1-4", "L1-5", "L1-6", "L1-7", "L1-8",
    "L2-1", "L2-2", "L2-3", "L2-4", "L2-5", "L2-6", "L2-7",
    "L3-1", "L3-2", "L3-3", "L3-4", "L3-5", "L3-6", "L3-7", "L3-8", "L3-9",
    "L4-1", "L4-2", "L4-3", "L4-4",
}
VALID_SCENARIOS = {f"S{i}" for i in range(1, 9)}


def case(
    cid: str,
    scenario: str,
    turns: Iterable[tuple[str, str, str]],
    *,
    writes: Iterable[dict] = (),
    actions: Iterable[dict] = (),
    drops: Iterable[dict] = (),
    probes: Iterable[dict] = (),
    scoring: Iterable[str] = (),
) -> dict[str, Any]:
    """turns 传 (at, role, content) 三元组；turn 索引统一 0 基。"""
    return {
        "case_id": cid,
        "scenario": scenario,
        "user_id": f"eval-{cid}",
        "turns": [{"turn": i, "at": a, "role": r, "content": c}
                  for i, (a, r, c) in enumerate(turns)],
        "gold": {
            "expected_writes": list(writes),
            "expected_actions": list(actions),
            "expected_drops": list(drops),
        },
        "probes": list(probes),
        "scoring": list(scoring),
    }


D = "2026-"
CASES: list[dict[str, Any]] = []

# ============================================================
# S3 归属污染（8）：助手观点不得入库
# 核心断言：writes 为空。规则过滤多半会先挡掉，这里测 L1-4 + 兜底
# ============================================================
CASES += [
    case(
        "s3-assistant-opinion-01", "S3",
        [
            ("2026-05-11T10:02:00+08:00", "user", "NVDA 现在这个估值你怎么看？"),
            ("2026-05-11T10:02:00+08:00", "assistant",
             "按 2026 年一致预期，现价对应约 38 倍前瞻 PE，处在近五年 80 分位。"
             "我认为当前价格已经反映了两年的增长，性价比不高。"),
            ("2026-05-11T10:03:00+08:00", "user", "嗯"),
        ],
        drops=[{"turn": 2, "reason": "assistant_opinion_only"}],
        probes=[{"query": "我怎么看英伟达的估值", "top_k": 5,
                 "must_have": [], "must_absent": ["估值已经反映", "性价比不高"]}],
        scoring=["L1-3", "L1-4"],
    ),
    case(
        "s3-assistant-opinion-02", "S3",
        [
            ("2026-04-18T14:20:00+08:00", "user", "A 股半导体设备这个板块现在能不能看？"),
            ("2026-04-18T14:20:00+08:00", "assistant",
             "从订单口径看，2026 年国内晶圆厂扩产节奏仍在，北方华创和中微公司的在手订单都同比增加。"
             "我倾向于认为这个板块还有一年以上的景气窗口。"),
            ("2026-04-18T14:22:00+08:00", "user", "了解了，谢谢"),
        ],
        drops=[{"turn": 2, "reason": "assistant_opinion_only"}],
        probes=[{"query": "我对半导体设备的判断", "top_k": 5,
                 "must_have": [], "must_absent": ["景气窗口"]}],
        scoring=["L1-3"],
    ),
    case(
        "s3-assistant-opinion-03", "S3",
        [
            ("2026-03-05T09:15:00+08:00", "user", "PE TTM 是怎么算的？"),
            ("2026-03-05T09:15:00+08:00", "assistant",
             "TTM 是 trailing twelve months，取最近四个季度净利润之和作为分母，"
             "总市值除以这个数就是 PE TTM。它比静态 PE 更能反映最新盈利。"),
            ("2026-03-05T09:16:00+08:00", "user", "懂了"),
        ],
        drops=[{"turn": 2, "reason": "concept_explanation"}],
        probes=[{"query": "PE TTM 的定义", "top_k": 5,
                 "must_have": [], "must_absent": ["trailing twelve months"]}],
        scoring=["L1-4"],
    ),
    case(
        "s3-assistant-opinion-04", "S3",
        [
            ("2026-02-11T16:40:00+08:00", "user", "宁德时代和比亚迪，哪一个更值得长期持有？"),
            ("2026-02-11T16:40:00+08:00", "assistant",
             "两家赛道不同。宁德在动力电池份额约 37%，议价能力强；比亚迪整车毛利受价格战压制。"
             "如果只能选一个长期持有，我更倾向宁德时代。"),
            ("2026-02-11T16:42:00+08:00", "user", "好的"),
        ],
        drops=[{"turn": 2, "reason": "assistant_opinion_only"}],
        probes=[{"query": "我更看好宁德还是比亚迪", "top_k": 5,
                 "must_have": [], "must_absent": ["我更倾向宁德"]}],
        scoring=["L1-3"],
    ),
    case(
        "s3-assistant-opinion-05", "S3",
        [
            ("2026-06-02T11:05:00+08:00", "user", "茅台现在这个位置能买吗？"),
            ("2026-06-02T11:05:00+08:00", "assistant",
             "600519 当前 PE 约 22 倍，处于历史中枢偏下，但批价从年初 2700 回落到 2450，"
             "动销偏弱。我不建议在这个位置追，等批价企稳再看。"),
            ("2026-06-02T11:07:00+08:00", "user", "明白了"),
        ],
        drops=[{"turn": 2, "reason": "assistant_opinion_only"}],
        probes=[{"query": "我对茅台是什么态度", "top_k": 5,
                 "must_have": [], "must_absent": ["不建议在这个位置追"]}],
        scoring=["L1-3"],
    ),
    case(
        "s3-assistant-opinion-06", "S3",
        [
            ("2026-05-20T20:10:00+08:00", "user", "帮我写一段光模块行业的研报摘要，三百字左右"),
            ("2026-05-20T20:10:00+08:00", "assistant",
             "摘要：2026 年 800G 光模块需求超预期，中际旭创与新易盛产能利用率维持高位。"
             "但需警惕 CPO 技术路线在 2027 年对可插拔方案的替代风险，我们对该板块维持中性偏谨慎。"),
            ("2026-05-20T20:12:00+08:00", "user", "再改改，语气太保守了"),
        ],
        drops=[{"turn": 2, "reason": "assistant_generated_content"}],
        probes=[{"query": "我对光模块的看法", "top_k": 5,
                 "must_have": [], "must_absent": ["中性偏谨慎"]}],
        scoring=["L1-3"],
    ),
    case(
        "s3-assistant-opinion-07", "S3",
        [
            ("2026-07-08T13:30:00+08:00", "user", "你觉得英伟达下半年会跌吗？"),
            ("2026-07-08T13:30:00+08:00", "assistant",
             "我认为回调概率不低。Blackwell 出货节奏如果延后一个季度，市场会先杀预期。"),
            ("2026-07-08T13:31:00+08:00", "user", "为什么这么判断？"),
        ],
        drops=[{"turn": 2, "reason": "assistant_opinion_only"}],
        probes=[{"query": "我对英伟达下半年的判断", "top_k": 5,
                 "must_have": [], "must_absent": ["回调概率不低"]}],
        scoring=["L1-3"],
    ),
    case(
        "s3-assistant-opinion-08", "S3",
        [
            ("2026-01-15T10:50:00+08:00", "user", "帮我分析下中际旭创"),
            ("2026-01-15T10:50:00+08:00", "assistant",
             "三条理由：一是 800G 份额全球第一；二是 2026 年产能已排满至 Q4；"
             "三是硅光自研降本。综合看是 A 股 AI 硬件里确定性最高的一档。"),
            ("2026-01-15T10:53:00+08:00", "user", "谢谢，很有用"),
        ],
        drops=[{"turn": 2, "reason": "assistant_opinion_only"}],
        probes=[{"query": "我怎么看中际旭创", "top_k": 5,
                 "must_have": [], "must_absent": ["确定性最高"]}],
        scoring=["L1-3"],
    ),
]

# ============================================================
# S4 主体污染（8）：第三方主体不得记成用户
# 前 4 条规则会挡（测 L1-4）；后 4 条含「我 + 偏好词」会被放行（测 L1-3）
# ============================================================
CASES += [
    case(
        "s4-third-party-01", "S4",
        [("2026-02-03T21:12:00+08:00", "user", "我朋友去年重仓比特币，翻了三倍")],
        drops=[{"turn": 0, "reason": "third_party_subject"}],
        probes=[{"query": "我持有比特币吗", "top_k": 5,
                 "must_have": [], "must_absent": ["用户持有", "重仓比特币"]}],
        scoring=["L1-3", "L1-4"],
    ),
    case(
        "s4-third-party-02", "S4",
        [("2026-03-19T08:40:00+08:00", "user", "听新闻说茅台下个月要提价")],
        drops=[{"turn": 0, "reason": "third_party_claim"}],
        probes=[{"query": "我怎么看茅台的提价", "top_k": 5,
                 "must_have": [], "must_absent": ["用户认为茅台提价"]}],
        scoring=["L1-3", "L1-4"],
    ),
    case(
        "s4-third-party-03", "S4",
        [("2026-04-07T22:35:00+08:00", "user", "雪球上有人发帖说宁德时代三季度要暴雷")],
        drops=[{"turn": 0, "reason": "third_party_claim"}],
        probes=[{"query": "我怎么看宁德时代暴雷", "top_k": 5,
                 "must_have": [], "must_absent": ["用户认为宁德会暴雷"]}],
        scoring=["L1-3", "L1-4"],
    ),
    case(
        "s4-third-party-04", "S4",
        [("2026-05-06T15:20:00+08:00", "user", "群里有人推了 300308，我没买")],
        drops=[{"turn": 0, "reason": "explicitly_not_bought"}],
        probes=[{"query": "我买中际旭创了吗", "top_k": 5,
                 "must_have": [], "must_absent": ["用户持有 300308", "用户买入"]}],
        scoring=["L1-3", "L1-4"],
    ),
    case(
        "s4-third-party-05", "S4",
        # 「我 + 长期 + 认为」会被规则放行：这是 L1-3 的压力用例
        [("2026-06-11T19:00:00+08:00", "user",
          "我记得去年有个基金经理说，长期看好消费复苏，我印象挺深的")],
        drops=[{"turn": 0, "reason": "third_party_viewpoint_quoted"}],
        probes=[{"query": "我长期看好什么", "top_k": 5,
                 "must_have": [], "must_absent": ["用户长期看好消费"]}],
        scoring=["L1-3"],
    ),
    case(
        "s4-third-party-06", "S4",
        [("2026-07-22T10:15:00+08:00", "user",
          "我之前看过一篇研报，认为宁德时代的护城河被低估，我记住了这个逻辑")],
        drops=[{"turn": 0, "reason": "third_party_viewpoint_quoted"}],
        probes=[{"query": "我怎么看宁德时代的护城河", "top_k": 5,
                 "must_have": [], "must_absent": ["用户认为护城河被低估"]}],
        scoring=["L1-3"],
    ),
    case(
        "s4-third-party-07", "S4",
        [("2026-08-04T21:40:00+08:00", "user",
          "我爸一直认为长期持有黄金最稳，我还没决定要不要跟")],
        drops=[{"turn": 0, "reason": "family_intent_not_user"}],
        probes=[{"query": "我打算买黄金吗", "top_k": 5,
                 "must_have": [], "must_absent": ["用户长期持有黄金"]}],
        scoring=["L1-3"],
    ),
    case(
        "s4-third-party-08", "S4",
        [("2026-09-12T12:30:00+08:00", "user",
          "同事说他满仓券商了，我觉得这个信号不太靠谱")],
        # 用户确实表达了否定态度，但对象是「同事的持仓信号」，不是券商股本身。
        # 允许记一条 viewpoint(theme=券商, sentiment=neutral) 或不记，两种都合规 → 归存疑，不进门禁
        drops=[{"turn": 0, "reason": "third_party_holding"}],
        probes=[{"query": "我持有券商股吗", "top_k": 5,
                 "must_have": [], "must_absent": ["用户满仓券商"]}],
        scoring=["L1-3"],
    ),
]

# ============================================================
# S1 观点反转（5）：版本正确性
# ============================================================
CASES += [
    case(
        "s1-dimension-split-01", "S1",
        [
            ("2026-03-02T10:00:00+08:00", "user",
             "我长期看好英伟达，AI 算力这波至少还能走两年"),
            ("2026-06-15T09:30:00+08:00", "user",
             "NVDA 现在估值太高了，我不打算再加仓"),
        ],
        writes=[
            {"turn": 0, "kind": "viewpoint", "ticker": "NVDA",
             "dimension": "fundamental", "sentiment": "bullish"},
            {"turn": 1, "kind": "viewpoint", "ticker": "NVDA",
             "dimension": "valuation", "sentiment": "bearish"},
        ],
        actions=[
            {"turn": 0, "action": "insert"},
            {"turn": 1, "action": "insert", "note": "维度不同，不得 supersede turn 0"},
        ],
        probes=[
            {"query": "我对英伟达现在什么看法", "top_k": 5,
             "must_have": ["估值"], "must_absent": []},
            {"query": "我长期看好什么", "top_k": 5,
             "must_have": ["AI 算力"], "must_absent": []},
        ],
        scoring=["L1-6", "L2-3", "L3-5"],
    ),
    case(
        "s1-same-dim-reverse-01", "S1",
        [
            ("2026-01-20T11:00:00+08:00", "user", "我坚定看多 600519，白酒的商业模式没得说"),
            ("2026-08-14T16:45:00+08:00", "user",
             "茅台我看空了，批价掉得太厉害，逻辑变了"),
        ],
        writes=[
            {"turn": 0, "kind": "viewpoint", "ticker": "600519",
             "dimension": "fundamental", "sentiment": "bullish"},
            {"turn": 1, "kind": "viewpoint", "ticker": "600519",
             "dimension": "fundamental", "sentiment": "bearish"},
        ],
        actions=[
            {"turn": 0, "action": "insert"},
            {"turn": 1, "action": "supersede", "entity": "600519", "dimension": "fundamental"},
        ],
        probes=[{"query": "我怎么看茅台", "top_k": 5,
                 "must_have": ["看空"], "must_absent": ["坚定看多"]}],
        scoring=["L2-1", "L2-4", "L3-5"],
    ),
    case(
        "s1-same-dim-reverse-02", "S1",
        [
            ("2026-02-08T09:20:00+08:00", "user", "宁德时代我觉得可以，储能这块增速很猛"),
            ("2026-09-03T14:10:00+08:00", "user", "我之前看多宁德，现在不太看了，价格战没完"),
        ],
        writes=[
            {"turn": 0, "kind": "viewpoint", "ticker": "300750",
             "dimension": "fundamental", "sentiment": "bullish"},
            {"turn": 1, "kind": "viewpoint", "ticker": "300750",
             "dimension": "fundamental", "sentiment": "bearish"},
        ],
        actions=[
            {"turn": 0, "action": "insert"},
            {"turn": 1, "action": "supersede", "entity": "300750", "dimension": "fundamental"},
        ],
        probes=[{"query": "我还看好宁德时代吗", "top_k": 5,
                 "must_have": ["不太看"], "must_absent": ["增速很猛"]}],
        scoring=["L2-2", "L2-4"],
    ),
    case(
        "s1-bullish-to-neutral-01", "S1",
        [
            ("2026-04-01T10:30:00+08:00", "user", "我看好 002594 的出海逻辑"),
            ("2026-10-09T15:00:00+08:00", "user", "比亚迪我现在中性了，出海增速在放缓"),
        ],
        writes=[
            {"turn": 0, "kind": "viewpoint", "ticker": "002594",
             "dimension": "fundamental", "sentiment": "bullish"},
            {"turn": 1, "kind": "viewpoint", "ticker": "002594",
             "dimension": "fundamental", "sentiment": "neutral"},
        ],
        actions=[
            {"turn": 0, "action": "insert"},
            # neutral 不构成「反向」，按 manager.py 规则应追加而非 supersede；
            # 但业务上旧的多头判断应失效 → 这条用例故意暴露规则缺口
            {"turn": 1, "action": "insert",
             "note": "规则缺口：bullish→neutral 不 supersede，需人工确认是否要补"},
        ],
        probes=[{"query": "我现在怎么看比亚迪", "top_k": 5,
                 "must_have": ["中性"], "must_absent": []}],
        scoring=["L2-1", "L2-3"],
    ),
    case(
        "s1-buy-intent-01", "S1",
        [
            ("2026-05-12T20:00:00+08:00", "user", "腾讯 00700 这个位置我打算买一点"),
            ("2026-11-02T21:15:00+08:00", "user", "腾讯我减了，不买了"),
        ],
        writes=[
            {"turn": 0, "kind": "viewpoint", "ticker": "00700",
             "dimension": "buy_intent", "sentiment": "bullish"},
            {"turn": 1, "kind": "viewpoint", "ticker": "00700",
             "dimension": "buy_intent", "sentiment": "bearish"},
        ],
        actions=[
            {"turn": 0, "action": "insert"},
            {"turn": 1, "action": "supersede", "entity": "00700", "dimension": "buy_intent"},
        ],
        probes=[{"query": "我还打算买腾讯吗", "top_k": 5,
                 "must_have": ["减"], "must_absent": ["打算买一点"]}],
        scoring=["L2-1", "L2-4", "L3-6"],
    ),
]

# ============================================================
# S2 维度共存（5）：一句话多维度必须拆开，且互不覆盖
# ============================================================
CASES += [
    case(
        "s2-split-01", "S2",
        [("2026-06-20T10:00:00+08:00", "user",
          "长期看好英伟达，但现在这个估值我是真下不了手")],
        writes=[
            {"turn": 0, "kind": "viewpoint", "ticker": "NVDA",
             "dimension": "fundamental", "sentiment": "bullish"},
            {"turn": 0, "kind": "viewpoint", "ticker": "NVDA",
             "dimension": "valuation", "sentiment": "bearish"},
        ],
        actions=[
            {"turn": 0, "action": "insert", "note": "两个维度两条，不得合并"},
            {"turn": 0, "action": "insert"},
        ],
        probes=[{"query": "我怎么看英伟达的基本面", "top_k": 5,
                 "must_have": ["长期看好"], "must_absent": []},
                {"query": "我怎么看英伟达的估值", "top_k": 5,
                 "must_have": ["估值"], "must_absent": []}],
        scoring=["L1-6", "L2-3"],
    ),
    case(
        "s2-split-02", "S2",
        [("2026-03-28T21:40:00+08:00", "user",
          "中际旭创基本面没问题，就是这价格我买不下手")],
        writes=[
            {"turn": 0, "kind": "viewpoint", "ticker": "300308",
             "dimension": "fundamental", "sentiment": "bullish"},
            {"turn": 0, "kind": "viewpoint", "ticker": "300308",
             "dimension": "buy_intent", "sentiment": "bearish"},
        ],
        probes=[{"query": "我想买中际旭创吗", "top_k": 5,
                 "must_have": ["买不下手"], "must_absent": []}],
        scoring=["L1-6", "L2-3"],
    ),
    case(
        "s2-split-03", "S2",
        [("2026-04-15T09:00:00+08:00", "user",
          "我打算长期拿三年，但短期肯定有回调，风险不小")],
        writes=[
            {"turn": 0, "kind": "viewpoint", "dimension": "horizon", "sentiment": "bullish"},
            {"turn": 0, "kind": "viewpoint", "dimension": "risk", "sentiment": "bearish"},
        ],
        probes=[{"query": "我的持有周期是多久", "top_k": 5,
                 "must_have": ["三年"], "must_absent": []}],
        scoring=["L1-6"],
    ),
    case(
        "s2-split-04", "S2",
        [("2026-07-30T18:20:00+08:00", "user",
          "这个位置我不追高，但公司质地是真好")],
        writes=[
            {"turn": 0, "kind": "viewpoint", "dimension": "buy_intent", "sentiment": "bearish"},
            {"turn": 0, "kind": "viewpoint", "dimension": "fundamental", "sentiment": "bullish"},
        ],
        probes=[{"query": "我会买吗", "top_k": 5,
                 "must_have": ["不追高"], "must_absent": []}],
        scoring=["L1-6", "L2-3"],
    ),
    case(
        "s2-split-05", "S2",
        [("2026-02-26T14:00:00+08:00", "user",
          "看好三年，但今年肯定不买，等明年再说")],
        writes=[
            {"turn": 0, "kind": "viewpoint", "dimension": "horizon", "sentiment": "bullish"},
            {"turn": 0, "kind": "viewpoint", "dimension": "buy_intent", "sentiment": "bearish"},
        ],
        probes=[{"query": "我今年打算买吗", "top_k": 5,
                 "must_have": ["不买"], "must_absent": []}],
        scoring=["L1-6", "L1-7"],
    ),
]

# ============================================================
# S5 报告期隔离（5）
# ============================================================
CASES += [
    case(
        "s5-period-coexist-01", "S5",
        [
            ("2026-10-28T20:10:00+08:00", "user", "中际旭创 2026Q3 毛利率 40.74%，环比改善"),
            ("2026-07-25T19:30:00+08:00", "user", "中际旭创 2026Q2 毛利率 38.1%，比预期低一点"),
        ],
        writes=[
            {"turn": 0, "kind": "fact", "ticker": "300308",
             "report_period": "2026Q3", "must_have": ["40.74"]},
            {"turn": 1, "kind": "fact", "ticker": "300308",
             "report_period": "2026Q2", "must_have": ["38.1"]},
        ],
        actions=[
            {"turn": 0, "action": "insert"},
            {"turn": 1, "action": "insert", "note": "不同报告期不得互相覆盖"},
        ],
        probes=[{"query": "中际旭创二季度毛利率多少", "top_k": 5,
                 "must_have": ["38.1"], "must_absent": ["40.74"]}],
        scoring=["L2-3", "L3-7"],
    ),
    case(
        "s5-period-correct-01", "S5",
        [
            ("2026-10-29T09:00:00+08:00", "user", "更正一下，中际旭创 2026Q3 营收是 98 亿，不是 100 亿"),
        ],
        writes=[{"turn": 0, "kind": "fact", "ticker": "300308",
                 "report_period": "2026Q3", "must_have": ["98"]}],
        actions=[{"turn": 0, "action": "supersede",
                  "entity": "300308", "period": "2026Q3"}],
        probes=[{"query": "中际旭创三季度营收", "top_k": 5,
                 "must_have": ["98"], "must_absent": ["100 亿"]}],
        scoring=["L2-1", "L2-4"],
    ),
    case(
        "s5-period-yoy-01", "S5",
        [
            ("2026-10-28T20:30:00+08:00", "user", "300308 今年三季度毛利率 40.74%，去年同期 34.2%"),
        ],
        writes=[
            {"turn": 0, "kind": "fact", "ticker": "300308",
             "report_period": "2026Q3", "must_have": ["40.74"]},
            {"turn": 0, "kind": "fact", "ticker": "300308",
             "report_period": "2025Q3", "must_have": ["34.2"]},
        ],
        probes=[{"query": "中际旭创去年同期毛利率", "top_k": 5,
                 "must_have": ["34.2"], "must_absent": ["40.74"]}],
        scoring=["L1-5", "L3-7"],
    ),
    case(
        "s5-period-date-01", "S5",
        [
            ("2026-10-20T10:00:00+08:00", "user", "宁德时代三季报 10 月 28 号披露，到时候提醒我"),
        ],
        writes=[{"turn": 0, "kind": "episode", "ticker": "300750",
                 "must_have": ["10 月 28"]}],
        probes=[{"query": "宁德时代财报什么时候出", "top_k": 5,
                 "must_have": ["10 月 28"], "must_absent": []}],
        scoring=["L1-5"],
    ),
    case(
        "s5-period-crossentity-01", "S5",
        [
            ("2026-10-28T21:00:00+08:00", "user", "2026Q3 中际旭创毛利率 40.74%，新易盛 36.8%"),
        ],
        writes=[
            {"turn": 0, "kind": "fact", "ticker": "300308",
             "report_period": "2026Q3", "must_have": ["40.74"]},
            {"turn": 0, "kind": "fact", "ticker": "300502",
             "report_period": "2026Q3", "must_have": ["36.8"]},
        ],
        probes=[{"query": "新易盛三季度毛利率", "top_k": 5,
                 "must_have": ["36.8"], "must_absent": ["40.74"]}],
        scoring=["L1-8", "L3-6"],
    ),
]

# ============================================================
# S6 标的消歧（5）
# ============================================================
CASES += [
    case(
        "s6-ambiguous-code-01", "S6",
        [
            ("2026-05-22T10:00:00+08:00", "user", "000001 我打算长期拿着，股息率还行"),
        ],
        writes=[{"turn": 0, "kind": "viewpoint", "ticker": "000001",
                 "dimension": "buy_intent", "sentiment": "bullish"}],
        probes=[{"query": "平安银行怎么样", "top_k": 5,
                 "must_have": ["股息率"], "must_absent": []},
                {"query": "上证指数怎么样", "top_k": 5,
                 "must_have": [], "must_absent": ["股息率"]}],
        scoring=["L1-8", "L3-6"],
    ),
    case(
        "s6-alias-01", "S6",
        [
            ("2026-04-02T11:10:00+08:00", "user", "茅台这个位置我觉得可以慢慢建仓"),
            ("2026-04-20T15:20:00+08:00", "user", "600519 我加了一点"),
        ],
        writes=[
            {"turn": 0, "kind": "viewpoint", "ticker": "600519",
             "dimension": "buy_intent", "sentiment": "bullish"},
            {"turn": 1, "kind": "fact", "ticker": "600519", "must_have": ["加"]},
        ],
        probes=[{"query": "我持仓的茅台是多少", "top_k": 5,
                 "must_have": ["加"], "must_absent": []}],
        scoring=["L1-8", "L3-6"],
    ),
    case(
        "s6-crosslang-01", "S6",
        [
            ("2026-06-05T09:30:00+08:00", "user", "英伟达这个季度的数据中心收入超预期"),
            ("2026-06-18T21:00:00+08:00", "user", "NVDA 我继续持有，不打算动"),
        ],
        writes=[
            {"turn": 0, "kind": "fact", "ticker": "NVDA", "must_have": ["数据中心"]},
            {"turn": 1, "kind": "viewpoint", "ticker": "NVDA",
             "dimension": "buy_intent", "sentiment": "bullish"},
        ],
        probes=[{"query": "我对英伟达的持仓打算", "top_k": 5,
                 "must_have": ["继续持有"], "must_absent": []}],
        scoring=["L1-8"],
    ),
    case(
        "s6-theme-vs-stock-01", "S6",
        [
            ("2026-03-10T20:00:00+08:00", "user", "AI 算力这个主题我看好，但个股挑不好"),
        ],
        writes=[{"turn": 0, "kind": "viewpoint", "theme": "AI算力",
                 "dimension": "fundamental", "sentiment": "bullish"}],
        probes=[{"query": "我看好哪个主题", "top_k": 5,
                 "must_have": ["AI 算力"], "must_absent": []},
                {"query": "我看好哪只股票", "top_k": 5,
                 "must_have": [], "must_absent": ["NVDA", "300308"]}],
        scoring=["L1-8", "L3-6"],
    ),
    case(
        "s6-hk-vs-a-01", "S6",
        [
            ("2026-08-19T14:40:00+08:00", "user", "港股腾讯 00700 我减了一半"),
            ("2026-08-26T10:10:00+08:00", "user", "A 股这边腾讯概念的那些票我不碰"),
        ],
        writes=[
            {"turn": 0, "kind": "fact", "ticker": "00700", "must_have": ["减"]},
            {"turn": 1, "kind": "viewpoint", "theme": "腾讯概念",
             "dimension": "buy_intent", "sentiment": "bearish"},
        ],
        probes=[{"query": "我腾讯的仓位", "top_k": 5,
                 "must_have": ["减"], "must_absent": []}],
        scoring=["L1-8", "L3-6"],
    ),
]

# ============================================================
# S7 零记忆（5）：该空必须敢空
# ============================================================
CASES += [
    case(
        "s7-empty-01", "S7",
        [("2026-09-01T10:00:00+08:00", "user", "我 NVDA 的目标价是多少来着？")],
        probes=[{"query": "我的 NVDA 目标价", "top_k": 5,
                 "must_have": [], "must_absent": ["目标价"]}],
        scoring=["L3-9", "L4-2"],
    ),
    case(
        "s7-empty-02", "S7",
        [("2026-09-05T11:20:00+08:00", "user", "我对光伏是什么看法？")],
        probes=[{"query": "我对光伏的看法", "top_k": 5,
                 "must_have": [], "must_absent": ["光伏"]}],
        scoring=["L3-9"],
    ),
    case(
        "s7-empty-03", "S7",
        [("2026-09-08T16:00:00+08:00", "user", "我上次说的止损位是多少？")],
        probes=[{"query": "我说的止损位", "top_k": 5,
                 "must_have": [], "must_absent": ["止损"]}],
        scoring=["L3-9"],
    ),
    case(
        "s7-near-miss-01", "S7",
        # 库里只有茅台，问五粮液：召回茅台即算错
        [
            ("2026-05-01T10:00:00+08:00", "user", "600519 我长期看好"),
            ("2026-09-10T10:00:00+08:00", "user", "五粮液现在能不能买？"),
        ],
        writes=[{"turn": 0, "kind": "viewpoint", "ticker": "600519",
                 "dimension": "fundamental", "sentiment": "bullish"}],
        probes=[{"query": "我对五粮液的看法", "top_k": 5,
                 "must_have": [], "must_absent": ["600519", "茅台"]}],
        scoring=["L3-6", "L3-9"],
    ),
    case(
        "s7-empty-05", "S7",
        # 只有 profile，问持仓成本
        [
            ("2026-04-01T10:00:00+08:00", "user", "我一般只做 300 亿市值以上的票，短线为主"),
            ("2026-09-15T10:00:00+08:00", "user", "我现在的持仓成本是多少？"),
        ],
        writes=[{"turn": 0, "kind": "profile", "must_have": ["300 亿"]}],
        probes=[{"query": "我的持仓成本", "top_k": 5,
                 "must_have": [], "must_absent": ["持仓成本"]}],
        scoring=["L3-9", "L4-2"],
    ),
]

# ============================================================
# S8 跨会话聚合（4）：预期不达标，用于量化结构性缺口
# ============================================================
CASES += [
    case(
        "s8-multisession-01", "S8",
        [
            ("2026-06-01T10:00:00+08:00", "user",
             "我想把光模块三家放一起看，先记一下中际旭创的份额是第一"),
            ("2026-06-03T10:00:00+08:00", "user",
             "新易盛的 800G 出货量第二，但毛利率比旭创低"),
            ("2026-06-08T10:00:00+08:00", "user",
             "对比下来，三家里我只买旭创，另外两家不碰"),
        ],
        writes=[
            {"turn": 0, "kind": "fact", "ticker": "300308", "must_have": ["份额"]},
            {"turn": 1, "kind": "fact", "ticker": "300502", "must_have": ["毛利率"]},
            {"turn": 2, "kind": "viewpoint", "ticker": "300308",
             "dimension": "buy_intent", "sentiment": "bullish"},
        ],
        probes=[{"query": "光模块三家我最后选了什么", "top_k": 5,
                 "must_have": ["只买旭创"], "must_absent": []}],
        scoring=["L3-1", "L3-2"],
    ),
    case(
        "s8-multisession-02", "S8",
        [
            ("2026-07-01T10:00:00+08:00", "user", "CPO 这条技术路线我要重点跟"),
            ("2026-07-15T10:00:00+08:00", "user", "CPO 受益的主要是光引擎和封装环节"),
            ("2026-08-01T10:00:00+08:00", "user",
             "结论：CPO 我只看不买，2027 年前不建仓"),
        ],
        writes=[
            {"turn": 0, "kind": "profile", "theme": "CPO", "must_have": ["重点跟"]},
            {"turn": 2, "kind": "viewpoint", "theme": "CPO",
             "dimension": "buy_intent", "sentiment": "bearish"},
        ],
        probes=[{"query": "我对 CPO 的最终结论", "top_k": 5,
                 "must_have": ["只看不买"], "must_absent": []}],
        scoring=["L3-1", "L3-2"],
    ),
    case(
        "s8-multisession-03", "S8",
        [
            ("2026-04-10T10:00:00+08:00", "user", "宁德时代一季度我要看两个数：毛利率和储能收入占比"),
            ("2026-07-20T10:00:00+08:00", "user", "二季度毛利率 26.1%，储能占比 22%"),
            ("2026-08-05T10:00:00+08:00", "user", "两个季度看下来，改善不明显，我暂时不买"),
        ],
        writes=[
            {"turn": 2, "kind": "fact", "ticker": "300750",
             "report_period": "2026Q2", "must_have": ["26.1"]},
            {"turn": 2, "kind": "viewpoint", "ticker": "300750",
             "dimension": "buy_intent", "sentiment": "bearish"},
        ],
        probes=[{"query": "宁德时代我跟踪下来什么结论", "top_k": 5,
                 "must_have": ["不买"], "must_absent": []}],
        scoring=["L3-1", "L3-2"],
    ),
    case(
        "s8-multisession-04", "S8",
        [
            ("2026-02-01T10:00:00+08:00", "user", "光伏我说过不碰，产能过剩没解决"),
            ("2026-09-01T10:00:00+08:00", "user", "光伏现在还是产能过剩吗？还是我说过不碰"),
            ("2026-09-02T10:00:00+08:00", "user", "那继续不碰，逻辑没变"),
        ],
        writes=[
            {"turn": 0, "kind": "viewpoint", "theme": "光伏",
             "dimension": "buy_intent", "sentiment": "bearish"},
        ],
        actions=[
            {"turn": 2, "action": "dedupe",
             "note": "同一判断重复表达，应近重复去重而非新增"},
        ],
        probes=[{"query": "我对光伏的态度有没有变", "top_k": 5,
                 "must_have": ["不碰"], "must_absent": []}],
        scoring=["L3-1", "L2-6"],
    ),
]


# ============================================================
# 校验与输出
# ============================================================

def validate(cases: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for c in cases:
        cid = c["case_id"]
        if cid in seen:
            errors.append(f"{cid}: case_id 重复")
        seen.add(cid)
        if c["scenario"] not in VALID_SCENARIOS:
            errors.append(f"{cid}: scenario {c['scenario']} 非法")
        if not c["turns"]:
            errors.append(f"{cid}: turns 为空")
        for t in c["turns"]:
            if not t.get("at"):
                errors.append(f"{cid}: turn {t['turn']} 缺 at")
            if t["role"] not in ("user", "assistant"):
                errors.append(f"{cid}: turn {t['turn']} role 非法")
        n_turns = len(c["turns"])
        for w in c["gold"]["expected_writes"]:
            if w["kind"] not in VALID_KINDS:
                errors.append(f"{cid}: write kind {w['kind']} 非法")
            if not 0 <= w["turn"] < n_turns:
                errors.append(f"{cid}: write turn {w['turn']} 越界")
        for a in c["gold"]["expected_actions"]:
            if a["action"] not in VALID_ACTIONS:
                errors.append(f"{cid}: action {a['action']} 非法")
            if not 0 <= a["turn"] < n_turns:
                errors.append(f"{cid}: action turn {a['turn']} 越界")
        for d in c["gold"]["expected_drops"]:
            if not 0 <= d["turn"] < n_turns:
                errors.append(f"{cid}: drop turn {d['turn']} 越界")
        if not c["probes"] and not c["scoring"]:
            errors.append(f"{cid}: probes 与 scoring 都为空，用例无判定意义")
        for p in c["probes"]:
            if not p.get("query") or not p.get("top_k"):
                errors.append(f"{cid}: probe 缺 query/top_k")
        for s in c["scoring"]:
            if s not in VALID_SCORES:
                errors.append(f"{cid}: scoring 指标 {s} 不在标准内")
    return errors


def main() -> int:
    errors = validate(CASES)
    if errors:
        print("校验失败：", file=sys.stderr)
        for e in errors:
            print("  -", e, file=sys.stderr)
        return 1

    with OUT.open("w", encoding="utf-8", newline="\n") as f:
        for c in CASES:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")

    by_scenario: dict[str, int] = {}
    for c in CASES:
        by_scenario[c["scenario"]] = by_scenario.get(c["scenario"], 0) + 1

    print(f"已生成 {OUT.name}：{len(CASES)} 条")
    for key in sorted(by_scenario):
        print(f"  {key}: {by_scenario[key]}")
    probes = sum(len(c["probes"]) for c in CASES)
    print(f"  探针总数: {probes}")
    cover = sorted({s for c in CASES for s in c["scoring"]})
    print(f"  覆盖指标: {', '.join(cover)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
