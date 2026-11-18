"""Freeze S03 as-of values and common price/fundamental rows. No outcomes or fits."""

import hashlib
import json
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "research/stage_close/s03"
RELEASE = ROOT / "data/release_v1"
LONG = ROOT / "data/long_history/fundamentals"
KEYS = ["signal_date", "security_id", "source_symbol"]
CFO = "operating_cashflow_total_to_assets_end"
EXACT = "reported_operating_cashflow_total_to_assets_end"
AGE = "assets_reference_age_days"
MAX_REPORT_AGE = 550


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def file_info(path):
    return {
        "path": path.relative_to(ROOT).as_posix(),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "bytes": path.stat().st_size,
    }


def assert_frozen(path, records):
    info = file_info(path)
    assert info["sha256"] == records[info["path"]], f"Unexpected input hash {path}"
    return info


def read_locked_release():
    root_manifest = load_json(RELEASE / "manifest.json")
    records = {item["path"]: item["sha256"] for item in root_manifest["files"]}
    fund_manifest_path = RELEASE / "fundamentals/component_manifest.json"
    features_manifest_path = RELEASE / "integration/component_manifest.json"
    frozen = [assert_frozen(path, records) for path in (fund_manifest_path, features_manifest_path)]
    fund = load_json(fund_manifest_path)
    integration = load_json(features_manifest_path)
    assert fund["status"] == "PASS" and fund["canonical_build_id"] == "issuer_layer_v5"
    records.update({item["path"]: item["sha256"] for item in fund["files"] + integration["outputs"]})
    paths = {name: ROOT / fund["main"][name] for name in (
        "annual", "values", "fundmonthly", "field_contracts", "verification",
    )}
    paths["integrated_values"] = ROOT / integration["pointers"]["features"]
    paths["integrated_contract"] = ROOT / "research/data_release_v1/integration/field_contract.json"
    paths["links"] = RELEASE / "identity/issuer_links.csv"
    paths["signals"] = RELEASE / "market_inputs/monthly_signals.csv"
    frozen += [assert_frozen(path, records) for path in paths.values()]
    assert load_json(paths["verification"])["status"] == "PASS"
    return paths, frozen


