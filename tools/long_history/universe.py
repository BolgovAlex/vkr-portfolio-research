"""Rebuild dated S&P 500 candidate membership from local pinned source snapshots."""

import argparse
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import quote

import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / ".research_work/long_history/universe/source"
MARKET = ROOT / "data/long_history/market"
OUTPUT = ROOT / "data/long_history/universe"
REPORT = ROOT / "research/long_history"
FJA_COMMIT = "a2430f2af0c79ddf0748e91de11bdeb1616ab5a7"
JOHNBRICK_COMMIT = "25b21604fdd167824c32370070232971c0391de0"
FIRST = "2000-01-01"
LAST = "2025-12-31"
ARCHIVE = re.compile(r"-\d{6}$")
FJA_RAW = f"https://raw.githubusercontent.com/fja05680/sp500/{FJA_COMMIT}/"
JOHN_RAW = f"https://raw.githubusercontent.com/Johnbrick123/sp500-data/{JOHNBRICK_COMMIT}/"
JOHN_RELEASE = "https://github.com/Johnbrick123/sp500-data/releases/download/data/"
WRDS_URL = "https://wrds-www.wharton.upenn.edu/classroom/sp500-introduction/over-time/"
SOURCE_SPEC = {
    "fja_snapshot.csv": (
        FJA_RAW + quote("S&P 500 Historical Components & Changes (Updated).csv"),
        "36326709d46d6cd25834de5df457b16f5f96fad3a06b9beac28f7b88aa0b0d54",
    ),
    "fja_intervals.csv": (
        FJA_RAW + "sp500_ticker_start_end.csv",
        "b2f4fe2f2e4dce8eaf0eb4fbd3946a32a20c1ddfe69687dfca3b6b59a0b71f9f",
    ),
    "johnbrick_membership_intervals.parquet": (
        JOHN_RELEASE + "membership_intervals.parquet",
        "83141f0c7d9eb69793db60694432426ea94eaa8c92e7e50c741bb5f605c48d54",
    ),
    "johnbrick_renames.csv": (
        JOHN_RELEASE + "renames.csv",
        "e571766f6f362e38d61d7c24d16e5d99db3776b7faea1b94d0c7b0e202d327a0",
    ),
    "johnbrick_exit_gaps.csv": (
        JOHN_RELEASE + "exit_gaps.csv",
        "7fd978df63316793d0b9c7497ba13aa48789f71c02b2db919e884fb0f215364a",
    ),
    "johnbrick_no_trade_days.csv": (
        JOHN_RELEASE + "no_trade_days.csv",
        "e6ce9efaeea91b3e3e8198a6a3b20bf56d217e82fe83c83b133fab27492de2f1",
    ),
    "johnbrick_recycled_tickers.csv": (
        JOHN_RELEASE + "recycled_tickers.csv",
        "58cf35bc54c5c7d93c5ea60039965bc4293cf8fdfb29bedef0b8aac369c16375",
    ),
    "johnbrick_crsp_identity.csv": (
        JOHN_RELEASE + "crsp_identity.csv",
        "7872cc7dddcf8465cfa4c340c36bab7e8a1b57c376395fd02b54e96bdaf28fc3",
    ),
    "wrds_changes.html": (
        WRDS_URL,
        "0e660577e755b265c647e2f4c895fe9aba34a0b5528eb9e689c9992c8f2c4bed",
    ),
}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_sources(input_dir):
    observed = {}
    for name, (url, expected) in SOURCE_SPEC.items():
        path = input_dir / name
        actual = sha256(path)
        if actual != expected:
            raise ValueError(f"Source version differs for {path}: {actual}")
        observed[name] = {"url": url, "bytes": path.stat().st_size, "sha256": actual}
    return observed


def load_calendars(market_dir):
    sessions = pd.read_csv(market_dir / "sessions.csv", usecols=["date", "month", "in_target_window", "is_month_end"])
    sessions = sessions.loc[sessions.date.between(FIRST, LAST)].copy()
    signals = pd.read_csv(market_dir / "monthly_signals.csv", usecols=["date", "month", "signal_at_utc"])
    assert sessions.date.is_unique and sessions.date.is_monotonic_increasing
    assert len(sessions) == 6539 and sessions.in_target_window.all()
    assert signals.month.tolist() == pd.period_range("2000-01", "2025-12", freq="M").astype(str).tolist()
    assert signals.date.tolist() == sessions.groupby("month").date.max().tolist()
    assert signals.date.tolist() == sessions.loc[sessions.is_month_end, "date"].tolist()
    return sessions, signals


