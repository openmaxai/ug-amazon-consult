"""What the client and the operator read, in plain Chinese. Nothing is decided here; a step hands over what it worked out.

A piece of advice is one line: what, from what to what, why. The client does it in the platform's own console, so a line names the campaign
and the value, and comes from the advice itself and from nothing else.
"""

from __future__ import annotations

import re
from collections import Counter

REASONS = {
    "STOCK_CUT": "这个链接快断货了，建议先放慢花钱", "STOCK_RESTORE": "货够了，放回收紧之前的预算", "NOT_BUYABLE": "这个链接现在买不了",
    "CUT_TO_PACE": "照现在的花法月底会超过月上限", "RAISE_CAPPED_PROFITABLE": "每天都花满，而且是赚钱的",
    "REVERT_WORSE": "上次照这条改了以后变差了，建议改回去", "OWN_ASIN_TARGET": "投在自家商品上", "DECLINE_EXPLORATION": "链接在衰退期，不再试新词",
    "CLUSTER_SIBLING": "同类链接已经证明这个词不出单", "CERTAIN_TO_PERFORMANCE": "已经证明能卖，放进效果活动",
    "STOP_SOURCE_AFTER_MOVE": "已经搬进效果活动，原来的可以停", "LOST_TO_DISCOVERY": "在效果活动里不灵了，放回去再试",
    "NEW_FROM_COMPETITOR": "对标的竞品靠它出单，先小钱试", "NEW_COMPETITOR_PRODUCT": "它是对标的竞品，在它的页面上先小钱试",
    "REBALANCE_SPLIT": "按阶段重新分试新和放大的钱", "REOPEN_BY_HAND": "又能买了，之前因为买不了停掉的",
}
HELD = {"UNBUYABLE": "商品现在买不了", "ONE_EXACT_PER_TERM": "同一个词已经有另一条更好的",
        "BRAND_LOYAL": "是竞品的品牌词，搜的人多半只买那个牌子", "BRAND_SHARE_UNKNOWN": "是竞品的品牌词，搜它的人买不买别家说不准",
        "BRAND_IN_PERFORMANCE": "是竞品的品牌词，不放进效果活动"}
PLACES = {"top_of_search": "搜索结果顶部", "product_page": "商品页", "rest_of_search": "搜索结果其余位置"}
ALERTS = {
    "SPEND_SPIKE": "花费突然大涨", "ROAS_DROP": "广告回报突然大跌", "SPEND_ON_INACTIVE_LISTING": "已经不在售，广告还在花钱",
    "LISTING_SPLIT": "链接被拆开了", "CATEGORY_OUTLIER": "类目和同链接的其他商品不一样", "CATEGORY_CHANGED": "类目变了",
    "OUT_OF_STOCK": "断货了", "BUYBOX_LOST": "没有卖家占着购物车", "PRICE_DROP": "大幅降价", "RANK_JUMP": "销量排名大变",
}
RESTOCK = {"restock_to_safety": "补到安全线", "stock_up": "多备一些", "stop_and_clear": "先别补，把现有的清掉"}


def cash(money: dict) -> str:
    return f"{money['amount']:.2f} {money['currency']}"


def percent(x: float) -> str:
    return f"{x * 100:.0f}%"


class Names:
    """The names the client knows campaigns and targets by."""

    def __init__(self, ads: dict):
        self.campaigns = {c["campaign_id"]: c["name"] for c in ads["campaigns"]}
        self.targets = {t["target_id"]: t.get("text") or t.get("asin") or "自动投放" for t in ads["targets"]}

    def campaign(self, cid: str | None) -> str:
        return f"活动「{self.campaigns.get(cid, cid)}」"

    def target(self, tid: str | None) -> str:
        return f"投放「{self.targets.get(tid, tid)}」"


def why(change: dict) -> str:
    """The reason of a change: its code's words, and the numbers it stands on."""
    ev = change.get("evidence") or {}
    said = [REASONS[ev["reasonCode"]]] if ev.get("reasonCode") in REASONS else []
    most, third = ev.get("mostBid"), ev.get("suggestedBid")
    if most and not (third and float(third["amount"]) < float(most["amount"])):  # bid at the most that breaks even: not a small one
        said = [x.removesuffix("，先小钱试") for x in said]
    if "clicks" in ev:
        said.append(f"{ev['clicks']} 次点击、{ev.get('orders', 0)} 单" + (f"，花了 {cash(ev['spend'])}" if ev.get("spend") else ""))
    if ev.get("acos") is not None and ev.get("breakEvenAcos") is not None:
        said.append(f"广告占比 {percent(ev['acos'])}，保本线 {percent(ev['breakEvenAcos'])}")
    if most:
        said.append(f"第三方建议价 {cash(third)}，不亏最多能出 {cash(most)}，取低的" if third
                    else "出价是不亏最多能出的，没有第三方建议价可比")
    if ev.get("estimated"):
        said.append("出价用的是第三方的建议价，是估的：这个商品的广告还没有人点过，算不出它自己能承受多少")
    return "；".join(said)


