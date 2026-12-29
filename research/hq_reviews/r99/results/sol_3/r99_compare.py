"""Точные разности денежного запаса и интервалы эффекта глубины"""

from collections import Counter

from r99_release import F, require


STRESS = (F(1, 10), F(1))


def _margin(row, alpha):
    if row["status"] != "OK":
        return None
    return row["slack_micro"] - alpha * row["proceeds_micro"]


def _sufficiency(margin, buying, selling):
    buy_pass = margin + buying >= 0
    sale_pass = margin + selling >= 0
    return ("EITHER" if buy_pass and sale_pass else "BUY_SUFFICIENT" if buy_pass
            else "SALE_SUFFICIENT" if sale_pass else "JOINT_ONLY")


def comparison(equal, full):
    records = []
    for key in sorted(equal.keys() | full.keys()):
        e, f = equal.get(key), full.get(key)
        if e is None or f is None:
            continue
        year, model, month = key
        for alpha in STRESS:
            me, mf = _margin(e, alpha), _margin(f, alpha)
            buying = older = previous = saved = category = None
            if me is not None and mf is not None:
                status = "OK"
                buying = e["past_buy_extra_micro"] - f["past_buy_extra_micro"]
                sale = e["past_sell_extra_micro"] - f["past_sell_extra_micro"]
                last = e["previous_sell_extra_micro"] - f["previous_sell_extra_micro"]
                older, previous = sale - last, (1 - alpha) * last
                require(min(buying, older, last) >= 0 and f["proceeds_micro"] - e["proceeds_micro"] == last
                        and mf - me == buying + older + previous and e["fraction"] <= f["fraction"],
                        key, "MARGIN_DECOMPOSITION_MISMATCH")
                saved = int(me < 0 <= mf)
                if saved:
                    category = _sufficiency(me, buying, older + previous)
            elif e["status"] == f["status"] == "NO_BASE":
                status = "NO_BASE"
            else:
                status = "UNKNOWN"
            records.append({
                "year": year, "model": model, "month": month, "signal": e["signal"], "alpha": alpha,
                "status": status, "equal_status": e["status"], "full_status": f["status"],
                "equal_slack_micro": e["slack_micro"], "full_slack_micro": f["slack_micro"],
                "equal_proceeds_micro": e["proceeds_micro"], "full_proceeds_micro": f["proceeds_micro"],
                "equal_fraction": e["fraction"], "full_fraction": f["fraction"],
                "equal_margin_micro": me, "full_margin_micro": mf,
                "equal_deficit": int(me < 0) if me is not None else None,
                "full_deficit": int(mf < 0) if mf is not None else None,
                "full_margin_advantage_micro": mf - me if status == "OK" else None,
                "buy_component_micro": buying, "older_sales_component_micro": older,
                "previous_sales_component_micro": previous, "full_prevents_deficit": saved,
                "sufficient_component": category,
                "coverage_incomplete": max(e["coverage_incomplete"], f["coverage_incomplete"]),
            })
    return records


def stress_summary(rows, year):
    groups = []
    for alpha in STRESS:
        chosen = [r for r in rows if r["alpha"] == alpha]
        if not chosen:
            continue
        matched = [r for r in chosen if r["status"] == "OK"]
        groups.append({
            "year": year, "alpha": alpha, "matched_positive_bases": len(matched),
            "matched_incomplete_bases": sum(r["coverage_incomplete"] for r in matched),
            "no_base": sum(r["status"] == "NO_BASE" for r in chosen),
            "unknown_comparison": sum(r["status"] == "UNKNOWN" for r in chosen),
            "equal_deficits": sum(r["equal_deficit"] for r in matched),
            "full_deficits": sum(r["full_deficit"] for r in matched),
            "rescued_signals": sum(r["full_prevents_deficit"] for r in matched),
            "max_full_margin_advantage_micro": max((r["full_margin_advantage_micro"] for r in matched), default=None),
            "sufficient_components": dict(sorted(Counter(r["sufficient_component"] for r in matched
                                                        if r["sufficient_component"]).items())),
        })
    return groups


def delay_intervals(rows, year):
    """Точное разбиение доли задержки, с открытым левым и закрытым правым краем"""
    matched = [r for r in rows if r["alpha"] == STRESS[0] and r["status"] == "OK"]
    if not matched:
        return []
    windows = [r for r in matched if r["equal_fraction"] < r["full_fraction"]]
    cuts = sorted({F(0), F(1), *(r[key] for r in windows for key in ("equal_fraction", "full_fraction"))})
    intervals = []
    for lo, hi in zip(cuts, cuts[1:]):
        rescued = [r for r in windows if r["equal_fraction"] < hi <= r["full_fraction"]]
        components = Counter()
        for row in rescued:
            e, f = row["equal_proceeds_micro"], row["full_proceeds_micro"]
            before = row["equal_slack_micro"] - hi * e
            sales = row["older_sales_component_micro"] + (1 - hi) * (f - e)
            components[_sufficiency(before, row["buy_component_micro"], sales)] += 1
        intervals.append({
            "year": year, "alpha_lo_exclusive": lo, "alpha_hi_inclusive": hi,
            "rescued_signals": len(rescued),
            "signals": "|".join(sorted(f"{r['model']}@{r['signal']}" for r in rescued)),
            **{name.lower() + "_at_right": components[name] for name in
               ("BUY_SUFFICIENT", "SALE_SUFFICIENT", "EITHER", "JOINT_ONLY")},
        })
    return intervals


def worst_release(rows):
    known = [r for r in rows if r["status"] == "OK"]
    if not known:
        return None
    return min(known, key=lambda a: (a["fraction"], a["slack_micro"], a["signal"], a["model"], a["x"], a["y"]))
