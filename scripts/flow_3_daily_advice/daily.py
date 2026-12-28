"""流程 3 的计算：数据新不新、分档、竞价、否词、加词搬家、广告位、合成一张清单、改动效果。算法都在 mcp-server 的 amazon 模块，
这里一步一个入口：拼入参、调一次、把结果交给下一步。

入参的形状就是模块的（行、保本线、改动都是 camelCase、钱是数 + 币种）：行由调用方从广告报表和账户结构拼好，保本线用 flow_1 的
`start.break_even` 的 accountBreakEven / listingBreakEvens。改动是各步交出来的 `changes`（共用一个形状，预算也是它）。
"""

from __future__ import annotations

import glue


def freshness(as_of_date: str, last_days: dict[str, str | None]) -> dict:
    """B1：数据够不够新（amazon_check_data_freshness）。last_days：来源（ads / sales）→ 它覆盖到的最后一天，没读到过是 None。
    fresh 为假就不出新建议（B2）。"""
    sources = [glue.drop({"source": s, "lastDate": last}) for s, last in last_days.items()]
    return glue.core("amazon_check_data_freshness", {"asOfDate": as_of_date, "sources": sources})


def _rows(rows, account, links):
    return {"rows": rows, "accountBreakEven": account, **({"listingBreakEvens": links} if links else {})}


def tiers(rows: list[dict], account: dict, links: list[dict] | None = None) -> dict:
    """B4：投放、搜索词和活动按链接保本线分档，附点击够不够下结论的统计依据（amazon_classify_search_terms）。"""
    return glue.core("amazon_classify_search_terms", _rows(rows, account, links))


def bids(rows: list[dict], account: dict, as_of_time: str, links: list[dict] | None = None, *, stages: dict[str, str] | None = None,
         exploring: list[dict] | None = None, changed: list[dict] | None = None, own_targets: list[dict] | None = None) -> dict:
    """B5：竞价建议（amazon_plan_bid_changes）：亏本降价、亏本宽泛词收窄、衰退链接收探索、停掉投自家商品、刚改过的先等。
    stages：{链接: 阶段}；exploring：[{campaignId, reasons}]；changed：[{targetId, lastChangeTime, rowsSinceChange}]；
    own_targets：投在自家商品上的定投。"""
    return glue.core("amazon_plan_bid_changes", glue.drop({
        **_rows(rows, account, links), "asOfTime": as_of_time, "listingStages": glue.listing_stages(stages), "exploringCampaigns": exploring,
        "changedTargets": changed, "ownTargets": own_targets}))


def negatives(rows: list[dict], account: dict, links: list[dict] | None = None, *, existing: list[dict] | None = None,
              main_keywords: list[dict] | None = None, group_words: list[dict] | None = None, sibling_terms: list[dict] | None = None,
              sibling_phrases: list[dict] | None = None) -> dict:
    """B6：否定词建议和要人定的冲突（amazon_plan_negatives）：没出单的搜索词、整组跑题的词根、兄弟链接已否掉的词。"""
    return glue.core("amazon_plan_negatives", glue.drop({
        **_rows(rows, account, links), "existingNegatives": existing, "mainKeywords": main_keywords, "adGroupKeywordWords": group_words,
        "siblingTermNegatives": sibling_terms, "siblingPhraseNegatives": sibling_phrases}))


def proven(currency: str, start_date: str, end_date: str, days_with_data: list[str], targets: list[dict]) -> dict:
    """B7：每个精准投放证明了没有、失灵了没有（amazon_judge_proven_targets）。缺天的是 undetermined。"""
    return glue.core("amazon_judge_proven_targets", {
        "currency": currency, "startDate": start_date, "endDate": end_date, "daysWithData": days_with_data, "targets": targets})


def moves(rows: list[dict] | None = None, account: dict | None = None, links: list[dict] | None = None, *, existing_exact: list[dict] | None = None,
          listing_exact: list[dict] | None = None, existing_negatives: list[dict] | None = None, moving: list[dict] | None = None) -> dict:
    """B7：赚钱的搜索词开成精准词，和已判过的投放搬家（amazon_plan_target_moves）：证明了的复制进效果活动、复制好了再停原来的，失灵的回探索。"""
    return glue.core("amazon_plan_target_moves", glue.drop({
        "rows": rows, "accountBreakEven": account, "listingBreakEvens": links or None, "existingExactKeywords": existing_exact,
        "listingExactKeywords": listing_exact, "existingNegatives": existing_negatives, "movingTargets": moving}))


def placements(account: dict, rows: list[dict] | None = None, links: list[dict] | None = None, *, stages: dict[str, str] | None = None,
               placement_days: list[dict] | None = None, placement_campaigns: list[dict] | None = None, own_asins: list[str] | None = None,
               targeted_products: list[dict] | None = None, negated_products: list[dict] | None = None, proven_pages: list[dict] | None = None) -> dict:
    """B8：广告位加价和要避开的商品页（amazon_plan_placement_changes）。只给客户在后台改的建议。"""
    return glue.core("amazon_plan_placement_changes", glue.drop({
        "rows": rows, "accountBreakEven": account, "listingBreakEvens": links or None, "listingStages": glue.listing_stages(stages),
        "placementDays": placement_days, "placementCampaigns": placement_campaigns, "ownAsins": own_asins, "targetedProducts": targeted_products,
        "negatedProducts": negated_products, "provenPages": proven_pages}))


def merge(changes: list[dict], hands_off: list[str] | None = None, unbuyable: list[str] | None = None) -> dict:
    """B9：各步的建议合成一张清单（amazon_plan_change_card）：不要动的活动的不列、买不了的链接不开新投放、同一链接同一个词只开一个
    精准投放；留下的在 items 和 advice 里，拿掉的带原因在 skipped 里。"""
    return glue.core("amazon_plan_change_card", glue.drop({"changes": changes, "handsOffCampaignIds": hands_off, "unbuyableListingIds": unbuyable}))


def effect(currency: str, first_change_time: str, last_change_time: str, break_even_acos: float, readings: list[dict], *,
           overlapped: bool | None = None) -> dict:
    """B13：改动之后变好还是变差（amazon_judge_change_effect）。结果里的 beforeWindow、afterWindow 告诉调用方该读哪几天。"""
    return glue.core("amazon_judge_change_effect", glue.drop({
        "currency": currency, "firstChangeTime": first_change_time, "lastChangeTime": last_change_time, "breakEvenAcos": break_even_acos,
        "overlapped": overlapped, "readings": readings}))
