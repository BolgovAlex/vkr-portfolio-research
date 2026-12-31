"""Парные месячные контрасты без переноса измененных позиций"""

from dataclasses import dataclass
from math import fsum, log1p

import numpy as np

from r136 import feed
from r136.results.sol_2.api import Invalid, mark, package


CONTROLS = ("full", "history", "half", "floor")
METRICS = ("growth", "turnover", "fee_saved", "price", "multiplier")
COUNTS = {"STRICT": 270, "LATE": 30}
BLOCKS = (6, 3, 12)
REPEATS = 10_000
SEED = 1729
BP = 10_000
DELTA = log1p(0.005) / 12


@dataclass(frozen=True)
class Month:
    end: str
    ready: bool
    active: bool
    disagreement: bool
    near_boundary: bool
    outcomes: dict
    contrasts: dict
    largest: dict

    def comparable(self):
        return all(v["growth"] is not None for v in self.outcomes.values())


def plan(s):
    if s["t"] != feed.BASE:
        raise Invalid("RATE")
    packages = {name: package(s, name) for name in feed.RULES}
    optional = 2 * min(s["P"], s["N"])
    active = s["ready"] and optional > 0
    disagreement = active and ((s["dh"] > 0) != (s["db"] > 0))
    near_boundary = active and (optional <= feed.TOL or min(abs(s["dh"]), abs(s["db"])) <= feed.TOL)
    return packages, active, disagreement, near_boundary


def measure(s, prepared, actual):
    packages, active, disagreement, near_boundary = prepared
    outcomes = {name: mark(data, actual) for name, data in packages.items()}
    for name, (weights, _, fee) in packages.items():
        result = outcomes[name]["multiplier"]
        if result is None:
            continue
        cash = fsum((1, -fee, -fsum(weights)))
        equity = fsum(w * (1 + r) for w, r in zip(weights, actual, strict=True) if w > 0)
        if abs(fsum((cash, equity, -result))) > feed.TOL:
            raise Invalid("DIRECT_ACCOUNT")

    left = outcomes["robust"]
    contrasts = {}
    for name in CONTROLS:
        right = outcomes[name]
        turn = fsum((left["turnover"], -right["turnover"]))
        saved = -s["t"] * turn
        price = combined = change = None
        if left["multiplier"] is not None and right["multiplier"] is not None:
            rw, cw = packages["robust"][0], packages[name][0]
            price = fsum((a - b) * r for a, b, r in zip(rw, cw, actual, strict=True) if a != b)
            combined = fsum((saved, price))
            change = log1p(combined / right["multiplier"])
            if (
                abs(fsum((left["multiplier"], -right["multiplier"], -combined))) > feed.TOL
                or abs(fsum((left["growth"], -right["growth"], -change))) > feed.TOL
            ):
                raise Invalid("PAIR_IDENTITY")
        contrasts[name] = dict(growth=change, turnover=turn, fee_saved=saved, price=price, multiplier=combined)
    largest = {name: float(max(weights, default=0) / (1 - fee)) for name, (weights, _, fee) in packages.items()}
    return Month(s["end"], s["ready"], active, disagreement, near_boundary, outcomes, contrasts, largest)


def read(root):
    rows = []
    previous_end = ""
    try:
        for s, prepared, actual in feed.walk(root, plan):
            if s["end"] <= previous_end:
                raise Invalid("CALENDAR_ORDER")
            rows.append(measure(s, prepared, actual))
            previous_end = s["end"]
    except Invalid as error:
        return rows, error.args[0]
    except (ValueError, KeyError, TypeError, ArithmeticError, RuntimeError, OSError) as error:
        return rows, f"FEED_{type(error).__name__.upper()}"
    actual_counts = (sum(r.end <= feed.STRICT_END for r in rows), sum(r.end > feed.STRICT_END for r in rows))
    return rows, None if actual_counts == tuple(COUNTS.values()) else "CALENDAR_COUNT"


def band(mean):
    if mean is None:
        return "UNKNOWN"
    return "POSITIVE" if mean > 0 else "NEGATIVE" if mean < 0 else "ZERO"


