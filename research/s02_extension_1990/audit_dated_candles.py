"""Compare 1990-1999 candle coverage on dated PERMNO and same-session closes."""

import argparse
import io
from pathlib import Path
import tarfile
from zipfile import ZipFile

import exchange_calendars as xcals
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv

from audit_daily_prices import BAR, END, START, ordered_bars


JOIN_DAY = pd.Timestamp("1996-01-02")
WINDOWS = (21, 63, 253)
CLOSE_REL_TOL = 0.005
FIRSTAR_START = pd.Timestamp("1999-01-04")
FIRSTAR_END = pd.Timestamp("2001-02-26")
FIRSTAR_PERMNO = 36127
DOCUMENTED_ALIASES = {"AABA": "YHOO"}
CONTROLS = [
    ("Digital Equipment", "DEC-199806", 43916, "1997-12-31"),
    ("McDonnell Douglas", "MD-199707", 26729, "1996-12-31"),
    ("Pan Am", "PN-199109", 20984, "1990-12-31"),
    ("Wang Laboratories", "WAN-199309", 65816, "1991-12-31"),
    ("Enron", "ENRNQ-200411", 23317, "1999-12-31"),
    ("Lehman Brothers", "LEHMQ-201203", 80599, "1999-12-31"),
    ("WorldCom", "WCOEQ-200404", 11042, "1999-12-31"),
    ("Apple", "AAPL", 14593, "1990-01-31"),
    ("Firstar", "USB", FIRSTAR_PERMNO, "1999-12-31"),
    ("Former U.S. Bancorp", "USB-200102", 66157, "1999-12-31"),
    ("U S WEST Media Group", "UMG-200006", 82309, "1998-05-29"),
    ("MediaOne Group", "UMG-200006", 88388, "1998-07-31"),
    ("Yahoo", "AABA", 83435, "1999-12-31"),
    ("Watson Pharmaceuticals", "AGN", 78916, "1999-12-31"),
    ("America Online", "TWX-201806", 77418, "1999-12-31"),
    ("Waste Management", "WM", 11955, "1999-12-31"),
]


def unique_map(frame, key, value):
    unique = frame.groupby(key)[value].agg(lambda x: set(x))
    return unique[unique.map(len).eq(1)].map(lambda x: next(iter(x))).to_dict()


