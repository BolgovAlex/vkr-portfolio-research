"""В публикацию попадают счетчики, направления и сводные метрики"""

from collections import Counter
from math import fsum

from r131 import feed
from r131.results.astra import evaluate


def fmt(x):
    return f"{float(x):.10f}"


def direction(x):
    return "BETTER" if x < 0 else "WORSE" if x > 0 else "EQUAL"


def accuracy(scores):
    records = []
    for mode in ("MONTH", "ROW"):
        means = evaluate.average(scores, monthly=mode == "MONTH")
        if means is None:
            continue
        losses, hit = means
        for i, level in enumerate(evaluate.LEVELS):
            h, b = losses[:, i] * 10000
            a, z = hit[:, i]
            records.append(dict(weight=mode, q=int(100*level), h_bp=fmt(h), b_bp=fmt(b),
                                delta_bp=fmt(b-h), h_hit=fmt(a), b_hit=fmt(z),
                                hit_delta_bp=fmt(10000*(z-a)),
                                h_gap_bp=fmt(10000*(a-level)), b_gap_bp=fmt(10000*(z-level))))
        h, b = losses.mean(axis=1) * 10000
        records.append(dict(weight=mode, q="MEAN", h_bp=fmt(h), b_bp=fmt(b),
                            delta_bp=fmt(b-h), h_hit="NA", b_hit="NA", hit_delta_bp="NA",
                            h_gap_bp="NA", b_gap_bp="NA"))
    return records


def by_year(dates, scores):
    rows = []
    for year in sorted({d["end"][:4] for d in dates}):
        days = [d for d in dates if d["end"][:4] == year]
        active = [r for r in scores if r[0] == year]
        known = sum(r[1] for r in active)
        record: dict = dict(year=year, signals=len(days), predicted=sum(d["predicted"] for d in days),
                      observed_months=len(active), known=known,
                      missing=sum(d["missing"] for d in days))
        # Никаких численных результатов по годам или одиночным ответам
        labels = ("q05", "q50", "q95", "mean")
        means = evaluate.average(active)
        if means is None or known < 2:
            record.update(dict.fromkeys(labels, "UNKNOWN"))
        else:
            delta = means[0, 1] - means[0, 0]
            record.update(zip(labels, map(direction, [*delta, delta.mean()]), strict=True))
        rows.append(record)
    return rows


def build(dates, forecasts, errors, scores):
    from r131.results.astra.chapter import section
    models = [r for _, r in forecasts if r is not None]
    skipped = [r for r in dates if r["status"] == "INELIGIBLE"]
    known = sum(d["known"] for d in dates)
    positions = sum(d["predicted"] for d in dates)
    missing = sum(d["missing"] for d in dates)
    count = len(models)
    annual = by_year(dates, scores)
    s: dict = dict(scope="US_INDEX_DEVELOPMENT", status="STOP" if errors or not scores else "OK",
             first=dates[0]["day"], last=dates[-1]["day"], signals=len(dates),
             ineligible=len(skipped), ineligible_candidates=sum(r["size"] for r in skipped),
             admitted=len(dates)-len(skipped), predicted_months=count,
             predicted_positions=positions, known_positions=known, missing_positions=missing,
             invalid_response_positions=positions-known-missing,
             rejected_forecast_positions=sum(r["size"] for r in dates if r["status"] == "STOP"),
             evaluated_months=len(scores), label_version_switch="2021-11",
             training_rows=sum(r["rows"] for r in dates),
             upstream_rejected_rows="UNKNOWN", dropped_within_valid_blocks=0,
             models_complete=count * len(feed.LEVELS), split_count=sum(sum(x["splits"]) for x in models),
             distinct_cuts_below_minimum=sum(x["refused"] for x in models),
             full_depth_models=sum(x["splits"].count(8) for x in models),
             crossed_rows=sum(x["crossed"] for x in models),
             adjacent_crossings=sum(x["adjacent"] for x in models),
             rows_below_floor=sum(x["clipped"] for x in models),
             statuses=dict(Counter(r["status"] for r in dates)), errors=errors,
             actual_publication_time="UNKNOWN", trading="STOP", solver_calls=0)
    if positions:
        s.update(crossing_rate=fmt(s["crossed_rows"]/positions),
                 adjacent_rate=fmt(s["adjacent_crossings"]/(8*positions)),
                 missing_rate=fmt(missing/positions))
    if count >= 2:
        s["basket"] = {}
        for j, name in enumerate(("mean", "minimum", "q05")):
            h, b = [fsum(x["basket"][k, j] for x in models) * 10000/count for k in (0, 1)]
            s["basket"][name] = dict(h_bp=fmt(h), b_bp=fmt(b), delta_bp=fmt(b-h))
    s["accuracy"] = accuracy(scores) if known >= 2 else []
    s["years"] = {key: dict(Counter(r[key] for r in annual))
                  for key in ("q05", "q50", "q95", "mean")}
    tables = dict(signals=dates, years=annual, accuracy=s["accuracy"], stops=errors)
    return s, tables, section(s, annual)
