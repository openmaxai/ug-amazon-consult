"""流程 5 的计算：挑对标竞品、新词和新定投过闸、上新词包、本次主词、新投放和出价。算法在 mcp-server 的 amazon 模块，这里拼入参。

竞品、搜索量、首页商品由能力 amazon-market 给（调用方拼成下面的入参）。
"""

from __future__ import annotations

import glue


def benchmarks(competitors: list[dict]) -> dict:
    """D3、D4：按相关性分档（客户给的分优先于 Agent 的），挑出最值得花钱反查的对标竞品（amazon_select_benchmarks）。
    competitors：[{asin, agentScore, clientScore, monthlyUnits}]。"""
    return glue.core("amazon_select_benchmarks", {"competitors": competitors})


def gate(benchmark_asins: list[str], candidates: list[dict], own_brands: list[str] | None = None) -> dict:
    """D5：候选的词和商品能不能开成新投放（amazon_judge_new_targets）：搜索量、自家品牌、首页有没有对标竞品、认牌品牌。
    不行的带原因，不是错误。"""
    return glue.core("amazon_judge_new_targets", glue.drop({"benchmarkAsins": benchmark_asins, "ownBrands": own_brands, "candidates": candidates}))


def launch_terms(competitors: list[dict]) -> dict:
    """D6：上新要开的词包（amazon_select_launch_terms）：几家对标竞品都出单、搜索量够的词。竞品品牌词、自家品牌词由调用方先拿掉。"""
    return glue.core("amazon_select_launch_terms", {"competitors": competitors})


def focus_keyword(candidates: list[dict]) -> dict:
    """D6：这次测哪个主词（amazon_pick_focus_keyword），和到出结论还差多少点击、多少钱。"""
    return glue.core("amazon_pick_focus_keyword", {"candidates": candidates})


def new_targets(links: list[dict], own_asins: list[str] | None = None, existing_targets: list[dict] | None = None) -> dict:
    """D6：探索组里要开的新关键词和商品定投，各带出价（amazon_plan_new_targets）。"""
    return glue.core("amazon_plan_new_targets", glue.drop({"links": links, "ownAsins": own_asins, "existingTargets": existing_targets}))
