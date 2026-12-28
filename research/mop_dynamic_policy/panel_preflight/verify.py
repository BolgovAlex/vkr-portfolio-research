"""Проверка входов S03 перед прогнозом распределения доходности."""

import argparse
import hashlib
import json
from pathlib import Path

import duckdb


DIRECTORY = Path(__file__).resolve().parent
REPO = DIRECTORY.parents[2]
SOURCE = REPO / "research/stages/s03/feature_release"
RECEIPT = DIRECTORY / "result.json"

MARKET_FEATURES = (
    "momentum_21",
    "volatility_21_annualized",
    "relative_volume_20",
    "atr_14_pct",
)
FUNDAMENTAL_FEATURE = "reported_operating_cashflow_total_to_assets_end"

MARKET_COMPLETE = " AND ".join(f"isfinite(f.{feature})" for feature in MARKET_FEATURES)

PANEL_SQL = f"""
    SELECT f.signal_date, f.security_id, l.status, l.label_end_date, l.available_at_utc,
           l.status IN ('observed_archive_proxy', 'observed_saved_snapshot_proxy') AS observed,
           isfinite(l.provider_adjusted_return_proxy) IS TRUE AS finite_label,
           {MARKET_COMPLETE} AS market_complete,
           isfinite(f.{FUNDAMENTAL_FEATURE}) AS cfo_complete
    FROM features f
    JOIN labels l USING (signal_date, security_id)
"""

COVERAGE_SQL = """
    WITH periods(first_date, cutoff) AS (
        VALUES (DATE '2000-01-01', DATE '2014-01-01'),
               (DATE '2014-01-01', DATE '2018-01-01'),
               (DATE '2018-01-01', DATE '2022-01-01')
    ),
    part AS (
        SELECT p.*, w.first_date, w.cutoff,
               p.observed AND p.available_at_utc < CAST(w.cutoff AS TIMESTAMPTZ) AS mature
        FROM panel p
        JOIN periods w ON p.signal_date >= w.first_date AND p.signal_date < w.cutoff
    ),
    dated_support AS (
        SELECT *, bool_or(mature AND market_complete AND cfo_complete)
                      OVER (PARTITION BY signal_date) AS date_with_joint_support
        FROM part
    )
    SELECT CAST(first_date AS VARCHAR) AS first_date,
           CAST(cutoff AS VARCHAR) AS cutoff_utc,
           count(*) AS rows,
           count(DISTINCT signal_date) AS dates,
           count(DISTINCT security_id) AS issues,
           count(*) FILTER (WHERE observed) AS observed_labels,
           count(*) FILTER (WHERE status = 'right_censored_development_boundary') AS censored_labels,
           count(*) FILTER (WHERE observed AND NOT mature) AS labels_available_on_or_after_cutoff,
           count(*) FILTER (WHERE mature) AS labels_available_before_cutoff,
           count(*) FILTER (WHERE mature AND market_complete) AS market_rows_before_cutoff,
           count(*) FILTER (WHERE mature AND market_complete AND date_with_joint_support)
               AS market_rows_on_joint_dates_before_cutoff,
           count(*) FILTER (WHERE mature AND market_complete AND cfo_complete)
               AS joint_market_cfo_rows_before_cutoff,
           count(DISTINCT signal_date) FILTER (WHERE date_with_joint_support) AS joint_dates_before_cutoff
    FROM dated_support
    GROUP BY first_date, cutoff
    ORDER BY first_date
"""


def records(connection, sql):
    cursor = connection.execute(sql)
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def panel_receipt():
    with duckdb.connect() as connection:
        connection.execute("SET TimeZone = 'UTC'")
        inputs = {}
        for name in ("features", "labels"):
            path = SOURCE / f"development_{name}.parquet"
            connection.read_parquet(str(path)).create_view(name)
            counts = records(connection, f"""
                SELECT count(*) AS rows,
                       count(DISTINCT (signal_date, security_id)) AS distinct_keys,
                       count(*) FILTER (WHERE signal_date IS NULL OR security_id IS NULL) AS null_keys
                FROM {name}
            """)[0]
            if counts["rows"] != counts["distinct_keys"] or counts["null_keys"]:
                raise ValueError(f"{name}: ключи должны быть заполненными и уникальными")
            inputs[name] = {
                "path": str(path.relative_to(REPO)),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                **counts,
            }

        connection.execute("CREATE TEMP VIEW panel AS " + PANEL_SQL)
        summary = records(connection, """
            SELECT count(*) AS paired_rows,
                   count(DISTINCT signal_date) AS dates,
                   count(DISTINCT security_id) AS issues,
                   count(*) FILTER (WHERE observed) AS observed_labels,
                   count(*) FILTER (WHERE status = 'right_censored_development_boundary') AS censored_labels,
                   count(*) FILTER (WHERE NOT observed AND status != 'right_censored_development_boundary')
                       AS other_unknown_labels,
                   count(*) FILTER (WHERE observed IS DISTINCT FROM finite_label) AS status_value_mismatches,
                   count(*) FILTER (WHERE observed AND
                       (label_end_date IS NULL OR available_at_utc IS NULL OR label_end_date <= signal_date
                        OR CAST(available_at_utc AT TIME ZONE 'UTC' AS DATE) < CAST(label_end_date AS DATE)))
                       AS invalid_observed_label_dates
            FROM panel
        """)[0]
        paired_rows = summary["paired_rows"]
        if not paired_rows:
            raise ValueError("Панель признаков и меток пуста")
        if any(paired_rows != table["rows"] for table in inputs.values()):
            raise ValueError("Разные множества ключей в признаках и метках")
        if summary["status_value_mismatches"] or summary["invalid_observed_label_dates"]:
            raise ValueError("Нарушена согласованность статусов, значений или дат метки")

        periods = records(connection, COVERAGE_SQL)
        if sum(part["rows"] for part in periods) != summary["paired_rows"]:
            raise ValueError("Части разработки покрывают не все строки панели")

        return {
            "inputs": inputs,
            "market_features": list(MARKET_FEATURES),
            "fundamental_feature": FUNDAMENTAL_FEATURE,
            "summary": summary,
            "label_statuses": records(connection, """
                SELECT status, count(*) AS rows FROM panel GROUP BY status ORDER BY status
            """),
            "development_parts": periods,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Сверить пересчет с квитанцией result.json")
    args = parser.parse_args()
    result = panel_receipt()
    if args.check:
        if result != json.loads(RECEIPT.read_text(encoding="utf-8")):
            parser.exit(1, "Пересчет панели расходится с result.json\n")
        print("Проверка панели S03 пройдена")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
