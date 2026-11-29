"""Проверь состав и источники идентификаторов до сигнала ноября 2026."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from xml.etree import ElementTree

import pandas as pd
from lxml import html

from tools.repro import audit_s02_2026_public_window as panel


HERE = Path(__file__).resolve().parent
PREVIOUS = "0001410368-26-089410"
INDEX_FIELDS = ("form", "filingDate", "acceptanceDateTime", "reportDate")


def index_entry(data, accession):
    index = json.loads(data)["filings"]["recent"]
    row, = [i for i, item in enumerate(index["accessionNumber"]) if item == accession]
    return {k: index[k][row] for k in INDEX_FIELDS}


def checked_document(archive, receipt):
    data = archive.read(receipt["file"])
    assert len(data) == receipt["bytes"] and sha256(data).hexdigest() == receipt["sha256"]
    return data


def check_ticker_document(data, identifier, observation):
    document = ElementTree.fromstring(data)
    cik = observation["index_url"].rsplit("/", 1)[1].removeprefix("CIK").removesuffix(".json")
    assert document.findtext(".//{*}regCik") == cik
    assert document.findtext(".//{*}repPdDate") == observation["reportDate"]
    row, = [position for position in document.findall(".//{*}invstOrSec")
            if position.findtext("{*}cusip") == identifier]
    assert tuple(row.findtext(f"{{*}}{field}") for field in ("assetCat", "curCd", "units", "payoffProfile")) == (
        "EC", "USD", "NS", "Long",
    )
    assert row.find("./{*}identifiers/{*}ticker").get("value") == observation["ticker"]


def check_succession_documents(archive, identifier, item):
    text = {
        role: " ".join(html.fromstring(checked_document(archive, receipt)).text_content().split())
        for role, receipt in item["documents"].items()
    }
    assert item["previous_cusip"] in text["notice"] and identifier in text["notice"]
    assert item["ticker"] in text["notice"]
    action = pd.Timestamp(item["reorganization_on"]).strftime("%B %-d, %Y")
    assert action in text["notice"] and action in text["issuer"]
    assert "one share" in text["issuer"].lower()
    if item["ticker"] == "XOM":
        first_trade = pd.Timestamp(item["first_trade_new_on"]).strftime("%B %-d, %Y")
        assert f"began trading on {first_trade}" in text["confirmation"]
        return item["first_trade_new_on"]
    effective = pd.Timestamp(item["new_cusip_effective_on"]).strftime("%b. %-d, %Y")
    assert f"{identifier} (effective {effective})" in text["confirmation"].replace("Sept.", "Sep.")
    return item["new_cusip_effective_on"]


def holdings(parser, index_data, accession, path, digest):
    record = index_entry(index_data, accession)
    assert record["form"] == "NPORT-P"
    return pd.DataFrame(parser.parse_nport({
        "accession": accession, "form": record["form"], "report_date": record["reportDate"],
        "filing_date": record["filingDate"], "accepted_at_utc": record["acceptanceDateTime"],
        "file": str(path), "sha256": digest,
    }))


def audit():
    sources = json.loads((HERE / "sources.json").read_bytes())
    timing = pd.Timestamp(sources["signal_at_utc"])
    as_of = pd.Timestamp(sources["raw_capture_at_utc"])
    current = sources["portfolio_report"]
    with (
        ZipFile(HERE.parent / "sec_spy_sources.zip") as earlier,
        ZipFile(HERE / "source_bundle.zip") as archive,
        TemporaryDirectory() as directory,
        panel.native_s02() as (_, parser),
    ):
        index_data = earlier.read(panel.SEC_INDEX)
        assert sha256(index_data).hexdigest() == panel.FRESH[panel.SEC_INDEX]
        previous_name = f"{PREVIOUS}.xml"
        previous_path = Path(directory) / previous_name
        previous_path.write_bytes(earlier.read(previous_name))
        latest_path = Path(directory) / current["file"]
        payload = checked_document(archive, current)
        assert len(payload) == current["bytes_in_edgar_index_for_original"]
        latest_path.write_bytes(payload)
        previous = holdings(parser, index_data, PREVIOUS, previous_path, panel.FRESH[previous_name])
        latest = holdings(parser, index_data, current["accession"], latest_path, current["sha256"])

        received, = latest.available_at_utc.unique()
        assert pd.Timestamp(received) <= as_of < timing
        baseline = set(previous.cusip.fillna(previous["isin"]))
        updated = set(latest.cusip.fillna(latest["isin"]))
        additions, removals = updated - baseline, baseline - updated
        observed, successors = sources["ticker_observations"], sources["successions"]
        assert additions == observed.keys() | successors.keys()
        for identifier, observation in observed.items():
            assert parser.cusip_valid(identifier)
            data = archive.read(observation["index_url"].rsplit("/", 1)[1])
            assert sha256(data).hexdigest() == observation["index_sha256"]
            filing = index_entry(data, observation["accessionNumber"])
            assert filing["form"] == "NPORT-P"
            assert all(observation[k] == filing[k] for k in INDEX_FIELDS)
            assert parser.available_at({
                "filing_date": filing["filingDate"], "accepted_at_utc": filing["acceptanceDateTime"],
            }) <= as_of
            check_ticker_document(checked_document(archive, observation["xml"]), identifier, observation)
        for identifier, item in successors.items():
            assert item["previous_cusip"] in removals and item["shares_new_per_old"] == "1"
            first_source_date = check_succession_documents(archive, identifier, item)
            assert (item["reorganization_on"] < first_source_date
                    <= item["nyse_notice_filed_on"] < timing.date().isoformat())

    assert panel.checksum(panel.ADMISSIONS) == panel.FIXED_INPUTS[panel.ADMISSIONS]
    old_proxies = set(panel.dated_proxies().cusip)
    return {
        "previous_report_date": previous.report_date.iloc[0].date().isoformat(),
        "current_report_date": latest.report_date.iloc[0].date().isoformat(),
        "current_report_available_at_utc": pd.Timestamp(received).isoformat(),
        "holdings": len(latest),
        "current_valid_cusip": int(latest.cusip.notna().sum()),
        "identified_by_isin_only": int(latest.cusip.isna().sum()),
        "shared_holdings_keys": len(baseline & updated),
        "added_keys": sorted(additions),
        "removed_keys": sorted(removals),
        "previous_join_to_existing_cusip_proxies": len(baseline & old_proxies),
        "current_join_to_existing_cusip_proxies": len(updated & old_proxies),
        "new_keys_with_dated_identity_sources": len(additions),
        "market_inputs_evaluated": False,
    }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = audit()
    target = HERE / "result.json"
    if args.check:
        assert json.loads(target.read_bytes()) == result
    else:
        target.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"{result['holdings']} акций, {len(result['added_keys'])} новых ключей, цены сигнала пока не оценивались")
