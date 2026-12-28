"""流程 1 的计算：保本线和起点数字、链接归并建议、效果活动建议。算法在 mcp-server 的 amazon 模块，这里只拼入参、换成本岗位的叫法。

数据由调用方给：销售、费用和客户确认过的成本（facts.yaml 的 unit_costs）、商品和广告活动的读数。钱是数 + 币种。
"""

from __future__ import annotations

import glue

# 客户确认的成本键 → 模块的成本键。四个必有；运费、退货损失没确认就不传（按 0）。比例项是百分数（15 = 15%）。
REQUIRED = {"cogs_per_unit_usd": "cogsPerUnit", "fba_fee_per_unit_usd": "fbaFeePerUnit", "other_direct_cost_per_unit_usd": "otherDirectCostPerUnit"}
PERCENT = {"referral_fee_pct": "referralFeePercent", "return_loss_pct": "returnLossPercent"}


def unit_costs(costs: dict | None, currency: str) -> dict | None:
    """成本不齐（四个必有的缺一个）时是 None：模块那边就退回假设的保本线，结果标为假设。"""
    if not costs or any(costs.get(k) is None for k in (*REQUIRED, "referral_fee_pct")):
        return None
    out = {name: glue.cash(costs[key], currency) for key, name in REQUIRED.items()}
    out["referralFeePercent"] = costs["referral_fee_pct"]
    if costs.get("inbound_freight_per_unit_usd") is not None:
        out["inboundFreightPerUnit"] = glue.cash(costs["inbound_freight_per_unit_usd"], currency)
    if costs.get("return_loss_pct") is not None:
        out["returnLossPercent"] = costs["return_loss_pct"]
    return out


def break_even(costs: dict | None, revenue: float, units: float, ad_spend: float, currency: str, *, default_price: float | None = None,
               links: list[dict] | None = None) -> dict:
    """账户和每个链接的保本线、起点数字（amazon_summarize_break_even）。links：[{listing_id, revenue, units}]；
    结果里的 accountBreakEven、listingBreakEvens 直接是每日工具的入参。"""
    return glue.core("amazon_summarize_break_even", glue.drop({
        "costs": unit_costs(costs, currency), "revenue": glue.cash(revenue, currency), "unitsSold": units, "adSpend": glue.cash(ad_spend, currency),
        "defaultAveragePrice": None if default_price is None else glue.cash(default_price, currency),
        "links": [{"listingId": x["listing_id"], "revenue": glue.cash(x["revenue"], currency), "unitsSold": x["units"]} for x in links or []] or None,
    }))


def blended(general: dict | None, own: dict[str, dict], sold: dict[str, list[float]]) -> dict | None:
    """整个账户的平均成本：每个链接用自己的成本，没有的用通用的，按卖出件数加权（比例项按销售额）。有一个不齐就退回通用的。"""
    each = [({**(general or {}), **own.get(x, {})}, revenue, units) for x, (revenue, units) in sold.items()]
    need = (*REQUIRED, "referral_fee_pct")
    units, revenue = sum(u for _, _, u in each), sum(r for _, r, _ in each)
    if not own or not units or not revenue or any(c.get(k) is None for c, _, _ in each for k in need):
        return general
    out = {k: sum((c.get(k) or 0) * u for c, _, u in each) / units for k in (*REQUIRED, "inbound_freight_per_unit_usd")}
    return {k: round(v, 4) for k, v in {**out, **{k: sum((c.get(k) or 0) * r for c, r, _ in each) / revenue for k in PERCENT}}.items()}


def lines(general: dict | None, own: dict[str, dict], account, days: list[str]) -> dict:
    """这些天的保本线和起点数字：有自己成本的链接按自己的算，其他的按通用的。account 是 account.Account。"""
    sold = dict(sorted(account.sold(days).items()))
    links = [{"listing_id": x, "revenue": r, "units": u} for x, (r, u) in sold.items()]
    got = break_even(blended(general, own, sold), sum(r for r, _ in sold.values()), sum(u for _, u in sold.values()), account.spent(days),
                     account.cur, default_price=account.price(), links=links)
    for costs, some in ((general, [x for x in links if x["listing_id"] not in own]), *(({**(general or {}), **own[x["listing_id"]]}, [x]) for x in links if x["listing_id"] in own)):
        if own and some:
            one = break_even(costs, 0, 0, 0, account.cur, default_price=account.price(), links=some)
            for name in ("links", "listingBreakEvens"):
                mine = {x["listingId"]: x for x in one[name]}
                got[name] = [mine.get(x["listingId"], x) for x in got[name]]
    return got


def merge_suggestions(products: list[dict], parent_asins: list[str] | None = None, skip_asins: list[str] | None = None) -> dict:
    """链接归并建议（amazon_group_listings）：products 是 [{asin, listingId, brand, sku, unitsSold}]，只出建议，客户确认。"""
    return glue.core("amazon_group_listings", glue.drop({"products": products, "parentAsins": parent_asins, "skipAsins": skip_asins}))


def performance_campaign(campaigns: list[dict], *, has_ad_data: bool | None = None, undetermined: bool | None = None) -> dict:
    """链接还没有效果活动时建议哪个（amazon_pick_performance_campaign）：campaigns 是 [{campaignId, certainTargets, certainOrders, spend}]。"""
    return glue.core("amazon_pick_performance_campaign", glue.drop({"campaigns": campaigns, "hasAdData": has_ad_data, "undetermined": undetermined}))
