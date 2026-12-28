"""Check the remaining S02 warm-up flags and reproduce exact correction keys."""

import argparse
import hashlib
import json
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from lxml import html

from tools.data_foundation import s02_identity_round2 as prior
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / "research/stages/s02/identity_round3"
NY = ZoneInfo("America/New_York")
KEYS = prior.KEYS
TICKER = prior.TICKER
SCAN = "warmup_review.csv"
DENIED = "admission_quarantine_keys.csv"
LABELS = "label_quarantine_keys.csv"
MONTHLY = "coverage_by_month.csv"


def read_keys(path, **kwargs):
    return pd.read_csv(path, parse_dates=["signal_date"], **kwargs)


def locked_parent():
    manifest_path = prior.OUT / "manifest.json"
    manifest = load_json(manifest_path)
    names = [SCAN, DENIED, LABELS, MONTHLY]
    parent = [file_info(prior.OUT / name) for name in names]
    expected = {row["path"]: row for row in manifest["outputs"]}
    for record in parent:
        assert record == expected[record["path"]], record["path"]
    return [file_info(manifest_path), *parent, *prior.frozen_inputs()]


def load_evidence(protocol):
    receipts = {}
    for doc in protocol["sources"]:
        source = OUT / "raw" / f"{doc['id']}.{doc['format']}"
        receipts[doc["id"]] = doc | file_info(source)
    assert len(receipts) == len(protocol["sources"])
    events = []
    for event in protocol["events"]:
        source = receipts[event["clock_source"]]
        assert set(event["additional_evidence"]).issubset(receipts)
        publication_day = datetime.fromisoformat(event["publication_date"]).date()
        publication = datetime.combine(publication_day + timedelta(days=1), time.min, NY)
        if "edgar_index" in event:
            filing = ROOT / receipts[event["edgar_index"]]["path"]
            document = html.fromstring(filing.read_bytes())
            clock = document.xpath("//div[normalize-space(.)='Accepted']/following-sibling::div[1]/text()")
            assert len(clock) == 1, filing
            accepted = datetime.fromisoformat(clock[0]).replace(tzinfo=NY)
            assert accepted.date() == publication_day
            assert event["edgar_acceptance_et"] == accepted.isoformat()
            if not event.get("edgar_date_only"):
                publication = accepted
        assert source["section"]
        events.append(event | {"known_at_utc": pd.Timestamp(publication).tz_convert("UTC")})
    rows = pd.DataFrame(events)
    for col in ("effective_date", "first_unsafe_old_session", "first_safe_new_session"):
        rows[col] = pd.to_datetime(rows[col])
    assert len(rows) == 12 and rows.id.is_unique
    assert not rows.duplicated(["ticker", "old"]).any()
    assert not rows.duplicated(["ticker", "new"]).any()
    assert rows.first_safe_new_session.ge(rows.first_unsafe_old_session).all()
    assert rows.first_safe_new_session.ge(rows.effective_date).all()
    return rows, list(receipts.values())


def review_warmups(events, denied):
    frozen_scan = read_keys(prior.OUT / SCAN)
    open_rows = frozen_scan.loc[frozen_scan.disposition.eq("awaiting_source")]
    review = open_rows.drop(columns=["event_id", "first_safe_new_session", "disposition"]).merge(
        events[["id", "ticker", "old", "new", "first_safe_new_session"]],
        left_on=[TICKER, "previous_issue", "security_id"], right_on=["ticker", "old", "new"],
        how="left", validate="many_to_one",
    )
    assert len(review) == 27 and review.id.nunique() == len(events)
    assert prior.key_index(review).is_unique
    crosses = pd.to_datetime(review.first_session).lt(review.first_safe_new_session)
    overlaps = prior.key_index(review).isin(prior.key_index(denied))
    assert crosses.eq(overlaps).all()
    review["disposition"] = "warmup_after_confirmed_change"
    review.loc[crosses, "disposition"] = "warmup_crosses_confirmed_change"
    review = review.rename(columns={"id": "event_id"})[frozen_scan.columns]
    prior_rows = frozen_scan.loc[~frozen_scan.disposition.eq("awaiting_source")].copy()
    combined = pd.concat([prior_rows, review], ignore_index=True)
    combined["first_safe_new_session"] = pd.to_datetime(combined.first_safe_new_session)
    assert len(combined) == 125 and prior.key_index(combined).is_unique
    return review.sort_values([TICKER, "signal_date"]), combined.sort_values([TICKER, "signal_date"])


