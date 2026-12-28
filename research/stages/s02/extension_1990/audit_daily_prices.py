"""Reproduce the 1989-1999 calendar and coverage checks from pinned local inputs."""

import argparse
from pathlib import Path
from zipfile import ZipFile

import exchange_calendars as xcals
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv


START = pd.Timestamp("1989-01-01")
END = pd.Timestamp("1999-12-31")
OHLC = ["open", "high", "low", "close"]
BAR = [*OHLC, "volume"]


def full_bars(rows):
    return rows[BAR].notna().all(axis=1) & rows.volume.gt(0)


def ordered_bars(rows):
    return (
        full_bars(rows)
        & rows[OHLC].gt(0).all(axis=1)
        & rows.high.ge(rows[["open", "low", "close"]].max(axis=1))
        & rows.low.le(rows[["open", "high", "close"]].min(axis=1))
    )


def read_wiki_anchors(path, dates):
    """Read the compressed source without extracting or importing later rows."""
    keep = pa.array(dates.date, type=pa.date32())
    options = pacsv.ConvertOptions(include_columns=["date", "ticker", *BAR])
    with ZipFile(path) as archive, archive.open("WIKI_PRICES.csv") as source:
        reader = pacsv.open_csv(source, convert_options=options)
        rows = [batch.filter(pc.is_in(batch.column("date"), keep)) for batch in reader]
    frame = pa.Table.from_batches(rows).to_pandas()
    frame.date = pd.to_datetime(frame.date)
    return frame


def monthly_windows(inputs, output):
    """Count price windows on the calendar using exact archival labels."""
    calendar = xcals.get_calendar("XNYS", start="1988-12-01", end="2000-01-31")
    sessions = calendar.sessions_in_range(START, END).tz_localize(None)
    monthly = pd.DatetimeIndex(pd.Series(sessions).groupby(sessions.to_period("M")).max())
    monthly = monthly[monthly.year >= 1990]
    spans = pd.read_parquet(inputs / "membership_intervals.parquet")
    spans = spans.loc[spans.start.le(END) & (spans.end.isna() | spans.end.ge(START))]
    labels = sorted(spans.ticker.unique())
    prices = pd.read_parquet(inputs / "prices.parquet", columns=["date", "ticker", *BAR],
                             filters=[("date", ">=", START), ("date", "<=", END)])
    prices = prices.loc[prices.ticker.isin(labels)].copy()
    wiki = read_wiki_anchors(inputs / "quandl-wiki-kaggle.zip", sessions)
    wiki = wiki.loc[wiki.ticker.isin(labels)].copy()

    matrices = {}
    for name, bars, valid, windows in (
        ("johnbrick_close", prices, prices.close.gt(0), (21, 63, 253)),
        ("johnbrick_ohlcv", prices, ordered_bars(prices), (21, 63, 253)),
        ("wiki_ohlcv_exact", wiki, ordered_bars(wiki), (21, 63, 253)),
    ):
        matrix = (bars.assign(valid=valid).pivot(index="date", columns="ticker", values="valid")
                  .reindex(index=sessions, columns=labels).eq(True))
        for window in windows:
            matrices[f"{name}_{window}"] = matrix.rolling(window).sum().loc[monthly].eq(window)

    rows = []
    for day in monthly:
        active = spans.loc[spans.start.le(day) & (spans.end.isna() | spans.end.gt(day)), "ticker"].unique()
        rows.append({"date": day.date(), "community_members": len(active),
                     **{key: matrix.loc[day, active].sum() for key, matrix in matrices.items()}})
    pd.DataFrame(rows).to_csv(output, index=False, lineterminator="\n")


def main(inputs, output):
    calendar = xcals.get_calendar("XNYS", start="1988-12-01", end="2000-01-31")
    sessions = calendar.sessions_in_range(START, END).tz_localize(None)
    annual = pd.Series(sessions).groupby(sessions.year).agg(["size", "min", "max"])
    anchors = pd.DatetimeIndex(pd.concat([annual["min"], annual["max"]]).sort_values())

    spans = pd.read_parquet(inputs / "membership_intervals.parquet")
    member_dates = pd.read_parquet(
        inputs / "members.parquet", filters=[("date", "in", list(anchors))]
    )
    rows = pd.read_parquet(
        inputs / "prices.parquet",
        columns=["date", "ticker", "source", *BAR],
        filters=[("date", "in", list(anchors))],
    )
    wiki = read_wiki_anchors(inputs / "quandl-wiki-kaggle.zip", anchors)
    wrds = pd.read_csv(inputs / "wrds_sp500_changes.csv", parse_dates=["start", "end"])
    wrds = wrds[["permno", "start", "end"]].drop_duplicates()

    report = []
    for date in anchors:
        active = spans.loc[spans.start.le(date) & (spans.end.isna() | spans.end.gt(date))]
        direct_members = member_dates.loc[member_dates.date.eq(date), "ticker"]
        bars = rows.loc[rows.date.eq(date)].set_index("ticker")
        bars = bars.reindex(active.ticker)
        wiki_day = wiki.loc[wiki.date.eq(date)].set_index("ticker")
        wiki_exact = wiki_day.reindex(active.ticker)
        bases = active.ticker.str.replace(r"-\d{6}$", "", regex=True)
        wiki_base = wiki_day.reindex(bases)
        report.append(
            {
                "date": date.date(),
                "session_in_year": "first" if date == annual.loc[date.year, "min"] else "last",
                "xnys_sessions_in_year": annual.loc[date.year, "size"],
                "community_interval_members": active.ticker.nunique(),
                "community_snapshot_members": direct_members.nunique(),
                "community_snapshot_interval_overlap": len(set(direct_members) & set(active.ticker)),
                "wrds_public_members": wrds.loc[wrds.start.le(date) & wrds.end.ge(date), "permno"].nunique(),
                "community_any_close": bars.close.notna().sum(),
                "community_full_ohlcv": full_bars(bars).sum(),
                "community_ordered_ohlcv": ordered_bars(bars).sum(),
                "community_yahoo_full_ohlcv": (full_bars(bars) & bars.source.eq("yahoo")).sum(),
                "wiki_all_full_ohlcv": full_bars(wiki_day).sum(),
                "wiki_exact_label_full_ohlcv": full_bars(wiki_exact).sum(),
                "wiki_base_label_full_ohlcv": full_bars(wiki_base).sum(),
                "wiki_base_label_ordered_ohlcv": ordered_bars(wiki_base).sum(),
            }
        )
    pd.DataFrame(report).to_csv(output, index=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--monthly-windows", action="store_true")
    args = parser.parse_args()
    audit = monthly_windows if args.monthly_windows else main
    audit(args.inputs, args.output)