def count_material(values):
    # Допуск используется только для раскрытия, вычисления сохраняют малые значения
    return sum(abs(value) > feed.TOL for value in values)


def tiny(values):
    return any(values) and count_material(values) < 5


def safe_names(vectors):
    """Не раскрывать слабо поддержанный итог или разность двух итогов"""
    kept = []
    for name, vector in vectors.items():
        if count_material(vector) >= 5 and not any(
            tiny([a - b for a, b in zip(vector, vectors[other], strict=True)]) for other in kept
        ):
            kept.append(name)
    return set(kept)


def tail_vector(values):
    """Вклад каждой даты в среднее ровно нижних 5% распределения"""
    n = len(values)
    weights = [0.0] * n
    whole, part = divmod(n, 20)
    ordered = sorted(range(n), key=values.__getitem__)
    for index in ordered[:whole]:
        weights[index] = 20 * values[index] / n
    if part:
        index = ordered[whole]
        weights[index] = part * values[index] / n
    return weights


def rule_totals(rows):
    order = ("robust", *CONTROLS)
    values = {metric: {name: [r.outcomes[name][metric] for r in rows] for name in order}
              for metric in ("growth", "turnover", "fee")}
    values["largest"] = {name: [r.largest[name] for r in rows] for name in order}
    values["tail"] = {name: tail_vector(values["growth"][name]) for name in order}
    safe = {metric: safe_names(vectors) for metric, vectors in values.items()}
    safe["turnover"] = safe["fee"] = safe["turnover"] & safe["fee"]
    for name in order:
        row = dict(rule=name, comparable=len(rows), nonpositive=sum(v <= 0 for v in values["growth"][name]))
        for metric in ("growth", "turnover", "fee", "largest", "tail"):
            total = None
            if name in safe[metric]:
                total = BP * fsum(values[metric][name]) / (1 if metric == "tail" else len(rows))
            row[f"{metric}_bps"] = total
        yield row


def contrasts(rows, complete):
    """Общая строгая поддержка всех пяти пакетов"""
    by_name = {}
    groups = {
        "ALL": list(range(len(complete))),
        "ACTIVE": [i for i, row in enumerate(complete) if row.active],
        "DISAGREE": [i for i, row in enumerate(complete) if row.disagreement],
    }
    active_agree = [i for i, row in enumerate(complete) if row.active and not row.disagreement]
    inactive = [i for i, row in enumerate(complete) if not row.active]
    atoms = (groups["DISAGREE"], active_agree, inactive)
    for metric in METRICS:
        vectors = {name: [row.contrasts[name][metric] for row in complete] for name in CONTROLS}
        safe = safe_names(vectors)
        by_name[metric] = (vectors, safe)
    for name in CONTROLS:
        paired = sum(row.contrasts[name]["growth"] is not None for row in rows)
        for group, indexes in groups.items():
            selected = {metric: [vectors[name][i] for i in indexes] for metric, (vectors, _) in by_name.items()}
            public = {}
            for metric, (vectors, safe) in by_name.items():
                vector = vectors[name]
                totals = group == "ALL"
                if not totals and name in safe:
                    # Иначе из общего итога и вложенных подгрупп выделяется малый остаток
                    related = [vector] + [
                        [a - b for a, b in zip(vector, vectors[other], strict=True)]
                        for other in CONTROLS if other != name and other in safe
                    ]
                    totals = not any(tiny([series[i] for i in cell]) for series in related for cell in atoms)
                public[metric] = name in safe and totals and count_material(selected[metric]) >= 5
            public["turnover"] = public["fee_saved"] = public["turnover"] and public["fee_saved"]
            public["multiplier"] &= all(public[m] or not any(selected[m]) for m in ("fee_saved", "price"))
            for metric, values in selected.items():
                visible = public[metric]
                yield dict(
                    period="STRICT", group=group, control=name, metric=metric, common_pairs=len(indexes),
                    comparable_pairs=paired if group == "ALL" else None,
                    unavailable_pairs=len(rows) - paired if group == "ALL" else None,
                    nonzero=sum(v != 0 for v in values),
                    mean_bps=BP * fsum(values) / len(values) if visible else None,
                    contribution_bps=BP * fsum(values) / len(complete) if visible and group == "DISAGREE" else None,
                    status="OK" if visible else "WITHHELD" if values else "UNKNOWN",
                )