def cumulative_coverage(admissions, outcomes, denied, labels, mdt):
    parent = read_keys(prior.OUT / MONTHLY).set_index("signal_date")
    previous_denied = read_keys(prior.OUT / DENIED)
    previous_labels = read_keys(prior.OUT / LABELS)
    old_denied = pd.concat([previous_denied[KEYS], mdt[KEYS]], ignore_index=True)
    all_denied = pd.concat([old_denied, denied[KEYS]], ignore_index=True)
    all_labels = pd.concat([previous_labels[KEYS], labels[KEYS]], ignore_index=True)
    assert prior.key_index(all_denied).is_unique and prior.key_index(all_labels).is_unique
    assert not prior.key_index(all_labels).isin(prior.key_index(all_denied)).any()
    observed = outcomes.loc[outcomes.outcome_category.eq(prior.OBSERVED)]
    assert prior.key_index(all_denied).isin(prior.key_index(admissions)).all()
    assert prior.key_index(all_labels).isin(prior.key_index(observed)).all()
    keeps = admissions.loc[~prior.key_index(admissions).isin(prior.key_index(all_denied))]
    known = observed.loc[~prior.key_index(observed).isin(prior.key_index(all_denied)) &
                         ~prior.key_index(observed).isin(prior.key_index(all_labels))]
    cols = ["admitted_identity_round2_and_mdt", "observed_proxy_identity_round2_and_mdt"]
    coverage = parent[cols].astype("Int64").copy()
    coverage["admitted_all_identity_rounds"] = keeps.groupby("signal_date").size().reindex(
        parent.index, fill_value=0).astype("Int64")
    coverage["observed_proxy_all_identity_rounds"] = known.groupby("signal_date").size().reindex(
        parent.index, fill_value=0).astype("Int64").where(parent[cols[1]].notna())
    assert (coverage[cols[0]] - coverage.admitted_all_identity_rounds).sum() == len(denied)
    affected_observed = prior.key_index(denied).isin(prior.key_index(observed)).sum()
    assert (coverage[cols[1]] - coverage.observed_proxy_all_identity_rounds).sum() == affected_observed + len(labels)
    assert coverage.loc[parent[cols[1]].isna(), cols[0]].eq(
        coverage.loc[parent[cols[1]].isna(), "admitted_all_identity_rounds"]).all()
    return coverage.reset_index()


def frozen_cohort(denied, labels):
    changes = pd.concat([denied[KEYS + ["reason"]].assign(scope="admission"),
                         labels[KEYS + ["reason"]].assign(scope="label_only")])
    candidates = pd.read_csv(prior.COHORT_TARGETS, parse_dates=["signal"]).rename(columns={"signal": "signal_date"})
    weights = pd.read_csv(prior.COHORT_WEIGHTS, parse_dates=["signal"]).rename(columns={"signal": "signal_date"})
    weights = weights.loc[weights.method.eq("kelly"), KEYS + ["weight"]].rename(
        columns={"weight": "uncertainty_experiment_kelly_weight"})
    assert candidates.groupby("signal_date").size().eq(40).all()
    overlap = candidates.merge(changes, on=KEYS, validate="one_to_one").merge(
        weights, on=KEYS, how="left", validate="one_to_one").sort_values(KEYS)
    return overlap, {
        "candidate_rows": len(candidates),
        "signal_count": int(candidates.signal_date.nunique()),
        "candidate_matches": overlap.scope.value_counts().to_dict(),
        "positive_partial_rebalance_kelly_matches": overlap.kelly.gt(prior.POSITIVE_WEIGHT).sum().item(),
        "positive_uncertainty_kelly_matches": overlap.uncertainty_experiment_kelly_weight.gt(
            prior.POSITIVE_WEIGHT).sum().item(),
        "positive_markowitz_matches": overlap.markowitz.gt(prior.POSITIVE_WEIGHT).sum().item(),
        "positive_weight_threshold": prior.POSITIVE_WEIGHT,
        "inputs": [file_info(path) for path in (prior.COHORT_TARGETS, prior.COHORT_WEIGHTS)],
    }