def change(c: dict, names: Names) -> str:
    t, kind = c["target"], c["kind"]
    old, new = (c.get("current") or {}), (c.get("proposed") or {})
    camp = "新建的手动活动" if t.get("campaignId") == "new" else names.campaign(t.get("campaignId"))
    if kind == "budget":
        what = f"{camp}的日预算 {cash(old['money'])} → {cash(new['money'])}"
    elif kind in ("bid_adjust", "narrow") and old.get("money") and new.get("money"):
        what = f"{camp}里{names.target(t.get('targetId'))}的出价 {cash(old['money'])} → {cash(new['money'])}"
    elif kind == "pause":
        what = f"停掉{camp}里的{names.target(t['targetId'])}" if t.get("targetId") else f"停掉{camp}"
    elif kind in ("add_negative", "negative_phrase"):
        what = f"{camp}里不再投{'带有' if kind == 'negative_phrase' else ''}「{new.get('text')}」{'的搜索' if kind == 'negative_phrase' else ''}"
    elif kind in ("harvest_exact", "add_target"):
        bid = (c.get("evidence") or {}).get("bid") or new.get("money")
        what = f"{camp}里新开{'精准词' if kind == 'harvest_exact' else '商品投放'}「{new.get('text')}」" + (f"，出价 {cash(bid)}" if bid else "")
    elif kind == "placement_adjust":
        what = f"{camp}在{PLACES.get(t.get('placement'), t.get('placement'))}的加价 {old.get('percent', 0)}% → {new.get('percent', 0)}%"
    elif kind == "add_negative_target":
        what = f"{camp}避开商品页 {t.get('asin') or new.get('text')}"
    elif kind == "reopen":
        what = f"重新打开{camp}"
    else:
        what = f"{camp}：{new.get('text') or t.get('searchTerm') or kind}"
    reason = why(c)
    return f"{what}。{reason}" if reason else what


AGAIN = "（还没处理，仍在白花钱）"
MOST_ADVICE, MOST_MORE = 10, 40              # lines of the day's list, and of each message with the rest


def _how(market: str, day: str, doer: bool) -> str:
    """`market`: "" unless the client has several marketplaces; `doer`: whether the role that makes the changes is there."""
    of = f"{market + ' ' if market else ''}{day}"
    form, do = f"#不做 {of}", f"要我改就单发一条「#执行 {of} 编号」；你也可以自己在广告后台改" if doer else "要做的请你自己在广告后台改"
    return f"{do}，我看得到就会跟效果；哪条不想做，单发一条「{form} 编号」（例如「{form} 2 3」），以后不再提。"


def _numbered(rows: list[tuple[int, str]]) -> list[str]:
    return [f"{n}. {line}" for n, line in rows]


def advice(market: str, day: str, rows: list[tuple[int, str]], held: list[str], several: bool = False, doer: bool = False) -> list[str]:
    """The day's list, the most money first, and what does not fit in further messages."""
    first, more = rows[:MOST_ADVICE], rows[MOST_ADVICE:]
    out = [f"【{market} 广告建议 {day}】共 {len(rows)} 条，按钱多少排。{_how(market if several else "", day, doer)}", *_numbered(first)]
    out += [f"还有 {len(more)} 条花钱更少的，在下一条附里。"] if more else []
    out += ["这些本来想提，没有放进来：", *(f"· {x}" for x in held)] if held else []
    return ["\n".join(out), *("\n".join([f"【{market} 广告建议 {day} 附】", *_numbered(more[i:i + MOST_MORE])]) for i in range(0, len(more), MOST_MORE))]


def stale(market: str, sources: list[dict], kept: bool) -> str:
    names = {"ads": "广告数据", "sales": "订单数据"}
    said = [f"{names[s['source']]}{'只到 ' + s['lastDate'] if s.get('lastDate') else '没读到'}" for s in sources if s["source"] in names]
    said += ["广告数据没读全"] if any(s["source"] == "ads_parts" for s in sources) else []
    said += ["店铺商品没读到"] if any(s["source"] == "catalog" for s in sources) else []
    return f"【{market}】{'，'.join(said)}：今天不建议调出价和词，也不建议给任何活动加预算。" + ("因为缺货要收紧、买不了要停的，照样给你看。" if kept else "")


def no_key(market: str, code: str, command: str) -> str:
    """For the operator: the service that does the calculations takes no question from this install."""
    why = {"core_no_key": "这台主机还没有存计算服务的钥匙", "core_key_refused": "计算服务不认这台主机存的钥匙，可能是钥匙存错了，也可能是那边还没登记好"}[code]
    ask = {"core_no_key": "向给你装包的人要钥匙", "core_key_refused": "找给你装包的人核对，要换钥匙的话"}[code]
    return f"【{market}】{why}，流程停着等，客户收不到建议。{ask}，在本包的文件夹里跑 {command}。当天存好会自己接着跑；已经停下来请你裁定的，存好后回 retry。"


def stock_untold(market: str, listings: list[str]) -> str:
    return f"【{market}】这些链接的库存还能卖几天算不出：{'、'.join(listings)}。算得出之前，我不建议给它们的活动加预算，也不建议开新投放。"


def restock(market: str, links: list[dict]) -> str:
    def line(x):
        days = f"还能卖约 {x['daysOfCover']:.0f} 天" if x.get("daysOfCover") is not None else "还能卖几天算不出"
        return f"· {x['listingId']}：{RESTOCK[x['restockAdvice']]}。{days}（含在途）" + (f"，备货线 {x['lineDays']} 天" if x.get("lineDays") else "") + ("。要不要多备还说不出：竞品的月销量或市场走势还没有" if x.get("noMarket") else "")
    return "\n".join([f"【{market} 备货建议】", *map(line, links)])


