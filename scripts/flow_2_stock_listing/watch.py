"""流程 2 的计算：可售天数和备货建议、缺货时收紧预算和货回来后放开、广告 / 链接 / 竞品的异常。算法在 mcp-server 的 amazon 模块；
这里拼入参，并把收紧和放开的结果换成共用形状的改动（kind 是 budget），和当天别的建议放进同一张清单。
"""

from __future__ import annotations

import glue


def _stage(link: dict) -> dict:
    """阶段名写成 pre-launch 或 pre_launch 都收。"""
    return {**link, "stage": link["stage"].replace("-", "_")} if link.get("stage") else link


def stock(window_days: int, links: list[dict]) -> dict:
    """E2、E3、E5：每个链接的可售天数（含在途）、是不是低于备货线、按阶段的备货建议（amazon_judge_stock）。
    links：[{listingId, variants: [{fulfillable, inbound, unitsSold}], buyable, leadTimeDays, safetyDays, stage, segmentShare, segmentDeclining}]。
    算不出的是 unknown 并带原因，不是错误。"""
    return glue.core("amazon_judge_stock", {"windowDays": window_days, "links": [_stage(x) for x in links]})


def throttle(links: list[dict], campaigns: list[dict], *, cuts_in_place: list[dict] | None = None, hands_off: list[str] | None = None,
             month_limit_reached: bool | None = None, swing_used: dict | None = None) -> dict:
    """E4：快断货的链接收紧日预算（越缺越深），货回来后只在预算还是收紧后的值时放回原值（amazon_plan_stock_budgets）。
    links 的 daysOfCover、lineDays、stage、buyable 来自 `stock`；cardChanges 是每条收紧、放开的改动。"""
    got = glue.core("amazon_plan_stock_budgets", glue.drop({
        "links": [_stage(x) for x in links], "campaigns": campaigns, "cutsInPlace": cuts_in_place, "handsOffCampaignIds": hands_off,
        "monthLimitReached": month_limit_reached, "swingUsed": swing_used}))
    why = {"cut": "STOCK_CUT", "restore": "STOCK_RESTORE"}
    return {**got, "cardChanges": [glue.budget_change(c["campaignId"], c["currentBudget"], c["proposedBudget"], why[c["direction"]],
                                                      listing_id=c["listingId"]) for c in got["changes"]]}


def ad_alerts(series: list[dict]) -> dict:
    """E6：账户或活动最近一个结算日花费暴涨、回报骤降（amazon_judge_ad_alerts）。"""
    return glue.core("amazon_judge_ad_alerts", {"series": series})


def listing_alerts(current: list[dict], previous: list[dict] | None = None) -> dict:
    """E6：链接异常（amazon_judge_listing_alerts）：没有在售 SKU 还在花钱、链接被拆、子商品类目跑偏、类目变了。"""
    return glue.core("amazon_judge_listing_alerts", glue.drop({"current": current, "previous": previous}))


def competitor_alerts(competitors: list[dict]) -> dict:
    """E6：竞品断货、丢了购物车、降价、销量排名大变（amazon_judge_competitor_alerts）。最近一天够不够新由调用方保证。"""
    return glue.core("amazon_judge_competitor_alerts", {"competitors": competitors})
