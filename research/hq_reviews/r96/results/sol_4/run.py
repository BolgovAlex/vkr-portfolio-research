"""Материалы рукописи и защиты по проверенным учебным и архивным числам"""

import csv
import hashlib
import json
import sys
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import archive
import synthetic
from evidence import MANIFEST, ROLE_PATH, SOURCE_SHA, EvidenceIssue, claim_number, verdict
from report import defense, manuscript

SIGNAL = "2020-02-28"
SAMPLES = ("WALK_FULL", "WALK_MATCHED", "THIN_MATCHED")
SYNTH_LIMIT = "Учебные уровни и записанные количества, фактический стакан UNKNOWN"
ARCH_LIMIT = "Сохраненные модельные записи прежней версии США на разработке, фактическое исполнение UNKNOWN"
CASH_LIMIT = "Тест лимитного резерва на сохраненном снимке, расходуемость кассы UNKNOWN"
CLAIM_FIELDS = ("id", "scope", "period", "metric", "value", "unit", "source_path", "source_key", "limit")

EXEC_FIELDS = (
    ("fee_rate_bp", "б.п."), ("quantity", "акции"), ("mark_usd_exact", "USD/акция"), ("best_usd_exact", "USD/акция"),
    ("vwap_usd_exact", "USD/акция"), ("adverse_cents_exact", "центов/акция"), ("adverse_pct_exact", "%"),
    ("adverse_bp_exact", "б.п."), ("gross_usd_exact", "USD"), ("movement_usd_exact", "USD"),
    ("spread_usd_exact", "USD"), ("depth_usd_exact", "USD"), ("price_cost_usd_exact", "USD"),
    ("fee_usd_exact", "USD"), ("all_in_usd_exact", "USD"),
)
BOOK_FIELDS = (
    ("walk_filled", "акции"), ("thin_filled", "акции"), ("matched_qty", "акции"), ("unfilled_vs_walk", "акции"),
    ("walk_total_usd_exact", "USD"), ("thin_total_usd_exact", "USD"), ("matched_depth_delta_usd_exact", "USD"),
    ("matched_fee_delta_usd_exact", "USD"), ("matched_all_in_delta_usd_exact", "USD"),
    ("volume_effect_usd_exact", "USD"), ("full_delta_usd_exact", "USD"),
)
ARCHIVE_FIELDS = (
    ("start_each_usd_exact", "USD"), ("commission_before_bp", "б.п."), ("commission_after_bp", "б.п."), ("extra_bp", "б.п."), ("extra_pct_exact", "%"),
    ("b_minus_m_nominal_usd_exact", "USD"), ("gap_at_3_usd_exact", "USD"), ("gap_at_10_usd_exact", "USD"),
    ("gap_reduction_usd_exact", "USD"), ("b_missing", "подачи"), ("m_missing", "подачи"),
)
RESERVE_FIELDS = (
    ("signal_cash_usd_exact", "USD"), ("prior_recorded_nominal_usd_exact", "USD"), ("prior_archived_fee_usd_exact", "USD"),
    ("signal_extra_fee_usd_exact", "USD"), ("adjusted_cash_usd_exact", "USD"), ("purchase_limits_usd_exact", "USD"),
    ("reserve_usd_exact", "USD"), ("margin_usd_exact", "USD"), ("deficit_usd_exact", "USD"),
    ("reserve_extra_over_3_usd_exact", "USD"), ("margin_reduction_per_bp_usd_exact", "USD/б.п."),
    ("margin_reduction_from_3_usd_exact", "USD"), ("spendability", "статус"),
)


def _claims(rows, *, table, scope, keys, period, specs, limit):
    for row in rows:
        key = ",".join(f"{name}={row.get(name, '')}" for name in keys)
        row_id = "_".join(str(row.get(name, "")) for name in keys).replace(".", "_")
        for field, unit in specs:
            value = row.get(field)
            yield dict(zip(CLAIM_FIELDS, (
                f"sol_4_{table}_{row_id}_{field}", scope, period(row), field, claim_number(value), unit,
                (ROLE_PATH / "output" / f"{table}.csv").as_posix(), f"{key};field={field}", limit,
            ), strict=True))