def alerts(market: str, found: list[dict], names: Names | None) -> str:
    def who(a):
        if "scopeId" in a:
            listing = a["scopeId"].removeprefix("listing:")
            return "整个广告账户" if a["scopeId"] == "account" else f"链接 {listing} 的广告" if listing != a["scopeId"] else names.campaign(a["scopeId"]) if names else a["scopeId"]
        return f"{'竞品' if a.get('competitor') else '商品'} {a['subjectId']}"
    return "\n".join([f"【{market} 提醒】", *(f"· {who(a)}：{ALERTS.get(a['code'], a['code'])}" for a in found)])


# ---- opening a marketplace (process 1)

STAGES = {"pre_launch": "上新前", "launch": "上新", "profit": "盈利验证", "scale": "放量", "mature": "成熟", "decline": "衰退"}
COSTS = {"cogs_per_unit_usd": "采购", "other_direct_cost_per_unit_usd": "其他直接成本", "inbound_freight_per_unit_usd": "头程运费",
         "fba_fee_per_unit_usd": "配送费", "referral_fee_pct": "佣金", "return_loss_pct": "退货损失"}


def access(market: str) -> str:
    return (f"【{market} 接入】要开始，需要你在亚马逊给两处只读授权：广告账户和店铺后台。授权链接由帮你安装的人发给你。"
            "授权好了会自己继续；也可以回复 {code} 好了。")


def costs(c: dict, currency: str, amazon: dict | None = None) -> str:
    """One set of costs; a fee that is Amazon's own estimate says so."""
    def one(key):
        value = f"占售价 {c[key]:g}%" if key.endswith("_pct") else cash({"amount": c[key], "currency": currency})
        return f"{COSTS[key]} {value}" + ("（亚马逊的估算）" if (amazon or {}).get(key) == c[key] else "")
    return "，".join(one(k) for k in COSTS if k in c)


def ask_numbers(market: str, currency: str, need: set[str], amazon: dict | None, links: dict[str, str]) -> str:
    """The questions still open, in one message."""
    out = []
    if "unit_costs" in need:
        fees = f"配送费和佣金我用亚马逊自己的估算（平均{costs(amazon, currency)}），你有更准的就告诉我" if amazon else "亚马逊的配送费一件多少、佣金占售价百分之几"
        out += [f"每件的采购成本，和其他直接成本（包装、质检这些），按 {currency}；头程运费、退货损失有就一起说",
                fees, "哪些链接的成本和别的不一样，分别是多少。在投的链接：" + "、".join(f"{x}（{t[:20]}）" for x, t in links.items())]
    for key, text in (("monthly_cap", f"这个站点每个月广告最多花多少（{currency}）。定一次一直有效，要改随时说"), ("restock_lead_time", "从决定补货到能卖，要多少天"),
                      ("safety_stock", "除了这些天，还要多留够卖几天的货"), ("promo_days", "最近和接下来哪些天是大促；那几天的数不拿来判断好坏。没有就说没有")):
        out += [text] if key in need else []
    return "\n".join([f"【{market} 接入】数据读到了。下面这些只有你知道，用平常的话说就行：", *(f"{n}. {x}" for n, x in enumerate(out, 1)),
                      "回复 {code}，后面写上这些数。之后我会整理成一页给你核对，你同意了才算数。"])


def of_listing(x: dict, said: dict, general: dict, own: dict, amazon: dict, cur: str, names: Names, shown, idle: bool = False, gone: str | None = None) -> list[tuple[str, str]]:
    """What the page says of one listing, [(where, text)]: only the fields `shown(where)` lets through. `idle`: without what is not settled yet."""
    at = f"links.{x['listing']}."
    out = []
    if shown(f"{at}stage") and (said.get("stage") or not idle):
        out.append(("stage", f"阶段「{STAGES[said['stage'].replace('-', '_')]}」" if said.get("stage") else "阶段没有定"))
    if shown(f"{at}main_keywords") and (said.get("main_keywords") or not idle):
        out.append(("main_keywords", f"主关键词 {'、'.join(said.get('main_keywords') or []) or '没有定'}"))
    if shown(f"{at}performance_campaign") and (said.get("performance_campaign") or gone or not idle):
        was = f"（以前定的「{names.campaigns.get(gone, gone)}」现在不能再当这条链接的效果活动）" if gone else ""
        out.append(("performance_campaign", f"效果活动「{names.campaigns[said['performance_campaign']]}」" if said.get("performance_campaign") else f"还没有效果活动{was}"))
    if said.get("cluster") and shown(f"{at}cluster"):
        out.append(("cluster", f"和同样标着「{said['cluster']}」的链接算同类：一个否掉的词，另一个也会提议否掉"))
    out += [(k, f"备货：{t} {said[k]} 天") for k, t in (("restock_lead_time", "从补货到能卖"), ("safety_stock", "另外多留")) if k in said and shown(at + k)]
    if "break_even" in x and shown(f"{at}stage"):
        out.append(("", f"广告花到销售额的 {percent(x['break_even'])} 保本" + ("（这段时间没有成交，或成本、售价不全，按假设的算）" if x["assumed"] else "")))
    mine = own.get(x["listing"]) or {}
    out += [(f"unit_costs.{k}", f"每件{costs({k: v}, cur, amazon.get(x['listing']))}") for k, v in mine.items()
            if k in COSTS and v != general.get(k) and shown(f"{at}unit_costs.{k}")]
    return out


