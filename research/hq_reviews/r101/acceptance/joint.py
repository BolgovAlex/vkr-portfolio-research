"""Независимая сверка условий для 300-600 решений, без расчета портфельной доходности"""

import csv
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
YEARS = (25, 35, 40, 50)
DEPTH = (12, 24, 36, 60)
MODES = ("price_ready", "market_ready", "full_ready")
OBS = {"observed_archive_proxy", "observed_saved_snapshot_proxy"}


def verify(valid, where):
    if not valid:
        raise ValueError(f"STOP {where}")


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        yield from csv.DictReader(file)


def data(name):
    return read(HERE / "shared" / (name + ".csv"))


def num(m):
    return 12 * int(m[:4]) + int(m[5:7]) - 1


def fmt(i):
    return f"{i // 12:04}-{i % 12 + 1:02}"


def month(row):
    return num(row["signal_date"])


def save(p, rows):
    with p.open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def historical():
    times = {
        month(r): datetime.fromisoformat(r["signal_at_utc"]) for r in read(HERE / "reference/cohorts.csv")
    }
    feature = defaultdict(dict)
    for r in data("signals"):
        i = month(r)
        k = r["security_id"]
        verify(k not in feature[i], (i, k))
        price = r["price7"] == "1"
        bars = r["price2"] == r["bars2"] == "1"
        feature[i][k] = (price, bars, bars and r["cfo"] == "1")
    past = defaultdict(dict)
    for r in data("feedback"):
        if r["status"] in OBS:
            stamp = datetime.fromisoformat(r["available_at_utc"])
            verify(stamp.date().isoformat() >= r["label_end_date"], r["signal_date"])
            past[month(r)][r["security_id"]] = stamp
    return times, feature, past


def datecheck(i, times, feature, past):
    current = feature.get(i, {})
    # При отсутствии слоя нет наблюдения для расчета ширины
    if not current:
        return {
            key: None
            for key in (*MODES, *(f"joint{k}" for k in DEPTH), "price_pool", "market_pool", "full_pool")
        }, set()
    cols = range(len(MODES))
    pools = [{k for k, x in current.items() if x[col]} for col in cols]
    ok = [len(s) >= 16 for s in pools]
    missing = False
    common = pools[0].copy()
    result = {}
    for length in range(1, 61):
        j = i - length - 1
        dated = [k for k, t in past.get(j, {}).items() if t < times[i]]
        available = [{k for k in dated if feature[j][k][col]} for col in cols]
        for col in cols:
            if j not in feature:
                missing = True
            else:
                ok[col] &= len(available[col]) >= 16
        common &= available[0]
        if length in DEPTH:
            result[f"joint{length}"] = len(common)
    result.update(zip(MODES, [None if e and missing else int(e) for e in ok]))
    # Только известные признаки на сигнале и доступные прошлые ценовые метки
    for name, pool in zip(("price_pool", "market_pool", "full_pool"), pools):
        result[name] = len(common & pool)
    return result, common & pools[-1]


def validate_sources(cohorts, signals, labels, holders, events):
    dates = set()
    for r in cohorts:
        day = r["signal_date"]
        verify(day not in dates and r["signal_at_utc"][:10] == day, ("cohort", day))
        dates.add(day)
    verify(len({d[:7] for d in dates}) == len(dates), "календарь сигналов")

    def keys(name, rows, expected_dates):
        found = set()
        for r in rows:
            k = (r["signal_date"], r["security_id"])
            verify(k[0] in expected_dates and k[1] and k not in found, (name, k))
            found.add(k)
        return found

    base = keys("signals", signals, dates)
    verify({d for d, s in base} == dates, "даты признаков")
    verify(keys("feedback", labels, dates) == base, "ключи обучения")
    paths = keys("paths", holders, dates)
    verify(paths <= base, "путь вне панели")
    seen = set()
    for r in events:
        k = (r["signal_date"], r["security_id"])
        e = (*k, r["date"], r["event_type"])
        verify(k in paths and e not in seen, ("events", e))
        seen.add(e)