def read_johnbrick(path):
    data = pd.read_parquet(path)
    assert list(data.columns) == ["ticker", "start", "end"]
    assert data.ticker.ne("").all() and data.start.notna().all()
    assert (data.end.isna() | data.end.gt(data.start)).all()
    assert not data.duplicated().any()
    data = data.sort_values(["ticker", "start"], ignore_index=True)
    previous = data.groupby("ticker").end.shift()
    assert (data.groupby("ticker").cumcount().eq(0) | previous.le(data.start)).all()
    data = data.rename(columns={"start": "membership_start", "end": "membership_end_exclusive"})
    for column in ["membership_start", "membership_end_exclusive"]:
        data[column] = data[column].dt.strftime("%Y-%m-%d").fillna("")
    data["membership_spell_id"] = data.ticker + "@" + data.membership_start
    data["archived_source_label"] = data.ticker.str.contains(ARCHIVE)
    return data


def read_fja(input_dir):
    snapshots = pd.read_csv(input_dir / "fja_snapshot.csv", keep_default_na=False)
    intervals = pd.read_csv(input_dir / "fja_intervals.csv", keep_default_na=False)
    assert snapshots.date.is_unique and snapshots.date.is_monotonic_increasing
    assert snapshots.tickers.ne("").all()
    assert (intervals.end_date.eq("") | intervals.end_date.gt(intervals.start_date)).all()
    assert not intervals.duplicated().any()
    rosters = []
    duplicate_symbols = 0
    for labels in snapshots.tickers.str.split(","):
        roster = set(labels)
        duplicate_symbols += len(labels) - len(roster)
        rosters.append(roster)
    return snapshots.assign(roster=rosters), intervals, duplicate_symbols


def members_on(intervals, date, start="membership_start", end="membership_end_exclusive", include_end=False):
    end_date = intervals[end]
    before_end = end_date.ge(date) if include_end else end_date.gt(date)
    return intervals.loc[intervals[start].le(date) & (end_date.eq("") | before_end)]


def normalize(label, aliases):
    simplified = ARCHIVE.sub("", label)
    simplified = aliases.get(label, aliases.get(simplified, simplified))
    return re.sub(r"[-/]", ".", simplified)


def compare_months(signals, johnbrick, snapshots, fja, aliases):
    last_snapshots = pd.merge_asof(
        signals[["date"]].assign(search_date=lambda d: pd.to_datetime(d.date)),
        snapshots.assign(search_date=lambda d: pd.to_datetime(d.date)).rename(columns={"date": "snapshot_date"}),
        on="search_date",
        direction="backward",
    ).set_index("date")
    comparisons = []
    gaps = []
    monthly_rows = []
    for s in signals.itertuples(index=False):
        active = members_on(johnbrick, s.date)
        assert len(active) > 0 and active.ticker.is_unique
        monthly_rows.append(active.assign(date=s.date, month=s.month, signal_at_utc=s.signal_at_utc))
        j_labels = set(active.ticker)
        snapshot = last_snapshots.loc[s.date]
        raw = snapshot.roster
        f_labels = set(members_on(fja, s.date, start="start_date", end="end_date").ticker)
        f_inclusive = set(members_on(fja, s.date, start="start_date", end="end_date", include_end=True).ticker)
        j_norm = {normalize(t, aliases) for t in j_labels}
        f_norm = {normalize(t, aliases) for t in raw}
        comparisons.append({
            "date": s.date,
            "month": s.month,
            "johnbrick_members": len(j_labels),
            "fja_snapshot_date": snapshot.snapshot_date,
            "fja_snapshot_age_calendar_days": (pd.Timestamp(s.date) - pd.Timestamp(snapshot.snapshot_date)).days,
            "fja_snapshot_members": len(raw),
            "fja_half_open_interval_members": len(f_labels),
            "fja_interval_vs_snapshot_symdiff": len(f_labels ^ raw),
            "fja_closed_interval_vs_snapshot_symdiff": len(f_inclusive ^ raw),
            "literal_common_labels": len(j_labels & raw),
            "normalized_common_labels": len(j_norm & f_norm),
            "normalized_johnbrick_only": len(j_norm - f_norm),
            "normalized_fja_only": len(f_norm - j_norm),
            "johnbrick_normalization_collisions": len(j_labels) - len(j_norm),
            "fja_normalization_collisions": len(raw) - len(f_norm),
        })
        gaps.append({
            "date": s.date,
            "johnbrick_only_raw_labels": "|".join(sorted(j_labels - raw)),
            "fja_only_raw_labels": "|".join(sorted(raw - j_labels)),
            "johnbrick_only_normalized_labels": "|".join(sorted(j_norm - f_norm)),
            "fja_only_normalized_labels": "|".join(sorted(f_norm - j_norm)),
            "fja_half_open_only_labels": "|".join(sorted(f_labels - raw)),
            "fja_snapshot_only_labels": "|".join(sorted(raw - f_labels)),
        })
    monthly = pd.concat(monthly_rows, ignore_index=True)
    assert not monthly.duplicated(["date", "ticker"]).any()
    assert monthly.date.ge(monthly.membership_start).all()
    assert (monthly.membership_end_exclusive.eq("") | monthly.date.lt(monthly.membership_end_exclusive)).all()
    return monthly, pd.DataFrame(comparisons), pd.DataFrame(gaps)