def rest(market: str, version: int, draft: dict, start: dict, general: dict, idle: dict[str, str], own: dict, amazon: dict, names: Names, word: str,
         stands: dict[str, str], remarks: dict[str, str], lost: dict[str, str], gone: list[str]) -> str:
    """The page of a first opening where the client confirmed some of it before (`stands`: {where: the day}): first what is not confirmed yet,
    then the rest with its day and the agent's `remarks` on it. `gone`: the listings the shop has no more."""
    cur, off = start["currency"], [f"「{names.campaigns[c]}」" if c in names.campaigns else f"{c}（账户里已经没有）" for c in draft["hands_off_campaigns"]]
    each = [*((f"unit_costs.{k}", f"每件{costs({k: general[k]}, cur, amazon.get(None))}") for k in COSTS if k in general),
            ("monthly_cap", f"每月广告上限 {cash({'amount': draft['monthly_cap'], 'currency': cur})}"),
            ("restock_lead_time", f"从补货到能卖 {draft['restock_lead_time']} 天"), ("safety_stock", f"另外多留 {draft['safety_stock']} 天的货"),
            ("promo_days", f"大促日（那几天的数不拿来判断）：{'、'.join(draft['promo_days']) or '没有'}")]
    after = [*((f"link_grouping.{asin}", f"商品 {asin} 算到链接 {listing} 里") for asin, listing in sorted(draft.get("link_grouping", {}).items())),
             ("own_brands", f"你自己的品牌（搜它的人本来就会买，不算广告的功劳）：{'、'.join(draft['own_brands']) or '没有'}"),
             ("hands_off_campaigns", f"不要动的广告活动：{'、'.join(off) or '没有'}")]
    links = [*((x, False) for x in start["links"]), *(({"listing": k, "title": t}, True) for k, t in idle.items())]

    def listed(old: bool) -> list[str]:
        def one(where, text):
            return [text + (f"（{stands[where]}）" if old else ""), *([f"  提醒：{remarks[where]}"] if old and where in remarks else [])]

        out = [one(k, text) for k, text in each if (k in stands) is old]
        for x, without in links:
            name = x["listing"]
            got = of_listing(x, draft.get("links", {}).get(name, {}), general, own, amazon, cur, names, lambda k: (k in stands) is old, without, lost.get(name))
            if got:
                days = {k: stands.get(f"links.{name}.{k}") for k, _ in got}
                out.append([f"{name}（{x['title']}）：" + "；".join(text + (f"（{days[k]}）" if old and days[k] else "") for k, text in got),
                            *(f"  提醒：{remarks[at]}" for k, _ in got if old and (at := f"links.{name}.{k}") in remarks)])
        return ["\n".join(x) for x in [*out, *(one(k, text) for k, text in after if (k in stands) is old)]]
    new = listed(False)
    head = f"下面 {len(new)} 项还没确认过，你同意以后，才开始每天给你出建议。" if new else "没有新的要你看，你同意以后，就开始每天给你出建议。"
    return "\n".join([f"【{market} 接入确认 第 {version} 版】你以前确认过的都照用，列在最后，不用再看。{head}", *(f"{n}. {x}" for n, x in enumerate(new, 1)),
                      f"都对就回复 {{code}} {word}。要改哪一项，回复 {{code}} 加你要改的内容，我改好再发一版。", "",
                      "以前确认过的（照用，不用回；有变化就告诉我）：", *(f"· {x}" for x in listed(True)),
                      *([f"· 店里已经没有这些链接，以前给它们定的先不用：{'、'.join(gone)}"] if gone else [])])


def opening(market: str, version: int, draft: dict, start: dict, general: dict, idle: dict[str, str], own: dict, amazon: dict, names: Names, word: str,
            stands: dict[str, str] | None = None, remarks: dict[str, str] | None = None, lost: dict[str, str] | None = None, gone: list[str] | None = None) -> str:
    """The page the client confirms: every value that will be used from now on. `idle`: {listing: title} of those no ads run for that something
    is said of; `amazon`: its estimates of the fees, by listing, of all of them under None. With `stands` only what is not confirmed yet is asked (rest)."""
    if stands:
        return rest(market, version, draft, start, general, idle, own, amazon, names, word, stands, remarks or {}, lost or {}, gone or [])
    cur = start["currency"]
    lines = [f"【{market} 接入确认 第 {version} 版】你同意以后，才开始每天给你出建议；下面每一项之后都照着用。",
             f"每件成本：{costs(general, cur, amazon.get(None))}", f"每月广告上限：{cash({'amount': draft['monthly_cap'], 'currency': cur})}",
             f"备货：从补货到能卖 {draft['restock_lead_time']} 天，另外多留 {draft['safety_stock']} 天的货",
             f"大促日（那几天的数不拿来判断）：{'、'.join(draft['promo_days']) or '没有'}", "在投的链接：" + ("" if start["links"] else "没有")]
    for x in [*start["links"], *({"listing": k, "title": t} for k, t in idle.items())]:
        if x["listing"] == next(iter(idle), None):
            lines.append("没在投、但定了下面这些的链接：")
        said = draft.get("links", {}).get(x["listing"], {})
        parts = [f"阶段「{STAGES[said['stage'].replace('-', '_')]}」" if said.get("stage") else "阶段没有定", f"主关键词 {'、'.join(said.get('main_keywords') or []) or '没有定'}",
                 f"效果活动「{names.campaigns[said['performance_campaign']]}」" if said.get("performance_campaign") else "还没有效果活动"]
        if said.get("cluster"):
            parts.append(f"和同样标着「{said['cluster']}」的链接算同类：一个否掉的词，另一个也会提议否掉")
        if own_days := [f"{t} {said[k]} 天" for k, t in (("restock_lead_time", "从补货到能卖"), ("safety_stock", "另外多留")) if k in said]:
            parts.append(f"备货：{'，'.join(own_days)}")
        if "break_even" in x:
            parts.append(f"广告花到销售额的 {percent(x['break_even'])} 保本" + ("（这段时间没有成交，或成本、售价不全，按假设的算）" if x["assumed"] else ""))
        if own.get(x["listing"]) and own[x["listing"]] != general:
            parts.append(f"每件成本：{costs(own[x['listing']], cur, amazon.get(x['listing']))}")
        lines.append(f"· {x['listing']}（{x['title']}）：{'；'.join(parts)}")
    if draft.get("link_grouping"):
        lines += ["这些商品算到别的链接里：", *(f"· {asin} → {listing}" for asin, listing in sorted(draft["link_grouping"].items()))]
    off = [f"「{names.campaigns.get(c, c)}」" for c in draft["hands_off_campaigns"]]
    lines += [f"你自己的品牌（搜它的人本来就会买，不算广告的功劳）：{'、'.join(draft['own_brands']) or '没有'}",
              f"不要动的广告活动：{'、'.join(off) or '没有'}"]
    return "\n".join([*lines, f"都对就回复 {{code}} {word}。要改哪一项，回复 {{code}} 加你要改的内容，我改好再发一版。"])


