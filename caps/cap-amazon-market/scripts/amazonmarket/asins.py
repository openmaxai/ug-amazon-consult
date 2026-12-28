"""`export competitor.asins/1`: the kept answers of one market as candidates per product of ours, and what is known of each term. Nothing is
read from the network, and no data source is named here: the caller hands in the source's module (NAME, SOURCE, FIRST_PULL, read).
A product of ours is one that was asked about as ours, or that the caller names and that was read. Every number is the source's estimate; one it did not give is left out, never 0."""

from __future__ import annotations

from . import exchange, store
from .base import BIN, PACK, Refusal, now
from .markets import CURRENCY, asins_of, market_of

CONTRACT = "competitor.asins/1"
OWN = {"price", "rating", "ratings", "read_on"}


def export(source, market: str, asins: str | None, day: str, out: str | None, hub: str | None) -> dict:
    market, only = market_of(market), asins_of(asins)
    docs = sorted((d for d in store.docs(source.SOURCE, day) if d["market"] == market), key=lambda d: (d["day"], d["read_at"]))      # the newest is read last and wins
    said = source.read(docs, only)

    def money(x):
        return None if not x else {"amount": x, "currency": CURRENCY[market]}

    def priced(values: dict) -> dict:
        """The same values with the price as money; a price that says nothing is left out."""
        out = {k: v for k, v in values.items() if k != "price"}
        return {**out, "price": money(values["price"])} if money(values.get("price")) else out
    ours = said["ours"]
    unread = [a for a in only if a not in ours]
    if not ours or unread:
        raise Refusal("no_reads", f"No kept {source.NAME} answer about {', '.join(unread) or 'any product of yours'} in {market} up to {day}",
                      [f"{BIN} {source.FIRST_PULL.format(market=market)}"], market=market)

    found: dict[str, dict[str, dict]] = {a: {} for a in sorted(only or ours)}          # our product -> candidate -> {evidence, keywords}
    terms: dict[str, dict] = {}
    best: dict[tuple[str, str], tuple] = {}

    for word, read_day, read_at, searches, month, bid in said["terms"]:
        # Whichever tool said it: the volume of the latest month, one with no month giving way to any other; the bid read last.
        t, read = terms.setdefault(word, {}), (read_day, read_at)
        if searches is not None and (month or "", *read) >= best.get((word, "searches"), ()):
            best[(word, "searches")] = (month or "", *read)
            t.pop("month", None)
            t.update({"searches": searches, **({"month": month} if month else {})})
        if money(bid) and read >= best.get((word, "bid"), ()):
            best[(word, "bid")] = read
            t["suggested_bid"] = money(bid)

    def candidate(our: str, asin: str) -> dict | None:
        return None if our not in found or asin in ours else found[our].setdefault(asin, {"evidence": [], "keywords": []})

    pages: dict[tuple[str, str], tuple[str, list[str]]] = {}
    for our, word, seen, shown in said["pages"]:
        pages[(our, word)] = (seen, shown)
        if seen >= terms[word].get("page_one", {}).get("day", ""):
            terms[word]["page_one"] = {"day": seen, "asins": shown}
    for our, asin, when in said["listed"]:
        if (c := candidate(our, asin)) is not None:
            c["evidence"].append(f"{source.NAME} lists it as competing with {our} ({when})")
    for our, asin, when in said["named"]:
        if (c := candidate(our, asin)) is not None:
            c["evidence"].append(f"Read by name as a rival of {our} ({when}, {source.NAME})")
    for (our, word), (seen, shown) in sorted(pages.items()):
        for asin in shown:
            if (c := candidate(our, asin)) is not None and word not in c["keywords"]:
                c["keywords"].append(word)
                c["evidence"].append(f"Unpaid result on the first page for “{word}” ({seen}, {source.NAME})")
    facts = {asin: priced(values) for asin, values in said["facts"]}
    converts = said["converts"]
    days: dict[str, dict[str, dict]] = {}
    for asin, got in said["days"]:
        days.setdefault(asin, {}).update({k: v for k, v in got.items() if k <= day})
    warnings = said["warnings"]

    def entry(asin: str, c: dict) -> dict:
        record = [{"day": k, **{**v, **({"price": money(v["price"])} if "price" in v else {})}} for k, v in sorted(days.get(asin, {}).items())]
        return {"asin": asin, "evidence": c["evidence"], **facts.get(asin, {}), **({"keywords": c["keywords"]} if c["keywords"] else {}),
                **({"converts_on": converts[asin]} if asin in converts else {}), **({"days": record} if record else {})}
    def own(asin: str) -> dict:
        """What the source shows of our own product, in the words of a candidate; nothing when it was not read."""
        return {k: v for k, v in facts.get(asin, {}).items() if k in OWN} if facts.get(asin, {}).keys() & OWN - {"read_on"} else {}
    doc = {"producer": PACK, "produced_at": now().isoformat(timespec="seconds").replace("+00:00", "Z"), "market": market,
           "products": [{"asin": our, **own(our), "candidates": [entry(a, c) for a, c in sorted(found[our].items())]} for our in found],
           **({"keywords": [{"keyword": w, **t} for w, t in sorted(terms.items())]} if terms else {})}
    f = exchange.write(CONTRACT, doc, day, out, hub, market.lower())
    return {"files": [f], "as_of": day, "market": market, "counts": {"products": len(doc["products"]), "candidates": sum(len(p["candidates"]) for p in doc["products"]), "keywords": len(terms)},
            **({"warnings": warnings} if warnings else {})}