def read_mapping(inputs, spans, signals):
    wrds = pd.read_csv(inputs / "wrds_sp500_changes.csv", parse_dates=["start", "end"])
    wrds = wrds.drop(columns="change").drop_duplicates()
    wrds["symbol"] = wrds.ticker_variants.str.split(r",\s*")
    wrds = wrds.explode("symbol").dropna(subset="symbol")
    wrds_aliases = wrds.groupby("permno").symbol.agg(lambda x: tuple(sorted(set(x)))).to_dict()
    early = pd.read_csv(inputs / "community-pre1996-pit.csv", parse_dates=["start", "end"])
    jan96 = unique_map(pd.read_csv(inputs / "members_19960102.csv"), "label", "permno")
    provider = unique_map(pd.read_csv(inputs / "crsp_permnos.csv"), "label", "permno")
    rows = []
    for day in signals:
        active = spans.loc[spans.start.le(day) & (spans.end.isna() | spans.end.gt(day))]
        historical = unique_map(early.loc[early.start.le(day) & early.end.gt(day)], "label", "permno")
        wrds_active = wrds.loc[wrds.start.le(day) & wrds.end.ge(day)]
        wrds_today = wrds_active.groupby("symbol").permno.agg(lambda x: set(x)).to_dict()
        wrds_start = wrds_active.groupby(["symbol", "start"]).permno.agg(lambda x: set(x)).to_dict()
        for ticker, start in active[["ticker", "start"]].itertuples(index=False, name=None):
            base = ticker.rsplit("-", 1)[0] if ticker[-7:-6] == "-" and ticker[-6:].isdigit() else ticker
            symbol = DOCUMENTED_ALIASES.get(base, base)
            proposals = wrds_today.get(symbol, set())
            matching_start = wrds_start.get((symbol, start), set())
            explicit = {
                "pre1996_crosswalk": historical.get(ticker),
                "jan1996_crosswalk": jan96.get(ticker) if day >= JOIN_DAY else None,
                "provider_crosswalk": provider.get(ticker),
            }
            chosen = {route: permno for route, permno in explicit.items() if permno is not None}
            dated_agreement = proposals.intersection(chosen.values())
            if ticker == "USB" and FIRSTAR_START <= day <= FIRSTAR_END:
                assert FIRSTAR_PERMNO in wrds_today.get("FSR", set())
                route, permno = "firstar_sec_wrds", FIRSTAR_PERMNO
            elif len(set(chosen.values())) > 1 and len(dated_agreement) == 1:
                route, permno = "wrds_resolved_crosswalk", next(iter(dated_agreement))
            elif len(set(chosen.values())) > 1:
                route, permno = "crosswalk_conflict", None
            elif chosen:
                route, permno = next(iter(chosen.items()))
            elif len(matching_start) == 1:
                route, permno = "wrds_dated_start", next(iter(matching_start))
            elif len(proposals) == 1:
                route, permno = "wrds_ticker_candidate", next(iter(proposals))
            else:
                route, permno = ("wrds_ticker_ambiguous" if proposals else "no_crosswalk"), None
            aliases = tuple(sorted({base, *wrds_aliases.get(permno, ())}))
            rows.append((day, ticker, permno, route, bool(proposals and permno not in proposals), aliases))
    links = pd.DataFrame(
        rows, columns=["date", "ticker", "permno", "route", "wrds_ticker_conflict", "aliases"]
    )
    assert not links.duplicated(["date", "ticker"]).any()
    duplicate = links.permno.notna() & links.duplicated(["date", "permno"], keep=False)
    links.loc[duplicate, ["permno", "route"]] = [np.nan, "duplicate_permno_quarantine"]
    return links


def read_compressed_csv(path, dates, id_column, identifiers, columns):
    keep_date = pa.array(dates.date, type=pa.date32())
    options = pacsv.ConvertOptions(include_columns=columns, column_types={"date": pa.date32()})
    chunks = []
    with ZipFile(path) as zipped, zipped.open(zipped.namelist()[0]) as source:
        reader = pacsv.open_csv(source, read_options=pacsv.ReadOptions(block_size=24 << 20),
                                convert_options=options)
        keep_ids = pa.array(sorted(identifiers), type=reader.schema.field(id_column).type)
        for batch in reader:
            mask = pc.and_(pc.is_in(batch.column("date"), keep_date),
                           pc.is_in(batch.column(id_column), keep_ids))
            if pc.any(mask).as_py():
                chunks.append(batch.filter(mask))
    frame = pa.Table.from_batches(chunks).to_pandas()
    frame.date = pd.to_datetime(frame.date)
    return frame


def read_cmu(path, dates, aliases):
    frames = []
    days = {day.strftime("%Y-%m-%d").encode() for day in dates}
    with tarfile.open(path, mode="r|gz") as archive:
        for item in archive:
            symbol = Path(item.name).stem
            if not item.isfile() or not item.name.endswith(".csv") or symbol not in aliases:
                continue
            with archive.extractfile(item) as member:
                lines = [line.replace(b"\t", b",") for line in member if line[:10] in days]
            if lines:
                bars = pd.read_csv(io.BytesIO(b"".join(lines)), encoding="ascii", header=None,
                                   names=["date", "close", "volume", "open", "low", "high"],
                                   parse_dates=["date"])
                frames.append(bars.assign(symbol=symbol))
    return pd.concat(frames, ignore_index=True)


def daily_matrices(frame, dates, symbol="symbol"):
    # Remove all rows on ambiguous keys and retain a full XNYS grid.
    frame = frame.drop_duplicates(["date", symbol], keep=False)
    frame = frame.assign(bars=ordered_bars(frame))
    close = frame.pivot(index="date", columns=symbol, values="close").reindex(dates)
    bars = frame.pivot(index="date", columns=symbol, values="bars").reindex(dates).eq(True)
    return close, bars


