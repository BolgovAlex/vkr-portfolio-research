"""Воспроизводимый опыт PEERS на выданных проекциях R86."""

from collections import Counter
import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import panel
from peers import median
import scores
from chapter import section


def fmt(value, digits=6):
    if value is None:
        return ""
    if not isinstance(value, Q):
        return str(value)
    unit = 10 ** digits
    n = round(value * unit)
    return f"{'-' if n < 0 else ''}{abs(n)//unit}.{abs(n)%unit:0{digits}d}"


def write_csv(out, name, rows):
    iterator = iter(rows)
    first = next(iterator)
    with (out / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(first), lineterminator="\n")
        writer.writeheader()
        writer.writerow({k: fmt(v) for k, v in first.items()})
        for row in iterator:
            writer.writerow({k: fmt(v) for k, v in row.items()})


def key_fields(key) -> dict:
    return dict(zip(panel.KEY, key, strict=True))


def estimate_row(key, forecast):
    result = forecast.result
    return dict(key_fields(key), method="PEERS", estimate_cents=result.cents,
                reason=result.reason, previous_date=forecast.previous_date, prev_cents=result.anchor,
                donors=len(result.donors), median_ratio=fmt(result.middle, 12),
                ordinal=forecast.ordinal, donor_ordinals=forecast.donor_ordinals)


def gap_rows(predictions, gaps):
    for k, gap in gaps.items():
        pred = predictions[k]
        yield dict(estimate_row(k, pred), **gap, donor_ids=" ".join(pred.result.donors))


def error_rows(masks):
    for m in masks:
        row: dict = dict(key_fields(m.key), event=int(m.event))
        for name in scores.METHODS:
            row[name.lower() + "_bp"] = m.errors.get(name)
        for base in ("PREV", "MEAN5"):
            gain = None
            if base in m.errors and "PEERS" in m.errors:
                gain = abs(m.errors[base]) - abs(m.errors["PEERS"])
            row["gain_vs_" + base.lower() + "_bp"] = gain
        yield row


def exclusion(masks, predictions, truth):
    """Только после оценивания показываем сдвиг медианы при нарушении маски."""
    counts = Counter()
    examples = {}
    for mask in masks:
        k = mask.key
        target = predictions[k]
        result = target.result
        if not target.ordinal or result.cents is None:
            continue
        x = []
        for code in result.donors:
            key = k[:3] + (code,)
            x.append(Q(int(truth[key]["cents"]), predictions[key].result.anchor))
        x.sort()
        n = len(x)
        center = n // 2
        actual = Q(int(truth[k]["cents"]), result.anchor)
        contaminated = median(x + [actual])
        left, right = x[center-1], x[center + n % 2]
        clipped = max(left, min(right, actual))
        identity = (x[center]+clipped)/2 if n % 2 else clipped
        panel.require(contaminated == identity and median(x) == result.middle, k, "MEDIAN_IDENTITY")
        panel.require(abs(contaminated-actual) <= abs(result.middle-actual), k, "INCLUSION_BIAS")
        parity = "ODD" if n % 2 else "EVEN"
        counts[parity] += 1
        if contaminated != result.middle:
            counts[parity + "_changed"] += 1
            if parity not in examples:
                examples[parity] = dict(key_fields(k), parity=parity, donors=n,
                    prev_cents=result.anchor, truth_cents=truth[k]["cents"],
                    target_ratio=fmt(actual, 12), left_ratio=fmt(left, 12), right_ratio=fmt(right, 12),
                    with_target_ratio=fmt(contaminated, 12), without_target_ratio=fmt(result.middle, 12),
                    estimate_cents=result.cents)
    return dict(counts), sorted(examples.values(), key=lambda r: tuple(r[k] for k in panel.KEY))


