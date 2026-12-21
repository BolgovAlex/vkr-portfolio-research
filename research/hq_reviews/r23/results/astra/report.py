"""Доли, квантили и попарные изменения на одинаковых заявках"""
from collections import Counter, defaultdict
from fractions import Fraction as F
from itertools import combinations

from model import DELAYS, SIDES, SIZES, UNIT, check


def grouped(rows, fields):
    groups = defaultdict(list)
    for r in rows:
        groups[tuple(r[k] for k in fields)].append(r)
    for key in sorted(groups):
        yield dict(zip(fields, key)), groups[key]


def quantiles(values, name):
    v = sorted(values)
    n = len(v)
    return {f"{name}_p{p}": v[(p*n-1)//100] if n else None for p in (50, 95)}


def ratio(rows, field, denominator):
    return F(sum(r[field] for r in rows), denominator) if denominator else None


def rates(rows, prefix, key):
    total = sum(r["shares"] for r in rows)
    out = {}
    for edge, rev in (("lo", "hi"), ("hi", "lo")):
        out[prefix+"fill_"+edge] = ratio(rows, key+edge, total)
        out[prefix+"reject_"+edge] = F(sum(r[key+rev] == 0 for r in rows), len(rows))
    return out


def positive(r):
    return r["status"] in ("FULL", "PARTIAL")


def available(r):
    return r["reason"] not in ("ARRIVAL", "SIGNAL")


def summary(rows):
    counts = Counter(r["status"] for r in rows)
    exact = [r for r in rows if positive(r)]
    depth = [r for r in rows if r["reason"] == "DEPTH"]
    seen = [r for r in rows if available(r)]
    more = sum(r["q_lo"] > r["l1_lo"] for r in seen)
    result = dict(n=len(rows), full=counts["FULL"], partial=counts["PARTIAL"],
                  reject=counts["REJECT"], unknown=counts["UNKNOWN"], depth=len(depth),
                  missing=len(rows)-len(seen), **rates(rows, "", "q_"), **rates(rows, "l1_", "l1_"),
                  more_visible=more, n_exact_positive=len(exact), over10=sum(r["bp"] > 10 for r in exact),
                  above10_lo=sum(r["certain10"] for r in rows), above10_hi=sum(r["possible10"] for r in rows),
                  l1_full=sum(r["l1_status"] == "FULL" for r in rows),
                  l1_partial=sum(r["l1_status"] == "PARTIAL" for r in rows),
                  exact_gain=sum(r["q_lo"] > r["l1_lo"] for r in exact),
                  n_quoted=len(seen))
    for field in ("usd", "bp", "best_usd", "best_bp", "ten_usd", "extra_usd", "extra_bp"):
        result.update(quantiles((r[field] for r in exact), field))
        result.update(quantiles((r[field] for r in depth), "visible_"+field))
    return result


def summarize(rows, columns):
    return [dict(key, **summary(block)) for key, block in grouped(rows, columns)]


def by_order(rows):
    orders = {}
    for key, block in grouped(rows, ["order_id"]):
        k = key["order_id"]
        triple = {r["delay_ms"]: r for r in block}
        check(len(block) == 3 and sorted(triple) == list(DELAYS), k, "delay keys")
        check(len({(r["symbol"], r["signal_ns"], r["shares"], r["side"], r["offset_bp"])
                   for r in block}) == 1, k, "order attributes")
        orders[k] = triple
    return orders


def pair_stats(pairs):
    n = len(pairs)
    known = [(a, b) for a, b in pairs if a["status"] != "UNKNOWN" and b["status"] != "UNKNOWN"]
    both = [(a, b) for a, b in pairs if positive(a) and positive(b)]
    total = sum(a["shares"] for a, b in pairs)
    exact_total = sum(a["shares"] for a, b in known)
    q_delta = sum(b["q_lo"]-a["q_lo"] for a, b in known)
    result = dict(n=n, n_exact=len(known), n_positive=len(both),
                  fewer_exact=sum(b["q_lo"] < a["q_lo"] for a, b in known),
                  more_exact=sum(b["q_lo"] > a["q_lo"] for a, b in known),
                  fill_delta_exact=F(q_delta, exact_total) if known else None,
                  reject_delta_exact=F(sum((b["status"] == "REJECT")-(a["status"] == "REJECT")
                                           for a, b in known), len(known)) if known else None)
    for edge, rev in (("lo", "hi"), ("hi", "lo")):
        result["fill_delta_"+edge] = F(sum(b["q_"+edge]-a["q_"+rev] for a, b in pairs), total) if n else None
        result["reject_delta_"+edge] = F(sum((b["q_"+rev] == 0)-(a["q_"+edge] == 0)
                                             for a, b in pairs), n) if n else None
    for field in ("usd", "bp"):
        result.update(quantiles((b[field]-a[field] for a, b in both), "delta_"+field))
    prices = [UNIT*SIDES[a["side"]]*(b["vwap_usd"]-a["vwap_usd"])/a["mid0"] for a, b in both]
    result.update(quantiles(prices, "delta_price_bp"))
    result.update(price_worse=sum(x > 0 for x in prices), price_better=sum(x < 0 for x in prices),
                  price_unchanged=prices.count(0))
    return result


def paired(rows, orders):
    output = []
    for fields in ([], ["symbol"], ["shares"], ["symbol", "shares"]):
        for key, group in grouped([r for r in rows if r["delay_ms"] == 0], fields):
            trios = [orders[r["order_id"]] for r in group]
            quotes = [t for t in trios if all(available(r) for r in t.values())]
            exact = [t for t in quotes if all(r["status"] != "UNKNOWN" for r in t.values())]
            pos = [t for t in exact if all(positive(r) for r in t.values())]
            for i, j in combinations(DELAYS, 2):
                common = [t for t in trios if available(t[i]) and available(t[j])]
                for cohort, sample in (("pair", common), ("three_quotes", quotes),
                                       ("three_exact", exact), ("three_positive", pos)):
                    output.append(dict(symbol=key.get("symbol", "ALL"), shares=key.get("shares", "ALL"),
                                       from_ms=i, to_ms=j, cohort=cohort, n_orders=len(trios),
                                       n_pair_quotes=len(common), n_three_quotes=len(quotes),
                                       n_three_exact=len(exact), n_three_positive=len(pos),
                                       **pair_stats([(t[i], t[j]) for t in sample])))
    return output


def threshold(rows, certain, possible):
    first = next((r["shares"] for r in rows if certain(r)), None)
    maybe = next((r["shares"] for r in rows if possible(r)), None)
    status = "NONE" if maybe is None else "FOUND" if first == maybe else "UNKNOWN"
    return status, first, maybe


def thresholds(rows, orders):
    flags = {k: all(available(r) for r in t.values()) for k, t in orders.items()}
    for key, group in grouped(rows, ["symbol", "signal_ns", "side", "offset_bp", "delay_ms"]):
        group.sort(key=lambda r: r["shares"])
        check(tuple(r["shares"] for r in group) == SIZES, key, "sizes")
        complete = all(flags[r["order_id"]] for r in group)
        if complete:
            depth = threshold(group, lambda r: r["q_lo"] > r["l1_lo"],
                              lambda r: r["q_hi"] > r["l1_lo"])
            price = threshold(group, lambda r: r["certain10"], lambda r: r["possible10"])
            first_exact = next((r["shares"] for r in group if positive(r) and r["bp"] > 10), None)
        else:
            depth = price = ("UNKNOWN", None, None)
            first_exact = None
        yield dict(key, common=int(complete), depth_status=depth[0], depth_first_confirmed=depth[1],
                   depth_first_possible=depth[2], ten_status=price[0], ten_first_confirmed=price[1],
                   ten_first_possible=price[2], ten_first_exact=first_exact)


def common_summary(rows, orders):
    common = [r for r in rows if all(available(v) for v in orders[r["order_id"]].values())]
    for fields in (["delay_ms"], ["symbol", "delay_ms"], ["shares", "delay_ms"],
                   ["symbol", "shares", "delay_ms"]):
        for key, block in grouped(common, fields):
            yield dict(symbol=key.get("symbol", "ALL"), shares=key.get("shares", "ALL"),
                       delay_ms=key["delay_ms"], **summary(block))
