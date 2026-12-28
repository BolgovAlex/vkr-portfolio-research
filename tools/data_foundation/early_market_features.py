"""Read WIKI and CMU bars for explicitly validated 1990s issue windows."""

import argparse
import os
from pathlib import Path
import sys

import numpy as np
import pandas as pd

from tools.data_foundation.market_features import (
    CANDLE_FIELDS, OUT, ROOT, SOURCE_CODES, VOLUME_FIELDS, barrier_days, candle_features, xcals,
)
from tools.data_foundation.wind_session import digest
from tools.stage_close.s03 import file_info, load_json, save_json


AUDIT = ROOT / "research/stages/s02/extension_1990"
sys.path.insert(0, str(AUDIT))
from audit_dated_candles import END, START, read_cmu, read_compressed_csv
from audit_daily_prices import BAR, ordered_bars
sys.path.pop(0)


END_KEYS = ["signal_date", "archive_ticker"]
CANDLES = CANDLE_FIELDS + VOLUME_FIELDS
RAW_CMU = ROOT / ".research_work/long_history/s02_early_coverage_round3/raw/cmu_history.tar.gz"
WIKI_HASH = "adfd226694c6f3ec2c56b585d973764180a39a3ec516601721e90096dc1de94f"
CMU_HASH = "0c57ced65ffc0b2f79e2d0962f09581377d3e442bbafd9fca60b6cd06cf01813"
PAIR_HASHES = {
    "wiki": "3512ff8e69562ce7898f8979d0b06cdb61d05fb3f0fad215a6c334c8c7a135b7",
    "cmu": "fd545a9bb1c05515ad26869f9da062692d62b120cdec6954f6a4928bfa484883",
}


def checked(path, expected, label):
    info = {"path": label, "sha256": digest(path), "bytes": path.stat().st_size}
    assert info["sha256"] == expected, label
    return info


def choose_windows(path, months, source):
    pairs = pd.read_parquet(path)
    for field in ("valid_21", "valid_253"):
        actual = pairs.groupby(["date", "ticker"])[field].sum().eq(1).groupby("date").sum()
        pd.testing.assert_series_equal(actual.reindex(months.index, fill_value=0), months[f"{source}_{field[6:]}"],
                                       check_names=False, check_dtype=False)
    candidates = pairs.loc[pairs.valid_21].drop_duplicates(["date", "ticker"], keep=False).copy()
    count253 = pairs.groupby(["date", "ticker"]).valid_253.transform("sum")
    candidates["atr_anchor"] = candidates.valid_253 & count253.reindex(candidates.index).eq(1)
    return candidates


def fields_for_source(source, raw, candidates, dates, banned):
    bars = raw.drop_duplicates(["date", "symbol"], keep=False)
    groups = bars.groupby("symbol", sort=False).indices
    frames = []
    for alias, signals in candidates.groupby("aliases"):
        row_bars = bars.iloc[groups[alias]].set_index("date").reindex(dates)
        positions = dates.get_indexer(signals.date)
        idx = positions + np.arange(-63, 1)[:, None]
        assert (positions >= 63).all()
        windows = dates.to_numpy()[idx]
        allowed = np.ones(idx.shape, dtype=bool)
        for column, ticker in enumerate(signals.ticker):
            if ticker in banned:
                allowed[:, column] &= ~pd.DatetimeIndex(windows[:, column]).isin(banned[ticker])
        clean = ordered_bars(row_bars).to_numpy()[idx]
        assert clean[-21:].all(), alias
        valid21 = allowed[-21:].all(axis=0)
        if source == "wiki":
            raw_fields = ["open", "high", "low", "close", "volume", "split_ratio", "adj_close"]
            packed = [np.where(allowed, row_bars[field].to_numpy()[idx], np.nan) for field in raw_fields]
            with np.errstate(divide="ignore", invalid="ignore"):
                result = candle_features([*packed, np.full(idx.shape, SOURCE_CODES["wiki"])])
            result["atr_14_pct"] = np.where(signals.atr_anchor, result["atr_14_pct"], np.nan)
        else:
            high, low, closing = (row_bars[field].to_numpy()[idx[-21:]] for field in ("high", "low", "close"))
            result = {
                "intraday_range_21_mean": np.where(valid21, ((high - low) / closing).mean(axis=0), np.nan),
                "parkinson_21_annualized": np.where(
                    valid21, np.sqrt(252 * np.square(np.log(high / low)).mean(axis=0) / (4 * np.log(2))), np.nan),
                "atr_14_pct": np.nan, "relative_volume_20": np.nan, "log_volume_z_20": np.nan,
            }
        frames.append(signals[["date", "ticker", "permno", "aliases"]].assign(**result))
    return pd.concat(frames, ignore_index=True).rename(
        columns={"date": "signal_date", "ticker": "archive_ticker", "aliases": "symbol"}
    ).set_index(END_KEYS, verify_integrity=True).sort_index()


