"""Сравнение датировки доходности и точный стресс цены входа"""

from collections import defaultdict
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent


def local(name):
    module_name = f"r66_sol4_{name}"
    spec = spec_from_file_location(module_name, HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


inputs = local("inputs")
timing = local("timing")


def timing_rows(records, loss_by_key):
    rows = []
    for record in records:
        if record["status"] == "INCOMPLETE":
            continue
        key = record["signal"], record["security_id"]
        losses = loss_by_key.get(key, {})
        paired = record["total_shift_bp"] is not None
        row = {
            "signal": key[0], "security_id": key[1],
            "status": "CONDITIONAL" if paired else "UNKNOWN",
            "aligned": record["aligned"], "calendar": record["calendar"],
            "entry_bp": record["entry_bp"], "exit_bp": record["exit_bp"],
            "aligned_loss_bp": losses.get("aligned_loss_bp"), "calendar_loss_bp": losses.get("calendar_loss_bp"),
            "source_status": record["status"], "scope": "PRICE_ONLY",
            "entry_date": record["entry"], "calendar_end_date": record["end"], "aligned_exit_date": record["exit"],
            "signal_usd": Fraction(record["signal_cents"], 100) if record["signal_cents"] is not None else None,
            "entry_usd": record["entry_usd"], "end_usd": record["end_usd"], "exit_usd": record["exit_usd"],
            "entry_first_bp": record["entry_first_bp"], "entry_second_bp": record["entry_second_bp"],
            "exit_first_bp": record["exit_first_bp"], "exit_second_bp": record["exit_second_bp"],
            "aligned_minus_calendar_bp": record["total_shift_bp"], "interaction_bp": record["interaction_bp"],
        }
        rows.append(timing.wire_row({**row, **losses}))
    return rows


def coverage_tables(records):
    dates = defaultdict(list)
    exclusions = []
    for record in records:
        dates[record["signal"]].append(record)
        status = record["status"]
        if status != "CONDITIONAL":
            issues = " | ".join(f"{row['date']}/{row['kind']}/{row['reason']}" for row in record["gaps"])
            exclusions.append({
                "signal": record["signal"], "security_id": record["security_id"], "gross_status": status,
                "price_comparison": ("INCOMPLETE" if status == "INCOMPLETE" else
                                     "CONDITIONAL" if record["total_shift_bp"] is not None else "UNKNOWN"),
                "target_exit_date": record["exit"] or "UNKNOWN", "reasons": issues or "NO_NEXT_TARGET_EXIT",
            })
    coverage = [{
        "signal": signal, "keys": len(group),
        "price_pairs": sum(row["total_shift_bp"] is not None for row in group),
        "gross_conditional": sum(row["status"] == "CONDITIONAL" for row in group),
        "gross_unknown": sum(row["status"] == "UNKNOWN" for row in group),
        "incomplete": sum(row["status"] == "INCOMPLETE" for row in group),
    } for signal, group in sorted(dates.items())]
    return coverage, exclusions


def analyze(observations, forecasts, matrices):
    """Читает только подготовленную панель и исходные три квантили каждой модели"""
    try:
        records, stitches = inputs.read_inputs(Path(observations), Path(forecasts))
    except inputs.InputIssue as error:
        return {"status": error.status, "issues": [{"key": error.key, "reason": error.reason}],
                "rows": [], "summary": {}, "tables": {}}

    priced = timing.with_coordinates(records)
    date_metrics = timing.summarize_timing(priced)
    losses = local("loss_compare").loss_compare(priced)
    stress_inputs = [
        {**record, "missing": "|".join(sorted(record["missing"])) or
         ("NO_NEXT_TARGET_EXIT" if record["status"] == "INCOMPLETE" else "NONE")}
        for record in priced
    ]
    stress = local("entry_stress").entry_stress(stress_inputs)
    coverage, exclusions = coverage_tables(priced)
    rows = timing_rows(priced, losses["loss_by_key"])
    totals = {field: sum(row[field] for row in coverage)
              for field in ("keys", "price_pairs", "gross_conditional", "gross_unknown", "incomplete")}
    tables = {"timing_by_date.csv": [*date_metrics["by_date"], date_metrics["overall"]],
              "coverage_by_signal.csv": coverage, "coverage_exclusions.csv": exclusions,
              **losses["rows"], **stress["rows"]}
    return {
        "status": "OK", "issues": [], "rows": rows,
        "summary": {"coverage": totals, "same_issue_price_stitches": stitches, "timing": date_metrics,
                    "price_losses": losses["summary"], "entry_stress": stress["summary"]},
        "tables": tables,
    }
