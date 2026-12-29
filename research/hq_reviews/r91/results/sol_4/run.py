"""Повтор Sol 4 и общий экран из закрепленных проекций R91"""

import csv
import hashlib
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from data import LABELS, MANIFEST, MODELS, SOURCE_SHA, YEARS, Inputs, Period, load
from metrics import Flow, concentration, decimal, detail_fields, flow, ratio, reconcile, screen_fields, usd
from report import section

PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
AMOUNTS = ("GROSS", "BUY", "SELL")
SUBMISSION_FIELDS = (
    "year", "window", "start", "end", "model", "signal", "execution", "ordinal", "security_id", "side",
    "submitted_signed", "filled_signed", "limit_usd", "model_price_usd", "nominal_usd", "fee_usd",
    "outcome", "fill_record", "recorded", "reference_status", "other_book_context",
    "nonexecution_reason", "market_outcome", "model_price_status",
)


def select(periods: tuple[Period, ...], label: str) -> tuple[Period, ...]:
    if label == "YEAR":
        return periods
    if label == "CORE":
        return periods[1:12]
    return (periods[int(label)],)


def window_key(periods: tuple[Period, ...], label: str) -> dict:
    first, last = periods[0], periods[-1]
    return {"year": first.year, "window": label, "start": first.start, "end": last.end, "model": first.model}


def order_rows(inputs: Inputs):
    for year in YEARS:
        for period in range(12):
            for model in MODELS:
                batch = inputs.batches[year, model, period]
                for order in batch.orders:
                    yield {
                        **window_key((batch.period,), str(period)),
                        "signal": order.signal, "execution": order.execution,
                        "ordinal": order.ordinal, "security_id": order.security, "side": order.side,
                        "submitted_signed": order.sent, "filled_signed": order.filled,
                        "limit_usd": usd(order.limit), "model_price_usd": usd(order.price),
                        "nominal_usd": usd(order.nominal), "fee_usd": usd(order.fee),
                        "outcome": order.outcome, "fill_record": order.fill_record,
                        "recorded": int(order.recorded), "reference_status": order.reference_status,
                        "other_book_context": order.other_book_context, "nonexecution_reason": order.reason,
                        "market_outcome": order.market_outcome,
                        "model_price_status": "KNOWN" if order.price is not None else "UNKNOWN",
                    }


def difference(left: Fraction | None, right: Fraction | None) -> Fraction | None:
    return left - right if left is not None and right is not None else None


def sign(value: Fraction | None) -> str:
    if value is None:
        return "UNKNOWN"
    if value > 0:
        return "POSITIVE"
    return "NEGATIVE" if value < 0 else "ZERO"


def rank(combined: dict[tuple[str, str, str], Flow], year: str, label: str) -> str:
    labels = [(model, combined[year, label, model].gross) for model in MODELS]
    values = [(model, amount) for model, amount in labels if amount is not None]
    if len(values) != len(MODELS):
        return "UNKNOWN"
    groups = []
    for amount in sorted({amount for _, amount in values}, reverse=True):
        groups.append("=".join(model for model, nominal in values if nominal == amount))
    return ">".join(groups)


def boundary_rows(combined, inputs):
    for year in YEARS:
        for model in MODELS:
            full, inside, opening, last, tail = (
                combined[year, label, model] for label in ("YEAR", "CORE", "0", "11", "12")
            )
            periods = inputs.periods[year, model]
            yield {
                "year": year, "model": model, "year_start": periods[0].start, "year_end": periods[12].end,
                "opening_execution": periods[0].end,
                "last_execution": periods[11].end, "tail_start": periods[12].start, "tail_end": periods[12].end,
                "year_gross_usd": usd(full.gross), "core_gross_usd": usd(inside.gross),
                "year_minus_core_gross_usd": usd(difference(full.gross, inside.gross)),
                "opening_gross_usd": usd(opening.gross), "last_gross_usd": usd(last.gross), "tail_gross_usd": usd(tail.gross),
                "opening_pct_year_gross": decimal(ratio(opening.gross, full.gross, 100)),
                "last_pct_year_gross": decimal(ratio(last.gross, full.gross, 100)),
                "tail_pct_year_gross": decimal(ratio(tail.gross, full.gross, 100)),
                "year_fee_usd": usd(full.fee), "core_fee_usd": usd(inside.fee),
                "year_minus_core_fee_usd": usd(difference(full.fee, inside.fee)),
                "opening_fee_usd": usd(opening.fee), "last_fee_usd": usd(last.fee), "tail_fee_usd": usd(tail.fee),
                "opening_pct_year_fee": decimal(ratio(opening.fee, full.fee, 100)),
                "last_pct_year_fee": decimal(ratio(last.fee, full.fee, 100)),
                "tail_pct_year_fee": decimal(ratio(tail.fee, full.fee, 100)),
                "opening_submitted": opening.submitted, "opening_recorded": opening.recorded,
                "last_submitted": last.submitted, "last_recorded": last.recorded, "tail_submitted": tail.submitted,
            }


