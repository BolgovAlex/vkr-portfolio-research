"""Полные годы, CORE и части по точно зафиксированному исполненному номиналу"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from cost import AXES, PAIRS, bp, crossing, decimal, equality_line, leader_regimes, q, sign
from data import MANIFEST, MODELS, SOURCE_SHA, SUBMISSIONS, WINDOWS, WINDOW_ORDER, YEARS, flow, load
from report import section


def diff(left, right):
    return left - right if left is not None and right is not None else None


def scope(year, label, dates):
    return {"year": year, "window": label, "start": dates[0], "end": dates[1]}


def pair_status(left, right):
    failures = [r for r in (left, right) if r.status == "STOP" or r.book is None]
    if not failures:
        return "OK", ""
    status = "STOP" if any(r.status == "STOP" for r in failures) else "UNKNOWN"
    return status, "|".join(f"{r.window.model}/{r.reason or 'COST_BASIS_UNAVAILABLE'}" for r in failures)


def profit_gap(left, right):
    return diff(diff(left.window.final, left.window.initial), diff(right.window.final, right.window.initial))


def panel_row(base, left, right, status, reason):
    c = crossing(left.book, right.book) if left.book is not None and right.book is not None else None
    gap = diff(left.window.growth, right.window.growth)
    return {
        **base, "status": status,
        "turnover_left_q": q(left.ratio(left.total)), "turnover_right_q": q(right.ratio(right.total)),
        "missing_left": left.window.missing, "missing_right": right.window.missing,
        "cost_case": c.case if c is not None else status, "crossing_q": q(c.crossing) if c else "",
        "reason": reason, "initial_left_usd": q(left.window.initial), "initial_right_usd": q(right.window.initial),
        "growth_left_q": q(left.window.growth), "growth_right_q": q(right.window.growth), "growth_gap_q": q(gap),
        "sign_at_zero": sign(gap),
        "buy_turnover_left_q": q(left.ratio(left.buy.nominal)), "buy_turnover_right_q": q(right.ratio(right.buy.nominal)),
        "sell_turnover_left_q": q(left.ratio(left.sell.nominal)), "sell_turnover_right_q": q(right.ratio(right.sell.nominal)),
        "delta_turnover_q": q(diff(left.ratio(left.total), right.ratio(right.total))),
        "baseline_profit_gap_usd_exact": q(profit_gap(left, right)),
        "crossing_bp": bp(c.crossing) if c else "", "capital_upper_q": q(c.upper) if c else "",
        "capital_upper_status": ("UNBOUNDED" if c.upper is None else "EXCLUSIVE") if c else status,
        "input_status_left": left.status, "input_status_right": right.status,
        "input_reason_left": left.reason, "input_reason_right": right.reason,
    }


def axis_row(base, left, right, axis, status, reason):
    a, b = left.book, right.book
    if a is not None and b is not None:
        case = crossing(a, b, axis)
        delta = a.slope(axis) - b.slope(axis)
        c = case.crossing
        at = a.growth - c * a.slope(axis) if c is not None else None
        # У книги с доступным G известен начальный NAV
        initial_left, initial_right = left.window.initial, right.window.initial
        assert initial_left is not None and initial_right is not None
        slope_usd_gap = initial_left * a.slope(axis) - initial_right * b.slope(axis)
        additional_gap = c * slope_usd_gap if c is not None else None
        dollar_at = diff(profit_gap(left, right), additional_gap)
    else:
        case = delta = c = at = additional_gap = dollar_at = None
    return {
        **base, "axis": axis, "status": status, "reason": reason, "cost_case": case.case if case else status,
        "crossing_q": q(c), "crossing_bp": bp(c), "crossing_pct": decimal(100 * c if c is not None else None),
        "rejected_root_q": q(case.raw_crossing) if case and c is None else "",
        "capital_upper_q": q(case.upper) if case else "",
        "capital_upper_status": ("UNBOUNDED" if case.upper is None else "EXCLUSIVE") if case else status,
        "slope_delta_q": q(delta), "positive_growth_at_crossing_q": q(at),
        "extra_expense_gap_at_crossing_usd_exact": q(additional_gap),
        "net_profit_gap_at_crossing_usd_exact": q(dollar_at),
        "strict_order_changes": int(case.case == "LEADER_SWITCH") if case else "",
        "sign_at_zero": sign(diff(left.window.growth, right.window.growth)),
        "sign_just_after_crossing": sign(-delta) if delta is not None and c is not None else "",
    }


def line_row(base, left, right, status, reason):
    a, b = left.book, right.book
    if a is not None and b is not None:
        kind, line, span = equality_line(a, b)
        terms = a.growth - b.growth, a.buy - b.buy, a.sell - b.sell
    else:
        kind, line, span = status, None, None
        terms = (None, None, None)
    if line and span:
        start_buy, start_sell = line.point(span.low)
        end_buy, end_sell = line.point(span.high) if span.high is not None else (None, None)
    else:
        start_buy = start_sell = end_buy = end_sell = None
    return {
        **base, "status": status, "reason": reason, "equality_case": kind,
        "growth_gap_q": q(terms[0]), "buy_slope_gap_q": q(terms[1]), "sell_slope_gap_q": q(terms[2]),
        "buy_base_q": q(line.buy_base) if line else "", "sell_base_q": q(line.sell_base) if line else "",
        "buy_direction_q": q(line.buy_dir) if line else "", "sell_direction_q": q(line.sell_dir) if line else "",
        "parameter_low_q": q(span.low) if span else "", "parameter_high_q": q(span.high) if span else "",
        "low_closed": int(span.low_closed) if span else "", "high_closed": int(span.high_closed) if span else "",
        "buy_at_low_q": q(start_buy), "sell_at_low_q": q(start_sell),
        "buy_at_high_q": q(end_buy), "sell_at_high_q": q(end_sell),
        "buy_at_low_bp": bp(start_buy), "sell_at_low_bp": bp(start_sell),
        "buy_at_high_bp": bp(end_buy), "sell_at_high_bp": bp(end_sell),
    }


def estimates(base, audit):
    buy, sell = audit.buy, audit.sell
    return {
        **base, "model": audit.window.model, "status": audit.status, "reason": audit.reason,
        "initial_usd_exact": q(audit.window.initial), "end_usd_exact": q(audit.window.final),
        "submitted_buy": buy.submitted, "recorded_buy": buy.recorded, "missing_buy_observed": buy.missing,
        "submitted_sell": sell.submitted, "recorded_sell": sell.recorded, "missing_sell_observed": sell.missing,
        "missing_hq": audit.window.missing, "counts_reconciled": int(audit.counts_reconciled),
        "nominal_reconciled": int(audit.nominal_reconciled),
        "observed_buy_usd_exact": q(buy.nominal), "observed_sell_usd_exact": q(sell.nominal),
        "observed_fee_buy_usd_exact": q(buy.fees), "observed_fee_sell_usd_exact": q(sell.fees),
        "turnover_q": q(audit.ratio(audit.total)), "buy_turnover_q": q(audit.ratio(buy.nominal)),
        "sell_turnover_q": q(audit.ratio(sell.nominal)),
    }


def _leaders(base, books, inspected):
    if any(book is None for book in books.values()):
        status = "STOP" if any(a.status == "STOP" for a in inspected) else "UNKNOWN"
        return [{"status": status, **base, "kind": status}]
    upper, regimes = leader_regimes(books)
    if not regimes:
        return [{"status": "OK", **base, "kind": "NO_POSITIVE_CAPITAL", "capital_upper_q": q(upper)}]
    return [
        {"status": "OK", **base, "capital_upper_q": q(upper),
         "capital_upper_status": "UNBOUNDED" if upper is None else "EXCLUSIVE",
         "lower_bp": bp(Fraction(row["lower_q"])), "upper_bp": bp(Fraction(row["upper_q"])) if row["upper_q"] else "",
         **row} for row in regimes
    ]


def _batches(records):
    groups = defaultdict(list)
    for r in records:
        groups[r.year, r.date, r.model, r.side].append(r)
    for (year, date, model, side), rows in sorted(groups.items()):
        s = flow(rows)
        yield {
            "year": year, "execution": date, "model": model, "side": side,
            "submitted": s.submitted, "recorded": s.recorded, "missing": s.missing,
            "recorded_nominal_usd_exact": q(s.nominal), "recorded_fee_usd_exact": q(s.fees),
        }


def _missing(records):
    return [{
        "year": r.year, "model": r.model, "leaf": r.leaf, "signal": r.signal, "execution": r.date,
        "security_id": r.security, "ordinal": r.ordinal, "side": r.side, "archive_outcome": r.outcome,
        "fill_record": r.fill_record, "reason": r.reason, "reference_status": r.reference_status,
        "market_outcome": r.market_outcome,
    } for r in records if not r.present]


def _cost_detail(records, most, key_fields):
    year, (lmodel, rmodel) = most["year"], most["pair"].split("-")
    rate = Fraction(most["crossing_q"])
    groups = defaultdict(list)
    for r in records:
        if r.year == year and r.model in {lmodel, rmodel} and most["start"] < r.date <= most["end"]:
            groups[tuple(getattr(r, field) for field in key_fields)].append(r)
    for key, notes in sorted(groups.items()):
        left, right = (flow([r for r in notes if r.model == model]) for model in (lmodel, rmodel))
        gap = diff(left.nominal, right.nominal)
        weighted = rate * gap if gap is not None else None
        yield {
            "year": year, "pair": most["pair"], **dict(zip(key_fields, key, strict=True)),
            "left_recorded": left.recorded, "right_recorded": right.recorded,
            "left_missing": left.missing, "right_missing": right.missing,
            "left_nominal_usd_exact": q(left.nominal), "right_nominal_usd_exact": q(right.nominal),
            "nominal_gap_usd_exact": q(gap),
            "left_fee_usd_exact": q(left.fees), "right_fee_usd_exact": q(right.fees),
            "extra_expense_gap_usd_exact": q(weighted), "extra_expense_gap_usd": decimal(weighted, 9),
        }


def generate(inputs):
    panel, axes, lines, leaders, books = [], [], [], [], []
    for label in WINDOW_ORDER:
        for year in YEARS:
            base = scope(year, label, inputs.dates[year, label])
            audits = {model: inputs.audit(year, model, label) for model in MODELS}
            books.extend(estimates(base, a) for a in audits.values())
            for lmodel, rmodel in PAIRS:
                left, right = audits[lmodel], audits[rmodel]
                key = {**base, "pair": f"{lmodel}-{rmodel}"}
                status, reason = pair_status(left, right)
                panel.append(panel_row(key, left, right, status, reason))
                axes.extend(axis_row(key, left, right, axis, status, reason) for axis in AXES)
                lines.append(line_row(key, left, right, status, reason))
            if label in {"YEAR", "CORE"}:
                leaders.extend(_leaders(base, {m: a.book for m, a in audits.items()}, audits.values()))

    candidates = [r for r in axes if r["window"] == "YEAR" and r["axis"] == "UNIFORM" and r["strict_order_changes"] == 1]
    most = min(candidates, key=lambda row: Fraction(row["crossing_q"]), default=None)
    detail = {}
    if most:
        for name, keys in (("sensitive_dates", ("date",)),
                           ("sensitive_securities", ("security", "side")),
                           ("sensitive_rows", ("date", "security", "side"))):
            detail[name] = list(_cost_detail(inputs.orders, most, keys))
    return {
        "panel": panel, "axis_thresholds": axes, "two_side_thresholds": lines, "leader_regimes": leaders,
        "window_costs": books, "batches": list(_batches(inputs.orders)),
        "missing": _missing(inputs.orders), **detail,
    }, most


def summarize(root, inputs, tables, most):
    axes = tables["axis_thresholds"]
    return {
        "base_sha": SOURCE_SHA,
        "manifest_sha256": hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest(),
        "submissions_sha256": hashlib.sha256((root / SUBMISSIONS).read_bytes()).hexdigest(),
        "windows_sha256": hashlib.sha256((root / WINDOWS).read_bytes()).hexdigest(),
        "country": "US",
        "scope": "ARCHIVED_FIXED_RECORDED_NOTIONAL",
        "panel_rows": len(tables["panel"]),
        "panel_statuses": dict(Counter(r["status"] for r in tables["panel"])),
        "year_core_strict_switches": {
            window: {axis: sum(r["window"] == window and r["axis"] == axis and r["strict_order_changes"] == 1
                              for r in axes) for axis in AXES} for window in ("YEAR", "CORE")
        },
        "submitted": len(inputs.orders), "recorded": sum(r.present for r in inputs.orders),
        "missing_by_year": dict(Counter(r["year"] for r in tables["missing"])),
        "missing_by_side": dict(Counter(r["side"] for r in tables["missing"])),
        "missing_reasons": dict(Counter(r["reason"] for r in tables["missing"])),
        "most_sensitive_annual_uniform_pair": most,
        "actual_execution": "UNKNOWN",
        "market_admission": "STOP",
    }


def run(root, out):
    if not out.is_absolute():
        raise ValueError("Каталог результата должен быть абсолютным")
    inputs = load(root)
    tables, most = generate(inputs)
    stats = summarize(root, inputs, tables, most)
    text = section(stats, tables)
    out.mkdir()
    for name, rows in tables.items():
        fields = list(dict.fromkeys(key for row in rows for key in row))
        with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            csv_writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
            csv_writer.writeheader()
            csv_writer.writerows(rows)
    (out / "summary.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                     encoding="utf-8")
    (out / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_АБСОЛЮТНЫЙ_КАТАЛОГ")
    try:
        run(Path(sys.argv[1]), Path(sys.argv[2]))
    except (ValueError, KeyError, FileNotFoundError) as error:
        raise SystemExit(f"STOP: {error}") from error