def summarize():
    validate_sources(
        read(HERE / "reference/cohorts.csv"),
        data("signals"),
        data("feedback"),
        data("paths"),
        data("events"),
    )
    times, feature, past = historical()
    post = defaultdict(set)
    paths = Counter()
    complete = Counter()
    quotes = Counter()
    events = Counter()
    bad = defaultdict(set)
    unique = defaultdict(set)
    for r in data("paths"):
        i = month(r)
        paths[i] += 1
        quotes[i] += int(r["quote_status"] == "conditional_nominal_vendor_close")
        eligible = r["path_status"] == "complete_conditional_holder_path" and r["label_quarantine"] == "0"
        if eligible:
            post[i].add(r["security_id"])
        complete[i] += int(eligible)
    for r in data("events"):
        i = month(r)
        events[i] += 1
        if r["basis_failure"] == "1" or r["cash_failure"] == "1":
            bad[i].add(r["security_id"])
        unique[i].add((r["security_id"], r["date"], r["event_type"]))
    early = {num(r["date"]): r for r in data("early")}
    calendar = list(data("timeline"))
    stop = num("2021-12")
    all_months = []
    windows = []
    for i in range(stop - 600, stop):
        t = calendar[i - stop + 600]
        verify((t["month"], t["return_month"]) == (fmt(i), fmt(i + 1)), i)
        n = len(feature[i]) if i in feature else None
        row = dict(
            month=fmt(i),
            return_month=fmt(i + 1),
            early_close253=early.get(i, {}).get("close253"),
            signal_rows=n,
        )
        available, keys = datecheck(i, times, feature, past)
        row.update(available)
        # Сопоставление после выбора, результаты проверки не влияют на пул
        row["overlap_after_signal"] = len(keys & post[i]) if i in paths else None
        row["checked_paths"] = len(post[i] - bad[i]) if i in paths else None
        row["overlap_after_event_check"] = len((post[i] - bad[i]) & keys) if i in paths else None
        row.update(path_rows=paths.get(i), complete_paths=complete.get(i), conditional_quotes=quotes.get(i))
        all_months.append(row)
    for years in YEARS:
        length = years * 12
        block = all_months[-length:]
        ids = range(stop - length, stop)
        verify(
            [r["month"] for r in block] == [r["month"] for r in calendar if r["y" + str(years)] == "1"],
            years,
        )
        signals = sum(i in feature for i in ids)
        before = sum(i in early for i in ids)
        row = dict(
            years=years,
            required=length,
            first_month=block[0]["month"],
            last_month=block[-1]["month"],
            market_status="UNKNOWN",
        )
        for key in MODES:
            row[key] = sum(x[key] or 0 for x in block)
        for k in DEPTH:
            label = f"joint{k}"
            row[label] = sum((x[label] or 0) >= 16 for x in block)
        row.update(
            signals=signals,
            paths16=sum(complete[i] >= 16 for i in ids),
            paths200=sum(complete[i] >= 200 for i in ids),
            synthetic_months=length,
            synthetic_end_micro=100000000000 + 39400000 * years,
            path_rows=sum(paths[i] for i in ids),
            event_rows=sum(events[i] for i in ids),
            event_keys=len(set().union(*(unique[i] for i in ids))),
            complete_paths=sum(complete[i] for i in ids),
            signal_months=signals,
            early_months=before,
            missing_months=length - signals - before,
            signal_rows=sum(x["signal_rows"] or 0 for x in block),
            conditional_quotes=sum(quotes[i] for i in ids),
        )
        windows.append(row)
    return all_months, windows


def compare(windows):
    cols = {
        "astra": "price_ready market_ready full_ready",
        "sol_1": "joint12 joint24 joint36 joint60",
        "sol_2": "signals paths16 paths200 synthetic_months synthetic_end_micro",
        "sol_3": "path_rows event_rows event_keys complete_paths",
        "sol_4": "signal_months early_months missing_months signal_rows conditional_quotes",
    }
    for role, extra in cols.items():
        rows = list(read(HERE / "results" / role / "output/windows.csv"))
        verify(len(rows) == 4, role)
        for row, expected in zip(rows, windows):
            for k in ("years required first_month last_month market_status " + extra).split():
                verify(row[k] == str(expected[k]), (role, row["years"], k, row[k], expected[k]))


