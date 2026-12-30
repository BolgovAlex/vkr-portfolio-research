"""R118. Статические проекции ранее опубликованных данных по США"""

import csv
import gzip
import json
import sys
from collections import Counter, defaultdict
from itertools import groupby, pairwise
from pathlib import Path

import pyarrow.parquet as pq

HQ = Path(__file__).resolve().parents[1]
OUT = HQ / "r117/results"
OLD = HQ / "r117/shared"
END = "2021-12-31"
MODELS = "HBM"


def require(cond, why):
    if not cond:
        raise ValueError(why)


def records(file):
    with (gzip.open if file.suffix == ".gz" else open)(
        file, "rt", encoding="utf-8", newline=""
    ) as f:
        for x in csv.DictReader(f, strict=True):
            require(
                None not in x and None not in x.values(),
                "повреждена строка " + file.name,
            )
            yield x


def put(folder, name, rows):
    require(rows, "нет строк " + name)
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def unique(rows, keys):
    data = {}
    for x in rows:
        k = tuple(x[f] for f in keys.split())
        require(k not in data, "повтор " + str(k))
        data[k] = x
    return data


def pick(row, fields):
    return {f: row[f] for f in fields.split()}


def counts(n, known, end):
    require(0 <= known <= end <= n, "вложение исходов")
    return n - known, n - end, end - known


def gap_class(r):
    require(
        int(r["p_lag"]) >= 1 and r["price"] in ("absent", "blank", "zero", "quote"),
        "неполный месяц",
    )
    if int(r["p_lag"]) > 1:
        return "prior_break"
    return "last_only" if r["last_ret"] == "numeric" else "last_no_ret"


def wide(dest):
    folder = HQ / "r114/shared"
    outcomes = unique(records(folder / "outcomes.csv"), "month group")
    labels = unique(records(folder / "labels.csv"), "month")
    hist = unique(records(folder / "history.csv"), "month venue")
    require(
        set(labels)
        == {(f"{y}-{m:02}",) for y in range(1972, 2022) for m in range(1, 13)},
        "календарь",
    )
    gaps = Counter()
    buckets = Counter()
    for r in records(folder / "gaps.csv"):
        if r["p60"] != "1":
            continue
        cause = gap_class(r)
        require(int(r["n"]) > 0, "вес группы")
        buckets[r["month"], r["price"], r["membership"], cause] += int(r["n"])
        gaps[r["month"], cause] += int(r["n"])
    records_out = []
    for (m,), x in sorted(labels.items()):
        r = outcomes[m, "all"]
        require(
            r["end"] == x["end"] <= END
            and r["signal"] == x["signal"]
            and r["sessions"] == x["sessions"],
            "дата",
        )
        total = int(r["n"])
        venues = [hist[m, v] for v in ("1", "2", "3")]
        require(
            all(v["signal"] == r["signal"] for v in venues)
            and sum(int(v["full"]) for v in venues) == total,
            "площадки",
        )
        if x["p_features"]:
            require(
                sum(int(v["p9"]) for v in venues) == int(x["p_features"]), "признаки"
            )
        base, missing, _ = counts(total, int(r["strict_month"]), int(r["positive"]))
        row = pick(x, "month signal end sessions p_features p_label p_left") | {
            "full": total,
            "full_incomplete": base,
            "full_no_positive": missing,
        }
        if x["p_features"]:
            p = int(x["p_features"]) - int(x["p_label"])
            require(
                0 <= p <= base and int(x["p_label"]) <= int(r["strict_month"]), "p9"
            )
        s = outcomes.get((m, "p60"))
        for col in (
            "p60",
            "p60_incomplete",
            "p60_no_positive",
            "p60_incomplete_positive",
            "last_only",
            "last_no_ret",
            "prior_break",
        ):
            row[col] = ""
        if s:
            n = int(s["n"])
            require(sum(int(v["p60"]) for v in venues) == n, "предыстория")
            a, b, c = counts(n, int(s["strict_month"]), int(s["positive"]))
            require(
                s["end"] == r["end"]
                and s["signal"] == x["signal"]
                and x["p_features"]
                and a <= p
                and n - a <= int(x["p_label"]),
                "p60",
            )
            row.update(
                p60=n, p60_incomplete=a, p60_no_positive=b, p60_incomplete_positive=c
            )
            for col in ("last_only", "last_no_ret", "prior_break"):
                row[col] = gaps[m, col]
            require(
                b == sum(row[f] for f in ("last_only", "last_no_ret", "prior_break")),
                "связь разрывов",
            )
        records_out.append(row)
    require(len(records_out) == 600, "календарь наблюдений")
    put(dest, "wide", records_out)
    put(
        dest,
        "reasons",
        [
            {"month": m, "price": p, "membership": v, "cause": c, "n": n}
            for (m, p, v, c), n in sorted(buckets.items())
        ],
    )
    return {
        f: sum(int(r[f]) for r in records_out if r["month"] >= "1997-01")
        for f in (
            "p60",
            "p60_incomplete",
            "p60_no_positive",
            "p60_incomplete_positive",
            "last_only",
            "last_no_ret",
            "prior_break",
        )
    }


