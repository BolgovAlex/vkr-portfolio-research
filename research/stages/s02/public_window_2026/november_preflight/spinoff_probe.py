"""Проверь архивную шкалу цен до и после выделения бизнеса."""

from argparse import ArgumentParser
from decimal import Decimal
from gzip import open as gzip_open
from hashlib import file_digest, sha256
import json
from pathlib import Path
from xml.etree import ElementTree

from lxml import html
import pandas as pd

from tools.data_foundation.sources_cta_summary import parse_summary

from .anchor_probe import HERE, price_anchors
from .price_probe import ARCHIVE_SHA, SIGNAL


CONTROL_DATES = {pd.Timestamp("2025-10-01"), pd.Timestamp("2026-10-01")}
EVENTS = {
    "BDX": ("075887109", "2026-02-10", "https://infomemo.theocc.com/infomemos?number=58327"),
    "FDX": ("31428X106", "2026-06-01", "https://www.sec.gov/Archives/edgar/data/1048911/000110465926068519/tm2616055d1_8k.htm"),
    "SPGI": ("78409V104", "2026-07-01", "https://investor.spglobal.com/news-releases/news-details/2026/SP-GLOBAL-INC--COMPLETES-SEPARATION-OF-MOBILITY-GLOBAL-INC-/default.aspx"),
}
COMCAST_CUSIP = "20030N101"
COMCAST_AFTER = pd.Timestamp("2026-01-05")
COMCAST_AFTER_CLOSE = Decimal("28.13")
COMCAST_AFTER_SOURCE = "https://www.cmcsa.com/static-files/bb49884f-d35b-4152-a8a6-8b3ddf74c195"


def cta_controls(root):
    receipts = json.loads((root / "receipts.json").read_bytes())
    results = {}
    for item in receipts:
        assert item["status"] == 200 and pd.Timestamp(item["captured_at_utc"]) < SIGNAL
        day = pd.to_datetime(item["file"].split(".")[-2], format="%Y%m%d")
        assert day not in results and day in CONTROL_DATES
        content = (root / item["file"]).read_bytes()
        assert len(content) == item["size"] and sha256(content).hexdigest() == item["sha256"]
        normalized = content.replace(b"\nFractionalConsolidatedEODSummary,", b"\nConsolidatedEODSummary,")
        normalized = normalized.replace(b"\nFractionalParticipantEODSummary,", b"\nParticipantEODSummary,")
        rows, _, _, _ = parse_summary(normalized, set(EVENTS), day.date())
        current = {}
        for row in rows:
            assert row["cta_primary_listing_market"] == "NYSE" and row["cta_primary_close_usd"] > 0
            current[row["source_symbol"]] = (row["cta_primary_close_usd"], row["cta_primary_source_line"])
        assert set(current) == set(EVENTS)
        results[day] = current
    assert set(results) == CONTROL_DATES
    return results, receipts


def fund_mark(root, receipts, label, date):
    data = {}
    for role in (".xml", "-index.htm"):
        receipt = receipts[label + role]
        body = (root / receipt["file"]).read_bytes()
        assert receipt["status"] == 200 and sha256(body).hexdigest() == receipt["sha256"]
        assert len(body) == receipt["bytes"] and pd.Timestamp(receipt["captured_at_utc"]) < SIGNAL
        data[role] = body
    index = html.fromstring(data["-index.htm"])
    values = {key.text_content().strip(): key.getnext().text_content().strip()
              for key in index.xpath('//div[@class="infoHead"]')}
    filed = pd.Timestamp(values["Filing Date"])
    accepted = pd.Timestamp(values["Accepted"]).tz_localize("America/New_York")
    allowed = max(accepted, (filed + pd.DateOffset(days=1)).tz_localize("America/New_York"))
    assert allowed <= pd.Timestamp(receipts[label + ".xml"]["captured_at_utc"]) < SIGNAL
    report = ElementTree.fromstring(data[".xml"])
    assert report.findtext(".//{*}repPdDate") == date.date().isoformat()
    position, = [row for row in report.findall(".//{*}invstOrSec") if row.findtext("{*}cusip") == COMCAST_CUSIP]
    assert tuple(position.findtext(f"{{*}}{field}") for field in ("assetCat", "curCd", "units", "payoffProfile")) == (
        "EC", "USD", "NS", "Long",
    )
    quantity = Decimal(position.findtext("{*}balance"))
    value = Decimal(position.findtext("{*}valUSD"))
    assert quantity > 0 and value > 0
    return {"fund_mark_usd": str(value / quantity), "quantity": str(quantity), "value_usd": str(value),
            "accepted_at_utc": accepted.tz_convert("UTC").isoformat(), "original": receipts[label + ".xml"],
            "index": receipts[label + "-index.htm"]}


