"""Проверь свежие датированные тикеры по оригиналам Shelton и SPY."""

from collections import Counter
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pandas as pd
from lxml import html

from tools.repro import audit_s02_2026_public_window as panel

from .audit import HERE, checked_document, holdings
from .price_probe import observations_in_portfolio


def read_shelton(record):
    original_path = sys.path.copy()
    try:
        sys.path.insert(0, str(panel.ROOT / "tools/stage_close/s02_recent"))
        recent = import_module("build_recent")
        protocol = json.loads((recent.OUT / "protocol.json").read_bytes())
        return recent, protocol, pd.DataFrame(recent.read_shelton(record, protocol))
    finally:
        sys.path[:] = original_path


def audit():
    source = json.loads((HERE / "shelton_sources.json").read_bytes())
    digest = "ebbf49d70f4a388e694655223b318b9b6660adbec9f488bbf5ab4ec9c7a4afce"
    source_zip = HERE / "shelton_sources.zip"
    assert sha256(source_zip.read_bytes()).hexdigest() == digest
    sources = json.loads((HERE / "sources.json").read_bytes())
    signal = pd.Timestamp(sources["signal_at_utc"])
    signal_day = signal.tz_convert("America/New_York").tz_localize(None).normalize()
    current_report = sources["portfolio_report"]
    transfer = source["ticker_transfer"]
    with (
        TemporaryDirectory() as directory,
        ZipFile(source_zip) as shelton,
        ZipFile(HERE / "source_bundle.zip") as spy,
        ZipFile(HERE.parent / "sec_spy_sources.zip") as earlier,
    ):
        for role in ("xml", "index"):
            receipt = source[role]
            local = Path(directory) / Path(receipt["file"]).name
            local.write_bytes(checked_document(shelton, receipt))
            source[role] = {**receipt, "file": str(local)}
        notice = checked_document(shelton, transfer["issuer_8k"])
        notice_text = " ".join(html.fromstring(notice).text_content().split())
        transfer_date = pd.Timestamp(transfer["effective_date"])
        assert transfer_date.strftime("%B %-d, %Y") in notice_text
        assert "from The Nasdaq Stock Market LLC to the New York Stock Exchange" in notice_text
        assert f'Class B Common Stock from “{transfer["reported_ticker"]}” to “{transfer["current_ticker"]}”' in notice_text
        assert pd.Timestamp(source["report_date"]) < transfer_date <= signal_day
        recent, protocol, aliases = read_shelton(source)
        original_index = earlier.read(panel.SEC_INDEX)
        assert sha256(original_index).hexdigest() == panel.FRESH[panel.SEC_INDEX]
        path = Path(directory) / current_report["file"]
        path.write_bytes(checked_document(spy, current_report))
        with panel.native_s02() as (_, parser):
            current = holdings(parser, original_index, current_report["accession"], path, current_report["sha256"])

    assert len(aliases) == aliases.cusip.nunique() == 499
    first_available, = aliases.available_at_utc.unique()
    assert pd.Timestamp(first_available) <= pd.Timestamp(source["captured_at_utc"]) < signal
    previous_signal = pd.Timestamp("2026-10-30T23:00:00Z")
    before_release, previous = recent.latest_aliases(
        aliases, previous_signal, pd.Timestamp("2026-10-30"), protocol["report_age_cap_days"],
    )
    assert not before_release and previous is None
    known, chosen = recent.latest_aliases(aliases, signal, signal_day, protocol["report_age_cap_days"])
    duplicate_tickers = set(chosen.loc[chosen.groupby("ticker").cusip.transform("nunique").gt(1), "ticker"])
    status = Counter()
    matched = {}
    for holding in current.itertuples(index=False):
        evidence = known.get(holding.cusip)
        if evidence is None:
            status["no_exact_primary_ticker_observation"] += 1
        elif len(evidence) != 1 or evidence.ticker.iat[0] in duplicate_tickers:
            status["ambiguous_primary_ticker_observation"] += 1
        elif holding.isin and evidence["isin"].iat[0] and holding.isin != evidence["isin"].iat[0]:
            status["inconsistent_primary_isin"] += 1
        else:
            matched[holding.cusip] = evidence.ticker.iat[0]
            status["dated_ticker"] += 1

    old = observations_in_portfolio()
    same = {key for key, ticker in matched.items() if old.get(key) == ticker}
    assert matched[transfer["cusip"]] == transfer["reported_ticker"]
    return {
        "signal_at_utc": signal.isoformat(),
        "shelton_accession": source["accession"],
        "shelton_report_date": source["report_date"],
        "shelton_available_at_utc": pd.Timestamp(first_available).isoformat(),
        "shelton_captured_at_utc": source["captured_at_utc"],
        "shelton_report_age_days": (signal_day - pd.Timestamp(source["report_date"])).days,
        "shelton_direct_cusip_ticker_rows": len(aliases),
        "spy_positions": len(current),
        "spy_positions_with_valid_cusip": int(current.cusip.notna().sum()),
        "ticker_status": dict(status),
        "previous_price_probe_same_cusip_and_ticker": len(same),
        "not_in_previous_price_probe": {key: matched[key] for key in sorted(matched.keys() - same)},
        "previous_price_probe_not_in_shelton": {key: old[key] for key in sorted(old.keys() - matched.keys())},
        "confirmed_ticker_transfer_after_shelton_report": {
            field: transfer[field] for field in ("cusip", "reported_ticker", "current_ticker", "effective_date",
                                                  "old_listing", "new_listing")
        },
        "available_for_october_signal": False,
        "november_signal_evaluated": False,
        "reserved_months_newly_admitted": 0,
    }


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False, indent=2, sort_keys=True))