def baseline(market: str, start: dict) -> str:
    """Where the marketplace starts from: what later days are compared with."""
    cur, s = start["currency"], start["summary"]
    lines = [f"【{market} 现状】接入好了，从现在起每天看一次，有建议就发给你，改不改由你。以后拿这些数比：",
             (f"· {start['from']} 到 {start['to']}：" if start["from"] else "· 最近这段时间全是大促日，没有平常的日子可比：") + f"销售 {cash({'amount': start['sales'], 'currency': cur})}，广告花了 {cash({'amount': start['spend'], 'currency': cur})}"
             + (f"，占销售的 {percent(s['tacos'])}" if s.get("tacos") is not None else "")]
    if profit := s.get("grossProfit"):
        lines.append(f"· 扣掉成本和广告，{'亏' if profit['isLoss'] else '赚'} {cash(profit['amount'])}")
    lines += [f"· {x['listing']}（{x['title']}）：卖了 {x['units']} 件，广告花了 {cash({'amount': x['ad_spend'], 'currency': cur})}，花到销售额的 {percent(x['break_even'])} 保本"
              + ("（假设的）" if x["assumed"] else "") for x in start["links"]]
    if start["shared_campaigns"]:
        lines.append(f"· 这些活动同时投几个链接，分不到单个链接上：{'、'.join(start['shared_campaigns'])}")
    if start["missing"]:
        lines.append("· 广告数据有几块没读全，先按读到的算")
    return "\n".join(lines)


# ---- the weekly review (process 4)

PARTS = {"search_terms": "搜索词", "changes": "改动记录", "placements": "广告位", "product_days": "各商品的广告订单",
         "campaign_days_sp": "商品推广的花费", "campaign_days_sb": "品牌推广的花费", "campaign_days_sd": "展示推广的花费"}
CHECKS = {"tacosOverBreakEven": "连着两周，广告花的比销售能承受的多", "negativeGross": "扣掉广告以后是亏的", "spendJump": "花费和平时比变得很多"}
UNKNOWN = {"shared": "它和别的链接共用广告活动，分不清各花了多少", "weeks": "还没有一整周的数", "costs": "它的成本没有确认", "orders": "广告带来的订单还没读到"}


MOST_LINKS, MOST_OTHERS = 10, 10             # lines of the summary for the listings, and for what others changed
OBJECTS = {"ad_group": "广告组", "ad": "广告", "keyword": "投放", "target": "投放", "negative": "不再投的词"}
STATES = {"enabled": "打开了", "paused": "停了", "archived": "归档了"}


def signed(money: dict) -> str:
    return f"{'-' if money['isLoss'] else ''}{cash(money['amount'])}"


def stage_move(m: dict) -> str:
    """One listing from one stage to the next, and what that stands on."""
    ground = f"已经有 {m['ratings']} 个评分" if "ratings" in m else f"{f'从 {since} 起读到的' if (since := m.get('since')) else ''}广告订单累计 {m['orders']} 单" if m.get("orders") is not None else f"最近 {len(m['weeks'])} 周每周毛利 {'、'.join(signed(w['gross']) for w in m['weeks'])}"
    return f"{m['listing']} 从「{STAGES[m['from']]}」换到「{STAGES[m['to']]}」，依据：{ground}"


def ask_stage(market: str, moves: list[dict]) -> str:
    return "\n".join([f"【{market} 换阶段】下面的链接够条件换打法了：", *(f"· {stage_move(m)}" for m in moves),
                      "换了以后，下一次的广告建议就按新阶段来。都换就回复 {code} 同意，先都不换回复 {code} 不同意。"])