def evaluate_sessions(sessions, intervals):
    starts = pd.to_datetime(intervals.membership_start).sort_values().to_numpy()
    ends = pd.to_datetime(intervals.membership_end_exclusive.replace("", None)).dropna().sort_values().to_numpy()
    dates = pd.to_datetime(sessions.date).to_numpy()
    counts = starts.searchsorted(dates, side="right") - ends.searchsorted(dates, side="right")
    return sessions[["date", "month"]].assign(johnbrick_members=counts)


def compare_wrds(spans, sessions, signals, input_dir):
    tables = pd.read_html(input_dir / "wrds_changes.html", flavor="lxml")
    wrds = pd.concat(tables, ignore_index=True).rename(
        columns={"SP500 Start": "wrds_start", "SP500 End": "wrds_last", "PERMNO": "permno"}
    )
    wrds = wrds.drop_duplicates(subset=["permno", "wrds_start", "wrds_last"])
    clip = wrds.wrds_last.max()
    assert clip == "2022-12-30" and len(tables) == 64
    partial_counts = []
    for date in signals.loc[signals.date.le(clip), "date"]:
        active = wrds.loc[wrds.wrds_start.le(date) & wrds.wrds_last.ge(date)]
        partial_counts.append({"date": date, "wrds_partial_active_permnos": active.permno.nunique()})
    partial_counts = pd.DataFrame(partial_counts)

    ids = pd.read_csv(input_dir / "johnbrick_crsp_identity.csv", usecols=["label", "permno"])
    ids["ticker"] = ids.label.str.replace(r"_crsp$", "", regex=True)
    dates = sessions.date.tolist()
    preceding_session = dict(zip(dates[1:], dates[:-1]))
    ends = spans.assign(johnbrick_last=spans.membership_end_exclusive.map(preceding_session).fillna(""))
    both = ends.merge(ids, on="ticker").merge(wrds, on="permno")
    comparable = both.loc[
        both.wrds_start.le(both.johnbrick_last)
        & both.membership_start.le(both.wrds_last)
        & both.wrds_last.lt(clip)
    ].copy()
    comparable["johnbrick_minus_wrds_days"] = (
        pd.to_datetime(comparable.johnbrick_last) - pd.to_datetime(comparable.wrds_last)
    ).dt.days
    summary = {
        "wrds_tables": len(tables),
        "wrds_unique_permno_spans": len(wrds),
        "wrds_months_in_scope": len(partial_counts),
        "wrds_first_month_active_permnos": int(partial_counts.wrds_partial_active_permnos.iloc[0]),
        "wrds_last_month_active_permnos": int(partial_counts.wrds_partial_active_permnos.iloc[-1]),
        "wrds_vendor_id_pairs_with_observable_last_session": len(comparable),
        "wrds_matching_last_session_pairs": int(comparable.johnbrick_minus_wrds_days.eq(0).sum()),
        "wrds_last_session_offset_distribution_calendar_days": {
            str(k): int(v) for k, v in comparable.johnbrick_minus_wrds_days.value_counts().sort_index().items()
        },
    }
    detail_cols = ["ticker", "label", "permno", "membership_start", "membership_end_exclusive", "johnbrick_last", "wrds_start", "wrds_last", "johnbrick_minus_wrds_days"]
    return partial_counts, comparable[detail_cols], summary