def verify_canonical(canonical, integrated, monthly, annual, links, fields):
    assert not canonical.duplicated(KEYS[:2]).any()
    assert not integrated.duplicated(KEYS[:2]).any()
    assert not monthly.duplicated(KEYS + ["feature"]).any()
    assert not monthly.research_mask_allowed.any() and not monthly.source_first_vintage_proven.any()
    assert monthly.value.notna().equals(monthly.status.eq("observed_asof_in_saved_snapshot"))
    observed = monthly.loc[monthly.value.notna()].copy()
    missing = monthly.loc[monthly.value.isna()]
    assert missing.absence_type.fillna("").ne("").all()
    assert missing.version_id.isna().all() and observed.absence_type.eq("").all()
    wide = monthly.pivot(index=KEYS, columns="feature", values="value")
    pd.testing.assert_frame_equal(
        wide[fields].sort_index(), canonical.set_index(KEYS)[fields].sort_index(), check_names=False,
    )
    integrated_joined = integrated.merge(canonical, on=KEYS, suffixes=("_integration", ""),
                                         validate="one_to_one", how="left", indicator=True)
    assert integrated_joined._merge.eq("both").all()
    pd.testing.assert_frame_equal(
        integrated_joined[[field + "_integration" for field in fields]].set_axis(fields, axis=1),
        integrated_joined[fields], check_exact=True,
    )
    version_columns = ["version_id", "feature", "security_id", "source_symbol", "cik", "period_end",
                       "source_filed", "available_date", "annual_value", "annual_admitted",
                       "link_valid_from", "link_valid_to_exclusive"]
    proved = observed.merge(
        annual[version_columns], on=KEYS[1:] + ["feature", "version_id"],
        suffixes=("", "_version"), validate="many_to_one", how="left", indicator=True,
    )
    assert proved._merge.eq("both").all() and proved.annual_admitted.all()
    assert proved.issuer_cik.eq(proved.cik).all()
    for field in ["period_end", "source_filed", "available_date"]:
        assert proved[field].eq(proved[field + "_version"]).all()
    period_end = pd.to_datetime(proved.period_end)
    filed = pd.to_datetime(proved.source_filed)
    available = pd.to_datetime(proved.available_date)
    signal = pd.to_datetime(proved.signal_date)
    age = (signal - period_end).dt.days
    assert filed.ge(period_end).all() and signal.gt(filed).all()
    assert available.eq(filed + pd.Timedelta(days=1)).all() and signal.ge(available).all()
    assert age.between(0, MAX_REPORT_AGE).all() and age.eq(proved.reporting_age_days).all()
    assert proved.value.eq(proved.annual_value.where(proved.feature.ne(AGE), age)).all()
    for column in ["signal_date", "available_date"]:
        assert proved[column].ge(proved.link_valid_from).all()
        assert proved[column].lt(proved.link_valid_to_exclusive).all()
    issuer_key = {
        (row.security_id, row.source_symbol, row.issuer_cik, row.valid_from, row.valid_to_exclusive)
        for row in links.loc[links.identity_admitted].itertuples(index=False)
    }
    recorded_links = proved[["security_id", "source_symbol", "cik", "link_valid_from",
                             "link_valid_to_exclusive"]].drop_duplicates()
    assert set(recorded_links.itertuples(index=False, name=None)) <= issuer_key
    return {"canonical_rows_checked": len(canonical), "observed_cells_linked_and_timed": len(observed),
            "missing_cells_with_reason": len(missing), "integrated_rows_exact_match": len(integrated),
            "canonical_fields": len(fields)}


def exact_facts(annual, long_source):
    exact = annual.loc[annual.feature.eq(CFO) & annual.derivation.eq("reported_exact_concept")].copy()
    assert exact.annual_admitted.all()
    raw_index = long_source.set_index(["cik", "accession", "period_start", "period_end", "filed"])
    assert raw_index.index.is_unique
    for row in exact.itertuples(index=False):
        assets, cfo = Decimal(row.denominator), Decimal(row.numerator)
        assert assets > 0 and float(cfo / assets) == row.annual_value
        parts = json.loads(row.components_json)
        assert {part["tag"] for part in parts} == {"NetCashProvidedByUsedInOperatingActivities", "Assets"}
        assert {part["unit"] for part in parts} == {"USD"}
        assert {part["accession"] for part in parts} == {row.accession}
        assert {part["period_end"] for part in parts} == {row.period_end}
        assert {part["form"] for part in parts} <= {"10-K", "10-K/A"}
        assert {part["cik"] for part in parts} == {row.cik}
        assert {part["period_start"] for part in parts} == {row.period_start, ""}
        assert 330 <= (date.fromisoformat(row.period_end) - date.fromisoformat(row.period_start)).days + 1 <= 400
        source = raw_index.loc[(row.cik, row.accession, row.period_start, row.period_end, row.source_filed)]
        assert source.cfo_usd == row.numerator and source.assets_usd == row.denominator
        assert source.source_sha256 == row.source_sha256 and source.available_date == row.available_date
    return exact


def latest_exact(candidates, signal, signal_day):
    available = [candidate for candidate in candidates if candidate.available_date <= signal]
    if not available:
        return "no_exact_report_observed_asof", None
    most_recent = max((candidate.period_end, candidate.source_filed) for candidate in available)
    newest = [candidate for candidate in available
              if (candidate.period_end, candidate.source_filed) == most_recent]
    age = (signal_day - date.fromisoformat(most_recent[0])).days
    assert age >= 0
    if age > MAX_REPORT_AGE:
        return "stale_reporting_period_over_550_days", None
    contexts = {(candidate.period_start, candidate.numerator, candidate.denominator) for candidate in newest}
    if len(contexts) != 1:
        return "ambiguous_latest_filing_or_annual_context", None
    record = max(newest, key=lambda candidate: (candidate.accession, candidate.version_id))
    assert record.source_filed < signal
    return "observed_asof_in_saved_snapshot", record


