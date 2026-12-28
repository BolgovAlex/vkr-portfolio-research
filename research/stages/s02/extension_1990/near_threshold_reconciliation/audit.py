"""Compare separate 253-session price sources for early S02 candidate issues."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path

import exchange_calendars as xcals
import pandas as pd

from audit_dated_candles import read_compressed_csv
from audit_daily_prices import BAR, ordered_bars


HERE = Path(__file__).resolve().parent
EARLY = HERE.parent
CRSP_SHA = "0aaf4f22aca6525ddf8500314b019dda65f4a21649a0b57b602dc244d2985ecc"
WIKI_SHA = "adfd226694c6f3ec2c56b585d973764180a39a3ec516601721e90096dc1de94f"
SIGNALS = ("1992-06-30", "1992-09-30")
ISSUES = {"ADSK": 85631, "AMD": 61241, "CMCSA": 25022, "CSC": 40125, "DOW": 20626, "GWW": 52695, "MAS": 34032}
KIBOT = {"ADSK": 1, "AMD": 2, "CMCSA": 9, "GWW": 1, "MAS": 1}
TOLERANCE = 0.005


def verify(path, expected):
    with path.open("rb") as source:
        sha = file_digest(source, "sha256").hexdigest()
    if sha != expected:
        raise ValueError(f"{path}: SHA-256 differs")
    return {"bytes": path.stat().st_size, "sha256": sha}


def check_window(bars, control, dates, factor):
    rows = bars.reindex(dates).join(control)
    coherent = ordered_bars(rows)
    nominal_close = rows.close * factor
    error = (nominal_close - rows.PRC).abs() / rows.PRC
    positive = rows.PRC.gt(0)
    admitted = coherent & positive & error.le(TOLERANCE)

    failed = []
    for day in rows.index[~admitted]:
        observed = rows.loc[day]
        failed.append({
            "date": day.date().isoformat(),
            "coherent_ohlcv": bool(coherent.at[day]),
            "source_close": None if pd.isna(observed.close) else float(observed.close),
            "comparison_close": None if pd.isna(observed.close) else float(nominal_close.at[day]),
            "crsp_prc": None if pd.isna(observed.PRC) else float(observed.PRC),
            "relative_error": float(error.at[day]) if positive.at[day] and pd.notna(error.at[day]) else None,
        })
    return {"valid_ohlcv": int(coherent.sum()), "positive_crsp_closes": int(positive.sum()),
            "passing_sessions": int(admitted.sum()), "failed_sessions": failed}


def audit(crsp, wiki, kibot_directory):
    receipts = {"crsp": verify(crsp, CRSP_SHA), "wiki": verify(wiki, WIKI_SHA), "kibot": {}}
    kibot_receipts = json.loads((EARLY / "kibot_daily_expansion/receipts.json").read_bytes())
    sessions = xcals.get_calendar("XNYS", start="1990-01-01", end="1993-01-01").sessions
    windows = {signal: sessions[sessions <= signal][-253:] for signal in SIGNALS}
    if any(len(window) != 253 for window in windows.values()):
        raise ValueError("the development calendar does not cover the expected windows")
    dates = windows[SIGNALS[0]].union(windows[SIGNALS[1]])
    anchors = read_compressed_csv(crsp, dates, "PERMNO", set(ISSUES.values()), ["date", "PERMNO", "PRC"])
    wiki_rows = read_compressed_csv(wiki, dates, "ticker", set(ISSUES), ["date", "ticker", *BAR])
    audits = []
    october = {}
    for symbol, permno in ISSUES.items():
        control = anchors.loc[anchors.PERMNO.eq(permno), ["date", "PRC"]].set_index("date", verify_integrity=True)
        wiki_bars = wiki_rows.loc[wiki_rows.ticker.eq(symbol)].set_index("date", verify_integrity=True)
        series = [("WIKI", wiki_bars, 1)]
        if symbol in KIBOT:
            path = kibot_directory / f"{symbol}.csv"
            receipts["kibot"][symbol] = verify(path, kibot_receipts[symbol]["sha256"])
            kibot = pd.read_csv(
                path, names=["date", *BAR], parse_dates=["date"], date_format="%m/%d/%Y",
            ).set_index("date", verify_integrity=True)
            series.append(("Kibot", kibot, KIBOT[symbol]))
        for source, bars, factor in series:
            audits.append({
                "symbol": symbol, "permno": permno, "source": source, "price_factor_for_comparison": factor,
                "windows": {signal: check_window(bars, control, dates, factor) for signal, dates in windows.items()},
            })
        if symbol in {"DOW", "GWW", "MAS"}:
            date = "1991-10-14"
            october[symbol] = {
                "wiki_prior_session_close": float(wiki_bars.at["1991-10-11", "close"]),
                "wiki_close": float(wiki_bars.at[date, "close"]),
                "wiki_high": float(wiki_bars.at[date, "high"]),
                "crsp_prc": float(control.at[date, "PRC"]),
                "kibot_close": float(kibot.at[date, "close"]) if symbol in KIBOT else None,
            }
    return {
        "receipts": receipts, "tolerance": TOLERANCE,
        "scope": "Per-source diagnosis only, no mixed OHLCV window and no change to the admission registry",
        "factor_scope": {
            "AMD": "Scenario for pure split adjustment using the issuer's 2:1, not a confirmed Kibot basis",
            "CMCSA": "Formal ratio product, not an accepted nominal conversion across different share classes",
        },
        "signals": {signal: {"first_session": dates[0].date().isoformat(), "sessions": len(dates)}
                    for signal, dates in windows.items()},
        "windows": audits, "wiki_columbus_day_1991": october,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--crsp", type=Path, required=True)
    parser.add_argument("--wiki", type=Path, required=True)
    parser.add_argument("--kibot-directory", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = json.dumps(audit(args.crsp, args.wiki, args.kibot_directory), indent=2) + "\n"
    if args.check:
        if result.encode() != (HERE / "result.json").read_bytes():
            raise SystemExit("result.json differs from the frozen audit")
        print("result.json: byte-for-byte match")
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
