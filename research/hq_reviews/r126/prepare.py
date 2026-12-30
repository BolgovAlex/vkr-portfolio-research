"""Подготовка общего входа R126 в отдельном каталоге штаба"""

import argparse
import hashlib
import json
import math
import sys
import zipfile
from collections import defaultdict
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
S02 = REPO / "research/data_foundation"
EARLY = REPO / "research/stages/s02/extension_1990"
S03 = REPO / "research/stages/s03/market_features"
sys.path.insert(0, str(HERE.parent))
from r124.prepare import save, store, tape


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def verify(name, root):
    paths = []
    for line in (HERE / name).read_text().splitlines():
        digest, file = line.split()
        path = root / file
        check(hashlib.sha256(path.read_bytes()).hexdigest() == digest, file)
        paths.append(path)
    return paths


def calendar():
    check(version("exchange_calendars") == "4.13.3", "Версия XNYS")
    sessions = (
        xcals.get_calendar("XNYS", start="1989-01-01", end="2021-12-31")
        .sessions.strftime("%Y-%m-%d")
        .tolist()
    )
    dates = tape.dates("2021-12-31")
    closes = {d[:7]: d for d in sessions if d >= "1990-01-01"}
    check(
        len(dates) == 384 and list(closes.values()) == dates, "Расхождение календарей"
    )
    return sessions, dates


def links(sessions):
    fields = [
        "signal_date",
        "security_id",
        "ticker",
        "provider_ticker",
        "signal_at_utc",
        "admission_pass",
        "membership_available_at_utc",
        "ticker_known_at_utc",
        "cusip_known_at_utc",
    ]
    source = pq.read_table(
        S02 / "s02/admissions.parquet",
        columns=fields,
        filters=[("signal_date", "<=", pd.Timestamp("2021-12-31"))],
    ).to_pandas()
    ok = source["admission_pass"].fillna("").ne("")
    for field in fields[-3:]:
        ok &= source[field] <= source["signal_at_utc"]
    check(ok.all(), "Не подтверждено время S02")
    daily = S02 / "s02_daily"
    controls = pq.read_table(
        daily / "development_signal_windows.parquet",
        columns=["signal_date", "security_id", "provider_ticker", "first_session"],
    ).to_pandas()
    keys = ["signal_date", "security_id", "provider_ticker"]
    linked = source.merge(controls, on=keys, validate="1:1", how="inner")
    check(len(linked) == len(source) == len(controls), "Ключи окна S02")
    panel = pq.read_table(
        daily / "development_warmup_closes.parquet",
        columns=["session_date", "provider_ticker", "adjusted_close_archive"],
    ).to_pandas()
    check(not panel.duplicated(["provider_ticker", "session_date"]).any(), "Дубли S02")
    vals = panel.adjusted_close_archive
    panel["seen"] = np.isfinite(vals) & (vals > 0)
    matrix = panel.pivot(index="session_date", columns="provider_ticker", values="seen")
    index = pd.to_datetime(sessions)
    check(matrix.index.isin(index).all(), "Дата S02 вне календаря")
    counts = matrix.reindex(index).eq(True).rolling(253, min_periods=253).sum()
    points = defaultdict(list)
    for r in linked.sort_values(keys).itertuples():
        i = index.get_loc(r.signal_date)
        check(i >= 252 and r.first_session == index[i - 252], "Граница 253 сессий S02")
        n = int(counts.at[r.signal_date, r.provider_ticker])
        points[r.signal_date.date().isoformat()].append(
            [r.security_id, r.ticker, r.provider_ticker, sessions[i - 252], n]
        )
    return points


def verified_windows():
    for source, sub, stats in [
        ("kibot", "kibot_daily_expansion", "verified_early"),
        ("yahoo", "yahoo_historical_symbols", "yahoo_historical"),
    ]:
        proof = tape.read(EARLY / sub / "added_issues.csv")
        keys = {
            (x["date"], x["ticker"], int(x["permno"]), x["source_symbol"]): x[
                "first_session"
            ]
            for x in proof
        }
        check(len(keys) == len(proof), "Повтор добавления S02")
        fields = [
            "signal_date",
            "archive_ticker",
            "permno",
            "source_symbol",
            "blocked_sessions_253",
            "adjusted_close_253_agrees",
        ]
        data = pq.read_table(
            S03 / stats / "features.parquet",
            columns=fields,
            filters=[("source", "=", source)],
        ).to_pylist()
        for row in data:
            day = row["signal_date"].date().isoformat()
            key = day, row["archive_ticker"], row["permno"], row["source_symbol"]
            check(
                row["blocked_sessions_253"] == 0 and key in keys, "Ошибка проверки S03"
            )
            yield (*key, source, keys.pop(key), row["adjusted_close_253_agrees"])
        check(not keys, "Есть строки только в S02")


