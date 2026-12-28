"""Reproduce scoped issue-identity exclusions on the frozen S02 panel."""

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / "research/stages/s02/identity_round2"
FOUNDATION = ROOT / "research/data_foundation"
ADMISSIONS = FOUNDATION / "s02/admissions.parquet"
WINDOWS = FOUNDATION / "s02_daily/development_signal_windows.parquet"
FEATURES = FOUNDATION / "s02/price_features.parquet"
OUTCOMES = FOUNDATION / "s02/development_outcomes.parquet"
COVERAGE = FOUNDATION / "s02/coverage_by_month.csv"
BASE_MANIFEST = FOUNDATION / "manifest.json"
AON_MANIFEST = ROOT / "research/stages/s02/aon_overlay/manifest.json"
MDT_MANIFEST = ROOT / "research/stages/s02/mdt_identity/result.json"
MDT_KEYS = ROOT / "research/stages/s02/mdt_identity/quarantine_keys.csv"
COHORT_TARGETS = ROOT / "research/studies/partial_rebalance/targets.csv"
COHORT_WEIGHTS = ROOT / "research/studies/kelly_uncertainty/weights.csv"
KEYS = ["signal_date", "security_id"]
TICKER = "provider_ticker"
OBSERVED = "observed_archive_proxy"
POSITIVE_WEIGHT = 1e-10


def load_events(protocol):
    events = pd.DataFrame(protocol["events"])
    for column in ["first_unsafe_old_session", "first_safe_new_session", "known_at_utc"]:
        events[column] = pd.to_datetime(events[column])
    for event in events.itertuples(index=False):
        eastern = datetime.fromisoformat(event.edgar_acceptance_et).replace(tzinfo=ZoneInfo("America/New_York"))
        assert eastern == event.known_at_utc
    assert events.id.is_unique and not events.duplicated(["ticker", "old"]).any()
    assert not events.duplicated(["ticker", "new"]).any()
    assert events.first_unsafe_old_session.le(events.first_safe_new_session).all()
    return events


def frozen_inputs():
    locked = {record["path"]: record["sha256"] for record in load_json(BASE_MANIFEST)["inputs"]}
    locked[COVERAGE.relative_to(ROOT).as_posix()] = load_json(AON_MANIFEST)["input_hashes"][
        COVERAGE.relative_to(ROOT).as_posix()]
    locked[MDT_KEYS.relative_to(ROOT).as_posix()] = load_json(MDT_MANIFEST)["output"]["sha256"]
    paths = [ADMISSIONS, WINDOWS, FEATURES, OUTCOMES, COVERAGE, MDT_KEYS]
    inputs = [file_info(path) for path in paths]
    for record in inputs:
        assert record["sha256"] == locked[record["path"]], f"Input version changed: {record['path']}"
    return inputs + [file_info(path) for path in (BASE_MANIFEST, MDT_MANIFEST, AON_MANIFEST)]


def key_index(rows):
    return pd.MultiIndex.from_frame(rows[KEYS])


def relation(rows, events, side):
    return rows.merge(events, left_on=[TICKER, "security_id"], right_on=["ticker", side],
                      validate="many_to_one")


def quarantine_admissions(rows, events):
    old = relation(rows, events, "old")
    old = old.loc[old.signal_at_utc.ge(old.known_at_utc) &
                  old.signal_date.ge(old.first_unsafe_old_session)]
    new = relation(rows, events, "new")
    new = new.loc[new.signal_at_utc.ge(new.known_at_utc) &
                  new.signal_date.ge(new.first_safe_new_session) &
                  new.first_session.lt(new.first_safe_new_session)]
    columns = KEYS + [TICKER, "signal_at_utc", "first_session", "id", "known_at_utc",
                      "first_unsafe_old_session", "first_safe_new_session", "new",
                      "membership_accession", "membership_report_date", "cusip_evidence_accession"]
    flagged = pd.concat([old[columns].assign(reason="old_issue_after_published_change"),
                         new[columns].assign(reason="successor_warmup_crosses_issue_boundary")])
    assert not flagged.duplicated(KEYS).any()
    return flagged.rename(columns={"id": "event_id", "new": "successor_security_id"}).sort_values(KEYS)