def summarize(spans, monthly, comparisons, daily, input_dir):
    first_roster = set(monthly.loc[monthly.date.eq(monthly.date.min()), "ticker"])
    last_roster = set(monthly.loc[monthly.date.eq(LAST), "ticker"])
    exits = pd.read_csv(input_dir / "johnbrick_exit_gaps.csv", keep_default_na=False)
    no_trades = pd.read_csv(input_dir / "johnbrick_no_trade_days.csv", keep_default_na=False)
    assert {"date", "ticker"}.issubset(no_trades.columns)
    monthly_no_trades = monthly.merge(no_trades[["date", "ticker"]].drop_duplicates(), on=["date", "ticker"])
    return {
        "first_signal": monthly.date.min(),
        "last_signal": monthly.date.max(),
        "signals": monthly.date.nunique(),
        "candidate_rows": len(monthly),
        "distinct_monthly_source_labels": monthly.ticker.nunique(),
        "monthly_member_min": int(comparisons.johnbrick_members.min()),
        "monthly_member_max": int(comparisons.johnbrick_members.max()),
        "monthly_member_mean": float(comparisons.johnbrick_members.mean()),
        "first_month_members": len(first_roster),
        "last_month_members": len(last_roster),
        "first_month_labels_also_in_last_month": len(first_roster & last_roster),
        "monthly_labels_absent_at_final_signal": int(monthly.ticker.nunique() - len(last_roster)),
        "monthly_archived_source_labels": monthly.loc[monthly.archived_source_label, "ticker"].nunique(),
        "monthly_archived_rows": int(monthly.archived_source_label.sum()),
        "monthly_candidate_rows_flagged_no_trade": len(monthly_no_trades),
        "source_exit_gap_rows_in_window": int(exits.removed.between(FIRST, LAST).sum()),
        "sessions": len(daily),
        "daily_member_min": int(daily.johnbrick_members.min()),
        "daily_member_max": int(daily.johnbrick_members.max()),
        "daily_candidate_rows": int(daily.johnbrick_members.sum()),
        "label_intervals_intersecting_target": len(spans),
        "distinct_labels_on_intersecting_intervals": spans.ticker.nunique(),
        "source_labels_with_multiple_target_intervals": int(spans.ticker.value_counts().gt(1).sum()),
        "fja_monthly_min": int(comparisons.fja_snapshot_members.min()),
        "fja_monthly_max": int(comparisons.fja_snapshot_members.max()),
        "fja_max_snapshot_age_calendar_days": int(comparisons.fja_snapshot_age_calendar_days.max()),
        "fja_half_open_comparison_differing_months": int(comparisons.fja_interval_vs_snapshot_symdiff.ne(0).sum()),
        "fja_closed_comparison_differing_months": int(comparisons.fja_closed_interval_vs_snapshot_symdiff.ne(0).sum()),
        "normalized_exact_months": int((comparisons.normalized_johnbrick_only.eq(0) & comparisons.normalized_fja_only.eq(0)).sum()),
        "normalized_common_rows": int(comparisons.normalized_common_labels.sum()),
        "normalized_johnbrick_only_rows": int(comparisons.normalized_johnbrick_only.sum()),
        "normalized_fja_only_rows": int(comparisons.normalized_fja_only.sum()),
        "johnbrick_collision_months": int(comparisons.johnbrick_normalization_collisions.ne(0).sum()),
        "fja_collision_months": int(comparisons.fja_normalization_collisions.ne(0).sum()),
    }