def select_exact(grid, exact, links):
    annual_by_link = defaultdict(list)
    for row in exact.itertuples(index=False):
        annual_by_link[(row.security_id, row.source_symbol, row.link_valid_from,
                        row.link_valid_to_exclusive)].append(row)
    links_by_key = defaultdict(list)
    for row in links.loc[links.identity_admitted].itertuples(index=False):
        links_by_key[(row.security_id, row.source_symbol)].append(row)
    parsed_signals = {signal: date.fromisoformat(signal) for signal in grid.signal_date.unique()}
    selections = []
    for signal, security, symbol in grid[KEYS].itertuples(index=False, name=None):
        active = [row for row in links_by_key[(security, symbol)]
                  if row.valid_from <= signal < row.valid_to_exclusive]
        assert len(active) <= 1
        if not active:
            selections.append((signal, security, symbol, None, None, None, None, None, None,
                               "identity_unresolved_or_outside_admitted_interval"))
            continue
        link = active[0]
        candidates = annual_by_link[(security, symbol, link.valid_from, link.valid_to_exclusive)]
        assert all(row.cik == link.issuer_cik and link.valid_from <= row.available_date < link.valid_to_exclusive
                   for row in candidates)
        status, chosen = latest_exact(candidates, signal, parsed_signals[signal])
        selected = (None, None, None, None, None) if chosen is None else (
            chosen.version_id, chosen.period_end, chosen.source_filed, chosen.available_date, chosen.annual_value,
        )
        selections.append((signal, security, symbol, link.issuer_cik, *selected, status))
    return pd.DataFrame(selections, columns=KEYS + ["issuer_cik", "version_id", "period_end", "source_filed",
                                                   "available_date", EXACT, "status"])