def withheld_anchors(prices, anchors, ticker, cusip, boundary, before, after):
    checked = {}
    for day, marks in anchors.items():
        observed = float(prices.at[(ticker, day), "close"])
        corrected = observed / (before if day < boundary else after)
        disclosed = marks[cusip]
        checked[day.date().isoformat()] = {"disclosed_spy_price": disclosed, "normalized_close_usd": corrected,
                                          "absolute_relative_error": abs(corrected / disclosed - 1)}
    largest = max(row["absolute_relative_error"] for row in checked.values())
    return {"withheld_spy_anchors": checked, "max_absolute_relative_error": largest}


def audit(root, fundamentals):
    anchors = price_anchors()
    source = root / "cta_scale_controls"
    controls, receipts = cta_controls(source)
    franklin, principal = pd.Timestamp("2025-11-28"), pd.Timestamp("2025-10-31")
    extra_controls = {franklin, principal, COMCAST_AFTER}
    assert not (anchors.keys() & (controls.keys() | extra_controls))
    archive = root / "johnbrick-2026-11-28.parquet"
    with archive.open("rb") as stream:
        assert file_digest(stream, "sha256").hexdigest() == ARCHIVE_SHA
    prices = pd.read_parquet(archive, columns=["ticker", "date", "source", "close"],
                             filters=[("date", "in", list(anchors.keys() | controls.keys() | extra_controls)),
                                      ("ticker", "in", sorted(EVENTS.keys() | {"CMCSA"}))]).set_index(["ticker", "date"])
    assert prices.index.is_unique and prices.source.eq("yahoo").all()
    first, last = sorted(controls)
    reports = {}
    for ticker, (cusip, event, public_reference) in EVENTS.items():
        boundary = pd.Timestamp(event)
        assert first < boundary < last
        factors = {}
        calibration = {}
        for day in (first, last):
            archive_close = float(prices.at[(ticker, day), "close"])
            source_close, line = controls[day][ticker]
            factors[day] = archive_close / source_close
            calibration[day.date().isoformat()] = {"archive_close_usd": archive_close,
                                                    "cta_primary_last_usd": source_close, "cta_source_line": line,
                                                    "archive_to_cta_ratio": factors[day]}
        reports[ticker] = {"cusip": cusip, "ex_distribution_date": event, "action_source": public_reference,
                           "controls_off_anchor_dates": calibration,
                           **withheld_anchors(prices, anchors, ticker, cusip, boundary, factors[first], factors[last])}
    comcast = source / "cmcsa"
    cms_receipts = json.loads((comcast / "receipts.json").read_bytes())
    cms_prior = fund_mark(comcast, cms_receipts, "franklin", franklin)
    cms_check = fund_mark(comcast, cms_receipts, "principal", principal)
    before = float(prices.at[("CMCSA", franklin), "close"]) / float(cms_prior["fund_mark_usd"])
    after = float(prices.at[("CMCSA", COMCAST_AFTER), "close"]) / float(COMCAST_AFTER_CLOSE)
    test = float(prices.at[("CMCSA", principal), "close"]) / before
    reports["CMCSA"] = {"cusip": COMCAST_CUSIP, "ex_distribution_date": COMCAST_AFTER.date().isoformat(),
                        "franklin_calibration_date": franklin.date().isoformat(), "franklin": cms_prior,
                        "comcast_close_usd_after_distribution": str(COMCAST_AFTER_CLOSE),
                        "comcast_close_after_reference": COMCAST_AFTER_SOURCE, "archive_to_control_before": before,
                        "archive_to_control_after": after, "principal_check_date": principal.date().isoformat(),
                        "principal": cms_check, "principal_check_abs_error": abs(test / float(cms_check["fund_mark_usd"]) - 1),
                        **withheld_anchors(prices, anchors, "CMCSA", COMCAST_CUSIP, COMCAST_AFTER, before, after)}

    threshold = 0.0005
    with gzip_open(HERE / "anchor_probe.json.gz", "rt", encoding="utf-8") as handle:
        prior = json.load(handle)
    found = {row["cusip"] for row in reports.values() if row["max_absolute_relative_error"] <= threshold}
    known = {key for key, row in prior["records"].items() if row["status"].startswith("nominal_anchor_agreement")}
    assert not (found & known) and threshold == prior["relative_error_threshold"]
    with gzip_open(fundamentals, "rt", encoding="utf-8") as handle:
        facts = json.load(handle)
    cfo = {key for key, row in facts["rows"].items() if row["nominal_cfo_assets"] is not None}
    return {"source_receipts": receipts, "stated_relative_tolerance": 0.0005, "issues": reports,
            "additional_anchor_matches": len(found), "total_anchor_matches": len(known | found),
            "current_keys_with_cfo_and_anchor_agreement": len((known | found) & cfo),
            "nyse_daily_mark_used_as_auction_or_fill": False, "planned_signal_evaluated": False}


if __name__ == "__main__":
    program = ArgumentParser(description=__doc__)
    program.add_argument("sources", type=Path)
    program.add_argument("fundamentals", type=Path)
    args = program.parse_args()
    print(json.dumps(audit(args.sources, args.fundamentals), sort_keys=True, indent=2, allow_nan=False))