def rank_rows(combined):
    for year in YEARS:
        ranked_year, ranked_core = (rank(combined, year, label) for label in ("YEAR", "CORE"))
        for left, right in PAIRS:
            full = difference(combined[year, "YEAR", left].gross, combined[year, "YEAR", right].gross)
            inside = difference(combined[year, "CORE", left].gross, combined[year, "CORE", right].gross)
            opening = difference(combined[year, "0", left].gross, combined[year, "0", right].gross)
            tail = difference(combined[year, "12", left].gross, combined[year, "12", right].gross)
            yield {
                "year": year, "pair": f"{left}-{right}", "year_rank": ranked_year, "core_rank": ranked_core,
                "year_gap_usd": usd(full), "core_gap_usd": usd(inside),
                "change_due_to_edges_usd": usd(difference(full, inside)),
                "opening_gap_usd": usd(opening), "tail_gap_usd": usd(tail),
                "year_sign": sign(full), "core_sign": sign(inside),
                "rank_change": "" if full is None or inside is None else int(sign(full) != sign(inside)),
            }


def calculate(inputs: Inputs) -> dict[str, list[dict]]:
    amounts = {key: reconcile(batch) for key, batch in inputs.batches.items()}
    combined = {}
    screen, detail, concentration_rows = [], [], []
    for year in YEARS:
        for label in LABELS:
            for model in MODELS:
                periods = select(inputs.periods[year, model], label)
                keys = [(year, model, p.period) for p in periods if (year, model, p.period) in amounts]
                orders = (order for key in keys for order in inputs.batches[key].orders)
                ledger = flow(orders)
                combined[year, label, model] = ledger
                header = window_key(periods, label)
                screen.append({**header, **screen_fields(ledger)})
                detail.append({**header, "transitions": sum(p.transitions for p in periods), **detail_fields(ledger)})
                if label in {"YEAR", "CORE"}:
                    for side in AMOUNTS:
                        table = [(inputs.batches[key].reference.execution, amounts[key].nominal(side)) for key in keys]
                        concentration_rows.append({**header, "side": side, **concentration(table)})

    batches = []
    for year in YEARS:
        for number in range(12):
            for model in MODELS:
                key = year, model, number
                batch, ledger = inputs.batches[key], amounts[key]
                check = "MATCH" if ledger.gross is not None and ledger.fee is not None else "PARTIAL"
                batches.append({
                    **window_key((batch.period,), str(number)),
                    "signal": batch.reference.signal, "execution": batch.reference.execution,
                    "r78_strict_status": batch.reference.strict_status, "archive_amounts_check": check,
                    "pct_year_gross": decimal(ratio(ledger.gross, combined[year, "YEAR", model].gross, 100)),
                    "pct_core_gross": decimal(ratio(ledger.gross, combined[year, "CORE", model].gross, 100)) if number else "",
                    **detail_fields(ledger),
                })
    orders = list(order_rows(inputs))
    return {
        "screen": screen, "window_details": detail, "batches": batches,
        "submissions": orders, "missing": [row for row in orders if not row["recorded"]],
        "concentration": concentration_rows, "boundaries": list(boundary_rows(combined, inputs)),
        "ranks": list(rank_rows(combined)),
    }


def summary(root: Path, tables):
    details = tables["window_details"]
    bands = {}
    for year in YEARS:
        for label in ("YEAR", "CORE", "0", "11", "12"):
            group = [row for row in details if row["year"] == year and row["window"] == label]
            bands[year, label] = {field: sum(row[field] for row in group) for field in ("submitted", "recorded", "missing")}
    return {
        "source_sha": SOURCE_SHA,
        "manifest_sha256": hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest(),
        "country": "US",
        "screen_rows": len(tables["screen"]),
        "batch_rows": len(tables["batches"]),
        "batch_amount_checks": dict(Counter(row["archive_amounts_check"] for row in tables["batches"])),
        "period_transitions": {
            year: {label: next(row["transitions"] for row in details if row["year"] == year and row["window"] == label)
                   for label in LABELS} for year in YEARS
        },
        "counts": {year: {label: bands[year, label] for label in ("YEAR", "CORE", "0", "11", "12")} for year in YEARS},
        "archived_submission_count": len(tables["submissions"]),
        "missing_submission_count": len(tables["missing"]),
        "missing_by_side": dict(Counter(row["side"] for row in tables["missing"])),
        "missing_reference_status": dict(Counter(row["reference_status"] for row in tables["missing"])),
        "missing_original_reason": dict(Counter(row["nonexecution_reason"] for row in tables["missing"])),
        "year_ranks": {
            row["year"]: {"year": row["year_rank"], "core": row["core_rank"]}
            for row in tables["ranks"] if row["pair"] == "B-H"
        },
        "market_execution": "UNKNOWN",
        "market_admission": "STOP",
    }


def write_table(out: Path, name: str, rows: list[dict], fallback_fields=()):
    fields = list(rows[0]) if rows else list(fallback_fields)
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root: Path, out: Path):
    if not out.is_absolute():
        raise ValueError("Каталог результата должен быть абсолютным")
    tables = calculate(load(root))
    result = summary(root, tables)
    text = section(result, tables)
    out.mkdir()
    for name, rows in tables.items():
        write_table(out, name, rows, SUBMISSION_FIELDS if name in {"submissions", "missing"} else ())
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                     encoding="utf-8")
    (out / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_АБСОЛЮТНЫЙ_КАТАЛОГ")
    try:
        run(Path(sys.argv[1]), Path(sys.argv[2]))
    except (ValueError, KeyError, FileNotFoundError) as error:
        raise SystemExit(f"STOP: {error}") from error