def spans(months):
    for field, cut in [
        ("signal_rows", 16),
        ("signal_rows", 200),
        *((key, 1) for key in MODES),
        ("joint60", 16),
        ("market_pool", 16),
        ("full_pool", 16),
        ("complete_paths", 16),
        ("complete_paths", 200),
        ("overlap_after_signal", 16),
        ("overlap_after_event_check", 16),
    ]:
        seq = [
            (r["month"], r["return_month"])
            for r in months[-300:]
            if r[field] is not None and r[field] >= cut
        ]
        years = Counter(x[1][:4] for x in seq)
        runs = []
        for t, ret in seq:
            if not runs or runs[-1][-1][1] != t:
                runs.append([])
            runs[-1].append((t, ret))
        longest = max(runs, key=len)
        yield dict(
            test=field,
            minimum=cut,
            qualified=len(seq),
            longest=len(longest),
            first_signal=longest[0][0],
            last_signal=longest[-1][0],
            full_years=sum(v == 12 for v in years.values()),
            first_full=next((y for y, v in sorted(years.items()) if v == 12), ""),
            last_full=next((y for y, v in sorted(years.items(), reverse=True) if v == 12), ""),
        )


def validate_roles(months):
    outputs = {k: HERE / "results" / k / "output" for k in ("astra", "sol_1", "sol_2", "sol_3", "sol_4")}
    for role, base in outputs.items():
        by_time = list(read(base / "months.csv"))
        verify(len(by_time) == len(months), role)
        for index, (line, x) in enumerate(zip(by_time, months)):
            stamp = x["month"]
            verify(line["month"] == stamp and line["return_month"] == x["return_month"], role)
            if role == "astra":
                for prefix, name in zip(("price7", "market4", "full5"), MODES):
                    status = line[prefix + "_status"]
                    verify(
                        status == ("UNKNOWN" if x[name] is None else "PASS" if x[name] else "FAIL"),
                        (role, prefix, stamp),
                    )
            if role == "sol_1":
                for size in DEPTH:
                    k = f"joint{size}"
                    verify(line[k] == ("" if x[k] is None else str(x[k])), (role, stamp, k))
            if role == "sol_2":
                expected = x["complete_paths"]
                verify(line["s04_complete"] == ("" if expected is None else str(expected)), (role, stamp))
            if role == "sol_3":
                verify(int(line["complete_paths"]) == (x["complete_paths"] or 0), (role, stamp))
                verify(
                    int(line["complete_no_known_cause"]) == (x["checked_paths"] or 0),
                    (role, stamp, "event"),
                )
            if role == "sol_4":
                verify(
                    line["market_denominator_status"] == "UNKNOWN"
                    and int(line["conditional_quotes"] or 0) == (x["conditional_quotes"] or 0),
                    (role, stamp),
                )
    led = list(read(outputs["sol_2"] / "ledger.csv"))
    verify(len(led) == sum(YEARS) * 12, "ledger")
    seen = set()
    for r in led:
        n = int(r["years"])
        year, t = map(int, r["month"].split("-"))
        k = year - (2022 - n)
        verify(
            n in YEARS
            and 0 <= k < n
            and 1 <= t <= 12
            and (n, year, t) not in seen
            and r["symbol"] == "TEST",
            (n, year, t),
        )
        seen.add((n, year, t))
        nav = 100000000000 + 39400000 * k + (-300000 if t < 7 else 24580000 if t < 12 else 39400000)
        held = 100 if t < 7 else 60 if t < 12 else 0
        pending = {7: 399880000, 12: 599820000}.get(t, 0)
        rights = {7: 25000000, 12: 15000000}.get(t, 0)
        fields = dict(
            nav_micro=nav,
            quantity=held,
            rights_micro=rights,
            sales_micro=pending,
            stocks_micro=10000000 * held,
            cash_micro=nav - pending - rights - 10000000 * held,
            sale_paid_micro=599820000 if t == 1 and k else 399880000 if t == 8 else 0,
            rights_paid_micro=15000000 if t == 1 and k else 25000000 if t == 8 else 0,
        )
        for field, v in fields.items():
            verify(int(r[field]) == v, (n, r["month"], field))
    for e in read(outputs["sol_4"] / "early_bounds.csv"):
        n, c, b = map(int, (e["archive_members"], e["closes"], e["bars"]))
        verify(
            int(e["intersection_lo"]) == max(0, c + b - n) and int(e["intersection_hi"]) == min(c, b),
            (e["month"], e["sessions"]),
        )


def main(dest):
    months, windows = summarize()
    compare(windows)
    validate_roles(months)
    dest.mkdir()
    save(dest / "months.csv", months)
    save(dest / "windows.csv", windows)
    save(dest / "spans.csv", list(spans(months)))
    print("R101 OK 600 месяцев, 5 модулей, 4 окна")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
