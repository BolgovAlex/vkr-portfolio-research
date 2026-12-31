"""Агрегаты по датам и по полям, без сохранения меток и индивидуальных долей"""

from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from itertools import groupby

from r129 import feed
from r129.results.astra.api import AUX


USD = 100_000
MODES = ("full", "fill", "core")
PAIRS = (("full", "fill"), ("fill", "core"), ("full", "core"))


def fmt(value, places=8):
    if value is None:
        return "UNKNOWN"
    with localcontext() as ctx:
        ctx.prec = 40
        return f"{Decimal(value.numerator) / Decimal(value.denominator):.{places}f}"


def mae(total, n):
    return fmt(Q(total, n), 10) if n else "UNKNOWN"


def unit(n):
    return min(Q(1, 10), Q(4, 5 * n)) if n else Q()


def compare(day, left, right, small, large):
    """Множества вложены. Масса новых строк равна половине L1 с кассой"""
    if not 0 <= small <= large:
        raise ValueError(f"{day} - нарушено вложение {left}, {right}")
    before, after = unit(small), unit(large)
    added = (large - small) * after
    common = small * (before - after)
    cash = large * after - small * before
    if added != cash + common or min(cash, common) < 0:
        raise ValueError(f"{day} - нарушено разложение веса")
    return dict(day=day, before=left, after=right, new_rows=large-small,
                added=added, from_common=common, from_cash=cash,
                equity_l1=added + common, with_cash_l1=2 * added,
                added_usd=fmt(added * USD, 2), common_usd=fmt(common * USD, 2),
                cash_usd=fmt(cash * USD, 2))


def count_day(signal, result, stats, history, patterns):
    day, members = signal["day"], signal["members"]
    if result.keys() != members.keys():
        raise ValueError(f"{day} - другой состав")
    fields = []
    for field in AUX:
        s, prior = stats[field], history[field]
        n, g, a = s["n"], s["group"], s["overall"]
        fields.append(dict(
            day=day, field=field, prior_n=prior["n"],
            prior_group_le_overall=(int(prior["group"] <= prior["overall"]) if prior["n"] else "UNKNOWN"),
            gate=s["gate"], known=s["known"],
            hidden=s["hidden"], paired=n, paired_allowed=n if s["gate"] == "ALLOW" else 0,
            group_error=g, overall_error=a,
            missing=s["missing"], enough=s["enough"], allowed=s["allowed"],
            refused_gate=s["missing"]-s["allowed"], refused_donors=s["allowed"]-s["filled"],
            filled=s["filled"], in_ready=sum(r["ready"] and field in r["filled"]
                                             for r in result.values())))
    agg: Counter[str] = Counter(dict.fromkeys((
        "permno_only", "cusip_only", "both", "no_key", "no_key_8", "no_key_11",
        "key_missing_core", "core", "full", "fill", "restored", "partial", "none_filled",
        "permno_fill_only", "cusip_fill_only", "both_fill"), 0))
    for k, row in members.items():
        new = result[k]
        values = row["values"]
        base8 = all(values[f] is not None for f in feed.FIELDS[:8])
        base11 = base8 and all(values[f] is not None for f in AUX)
        p, c = row["permno"] is not None, row["cusip"] is not None
        core, full = feed.eligible(row, 8), feed.eligible(row, 11)
        ready = new["ready"]
        changed = [f for f in feed.FIELDS if values[f] != new["values"][f]]
        if (changed != new["filled"] or any(f not in AUX or values[f] is not None for f in changed)
                or (changed and not core) or full > ready or ready > core
                or ready != (core and all(new["values"][f] is not None for f in AUX))):
            raise ValueError(f"{day} - изменение известного значения или нарушение отбора")
        if not (p or c):
            agg.update(no_key=1, no_key_8=int(base8), no_key_11=int(base11))
            continue
        agg["both" if p and c else "permno_only" if p else "cusip_only"] += 1
        if not core:
            agg["key_missing_core"] += 1
            continue
        agg.update(core=1, full=int(full), fill=int(ready))
        if ready:
            agg["both_fill" if p and c else "permno_fill_only" if p else "cusip_fill_only"] += 1
        if not full:
            pattern = "+".join(f for f in AUX if values[f] is None)
            outcome = "restored" if ready else "partial" if changed else "none_filled"
            patterns[pattern][outcome] += 1
            agg[outcome] += 1
    if agg["restored"] != agg["fill"] - agg["full"]:
        raise ValueError(f"{day} - неполный учет возвращенных строк")
    counts: dict = dict(day=day, members=len(members), **agg)
    for mode in MODES:
        n = agg[mode]
        counts["gap_" + mode] = max(0, 8 - n)
        counts["cash_" + mode] = 1 - unit(n) * n
    # При любом заполнении чисел число доступных ключей остается верхней границей
    counts["gap_keys"] = max(0, 8 - (len(members) - agg["no_key"]))
    counts["gap_core_fields"] = counts["gap_core"] - counts["gap_keys"]
    counts["gap_aux_fields"] = counts["gap_full"] - counts["gap_core"]
    weights = [compare(day, x, y, agg[x], agg[y]) for x, y in PAIRS]
    return counts, fields, weights


