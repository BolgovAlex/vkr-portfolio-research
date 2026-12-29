"""Горизонты, календарные разрывы и состав обучения до и после каждого условия"""

from collections import Counter
from decimal import Decimal
from fractions import Fraction as Q

from archive import EDGES, STAGES, month


def percent(n, d=1):
    if not d:
        return ""
    ratio = Q(n, d)
    return format(Decimal(100 * ratio.numerator) / Decimal(ratio.denominator), ".8f")


def dates(rows, selected, report):
    good = [r for r in rows if r["signal"] in selected and report[r["signal"]]["ready"] == 1]
    years = Counter(r["return_month"][:4] for r in good)
    active = {r["signal"] for r in good}
    streak = longest = 0
    start = end = ""
    for i, row in enumerate(rows):
        streak = streak + 1 if row["signal"] in active else 0
        if streak > longest:
            longest = streak
            start = rows[i + 1 - streak]["signal"]
            end = row["signal"]
    return dict(ready=len(good), first=good[0]["signal"] if good else "",
                last=good[-1]["signal"] if good else "",
                longest=longest, longest_first=start, longest_last=end,
                trailing=streak, full_years=sum(n == 12 for n in years.values()),
                cut1996_ready=sum(month(r["signal"], -61) >= "1996-01" for r in good))


def aggregate(past, multiplicity):
    counts = Counter()
    for m, n in multiplicity.items():
        counts.update({k: v * n for k, v in past[m][1].items()})
    return counts


def loss(counts):
    p, basic, member, same, strict = (counts[k] for k in STAGES)
    removed = p - strict
    return dict(p=p, basic=basic, member=member, same=same, strict=strict, removed=removed,
                no_adj=p - basic, no_adj_and_exit=counts["no_adj_and_exit"],
                exit=basic - member, end_source=member - same,
                history_source=same - strict, no_adj_pct=percent(p - basic, removed),
                exit_pct=percent(basic - member, removed),
                source_pct=percent(member - strict, removed),
                exit_of_basic_loss_pct=percent(basic - member, basic - strict),
                source_of_basic_loss_pct=percent(member - strict, basic - strict),
                removed_pct=percent(removed, p))


def shifts(counts, past, weights):
    for stage in STAGES:
        rec: dict[str, int | str] = {"stage": stage, "retained": counts[stage]}
        for g in EDGES:
            before, after = counts["p_" + g], counts[stage + "_" + g]
            original = Q(before, counts["p"])
            share = Q(after, counts[stage])
            rec.update({f"n{g}": after, f"share{g}_pct": percent(share),
                        f"change{g}_pp": percent(share - original),
                        f"loss{g}_pct": percent(before - after, before)})
        gap = Q(counts[stage + "_1"], counts["p_1"]) - Q(counts[stage + "_5"], counts["p_5"])
        rec["loss5_minus_loss1_pp"] = percent(gap)
        # Отдельная проверка с равным весом месяца, без перевзвешивания по ширине
        terms, denominator = Q(0), 0
        for m, n in weights.items():
            r = past[m][1]
            if r["p_1"] and r["p_5"]:
                delta = Q(r[stage + "_1"], r["p_1"]) - Q(r[stage + "_5"], r["p_5"])
                terms += delta * n
                denominator += n
        rec["common_months"] = denominator
        rec["monthly_gap_pp"] = percent(terms, denominator)
        yield rec


def analyze(axis, details, past):
    by_stage = {k: {r["signal"]: r for r in details if r["stage"] == k} for k in STAGES[1:]}
    windows, losses, changes = [], [], []
    for years in (25, 35, 40, 50):
        rows = axis[-12 * years:]
        for scope in ("all", "full_mask"):
            sample = [r for r in rows if scope == "all" or r["full_mask"] == "1"]
            selected = {r["signal"] for r in sample}
            known = [r for r in sample if r["h60"] != ""]
            p, total = (sum(int(r[k]) for r in sample) for k in ("p", "rows"))
            h60 = sum(int(r["h60"]) for r in known)
            meta = dict(years=years, scope=scope)
            for k, lookup in by_stage.items():
                narrow = [lookup[r["signal"]] for r in known]
                n, day = min((r["minimum"], r["narrowest"]) for r in narrow)
                gaps = [r["signal"] for r in narrow if r["ready"] == 0]
                windows.append(dict(**meta, stage=k, required=len(rows), eligible=len(sample),
                                    outside=len(rows) - len(sample), unknown=len(sample) - len(known),
                                    thin=len(gaps), first_thin=gaps[0] if gaps else "",
                                    last_thin=gaps[-1] if gaps else "", rows=total, p=p, h60=h60,
                                    p_pct=percent(p, total), h60_rows=sum(int(r["rows"]) for r in known),
                                    h60_pct=percent(h60, sum(int(r["rows"]) for r in known)),
                                    minimum=n, narrowest=day, **dates(rows, selected, lookup)))
            used = Counter(month(r["signal"], delta) for r in known for delta in range(-61, -1))
            for weighting, weights in (("origin", dict.fromkeys(used, 1)), ("window", used)):
                counts = aggregate(past, weights)
                base = dict(**meta, weighting=weighting, first=min(weights), last=max(weights),
                            origins=len(weights), uses=sum(weights.values()))
                losses.append(dict(**base, **loss(counts)))
                changes.extend(dict(**base, **item) for item in shifts(counts, past, weights))
    return windows, losses, changes


def origins(calendar, past):
    for m, (end, counts) in sorted(past.items()):
        groups = {k + "_" + g: counts[k + "_" + g] for k in STAGES for g in EDGES}
        yield dict(signal=calendar[m]["signal"], end=end, mask1990=calendar[m]["mask1990"],
                   **loss(counts), **groups)