def quarantine_labels(outcomes, events, admission_quarantine):
    old = relation(outcomes, events, "old")
    crossing = old.loc[old.signal_date.lt(old.first_unsafe_old_session) &
                       old.label_end_date.ge(old.first_unsafe_old_session) &
                       old.available_at_utc.ge(old.known_at_utc) &
                       old.outcome_category.eq(OBSERVED)].copy()
    crossing = crossing.loc[~key_index(crossing).isin(key_index(admission_quarantine))]
    fields = KEYS + [TICKER, "label_end_date", "available_at_utc", "id", "known_at_utc",
                    "first_unsafe_old_session", "provider_adjusted_return_proxy"]
    return (crossing[fields].rename(columns={"id": "event_id", "provider_adjusted_return_proxy": "frozen_proxy"})
            .assign(reason="label_crosses_issue_boundary").sort_values(KEYS))


def verify_prefixes(rows, events, full, signal_clocks):
    clocks = signal_clocks.drop_duplicates().sort_values()
    for cutoff in clocks:
        prefix = rows.loc[rows.signal_at_utc.le(cutoff)]
        known = events.loc[events.known_at_utc.le(cutoff)]
        expected = full.loc[full.signal_at_utc.le(cutoff)]
        obtained = quarantine_admissions(prefix, known)
        pd.testing.assert_frame_equal(obtained.reset_index(drop=True), expected.reset_index(drop=True))
    return len(clocks)


def warmup_scan(windows, admission_quarantine, events):
    ranges = (windows.groupby([TICKER, "security_id"], as_index=False)
              .agg(first_signal=("signal_date", "min"), last_signal=("signal_date", "max"))
              .sort_values([TICKER, "first_signal"]))
    ranges[["previous_issue", "previous_last_signal"]] = ranges.groupby(TICKER)[["security_id", "last_signal"]].shift()
    scanned = windows.merge(ranges[[TICKER, "security_id", "previous_issue", "previous_last_signal"]],
                            on=[TICKER, "security_id"], validate="many_to_one")
    scanned = scanned.loc[scanned.first_session.le(scanned.previous_last_signal)].copy()
    assert len(scanned) == load_json(AON_MANIFEST)["checks"]["current_s02_scope"]["S02.1"][
        "warmup_windows_reaching_previous_issue_last_admitted_signal"]
    reviewed = scanned.merge(events[["ticker", "old", "new", "id", "first_safe_new_session"]],
                             left_on=[TICKER, "previous_issue", "security_id"],
                             right_on=["ticker", "old", "new"], how="left", validate="many_to_one")
    reviewed["disposition"] = "awaiting_source"
    event_matched = reviewed.id.notna()
    review_quarantine = key_index(reviewed).isin(key_index(admission_quarantine))
    reviewed.loc[event_matched, "disposition"] = "warmup_after_confirmed_change"
    reviewed.loc[event_matched & review_quarantine, "disposition"] = "warmup_crosses_confirmed_change"
    mdt = reviewed[TICKER].eq("MDT") & reviewed.previous_issue.eq("CUSIP.585055106")
    mdt_receipt = load_json(MDT_MANIFEST)
    assert len(reviewed.loc[mdt]) == len(mdt_receipt["reviewed_successor_windows"])
    mdt_bound = pd.Timestamp(mdt_receipt["successor_listing"])
    assert reviewed.loc[mdt, "first_session"].ge(mdt_bound).all()
    reviewed.loc[mdt, "id"] = "MDT-2015"
    reviewed.loc[mdt, "first_safe_new_session"] = mdt_bound
    reviewed.loc[mdt, "disposition"] = "warmup_after_confirmed_change"
    fields = KEYS + [TICKER, "first_session", "previous_issue", "previous_last_signal",
                    "id", "first_safe_new_session", "disposition"]
    return reviewed[fields].rename(columns={"id": "event_id"}).sort_values([TICKER, "signal_date"])


def counts_with_quarantines(admissions, outcomes, coverage, quarantines, labels, mdt):
    admitted = admissions.loc[~key_index(admissions).isin(key_index(quarantines))]
    observed = outcomes.loc[outcomes.outcome_category.eq(OBSERVED)]
    observed = observed.loc[~key_index(observed).isin(key_index(quarantines)) &
                            ~key_index(observed).isin(key_index(labels))]
    full = coverage.set_index("signal_date")
    result = full[["admitted", "observed_archive_proxy"]].rename(
        columns={"admitted": "admitted_before", "observed_archive_proxy": "observed_archive_proxy_before"})
    result["admitted_identity_round2"] = admitted.groupby("signal_date").size().reindex(full.index, fill_value=0)
    result["observed_proxy_identity_round2"] = observed.groupby("signal_date").size().reindex(full.index, fill_value=0)
    result["admitted_identity_round2_and_mdt"] = (
        admitted.loc[~key_index(admitted).isin(key_index(mdt))].groupby("signal_date").size()
        .reindex(full.index, fill_value=0))
    result["observed_proxy_identity_round2_and_mdt"] = (
        observed.loc[~key_index(observed).isin(key_index(mdt))].groupby("signal_date").size()
        .reindex(full.index, fill_value=0))
    development = full.outcome_scope.eq("development")
    result.loc[~development, ["observed_proxy_identity_round2", "observed_proxy_identity_round2_and_mdt"]] = pd.NA
    for column in result.columns:
        result[column] = result[column].astype("Int64")
    return result.reset_index()


