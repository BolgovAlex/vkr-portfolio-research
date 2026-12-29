"""Материалы R96 для главы и защиты без обращения к сети"""

import csv
import json
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import calculations as calc
import reports
from evidence import BASE, MANIFEST, RESULT, ROLE, Evidence, EvidenceIssue


ANALYSES = (
    calc.coverage, calc.right_price_overlap, calc.open_events, calc.masked_errors, calc.cta_errors,
    calc.nee_arithmetic, calc.archive_example,
)
CLAIM_FIELDS = ("id", "scope", "period", "metric", "value", "unit", "source_path", "source_key", "limit")


def _plain(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, Fraction):
        return str(value)
    return value


def _csv(out, name, rows, fields=None):
    columns = fields or tuple(rows[0])
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: _plain(v) for k, v in row.items()} for row in rows)


def claim_rows(results):
    claims = []

    def add(scope, period, metric, value, unit, file, key, limit):
        code = period.replace("/", "_").replace("-", "_")
        claims.append(dict(zip(CLAIM_FIELDS, (
            f"{ROLE}_{metric}_{code}", scope, period, metric, value, unit,
            f"{RESULT}/output/{file}.csv", key, limit,
        ), strict=True)))

    v = results.get("coverage", [])
    for r in v:
        for metric in ("price_gaps", "signal_gaps", "close_gaps", "excluded", "remaining",
                       "dated_rights_overlap", "kept", "new", "exit", "positions_unknown",
                       "event_conditions_missing", "events_excluded"):
            add("DATA", r["period"], metric, r[metric], "ключ",
                "coverage", f"period={r['period']}/{metric}",
                "Потенциальная потребность на достигнутых фазах, фактическое владение UNKNOWN")

    for r in results.get("right_price_overlap", []):
        fields = (
            "cta_matched", "cta_stop", "conditional_rate", "both", "only_rate", "only_cta", "neither",
            "rate_carried_outside", "rate_added", "rate_without_units", "rate_record_absent", "unscaled_match",
            "scaled_match", "cta_scaled_conflicts", "next_signal_known", "next_signal_zero",
            "no_later_signal_in_window",
        )
        for metric in fields:
            add("DATA", r["period"], metric, r[metric], "ключ",
                "right_price_overlap", f"period={r['period']}/{metric}",
                "CTA и номинал описывают условные оценки. Фактическая операция счета UNKNOWN")

    for r in results.get("open_events", []):
        key = ",".join(f"{f}={r[f]}" for f in ("year", "signal", "date", "security_id"))
        for metric in ("candidate_close_usd", "nominal_usd_per_share"):
            add("DATA", r["date"], f"{r['symbol'].lower()}_{metric}", r[metric],
                "USD/акция", "open_events", f"{key}/{metric}",
                r["missing_nominal_evidence"] + ". Кандидат закрытия из сохраненной проекции")

    seen = set()
    for file in ("masked_errors", "cta_errors"):
        for r in results.get(file, []):
            sample = r["sample"].lower()
            method = r["method"].lower()
            period = "2019" if file == "cta_errors" else calc.PERIOD
            key = f"sample={r['sample']},method={r['method']}"
            limit = ("Ориентир CTA на семи спорных закрытиях трех выпусков" if file == "cta_errors"
                     else "Маскирование известных условных закрытий, равные веса ключей")
            if sample not in seen:
                seen.add(sample)
                for field, unit in (("n", "ключ"), ("dates", "дата")):
                    add("DATA", period, f"{sample}_{field}", r[field], unit, file, f"{key}/{field}", limit)
            for field in ("before_bp", "after_bp"):
                if r[field] != "":
                    add("DATA", period, f"{sample}_{method}_{field}", r[field], "б.п.",
                        file, f"{key}/{field}", limit)

    for r in results.get("nee_arithmetic", []):
        fields = {
            "shares": "акция", "previous_close_usd": "USD/акция", "event_close_usd": "USD/акция",
            "previous_position_usd": "USD", "event_position_usd": "USD", "stock_change_usd": "USD",
            "rate_usd": "USD/акция", "right_usd": "USD", "break_even_rate_usd": "USD/акция",
            "value_change_usd": "USD", "event_stock_and_right_usd": "USD",
            "secondary_candidate_rate_usd": "USD/акция", "secondary_value_change_usd": "USD",
            "available_at_signal_usd": "USD", "available_at_model_open_usd": "USD", "actually_available_usd": "USD",
        }
        for field, unit in fields.items():
            period = (r["available_open"] if field in ("available_at_model_open_usd", "actually_available_usd")
                      else r["event_date"])
            add("DATA", period, f"nee_{field}", r[field], unit, "nee_arithmetic", f"key=NEE_100/{field}",
                "Условные 100 акций, статус фактического зачисления и расходования UNKNOWN")
        add("DATA", r["paid_close"], "nee_planned_redemption_usd", r["right_usd"], "USD", "nee_timeline",
            "phase=PLANNED_PAYMENT_CLOSE/payment_this_phase_usd", "Плановая проводка модели")

    for r in results.get("archive_example", []):
        for field in (
            "full_month_bp", "no_rights_month_bp", "month_shift_bp", "start_effect_bp", "end_effect_bp",
            "full_year_mean_bp", "no_rights_year_mean_bp", "year_shift_sum_bp", "year_shift_mean_bp",
        ):
            annual = "year" in field
            period = "/".join((r["year_start"], r["year_end"])) if annual else "/".join((r["start"], r["end"]))
            unit = "б.п. в месяц" if "mean" in field else "б.п."
            add("ARCHIVE", period, f"hm_{field}", r[field], unit, "archive_example",
                f"year={r['year']},pair=H-M,month={r['month']}/{field}",
                "Сравнение оценок своих архивных счетов на закрытиях, расходуемость UNKNOWN")
    return claims


