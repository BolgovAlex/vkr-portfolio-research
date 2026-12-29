"""Парные ошибки, веса дат и исключение целых групп"""

from collections import Counter, defaultdict
from fractions import Fraction as Q

from panel import METHODS, key


def day(row):
    return key(row)[:3]


def sign(value):
    return int(value > 0) - int(value < 0)


def weights(rows, weighting):
    if weighting == "KEY":
        return [Q(1, len(rows))] * len(rows)
    counts = Counter(map(day, rows))
    return [Q(1, len(counts) * counts[day(r)]) for r in rows]


def p95(values, mass):
    cumulative = Q()
    for value, w in sorted(zip(values, mass, strict=True)):
        cumulative += w
        if cumulative >= Q(19, 20):
            return value
    raise ValueError("Incomplete mass")


def statistics(rows, weighting, prefix=""):
    mass = weights(rows, weighting)
    before = [r[prefix + "absolute_bp"] for r in rows]
    after = [r[prefix + "adjusted_absolute_bp"] for r in rows]
    wins = [a > b for a, b in zip(before, after)]
    ties = sum(a == b for a, b in zip(before, after))
    original = sum(w * a for w, a in zip(mass, before))
    adjusted = sum(w * a for w, a in zip(mass, after))
    return dict(n=len(rows), dates=len(set(map(day, rows))),
                securities=len({r["security_id"] for r in rows}),
                wins=sum(wins), ties=ties, losses=len(rows) - sum(wins) - ties,
                win_share=sum((w for w, win in zip(mass, wins) if win), Q()),
                mean_bp=original, adjusted_mean_bp=adjusted, mean_gain_bp=original - adjusted,
                p95_bp=p95(before, mass), adjusted_p95_bp=p95(after, mass))


def splits(rows, prefix=""):
    valid = [r for r in rows if r[prefix + "gain_bp"] is not None]
    support = defaultdict(set)
    for r in valid:
        support[key(r)].add(r["method"])
    common = {k for k, methods in support.items() if methods == set(METHODS)}
    for year in ("2019", "2021", "ALL"):
        for sample in ("COMMON", "PAIR"):
            for method in METHODS:
                group = [r for r in valid if (year == "ALL" or year == r["year"])
                         and (sample == "PAIR" or key(r) in common) and r["method"] == method]
                yield dict(year=year, sample=sample, method=method), group


def exclusions(rows, group, full):
    """Пересчитываем число дат и веса внутри каждой затронутой даты"""
    counts = Counter(map(day, rows))
    amounts = defaultdict(Q)
    removed = {"DATE": defaultdict(list), "SECURITY": defaultdict(list)}
    for row in rows:
        d = day(row)
        gain = row["gain_bp"]
        amounts[d] += gain
        removed["DATE"][d[2]].append((d, gain))
        removed["SECURITY"][row["security_id"]].append((d, gain))
    total = sum(amounts.values())
    daily = sum(value / counts[d] for d, value in amounts.items())
    if total / len(rows) != full["KEY"] or daily / len(counts) != full["DATE"]:
        raise ArithmeticError("Gain mismatch")
    for dimension, clusters in removed.items():
        for label, lost in sorted(clusters.items()):
            left = len(rows) - len(lost)
            if not left:
                raise ValueError("No observations after omission")
            changes = defaultdict(Q)
            sizes = Counter()
            for d, gain in lost:
                changes[d] += gain
                sizes[d] += 1
            date_sum, dates = daily, len(counts)
            for d, reduction in changes.items():
                date_sum -= amounts[d] / counts[d]
                remaining = counts[d] - sizes[d]
                if remaining:
                    date_sum += (amounts[d] - reduction) / remaining
                else:
                    dates -= 1
            means = {"KEY": (total - sum(changes.values())) / left, "DATE": date_sum / dates}
            for weighting, value in means.items():
                yield group | dict(weighting=weighting, omit=dimension, omitted=label,
                                   n=left, dates=dates, mean_gain_bp=value,
                                   full_sign=sign(full[weighting]), sign=sign(value),
                                   sign_changed=int(sign(full[weighting]) != sign(value)))


def analyze(panel):
    scores, omitted, ranges = [], [], []
    for group, rows in splits(panel):
        full = {}
        for weighting in ("DATE", "KEY"):
            metrics = statistics(rows, weighting)
            full[weighting] = metrics["mean_gain_bp"]
            scores.append(group | dict(weighting=weighting) | metrics)
        trials = list(exclusions(rows, group, full))
        for weighting in ("DATE", "KEY"):
            for dimension in ("DATE", "SECURITY"):
                selected = [r for r in trials if r["weighting"] == weighting and r["omit"] == dimension]
                omitted.extend(selected)
                low = min(selected, key=lambda r: r["mean_gain_bp"])
                high = max(selected, key=lambda r: r["mean_gain_bp"])
                ranges.append(group | dict(
                    weighting=weighting, omit=dimension, groups=len(selected),
                    full_gain_bp=full[weighting], min_gain_bp=low["mean_gain_bp"],
                    min_at=low["omitted"], max_gain_bp=high["mean_gain_bp"],
                    max_at=high["omitted"], changes=sum(r["sign_changed"] == 1 for r in selected),
                    zeros=sum(r["sign"] == 0 for r in selected)))
    return scores, ranges, omitted


def cta_statistics(rows):
    for group, selected in splits(rows, "cta_"):
        if selected:
            yield group | dict(status="OK", reason="") | statistics(selected, "KEY", "cta_")
        else:
            yield group | dict(status="UNKNOWN", reason="NO_CTA_PAIR", n=0)
