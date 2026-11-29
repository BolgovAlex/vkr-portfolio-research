"""Восстановление опоры S02 и месячных исходов CRSP для ранней проверки S05."""

import json
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from tools.repro.s02_finnhub_window_screen import (
    ORIGINAL_PRICES_SHA,
    PINNED,
    REPLAY_SHA,
    ROOT,
    WINDOW,
    read_compressed_csv,
    read_mapping,
    sha,
)
from tools.repro.s02_yahoo_1996_expansion import MIN_NAMES, S02, original_admission


BASELINE = S02 / "monthly_dated_candles.csv"
YAHOO_1996 = S02 / "yahoo_1996_expansion/result.json"
KIBOT = S02 / "kibot_daily_expansion"
YAHOO_HISTORICAL = S02 / "yahoo_historical_symbols"
CRSP = "crsp-kaggle-meliodaz.zip"
LAST_LABEL_END = pd.Timestamp("2000-01-31")
SOURCE_KEYS = ["date", "ticker"]
KEYS = ["signal_date", "archive_ticker"]

REPORT_SHA256 = {
    BASELINE: "9db7ae607ba54ba64af91b97cf362cd351e0001adedb5fdd28ce620d0fb06f18",
    YAHOO_1996: "7d519fc8d2938ffe20e9152b913774455c5d9e5f49170c51af68e1740753c707",
    KIBOT / "result.json": "507e00178af548a80fb399ec3a090cd2ffed34c64ae722dd620e7e85f5b5b8bd",
    KIBOT / "added_issues.csv": "0b5adc0140a2af217d8e2f0fa38475560678e02e8e4aa7cf15b86ed756e3af08",
    YAHOO_HISTORICAL / "result.json": "5816fd3ddf76a113d5aa0d1ce76c539873d2f270f6fb86c1f82da345a618420c",
    YAHOO_HISTORICAL / "added_issues.csv": "7a7222672deb48cac711496408a6fafaa43932e6ffa41b6ea3c5c8340e5e5e8a",
}


def input_hashes(inputs: Path, replay: Path) -> dict[str, str]:
    """Проверить закрепленные входы и вернуть их SHA-256 для отчета."""
    files = {
        f"inputs/{name}": (inputs / name, expected)
        for name, expected in {**PINNED, "prices.parquet": ORIGINAL_PRICES_SHA}.items()
    }
    files.update({
        f"replay/{source}_monthly_pairs.parquet": (replay / f"{source}_monthly_pairs.parquet", expected)
        for source, expected in REPLAY_SHA.items()
    })
    files.update({
        path.relative_to(ROOT).as_posix(): (path, expected)
        for path, expected in REPORT_SHA256.items()
    })
    hashes = {}
    for name, (path, expected) in files.items():
        digest = sha(path)
        if digest != expected:
            raise ValueError(f"SHA-256 не совпадает для {name}: {digest}")
        hashes[name] = digest
    return hashes


def _counts(admitted):
    return pd.Series({day: len(tickers) for day, tickers in admitted.items()}, name="s02_count").sort_index()


def _add_keys(admitted, links, additions):
    if additions.duplicated(SOURCE_KEYS).any() or additions.duplicated(["date", "permno"]).any():
        raise ValueError("Повторный ключ в дополнении S02")
    mapped = additions.merge(
        links[[*SOURCE_KEYS, "permno", "wrds_ticker_conflict"]],
        on=SOURCE_KEYS,
        how="left",
        validate="one_to_one",
        suffixes=("", "_mapped"),
    )
    if not mapped.permno.eq(mapped.permno_mapped).all() or mapped.wrds_ticker_conflict.any():
        raise ValueError("Ключ дополнения S02 расходится с датированной привязкой PERMNO")
    for day, group in additions.groupby("date"):
        tickers = set(group.ticker)
        if admitted[day] & tickers:
            raise ValueError(f"Ключи дополнения уже входят в S02 на {day.date()}")
        admitted[day].update(tickers)