def source_receipts(protocol, events):
    receipts = {source["id"]: source for source in protocol["sources"]}
    for event in events.itertuples(index=False):
        cited = [event.edgar_index, *event.dated_evidence, *event.identification_evidence]
        assert set(cited).issubset(receipts)
        index = OUT / "raw" / f"{event.edgar_index}.html"
        assert event.edgar_acceptance_et in index.read_text(encoding="utf-8")
    return [source | file_info(OUT / "raw" / f"{source['id']}.{source['format']}")
            for source in receipts.values()]


def review_frozen_cohort(denied, labels, mdt):
    fields = KEYS + ["reason"]
    changes = pd.concat([denied[fields].assign(scope="admission"),
                         labels[fields].assign(scope="label_only"),
                         mdt[KEYS].assign(reason="old_issue_after_published_change", scope="admission_mdt")])
    candidates = pd.read_csv(COHORT_TARGETS, parse_dates=["signal"]).rename(columns={"signal": "signal_date"})
    weights = pd.read_csv(COHORT_WEIGHTS, parse_dates=["signal"]).rename(columns={"signal": "signal_date"})
    kelly = weights.loc[weights.method.eq("kelly"), KEYS + ["weight"]]
    assert candidates.groupby("signal_date").size().eq(40).all()
    match = candidates.merge(changes, on=KEYS, validate="one_to_one")
    match = match.merge(kelly, on=KEYS, how="left", validate="one_to_one").sort_values(KEYS)
    match["positive_kelly"] = match["weight"].gt(POSITIVE_WEIGHT)
    assert (match.kelly - match.weight.fillna(0)).abs().le(POSITIVE_WEIGHT).all()
    positive = key_index(kelly.loc[kelly.weight.gt(POSITIVE_WEIGHT)]).intersection(key_index(changes))
    assert set(positive) == set(key_index(match.loc[match.positive_kelly]))
    return match, {
        "candidate_rows": len(candidates),
        "signal_count": int(candidates.signal_date.nunique()),
        "positive_weight_threshold": POSITIVE_WEIGHT,
        "candidate_matches": match.scope.value_counts().to_dict(),
        "positive_kelly_matches": match.loc[match.positive_kelly, "scope"].value_counts().to_dict(),
        "inputs": [file_info(path) for path in (COHORT_TARGETS, COHORT_WEIGHTS)],
    }


