"""Общий запрос R126. Признаки и идентификатор на старте, версии исхода отдельно"""

import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r125.january import series
from r126 import feed
from r126.results.astra.api import assess, enrich
from r126.results.sol_1.api import identify
from r126.results.sol_2.api import window
from r126.results.sol_3.api import advance
from r126.results.sol_4.api import changes

SCREENS = ("full", "candidate", "full_id", "early_depth", "fund_depth", "full_id_depth")
ROLES = HERE.parent / "results"


def require(ok, where):
    if not ok:
        raise ValueError(where)


def screen(features, ids):
    require(features.keys() == ids.keys(), "Разные ключи признаков и идентификаторов")
    full = {k for k, v in features.items() if v["complete"]}
    identified = {k for k, v in ids.items() if v["status"] == "OK"}
    early = {k for k, v in features.items() if v["early253"] is True}
    fund = {k for k, v in features.items() if v["fund253"] is True}
    return {
        "full": full,
        "candidate": identified,
        "full_id": full & identified,
        "early_depth": early,
        "fund_depth": fund,
        "full_id_depth": full
        & identified
        & (
            (early & {k for k, v in ids.items() if v["permno"] is not None})
            | (fund & {k for k, v in ids.items() if v["cusip"] is not None})
        ),
    }


def rows_with_answer(rows, fields):
    return {
        t for t, v in rows.items() if any(v[k]["value"] is not None for k in fields)
    }


def early_pair(start, end, left, prior, recent):
    require(
        left["members"] == prior.keys() == recent.keys(), f"{start} - разный состав"
    )
    former = rows_with_answer(prior, ("s03", "yahoo_long", "fnspid"))
    later = rows_with_answer(recent, ("kibot", "yahoo"))
    all_keys = former | later
    new = later - former
    return {
        "start": start,
        "end": end,
        "members": len(prior),
        "before": len(former),
        "added": len(new),
        "after": len(all_keys),
        "added_full_id": len(new & left["full_id"]),
        "after_full_id": len(all_keys & left["full_id"]),
        "after_full_id_depth": len(all_keys & left["full_id_depth"]),
    }


def feature_versions():
    files = (
        "broad_development_features",
        "early_dated_candle_features",
        "verified_early/features",
        "yahoo_historical/features",
    )
    manifest = feed.tape.ROOT / "sources.sha256"
    pins = {
        name: h
        for h, name in (line.split() for line in manifest.read_text().splitlines())
    }
    out = {}
    for source, file in zip(("base", *feed.tape.PRIORITY), files, strict=True):
        name = f"research/stages/s03/market_features/{file}.parquet"
        out[source] = {"path": name, "sha256": pins[name]}
    return out


def detail(frame, ticker, fields):
    if ticker not in fields:
        return None
    base, extra = (
        [x for x in frame[k] if x["ticker"] == ticker] for k in ("base", "extra")
    )
    (row,) = enrich(base, extra)
    require(
        [k for k, v in row["values"].items() if v is not None]
        == fields[ticker]["fields"],
        "Набор признаков " + ticker,
    )
    return {**fields[ticker], "values": row["values"], "sources": row["sources"]}


