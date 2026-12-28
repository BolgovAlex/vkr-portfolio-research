"""Сверь ценовые якоря SPY и проверь поправки шкалы после сплитов."""

from argparse import ArgumentParser
from collections import Counter
from gzip import open as gzip_open
from hashlib import file_digest, sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from tools.repro import audit_s02_2026_public_window as panel

from .audit import HERE, checked_document, holdings
from .price_probe import ARCHIVE_SHA, SIGNAL
from .warmup_probe import collect_bars


def price_anchors():
    reports = ("0001410368-25-031962", "0001410368-26-020131", "0001410368-26-055357", "0001410368-26-089410")
    current = json.loads((HERE / "sources.json").read_bytes())["portfolio_report"]
    exchange = xcals.get_calendar("XNYS")
    anchors = {}
    with (
        TemporaryDirectory() as temp,
        ZipFile(HERE.parent / "sec_spy_sources.zip") as prior,
        ZipFile(HERE / "source_bundle.zip") as latest,
        panel.native_s02() as (_, parser),
    ):
        index = prior.read(panel.SEC_INDEX)
        assert sha256(index).hexdigest() == panel.FRESH[panel.SEC_INDEX]
        for accession in (current["accession"], *reversed(reports)):
            name = accession + ".xml"
            raw = checked_document(latest, current) if accession == current["accession"] else prior.read(name)
            digest = current["sha256"] if accession == current["accession"] else panel.FRESH[name]
            path = Path(temp) / name
            path.write_bytes(raw)
            rows = holdings(parser, index, accession, path, digest).dropna(subset=["cusip"])
            assert rows.cusip.is_unique and rows.available_at_utc.le(SIGNAL).all()
            day, = rows.report_date.unique()
            date = exchange.date_to_session(day, direction="previous")
            by_issue = rows.set_index("cusip")
            anchors[date] = (by_issue.value_usd / by_issue.shares).to_dict()
    return anchors


def relative_error(nominal, reference):
    scale = nominal / reference
    if not np.isfinite(scale).all() or not (scale > 0).all():
        return None
    return float(np.abs(scale / scale[0] - 1).max())


def audit(root, fundamentals):
    protocol = json.loads(panel.PROTOCOL.read_bytes())
    warmup = json.loads((HERE / "warmup_probe.json").read_bytes())
    first = pd.Timestamp(warmup["first_required_session"])
    events = json.loads((HERE / "split_events.json").read_bytes())
    _, bars = collect_bars(root)
    gaps = set(warmup["missing_days_in_archive"]) - {"SNDK"}
    keys = {cusip: ticker for cusip, ticker in bars.items() if ticker not in gaps}
    assert len(keys) == warmup["current_keys_with_all_ticker_dates_after_sandisk_recovery"]

    anchors = price_anchors()
    source = root / "johnbrick-2026-11-28.parquet"
    with source.open("rb") as stream:
        assert file_digest(stream, "sha256").hexdigest() == ARCHIVE_SHA
    prices = pd.read_parquet(source, columns=["date", "ticker", "close", "source"],
                             filters=[("date", "in", list(anchors)), ("ticker", "in", sorted(keys.values()))])
    prices = prices.loc[prices.source.isin(protocol["candidate_price_sources"])].set_index(["ticker", "date"])
    assert prices.index.is_unique
    threshold = protocol["matching_relative_tolerance"]
    rows = {}
    for cusip, ticker in sorted(keys.items()):
        dates, marks = [], []
        for day, values in anchors.items():
            if cusip not in values:
                break
            dates.append(day)
            marks.append(values[cusip])
        row = {"ticker": ticker, "anchor_count": len(dates), "raw_error": None, "split_normalized_error": None}
        if len(dates) < protocol["min_price_anchors"] or dates[-1] > first:
            row["status"] = "short_spy_anchor_chain"
        else:
            quotes = prices.reindex([(ticker, day) for day in dates])
            values = quotes.close.to_numpy()
            raw = relative_error(values, np.array(marks))
            row["raw_error"] = raw
            if raw is None:
                row["status"] = "missing_archival_anchor_close"
            elif raw <= threshold:
                row["status"] = "nominal_anchor_agreement"
            elif cusip not in events:
                row["status"] = "unresolved_nominal_anchor_conflict"
            else:
                event = events[cusip]
                change = pd.Timestamp(event["first_split_adjusted_session"])
                before = pd.DatetimeIndex(dates) < change
                assert before.any() and not before.all()
                assert ticker == event["ticker"] and quotes.source.eq("yahoo").all()
                ratio = event["shares_new_per_old"]
                assert isinstance(ratio, int) and ratio > 1
                restored = values.copy()
                restored[before] *= ratio
                error = relative_error(restored, np.array(marks))
                row.update(split_normalized_error=error, status=("nominal_anchor_agreement_after_split_normalization"
                                                                if error <= threshold else "split_normalization_did_not_agree"))
        rows[cusip] = row

    with gzip_open(fundamentals, "rt", encoding="utf-8") as handle:
        facts = json.load(handle)
    present = {key for key, row in facts["rows"].items() if row["nominal_cfo_assets"] is not None}
    statuses = Counter(row["status"] for row in rows.values())
    agreement = {key for key, row in rows.items() if row["status"] in {
        "nominal_anchor_agreement", "nominal_anchor_agreement_after_split_normalization",
    }}
    return {"latest_anchor_date": max(anchors).date().isoformat(), "first_required_session": first.date().isoformat(),
            "ticker_price_histories_considered": len(keys), "relative_error_threshold": threshold,
            "status_counts": dict(statuses), "current_keys_with_cfo_and_anchor_agreement": len(present & agreement),
            "fundamentals_sha256": sha256(fundamentals.read_bytes()).hexdigest(), "records": rows,
            "continuous_cusip_history_verified": False, "planned_signal_and_trade_admission_evaluated": False}


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("capture_dir", type=Path)
    cli.add_argument("fundamentals", type=Path)
    args = cli.parse_args()
    print(json.dumps(audit(args.capture_dir, args.fundamentals), sort_keys=True, indent=2, allow_nan=False))
