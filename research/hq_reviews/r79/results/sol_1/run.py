"""Подготовить точные средние, ковариации и сравнение риска R79"""

import argparse
import csv
import hashlib
import io
import json
import sys
from collections import Counter
from fractions import Fraction as F
from pathlib import Path
from typing import Any


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from chapter import section
from moments import analyze_signal
from sources import MODES, YEARS, SourceIssue, read_panel, require


BASE = "667befc6b4d16ecb31bdf8b2c286aa98ed4b2824"
R79 = Path("research/hq_reviews/r79")
CALENDAR = R79 / "decision_dates.csv"
ACTIVE = R79 / "shared/active.csv"
INDEX = R79 / "shared/matrices.csv"
RETURNS = {year: R79 / f"shared/returns_{year}.csv" for year in YEARS}
INPUTS = (CALENDAR, ACTIVE, INDEX, *RETURNS.values(), R79 / "HQ_REVIEW_R79.md", R79 / "CONTRACT.md",
          R79 / "BRIDGE_PROTOCOL.md", R79 / "BRIDGE_ADMISSION.md")
CLASSES = ("B_STRICT", "H_STRICT", "B_WEAK", "H_WEAK", "TRADEOFF_HIGHER_MEAN", "TRADEOFF_LOWER_MEAN", "EQUAL", "UNKNOWN")
type JsonObject = dict[str, Any]


def load_bytes(root):
    try:
        manifest = (ROLE / "inputs.sha256").read_text(encoding="utf-8")
    except OSError as error:
        raise SourceIssue("STOP", "inputs.sha256", "Недоступна опись роли", "custody") from error
    entries = [line.split(maxsplit=1) for line in manifest.splitlines()]
    expected = {Path(key): sha for sha, key in entries}
    require(expected.keys() == set(INPUTS) and len(entries) == len(INPUTS),
            "inputs.sha256", "Опись расходится с выдачей forecast", "custody")
    values, hashes, issues = {}, {}, []
    for path in INPUTS:
        key = path.as_posix()
        try:
            data = (root / path).read_bytes()
        except OSError:
            issues.append(dict(status="UNKNOWN", key=key, reason="Недоступен закрепленный вход", scope="input"))
            continue
        sha = hashlib.sha256(data).hexdigest()
        if sha != expected[path]:
            issues.append(dict(status="STOP", key=key, reason="Расходится хеш закрепленного входа", scope="input", observed=sha))
            continue
        values[path], hashes[key] = data, sha
    return values, hashes, issues


def isolate_signal(key, panel):
    result = analyze_signal(key, panel)
    prefix = {item: data for item, data in panel.items() if item <= key}
    replaced_future = {item: data if item <= key else object() for item, data in panel.items()}
    for isolated in ({key: panel[key]}, prefix, replaced_future):
        require(analyze_signal(key, isolated) == result, "/".join(key),
                "Результат изменился при удалении или замене других сигналов", "signal")
    return result


def prepared_rows(key, source, forecasts):
    summaries, scenarios = [], []
    for (method, mode), result in forecasts.items():
        scope = dict(year=key[0], signal=key[1], method=method, mode=mode)
        summaries.append(dict(scope, security_ids=source.ids, replaced=source.replaced,
                              sha256_binary64=source.matrices[method, mode].sha256,
                              mean_numerators=[str(num) for num in result.mean_num],
                              mean_denominator=str(result.mean_denom),
                              covariance_numerators=[[str(num) for num in row] for row in result.covariance_num],
                              covariance_denominator=str(result.covariance_denom)))
        scenarios.extend(dict(scope, scenario=k, percentile_node=F(2 * k - 1, 120), scenario_weight=F(1, 60),
                              basket_return=value, gross_multiplier=1 + value)
                         for k, value in enumerate(result.scenario_returns, 1))
    return summaries, scenarios