def _week(w: dict, week: dict | None, before: dict | None) -> list[str]:
    out = []
    if gone := [k for k in w["unread"] if k != "catalog"]:
        out.append(f"{'、'.join({'ads': '广告数据', 'orders': '订单'}[k] for k in gone)}没读到，这周的总账算不出。")
    elif w["late"]:
        out.append(f"数据只到 {w['late']}，上一周还不全" + ("，下面是再前一周的。" if week else "。"))
    out += ["店铺商品没读到，按链接看的数和库存这次说不准。"] if "catalog" in w["unread"] else []
    if not week:
        return out
    tacos = f"，广告占比 {percent(week['tacos'])}" if "tacos" in week else ""
    tacos += f"（保本线 {percent(week['breakEvenTacos'])}）" if tacos and "breakEvenTacos" in week else ""
    gross = f"扣掉成本和广告后的毛利 {signed(week['grossProfit'])}" if "grossProfit" in week else "毛利算不出：成本没有确认"
    out.append(f"花费 {cash(week['spend'])}，销售额 {cash(week['sales'])}{tacos}；{gross}。" + ("广告花费没读全，实际更多。" if w["part"] else ""))
    if before:
        out.append(f"前一周：花费 {cash(before['spend'])}，销售额 {cash(before['sales'])}" + (f"，毛利 {signed(before['grossProfit'])}" if "grossProfit" in before else "") + "。")
    if week["promo"] or (before and before["promo"]):
        out.append("这两周里有大促，不拿来判断好坏。")
    return out + ([f"要留意：{'；'.join(CHECKS[k] for k in w['alerts'])}。"] if w["alerts"] else [])


def _links(found: list[dict], total: dict | None) -> list[str]:
    """The listings of the week, those to look at first, and the spend that belongs to no single one."""
    def line(x):
        week = x["week"]
        if "shared" in week:
            return f"· {x['listing']}：销售额 {cash(week['sales'])}，单独投它的花费 {cash(week['own'])}；还有和别的链接共用的广告活动，那部分分不清"
        tacos = f"，广告占比 {percent(week['tacos'])}" + (f"（保本线 {percent(week['breakEvenTacos'])}）" if "breakEvenTacos" in week else "") if "tacos" in week else ""
        return (f"· {x['listing']}：花费 {cash(week['spend'])}，销售额 {cash(week['sales'])}{tacos}" + (f"，毛利 {signed(week['grossProfit'])}" if "grossProfit" in week else "")
                + (f"。要留意：{'；'.join(CHECKS[k] for k in x['alerts'])}" if x["alerts"] else ""))
    first = sorted(found, key=lambda x: not x["alerts"])
    more = [f"· 另外 {len(first) - MOST_LINKS} 个链接花得更少，没有列"] if len(first) > MOST_LINKS else []
    loose = total and round(total["amount"] - sum(x["week"].get("spend", x["week"].get("own"))["amount"] for x in found), 2)
    more += [f"· 不属于单个链接的花费：{cash({**total, 'amount': loose})}（同时投几个链接的活动，和品牌、展示广告）"] if loose and loose > 0 else []
    return ["按链接看：", *map(line, first[:MOST_LINKS]), *more] if len(found) > 1 or any("shared" in x["week"] for x in found) else []


def _others(changes: list[dict], names: Names, currency: str) -> list[str]:
    """What somebody else changed in the account, campaigns first."""
    def value(x, unit):
        return "没有" if x is None else f"{float(x):.2f} {currency}" if unit == "money" and re.fullmatch(r"\d+(\.\d+)?", x) else x

    def line(c):
        camp = names.campaign(c.get("campaign_id") or c["object_id"])
        what = camp if c["object"] == "campaign" else f"{camp}里的{names.target(c['object_id'])}" if c["object"] in ("keyword", "target") else f"{camp}里的一个{OBJECTS[c['object']]}"
        old, new = c.get("before"), c.get("after")
        if c["change"] in ("bid_amount", "budget_amount"):
            return f"{what}的{'出价' if c['change'] == 'bid_amount' else '日预算'} {value(old, 'money')} → {value(new, 'money')}"
        if c["change"] == "status":
            return f"{what}{STATES.get(str(new).lower(), f'的状态变成 {new}')}"
        return f"{what}的广告位加价 {value(old, '')} → {value(new, '')}" if c["change"] == "placement_group" else f"{what}的竞价策略改了"
    new = Counter((c.get("campaign_id") or c["object_id"], c["object"]) for c in changes if c["change"] == "created")
    made = [f"新建了{names.campaign(cid)}" if of == "campaign" else f"{names.campaign(cid)}里新加了 {n} 个{OBJECTS[of]}" for (cid, of), n in new.items()]
    rest = [line(c) for c in sorted((c for c in changes if c["change"] != "created"), key=lambda c: (c["object"] != "campaign", c["at"]))]
    every = [*rest, *made]
    if not every:
        return []
    return ["不是照我的建议改的（你或别人在后台改的，也可能是亚马逊自动改的），我照改过以后的继续看：", *(f"· {x}" for x in every[:MOST_OTHERS]),
            *([f"· 还有 {len(every) - MOST_OTHERS} 条，在后台的改动记录里看"] if len(every) > MOST_OTHERS else [])]


def _used(w: dict, currency: str) -> str:
    m = w["month"]
    used = (f"已经用了 {cash(m['spentSoFar'])}（{percent(m['spentSoFar']['amount'] / w['cap'])}），照现在的花法月底约 {cash(m['projectedSpend'])}"
            if m else "这个月刚开始，还没有花费数据" if w["new_month"] else "用了多少现在读不到")
    return f"这个月的月上限 {w['cap']:.2f}{' ' + currency if currency else ''}，{used}。"


