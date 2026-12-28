"""Reconcile the frozen S02 analytical universe and development coverage by month."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path

import pandas as pd

from tools.data_foundation.s02_panel import issuer, symbol


ROOT = Path(__file__).resolve().parents[2]
RESEARCH = ROOT / "research"
BASE = RESEARCH / "data_foundation/s02"
ROUND3 = RESEARCH / "stages/s02/identity_round3/coverage_by_month.csv"
OUT = RESEARCH / "stages/s02/reconciled_coverage"
ARCHIVE_MONTHS = RESEARCH / "data_coverage_1990/monthly_source_coverage.csv"
ARCHIVE_MANIFEST = RESEARCH / "data_coverage_1990/manifest.json"
EARLY_CANDLES = RESEARCH / "stages/s02/extension_1990/monthly_dated_candles.csv"
EARLY_RELEASES = tuple(
    EARLY_CANDLES.parent / name / "result.json"
    for name in ("yahoo_1996_expansion", "kibot_daily_expansion", "yahoo_historical_symbols",
                 "issuer_price_lookup", "eodhd_aapl")
)
EARLY_WIDTH_COLUMNS = ("after_yahoo_1996", "after_kibot", "after_yahoo_symbols", "after_issuer_lookup", "after_eodhd")
KEY = ["signal_date", "security_id"]
IDENTITY = ["membership_accession", "issuer_name", "ticker", "provider_ticker"]
OUTCOMES = ["observed_archive_proxy", "unknown", "right_censored"]
ADMISSION_QUARANTINES = (
    RESEARCH / "stages/s02/mdt_identity/quarantine_keys.csv",
    RESEARCH / "stages/s02/identity_round2/admission_quarantine_keys.csv",
    RESEARCH / "stages/s02/identity_round3/admission_quarantine_keys.csv",
)
LABEL_QUARANTINES = tuple(
    RESEARCH / f"s02_identity_round{n}/label_quarantine_keys.csv" for n in (2, 3)
)
ADDITIONS = (
    RESEARCH / "stages/s02/early_coverage_round2/additional_admissions.csv",
    RESEARCH / "stages/s02/early_coverage_round3/additional_analytical_rows.csv",
)
AON = RESEARCH / "stages/s02/aon_overlay/development_outcomes_overlay.parquet"


def keyed_input(path, fields=()):
    columns = KEY + list(fields)
    data = (
        pd.read_csv(path, parse_dates=["signal_date"], usecols=columns)
        if path.suffix == ".csv"
        else pd.read_parquet(path, columns=columns)
    )
    assert data[KEY].notna().all().all(), path
    return data.set_index(KEY, verify_integrity=True)


def monthly_counts(index, months):
    return index.get_level_values("signal_date").value_counts().reindex(months, fill_value=0).astype("Int64")


def coverage_equal(computed, saved):
    pd.testing.assert_series_equal(computed, saved, check_names=False, check_dtype=False)


def validate_additions(batch, prior, filing, cutoffs, availability):
    assert not len(batch.index.intersection(prior.index))
    signal_dates = batch.index.get_level_values("signal_date")
    assert batch.membership_accession.eq(filing.reindex(signal_dates).to_numpy()).all()
    signal_at = cutoffs.reindex(signal_dates).to_numpy()
    for field in availability:
        known_at = pd.to_datetime(batch[field], utc=True)
        assert known_at.notna().all() and known_at.le(signal_at).all(), field
    identities = pd.concat([prior[IDENTITY], batch[IDENTITY]])
    assert identities[IDENTITY].notna().all().all()
    for field, normalize in (("issuer_name", issuer), ("ticker", symbol), ("provider_ticker", None)):
        values = identities[field].map(normalize) if normalize else identities[field]
        collisions = identities.reset_index().assign(match_key=values.to_numpy()).duplicated(
            ["signal_date", "match_key"], keep=False
        )
        assert not collisions.iloc[len(prior):].any(), field
    return identities


def longest_span(condition):
    groups = condition.ne(condition.shift(fill_value=False)).cumsum()
    longest = max((dates.index for _, dates in condition.loc[condition].groupby(groups[condition])),
                  key=len, default=None)
    if longest is None:
        return None
    return {"first_signal": longest[0].date().isoformat(),
            "last_signal": longest[-1].date().isoformat(), "months": len(longest)}


def checksum(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def append_early_releases(early, width):
    yahoo_1996, kibot, yahoo_symbols, issuer_lookup, eodhd = (json.loads(path.read_text()) for path in EARLY_RELEASES)
    assert kibot["prior_yahoo_result_sha256"] == checksum(EARLY_RELEASES[0])
    assert yahoo_symbols["previous_result_sha256"] == checksum(EARLY_RELEASES[1])
    assert eodhd["yahoo_result_sha256"] == checksum(EARLY_RELEASES[2])
    assert eodhd["previous_result_sha256"] == checksum(EARLY_RELEASES[3])
    assert eodhd["added_issue_months"] == sum(row["added_aapl"] for row in eodhd["windows"].values())
    counts = early.set_index("date").union_253.copy()
    members = early.set_index("date").members
    for column, release, old, new, total_before, total_after in (
        (EARLY_WIDTH_COLUMNS[0], yahoo_1996, "original_count", "augmented_count",
         "admitted_months_original", "admitted_months_augmented"),
        (EARLY_WIDTH_COLUMNS[1], kibot, "before", "after", "admitted_months_before", "admitted_months_after"),
        (EARLY_WIDTH_COLUMNS[2], yahoo_symbols, "before", "after", "admitted_months_before", "admitted_months_after"),
        (EARLY_WIDTH_COLUMNS[3], issuer_lookup, "before", "after", "admitted_months_before", "admitted_months_after"),
        (EARLY_WIDTH_COLUMNS[4], eodhd, "before", "after", "admitted_months_before", "admitted_months_after"),
    ):
        windows = pd.DataFrame.from_dict(release["windows"], orient="index")
        windows.index = pd.to_datetime(windows.index)
        assert release["minimum_names"] == width
        if release is not issuer_lookup:
            assert release["months"] == len(early)
        assert counts.ge(width).sum() == release[total_before]
        if release is kibot or release is yahoo_symbols:
            assert set(windows.index) == set(counts.index[counts.lt(width)])
        if release is eodhd:
            assert windows[new].sub(windows[old]).eq(windows.added_aapl.astype(int)).all()
        assert windows[old].eq(counts.loc[windows.index]).all()
        assert windows[new].ge(windows[old]).all() and windows[new].le(members.loc[windows.index]).all()
        counts.loc[windows.index] = windows[new]
        assert counts.ge(width).sum() == release[total_after]
        early[column] = counts.array
    early["reaches_width_after_yahoo_symbols"] = early.after_yahoo_symbols.ge(width)
    early["reaches_width_after_eodhd"] = counts.ge(width).array


def calendar_coverage(analytical, width):
    archive = pd.read_csv(ARCHIVE_MONTHS, parse_dates=["as_of"]).set_index("month")
    archive_manifest = json.loads(ARCHIVE_MANIFEST.read_text())
    snapshot_end = pd.Timestamp(archive_manifest["end"])
    assert snapshot_end == pd.Timestamp("2026-11-13") and archive.as_of.iloc[-1] == snapshot_end
    assert archive.index.tolist() == pd.period_range("1990-01", snapshot_end, freq="M").astype(str).tolist()
    assert archive.sessions.sum() == archive_manifest["sessions"]
    archive_kinds = ["complete_bar", "close_without_full_bar", "non_trade_flag", "missing_close"]
    coverage_equal(archive[archive_kinds].sum(axis=1), archive.expected_keys)
    assert archive[archive_kinds].sum().to_dict() == archive_manifest["totals"]
    archive["is_partial_month"] = archive.as_of.eq(snapshot_end)

    early = pd.read_csv(EARLY_CANDLES, parse_dates=["date"], usecols=["date", "members", "union_253"])
    early = early.set_index(early.date.dt.strftime("%Y-%m"))
    analytical_dates = analytical.index
    analytical = analytical.set_index(analytical_dates.strftime("%Y-%m"))
    assert early.index.equals(archive.index[:120])
    assert analytical.index.equals(archive.index[120:432])
    assert early.date.eq(archive.loc[early.index, "as_of"]).all()
    assert analytical_dates.equals(pd.DatetimeIndex(archive.loc[analytical.index, "as_of"]))
    assert analytical.index.is_unique and early.union_253.le(early.members).all()
    early["reaches_width"] = early.union_253.ge(width)
    early = early.astype({"members": "Int64", "union_253": "Int64", "reaches_width": "boolean"})
    append_early_releases(early, width)
    columns = ["outcome_scope", "expected_cohort_positions", "analytical_admitted",
               "passes_analytical_width", *OUTCOMES]
    analytical = analytical[columns].astype({"expected_cohort_positions": "Int64"})
    return archive.add_prefix("archive_").join(
        early.add_prefix("early_candle_"), validate="one_to_one"
    ).join(analytical.add_prefix("panel_"), validate="one_to_one")


def reconcile():
    protocol = json.loads((BASE / "protocol.json").read_text())
    base = pd.read_csv(BASE / "coverage_by_month.csv", parse_dates=["signal_date"]).set_index("signal_date")
    corrected = pd.read_csv(ROUND3, parse_dates=["signal_date"]).set_index("signal_date")
    months = base.index
    target_months = pd.period_range(protocol["target_start"], protocol["target_end"], freq="M")
    assert months.to_period("M").equals(target_months)
    assert months.equals(corrected.index)
    development = months <= pd.Timestamp(protocol["development_end"])
    cutoff = pd.to_datetime(base.signal_at_utc, utc=True)
    width = protocol["minimum_issue_count_for_wide_coverage"]
    min_fraction = protocol["minimum_development_proxy_fraction_for_diagnostics"]

    admissions = keyed_input(BASE / "admissions.parquet", IDENTITY + ["membership_cohort"])
    outcomes = keyed_input(BASE / "development_outcomes.parquet", ["outcome_category", "status"])
    quotes = keyed_input(BASE / "development_quote_receipts.parquet", ["next_session_quote_observed"])
    developed_keys = admissions.index[admissions.index.get_level_values("signal_date").isin(months[development])]
    assert outcomes.index.sort_values().equals(developed_keys.sort_values())
    assert outcomes.index.sort_values().equals(quotes.index.sort_values())
    assert set(outcomes.outcome_category.unique()) == set(OUTCOMES)
    assert admissions.groupby(level="signal_date").membership_accession.nunique().eq(1).all()
    assert admissions.groupby(level="signal_date").membership_cohort.nunique().eq(1).all()
    filing = admissions.groupby(level="signal_date").membership_accession.first()
    coverage_equal(admissions.groupby(level="signal_date").membership_cohort.first(), base.membership_cohort)

    aon = keyed_input(AON, ["outcome_category", "status"])
    pd.testing.assert_frame_equal(aon, outcomes.loc[aon.index])
    denied = pd.concat([keyed_input(path) for path in ADMISSION_QUARANTINES]).index
    labels = pd.concat([keyed_input(path) for path in LABEL_QUARANTINES]).index
    assert denied.is_unique and labels.is_unique and not len(denied.intersection(labels))
    assert denied.isin(developed_keys).all() and labels.isin(developed_keys).all()
    assert outcomes.loc[labels, "outcome_category"].eq("observed_archive_proxy").all()

    round2_fields = ["membership_available_at_utc", "ticker_available_at_utc", "cusip_available_at_utc"]
    round3_fields = ["membership_available_at_utc", "symbol_available_at_utc", "cusip_available_at_utc"]
    early2 = keyed_input(ADDITIONS[0], IDENTITY + round2_fields)
    early3 = keyed_input(
        ADDITIONS[1], ["membership_accession", "issuer_name", "dated_symbol", "johnbrick_ticker"] + round3_fields
    ).rename(columns={"dated_symbol": "ticker", "johnbrick_ticker": "provider_ticker"})
    early = early2.index.append(early3.index)
    assert early.is_unique and not len(early.intersection(admissions.index))
    assert early.get_level_values("signal_date").isin(months[development]).all()
    keep = admissions[~admissions.index.isin(denied)]
    after2 = validate_additions(early2, keep, filing, cutoff, round2_fields)
    analytical = validate_additions(early3, after2, filing, cutoff, round3_fields)

    kept_development = keep.index.intersection(developed_keys)
    final_outcomes = outcomes.outcome_category.loc[kept_development].copy()
    final_outcomes.loc[labels] = "unknown"
    final_outcomes = pd.concat([final_outcomes, pd.Series("unknown", index=early)])
    quote_status = quotes.next_session_quote_observed.astype("boolean")
    coverage_equal(quote_status.groupby(level="signal_date").sum(min_count=1).reindex(months),
                   base.next_session_quote_observed)
    kept_quotes = quote_status.loc[kept_development]

    result = base[["signal_at_utc", "membership_cohort", "expected_cohort_positions", "outcome_scope"]].copy()
    result["original_admitted"] = monthly_counts(admissions.index, months)
    coverage_equal(result.original_admitted, base.admitted)
    result["quarantined_admissions"] = monthly_counts(denied, months)
    result["quarantined_labels_to_unknown"] = monthly_counts(labels, months).where(development)
    result["additional_analytical_round2"] = monthly_counts(early2.index, months)
    result["additional_analytical_round3"] = monthly_counts(early3.index, months)
    result["analytical_admitted"] = monthly_counts(analytical.index, months)
    coverage_equal(monthly_counts(keep.index, months), corrected.admitted_all_identity_rounds)
    baseline_counts = result.original_admitted - result.quarantined_admissions
    coverage_equal(baseline_counts + result.additional_analytical_round2 + result.additional_analytical_round3,
                   result.analytical_admitted)
    assert result.analytical_admitted.le(result.expected_cohort_positions).all()
    result["unadmitted_disclosed"] = result.expected_cohort_positions - result.analytical_admitted
    result["analytical_admitted_fraction"] = result.analytical_admitted / result.expected_cohort_positions
    result["passes_analytical_width"] = result.analytical_admitted.ge(width)
    for category in OUTCOMES:
        original = outcomes.index[outcomes.outcome_category.eq(category)]
        result[f"original_{category}"] = monthly_counts(original, months).where(development)
        coverage_equal(result[f"original_{category}"], base[category])
        result[f"removed_{category}"] = monthly_counts(denied.intersection(original), months).where(development)
        result[category] = monthly_counts(final_outcomes.index[final_outcomes.eq(category)], months).where(development)
    coverage_equal(result.observed_archive_proxy, corrected.observed_proxy_all_identity_rounds)
    coverage_equal(result.loc[development, OUTCOMES].sum(axis=1), result.loc[development, "analytical_admitted"])
    archive_close_keys = {
        "next_session_archive_close_present": kept_quotes.index[kept_quotes.eq(True).fillna(False)],
        "next_session_archive_close_missing": kept_quotes.index[kept_quotes.eq(False).fillna(False)],
        "next_session_archive_close_not_checked": kept_quotes.index[kept_quotes.isna()].append(early),
    }
    for column, keys in archive_close_keys.items():
        result[column] = monthly_counts(keys, months).where(development)
    coverage_equal(result.loc[development, list(archive_close_keys)].sum(axis=1),
                   result.loc[development, "analytical_admitted"])
    mature = result.observed_archive_proxy + result.unknown
    result["mature_proxy_fraction"] = result.observed_archive_proxy / mature.where(mature.gt(0))
    outcome_diagnostic = result.passes_analytical_width & result.mature_proxy_fraction.ge(min_fraction)
    result["passes_development_proxy_diagnostic"] = outcome_diagnostic.where(development & mature.gt(0))

    assert result.loc[~development, "outcome_scope"].eq("coverage_only").all()
    assert result.loc[development, "outcome_scope"].eq("development").all()
    coverage_equal(result.loc[~development, "analytical_admitted"], base.loc[~development, "admitted"])
    calendar = calendar_coverage(result, width)
    inputs = (
        BASE / "protocol.json", BASE / "coverage_by_month.csv", BASE / "admissions.parquet",
        BASE / "development_outcomes.parquet", BASE / "development_quote_receipts.parquet", ROUND3, AON,
        *ADMISSION_QUARANTINES, *LABEL_QUARANTINES, *ADDITIONS, ARCHIVE_MONTHS, ARCHIVE_MANIFEST, EARLY_CANDLES,
        *EARLY_RELEASES,
    )
    receipt = {
        "source_commit": "24bef5519cc6a684aa3d687bd92b0bd2b6b6847b",
        "input_sha256": {str(path.relative_to(ROOT)): checksum(path) for path in inputs},
        "months": len(result),
        "development_months": int(development.sum()),
        "coverage_only_months": int((~development).sum()),
        "calendar_months": len(calendar),
        "calendar_months_through_2025": int((calendar.index < "2026-01").sum()),
        "archive_sessions": int(calendar.archive_sessions.sum()),
        "archive_partial_month_as_of": calendar.archive_as_of.iloc[-1].date().isoformat(),
        "early_candle_months": int(calendar.early_candle_union_253.notna().sum()),
        "early_candle_months_reaching_width": int(calendar.early_candle_reaches_width.sum()),
        "early_candle_months_reaching_width_by_release": {
            column: int(calendar[f"early_candle_{column}"].ge(width).sum())
            for column in EARLY_WIDTH_COLUMNS
        },
        "thresholds": {"analytical_width": width, "mature_proxy_fraction": min_fraction},
        "admissions_before": len(admissions), "admission_quarantine": len(denied),
        "label_quarantine_to_unknown": len(labels),
        "early_additions": [len(early2), len(early3)],
        "analytical_admissions_after": len(analytical),
        "development_analytical_admissions_after": len(final_outcomes),
        "coverage_only_admissions": int(result.loc[~development, "analytical_admitted"].sum()),
        "development_outcomes_after": {category: int(result[category].sum()) for category in OUTCOMES},
        "next_session_archive_close_status": {column: int(result[column].sum()) for column in archive_close_keys},
        "months_passing_analytical_width": int(result.passes_analytical_width.sum()),
        "continuous_analytical_width": longest_span(result.passes_analytical_width),
        "continuous_observed_proxy_width": longest_span(result.observed_archive_proxy.ge(width).fillna(False)),
        "months_passing_original_development_diagnostic": int(base.passes_development_coverage_diagnostic.eq(True).sum()),
        "months_passing_reconciled_development_diagnostic": int(result.passes_development_proxy_diagnostic.sum()),
        "width_status_changed_dates": months[result.passes_analytical_width.ne(base.passes_200)].strftime("%Y-%m-%d").tolist(),
    }
    return (
        {"coverage_by_month.csv": result.to_csv(float_format="%.10f"), "calendar_coverage.csv": calendar.to_csv()},
        receipt,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare recomputed outputs with the saved artifacts")
    args = parser.parse_args()
    outputs, receipt = reconcile()
    receipt["output_sha256"] = {name: sha256(content.encode()).hexdigest() for name, content in outputs.items()}
    outputs["verification.json"] = json.dumps(receipt, indent=2) + "\n"
    if not args.check:
        OUT.mkdir(parents=True, exist_ok=True)
    for name, text in outputs.items():
        path = OUT / name
        if args.check:
            assert path.read_bytes() == text.encode(), path
        else:
            path.write_text(text, encoding="utf-8")
    print(f"S02 coverage reconciled: {receipt['months']} months, {receipt['analytical_admissions_after']} analytical admissions")


if __name__ == "__main__":
    main()
