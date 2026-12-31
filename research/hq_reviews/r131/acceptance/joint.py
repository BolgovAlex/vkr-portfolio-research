"""Собственные счета H, B, M и E. Оценка каждого месяца открывается после целей"""

import csv
import gzip
import json
import sys
from collections import Counter
from math import fsum, isclose, log
from pathlib import Path
from statistics import mean

import numpy as np
from threadpoolctl import threadpool_limits

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r129.results.sol_3.api import SessionCalendar
from r130.results.sol_2.study import calendar, holding_input
from r131 import feed
from r131.results.astra.api import forecast
from r131.results.sol_1.api import solve
from r131.results.sol_2.api import align, advance
from r131.results.sol_3.api import claims
from r131.results.sol_4.api import size
from r131.results.sol_4.hold import assess_holding

START = 100000.0
BOOKS = ("H", "B", "M", "E")
LATE = "2010-07-30"


def check(ok, *why):
    if not ok:
        raise ValueError(why)


def match(a, b):
    return isclose(a, b, abs_tol=1e-11, rel_tol=1e-11)


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def source(role, table):
    with (HERE.parent / "results" / role / "output" / (table + ".csv")).open(
        encoding="utf-8"
    ) as f:
        return list(csv.DictReader(f))


def turnover(x, c, e):
    return fsum((e, *(abs(v - w) for v, w in zip(x, c, strict=True))))


def decision(job, matrix, book, state):
    c, e = align(job, state["positions"])
    check(
        match(fsum(c) + e, fsum(state["positions"].values())), job["day"], book, "links"
    )
    optimum = None
    if not job["ready"] or book == "E":
        x = feed.equal(len(c), c, e)
    else:
        criterion = "MV" if book == "M" else "LOG"
        optimum = solve(matrix, c, e, criterion)
        x = optimum["x"]
    t = turnover(x, c, e)
    fee = feed.FEE * t
    check(
        fsum(x) <= 0.8 * (1 - fee) + 1e-10
        and all(0 <= v <= 0.1 * (1 - fee) + 1e-10 for v in x),
        book,
        "limits",
    )
    gap = 0.0
    if optimum is not None:
        gap = optimum["gap"]
        check(
            match(optimum["turnover"], t)
            and match(optimum["fee"], fee)
            and 0 <= gap <= 1e-7,
            book,
            "cost or gap",
        )

        def objective(point, cost):
            g = 1 - cost + matrix @ point
            check(g.min() > 0, book, "log")
            return (
                float(np.mean(g - 1) - 1.5 * np.var(g))
                if criterion == "MV"
                else float(np.mean(np.log(g)))
            )

        equal = feed.equal(len(c), c, e)
        control = objective(equal, feed.FEE * turnover(equal, c, e))
        check(
            match(objective(x, fee), optimum["objective"])
            and control <= optimum["objective"] + gap + 1e-10,
            job["day"],
            book,
            "control",
        )
    return dict(
        x=x,
        nav=state["nav"],
        turnover=t,
        fee=fee,
        exit=e,
        gap=gap,
        prior=state["status"],
    )


def close_month(job, order, state, r):
    x = order["x"]
    nav = order["nav"]
    result = advance(job, nav, state["positions"], x, r)
    absent = [v for v, y in zip(x, r, strict=True) if y is None and v > 0]
    cash = nav * (1 - order["fee"] - fsum(x))
    end = fsum(
        [cash]
        + [nav * v * (1 + (0 if y is None else y)) for v, y in zip(x, r, strict=True)]
    )
    check(
        match(end, result["nav"])
        and match(cash, result["cash"])
        and match(result["turnover"], order["turnover"])
        and match(result["fee"], order["fee"])
        and match(result["missing_weight"], fsum(absent)),
        job["day"],
        "balance",
    )
    check(
        set(result["positions"]) == set(job["keys"])
        and match(fsum(result["positions"].values()) + cash / end, 1),
        job["end"],
        "portfolio",
    )
    status = "FLAT" if absent else state["status"]
    row = dict(
        day=job["day"],
        end=job["end"],
        ready=job["ready"],
        status=status,
        prior=state["status"],
        missing=len(absent),
        nav=result["nav"],
        turnover=order["turnover"],
        out=order["exit"],
        fee_usd=nav * order["fee"],
        gap=order["gap"],
        change=result["nav"] - nav,
        fraction=fsum(absent),
        allocation=fsum(x),
    )
    return dict(nav=result["nav"], positions=result["positions"], status=status), row