def urgent(w: dict, moved: list, left: list) -> list[str]:
    """Whether the client has to look at it themselves, on top."""
    must = [CHECKS[k] for k in w["alerts"]] + ([f"有 {len(moved) + len(left)} 条建议等你处理"] if moved or left else []) + (["有链接够条件换阶段"] if w["moves"] or w["waiting"] else [])
    must += ["每月广告上限还没定"] if not w["cap"] else []
    return [f"要你亲自看：{'；'.join(must)}。" if must else "广告数据没读到，这周要不要你处理现在说不出。" if "ads" in w["unread"] else "这周没有要你亲自处理的。"]


def weekly(market: str, day: str, currency: str, w: dict, moved: list[tuple[int, str]], left: list[tuple[int, str]], names: Names | None = None,
           several: bool = False, doer: bool = False) -> str:
    """The summary of the week: whether to look at it, what it cost and brought, the cap, what was followed and how it did, what is still open,
    what others changed, what the client decides."""
    week, before = (w["weeks"] or [None])[-1], w["weeks"][-2] if len(w["weeks"]) > 1 else None
    when = f" {week['from']} 到 {week['to']}" if week else ""
    out = [f"【{market} 周总结{when}】", *urgent(w, moved, left), *_week(w, week, before)]
    out += [_used(w, currency)] if w["cap"] else []
    out += _links(w.get("links", []), week and week["spend"])
    did = f"最近一个月照建议改、看得出结果的：变好 {w['better']} 处，变差 {w['worse']} 处。" if w.get("better") or w.get("worse") else ""
    lines = [x["line"] for x in w.get("followed", [])]
    out.append((f"上次总结以来照建议改了 {len(lines)} 处：" if lines else "广告数据没读到，上次总结以来照建议改了哪些，这次说不出。" if "ads" in w["unread"] else "上次总结以来没有看到照建议改的。") + did)
    out += [*(f"· {x}" for x in lines[:MOST_OTHERS]), *([f"· 还有 {len(lines) - MOST_OTHERS} 处"] if len(lines) > MOST_OTHERS else [])]
    out += _others(w.get("others", []), names, currency) if names else []
    out += ["账户的改动记录没读到，别人在后台改了什么，这次说不出。"] if w.get("others_unread") else []
    out += [f"还没读全的广告数据：{'、'.join(PARTS.get(x, x) for x in w['parts'])}，上面的判断可能不全。"] if w.get("parts") else []
    out += ["按阶段建议挪的预算（同一个链接的要一起改，不然总预算会变）：", *_numbered(moved)] if moved else []
    out += ["之前提过、还没处理的建议：", *_numbered(left[:MOST_ADVICE]), *([f"还有 {len(left) - MOST_ADVICE} 条，在之前的清单里"] if len(left) > MOST_ADVICE else [])] if left else []
    out += [_how(market if several else "", day, doer)] if moved or left else []
    yours = [f"{m['listing']} 要不要从「{STAGES[m['from']]}」换到「{STAGES[m['to']]}」，另发一条问你" for m in w["moves"]]
    yours += [f"{m['listing']} 要不要换到「{STAGES[m['to']]}」，之前问过，还等你回" for m in w["waiting"]]
    yours += [f"{x['listing']} 还在「{STAGES[x['stage']]}」：自家商品的评分数我读不到，你觉得够了就告诉我" for x in w["unknown"] if x["why"] == "ratings"]
    out += [f"{x['listing']} 还没开广告：现在 {x['ratings']} 个评分，还不够，先攒评分。" for x in w.get("few", [])]
    yours += ["每月广告最多花多少：没有它我不建议加预算"] if not w["cap"] else []
    yours += ["每件的成本：没有它算不出毛利，保本线也是假设的"] if week and "grossProfit" not in week else []
    out += ["要你定的：", *(f"· {x}" for x in yours)] if yours else []
    cannot = [f"{x['listing']}：{UNKNOWN[x['why']]}" for x in w["unknown"] if x["why"] in UNKNOWN]
    return "\n".join([*out, *(["判断不了该不该换阶段的：", *(f"· {x}" for x in cannot)] if cannot else [])])


# ---- new targets from the competitors (process 5)

SKIPPED = {"VOLUME_UNKNOWN": "搜索量没读到", "BELOW_VOLUME_FLOOR": "搜的人太少", "OWN_BRAND": "是自家品牌", "NO_PAGE_ONE": "首页有谁没读到",
           "NO_BENCHMARK_ON_PAGE_ONE": "首页没有对标的竞品", "BRAND_SHARE_UNKNOWN": "是竞品的品牌词，搜它的人买不买别家说不准", "BRAND_NOT_NOW": "是竞品的品牌词，这次先试别的", "BRAND_LOYAL": "搜的人多半只买那个牌子",
           "OWN_PRODUCT": "是自家商品", "NO_BID": "算不出出价：缺售价或转化率",
           "NEGATED": "这个词在能放它的地方已经否掉了", "TRIED": "已经有人从别的投放点进来过，先看它的数", "DECLINED": "你说过不做"}