def public_field(row):
    # Не выводить ошибку одной маски, в том числе как разность накопленных сумм
    result = dict(row)
    for name in ("group", "overall"):
        total = result.pop(name + "_error")
        n = result["paired"]
        result[name + "_mae"] = "POOLED_ONLY" if n == 1 else mae(total, n)
    return result


def summarize_field(rows):
    sums: dict = {k: sum(r[k] for r in rows) for k in (
        "known", "hidden", "paired", "paired_allowed", "missing", "enough", "allowed",
        "refused_gate", "refused_donors", "filled", "in_ready")}
    for name in ("group", "overall"):
        error = name + "_error"
        sums[name + "_mae"] = mae(sum(r[error] for r in rows), sums["paired"])
        sums[name + "_mae_allowed"] = mae(sum(r[error] for r in rows if r["gate"] == "ALLOW"),
                                           sums["paired_allowed"])
    sums["few_donors"] = sums["missing"] - sums["enough"]
    for status in ("ALLOW", "SHORT_HISTORY", "HIGH_ERROR"):
        sums["days_" + status.lower()] = sum(r["gate"] == status for r in rows)
    for k in ("missing", "filled", "refused_gate", "refused_donors"):
        sums["days_" + k] = sum(r[k] > 0 for r in rows)
    sums["spans"] = []
    for gate, block in groupby(rows, key=lambda x: x["gate"]):
        span = list(block)
        sums["spans"].append(dict(gate=gate, first=span[0]["day"], last=span[-1]["day"],
                                  days=len(span), filled=sum(r["filled"] for r in span)))
    return sums


def summarize_weights(rows):
    peak = max(rows, key=lambda r: r["added"])
    info: dict = dict(changed=sum(r["added"] > 0 for r in rows), peak_day=peak["day"],
                peak_usd=peak["added_usd"], peak_rows=peak["new_rows"],
                fewer_gaps=sum(r["from_cash"] > 0 for r in rows))
    for k in ("added", "from_common", "from_cash", "equity_l1", "with_cash_l1"):
        total = sum((r[k] for r in rows), Q())
        info["mean_" + k] = fmt(total / len(rows), 10)
        info["mean_" + k + "_usd"] = fmt(total * USD / len(rows), 2)
        info["sum_" + k + "_usd"] = fmt(total * USD, 2)
    return info


def summarize(dates, fields, weights):
    counts = {k: sum(row[k] for row in dates) for k in dates[0]
              if k != "day" and not k.startswith("cash_")}
    return {
        "signals": len(dates), "first": dates[0]["day"], "last": dates[-1]["day"],
        "memberships": counts,
        "enough_keys_days": sum(d["gap_keys"] == 0 for d in dates),
        "small_full": {k: sum(d[k] for d in dates if d["gap_full"]) for k in (
            "members", "no_key", "no_key_8", "no_key_11", "full", "fill", "core", "restored")},
        "restored_pct": fmt(Q(100 * counts["restored"], counts["core"] - counts["full"]), 4)
                        if counts["core"] > counts["full"] else "UNKNOWN",
        "enough_days": {mode: sum(d[mode] >= 8 for d in dates) for mode in MODES},
        "empty_days": {mode: sum(not d[mode] for d in dates) for mode in MODES},
        "fields": {f: summarize_field([r for r in fields if r["field"] == f]) for f in AUX},
        "weights": {x + "_to_" + y: summarize_weights(
            [w for w in weights if w["before"] == x and w["after"] == y]) for x, y in PAIRS},
        "unit_usd": USD, "historical_availability": "UNKNOWN",
        "real_missing_error": "UNKNOWN", "market_admission": "STOP",
        "training": 0, "market_years_traversed": 0,
    }
