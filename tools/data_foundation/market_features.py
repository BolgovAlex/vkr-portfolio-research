"""Build causal monthly close, candle and volume features on two development universes."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from tools.data_foundation.s02_aon_overlay import apply_row_overlay
from tools.data_foundation.wind_session import ADMISSION_QUARANTINES
from tools.long_history.data_gap_register import EXITS, FLAGS, MEMBERS, PRICES, ROOT, xcals
from tools.stage_close.s03 import file_info, load_json, save_json


OUT = ROOT / "research/stages/s03/market_features"
FOUNDATION = ROOT / "research/data_foundation"
S02 = FOUNDATION / "s02"
S02_DAILY = FOUNDATION / "s02_daily"
AON = ROOT / "research/stages/s02/aon_overlay"
BLOCKS = ROOT / "research/data_coverage_1990/inactive_keys.csv"
BASE_COLUMNS = ["signal_date", "security_id"]
PRICE = "adjusted_close_archive"
T0 = pd.Timestamp("1988-12-01")
FIRST_SIGNAL = pd.Timestamp("1990-01-01")
END = pd.Timestamp("2021-12-31")
WINDOW = 253
SOURCE_CODES = {
    source: code for code, source in enumerate(("yahoo", "tiingo", "wiki"))
}
CLOSE_FIELDS = [
    "momentum_21", "momentum_63", "momentum_126", "momentum_252",
    "volatility_21_annualized", "volatility_63_annualized", "drawdown_252",
]
TECHNICAL_FIELDS = [
    "sma_gap_20", "sma_gap_50", "sma_gap_200", "rsi_14",
    "macd_12_26_pct", "macd_12_26_9_hist_pct", "bollinger_z_20", "volatility_252_annualized",
]
CANDLE_FIELDS = ["intraday_range_21_mean", "parkinson_21_annualized", "atr_14_pct"]
VOLUME_FIELDS = ["relative_volume_20", "log_volume_z_20"]
FIELDS = [*CLOSE_FIELDS, *TECHNICAL_FIELDS, *CANDLE_FIELDS, *VOLUME_FIELDS]


def positive(values):
    return np.isfinite(values) & (values > 0)


def smooth(previous, newer, alpha):
    state = previous
    for value in newer:
        state = alpha * value + (1 - alpha) * state
    return state


def ema_path(values, lag):
    path = np.empty((len(values) - lag + 1, values.shape[1]))
    path[0] = values[:lag].mean(axis=0)
    alpha = 2 / (lag + 1)
    for index, value in enumerate(values[lag:], 1):
        path[index] = alpha * value + (1 - alpha) * path[index - 1]
    return path


def close_features(prices, sources=None):
    """Rows are consecutive calendar sessions, columns are signal windows."""
    values = prices[-1]
    returns = prices[1:] / prices[:-1] - 1

    def within(count, estimate):
        allowed = positive(prices[-count:]).all(axis=0)
        if sources is not None:
            allowed &= (sources[-count:] == sources[-1:]).all(axis=0)
        return np.where(allowed, estimate, np.nan)

    result = {}
    for lag in (21, 63, 126, 252):
        result[f"momentum_{lag}"] = within(lag + 1, values / prices[-1 - lag] - 1)
    for lag in (21, 63, 252):
        result[f"volatility_{lag}_annualized"] = within(lag + 1, returns[-lag:].std(axis=0, ddof=1) * np.sqrt(252))
    result["drawdown_252"] = within(252, values / prices[-252:].max(axis=0) - 1)
    for lag in (20, 50, 200):
        result[f"sma_gap_{lag}"] = within(lag, values / prices[-lag:].mean(axis=0) - 1)
    changes = prices[-100:] - prices[-101:-1]
    up, down = np.maximum(changes, 0), np.maximum(-changes, 0)
    gain = smooth(up[:14].mean(axis=0), up[14:], 1 / 14)
    loss = smooth(down[:14].mean(axis=0), down[14:], 1 / 14)
    fraction = np.divide(gain, gain + loss, out=np.full_like(gain, 0.5), where=(gain + loss) != 0)
    result["rsi_14"] = within(101, 100 * fraction)
    short_ema = ema_path(prices[-100:], 12)
    long_ema = ema_path(prices[-100:], 26)
    macd = short_ema[-len(long_ema):] - long_ema
    result["macd_12_26_pct"] = within(100, macd[-1] / values)
    result["macd_12_26_9_hist_pct"] = within(100, (macd[-1] - ema_path(macd, 9)[-1]) / values)
    center, spread = prices[-20:].mean(axis=0), prices[-20:].std(axis=0)
    result["bollinger_z_20"] = within(20, np.divide(
        values - center, spread, out=np.full_like(values, np.nan), where=np.ptp(prices[-20:], axis=0) > 0))
    return result


def candle_features(bars, replay_prices=None, replay_sources=None):
    opening, high, low, close, volume, split, adjusted, sources = bars
    valid = (positive(opening) & positive(high) & positive(low) & positive(close) & positive(adjusted)
             & positive(volume) & (high >= np.maximum(opening, close)) & (low <= np.minimum(opening, close))
             & (high >= low) & (sources >= 0) & (sources == sources[-1:]))
    if replay_prices is not None:
        # Exact vendor and alias plus independent agreement of normalized close paths.
        archive_path = adjusted / adjusted[-1:]
        replay_path = replay_prices / replay_prices[-1:]
        valid &= (sources == replay_sources) & np.isclose(archive_path, replay_path, rtol=1e-6, atol=0)

    scaled_high, scaled_low = high * adjusted / close, low * adjusted / close
    true_range = np.maximum.reduce([
        scaled_high[1:] - scaled_low[1:], abs(scaled_high[1:] - adjusted[:-1]),
        abs(scaled_low[1:] - adjusted[:-1]),
    ])
    atr = smooth(true_range[:14].mean(axis=0), true_range[14:], 1 / 14)
    valid21 = valid[-21:].all(axis=0)
    no_split = np.where(sources == SOURCE_CODES["yahoo"], split == 0, split == 1)
    valid_volume = valid21 & no_split[-21:].all(axis=0)
    log_volume = np.log(volume[-21:])
    center, spread = log_volume[:-1].mean(axis=0), log_volume[:-1].std(axis=0, ddof=1)
    z = np.divide(log_volume[-1] - center, spread, out=np.full_like(center, np.nan),
                  where=np.ptp(log_volume[:-1], axis=0) > 0)
    return {
        "intraday_range_21_mean": np.where(valid21, ((high[-21:] - low[-21:]) / close[-21:]).mean(axis=0), np.nan),
        "parkinson_21_annualized": np.where(valid21, np.sqrt(
            252 * np.square(np.log(high[-21:] / low[-21:])).mean(axis=0) / (4 * np.log(2))), np.nan),
        "atr_14_pct": np.where(valid.all(axis=0), atr / adjusted[-1], np.nan),
        "relative_volume_20": np.where(valid_volume, volume[-1] / volume[-21:-1].mean(axis=0), np.nan),
        "log_volume_z_20": np.where(valid_volume, z, np.nan),
    }


def barrier_days(sessions, end):
    flags = pd.read_csv(FLAGS, usecols=["ticker", "date"], parse_dates=["date"])
    inactive = pd.read_csv(BLOCKS, usecols=["archive_ticker", "date", "ordinary_bar_admitted"],
                           parse_dates=["date"]).rename(columns={"archive_ticker": "ticker"})
    blocked = pd.concat([flags, inactive.loc[~inactive.ordinary_bar_admitted, flags.columns]])
    result = {ticker: set(rows.date) for ticker, rows in blocked.loc[blocked.date.le(end)].groupby("ticker")}
    for row in pd.read_csv(EXITS, parse_dates=["last_trade", "last_member_day"]).itertuples():
        days = sessions[(sessions > row.last_trade) & (sessions <= row.last_member_day)]
        if len(days):
            result.setdefault(row.ticker, set()).update(days)
    return result


def load_legacy(end):
    windows = pd.read_parquet(S02_DAILY / "development_signal_windows.parquet",
                              filters=[("signal_date", "<=", end)])
    blocked = pd.concat([pd.read_csv(path, usecols=BASE_COLUMNS, parse_dates=["signal_date"])
                         for path in ADMISSION_QUARANTINES]).drop_duplicates()
    windows = windows.loc[~pd.MultiIndex.from_frame(windows[BASE_COLUMNS]).isin(
        pd.MultiIndex.from_frame(blocked[BASE_COLUMNS]))]
    daily = pd.read_parquet(S02_DAILY / "development_warmup_closes.parquet",
                            filters=[("session_date", "<=", end)])
    admissions = pd.read_parquet(S02 / "admissions.parquet", columns=BASE_COLUMNS + ["signal_at_utc"],
                                 filters=[("signal_date", "<=", end)])
    windows = windows.merge(admissions, on=BASE_COLUMNS, validate="one_to_one")
    assert not windows.duplicated(["signal_date", "provider_ticker"]).any()
    return windows, daily


def apply_aon(rule, prices, sources, history, signals, ticker, identifiers=None):
    if ticker != rule["provider_ticker"]:
        return prices
    event = pd.Timestamp(rule["canceled_ex_date"])
    previous = pd.Timestamp(rule["previous_session"])
    signal_ids = np.ones(len(signals), dtype=bool) if identifiers is None else identifiers == rule["security_id"]
    spans_event = (history[0] <= previous) & (signals >= event) & signal_ids
    assert pd.Timestamp(rule["first_assumed_usable_at_utc"]) < event.tz_localize("UTC") + pd.Timedelta(hours=23)
    source = rule["provider_source"]
    spans_event &= ((history == event) & (sources == source)).any(axis=0)
    spans_event &= ((history == previous) & (sources == source)).any(axis=0)
    return np.where((history < event) & spans_event, prices * rule["multiply_earlier_levels_by"], prices)


def build(end):
    dates = xcals.get_calendar("XNYS", start=T0, end="2022-01-10").sessions_in_range(T0, end).tz_localize(None)
    signals = pd.DatetimeIndex(pd.Series(dates).groupby(dates.to_period("M")).max())
    signals = signals[signals >= FIRST_SIGNAL]
    positions = pd.Series(dates.get_indexer(signals), index=signals)
    spans = pd.read_parquet(MEMBERS)
    spans = spans.loc[spans.start.le(end) & (spans.end.isna() | spans.end.gt(FIRST_SIGNAL))]
    windows, daily = load_legacy(end)
    tickers = sorted(set(spans.ticker) | set(windows.provider_ticker))
    bars_cols = ["open", "high", "low", "close", "volume", "stock_splits", "adj_close"]
    archive = pd.read_parquet(PRICES, columns=["date", "ticker", "source", *bars_cols],
                              filters=[("date", ">=", T0), ("date", "<=", end), ("ticker", "in", tickers)])
    assert not archive.duplicated(["ticker", "date"]).any()
    assert not daily.duplicated(["provider_ticker", "session_date"]).any()
    barred = barrier_days(dates, end)
    aon = load_json(AON / "manifest.json")["daily_relative_adjustment"]
    archive_indices = archive.groupby("ticker", sort=False).indices
    daily_indices = daily.groupby("provider_ticker", sort=False).indices
    legacy_groups = dict(tuple(windows.groupby("provider_ticker")))
    interval_groups = dict(tuple(spans.groupby("ticker")))
    broad_frames, legacy_frames = [], []
    lags = np.arange(-WINDOW + 1, 1)[:, None]
    for ticker in tickers:
        series = archive.iloc[archive_indices.get(ticker, [])].set_index("date").reindex(dates)
        series.loc[dates.isin(barred.get(ticker, ())) | series.source.eq("carried-patch"), :] = np.nan
        source = series.source.fillna("").to_numpy(dtype=object)
        data = series[bars_cols].to_numpy().T
        quotes = np.where(positive(data[-1]) & positive(data[3]), data[-1], np.nan)
        source_codes = series.source.map(SOURCE_CODES).fillna(-1).to_numpy()
        if ticker in interval_groups:
            member = np.zeros(len(signals), dtype=bool)
            for span in interval_groups[ticker].itertuples():
                active = (signals >= span.start) & (pd.isna(span.end) | (signals < span.end))
                assert not np.any(member & active)
                member |= active
            if member.any():
                signal = signals[member]
                last = positions.loc[signal].to_numpy()
                idx = last + lags
                prices = apply_aon(aon, quotes[idx], source[idx], dates.to_numpy()[idx], signal.to_numpy(), ticker)
                bar_window = [*data[:-1, idx[-64:]], prices[-64:], source_codes[idx[-64:]]]
                with np.errstate(invalid="ignore", divide="ignore"):
                    features = close_features(prices, source[idx]) | candle_features(bar_window)
                broad_frames.append(pd.DataFrame({
                    "signal_date": signal, "archive_ticker": ticker, "signal_archive_source": source[last],
                    "observed_archive_close": positive(prices[-1]), **features
                }))
        if ticker in legacy_groups:
            keys = legacy_groups[ticker]
            last = positions.loc[keys.signal_date].to_numpy()
            idx = last + lags
            saved = daily.iloc[daily_indices[ticker]].set_index("session_date").reindex(dates)
            control = saved[PRICE].to_numpy()[idx]
            control_src = saved.source.to_numpy(dtype=object)[idx]
            clocks = saved.assumed_available_at_utc.array.asi8[idx]
            assert (clocks != pd.NaT.value).all() and (clocks <= keys.signal_at_utc.array.asi8).all()
            assert positive(control).all() and np.array_equal(dates.to_numpy()[idx[0]], keys.first_session)
            history = dates.to_numpy()[idx]
            args = history, keys.signal_date.to_numpy(), ticker, keys.security_id.to_numpy()
            control = apply_aon(aon, control, control_src, *args)
            corrected = apply_aon(aon, quotes[idx], source[idx], *args)
            bar_window = [*data[:-1, idx[-64:]], corrected[-64:], source_codes[idx[-64:]]]
            replay_sources = saved.source.map(SOURCE_CODES).fillna(-1).to_numpy()[idx[-64:]]
            with np.errstate(invalid="ignore", divide="ignore"):
                features = close_features(control) | candle_features(bar_window, control[-64:], replay_sources)
            legacy_frames.append(keys.assign(**features))
    broad = pd.concat(broad_frames, ignore_index=True).sort_values(["signal_date", "archive_ticker"], ignore_index=True)
    legacy = pd.concat(legacy_frames, ignore_index=True).sort_values(BASE_COLUMNS, ignore_index=True)
    assert not broad.duplicated(["signal_date", "archive_ticker"]).any()
    assert not legacy.duplicated(BASE_COLUMNS).any() and len(legacy) == len(windows)
    assert broad.signal_date.max() == legacy.signal_date.max() == end
    for frame in (broad, legacy):
        assert (set(FIELDS) <= set(frame.columns)) and not np.isinf(frame[FIELDS].to_numpy()).any()
        assert frame.rsi_14.dropna().between(0, 100).all()
        assert frame[CANDLE_FIELDS + VOLUME_FIELDS[:1]].min().ge(0).all()
    return broad, legacy


def check_feature_gates():
    price = np.arange(100., 164.)[:, None]
    volume = np.arange(1., 65.)[:, None]
    splits = np.zeros_like(price)
    src = np.zeros_like(price)
    bars = [price, 1.02 * price, 0.99 * price, price, volume, splits, price, src]
    base = candle_features(bars)
    np.testing.assert_allclose(base["relative_volume_20"], [64 / 53.5], atol=1e-12, rtol=0)
    np.testing.assert_allclose(base["intraday_range_21_mean"], [0.03], atol=1e-12, rtol=0)
    np.testing.assert_allclose(base["parkinson_21_annualized"],
                               [np.log(1.02 / 0.99) * np.sqrt(252 / (4 * np.log(2)))], atol=1e-12, rtol=0)
    assert np.isfinite(base["atr_14_pct"]).all()
    sources = src.copy()
    sources[-2] = SOURCE_CODES["tiingo"]
    switched = candle_features([*bars[:-1], sources])
    assert all(np.isnan(values).all() for values in switched.values())
    splits[-4] = 2
    split_window = candle_features(bars)
    assert all(np.isnan(split_window[name]).all() for name in VOLUME_FIELDS)
    assert np.isfinite(split_window["atr_14_pct"]).all()
    gaps = volume.copy()
    gaps[-12] = np.nan
    missing = candle_features([*bars[:4], gaps, *bars[5:]])
    assert all(np.isnan(values).all() for values in missing.values())
    np.testing.assert_allclose(close_features(np.arange(100., 353.)[:, None])["rsi_14"], [100])
    assert np.isnan(close_features(np.ones((253, 1)))["bollinger_z_20"]).all()


def verification(broad, legacy, cutoff):
    check_feature_gates()
    expected = pd.read_parquet(S02 / "price_features.parquet")
    overlay = pd.read_parquet(AON / "price_features_overlay.parquet")
    expected = apply_row_overlay(expected, overlay).merge(
        legacy[BASE_COLUMNS], on=BASE_COLUMNS, validate="one_to_one"
    ).sort_values(BASE_COLUMNS)
    assert len(expected) == len(legacy)
    errors = (expected[CLOSE_FIELDS].to_numpy() - legacy[CLOSE_FIELDS].to_numpy())
    np.testing.assert_allclose(errors, 0, atol=1e-12, rtol=0)
    prefixes = {}
    for stop in ("2008-09-30", "2018-06-29", "2020-03-31"):
        earlier = pd.Timestamp(stop)
        if earlier >= cutoff:
            continue
        short_broad, short_legacy = build(earlier)
        maximum = 0.0
        for full, prefix in ((broad, short_broad), (legacy, short_legacy)):
            expected = full.loc[full.signal_date.le(earlier)].reset_index(drop=True)
            pd.testing.assert_frame_equal(expected.drop(columns=FIELDS), prefix.drop(columns=FIELDS),
                                          check_exact=True)
            left, right = expected[FIELDS].to_numpy(), prefix[FIELDS].to_numpy()
            np.testing.assert_array_equal(np.isnan(left), np.isnan(right))
            np.testing.assert_allclose(left, right, atol=1e-12, rtol=0)
            maximum = max(maximum, float(np.nanmax(np.abs(left - right))))
        prefixes[stop] = {"broad_rows": len(short_broad), "s02_rows": len(short_legacy),
                          "maximum_absolute_difference": maximum}
    return {"s02_reference_feature_values": errors.size,
            "s02_reference_max_absolute_error": float(np.abs(errors).max()),
            "feature_gate_checks": "passed", "prefix_checks": prefixes}


def coverage(frame):
    source_cols = {"archive_close": "observed_archive_close"} if "observed_archive_close" in frame else {}
    status = frame[FIELDS].notna().assign(member_rows=1, **{name: frame[col] for name, col in source_cols.items()})
    return status.groupby(frame.signal_date).sum()


def run(check):
    broad, legacy = build(END)
    checks = verification(broad, legacy, END)
    paths = [OUT / name for name in ("broad_development_features.parquet", "development_features.parquet")]
    filenames = [OUT / name for name in ("broad_coverage_by_month.csv", "s02_coverage_by_month.csv")]
    for path, table, frame in zip(paths, filenames, (broad, legacy)):
        contents = coverage(frame).to_csv(lineterminator="\n")
        if check:
            pd.testing.assert_frame_equal(pd.read_parquet(path), frame, check_exact=True)
            assert table.read_bytes() == contents.encode()
        else:
            frame.to_parquet(path, index=False, compression="zstd")
            table.write_bytes(contents.encode())
    code = Path(__file__).resolve()
    inputs = [PRICES, MEMBERS, FLAGS, EXITS, BLOCKS, *ADMISSION_QUARANTINES,
              S02 / "admissions.parquet", S02 / "price_features.parquet",
              S02_DAILY / "development_signal_windows.parquet", S02_DAILY / "development_warmup_closes.parquet",
              AON / "price_features_overlay.parquet", AON / "manifest.json", OUT / "protocol.json",
              ROOT / "requirements/long-history.txt", code]
    report = {"id": "s03-market-features-r1", "development_end": str(END.date()), "checks": checks,
              "broad": {"rows": len(broad), "months": broad.signal_date.nunique(),
                        "coverage": broad[FIELDS].count().to_dict()},
              "s02": {"rows": len(legacy), "months": legacy.signal_date.nunique(),
                      "coverage": legacy[FIELDS].count().to_dict()},
              "inputs": [file_info(path) for path in inputs],
              "outputs": [file_info(path) for path in [*paths, *filenames]]}
    if check:
        assert report == load_json(OUT / "manifest.json")
    else:
        save_json(OUT / "manifest.json", report)
    print(report["broad"], report["s02"], checks, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    run(parser.parse_args().check)