def claims(tables):
    definitions = [
        ("execution_example", "SYNTHETIC", ("side", "sample"),
         lambda r: f"{SIGNAL} B {r['side']} {r['sample']}", EXEC_FIELDS, SYNTH_LIMIT),
        ("example_levels", "SYNTHETIC", ("side", "sample", "level"),
         lambda r: f"{SIGNAL} B {r['side']} {r['sample']} уровень {r['level']}",
         (("matched_qty", "акции"), ("price_usd_exact", "USD/акция")), SYNTH_LIMIT),
        ("walk_thin", "SYNTHETIC", ("model",), lambda r: f"{SIGNAL} {r['model']} WALK и THIN", BOOK_FIELDS, SYNTH_LIMIT),
        ("archive_coverage", "ARCHIVE", ("period",), lambda r: r["period"],
         (("submitted", "подачи"), ("recorded", "записи"), ("missing", "подачи"),
          ("reason_of_missing_execution", "статус")), ARCH_LIMIT),
        ("archive_comparison", "ARCHIVE", ("year", "pair"), lambda r: f"{r['year']} {r['pair']}", ARCHIVE_FIELDS, ARCH_LIMIT),
        ("reserve_example", "ARCHIVE", ("year", "model", "rate_bp"),
         lambda r: f"{r.get('signal', r['year'])} {r['model']} {r['rate_bp']} б.п.", RESERVE_FIELDS, CASH_LIMIT),
    ]
    return [claim for table, scope, keys, period, specs, limit in definitions
            for claim in _claims(tables[table], table=table, scope=scope, keys=keys, period=period, specs=specs, limit=limit)]


def collect(root: Path) -> dict[str, list[dict]]:
    try:
        study = synthetic.calculate(root)
    except EvidenceIssue as issue:
        study = {
            "tickets": [],
            "walk_thin": [{"model": model, **verdict(issue)} for model in synthetic.MODELS],
            "execution_example": [{"side": side, "sample": sample, "model": model, "security_id": security, **verdict(issue)}
                                  for side, model, security in synthetic.EXAMPLES for sample in SAMPLES],
            "example_levels": [],
        }
    return {**study, **archive.calculate(root)}


def summarize(root, tables, evidence_claims):
    relevant = [row for table, rows in tables.items() if table != "example_levels" for row in rows]
    unresolved = [{"table": table, "keys": {k: v for k, v in row.items()
                                             if k in {"period", "year", "model", "rate_bp", "security_id", "side", "sample"}},
                   "status": row["status"], "reason": row["reason"]}
                  for table, rows in tables.items() for row in rows if row.get("status", "OK") != "OK"]
    status = "OK" if not unresolved else "PARTIAL" if any(r["status"] == "OK" for r in relevant) else "STOP"
    manifest = root / MANIFEST
    return {
        "role": "sol_4", "status": status, "base_sha": SOURCE_SHA,
        "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest.is_file() else "UNKNOWN",
        "findings": {
            "synthetic": tables["walk_thin"], "archive": tables["archive_comparison"][0],
            "coverage": tables["archive_coverage"][0], "reserve_example": tables["reserve_example"],
        },
        "counts": {"claims": len(evidence_claims), "ticket_pairs": len(tables["tickets"])},
        "limits": [SYNTH_LIMIT, ARCH_LIMIT, CASH_LIMIT, "Рыночный допуск STOP"],
        "unresolved": unresolved,
    }


def write_table(out: Path, name: str, rows: list[dict]) -> None:
    default = {"tickets": ("model", "security_id", "status", "reason"),
               "example_levels": ("side", "sample", "level", "matched_qty", "price_usd_exact")}
    numeric = {"execution_example": EXEC_FIELDS, "walk_thin": BOOK_FIELDS,
               "archive_coverage": (("submitted", ""), ("recorded", ""), ("missing", ""),
                                    ("reason_of_missing_execution", "")),
               "archive_comparison": ARCHIVE_FIELDS, "reserve_example": RESERVE_FIELDS}
    natural = [key for row in rows for key in row] or list(default.get(name, ()))
    fields = list(dict.fromkeys([*natural, *(field for field, _ in numeric.get(name, ()))]))
    with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root: Path, out: Path) -> None:
    tables = collect(root)
    evidence_claims = claims(tables)
    stats = summarize(root, tables, evidence_claims)
    chapter, answers = manuscript(tables), defense(tables)
    out.mkdir()
    for name, rows in {**tables, "claims": evidence_claims}.items():
        write_table(out, name, rows)
    (out / "summary.json").write_text(json.dumps(stats, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    (out / "manuscript.md").write_text(chapter, encoding="utf-8")
    (out / "defense.md").write_text(answers, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