def overview(predictions, masks, gaps):
    rows = []
    for year in (*panel.YEARS, "BOTH"):
        for group, source in (
            ("ALL", predictions), ("KNOWN", [m.key for m in masks]),
            ("GAPS", gaps), ("FOCUS", [k for k, g in gaps.items() if g["focus"] == "1"]),
            ("GAP_EVENT", [k for k, g in gaps.items() if g["event"]]),
            ("GAP_NO_EVENT", [k for k, g in gaps.items() if not g["event"]]),
        ):
            results = [predictions[k].result for k in source if year == "BOTH" or k[0] == year]
            n = len(results)
            available = sum(r.cents is not None for r in results)
            rows.append(dict(year=year, sample=group, keys=n, available=available,
                             unavailable=n-available, no_prev=sum(r.anchor is None for r in results),
                             few_donors=sum(r.middle is None for r in results),
                             min_donors=min(len(r.donors) for r in results),
                             max_donors=max(len(r.donors) for r in results)))
    return sorted(rows, key=lambda r: (r["year"], r["sample"]))


def run(root, out):
    panel.verify(root)
    base = root / panel.REVIEWS
    predictions, truth = panel.forecasts(base)
    masks, gaps = panel.labels(base, predictions, truth)
    event_days = {k[:3] for k, r in truth.items() if int(r["event_rows"])}
    errors, comparisons, dates = scores.statistics(masks, event_days)
    scores.baseline_check(errors, panel.read(base / "r86/baseline/errors.csv"), fmt)
    counts, examples = exclusion(masks, predictions, truth)
    overview_rows = overview(predictions, masks, gaps)
    for group in (errors, comparisons):
        group.sort(key=lambda r: (r["year"], r["sample"], r["scope"], r.get("method", r.get("baseline"))))
    summary = dict(status="OK", stops=0, base_sha=panel.BASE, manifest_sha256=panel.MANIFEST,
                   method="PEERS", sessions=len({k[:3] for k in predictions}), years=list(panel.YEARS),
                   masked=len(masks), event_keys=sum(m.event for m in masks), event_sessions=len(event_days),
                   coverage=overview_rows, exclusion=counts,
                   gap_fact="UNKNOWN", use="DIAGNOSTIC_ONLY", market_runs=0, new_extractions=0,
                   unknown_model=sum(p.result.cents is None for p in predictions.values()),
                   gain_definition="MAE(baseline) - MAE(PEERS), bp",
                   pairs=[p for p in comparisons if p["sample"] in ("ALL", "EVENT") and p["scope"] != "ALL_THREE"])
    gaps_list = list(gap_rows(predictions, gaps))
    focus = [row for row in gaps_list if row["focus"] == "1"]
    worst = max((m for m in masks if "PEERS" in m.errors), key=lambda m: abs(m.errors["PEERS"]))
    text = section(summary, errors, comparisons, dates, examples, focus, worst)
    write_csv(out, "estimates.csv", (estimate_row(k, predictions[k]) for k in sorted(predictions)))
    write_csv(out, "gaps.csv", gaps_list)
    write_csv(out, "focus.csv", focus)
    write_csv(out, "residuals.csv", error_rows(masks))
    write_csv(out, "errors.csv", errors)
    write_csv(out, "comparisons.csv", comparisons)
    write_csv(out, "dates.csv", dates)
    write_csv(out, "coverage.csv", overview_rows)
    write_csv(out, "exclusion.csv", examples)
    (out / "section.md").write_text(text, encoding="utf-8")
    return summary


def build(root, out):
    out.mkdir(exist_ok=False)
    try:
        summary = run(root, out)
    except panel.Stop as exc:
        summary = dict(status="STOP", key=exc.key, reason=exc.reason, base_sha=panel.BASE,
                       gap_fact="UNKNOWN", market_runs=0, new_extractions=0)
    except FileNotFoundError as exc:
        summary = dict(status="STOP", key=Path(exc.filename).name, reason="INPUT_ABSENT",
                       base_sha=panel.BASE, gap_fact="UNKNOWN", market_runs=0, new_extractions=0)
    (out / "summary.json").write_text(json.dumps(summary, default=fmt, sort_keys=True,
        allow_nan=False, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary["status"]


if __name__ == "__main__":
    if len(sys.argv) != 3 or not Path(sys.argv[2]).is_absolute():
        raise SystemExit("run.py ROOT NEW_ABSOLUTE_DIRECTORY")
    status = build(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    print(status)
    raise SystemExit(0 if status == "OK" else 2)