def provider_windows(source, signed_prc, links):
    close, bars = source
    need = links.dropna(subset="permno").explode("aliases")
    need = need.loc[need.aliases.isin(close.columns) & need.permno.isin(signed_prc.columns)]
    pairs = need[["permno", "aliases"]].drop_duplicates().reset_index(drop=True)
    prc = signed_prc.loc[:, pairs.permno].to_numpy()
    traded = (prc > 0) & np.isfinite(prc)
    quotes = close.loc[:, pairs.aliases].to_numpy()
    ordered = bars.loc[:, pairs.aliases].to_numpy()
    match = traded & np.isfinite(quotes) & (abs(quotes - prc) <= CLOSE_REL_TOL * prc)
    valid = pd.DataFrame(match & ordered, index=signed_prc.index)
    same_close = pd.DataFrame(match, index=signed_prc.index)
    measures = {f"valid_{w}": valid.rolling(w).sum().eq(w) for w in WINDOWS}
    measures["valid_day"] = valid & same_close.rolling(WINDOWS[0]).sum().eq(WINDOWS[0])
    need = need.merge(pairs.reset_index(names="pair"), on=["permno", "aliases"], validate="many_to_one")
    positions = signed_prc.index.get_indexer(need.date)
    if (positions < 0).any():
        raise ValueError("Mapping contains a date outside the XNYS calendar")
    evidence = need[["date", "ticker", "permno", "route", "aliases", "pair"]].copy()
    for field, values in measures.items():
        evidence[field] = values.to_numpy()[positions, need.pair.to_numpy()]
    # Where two source symbols pass the same window, the source cannot add the release key.
    by_name = evidence.groupby(["date", "ticker"])[list(measures)].sum()
    return by_name.eq(1), evidence


def monthly_coverage(links, baseline, sources):
    detail = links.set_index(["date", "ticker"]).drop(columns="aliases")
    day_index = baseline.index.get_indexer(links.date)
    ticker_index = baseline.columns.get_indexer(links.ticker)
    if (day_index < 0).any() or (ticker_index < 0).any():
        raise ValueError("Baseline grid misses a date or membership label")
    route = detail.route
    summary = pd.DataFrame({
        "members": route.groupby("date").size(),
        "mapped_permno": detail.permno.notna().groupby("date").sum(),
        "wrds_only_candidates": route.eq("wrds_ticker_candidate").groupby("date").sum(),
        "wrds_exact_start": route.eq("wrds_dated_start").groupby("date").sum(),
        "crosswalk_conflicts": route.eq("crosswalk_conflict").groupby("date").sum(),
        "duplicate_permno_quarantines": route.eq("duplicate_permno_quarantine").groupby("date").sum(),
    })
    windows = {"day": baseline, **{str(w): baseline.rolling(w).sum().eq(w) for w in WINDOWS}}
    for length, base in windows.items():
        original = pd.Series(base.to_numpy()[day_index, ticker_index], index=detail.index)
        confirmed = {src: counts[f"valid_{length}"].reindex(detail.index, fill_value=False)
                     for src, counts in sources.items()}
        union = original.copy()
        metric = {f"baseline_{length}": original}
        for src, validated in confirmed.items():
            metric[f"{src}_{length}"] = validated
            metric[f"add_{src}_{length}"] = validated & ~original
            union |= validated
        metric[f"union_{length}"] = union
        metric[f"gain_{length}"] = union & ~original
        summary = summary.join(pd.DataFrame(metric).groupby("date").sum())
    return summary


