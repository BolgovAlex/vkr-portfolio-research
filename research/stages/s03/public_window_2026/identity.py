"""Сопоставь выпуски SPY с CIK эмитента по датированным документам SEC."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

import pandas as pd

from research.stages.s02.public_window_2026.november_preflight import audit as spy
from tools.repro import audit_s02_2026_public_window as panel
from tools.s03_extension import valid_lei


SIGNAL = pd.Timestamp("2026-11-30T23:00:00Z")
EARLIER_REPORTS = {"2026-03-31": "0001410368-26-055357", "2026-06-30": "0001410368-26-089410"}
ROUTES = {"vanguard_13g_2026q3": 173, "subject_filtered_q3": 49, "subject_filtered_early": 353}
FORMS = {"SCHEDULE 13G", "SCHEDULE 13G/A"}


def holdings_by_report():
    current = json.loads((spy.HERE / "sources.json").read_bytes())["portfolio_report"]
    with (
        TemporaryDirectory() as directory,
        ZipFile(spy.HERE.parent / "sec_spy_sources.zip") as baseline,
        ZipFile(spy.HERE / "source_bundle.zip") as newest,
        panel.native_s02() as (_, parser),
    ):
        index = baseline.read(panel.SEC_INDEX)
        assert sha256(index).hexdigest() == panel.FRESH[panel.SEC_INDEX]
        reports = [(day, accession, baseline.read(f"{accession}.xml"), panel.FRESH[f"{accession}.xml"])
                   for day, accession in EARLIER_REPORTS.items()]
        reports.append(("2026-09-30", current["accession"], spy.checked_document(newest, current), current["sha256"]))
        holdings = {}
        for day, accession, payload, digest in reports:
            path = Path(directory) / f"{accession}.xml"
            path.write_bytes(payload)
            rows = spy.holdings(parser, index, accession, path, digest)
            assert rows.report_date.eq(pd.Timestamp(day)).all() and rows.available_at_utc.le(SIGNAL).all()
            holdings[day] = rows
        return holdings, parser.cusip_valid


def filing_rows(registrant):
    payload = registrant.read_bytes()
    source = json.loads(payload)
    recent = source["filings"]["recent"]
    fields = ["accessionNumber", "filingDate", "acceptanceDateTime", "form", "primaryDocument"]
    rows = {values[0]: dict(zip(fields, values, strict=True))
            for values in zip(*(recent[field] for field in fields), strict=True) if values[3] in FORMS}
    return str(source["cik"]).zfill(10), rows, sha256(payload).hexdigest()


def exact_evidence(directory, route, expected, cusip_valid):
    filings = {}
    filing_indexes = {}
    for path in sorted(directory.glob("CIK*.json")):
        cik, available, digest = filing_rows(path)
        assert not (filings.keys() & available.keys())
        filings.update({key: (cik, row) for key, row in available.items()})
        filing_indexes[path.name] = digest
    receipt_data = (directory / "receipts.jsonl").read_bytes()
    receipts = [json.loads(line) for line in receipt_data.splitlines()]
    plan_data = (directory / "plan.json").read_bytes()
    plan = json.loads(plan_data)
    by_accession = {row.get("accessionNumber", row.get("accession")): row for row in plan}
    assert len(plan) == len(by_accession) == len(receipts) == expected
    assert {row["accession"] for row in receipts} == by_accession.keys()

    events = Counter()
    observations = []
    for receipt in receipts:
        accession = receipt["accession"]
        filer, filed = filings[accession]
        capture = pd.Timestamp(receipt["observed_at_utc"])
        accepted = pd.Timestamp(filed["acceptanceDateTime"])
        next_day = (pd.Timestamp(filed["filingDate"]) + pd.DateOffset(days=1)).tz_localize("America/New_York")
        assert max(accepted, next_day) <= capture < SIGNAL
        document = filed["primaryDocument"].split("/")[-1]
        url = f"https://www.sec.gov/Archives/edgar/data/{int(filer)}/{accession.replace('-', '')}/{document}"
        assert receipt["status"] == 200 and receipt["url"] == url and document == "primary_doc.xml"
        body = (directory / f"{accession}.xml").read_bytes()
        assert len(body) == receipt["bytes"] and sha256(body).hexdigest() == receipt["sha256"]
        root = ElementTree.fromstring(body)
        issuer = root.find("./{*}formData/{*}coverPageHeader/{*}issuerInfo")
        assert issuer is not None and root.findtext("./{*}headerData/{*}submissionType") == filed["form"]
        subject_cik = issuer.findtext("{*}issuerCik")
        assert subject_cik.isdigit() and subject_cik.zfill(10) != filer
        subject_cik = subject_cik.zfill(10)
        selection = by_accession[accession]
        subject_rows = selection.get("index_subjects") or selection.get("subjects")
        if subject_rows:
            assert subject_cik in {row.get("cik", row.get("issuer_cik_from_index")) for row in subject_rows}
        event = datetime.strptime(root.findtext(".//{*}eventDateRequiresFilingThisStatement"), "%m/%d/%Y").date().isoformat()
        events[event] += 1
        for node in issuer.iter():
            if node.tag.rsplit("}", 1)[-1] not in {"issuerCusip", "issuerCusipNumber"}:
                continue
            cusip = (node.text or "").strip()
            if cusip_valid(cusip):
                observations.append({"cusip": cusip, "issuer_cik": subject_cik, "event_date": event,
                                     "accession": accession, "accepted_at_utc": accepted.isoformat(),
                                     "first_allowed_at_utc": max(accepted, next_day).tz_convert("UTC").isoformat(),
                                     "observed_at_utc": capture.isoformat(), "url": url, "sha256": receipt["sha256"],
                                     "route": route})
    stats = {"documents": len(receipts), "event_dates": dict(events), "receipt_sha256": sha256(receipt_data).hexdigest(),
             "plan_sha256": sha256(plan_data).hexdigest(), "submissions_index_sha256": filing_indexes}
    return observations, stats


def scan(root):
    reports, cusip_valid = holdings_by_report()
    latest = reports["2026-09-30"]
    assert len(latest) == 503 and int(latest.cusip.notna().sum()) == 474
    codes = {day: frame.set_index("cusip").lei.to_dict() for day, frame in reports.items()}
    allowed_dates = sorted(reports)
    issuer_anchors = defaultdict(list)
    route_stats = {}
    dropped = Counter()
    for route, expected in ROUTES.items():
        observations, route_stats[route] = exact_evidence(root / route, route, expected, cusip_valid)
        for row in observations:
            cusip, day = row["cusip"], row["event_date"]
            if cusip not in codes["2026-09-30"] or day not in codes:
                continue
            if day != "2026-09-30":
                lei = codes["2026-09-30"][cusip]
                if not valid_lei(lei) or any(codes[period].get(cusip) != lei for period in allowed_dates if period >= day):
                    dropped["earlier_observation_without_unchanged_cusip_lei"] += 1
                    continue
            issuer_anchors[cusip].append(row)

    confirmed, conflicts = {}, []
    for cusip, rows in sorted(issuer_anchors.items()):
        if len({row["issuer_cik"] for row in rows}) != 1:
            conflicts.append(cusip)
            continue
        confirmed[cusip] = sorted(rows, key=lambda row: (row["event_date"], row["accepted_at_utc"], row["accession"]))
    fresh = sum(rows[-1]["event_date"] == "2026-09-30" for rows in confirmed.values())
    return {"signal": SIGNAL.isoformat(), "portfolio_rows": len(latest), "valid_cusip_rows": 474,
            "matched_cusips": len(confirmed), "matched_receipt_ciks": len({rows[-1]["issuer_cik"] for rows in confirmed.values()}),
            "same_report_date_matches": fresh, "matches_via_unchanged_cusip_lei": len(confirmed) - fresh,
            "context_exclusions": dict(dropped), "conflicting_cusips": conflicts, "routes": route_stats,
            "identity_events_after_portfolio_report_checked": False, "observations": confirmed}


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("sources", type=Path)
    args = cli.parse_args()
    print(json.dumps(scan(args.sources), ensure_ascii=False, sort_keys=True, indent=2))
