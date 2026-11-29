"""Проверь наличие прошлых цен без расчета ноябрьского сигнала."""

from argparse import ArgumentParser
from gzip import open as gzip_open
from hashlib import file_digest, sha256
import json
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from tools.repro import audit_s02_2026_public_window as panel

from .audit import HERE
from .price_probe import ARCHIVE_SHA, SIGNAL, observations_in_portfolio, read_quote


def collect_bars(root):
    expected = observations_in_portfolio()
    fresher = json.loads((HERE / "shelton_refresh.json").read_bytes())
    supplement = fresher["not_in_previous_price_probe"]
    assert not (expected.keys() & supplement.keys())
    observations = {}
    for archive, plan in (("yahoo_capture.zip", expected), ("shelton_extra_yahoo_capture.zip", supplement)):
        with ZipFile(root / archive) as capture:
            requests = json.loads(capture.read("plan.json"))
            assert requests.get("requested", requests) == plan
            receipts = [json.loads(row) for row in capture.read("receipts.jsonl").splitlines()]
            assert len(receipts) == len(plan) and {row["cusip"]: row["ticker"] for row in receipts} == plan
            for row in receipts:
                if row["status"] != "complete_bar":
                    continue
                payload = capture.read(f'{row["cusip"]}.json')
                assert sha256(payload).hexdigest() == row["sha256"]
                assert pd.Timestamp(row["captured_at_utc"]) < SIGNAL
                read_quote(payload, row["ticker"])
                observations[row["cusip"]] = row["ticker"]
            if "skyd_receipt.json" in capture.namelist():
                change = fresher["confirmed_ticker_transfer_after_shelton_report"]
                receipt = json.loads(capture.read("skyd_receipt.json"))
                key, ticker = change["cusip"], change["current_ticker"]
                payload = capture.read(f"{key}-{ticker}.json")
                assert receipt["cusip"] == key and receipt["current_ticker"] == ticker
                assert key in plan and sha256(payload).hexdigest() == receipt["yahoo_sha256"]
                assert pd.Timestamp(receipt["captured_at_utc"]) < SIGNAL
                read_quote(payload, ticker)
                observations[key] = ticker
    assert len(observations) == len(set(observations.values()))
    return expected | supplement, observations


def check_sandisk(root, observed, archived_close):
    directory = root / "sandisk"
    receipt = json.loads((directory / "receipt.json").read_bytes())
    payload = (directory / "SNDK.json").read_bytes()
    assert sha256(payload).hexdigest() == receipt["body_sha256"] and len(payload) == receipt["bytes"]
    assert receipt["cusip"] == "80004C200" and pd.Timestamp(receipt["captured_at_utc"]) < SIGNAL
    chart = json.loads(payload)["chart"]
    bars, = chart["result"]
    assert chart["error"] is None
    meta = bars["meta"]
    assert (meta["symbol"], meta["currency"], meta["instrumentType"]) == ("SNDK", "USD", "EQUITY")
    days = pd.to_datetime(bars["timestamp"], unit="s", utc=True).tz_convert("America/New_York").tz_localize(None).normalize()
    assert days.equals(observed)
    close, = bars["indicators"]["quote"]
    adjusted, = bars["indicators"]["adjclose"]
    prices = np.array([close["close"], adjusted["adjclose"]])
    assert prices.shape == (2, len(observed)) and np.isfinite(prices).all() and (prices > 0).all()
    paired = pd.Series(close["close"], index=days).to_frame("direct").join(archived_close, how="inner")
    assert len(paired) == receipt["prior_close_pairs"]
    assert int((paired.direct - paired.close).abs().le(0.01).sum()) == receipt["prior_close_within_cent"]
    reports = {}
    with ZipFile(HERE.parent / "sec_spy_sources.zip") as source:
        receipt_dates = {"2025-09-30": "0001410368-25-031962.xml", "2025-12-31": "0001410368-26-020131.xml"}
        for day, name in receipt_dates.items():
            raw = source.read(name)
            assert sha256(raw).hexdigest() == panel.FRESH[name]
            report = ElementTree.fromstring(raw)
            assert report.findtext(".//{*}repPdDate") == day
            reports[day] = any(row.findtext("{*}cusip") == receipt["cusip"] for row in report.findall(".//{*}invstOrSec"))
    return receipt, reports


