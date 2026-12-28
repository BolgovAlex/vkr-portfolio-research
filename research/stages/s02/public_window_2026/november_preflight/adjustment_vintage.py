"""Проверь смещение доходности при соединении двух выгрузок Yahoo."""

from argparse import ArgumentParser
from hashlib import file_digest, sha256
import json
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from .price_probe import ARCHIVE_SHA, SIGNAL


TICKERS = {"BAX", "FTV", "HII", "NEE", "YUM"}


def audit(capture, archive):
    dates = xcals.get_calendar("XNYS").sessions_in_range("2025-11-01", "2026-11-30")[-253:]
    observed = dates[:-1]
    assert observed[-1] == pd.Timestamp("2026-11-27")
    assert len(observed) == 252
    with archive.open("rb") as stream:
        assert file_digest(stream, "sha256").hexdigest() == ARCHIVE_SHA
    prices = pd.read_parquet(archive, columns=["date", "ticker", "close", "source", "adj_close"],
                             filters=[("date", ">=", observed[0]), ("ticker", "in", sorted(TICKERS))])
    prices = prices.loc[prices.source.eq("yahoo")]
    assert prices.date.max() == observed[-2] == pd.Timestamp("2026-11-25")
    receipts_data = (capture / "receipts.json").read_bytes()
    receipts = json.loads(receipts_data)
    assert len(receipts) == len(TICKERS) and {row["ticker"] for row in receipts} == TICKERS

    results = {}
    for row in receipts:
        ticker = row["ticker"]
        assert row["status"] == "observed" and row["sessions"] == len(observed)
        captured = pd.Timestamp(row["captured_at_utc"])
        assert observed[-1].date() < captured.tz_convert("America/New_York").date() and captured < SIGNAL
        data = (capture / f"{ticker}.json").read_bytes()
        assert sha256(data).hexdigest() == row["sha256"]
        chart = json.loads(data)["chart"]
        assert chart["error"] is None
        daily, = chart["result"]
        meta = daily["meta"]
        assert (meta["symbol"], meta["currency"], meta["instrumentType"]) == (ticker, "USD", "EQUITY")
        index = pd.to_datetime(daily["timestamp"], unit="s", utc=True).tz_convert("America/New_York")
        assert index.tz_localize(None).normalize().equals(observed)
        raw, = daily["indicators"]["quote"]
        adjusted, = daily["indicators"]["adjclose"]
        bar_columns = [raw[field] for field in ("open", "high", "low", "close", "volume")]
        values = np.array(bar_columns + [adjusted["adjclose"]])
        assert np.isfinite(values).all() and (values > 0).all()
        new = pd.DataFrame({"raw": raw["close"], "adj": adjusted["adjclose"]}, index=observed)
        old = prices.loc[prices.ticker.eq(ticker)].set_index("date").sort_index()
        old.index = old.index.astype(observed.dtype)
        assert old.index.equals(observed[:-1]) and np.isfinite(old.adj_close).all() and old.adj_close.gt(0).all()
        shared = new.join(old, how="inner", validate="one_to_one")
        assert shared.raw.eq(shared.close).all()
        ratio = shared.adj / shared.adj_close
        latest_dividend = daily["events"]["dividends"][str(daily["timestamp"][-1])]
        assert latest_dividend["date"] == daily["timestamp"][-1] and latest_dividend["amount"] > 0
        consistent = new.adj.iat[-1] / new.adj.iat[-2] - 1
        mixed = new.adj.iat[-1] / old.adj_close.iat[-1] - 1
        ratio_departure = (ratio / ratio.iat[-1] - 1).abs().max()
        results[ticker] = {
            "shared_matching_raw_closes": len(shared),
            "yahoo_event_amount_usd": latest_dividend["amount"],
            "adjustment_factor_at_last_overlap": round(float(ratio.iat[-1]), 10),
            "max_departure_from_last_overlap_factor_bps": round(float(ratio_departure) * 10_000, 5),
            "consistent_return_bps": round(float(consistent) * 10_000, 5),
            "mixed_return_bps": round(float(mixed) * 10_000, 5),
            "consistent_minus_mixed_bps": round(float(consistent - mixed) * 10_000, 5),
            "sign_changed": bool(np.sign(consistent) != np.sign(mixed)),
        }
    return {
        "first_observed_session": observed[0].date().isoformat(),
        "last_observed_session": observed[-1].date().isoformat(),
        "fixed_signal_date": dates[-1].date().isoformat(),
        "observed_sessions_per_ticker": len(observed),
        "receipt_sha256": sha256(receipts_data).hexdigest(),
        "tickers": results,
        "november_signal_evaluated": False,
        "reserved_months_newly_admitted": 0,
    }


if __name__ == "__main__":
    command = ArgumentParser(description=__doc__)
    command.add_argument("capture", type=Path)
    command.add_argument("archive", type=Path)
    arguments = command.parse_args()
    print(json.dumps(audit(arguments.capture, arguments.archive), sort_keys=True, indent=2, allow_nan=False))