DOMAIN_ERRORS = (
    ValueError,
    ArithmeticError,
    KeyError,
    TypeError,
    IndexError,
    StopIteration,
)


def stop(day, stage, error):
    return {
        "signal": day,
        "stage": stage,
        "reason": getattr(error, "reason", type(error).__name__),
    }


def close_books(job, targets, states, tracks, failures, r):
    for book, order in targets.items():
        try:
            state, row = close_month(job, order, states[book], r)
        except DOMAIN_ERRORS as err:
            failures[book] = stop(job["day"], "close", err)
            continue
        states[book] = state
        tracks[book].append(row)


def balances(root):
    states = {b: dict(nav=START, positions={}, status="STRICT") for b in BOOKS}
    tracks = {b: [] for b in BOOKS}
    failures = {}
    cache = []
    outcomes = iter(feed.outcomes(root))
    stats = Counter()
    for (job, blocks), d, a, m in zip(
        feed.school(root),
        feed.DAYS,
        source("astra", "signals"),
        source("sol_1", "months"),
        strict=True,
    ):
        check(
            d == job["day"] == a["day"] == m["day"]
            and int(a["good"]) == job["good"]
            and (m["ready"] == "YES") == job["ready"],
            d,
            "grid",
        )
        targets = {}
        h = b = None
        nodes = None
        if job["ready"]:
            try:
                h = feed.scenarios(job, feed.historical(job))
            except DOMAIN_ERRORS as err:
                for k in ("H", "M"):
                    failures.setdefault(k, stop(d, "history", err))
            stats["eligible"] += 1
            if "B" not in failures:
                stats["forecasts"] += 1
                try:
                    nodes = forecast(job, blocks)
                    b = feed.scenarios(job, nodes)
                except DOMAIN_ERRORS as err:
                    failures["B"] = {
                        "signal": d,
                        "stage": "forecast",
                        "reason": type(err).__name__,
                    }
                    nodes = None
        for book in BOOKS:
            if book in failures:
                continue
            if book != "E" and job["ready"]:
                stats["solve_" + book] += 1
            try:
                targets[book] = decision(
                    job, b if book == "B" else h, book, states[book]
                )
            except DOMAIN_ERRORS as err:
                failures[book] = {
                    "signal": d,
                    "stage": "decision",
                    "reason": getattr(err, "reason", type(err).__name__),
                }
                print("STOP", d, book, err, file=sys.stderr, flush=True)
        cache.append(
            dict(
                day=d,
                orders=targets,
                nodes=nodes.tolist() if nodes is not None else None,
            )
        )
        try:
            raw = next(outcomes)
            r = feed.actual(job, raw)
            check(
                sum(v is None for v in r) == int(a["missing"])
                and len(r) == int(a["predicted"]),
                d,
                "outcome",
            )
            stats["missing"] += sum(v is None for v in r)
        except DOMAIN_ERRORS as err:
            for book in targets:
                failures[book] = stop(d, "outcome", err)
            break
        close_books(job, targets, states, tracks, failures, r)
    if len(cache) == len(feed.DAYS) and not any(
        t["stage"] == "outcome" for t in failures.values()
    ):
        check(
            next(outcomes, None) is None
            and stats["eligible"] == 235
            and stats["missing"] == 5,
            "length",
        )
    return tracks, cache, failures, stats


def metrics(rows):
    if not rows:
        return {"months": 0}
    peak = START
    worst = 0.0
    for row in rows:
        peak = max(peak, row["nav"])
        worst = max(worst, 1 - row["nav"] / peak)
    end = rows[-1]["nav"]
    n = len(rows)
    return dict(
        months=n,
        last=rows[-1]["end"],
        years=n // 12,
        nav=end,
        cagr=(end / START) ** (12 / n) - 1,
        drawdown=worst,
        turnover=fsum(r["turnover"] for r in rows),
        outside=fsum(r["out"] for r in rows),
        fees=fsum(r["fee_usd"] for r in rows),
        cash_rule=sum(not r["ready"] for r in rows),
        cash_effect=fsum(r["change"] for r in rows if not r["ready"]),
        equity=mean(r["allocation"] for r in rows),
        gap=max(r["gap"] for r in rows),
        substitutions=sum(r["missing"] for r in rows),
    )