def _check_expansion(report, before, after, additions, source):
    counts = additions.groupby("date").size()
    historical_counts = None
    if source == KIBOT.name:
        if additions.screen.value_counts().to_dict() != report["verified_additions_by_screen"]:
            raise ValueError("Счетчики по правилам сопоставления расходятся с отчетом Kibot")
        historical_counts = additions.loc[additions.screen.eq("historical_symbol")].groupby("date").size()
    elif len(additions) != report["confirmed_new_pairs"]:
        raise ValueError("Число ключей расходится с отчетом Yahoo")

    windows = {pd.Timestamp(day): values for day, values in report["windows"].items()}
    targets = before.index[before.lt(MIN_NAMES)]
    if set(windows) != set(targets) or not counts.index.isin(targets).all():
        raise ValueError(f"Даты проверки расходятся с отчетом {source}")
    if (len(windows) != report["dates_evaluated"]
            or before.ge(MIN_NAMES).sum() != report["admitted_months_before"]
            or after.ge(MIN_NAMES).sum() != report["admitted_months_after"]
            or list(after.index[before.lt(MIN_NAMES) & after.ge(MIN_NAMES)].strftime("%Y-%m-%d"))
            != report["newly_admitted_dates"]):
        raise ValueError(f"Итоговые счетчики расходятся с отчетом {source}")
    for day, window in windows.items():
        if (before.at[day] != window["before"] or after.at[day] != window["after"]
                or after.at[day] - before.at[day] != counts.get(day, 0)
                or (after.at[day] >= MIN_NAMES) != window["passes_200"]):
            raise ValueError(f"Счетчики на {day.date()} расходятся с отчетом {source}")
        if "added" in window and counts.get(day, 0) != window["added"]:
            raise ValueError(f"Число добавлений на {day.date()} расходится с отчетом {source}")
        if historical_counts is not None and (
            before.at[day] + historical_counts.get(day, 0) != window["after_historical_symbols"]
        ):
            raise ValueError(f"Число совпадений по архивной метке на {day.date()} расходится с отчетом Kibot")


def _support(inputs, replay, sessions):
    signals = pd.DatetimeIndex(pd.read_csv(BASELINE, usecols=["date"], parse_dates=["date"]).date)
    links = read_mapping(inputs, pd.read_parquet(inputs / "membership_intervals.parquet"), signals)
    if not links.groupby("date").size().eq(500).all():
        raise ValueError("Ожидаемый состав S02 - 500 выпусков на дату сигнала")
    first = sessions.get_loc(signals[0]) - WINDOW + 1
    _, admitted = original_admission(inputs, replay, links, sessions[first:sessions.get_loc(signals[-1]) + 1])

    before = _counts(admitted)
    report = json.loads(YAHOO_1996.read_bytes())
    rows = [
        (pd.Timestamp(day), ticker, permno)
        for day, window in report["windows"].items()
        for ticker, permno in window["added"].items()
    ]
    _add_keys(admitted, links, pd.DataFrame(rows, columns=[*SOURCE_KEYS, "permno"]))
    after = _counts(admitted)
    if (before.ge(MIN_NAMES).sum() != report["admitted_months_original"]
            or after.ge(MIN_NAMES).sum() != report["admitted_months_augmented"]
            or list(after.index[before.lt(MIN_NAMES) & after.ge(MIN_NAMES)].strftime("%Y-%m-%d"))
            != report["new_admissions"]):
        raise ValueError("Итоговые счетчики расходятся с отчетом Yahoo 1996")
    for day, window in report["windows"].items():
        day = pd.Timestamp(day)
        if (before.at[day] != window["original_count"] or after.at[day] != window["augmented_count"]
                or (after.at[day] >= MIN_NAMES) != window["admitted"]):
            raise ValueError(f"Счетчики на {day.date()} расходятся с отчетом Yahoo 1996")

    for source in (KIBOT, YAHOO_HISTORICAL):
        additions = pd.read_csv(source / "added_issues.csv", parse_dates=["date"], keep_default_na=False)
        report = json.loads((source / "result.json").read_bytes())
        before = after
        _add_keys(admitted, links, additions)
        after = _counts(admitted)
        _check_expansion(report, before, after, additions, source.name)

    eligible = after.loc[after.ge(MIN_NAMES)]
    keys = pd.DataFrame(
        [(day, ticker) for day in eligible.index for ticker in admitted[day]],
        columns=SOURCE_KEYS,
    )
    support = keys.merge(links.drop(columns=["route", "aliases"]), on=SOURCE_KEYS, validate="one_to_one")
    support["s02_count"] = support.date.map(eligible)
    support = support.loc[~support.wrds_ticker_conflict, [*SOURCE_KEYS, "permno", "s02_count"]].copy()
    if support.permno.isna().any() or support.duplicated(["date", "permno"]).any():
        raise ValueError("У ключа S05 нет однозначного PERMNO")
    support["permno"] = support.permno.astype("int64")
    return support.rename(columns=dict(zip(SOURCE_KEYS, KEYS))).sort_values(KEYS).reset_index(drop=True)