def quote(raw, adjusted):
    if any(
        type(x) not in (int, float) or not math.isfinite(x) or x <= 0
        for x in (raw, adjusted)
    ):
        return None
    return [raw, adjusted]


def fetch(z, symbol, receipt, yahoo=False):
    check(
        receipt["status"] == ("daily_equity" if yahoo else "daily_csv"),
        "Статус квитанции",
    )
    name = symbol + (".json" if yahoo else ".csv")
    check(z.namelist().count(name) == 1, "Нет единственного файла " + name)
    body = z.read(name)
    check(hashlib.sha256(body).hexdigest() == receipt["sha256"], "Хеш " + name)
    return body


def kibot(body, wanted):
    keys = {
        datetime.strptime(d, "%Y-%m-%d").strftime("%m/%d/%Y").encode(): d
        for d in wanted
    }
    out = {}
    for line in body.splitlines():
        day = keys.get(line.partition(b",")[0])
        if not day:
            continue
        check(day not in out, "Дубль Kibot")
        out[day] = float(line.split(b",")[4])
    return out


def yahoo(body, wanted):
    data = json.loads(body)["chart"]["result"][0]
    values = data["indicators"]
    out = {}
    ny = ZoneInfo("America/New_York")
    for i, stamp in enumerate(data["timestamp"]):
        day = datetime.fromtimestamp(stamp, ny).date().isoformat()
        if day in wanted:
            check(day not in out, "Дубль Yahoo")
            out[day] = quote(
                values["quote"][0]["close"][i], values["adjclose"][0]["adjclose"][i]
            )
    return out


def early(paths, sessions):
    def read(path):
        return json.loads(path.read_bytes())

    folder = EARLY / "kibot_daily_expansion"
    rec = read(folder / "receipts.json") | read(folder / "alias_receipts.json")
    adj = read(S03 / "verified_early/adjusted_receipts.json")
    yrec = read(EARLY / "yahoo_historical_symbols/quotes.json")["quotes"]
    positions = {d: i for i, d in enumerate(sessions)}
    grouped = defaultdict(list)
    for d, t, p, symbol, source, start, agrees in verified_windows():
        i = positions[d]
        check(positions[start] == i - 252 and d < "2000-01-01", "Граница раннего окна")
        grouped[source, symbol].append(
            (d, t, p, start, agrees, sessions[i - 252 : i + 1])
        )
    evidence = defaultdict(list)
    values = defaultdict(list)
    with (
        zipfile.ZipFile(paths[0]) as nominal,
        zipfile.ZipFile(paths[1]) as adjusted,
        zipfile.ZipFile(paths[2]) as charts,
    ):
        for (src, symbol), windows in sorted(grouped.items()):
            wanted = {d for w in windows for d in w[-1]}
            if src == "kibot":
                raw = kibot(fetch(nominal, symbol, rec[symbol]), wanted)
                fixed = kibot(fetch(adjusted, symbol, adj[symbol]), wanted)
                data = {d: quote(raw.get(d), fixed.get(d)) for d in wanted}
            else:
                data = yahoo(fetch(charts, symbol, yrec[symbol], True), wanted)
            for d, t, p, start, agrees, days in windows:
                if src == "yahoo":
                    check(yrec[symbol]["permno"] == p, "Выпуск Yahoo")
                bars = [data.get(k) for k in days]
                n = sum(v is not None for v in bars)
                meta = [t, str(p), src, symbol, start, agrees, n]
                evidence[d].append(meta)
                values[d].append([*meta, bars])
    return evidence, values


def run(root, public, local):
    verify("sources.sha256", REPO)
    paths = verify("archives.sha256", root)
    sessions, days = calendar()
    s02 = links(sessions)
    early_map, prices = early(paths, sessions)
    public.mkdir()
    local.mkdir(mode=0o700)
    save(public / "sessions.csv", [{"day": d} for d in sessions])
    for name, panel in [("funds", s02), ("early", early_map), ("prices", prices)]:
        check(set(panel) <= set(days), name + " вне календаря")
        store(local, name, ({"day": d, "rows": sorted(panel[d])} for d in days))
    summary = []
    for d, base, extra in tape.months(days):
        ids = {(r["ticker"], r["id"]) for r in extra}
        check(all((r[0], r[1]) in ids for r in early_map[d]), "Идентификаторы R124")
        summary.append(
            {
                "day": d,
                "index_members": len(base),
                "funds": len(s02[d]),
                "funds_253": sum(x[-1] == 253 for x in s02[d]),
                "early": len(early_map[d]),
                "early_253": sum(r[-1] == 253 and r[-2] for r in early_map[d]),
            }
        )
    save(public / "months.csv", summary)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ["archives", "public", "local"]:
        p.add_argument(key, type=Path)
    args = p.parse_args()
    run(args.archives, args.public, args.local)