def compare(tracks, n):
    if n == 0:
        return dict(months=0)
    books = {k: metrics(t[:n]) for k, t in tracks.items()}
    h = books["H"]["nav"]
    pairs = {
        k: dict(log_bp=10000 * log(v["nav"] / h), usd=v["nav"] - h)
        for k, v in books.items()
        if k != "H"
    }
    return dict(months=n, books=books, against_h=pairs)


def report(tracks, failures, stats):
    length = {
        k: next((i for i, r in enumerate(t) if r["status"] == "FLAT"), len(t))
        for k, t in tracks.items()
    }
    prefix = min(length.values())
    horizon = min(map(len, tracks.values()))
    by_book = {}
    for k, t in tracks.items():
        first = next((r for r in t if r["missing"]), None)
        by_book[k] = dict(
            strict=metrics(t[: length[k]]),
            continuation=metrics(t),
            first_missing=first["end"] if first else None,
            first_share=first["fraction"] if first and first["missing"] >= 8 else None,
        )
    if "E" not in failures:
        base = json.loads(
            (HERE.parent / "results/sol_2/output/summary.json").read_text()
        )
        for test, key in (("strict", "strict"), ("continuation", "flat")):
            own = by_book["E"][test]
            expected = base[key]
            check(
                match(own["nav"], expected["nav_usd"])
                and own["months"] == expected["months"]
                and match(own["drawdown"], expected["max_drawdown"]["depth"]),
                test,
                "E",
            )
    return dict(
        controls=dict(stats),
        stop=failures,
        policies=by_book,
        strict=compare(tracks, prefix),
        flat=compare(tracks, horizon),
        wide_market_years=0,
        execution="UNKNOWN",
    )


def practical(job, signal, frame, following, cal, edge, order):
    value = size(job, signal, order["x"], order["nav"], frame)
    q = value["quantities"]
    check(
        sum(value[k] for k in ("cash", "rounding", "whole", "unpriced")) == 1
        and value["reserve"] == value["cash"] + value["rounding"] - value["buy_fee"],
        job["day"],
        "lots",
    )
    rights = claims(job, signal, q, frame, following, cal)
    active = {k: v for k, v in q.items() if v is not None and v > 0}
    unknown = sum(v is None for v in q.values())
    check((rights["positive"], rights["missing"]) == (len(active), unknown), "quantity")
    evidence, reason = edge
    counts = Counter()
    for k, qty in active.items():
        if evidence is None:
            counts["UNKNOWN"] += 1
            continue
        days, older, newer, actions = evidence
        sid = signal["members"][k]["cusip"]
        unit = assess_holding(
            job["day"],
            job["end"],
            sid,
            qty,
            days,
            older.get(sid, []),
            newer.get(sid, []),
            actions,
            reason,
        )
        counts[unit.transfer] += 1
    n = sum(v > 0 for v in order["x"])
    return dict(
        day=job["day"],
        end=job["end"],
        prior=order["prior"],
        targets=n,
        priced_all=n > 0 and unknown == 0,
        all_whole=n > 0 and len(active) == n,
        zero=n - len(active) - unknown,
        **rights,
        transferred=counts["ADJUSTED"] + counts["UNCHANGED"],
        censored=counts["CENSORED"],
        transfer_unknown=counts["UNKNOWN"],
    ), value