def books(dest, ids):
    sessions = unique(records(HQ / "r79/shared/sessions.csv"), "year date model")
    observed = unique(records(OLD / "r70_daily.csv"), "year date model")
    totals = unique(
        (
            pick(
                r,
                "year date model position_count marked_positions_usd dividend_receivables_usd",
            )
            for r in records(HQ / "r70/archive/daily.csv")
        ),
        "year date model",
    )
    signals = unique(records(OLD / "r70_signals.csv"), "year signal model")
    signal_positions = unique(
        records(OLD / "r70_positions.csv"), "year signal model issue"
    )
    require(
        set(sessions) == set(observed) == set(totals)
        and len(sessions) == 2280
        and len(signals) == 108,
        "полнота календаря",
    )
    data = []
    for k, s in sorted(sessions.items()):
        year, d, b = k
        require(
            b in MODELS
            and d <= END
            and str(int(year) - 1) + "-12-31" <= d <= year + "-12-31",
            "год старта",
        )
        require(
            s["positions"]
            == observed[k]["position_count"]
            == totals[k]["position_count"],
            "число позиций",
        )
        require((k in signals) == (s["signal"] == "1"), "сигнал")
        data.append(totals[k] | pick(s, "signal has_fills"))
    holding = []
    counts = Counter()
    snapshots = {}
    for r in records(HQ / "r79/shared/holdings.csv"):
        year, d = r["year"], r["date"]
        i = ids[r["security_id"]]
        x = {"year": year, "date": d, "issue": i}
        for b in MODELS:
            k = year, d, b
            require(k in sessions, "вне книги")
            before, after = int(r["pre_" + b]), int(r["post_" + b])
            require(min(before, after) >= 0, "короткая позиция")
            x.update({"pre_" + b: before, "post_" + b: after})
            if after:
                counts[k] += 1
                if k in signals:
                    snapshots[(*k, i)] = after
        holding.append(x)
    require(
        all(counts[k] == int(s["positions"]) for k, s in sessions.items()),
        "неполный остаток",
    )
    require(
        snapshots == {k: int(r["position"]) for k, r in signal_positions.items()},
        "расхождение среза сигнала",
    )
    by_day = unique(holding, "year date issue")
    require(len(by_day) == 10660, "число строк условного регистра")
    put(dest, "positions", holding)
    put(dest, "books", data)
    return sessions, by_day


def quotes(dest, needed):
    prev = HQ / "r116"
    changed = unique(records(prev / "acceptance/output/material.csv"), "issue date")
    patches = unique(records(prev / "shared/overlay.csv"), "issue date")
    out = {}
    cols = [
        "issue",
        "date",
        "paths",
        "reason",
        "main",
        "cta_first",
        "segment_start",
        "first_unknown",
        "split",
        "after",
        "rate",
        "due",
    ]
    before = {}
    day = 0
    last = None
    for (i, d), batch in groupby(
        records(prev / "shared/paths.csv.gz"), lambda r: (r["issue"], r["date"])
    ):
        rs = list(batch)
        if d != last:
            day += 1
            last = d
        if i not in before or before[i][0] + 1 != day:
            segment, root, scale = d, "", "1"
        else:
            _, segment, root, scale = before[i]
        m = changed.get((i, d))
        if m:
            root, scale = m["first_unknown"], m["after"]
        before[i] = day, segment, root, scale
        if (i, d) not in needed:
            continue
        p = patches.get((i, d))
        row = [
            i,
            d,
            len(rs),
            p["reason"] if p else "PATH",
            p["main"] if p else rs[0]["old"],
            p["cta_first"] if p else rs[0]["old"],
            segment,
            root,
            m["split"] if m else "1",
            scale,
            m["rate"] if m else "",
            m["due"] if m else "",
        ]
        out[i, d] = dict(zip(cols, row, strict=True))
    for i, d in needed - set(out):
        out[i, d] = dict.fromkeys(cols, "") | {
            "issue": i,
            "date": d,
            "paths": 0,
            "reason": "OUTSIDE",
        }
    put(dest, "marks", [out[k] for k in sorted(out, key=lambda k: (k[1], int(k[0])))])
    return Counter(x["reason"] for x in out.values())


