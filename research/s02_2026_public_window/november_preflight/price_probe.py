"""Проверь сохраненные дневные цены до запланированного сигнала ноября."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date, datetime, timezone
from hashlib import file_digest, sha256
import json
from math import isfinite
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pandas as pd

from tools.data_foundation.sources_cta_summary import parse_summary
from tools.repro import audit_s02_2026_public_window as panel

from .audit import HERE, checked_document


SESSIONS = (date(2026, 11, 25), date(2026, 11, 27))
SIGNAL = datetime(2026, 11, 30, 23, tzinfo=timezone.utc)
NY = ZoneInfo("America/New_York")
ARCHIVE_SHA = "841e56d682c18ab868f79a01c36bfd4499393ca17c6b7f5e6e0a7c8f4d10824b"
CTA_SHA = "1a332f308f71eb7fba62b1d4c5bc73dd47fb0c8958bf7b478991a0448119bfd4"
CTA_ALIASES = {"BRK-B": "BRK.B", "BF-B": "BF.B"}


def observations_in_portfolio():
    sources = json.loads((HERE / "sources.json").read_bytes())
    with ZipFile(HERE / "source_bundle.zip") as bundle:
        document = ElementTree.fromstring(checked_document(bundle, sources["portfolio_report"]))
    positions = [row for row in document.findall(".//{*}invstOrSec")
                 if tuple(row.findtext(f"{{*}}{field}") for field in ("assetCat", "curCd", "units", "payoffProfile"))
                 == ("EC", "USD", "NS", "Long")]
    assert len(positions) == 503
    cusips = {row.findtext("{*}cusip") for row in positions}
    assert panel.checksum(panel.ADMISSIONS) == panel.FIXED_INPUTS[panel.ADMISSIONS]
    proxies = panel.dated_proxies().set_index("cusip")
    known = proxies.loc[proxies.index.isin(cusips), "ticker"].to_dict()
    assert len(known) == 417
    additions = sources["ticker_observations"] | sources["successions"]
    assert len(additions) == 7 and additions.keys() <= cusips and not (additions.keys() & known.keys())
    known.update({key: item["ticker"] for key, item in additions.items()})
    return {key: ticker.upper().strip().replace(".", "-").replace("/", "-") for key, ticker in known.items()}


def read_quote(payload, ticker):
    chart = json.loads(payload)["chart"]
    assert chart["error"] is None
    data, = chart["result"]
    meta = data["meta"]
    assert (meta["symbol"], meta["currency"], meta["instrumentType"], meta["exchangeTimezoneName"]) == (
        ticker, "USD", "EQUITY", NY.key,
    )
    days = tuple(datetime.fromtimestamp(stamp, NY).date() for stamp in data["timestamp"])
    assert days == SESSIONS
    values, = data["indicators"]["quote"]
    adjusted, = data["indicators"]["adjclose"]
    bars = list(zip(values["open"], values["high"], values["low"], values["close"],
                    values["volume"], adjusted["adjclose"], strict=True))
    assert len(bars) == len(days)
    for opening, high, low, close, volume, adjusted_close in bars:
        assert all(isfinite(x) and x > 0 for x in (opening, high, low, close, volume, adjusted_close))
        assert low <= min(opening, close) <= max(opening, close) <= high
    return meta["exchangeName"], bars[0][3], bars[1][3]


def compare_prices(earlier, later):
    assert earlier.index.is_unique and later.index.is_unique
    pair = pd.concat([earlier, later], axis=1, join="inner").dropna()
    delta = (pair.iloc[:, 0] - pair.iloc[:, 1]).abs()
    return {"pairs": len(delta), "within_one_cent": int(delta.le(0.01).sum()),
            "outside_one_cent_tickers": sorted(delta[delta.gt(0.01)].index)}


def audit(capture, archive, cta):
    plan_data = (capture / "plan.json").read_bytes()
    plan = json.loads(plan_data)
    assert datetime.fromisoformat(plan["target_november_signal"]) == SIGNAL
    assert date.fromisoformat(plan["target_session"]) == SESSIONS[-1]
    requested = plan["requested"]
    assert len(requested) == len(set(requested.values())) == 424
    assert requested == observations_in_portfolio()
    receipts_data = (capture / "receipts.jsonl").read_bytes()
    receipts = [json.loads(line) for line in receipts_data.splitlines()]
    assert len(receipts) == len(requested)
    assert {row["cusip"]: row["ticker"] for row in receipts} == requested
    quotes, captures, missing = {}, [], {}
    for row in receipts:
        identifier, ticker = row["cusip"], row["ticker"]
        if row["status"] != "complete_bar":
            missing[ticker] = row["status"]
            continue
        payload = (capture / f"{identifier}.json").read_bytes()
        assert sha256(payload).hexdigest() == row["sha256"]
        captured = datetime.fromisoformat(row["captured_at_utc"])
        assert SESSIONS[-1] < captured.astimezone(NY).date() and captured < SIGNAL
        captures.append(captured)
        quotes[ticker] = read_quote(payload, ticker)

    with archive.open("rb") as stream:
        assert file_digest(stream, "sha256").hexdigest() == ARCHIVE_SHA
    archive_panel = pd.read_parquet(archive, columns=["date", "ticker", "close", "source"])
    last_archive_day = archive_panel.date.max()
    assert last_archive_day.date() == SESSIONS[0]
    last_archive = archive_panel.loc[archive_panel.date.eq(last_archive_day)]
    baseline = last_archive.loc[last_archive.source.eq("yahoo")].set_index("ticker").close
    direct_prior = pd.Series({ticker: item[1] for ticker, item in quotes.items()})

    primary = {CTA_ALIASES.get(ticker, ticker): ticker for ticker, item in quotes.items() if item[0] == "NYQ"}
    assert len(primary) == sum(item[0] == "NYQ" for item in quotes.values())
    payload = cta.read_bytes()
    assert sha256(payload).hexdigest() == CTA_SHA
    # Сохраняем номера строк первичного файла при передаче типов в прежний парсер
    normalized = payload.replace(b"\nFractionalConsolidatedEODSummary,", b"\nConsolidatedEODSummary,")
    normalized = normalized.replace(b"\nFractionalParticipantEODSummary,", b"\nParticipantEODSummary,")
    official_rows, _, kept, _ = parse_summary(normalized, set(primary), SESSIONS[-1])
    assert kept > 0
    official = pd.Series({primary[row["source_symbol"]]: row["cta_primary_close_usd"]
                          for row in official_rows if row["cta_primary_listing_market"] == "NYSE"})
    direct_latest = pd.Series({ticker: item[2] for ticker, item in quotes.items()})
    return {
        "sessions": [day.isoformat() for day in SESSIONS],
        "signal_at_utc": SIGNAL.isoformat(),
        "capture_utc_first": min(captures).isoformat(),
        "capture_utc_last": max(captures).isoformat(),
        "capture_plan_sha256": sha256(plan_data).hexdigest(),
        "capture_receipts_sha256": sha256(receipts_data).hexdigest(),
        "portfolio_holdings": 503,
        "requested_with_dated_ticker": len(requested),
        "observed_two_daily_bars": len(quotes),
        "missing": missing,
        "yahoo_exchange_counts": dict(Counter(item[0] for item in quotes.values())),
        "archive_latest_session": last_archive_day.date().isoformat(),
        "archive_latest_rows": len(last_archive),
        "archive_latest_sources": dict(Counter(last_archive.source)),
        "archive_close_overlap_25_nov": compare_prices(baseline, direct_prior),
        "cta_nyse_participant_close_overlap_27_nov": compare_prices(official, direct_latest),
        "november_signal_evaluated": False,
        "reserved_months_newly_admitted": 0,
    }


if __name__ == "__main__":
    command = ArgumentParser(description=__doc__)
    command.add_argument("capture", type=Path)
    command.add_argument("archive", type=Path)
    command.add_argument("cta", type=Path)
    arguments = command.parse_args()
    print(json.dumps(audit(arguments.capture, arguments.archive, arguments.cta), sort_keys=True, indent=2))