def audit(root, fundamentals):
    protocol = json.loads(panel.PROTOCOL.read_bytes())
    signal_day = pd.Timestamp(SIGNAL.date())
    calendar = xcals.get_calendar("XNYS").sessions_in_range("2025-10-01", signal_day)
    days = calendar[-protocol["warmup_sessions_including_signal"]:-1]
    assert len(days) == 252 and days[-1] == pd.Timestamp("2026-11-27")
    requested, covered = collect_bars(root)
    path = root / "johnbrick-2026-11-28.parquet"
    with path.open("rb") as stream:
        assert file_digest(stream, "sha256").hexdigest() == ARCHIVE_SHA
    prior = pd.read_parquet(path, columns=["date", "ticker", "close", "adj_close", "source"],
                            filters=[("date", ">=", days[0]), ("ticker", "in", sorted(set(covered.values())))])
    assert prior.date.max() == days[-2]
    valid = (prior.source.isin(protocol["candidate_price_sources"]) & prior.date.isin(days[:-1]) &
             np.isfinite(prior.close) & prior.close.gt(0) & np.isfinite(prior.adj_close) & prior.adj_close.gt(0))
    previous = prior.loc[valid]
    assert not previous.duplicated(["ticker", "date"]).any()
    histories = previous.groupby("ticker").date.agg(list).to_dict()
    missing = {ticker: days[:-1].difference(histories.get(ticker, [])).strftime("%Y-%m-%d").tolist()
               for ticker in sorted(covered.values()) if len(histories.get(ticker, [])) != len(days) - 1}
    sandisk_close = previous.loc[previous.ticker.eq("SNDK")].set_index("date").close
    receipt, sandisk_membership = check_sandisk(root, days, sandisk_close)
    assert missing["SNDK"] == receipt["archive_missing"] and not sandisk_membership["2025-09-30"]
    assert pd.Timestamp("2025-12-31") > days[0] and sandisk_membership["2025-12-31"]
    with gzip_open(fundamentals, "rt", encoding="utf-8") as handle:
        cfo = json.load(handle)
    joint = {cusip for cusip, row in cfo["rows"].items() if row["nominal_cfo_assets"] is not None}
    before = {cusip for cusip, ticker in covered.items() if ticker not in missing}
    after = before | {receipt["cusip"]}
    return {"fixed_signal_date": signal_day.date().isoformat(), "portfolio_rows": 503,
            "first_required_session": days[0].date().isoformat(), "observed_through": days[-1].date().isoformat(),
            "sessions_before_signal": len(days), "dated_ticker_keys_checked": len(requested),
            "prior_session_bar_keys": len(covered), "requested_keys_without_bars": sorted(requested.keys() - covered.keys()),
            "current_keys_with_all_ticker_dates_before_sandisk_recovery": len(before),
            "current_keys_with_all_ticker_dates_after_sandisk_recovery": len(after),
            "current_keys_with_cfo_and_all_ticker_dates_after_recovery": len(joint & after),
            "fundamentals_sha256": sha256(fundamentals.read_bytes()).hexdigest(),
            "missing_days_in_archive": missing, "sandisk_source": receipt, "sandisk_holdings_at_report_date": sandisk_membership,
            "sandisk_continuous_spy_anchors_reach_warmup_start": False, "historical_cusip_continuity_verified": False,
            "combined_price_vintage_used_for_returns": False,
            "signal_bar_or_admission_evaluated": False}


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("capture_dir", type=Path)
    cli.add_argument("fundamentals", type=Path)
    args = cli.parse_args()
    print(json.dumps(audit(args.capture_dir, args.fundamentals), sort_keys=True, indent=2))