def positions(root, cache, errors):
    cal = SessionCalendar(feed.sessions(feed.END))
    idx = calendar(feed.END)
    frames = iter(feed.accounts(root, first=feed.CALENDAR[feed.DAYS.index(LATE) + 1]))
    following = None
    summary = {k: Counter() for k in BOOKS}
    rows = []
    files = [source("sol_3", "calendar"), source("sol_4", "size_dates")]
    decisions = {entry["day"]: entry["orders"] for entry in cache}
    for job, signal, rights_e, lots_e in zip(
        feed.jobs(root, first=LATE),
        feed.signals(root, first=LATE),
        *files,
        strict=True,
    ):
        d, e = job["day"], job["end"]
        frame = following if following is not None else next(frames)
        following = next(frames, None)
        orders = decisions.get(d, {})
        if not orders:
            continue
        try:
            check(d == signal["day"] == frame["start"] and e == frame["day"], "nominal")
            edge = holding_input(d, e, frame, following, idx)
        except DOMAIN_ERRORS as err:
            errors.append(dict(book="ALL", **stop(d, "edge", err)))
            continue
        for k, order in orders.items():
            try:
                row, parts = practical(job, signal, frame, following, cal, edge, order)
                if following is None:
                    row["shared"] = "UNKNOWN"
                check(
                    row["positive"] + row["missing"] + row["zero"] == row["targets"]
                    and row["transferred"] + row["censored"] + row["transfer_unknown"]
                    == row["positive"],
                    d,
                    k,
                    "transfer",
                )
                if k == "E":
                    # У E в автономных таблицах другой капитал, сравниваются только допуск и цены
                    check(
                        lots_e["day"] == rights_e["signal"] == d
                        and lots_e["end"] == rights_e["end"] == e
                        and int(lots_e["unpriced"])
                        == row["missing"]
                        == int(rights_e["missing"])
                        and int(lots_e["targets"]) == row["targets"],
                        d,
                        "E coverage",
                    )
                    if (
                        int(lots_e["positive"])
                        == row["positive"]
                        == row["targets"] - row["missing"]
                    ):
                        check(
                            all(
                                str(row[field]) == rights_e[field]
                                for field in (
                                    "elapsed",
                                    "pending",
                                    "unknown",
                                    "shared",
                                    "unresolved",
                                    "pending_1",
                                    "pending_5",
                                    "unknown_1",
                                    "unknown_5",
                                )
                            ),
                            d,
                            "E claims",
                        )
            except DOMAIN_ERRORS as err:
                errors.append(dict(book=k, **stop(d, "nominal", err)))
                continue
            rows.append(dict(book=k, **row))
            out = summary[k]
            out["starts"] += 1
            out["shared_observed_edges"] += following is not None
            out["conditional_starts"] += row["prior"] == "FLAT"
            for field, v in row.items():
                if field not in ("day", "end", "prior") and v != "UNKNOWN":
                    out[field] += v
            for field in (
                "unpriced",
                "whole",
                "rounding",
                "cash",
                "buy_fee",
                "reserve",
            ):
                out[field] += float(parts[field])
            out["negative_reserve"] += parts["reserve"] < 0
    check(following is None, "right edge")
    for out in summary.values():
        for key in ("unpriced", "whole", "rounding", "cash", "buy_fee", "reserve"):
            if out["starts"]:
                out[key] /= out["starts"]
    return rows, summary


def views(tracks, dest):
    dates = []
    years = []
    for book, track in tracks.items():
        for r in track:
            dates.append(
                dict(
                    book=book,
                    **{
                        k: r[k]
                        for k in ("day", "end", "ready", "prior", "status", "missing")
                    },
                )
            )
        for year in sorted({r["end"][:4] for r in track}):
            group = [r for r in track if r["end"][:4] == year]
            if len(group) != 12:
                continue
            last = group[-1]
            first = group[0]["nav"] - group[0]["change"]
            years.append(
                dict(
                    book=book,
                    year=year,
                    status=last["status"],
                    cash_rule=sum(not r["ready"] for r in group),
                    missing=sum(r["missing"] for r in group),
                    nav_usd=round(last["nav"], 6),
                    annual_return=round(last["nav"] / first - 1, 10),
                    fees_usd=round(fsum(r["fee_usd"] for r in group), 6),
                )
            )
    if dates:
        write_csv(dest / "calendar.csv", dates)
    if years:
        write_csv(dest / "years.csv", years)


def run(dest, root, private=None):
    dest.mkdir()
    with threadpool_limits(limits=1):
        tracks, cache, failures, stats = balances(root)
    result = report(tracks, failures, stats)
    sparse_errors = []
    try:
        rows, summary = positions(root, cache, sparse_errors)
    except DOMAIN_ERRORS as err:
        sparse_errors.append(dict(book="ALL", **stop(LATE, "nominal_stream", err)))
        rows, summary = [], None
    if sparse_errors:
        result["nominal_stops"] = sparse_errors
    if rows:
        write_csv(dest / "positions.csv", rows)
    result["nominal"] = summary
    views(tracks, dest)
    (dest / "summary.json").write_text(
        json.dumps(
            result, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2
        )
        + "\n"
    )
    if private is not None:
        payload = "".join(
            json.dumps(r, separators=(",", ":"), allow_nan=False) + "\n" for r in cache
        )
        with private.open("xb") as f:
            f.write(gzip.compress(payload.encode(), mtime=0))


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