def _monthly_outcomes(support, session_months, crsp):
    crsp = crsp.drop_duplicates(["date", "PERMNO"], keep=False)
    ret = pd.to_numeric(crsp.RET, errors="coerce").astype("float64")
    prc = pd.to_numeric(crsp.PRC, errors="coerce")
    valid = np.isfinite(ret) & ret.ge(-1) & np.isfinite(prc) & prc.gt(0)
    daily = crsp[["date", "PERMNO"]].rename(columns={"PERMNO": "permno"}).assign(gross=(1 + ret).where(valid))
    path = support[[*KEYS, "permno", "target_month"]].merge(session_months, on="target_month")
    path = path.merge(daily, on=["date", "permno"], how="left", validate="many_to_one")
    groups = path.groupby(KEYS, sort=False).gross
    full = groups.count().eq(groups.size())
    outcomes = (groups.prod() - 1).where(full).rename("y").reset_index()
    if len(outcomes) != len(support):
        raise ValueError("Для части ключей S05 отсутствует календарь исходов")
    return outcomes


def build_panel(inputs: Path, replay: Path) -> pd.DataFrame:
    """Собрать датированные ключи S05 и пометить неполные исходы CRSP."""
    hashes = input_hashes(inputs, replay)
    sessions = xcals.get_calendar("XNYS", start="1988-12-01", end=LAST_LABEL_END).sessions.tz_localize(None)
    panel = _support(inputs, replay, sessions)
    panel["target_month"] = panel.signal_date.dt.to_period("M") + 1
    session_months = pd.DataFrame({"date": sessions, "target_month": sessions.to_period("M")})
    session_months = session_months.loc[session_months.target_month.isin(panel.target_month)]
    label_dates = session_months.groupby("target_month").date.max()
    panel["label_end_date"] = panel.target_month.map(label_dates)
    if panel.label_end_date.max() != LAST_LABEL_END or panel.label_end_date.isna().any():
        raise ValueError("Календарь исходов S05 не совпадает с протоколом")
    panel["available_at_utc"] = (panel.label_end_date + pd.Timedelta(days=1)).dt.tz_localize("UTC")

    crsp = read_compressed_csv(
        inputs / CRSP,
        pd.DatetimeIndex(session_months.date),
        "PERMNO",
        set(panel.permno),
        ["date", "PERMNO", "PRC", "RET"],
    )
    outcomes = _monthly_outcomes(panel, session_months, crsp)
    panel = panel.drop(columns="target_month").merge(outcomes, on=KEYS, validate="one_to_one")
    panel["outcome_status"] = np.where(panel.y.notna(), "observed", "incomplete_crsp")
    panel.attrs["input_sha256"] = hashes
    return panel