def coverage_tables(frame, signals, fields, exact_asof):
    counts = frame[KEYS + fields + [EXACT]].copy()
    counts["price_rows"] = 1
    counts["all_nine"] = counts[fields].notna().all(axis=1)
    counts["all_eight_economic"] = counts[[field for field in fields if field != AGE]].notna().all(axis=1)
    counts["exact_and_canonical_cfo"] = counts[[CFO, EXACT]].notna().all(axis=1)
    counts["exact_available_canonical_missing"] = counts[EXACT].notna() & counts[CFO].isna()
    counts["canonical_available_exact_missing"] = counts[CFO].notna() & counts[EXACT].isna()
    counts[fields + [EXACT]] = counts[fields + [EXACT]].notna()
    measures = counts.columns.difference(KEYS, sort=False)
    by_signal = counts.groupby("signal_date")[measures].sum().reindex(signals, fill_value=0).astype(int)
    assert len(by_signal) == 180 and by_signal.price_rows.sum() == len(frame)
    by_year = by_signal.groupby(by_signal.index.str[:4]).sum().rename_axis("year")
    by_year["calendar_signals"] = by_signal.groupby(by_signal.index.str[:4]).size()
    by_year["price_signals"] = by_signal.price_rows.gt(0).groupby(by_signal.index.str[:4]).sum()
    by_year["exact_cfo_signals"] = by_signal[EXACT].gt(0).groupby(by_signal.index.str[:4]).sum()
    by_year["min_exact_cfo_per_signal"] = by_signal[EXACT].groupby(by_signal.index.str[:4]).min()
    by_year["max_exact_cfo_per_signal"] = by_signal[EXACT].groupby(by_signal.index.str[:4]).max()
    by_year["exact_cfo_pct_of_price_rows"] = (100 * by_year[EXACT] / by_year.price_rows.where(by_year.price_rows.gt(0)))
    by_signal.to_csv(OUT / "v1_coverage_by_signal.csv")
    by_year.to_csv(OUT / "v1_coverage_by_year.csv", float_format="%.6f")
    exact_asof.groupby(["signal_date", "status"]).size().rename("rows").to_csv(OUT / "v1_exact_cfo_status_by_signal.csv")
    return by_signal, by_year


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    paths, frozen = read_locked_release()
    field_contract = load_json(paths["field_contracts"])
    fields = field_contract["default_predictor_fields"]
    price = [field for field in load_json(paths["integrated_contract"])["predictor_allowlist"] if field not in fields]
    signals = pd.read_csv(paths["signals"], usecols=["session_date"]).session_date.rename("signal_date")
    assert signals.is_unique
    canonical = pd.read_parquet(paths["values"], columns=KEYS + fields)
    integrated = pd.read_parquet(paths["integrated_values"], columns=KEYS + price + fields)
    monthly = pd.read_parquet(paths["fundmonthly"])
    annual = pd.read_parquet(paths["annual"])
    links = pd.read_csv(paths["links"], dtype={"issuer_cik": str}, keep_default_na=False)
    checks = verify_canonical(canonical, integrated, monthly, annual, links, fields)
    assert np.isfinite(integrated[price].to_numpy()).all()
    assert set(integrated.signal_date) <= set(signals)

    long_versions = LONG / "companyfacts_cfo_versions.parquet"
    exact = exact_facts(annual, pd.read_parquet(long_versions))
    grid = integrated[KEYS].sort_values(KEYS).reset_index(drop=True)
    exact_asof = select_exact(grid, exact, links)
    matrix = integrated.merge(exact_asof[KEYS + [EXACT]], on=KEYS, validate="one_to_one").sort_values(KEYS)
    assert len(matrix) == len(grid) and matrix[KEYS].reset_index(drop=True).equals(grid)
    assert exact_asof[EXACT].notna().equals(exact_asof.status.eq("observed_asof_in_saved_snapshot"))
    all_numeric = matrix[price + fields + [EXACT]].to_numpy(dtype=float)
    assert not np.isinf(all_numeric).any()
    exact_observed = exact_asof.loc[exact_asof[EXACT].notna()]
    checks["reported_cfo_annual_versions_from_two_extractions"] = len(exact)
    checks["reported_cfo_selected_and_timed_rows"] = len(exact_observed)
    checks["price_predictors_finite_cells"] = len(matrix) * len(price)
    checks["v1_dates_verified"] = len(signals)

    matrix.to_parquet(OUT / "v1_price_and_fundamental_matrix.parquet", index=False, compression="zstd")
    exact_asof.to_parquet(OUT / "v1_reported_cfo_provenance.parquet", index=False, compression="zstd")
    by_signal, yearly = coverage_tables(matrix, signals, fields, exact_asof)
    raw_coverage_path = LONG / "v1_raw_coverage_by_fiscal_year.csv"
    raw_coverage = pd.read_csv(raw_coverage_path)
    early = raw_coverage.loc[raw_coverage.fiscal_end_year.between(2000, 2006) & raw_coverage.feature.eq("cfo_to_assets")]
    assert len(early) == 7 and early.ciks_with_feature_any_filing_lag.eq(0).all()
    examples_path = LONG / "verified_examples.csv"
    examples = pd.read_csv(examples_path)
    assert len(examples) == 5 and np.allclose(examples.cfo_usd_millions / examples.assets_usd_millions,
                                             examples.cfo_to_assets, rtol=1e-14, atol=1e-15)
    assert pd.to_datetime(examples.earliest_available_date).eq(pd.to_datetime(examples.filed) + pd.Timedelta(days=1)).all()
    checks["primary_examples_ratio_and_date_recomputed"] = len(examples)
    checks["early_snapshot_empty_fiscal_years"] = len(early)

    save_json(OUT / "contract.json", {
        "keys": KEYS, "price_predictors": price, "canonical_fundamental_predictors": fields,
        "price_control_same_rows": f"Select rows with {EXACT} available and use only price_predictors. "
                                   "For any alternative field or bundle, define its support identically for both models.",
        "primary_fundamental_candidate": EXACT,
        "reported_cfo": {
            "formula": "US GAAP NetCashProvidedByUsedInOperatingActivities / Assets",
            "unit": "ratio of USD amounts, signed numerator and strictly positive assets",
            "basis": "Reported total operating cash flow including discontinued activities. No reconstructed numerator.",
            "period": "330-400 days inclusive on 10-K or 10-K/A, matched to same CIK, accession and period-end assets",
            "selection": "Latest period-end then latest filing visible strictly before signal; same-day conflicting contexts and values remain missing. If identical choose latest accession/version ID deterministically.",
            "availability": "Later component filing date plus one calendar day, both availability and signal inside the same admitted dated issuer interval",
            "maximum_reporting_age_calendar_days": MAX_REPORT_AGE,
            "missing": "Retain null and separate status; neither fill nor feed a missingness flag to the model",
            "source": paths["annual"].relative_to(ROOT).as_posix(),
            "provenance": "v1_reported_cfo_provenance.parquet, version_id joins the source on security_id, source_symbol, version_id and the canonical CFO feature name",
        },
        "field_definitions": paths["field_contracts"].relative_to(ROOT).as_posix(),
        "canonical_provenance": paths["fundmonthly"].relative_to(ROOT).as_posix(),
        "canonical_provenance_key": KEYS + ["feature"],
        "diagnostics_not_predictors": field_contract["forbidden_predictor_fields"] +
                                      ["status", "version_id", "available_date", "source_filed", "issuer_cik"],
        "period": [str(signals.iloc[0]), str(signals.iloc[-1])],
        "first_vintage_complete": False, "targets_read": False, "fits": 0,
    })
    save_json(OUT / "verification.json", {
        "status": "PASS", "checks": checks, "fits": 0, "targets_read": False,
        "first_price_signal": str(matrix.signal_date.min()),
        "first_exact_cfo_signal": str(exact_observed.signal_date.min()),
        "price_signals": int(by_signal.price_rows.gt(0).sum()),
        "exact_cfo_signals": int(by_signal[EXACT].gt(0).sum()),
        "distinct_price_securities": int(matrix.security_id.nunique()),
        "distinct_exact_cfo_securities": int(exact_observed.security_id.nunique()),
        "total_price_rows": len(matrix), "total_selected_exact_cfo_rows": len(exact_observed),
        "canonical_cfo_on_price_rows": int(matrix[CFO].notna().sum()),
        "all_nine_on_price_rows": int(by_signal.all_nine.sum()),
        "all_eight_economic_on_price_rows": int(by_signal.all_eight_economic.sum()),
        "exact_and_canonical_cfo_rows": int(by_signal.exact_and_canonical_cfo.sum()),
        "calendar_years": list(yearly.index),
    })
    input_fingerprints = frozen + [file_info(path) for path in (long_versions, raw_coverage_path, examples_path)]
    products = [OUT / name for name in (
        "v1_price_and_fundamental_matrix.parquet", "v1_reported_cfo_provenance.parquet",
        "v1_coverage_by_signal.csv", "v1_coverage_by_year.csv", "v1_exact_cfo_status_by_signal.csv",
        "contract.json", "verification.json",
    )]
    save_json(OUT / "manifest.json", {
        "scope": "S03 dated v1 fundamentals and matched price control", "inputs": input_fingerprints,
        "outputs": [file_info(path) for path in products], "script": file_info(Path(__file__).resolve()),
        "command": "python tools/stage_close/s03.py", "random_seed": None, "fits": 0,
    })
    print((OUT / "verification.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