def build():
    protocol_path = OUT / "protocol.json"
    protocol = load_json(protocol_path)
    inputs = locked_parent()
    events, receipts = load_evidence(protocol)
    admissions = pd.read_parquet(prior.ADMISSIONS)
    windows = pd.read_parquet(prior.WINDOWS)
    outcomes = pd.read_parquet(prior.OUTCOMES)
    mdt = read_keys(prior.MDT_KEYS)
    end = pd.Timestamp(protocol["development_end"])
    assert outcomes.signal_date.le(end).all()
    assert outcomes.label_end_date.dropna().le(end).all()
    assert prior.key_index(windows).equals(prior.key_index(outcomes))
    assert prior.key_index(windows).equals(prior.key_index(admissions.loc[admissions.signal_date.le(end)]))
    pairs = set(zip(events.ticker, events.old)) | set(zip(events.ticker, events.new))
    mask = pd.MultiIndex.from_frame(admissions[[TICKER, "security_id"]]).isin(pairs)
    fields = KEYS + [TICKER]
    scoped = admissions.loc[mask].merge(windows, on=fields, how="left", validate="one_to_one")
    assert set(zip(scoped[TICKER], scoped.security_id)) == pairs
    assert scoped.first_session.notna().eq(scoped.signal_date.le(end)).all()
    denied = prior.quarantine_admissions(scoped, events)
    assert denied.signal_date.le(end).all()
    labels = prior.quarantine_labels(outcomes, events, denied)
    prefix_checks = prior.verify_prefixes(scoped, events, denied, admissions.signal_at_utc)
    review, combined = review_warmups(events, denied)
    coverage = cumulative_coverage(admissions, outcomes, denied, labels, mdt)
    overlap, overlap_summary = frozen_cohort(denied, labels)
    counts = {}
    for event in events.itertuples(index=False):
        flagged = denied.loc[denied.event_id.eq(event.id)]
        counts[event.id] = {
            "overlap_windows_kept": int((review.event_id.eq(event.id) &
                                         review.disposition.eq("warmup_after_confirmed_change")).sum()),
            "crossing_warmups_excluded": int(flagged.reason.eq("successor_warmup_crosses_issue_boundary").sum()),
            "stale_admissions_excluded": int(flagged.reason.eq("old_issue_after_published_change").sum()),
            "label_only_excluded": int(labels.event_id.eq(event.id).sum()),
            "known_at_utc": str(event.known_at_utc),
        }
    return {
        DENIED: denied,
        LABELS: labels,
        "reviewed_27_windows.csv": review,
        SCAN: combined,
        MONTHLY: coverage,
        "frozen_cohort_overlap.csv": overlap,
    }, {
        "id": protocol["id"],
        "admission_prefix_checks": prefix_checks,
        "reviewed_windows": len(review),
        "remaining_unreviewed_windows_in_original_scan": int(combined.disposition.eq("awaiting_source").sum()),
        "admission_quarantine_count": len(denied),
        "label_quarantine_count": len(labels),
        "review_dispositions": review.disposition.value_counts().to_dict(),
        "all_scan_dispositions": combined.disposition.value_counts().to_dict(),
        "by_event": counts,
        "coverage_totals": {col: int(coverage[col].sum()) for col in coverage.columns[1:]},
        "months_with_200": {col: int(coverage[col].ge(200).sum()) for col in coverage.columns[1:]},
        "frozen_cohort_overlap": overlap_summary,
        "reserved_admission_keys_excluded": 0,
        "reserved_outcomes_read": 0,
        "inputs": inputs,
        "protocol": file_info(protocol_path),
        "source_receipts": receipts,
        "code": file_info(Path(__file__)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify all artifacts without rewriting them")
    args = parser.parse_args()
    outputs, manifest = build()
    manifest["outputs"] = []
    for name, rows in outputs.items():
        path = OUT / name
        content = rows.to_csv(index=False, lineterminator="\n").encode("utf-8")
        if args.check:
            assert path.read_bytes() == content, name
        else:
            path.write_bytes(content)
        manifest["outputs"].append({"path": path.relative_to(ROOT).as_posix(),
                                    "sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)})
    if args.check:
        assert load_json(OUT / "manifest.json") == json.loads(json.dumps(manifest))
    else:
        save_json(OUT / "manifest.json", manifest)
    print(json.dumps({key: manifest[key] for key in ("admission_prefix_checks", "review_dispositions",
                                                    "admission_quarantine_count", "label_quarantine_count",
                                                    "coverage_totals", "months_with_200", "by_event")}, indent=2))


if __name__ == "__main__":
    main()
