"""Денежный баланс и события потери на готовых решениях R173"""

from r173 import feed

PORTFOLIOS = ("CAL_HB", *feed.DECISIONS)
BUDGET = feed.previous.BUDGET


def _check_balance(pair):
    size, fee, cash = (pair[key] for key in ("amount", "fee", "cash"))
    left, right = pair["v"]
    feed.require(
        size >= feed.ZERO and cash >= feed.ZERO
        and fee == feed.F * size and cash + fee + size == feed.ONE
        and all(min(side, default=feed.ZERO) >= feed.ZERO and sum(side, feed.ZERO) == size
                for side in (left, right)),
        "STOP_BALANCE",
    )


def tail(rows):
    """Только согласованные счетчики, на всех датах с fit"""
    rows = tuple(rows)
    portfolios = {name: dict(over_budget=0, hits=0) for name in PORTFOLIOS}
    controls = {name: dict(avoided=0, introduced=0) for name in feed.DECISIONS}
    balance_ok = 0

    for row in rows:
        if row["fit"] is None:
            continue
        feed.require(row["ready"], "STOP_SCOPE")
        pair, choices = row["pair"], row["choices"]
        _check_balance(pair)
        balance_ok += 1
        g = pair.get("g")
        feed.require(g is not None and all(x is not None for x in g), "UNKNOWN_MISSING_OUTCOME")
        g_b, g_h = g
        es_b, es_h = pair["es"]
        feed.require(g_b > feed.ZERO and g_h > feed.ZERO, "STOP_MULTIPLIER")
        feed.require(
            choices["H"] == "H" and all(choices[name] in ("B", "H") for name in PORTFOLIOS),
            "STOP_CHOICE",
        )

        hit = {"B": 1 - g_b >= BUDGET, "H": 1 - g_h >= BUDGET}
        over = {"B": es_b > BUDGET, "H": es_h > BUDGET}
        for name in PORTFOLIOS:
            side = choices[name]
            portfolios[name]["over_budget"] += over[side]
            portfolios[name]["hits"] += hit[side]
        actual_hit = hit[choices["CAL_HB"]]
        for name, group in controls.items():
            baseline_hit = hit[choices[name]]
            group["avoided"] += baseline_hit and not actual_hit
            group["introduced"] += actual_hit and not baseline_hit

    common = feed.counts(rows)
    feed.require(common["evaluated"] == balance_ok, "STOP_SCOPE")
    for name, group in controls.items():
        feed.require(
            portfolios["CAL_HB"]["hits"] - portfolios[name]["hits"]
            == group["introduced"] - group["avoided"],
            "STOP_HIT_BALANCE",
        )
    return dict(common, balance_ok=balance_ok, portfolios=portfolios, controls=controls)