def ask_scores(market: str, rows: list[tuple[str, dict]]) -> str:
    """The competitors with the score proposed for each, numbered over all listings."""
    out, of = [f"【{market} 竞品打分】给下面的链接出投放方案，先确认谁是真正的对手。0 到 10 分，越高越是同一批买家会拿来比的；分高的才花钱去查、去投："], None
    for n, (listing, c) in enumerate(rows, 1):
        out += [f"{listing}："] if listing != of else []
        of = listing
        facts = [c.get("brand"), c.get("title", "")[:40], cash(c["price"]) if c.get("price") else None, f"评分 {c['rating']}" if c.get("rating") else None,
                 f"{c['ratings']} 条评论" if "ratings" in c else None, f"月销约 {c['units_month']}" if "units_month" in c else None]
        out.append(f"{n}. {c['asin']}（{'，'.join(x for x in facts if x)}）：{c['score']} 分。{c['why']}" if any(facts) else f"{n}. {c['asin']}：{c['score']} 分。{c['why']}")
    return "\n".join([*out, "月销是第三方估的。都认可就回复 {code} 同意；要改的只写编号和分数，比如 {code} 1=3 2=9，没写的按上面的；这些都不算对手就回复 {code} 不同意。7 天没回，我就先按上面的分往下查，方案里会写明你没确认。"])


def _brand(name: str, n: dict) -> str:
    """What the buyers who search a competitor's brand buy, and what follows for it."""
    if "term" not in n:
        return f"品牌 {name}：查不到搜这个牌子的人买了谁的，它的品牌词先不建议投；投它的商品页不受影响。"
    top = "、".join(f"{p['asin']}{'（' + p['brand'] + '）' if 'brand' in p else ''} {percent(p['purchase_share']) if 'purchase_share' in p else '没给'}" for p in n["top"])
    then = {"loyal": "多半只买它自己的，不投", "unknown": "有几个商品认不出是谁的，算不准，它的品牌词先不投", "open": "也常买别家的，可以小钱试"}[n["verdict"]]
    return f"品牌 {name}：{n['from']} 到 {n['to']} 搜「{n['term']}」的成交，认得出是它自己的至少占 {percent(n['share'])}，{then}。点得最多的几个各占：{top}。"


BEHIND = {"ratings": "评论数", "rating": "评分", "price": "价格"}


def _new(n: int, line: str, c: dict) -> str:
    ev = c["evidence"]
    weak = f"。先想好再投：{'、'.join(BEHIND[k] for k in ev['behind'])}明显不如同页的对手" if ev.get("behind") else ""
    return f"  {n}. {line}{weak}" + (f"。{'、'.join(BEHIND[k] for k in ev['blank'])}没读到，没比" if ev.get("blank") else "")


def _rival(asin: str, x: dict) -> str:
    said = [cash(x["price"]) if x.get("price") else None, f"类目排名 {x['rank']}" if x.get("rank") else None,
            f"评分 {x['rating']}" if x.get("rating") else None, f"{x['ratings']} 条评论" if "ratings" in x else None]
    when = x.get("day") or x.get("read_on")
    return asin + (f"（{'，'.join(s for s in said if s)}{f'，{when} 读的' if when else ''}）" if any(said) else "")


def expanded(market: str, day: str, links: dict[str, dict], told: dict[str, list], several: bool = False, doer: bool = False) -> str:
    """The plan of new targets, by listing: who the competitors are, what they sell on, what to open where at what bid, what was left out and why."""
    out = [f"【{market} 竞品和投放方案 {day}】搜索量、月销和竞品出单的词都是第三方估的。"]
    for listing, x in links.items():
        if x.get("unread"):
            out.append(f"· {listing}：竞品数据没读到，这次没有结论，下次再找。")
            continue
        if not x.get("benchmarks"):
            out.append(f"· {listing}：没有够得上对标的竞品，这次不建议开新投放。")
            continue
        out.append(f"· {listing}：对标 {'、'.join(_rival(b, x.get('facts', {}).get(b, {})) for b in x['benchmarks'])}。")
        out.append(f"  自家 {_rival(x['asin'], x['ours'])}，和上面并排看。" if x.get("ours") else "  自家商品的评分和评论数没读到，没法并排比。")
        out += ["  这些对手你还没确认，是按我的分挑的，先只小钱试。"] if x.get("byAgent") else []
        out += [f"  他们靠它出单、你已经在投的：{'、'.join(x['already'][:10])}{f' 等 {len(x["already"])} 个' if len(x['already']) > 10 else ''}。"] if x.get("already") else []
        if x.get("closed"):
            out.append("  现在先不开新投放：库存、数据或这个月的预算余地不够，或说不准。")
            continue
        new, old = told.get(listing, []), len(x["chosen"]) - len(told.get(listing, []))
        out += [f"  建议新开 {len(new)} 个：", *(_new(*row) for row in new)] if new else ["  没有新的可以试的。"]
        out += [f"  另外 {old} 个之前提过，还没开。"] if old else []
        why = {}
        for value, code in [*((t["value"], t["reason"]) for t in x.get("judged", []) if "reason" in t), *((t["value"], t["why"]) for t in x["left"])]:
            why.setdefault(SKIPPED.get(code, code), []).append(value)
        out += [f"  {_brand(b, n)}" for b, n in x.get("brands", {}).items()]
        out += [f"  不建议投：{'、'.join(v[:5])}{f' 等 {len(v)} 个' if len(v) > 5 else ''}——{k}" for k, v in why.items()]
    every = [c for rows in told.values() for _, _, c in rows]
    if any(c["target"]["campaignId"] == "new" for c in every):
        out.append("写着「新建的手动活动」的，现有活动里没有合适的地方放：在广告后台新建商品推广活动，选手动投放，词和商品分开各建一个，只放这个链接的商品，日预算从小给起。")
    return "\n".join([*out, *([_how(market if several else "", day, doer)] if every else [])])