def evaluate(asof, root, ticker=None):
    days = feed.dates(asof)
    require(asof >= feed.FIRST, "Слишком ранний запрос")
    sessions = feed.sessions(asof)
    pos = {d: i for i, d in enumerate(sessions)}
    periods = series.sessions()
    original = iter(series.monthly(periods))
    dates = []
    points = {}
    pairs = []
    windows = []
    trace = []
    state = {}
    prev = left = None
    for frame in feed.frames(asof, root, include=("funds", "early", "prices")):
        d = frame["day"]
        dates.append(d)
        prefix = sessions[: pos[d] + 1]
        fields = assess(frame, prefix)
        ids = identify(frame)
        masks = screen(fields, ids)
        members = {r["ticker"] for r in frame["base"]}
        require(
            fields.keys() == members
            and all(x["first_session"] == prefix[-253] for x in fields.values()),
            "Срез " + d,
        )
        info = dict(
            day=d,
            first=prefix[-253],
            members=len(members),
            **{k: len(v) for k, v in masks.items()},
        )
        episode = {"phases": [], "exits": {}}
        prior = recent = None
        if prev is not None:
            s = prev["day"]
            episode = advance(prev, frame, state)
            state = episode["state"]
            require(episode["exits"].keys() == left["members"] - members, "Выходы " + d)
            if (s, d) in periods:
                a, b, prior = next(original)
                require((s, d) == (a, b), "Порядок цен")
                recent = changes(prev, frame, prefix)
                pairs.append(early_pair(s, d, left, prior, recent))
        info.update(exits=len(episode["exits"]), phases=len(episode["phases"]))
        points[d] = info
        if feed.FIRST <= d <= feed.LAST:
            cal = window(d, dates, prefix)
            starts = [pair["start"] for pair in cal["pairs"]]
            require(
                starts == dates[-62:-2]
                and [p["end"] for p in cal["pairs"]] == dates[-61:-1],
                "Окно " + d,
            )
            for pair in cal["pairs"]:
                require(
                    pair["first_session"] == points[pair["start"]]["first"]
                    and pair["sessions"] == pos[pair["end"]] - pos[pair["start"]],
                    "Длина " + d,
                )
            require(cal["signal_first_session"] == info["first"], "Лаг сигнала " + d)
            view = [points[s0] for s0 in starts] + [info]
            windows.append(
                dict(
                    day=d,
                    first=starts[0],
                    lag_start=view[0]["first"],
                    last_end=dates[-2],
                    **{k: min(x[k] for x in view) for k in SCREENS},
                )
            )
        if ticker is not None:
            trace.append(
                {
                    "day": d,
                    "features": detail(frame, ticker, fields),
                    "keys": ids.get(ticker),
                    "phases": [x for x in episode["phases"] if x["ticker"] == ticker],
                    "exit": episode["exits"].get(ticker),
                    "previous_month_sources": None
                    if recent is None or ticker not in recent
                    else [
                        k
                        for k, v in {**prior[ticker], **recent[ticker]}.items()
                        if "value" in v and v["value"] is not None
                    ],
                }
            )
        left = dict(members=members, **masks)
        prev = frame
    require(dates == days and len(pairs) == 38, "Неполный срез")
    return points, pairs, windows, trace


def verify(points, pairs, windows):
    def read(role, file):
        return feed.tape.read(ROLES / role / "output" / (file + ".csv"))

    for d, fr, ids in zip(
        points.values(), read("astra", "months"), read("sol_1", "months"), strict=True
    ):
        require(
            d["day"] == fr["day"] == ids["day"]
            and d["candidate"] == int(ids["addressable"])
            and d["full"] == int(fr["all11"])
            and d["early_depth"] == int(fr["early253"])
            and d["fund_depth"] == int(fr["fund253"]),
            "Признаки и ключи",
        )
    for w, expected in zip(windows, read("sol_2", "windows"), strict=True):
        require(
            [w[k] for k in ("day", "first", "lag_start", "last_end")]
            == [
                expected[k]
                for k in ("asof", "first_start", "first_start_253", "last_end")
            ],
            "Календарь",
        )
    for r in read("sol_3", "months"):
        d = points[r["end"]]
        require(
            d["exits"] == int(r["exits"]) and d["phases"] == int(r["new_phases"]),
            "События",
        )
    for p, r in zip(pairs, read("sol_4", "months"), strict=True):
        require(
            p["start"] == r["start"]
            and p["added"] == int(r["unique_new"])
            and p["after"] == int(r["after_any"]),
            "Дневные изменения",
        )


def query(asof, ticker, root):
    points, _, windows, trace = evaluate(asof, root, ticker)
    return {
        "asof": asof,
        "ticker": ticker,
        "feature_versions": feature_versions(),
        "current": trace[-1],
        "history": trace[:-1],
        "minima": windows[-1] if asof <= feed.LAST else None,
        "coverage": points[asof],
        "historical_availability": "UNKNOWN",
        "trading": "STOP",
    }


def run(out, root):
    points, pairs, windows, _ = evaluate(feed.END, root)
    verify(points, pairs, windows)
    require(len(windows) == 300 and len(points) == 384, "Длина расчета")
    summary = {
        "first": windows[0],
        "groups": {},
        "early": {
            k: sum(r[k] for r in pairs)
            for k in (
                "members",
                "added",
                "after",
                "added_full_id",
                "after_full_id",
                "after_full_id_depth",
            )
        },
    }
    for field in SCREENS:
        passed = [r["day"] for r in windows if r[field] > 0]
        summary["groups"][field] = {
            "windows": len(passed),
            "first": next(iter(passed), None),
        }
    out.mkdir()
    for name, rows in [
        ("dates", list(points.values())),
        ("early", pairs),
        ("windows", windows),
    ]:
        with (out / (name + ".csv")).open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("root", type=Path)
    parser.add_argument("--ticker")
    args = parser.parse_args()
    if args.ticker:
        print(
            json.dumps(
                query(args.target, args.ticker, args.root),
                ensure_ascii=False,
                allow_nan=False,
                indent=2,
            )
        )
    else:
        run(Path(args.target), args.root)