def statistics(comparisons):
    result = []
    for year in (*YEARS, "all"):
        for mode in MODES:
            rows = [row for row in comparisons if row["mode"] == mode and year in ("all", row["year"])]
            good = [row for row in rows if row["status"] == "OK"]
            missing = len(rows) - len(good)
            full = Counter(row["class_full"] for row in good)
            diagonal = Counter(row["class_diagonal"] for row in good)
            dependence = Counter(row["covariance_dependence"] for row in good)
            full["UNKNOWN"] = diagonal["UNKNOWN"] = missing
            result.append(dict(
                year=year, mode=mode, signals=len(rows), known_signals=len(good),
                full={key: full[key] for key in CLASSES},
                diagonal={key: diagonal[key] for key in CLASSES},
                covariance_dependence={key: dependence[key] for key in ("SAME", "OPPOSITE", "EQUALITY_CHANGE")},
                mean_delta_mean_bp=None if missing else sum(row["delta_mean_bp"] for row in good) / len(rows),
                mean_delta_var_bp2=None if missing else sum(row["delta_var_bp2"] for row in good) / len(rows),
            ))
    return result


def arithmetic_agreement(comparisons):
    grouped = {}
    for row in comparisons:
        grouped.setdefault((row["year"], row["signal"]), {})[row["mode"]] = row
    known, disagree, missing = [], [], []
    fields = ("mean_sign", "variance_sign", "diagonal_sign")
    for (year, signal), modes in grouped.items():
        once, separate = (modes[mode] for mode in MODES)
        key = dict(year=year, signal=signal)
        if once["status"] != "OK" or separate["status"] != "OK":
            missing.append(key)
            continue
        if any(once[field] != separate[field] for field in fields):
            disagree.append(key)
        known.append((once, separate))
    return dict(
        comparable_dates=len(known), same_sign_dates=len(known) - len(disagree), differing_sign_dates=disagree,
        missing_dates=missing, status="UNKNOWN" if disagree or missing else "OK",
        max_abs_mean_delta_difference_bp=max((abs(a["delta_mean_bp"] - b["delta_mean_bp"]) for a, b in known), default=None),
        max_abs_variance_delta_difference_bp2=max((abs(a["delta_var_bp2"] - b["delta_var_bp2"]) for a, b in known), default=None),
    )


def max_volatility(rows):
    if any(row["status"] != "OK" for row in rows):
        return dict(status="UNKNOWN", reason="Неполная сетка для максимума")
    candidates = []
    for row in rows:
        lo, hi = row["delta_volatility_bounds_bp"]
        if row["variance_sign"] < 0:
            lo, hi = -hi, -lo
        candidates.append((max(F(), lo), hi, row))
    lower_max = max(lo for lo, _, _ in candidates)
    winners = [row for _, hi, row in candidates if hi >= lower_max]
    if len(winners) > 1:
        pairs = {tuple(sorted((row["var_history_bp2"], row["var_boosted_bp2"]))) for row in winners}
        if len(pairs) > 1:
            return dict(status="UNKNOWN", reason="Интервалы абсолютных изменений перекрываются",
                        candidates=[(row["year"], row["signal"], row["mode"]) for row in winners])
    return dict(status="OK", tied=len(winners) > 1, comparisons=winners)