def build():
    protocol_file = OUT / "protocol.json"
    protocol = load_json(protocol_file)
    events = load_events(protocol)
    inputs = frozen_inputs()
    receipts = source_receipts(protocol, events)
    admissions = pd.read_parquet(ADMISSIONS)
    windows = pd.read_parquet(WINDOWS)
    features = pd.read_parquet(FEATURES, columns=KEYS)
    outcomes = pd.read_parquet(OUTCOMES)
    coverage = pd.read_csv(COVERAGE, parse_dates=["signal_date"])
    mdt = pd.read_csv(MDT_KEYS, parse_dates=["signal_date"])
    end = pd.Timestamp(protocol["development_end"])
    dev = admissions.loc[admissions.signal_date.le(end)]
    assert len(admissions) == protocol["total_frozen_admissions"]
    for rows in (dev, windows, features, outcomes):
        assert key_index(rows).is_unique and set(key_index(rows)) == set(key_index(dev))
    assert outcomes.label_end_date.dropna().le(end).all()
    assert coverage.admitted.tolist() == admissions.groupby("signal_date").size().tolist()
    scope = admissions.loc[admissions[TICKER].isin(events.ticker)]
    assert set(zip(scope[TICKER], scope.security_id)) == set(zip(events.ticker, events.old)) | set(zip(events.ticker, events.new))
    assert not scope.duplicated(["signal_date", TICKER]).any()
    scoped = scope.merge(windows, on=KEYS + [TICKER], how="left", validate="one_to_one")
    assert scoped.first_session.notna().eq(scoped.signal_date.le(end)).all()
    denied = quarantine_admissions(scoped, events)
    assert denied.signal_date.le(end).all() and not key_index(denied).isin(key_index(mdt)).any()
    labels = quarantine_labels(outcomes, events, denied)
    prefix_checks = verify_prefixes(scoped, events, denied, admissions.signal_at_utc)
    scan = warmup_scan(windows, denied, events)
    by_month = counts_with_quarantines(admissions, outcomes, coverage, denied, labels, mdt)
    overlap, overlap_summary = review_frozen_cohort(denied, labels, mdt)
    retained = scoped.loc[~key_index(scoped).isin(key_index(denied))]
    retained = retained[KEYS + [TICKER, "signal_at_utc", "first_session", "membership_accession",
                               "cusip_evidence_accession"]].sort_values(KEYS)
    stale = denied.loc[denied.reason.eq("old_issue_after_published_change")]
    cross = denied.loc[denied.reason.eq("successor_warmup_crosses_issue_boundary")]
    by_event = {}
    for event in events.itertuples(index=False):
        new = relation(scoped, events, "new")
        safe = new.loc[new.id.eq(event.id) & new.first_session.ge(new.first_safe_new_session) &
                       ~key_index(new).isin(key_index(denied))]
        by_event[event.id] = {
            "stale_old_issue_admissions": int(stale.event_id.eq(event.id).sum()),
            "successor_warmups_excluded": int(cross.event_id.eq(event.id).sum()),
            "successor_development_warmups_entirely_post_change_kept": len(safe),
            "label_only_flags": int(labels.event_id.eq(event.id).sum()),
        }
    return {
        "admission_quarantine_keys.csv": denied,
        "retained_scoped_keys.csv": retained,
        "label_quarantine_keys.csv": labels,
        "warmup_review.csv": scan,
        "coverage_by_month.csv": by_month,
        "frozen_cohort_overlap.csv": overlap,
    }, {
        "id": protocol["id"],
        "parent_release": protocol["parent_release"],
        "rule": protocol["recommendation"],
        "scoped_frozen_admissions": len(scoped),
        "retained_scoped_admissions": len(retained),
        "stale_old_issue_admissions": len(stale),
        "successor_warmups_excluded": len(cross),
        "label_only_flags": len(labels),
        "admission_prefix_checks": prefix_checks,
        "by_event": by_event,
        "historically_flagged_warmups": scan.disposition.value_counts().to_dict(),
        "remaining_flagged_transition_count": len(scan.loc[scan.disposition.eq("awaiting_source"),
                                                           [TICKER, "security_id"]].drop_duplicates()),
        "coverage_totals": {column: int(by_month[column].sum()) for column in by_month.columns[1:]},
        "months_with_200_or_more_admitted": {column: int(by_month[column].ge(200).sum())
                                             for column in by_month.columns if column.startswith("admitted")},
        "months_with_200_or_more_observed_proxies": {column: int(by_month[column].ge(200).sum())
                                                    for column in by_month.columns if column.startswith("observed")},
        "reference_frozen_cohort_overlap": overlap_summary,
        "release_rows_changed": 0,
        "reserved_admissions_excluded": 0,
        "inputs": inputs,
        "source_receipts": receipts,
        "protocol": file_info(protocol_file),
        "code": file_info(Path(__file__)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="recompute and compare artifacts without writing")
    args = parser.parse_args()
    outputs, manifest = build()
    manifest["outputs"] = []
    for filename, rows in outputs.items():
        path = OUT / filename
        content = rows.to_csv(index=False, lineterminator="\n").encode("utf-8")
        if args.check:
            assert path.read_bytes() == content, f"Artifact differs: {filename}"
        else:
            path.write_bytes(content)
        manifest["outputs"].append({
            "path": path.relative_to(ROOT).as_posix(),
            "sha256": hashlib.sha256(content).hexdigest(),
            "bytes": len(content),
        })
    manifest_path = OUT / "manifest.json"
    if args.check:
        assert load_json(manifest_path) == json.loads(json.dumps(manifest))
    else:
        save_json(manifest_path, manifest)
    print(manifest["by_event"])
    print(manifest["coverage_totals"])


if __name__ == "__main__":
    main()