def analyze(root):
    results, issues = {}, {}
    try:
        evidence = Evidence(root)
    except (EvidenceIssue, UnicodeError) as error:
        issue = error.item if isinstance(error, EvidenceIssue) else {
            "source_path": MANIFEST, "source_key": "кодировка", "reason": "Неверная кодировка описи",
        }
        issues["admission"] = {**issue, "status": "STOP"}
        return results, issues

    for check in ANALYSES:
        try:
            results[check.__name__] = check(evidence)
        except EvidenceIssue as error:
            issues[check.__name__] = error.item
        except (KeyError, ValueError) as error:
            issues[check.__name__] = {
                "status": "STOP", "source_path": MANIFEST, "source_key": check.__name__,
                "reason": f"Неверное поле входа ({type(error).__name__})",
            }
    for path, error in evidence.issues.items():
        if error.item not in issues.values():
            issues[path] = error.item
    if "nee_arithmetic" in results:
        results["nee_timeline"] = calc.timeline(results["nee_arithmetic"])
    return results, issues


def main(root, out):
    results, issues = analyze(root)
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in results.items():
        if rows:
            _csv(out, name, rows)

    claims = claim_rows(results)
    _csv(out, "claims", claims, CLAIM_FIELDS)
    status = "STOP" if any(v["status"] == "STOP" for v in issues.values()) else "PARTIAL" if issues else "OK"
    summary = {
        "role": ROLE, "status": status, "base_commit": BASE, "input_manifest": MANIFEST,
        "findings": {
            "coverage": (results.get("coverage") or [None])[-1],
            "right_price_overlap": (results.get("right_price_overlap") or [None])[0],
            "nominal_unknown": [{"symbol": r["symbol"], "date": r["date"], "reason": r["missing_nominal_evidence"]}
                                for r in results.get("open_events", [])],
            "nee": (results.get("nee_arithmetic") or [None])[0],
            "archive": (results.get("archive_example") or [None])[0],
            "masked_price_errors": results.get("masked_errors", []),
            "cta_price_errors": results.get("cta_errors", []),
        },
        "limits": reports.LIMITS,
        "scope_status": {"actual_holdings": "UNKNOWN", "actual_payment": "UNKNOWN",
                         "actual_cash_available": "UNKNOWN", "annual_risk": "UNKNOWN",
                         "strict_S01": "UNKNOWN", "market_replay": "STOP"},
        "issues": issues, "claim_count": len(claims),
    }
    (out / "summary.json").write_text(json.dumps(summary, default=_plain, ensure_ascii=False,
                                                  allow_nan=False, indent=2) + "\n", encoding="utf-8")
    if "nee_arithmetic" in results:
        (out / "timeline.svg").write_text(reports.timeline_svg(results["nee_arithmetic"][0]), encoding="utf-8")
    texts = {**results, "section_issues": issues}
    (out / "manuscript.md").write_text(reports.manuscript(texts), encoding="utf-8")
    (out / "defense.md").write_text(reports.defense(texts), encoding="utf-8")
    return 2 if status == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("python3.13 -I -B run.py REPOSITORY OUTPUT")
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