def measure(panel) -> tuple[JsonObject, list[JsonObject], list[JsonObject], list[JsonObject], list[JsonObject]]:
    moment_records, scenarios, terms, comparisons, issues = [], [], [], [], []
    for key, source in panel.items():
        forecasts, deltas, pairs = isolate_signal(key, panel)
        moments, returns = prepared_rows(key, source, forecasts)
        moment_records.extend(moments)
        scenarios.extend(returns)
        issues.extend(source.issues)
        for mode, delta in deltas.items():
            scope = dict(year=key[0], signal=key[1], mode=mode)
            comparisons.append(dict(scope, replaced=source.replaced, **delta))
            terms.extend(dict(scope, **term) for term in pairs.get(mode, ()))
    maxima = {mode: max_volatility([row for row in comparisons if row["mode"] == mode]) for mode in MODES}
    flip_dates = [row for row in comparisons if row.get("covariance_dependence") in ("OPPOSITE", "EQUALITY_CHANGE")]
    summary = dict(
        status="STOP" if any(item["status"] == "STOP" for item in issues) else "UNKNOWN" if issues else "OK",
        base=BASE, scope="US_DEVELOPMENT_FORECAST_FIXED_BASKET", horizon="one_model_period",
        units=dict(mean="bp", volatility="bp", variance="bp squared", moments="simple return unit"),
        observed_market_result="UNKNOWN", optimizer_calls=0, signals=len(panel), prepared_matrices=len(moment_records),
        isolation=dict(single_signal=len(panel), future_removal=len(panel) - 1, future_replacement=len(panel) - 1),
        issues=issues, statistics=statistics(comparisons), arithmetic_agreement=arithmetic_agreement(comparisons),
        covariance_dependent=flip_dates, largest_volatility_change=maxima,
    )
    return summary, moment_records, scenarios, terms, comparisons


def csv_body(rows, fields=None):
    if not rows:
        return ""
    file = io.StringIO(newline="")
    writer = csv.DictWriter(file, fieldnames=fields or list(rows[0]), lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return file.getvalue()


def build(root: Path) -> dict[str, Any]:
    try:
        values, hashes, issues = load_bytes(root)
        dependent = set(INPUTS) - set(RETURNS.values())
        if any(issue["status"] == "STOP" or Path(issue["key"]) in dependent for issue in issues):
            status = "STOP" if any(issue["status"] == "STOP" for issue in issues) else "UNKNOWN"
            return {"summary.json": dict(base=BASE, status=status, inputs_sha256=hashes, issues=issues)}
        panel = read_panel(values[CALENDAR], values[ACTIVE], values[INDEX],
                           {year: values[path] for year, path in RETURNS.items() if path in values})
        summary, moments, scenarios, terms, comparisons = measure(panel)
    except SourceIssue as error:
        return {"summary.json": dict(base=BASE, status=error.details["status"], issues=[error.details])}
    except (ValueError, KeyError, TypeError, ArithmeticError) as error:
        return {"summary.json": dict(base=BASE, status="STOP", reason=str(error))}
    summary["issues"].extend(issues)
    summary["inputs_sha256"] = hashes
    fields = (
        "year", "signal", "mode", "replaced", "status", "reason", "class_full", "class_diagonal",
        "mean_history_bp", "mean_boosted_bp", "delta_mean_bp", "var_history_bp2", "var_boosted_bp2", "delta_var_bp2",
        "diagonal_history_bp2", "diagonal_boosted_bp2", "delta_diagonal_bp2",
        "off_history_bp2", "off_boosted_bp2", "delta_off_bp2", "mean_sign", "variance_sign", "diagonal_sign",
        "covariance_dependence", "volatility_history_bounds_bp", "volatility_boosted_bounds_bp",
        "delta_volatility_bounds_bp",
    )
    reports = ({**row, **{key: " ".join(map(str, row[key])) for key in fields[-3:] if key in row}} for row in comparisons)
    pair_leaders = [
        dict(year=row["year"], signal=row["signal"], mode=row["mode"], quantity=field, **pair)
        for row in comparisons if row["status"] == "OK"
        for field, pairs in row["leading_pairs"].items() for pair in pairs
    ]
    outputs = {"summary.json": summary, "moments.jsonl": "".join(json.dumps(row, sort_keys=True) + "\n" for row in moments),
               "scenarios.csv": csv_body(scenarios), "variance_terms.csv": csv_body(terms),
               "signals.csv": csv_body(list(reports), fields), "pair_leaders.csv": csv_body(pair_leaders)}
    if summary["status"] == "OK":
        outputs["section.md"] = section(summary)
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    files = build(args.root)
    args.output.mkdir(parents=True, exist_ok=False)
    for name, value in files.items():
        if name.endswith(".json"):
            value = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n"
        (args.output / name).write_text(value, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
