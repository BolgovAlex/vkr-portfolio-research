"""Повтори годовой CFO/Assets для датированных связок CUSIP и CIK."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from hashlib import file_digest, sha256
import json
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pandas as pd

from tools.stage_close.s03 import MAX_REPORT_AGE, latest_exact

from .identity import SIGNAL, scan


SIGNAL_DAY = SIGNAL.tz_convert("America/New_York").date()
CFO = "NetCashProvidedByUsedInOperatingActivities"
CONTINUING_CFO = CFO + "ContinuingOperations"
ASSETS = "Assets"
FORMS = {"10-K", "10-K/A"}


def verified_archive(root, name):
    receipt = json.loads((root / f"{name}_bulk_receipt.json").read_bytes())
    path = root / f"{name}.zip"
    assert receipt["status"] == 200 and receipt["file"] == path.name and receipt["bytes"] == path.stat().st_size
    with path.open("rb") as stream:
        assert file_digest(stream, "sha256").hexdigest() == receipt["sha256"]
    assert pd.Timestamp(receipt["captured_at_utc"]) < SIGNAL
    return path, receipt


def filing_lookup(data, more, clock):
    groups = [data["filings"]["recent"]]
    minimum = (SIGNAL_DAY - timedelta(days=MAX_REPORT_AGE)).isoformat()
    for item in data["filings"]["files"]:
        if item["filingTo"] >= minimum:
            groups.append(json.loads(more.read(item["name"])))
    fields = ["accessionNumber", "filingDate", "acceptanceDateTime", "form", "primaryDocument"]
    output = {}
    for group in groups:
        for accession, day, received, form, document in zip(*(group[key] for key in fields), strict=True):
            if form not in FORMS or not minimum <= day < SIGNAL_DAY.isoformat() or not received or not document:
                continue
            accepted = pd.Timestamp(received)
            next_day = (pd.Timestamp(day) + pd.DateOffset(days=1)).tz_localize("America/New_York")
            available = max(accepted, next_day).tz_convert("UTC")
            if accepted > clock or available > SIGNAL:
                continue
            header = (day, form, accepted.isoformat(), available.isoformat(), document)
            assert accession not in output or output[accession] == header
            output[accession] = header
    return output


def exact_versions(tags, filings):
    pairs = defaultdict(lambda: defaultdict(set))
    for tag in (CFO, ASSETS):
        for fact in tags.get(tag, {}).get("units", {}).get("USD", []):
            accession, end = fact.get("accn"), fact.get("end")
            if accession not in filings or not end:
                continue
            filed, form, *_ = filings[accession]
            start = fact.get("start") or ""
            if fact.get("filed") != filed or fact.get("form") != form or end > filed:
                continue
            if tag == CFO and (not start or not 330 <= (date.fromisoformat(end) - date.fromisoformat(start)).days + 1 <= 400):
                continue
            if tag == ASSETS and start:
                continue
            value = Decimal(str(fact["val"]))
            if value.is_finite():
                pairs[accession, end][tag].add((start, value))

    for (accession, end), components in pairs.items():
        if len(components[CFO]) != 1 or len(components[ASSETS]) != 1:
            continue
        (start, numerator), = components[CFO]
        (_, denominator), = components[ASSETS]
        if denominator <= 0:
            continue
        filed, form, accepted, available, document = filings[accession]
        yield SimpleNamespace(accession=accession, version_id=accession, period_start=start, period_end=end,
                              source_filed=filed, available_date=available[:10], available_at_utc=available,
                              accepted_at_utc=accepted, form=form, document=document, numerator=str(numerator),
                              denominator=str(denominator), value=str(numerator / denominator))


def missing_reason(tags, filings):
    if not filings:
        return "no_annual_filing_in_saved_asof_window"
    exact_cfo = tags.get(CFO, {}).get("units", {}).get("USD", [])
    continuing = tags.get(CONTINUING_CFO, {}).get("units", {}).get("USD", [])
    if not any(item.get("accn") in filings for item in exact_cfo) and any(item.get("accn") in filings for item in continuing):
        return "continuing_operations_cfo_tag_without_exact_total_tag"
    return "no_unique_exact_pair_in_visible_annual_filings"


def measure(root):
    identity = scan(root)
    links = identity.pop("observations")
    ciks = sorted({observations[-1]["issuer_cik"] for observations in links.values()})
    facts_path, facts_receipt = verified_archive(root, "companyfacts")
    filings_path, filings_receipt = verified_archive(root, "submissions")
    captured = min(pd.Timestamp(item["captured_at_utc"]) for item in (facts_receipt, filings_receipt))
    facts_by_cik = {}
    absent = {}
    statuses = Counter()
    with ZipFile(facts_path) as facts, ZipFile(filings_path) as submissions:
        for cik in ciks:
            member = f"CIK{cik}.json"
            if member not in facts.NameToInfo or member not in submissions.NameToInfo:
                statuses["issuer_missing_from_companyfacts_or_submissions"] += 1
                absent[cik] = {"reason": "missing_issuer_document"}
                continue
            raw_facts = facts.read(member)
            raw_submission = submissions.read(member)
            amounts = json.loads(raw_facts, parse_float=Decimal)
            disclosures = json.loads(raw_submission)
            assert str(amounts["cik"]).zfill(10) == str(disclosures["cik"]).zfill(10) == cik
            filed = filing_lookup(disclosures, submissions, captured)
            tags = amounts.get("facts", {}).get("us-gaap", {})
            versions = list(exact_versions(tags, filed))
            status, selected = latest_exact(versions, SIGNAL_DAY.isoformat(), SIGNAL_DAY)
            statuses[status] += 1
            if selected is not None:
                beginning = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{selected.accession.replace('-', '')}/"
                facts_by_cik[cik] = {**vars(selected), "companyfacts_sha256": sha256(raw_facts).hexdigest(),
                                     "submission_sha256": sha256(raw_submission).hexdigest(),
                                     "original_filing_url": beginning + selected.document}
            else:
                reason = missing_reason(tags, filed) if status == "no_exact_report_observed_asof" else status
                absent[cik] = {"reason": reason, "visible_annual_accessions": sorted(filed)}

    measured = {}
    for cusip, observations in links.items():
        best = observations[-1]
        cik = best["issuer_cik"]
        measured[cusip] = {"issuer_cik": cik, "last_identity_evidence": best,
                           "nominal_cfo_assets": facts_by_cik.get(cik)}
    return {"identity": identity, "raw_sources": [facts_receipt, filings_receipt],
            "portfolio_rows": identity["portfolio_rows"], "issuer_observation_status": dict(statuses),
            "issuers_without_ratio": absent,
            "matched_cusips_with_observed_cfo_assets": sum(row["nominal_cfo_assets"] is not None for row in measured.values()),
            "after_september_issuer_continuity_verified": False, "trade_admission_evaluated": False,
            "market_outcomes_read": False, "rows": measured}


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("sources", type=Path)
    args = cli.parse_args()
    print(json.dumps(measure(args.sources), ensure_ascii=False, sort_keys=True, indent=2))
