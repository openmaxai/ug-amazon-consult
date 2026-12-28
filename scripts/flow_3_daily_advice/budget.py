"""流程 3 和 4 的预算计算：本月花到哪、超上限时削预算、有余量时给花满的活动加预算、探索 / 效果两边挪预算、阶段门槛、周复盘。算法在 mcp-server 的
amazon 模块；这里拼入参，并把削、加、挪的结果换成共用形状的改动（kind 是 budget），好和每日的别的建议放进同一张清单、一样看采没采纳。

活动的形状是模块的：{campaignId, listingId, dailyBudget, tier, days: [{spend, budget}], adProfit}，tier 是 `daily.tiers` 给的。
"""

from __future__ import annotations

import glue


def pace(days: list[dict], monthly_cap: dict, as_of_date: str, *, extra_spend: dict | None = None, known_incomplete: bool | None = None) -> dict:
    """C2：本月花到哪、月底会不会超（amazon_judge_month_pace）。needsCut 为真才减（C4）。"""
    return glue.core("amazon_judge_month_pace", glue.drop({
        "days": days, "monthlyCap": monthly_cap, "asOfDate": as_of_date, "extraSpend": extra_spend, "knownIncomplete": known_incomplete}))


def cuts(month: dict, monthly_cap: dict, campaigns: list[dict], *, hands_off: list[str] | None = None, swing_used: dict | None = None) -> dict:
    """C4：会超上限时从最差的链接开始削日预算（amazon_plan_budget_cuts）。month 是 `pace` 的结果。cardChanges 是每条削的改动。"""
    got = glue.core("amazon_plan_budget_cuts", glue.drop({
        "projectedSpend": month["projectedSpend"], "monthlyCap": monthly_cap, "daysLeft": month["daysLeft"], "campaigns": campaigns,
        "handsOffCampaignIds": hands_off, "swingUsed": swing_used}))
    tiers = {c["campaignId"]: c["tier"] for c in campaigns}
    return {**got, "cardChanges": [glue.budget_change(c["campaignId"], c["currentBudget"], c["proposedBudget"], "CUT_TO_PACE",
                                                      listing_id=c["listingId"], tier=tiers.get(c["campaignId"])) for c in got["cuts"]]}


def raises(month: dict, monthly_cap: dict, campaigns: list[dict], *, stages: dict[str, str] | None = None, hands_off: list[str] | None = None,
           throttled: list[str] | None = None, swing_used: dict | None = None) -> dict:
    """C4：不超上限、本月花费读全时，给花满日预算又赚钱的活动加预算（amazon_plan_budget_raises）。cardChanges 是每条加的改动。"""
    got = glue.core("amazon_plan_budget_raises", glue.drop({
        "projectedSpend": month["projectedSpend"], "monthlyCap": monthly_cap, "daysLeft": month["daysLeft"], "lowerBound": month["lowerBound"],
        "campaigns": campaigns, "listingStages": glue.listing_stages(stages), "handsOffCampaignIds": hands_off, "throttledListingIds": throttled,
        "swingUsed": swing_used}))
    tiers = {c["campaignId"]: c["tier"] for c in campaigns}
    return {**got, "cardChanges": [glue.budget_change(r["campaignId"], r["currentBudget"], r["proposedBudget"], "RAISE_CAPPED_PROFITABLE",
                                                      listing_id=r["listingId"], tier=tiers.get(r["campaignId"])) for r in got["raises"]]}


def rebalance(listing: str, stage: str, discovery_share: float, average_daily_spend: dict, campaigns: list[dict], *, performance_campaign_id: str | None = None,
              confirmed_discovery_share: float | None = None, used_this_month: float | None = None, hands_off: list[str] | None = None,
              profitable: list[str] | None = None) -> dict:
    """C6：一个链接的探索花费占比偏离阶段目标时，在探索活动和效果活动之间挪日预算（amazon_split_link_budget）。
    confirmed_discovery_share：客户确认过自己的占比时用客户的。cardChanges 是每条挪的改动。"""
    got = glue.core("amazon_split_link_budget", glue.drop({
        "stage": stage.replace("-", "_"), "discoveryShare": discovery_share, "confirmedDiscoveryShare": confirmed_discovery_share,
        "averageDailySpend": average_daily_spend, "performanceCampaignId": performance_campaign_id, "campaigns": campaigns,
        "usedThisMonth": used_this_month, "handsOffCampaignIds": hands_off, "profitableCampaigns": profitable}))
    return {**got, "cardChanges": [glue.budget_change(m["campaignId"], m["currentBudget"], m["proposedBudget"], "REBALANCE_SPLIT",
                                                      listing_id=listing) for m in got["moves"]]}


def stage_gate(stage: str, *, entered_date: str | None = None, ratings: int | None = None, ad_orders: int | None = None,
               daily_gross: list[dict] | None = None) -> dict:
    """C7：这个阶段的毕业条件现在满没满，满了建议的下一个阶段（amazon_decide_stage，只往后走一步）。缺输入时 gate 是 unknown，不当 0。换不换由客户定。"""
    return glue.core("amazon_decide_stage", glue.drop({
        "stage": stage.replace("-", "_"), "enteredDate": entered_date, "ratings": ratings, "adOrders": ad_orders, "dailyGross": daily_gross}))


def review(weeks: list[dict]) -> dict:
    """C9：周复盘要不要叫人看（amazon_review_weeks）：weeks 是已结算的周，旧到新，{weekStartDate, spend, tacos, breakEvenTacos, gross}。"""
    return glue.core("amazon_review_weeks", {"weeks": weeks})