def build(input_dir, market_dir, output_dir, report_dir):
    source_details = verify_sources(input_dir)
    sessions, signals = load_calendars(market_dir)
    johnbrick = read_johnbrick(input_dir / "johnbrick_membership_intervals.parquet")
    snapshots, fja, duplicates = read_fja(input_dir)
    rename_file = pd.read_csv(input_dir / "johnbrick_renames.csv", keep_default_na=False)
    assert rename_file.old.is_unique
    aliases = rename_file.set_index("old").new.to_dict()
    monthly, comparisons, gaps = compare_months(signals, johnbrick, snapshots, fja, aliases)
    daily = evaluate_sessions(sessions, johnbrick)
    assert daily.loc[daily.date.isin(monthly.date), "johnbrick_members"].tolist() == comparisons.johnbrick_members.tolist()
    ends = johnbrick.membership_end_exclusive
    spans = johnbrick.loc[johnbrick.membership_start.le(LAST) & (ends.eq("") | ends.gt(FIRST))].copy()
    wrds_counts, wrds_detail, wrds_summary = compare_wrds(spans, sessions, signals, input_dir)
    comparisons = comparisons.merge(wrds_counts, on="date", how="left")
    comparisons["wrds_partial_active_permnos"] = comparisons.wrds_partial_active_permnos.astype("Int64")
    calendar_dates = set(sessions.date)
    summary = summarize(spans, monthly, comparisons, daily, input_dir)
    summary.update(wrds_summary)
    summary.update({
        "fja_snapshot_source_rows": len(snapshots),
        "fja_source_duplicate_entries": duplicates,
        "johnbrick_source_intervals": len(johnbrick),
        "johnbrick_source_labels": johnbrick.ticker.nunique(),
        "johnbrick_non_session_starts_in_window": int((spans.membership_start.between(FIRST, LAST) & ~spans.membership_start.isin(calendar_dates)).sum()),
        "johnbrick_non_session_ends_in_window": int((spans.membership_end_exclusive.between(FIRST, LAST) & ~spans.membership_end_exclusive.isin(calendar_dates)).sum()),
    })
    output_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)
    keys = ["ticker", "date", "month", "signal_at_utc", "membership_start", "membership_end_exclusive", "membership_spell_id", "archived_source_label"]
    monthly[keys].to_csv(output_dir / "monthly_membership.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
    spans.to_csv(output_dir / "membership_intervals.csv", index=False)
    gaps.to_csv(output_dir / "monthly_membership_disagreements.csv", index=False)
    wrds_detail.to_csv(output_dir / "wrds_membership_end_comparison.csv", index=False)
    comparisons.to_csv(report_dir / "universe_monthly_coverage.csv", index=False)
    daily.to_csv(report_dir / "universe_daily_coverage.csv", index=False)
    names = ["monthly_membership.csv.gz", "membership_intervals.csv", "monthly_membership_disagreements.csv", "wrds_membership_end_comparison.csv"]
    manifest = {
        "status": "candidate_membership_reconstruction",
        "data_handling": "Local research use. Redistribution rights of all upstream inputs have not been confirmed.",
        "upstream_source_code": {"fja05680/sp500": FJA_COMMIT, "Johnbrick123/sp500-data": JOHNBRICK_COMMIT},
        "johnbrick_release_tag": "data",
        "johnbrick_release_id": 392203743,
        "johnbrick_release_asset_ids": {
            "membership_intervals.parquet": 757722523,
            "renames.csv": 757722595,
            "exit_gaps.csv": 757723341,
            "no_trade_days.csv": 757723284,
            "recycled_tickers.csv": 757722500,
            "crsp_identity.csv": 644666552,
        },
        "inputs": source_details,
        "calendar_sha256": {name: sha256(market_dir / name) for name in ["sessions.csv", "monthly_signals.csv"]},
        "code_sha256": sha256(Path(__file__)),
        "local_output_sha256": {name: sha256(output_dir / name) for name in names},
        "report_sha256": {name: sha256(report_dir / name) for name in ["universe_monthly_coverage.csv", "universe_daily_coverage.csv"]},
        "summary": summary,
    }
    (report_dir / "universe_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=INPUT)
    parser.add_argument("--market-dir", type=Path, default=MARKET)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    parser.add_argument("--report-dir", type=Path, default=REPORT)
    args = parser.parse_args()
    build(args.input_dir, args.market_dir, args.output_dir, args.report_dir)