def control_rows(sources, signed_prc, mappings, catalog):
    rows = []
    for name, ticker, permno, date in CONTROLS:
        day = pd.Timestamp(date)
        mapping = mappings.loc[mappings.date.eq(day) & mappings.ticker.eq(ticker)]
        aliases = sorted({ticker.split("-")[0], *(mapping.aliases.iat[0] if len(mapping) else ())})
        window = signed_prc.loc[:day].iloc[-WINDOWS[0]:].index
        ref = signed_prc.reindex(columns=[permno]).loc[window, permno]
        for src, (close, bars) in sources.items():
            for alias in aliases:
                q = close.reindex(columns=[alias]).loc[window, alias]
                matched = ref.gt(0) & (q - ref).abs().le(CLOSE_REL_TOL * ref)
                available = bars.reindex(columns=[alias], fill_value=False).loc[window, alias]
                catalog_name = catalog.get(alias, "") if src == "cmu" else ""
                rows.append((name, ticker, permno, day.date(), src, alias, catalog_name, int(available.sum()),
                             int(ref.gt(0).sum()), int(matched.sum()),
                             int((matched & available).sum())))
    return pd.DataFrame(rows, columns=["company", "label", "permno", "date", "source", "symbol",
                                      "cmu_catalog_name", "ordered_bar_days", "positive_prc_days", "close_match_days",
                                      "validated_bar_days"])


def main(inputs, cmu_archive, output):
    calendar = xcals.get_calendar("XNYS", start="1988-12-01", end="2000-01-31")
    dates = calendar.sessions_in_range(START, END).tz_localize(None)
    signals = pd.DatetimeIndex(pd.Series(dates).groupby(dates.to_period("M")).max())
    signals = signals[signals.year >= 1990]
    spans = pd.read_parquet(inputs / "membership_intervals.parquet")
    links = read_mapping(inputs, spans, signals)
    aliases = set(links.aliases.explode())
    permnos = set(links.permno.dropna().astype(int)) | {item[2] for item in CONTROLS}
    crsp = read_compressed_csv(inputs / "crsp-kaggle-meliodaz.zip", dates, "PERMNO", permnos,
                               ["date", "PERMNO", "PRC"])
    crsp = crsp.drop_duplicates(["date", "PERMNO"], keep=False)
    signed_prc = crsp.pivot(index="date", columns="PERMNO", values="PRC").reindex(dates)
    del crsp
    wiki = read_compressed_csv(inputs / "quandl-wiki-kaggle.zip", dates, "ticker", aliases,
                               ["date", "ticker", *BAR]).rename(columns={"ticker": "symbol"})
    sources = {"wiki": daily_matrices(wiki, dates), "cmu": daily_matrices(read_cmu(cmu_archive, dates, aliases), dates)}
    del wiki
    prices = pd.read_parquet(inputs / "prices.parquet", columns=["date", "ticker", *BAR],
                             filters=[("date", ">=", START), ("date", "<=", END)])
    labels = sorted(links.ticker.unique())
    _, baseline = daily_matrices(prices.loc[prices.ticker.isin(labels)], dates, "ticker")
    baseline = baseline.reindex(columns=labels, fill_value=False)
    counts = {}
    output.mkdir(parents=True, exist_ok=True)
    for name, series in sources.items():
        counts[name], evidence = provider_windows(series, signed_prc, links)
        evidence.drop(columns="pair").to_parquet(output / f"{name}_monthly_pairs.parquet", index=False)
        for cutoff in (pd.Timestamp("1993-12-31"), pd.Timestamp("1998-12-31")):
            shortened = tuple(matrix.loc[:cutoff] for matrix in series)
            limited, _ = provider_windows(shortened, signed_prc.loc[:cutoff], links.loc[links.date.le(cutoff)])
            pd.testing.assert_frame_equal(counts[name].loc[:cutoff], limited)
    monthly = monthly_coverage(links, baseline, counts)
    assert len(monthly) == 120 and monthly.members.eq(500).all()
    assert all(monthly[f"union_{length}"].le(monthly.members).all()
               for length in ("day", *WINDOWS))
    assert not links.dropna(subset="permno").duplicated(["date", "permno"]).any()
    catalog = dict(line.split(", ", 1) for line in cmu_archive.with_name("cmu_history.txt")
                   .read_text(encoding="utf-8").splitlines() if line and not line.startswith("#"))
    monthly.to_csv(output / "monthly_dated_candles.csv", lineterminator="\n")
    control_rows(sources, signed_prc, links, catalog).to_csv(output / "dated_examples.csv", index=False, lineterminator="\n")
    links.drop(columns="aliases").to_parquet(output / "monthly_crosswalk.parquet", index=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("cmu_archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    main(args.inputs, args.cmu_archive, args.output)