def run(check):
    early = Path(os.environ["LOCALAPPDATA"]) / "VKR/open_data/early90"
    audit_result = early / "dated_candle_audit_final"
    wiki = early / "quandl-wiki-kaggle.zip"
    tracked = AUDIT / "monthly_dated_candles.csv"
    monthly = pd.read_csv(tracked, parse_dates=["date"]).set_index("date")
    inputs = [checked(wiki, WIKI_HASH, "%LOCALAPPDATA%/VKR/open_data/early90/quandl-wiki-kaggle.zip"),
              checked(RAW_CMU, CMU_HASH, RAW_CMU.relative_to(ROOT).as_posix()), file_info(tracked)]
    dates = xcals.get_calendar("XNYS", start="1988-12-01", end="2000-01-31").sessions_in_range(
        START, END).tz_localize(None)
    blocked = barrier_days(dates, END)
    frames = {}
    prefixes = {}
    for source, expected in PAIR_HASHES.items():
        path = audit_result / f"{source}_monthly_pairs.parquet"
        inputs.append(checked(path, expected, f"%LOCALAPPDATA%/VKR/open_data/early90/{path.relative_to(early).as_posix()}"))
        candidates = choose_windows(path, monthly, source)
        aliases = set(candidates.aliases)
        if source == "wiki":
            raw = read_compressed_csv(wiki, dates, "ticker", aliases,
                                      ["date", "ticker", *BAR, "split_ratio", "adj_close"])
            raw = raw.rename(columns={"ticker": "symbol"})
        else:
            raw = read_cmu(RAW_CMU, dates, aliases)
        frame = fields_for_source(source, raw, candidates, dates, blocked)
        for date in (pd.Timestamp("1993-12-31"), pd.Timestamp("1998-12-31")):
            prefix = fields_for_source(source, raw.loc[raw.date.le(date)], candidates.loc[candidates.date.le(date)],
                                       dates[dates <= date], blocked)
            expected_prefix = frame.loc[frame.index.get_level_values("signal_date") <= date]
            pd.testing.assert_frame_equal(prefix.drop(columns=CANDLES), expected_prefix.drop(columns=CANDLES),
                                          check_exact=True)
            values, expected = prefix[CANDLES].to_numpy(), expected_prefix[CANDLES].to_numpy()
            np.testing.assert_array_equal(np.isnan(values), np.isnan(expected))
            np.testing.assert_allclose(values, expected, atol=1e-12, rtol=0)
            prefixes.setdefault(str(date.date()), {})[source] = {
                "rows": len(prefix), "maximum_absolute_difference": float(np.nanmax(np.abs(values - expected))),
            }
        frames[source] = frame
    wiki_features, cmu_features = frames["wiki"], frames["cmu"]
    stacked = wiki_features.join(cmu_features, how="outer", lsuffix="_wiki", rsuffix="_cmu")
    both = stacked.permno_wiki.notna() & stacked.permno_cmu.notna()
    assert stacked.loc[both, "permno_wiki"].equals(stacked.loc[both, "permno_cmu"])
    result = pd.DataFrame({"permno": stacked.permno_wiki.combine_first(stacked.permno_cmu).astype(int)})
    for field in CANDLES:
        result[field] = stacked[f"{field}_wiki"].combine_first(stacked[f"{field}_cmu"])
    has_wiki_range = stacked.intraday_range_21_mean_wiki.notna()
    has_cmu_range = stacked.intraday_range_21_mean_cmu.notna()
    result["range_source"] = pd.Series(np.select([has_wiki_range, has_cmu_range], ["wiki", "cmu"], default=""),
                                       index=result.index).replace("", None)
    result["range_symbol"] = stacked.symbol_wiki.where(has_wiki_range, stacked.symbol_cmu.where(has_cmu_range))
    for family, field in (("volume", "relative_volume_20"), ("atr", "atr_14_pct")):
        result[f"{family}_wiki_symbol"] = stacked.symbol_wiki.where(result[field].notna())
    result = result.loc[result[CANDLES].notna().any(axis=1)].sort_index()
    assert not result.reset_index().duplicated(["signal_date", "permno"]).any()
    assert not np.isinf(result[CANDLES].to_numpy()).any()
    for source, frame in frames.items():
        assert frame.index.get_level_values("signal_date").max() == END
        assert frame.intraday_range_21_mean.count() > 0, source
    archive = OUT / "broad_development_features.parquet"
    broad = pd.read_parquet(archive, columns=[*END_KEYS, *CANDLES], filters=[("signal_date", "<=", END)])
    broad = broad.set_index(END_KEYS, verify_integrity=True).sort_index()
    common = result.reindex(broad.index)
    monthly = pd.DataFrame({"member_rows": broad.groupby(level=0).size()})
    for field in CANDLES:
        monthly[f"archive_only_{field}"] = broad[field].notna().groupby(level=0).sum()
        monthly[f"combined_{field}"] = broad[field].combine_first(common[field]).notna().groupby(level=0).sum()
    path = OUT / "early_dated_candle_features.parquet"
    cover = OUT / "early_candle_coverage_by_month.csv"
    report_path = OUT / "early_manifest.json"
    table = result.reset_index()
    csv = monthly.to_csv(lineterminator="\n").encode()
    if check:
        pd.testing.assert_frame_equal(pd.read_parquet(path), table, check_exact=True)
        assert cover.read_bytes() == csv
    else:
        table.to_parquet(path, index=False, compression="zstd")
        cover.write_bytes(csv)
    source_hashes = [file_info(p) for p in (Path(__file__).resolve(), archive, AUDIT / "audit_dated_candles.py",
                                          AUDIT / "audit_daily_prices.py", Path(__file__).with_name("market_features.py"))]
    report = {"id": "s03-early-dated-candles-r1", "rows": len(table), "attached_to_broad_keys": int(
        result.index.isin(broad.index).sum()), "months": len(monthly), "coverage": result[CANDLES].count().to_dict(),
        "archive_only_total": monthly.filter(regex="^archive_only").sum().to_dict(),
        "combined_total": monthly.filter(regex="^combined").sum().to_dict(),
        "first_month": {key: int(value) for key, value in monthly.iloc[0].items()}, "prefix_checks": prefixes,
        "inputs": [*inputs, *source_hashes], "outputs": [file_info(p) for p in (path, cover)]}
    if check:
        assert report == load_json(report_path)
    else:
        save_json(report_path, report)
    print({key: value for key, value in report.items() if key not in {"inputs", "outputs"}}, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    run(parser.parse_args().check)