def late_counts(rows):
    # Позднее окно не имеет общей числовой суммы с первичным
    for name in CONTROLS:
        paired = [r.contrasts[name] for r in rows if r.contrasts[name]["growth"] is not None]
        for metric in METRICS:
            values = [r[metric] for r in paired]
            yield dict(period="LATE", control=name, metric=metric, comparable_pairs=len(paired),
                       unavailable_pairs=len(rows) - len(paired), nonzero=sum(v != 0 for v in values),
                       sign="WITHHELD" if tiny(values) else band(fsum(values) if values else None))


def repeat_known_totals(rows):
    """Если дополнение нулевое, среднее подгруппы повторяет уже открытый итог"""
    totals = {(r["control"], r["metric"]): r for r in rows if r["group"] == "ALL"}
    for row in rows:
        if row["group"] == "ALL" or row["status"] != "WITHHELD":
            continue
        total = totals[row["control"], row["metric"]]
        if total["status"] == "OK" and total["nonzero"] == row["nonzero"] and row["common_pairs"] >= 5:
            row["mean_bps"] = total["mean_bps"] * total["common_pairs"] / row["common_pairs"]
            if row["group"] == "DISAGREE":
                row["contribution_bps"] = total["mean_bps"]
            row["status"] = "OK"


def circular(n, length):
    starts = np.random.default_rng(SEED).integers(0, n, size=(REPEATS, (n + length - 1) // length))
    return ((starts[:, :, None] + np.arange(length)) % n).reshape(REPEATS, -1)[:, :n]


def interval(values, draws):
    mask = np.array([v is not None for v in values])
    data = np.array([0.0 if v is None else v for v in values], dtype=np.float64)
    count = mask[draws].sum(axis=1)
    kept = count > 0
    if not kept.any():
        return None, None, 0
    sums = data[draws].sum(axis=1)
    lo, hi = np.quantile(sums[kept] / count[kept], (0.025, 0.975), method="linear")
    return float(lo), float(hi), int(kept.sum())


def intervals(rows, public):
    keys = [(name, metric) for name in CONTROLS for metric in ("growth", "turnover")]
    series = {(name, metric): [r.contrasts[name][metric] if r.comparable() else None for r in rows]
              for name, metric in keys}
    for length in BLOCKS:
        draws = circular(len(rows), length) if len(rows) == COUNTS["STRICT"] else None
        for name, metric in keys:
            values = series[name, metric]
            n = sum(v is not None for v in values)
            lo = hi = None
            used = 0
            if draws is not None and n:
                lo, hi, used = interval(values, draws)
            publish = used and (name, metric) in public
            yield dict(control=name, metric=metric, block_months=length, calendar_months=COUNTS["STRICT"],
                       pairs=n, effective_repeats=used, lower_bps=BP * lo if publish else None,
                       upper_bps=BP * hi if publish else None,
                       status="OK" if publish else "WITHHELD" if used else "UNKNOWN",
                       _lower=lo)


def verdict(strict, ci, complete):
    """Пороги в натуральных логарифмах, решение по неокругленным величинам"""
    unknown = dict(advance="UNKNOWN", ml_vs_history="UNKNOWN", ml_vs_half="UNKNOWN", ml="UNKNOWN")
    if not complete:
        return unknown
    lower = {r["control"]: r["_lower"] for r in ci if r["metric"] == "growth" and r["block_months"] == 6}
    if any(v is None for v in lower.values()):
        return unknown
    turn = fsum(row.contrasts["full"]["turnover"] for row in strict) / len(strict)
    advanced = turn < 0 and lower["full"] > -DELTA
    positive = {
        name: fsum(row.contrasts[name]["growth"] for row in strict) / len(strict) >= DELTA and lower[name] > 0
        for name in ("history", "half")
    }
    return dict(advance="PASS" if advanced else "REJECT",
                ml_vs_history="PASS" if positive["history"] else "REJECT",
                ml_vs_half="PASS" if positive["half"] else "REJECT",
                ml="PASS" if all(positive.values()) else "REJECT")