def active_panel(dest, ids, sessions):
    calendar = defaultdict(set)
    for yr, d, b in sessions:
        calendar[yr].add(d)
    next_session = {}
    for yr, dates in calendar.items():
        order = sorted(dates)
        next_session.update({(yr, d): t for d, t in pairwise(order)})
    active = {}
    for r in records(HQ / "r79/shared/active.csv"):
        k = r["year"], r["signal"], ids[r["security_id"]]
        require(
            k not in active and (k[0], k[1]) in next_session,
            "повтор состава или календарь",
        )
        active[k] = pick(r, "ordinal replaced")
    require(
        len(active) == 576
        and all(
            {int(v["ordinal"]) for (j, m, _), v in active.items() if (j, m) == (y, s)}
            == set(range(1, 17))
            for y, s, _ in active
        ),
        "размер состава",
    )
    orders = unique(records(OLD / "r70_orders.csv"), "year date model issue")
    requested = {(y, s, i) for y, s, _, i in orders} | set(active)
    folder = HQ / "r80/panel"
    signals = {}
    for r in records(folder / "marks.csv"):
        k = r["year"], r["signal"], ids.get(r["security_id"])
        if k not in active:
            continue
        require(
            k not in signals and active[k]["ordinal"] == r["ordinal"],
            "не тот активный выпуск",
        )
        signals[k] = r
    closes = {}
    for year in calendar:
        for r in records(folder / ("closes_" + year + ".csv")):
            k = year, r["signal"], ids.get(r["security_id"])
            if k not in requested or next_session[k[:2]] != r["date"]:
                continue
            require(r["year"] == year and k not in closes, "повтор дневной строки")
            closes[k] = r
    result = []
    needs = set()
    for k in sorted(requested):
        y, s, i = k
        x = {
            "year": y,
            "signal": s,
            "execution": next_session[y, s],
            "issue": i,
            "active": int(k in active),
            "ordinal": active.get(k, {}).get("ordinal", ""),
            "replaced": active.get(k, {}).get("replaced", ""),
        }
        for prefix, source in (("signal", signals), ("close", closes)):
            for f in ("rows", "status", "reason", "cents"):
                x[prefix + "_" + f] = source.get(k, {}).get(f, "")
        result.append(x)
        needs.add((i, next_session[y, s]))
    put(dest, "active", result)
    absent = [
        pick(r, "year model signal execution issue sent limit")
        for r in records(OUT / "sol_1/output/limits.csv")
        if r["version"] == "R70" and r["fill_status"] == "NO_FILL_ROW"
    ]
    keys = {(r["issue"], r["date"]) for r in records(OUT / "sol_1/output/needs.csv")}
    require(
        len(absent) == 25
        and len(keys) == 13
        and {(r["issue"], r["execution"]) for r in absent} == keys,
        "подачи без строки исполнения",
    )
    put(dest, "absent", absent)
    return needs


def monetary(dest, ids):
    raw = json.loads((HQ / "r61/terms.json").read_text())
    evidence = []
    for x in raw:
        require(
            x["status"] == "CANDIDATE_ONLY"
            and x["admission"] == "NOT_GRANTED"
            and x["currency"] == "USD"
            and x["class"] == "COMMON",
            "неверный статус денежного события",
        )
        evidence.append(
            {"issue": ids[x["security_id"]]}
            | pick(
                x,
                "symbol ex gross_per_historical_share provider_raw_usd scheduled_pay_date status admission ex_scope terms_status identity_status scheduled_pay_qualifier",
            )
        )
    require(
        len(evidence) == 3
        and {(r["issue"], r["ex"]) for r in evidence}
        == {("249", "2020-06-12"), ("3", "2020-10-08"), ("249", "2020-12-14")},
        "связь трех свидетельств",
    )
    put(dest, "terms", evidence)


def run(dest):
    dest.mkdir(parents=True, exist_ok=True)
    daily = pq.read_table(
        HQ.parent / "data_foundation/s04/development_daily_paths.parquet",
        columns=["security_id"],
        use_threads=False,
    )
    ids = {v: str(i) for i, v in enumerate(sorted(set(daily.column(0).to_pylist())), 1)}
    require(len(ids) == 423, "состав S04")
    stats = {"wide_1997_2021": wide(dest)}
    sessions, by_day = books(dest, ids)
    needed = active_panel(dest, ids, sessions)
    needed.update((i, d) for _, d, i in by_day)
    uncertain = unique(records(OUT / "sol_4/output/r70_unknown.csv"), "issue need_date")
    require(len(uncertain) == 273, "неизвестный состав")
    needed.update(uncertain)
    monetary(dest, ids)
    stats["marks_by_reason"] = quotes(dest, needed)
    stats["tables"] = {
        f.name: sum(1 for _ in records(f)) for f in sorted(dest.glob("*.csv"))
    }
    (dest / "scope.json").write_text(
        json.dumps(stats, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
