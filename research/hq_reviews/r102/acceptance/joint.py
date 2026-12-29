"""R102. Совместная проверка архивных ключей и отдельного учебного счета."""

import csv
import gzip
import sys
from collections import Counter
from itertools import groupby
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
ROLES = [
    BASE / "results" / name / "output"
    for name in ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
]
A, S1, S2, S3, S4 = ROLES
REF = BASE / "reference"


def need(ok, key):
    if not ok:
        raise ValueError(f"STOP {key}")


def read(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            need(None not in r and None not in r.values(), path.name)
            yield r


def write(path, items):
    with path.open("x", encoding="utf-8", newline="") as dest:
        out = csv.DictWriter(dest, fieldnames=list(items[0]), lineterminator="\n")
        out.writeheader()
        out.writerows(items)


def index(rows, *keys):
    out = {}
    for r in rows:
        k = tuple(r[t] for t in keys)
        need(k not in out, k)
        out[k] = r
    return out


def grouped(file):
    for date, part in groupby(read(file), lambda r: r["signal"]):
        yield date, index(part, "series")


def take(groups, expected_date, expected_keys=None):
    date, part = next(groups, (None, {}))
    need(
        date == expected_date
        and (expected_keys is None or part.keys() == expected_keys),
        ("keys", expected_date, date),
    )
    return part


def same(row, **expected):
    for k, v in expected.items():
        need(row[k] == str(v), (row.get("signal", row.get("month")), k, row[k], v))


def monthly():
    cal = [r for r in read(REF / "calendar.csv") if r["intervals"]]
    need(
        len(cal) == 312
        and cal[0]["signal"] == "1996-01-31"
        and cal[-1]["signal"] == "2021-12-31",
        "calendar",
    )
    tables = [index(read(d / "months.csv"), "month") for d in ROLES]
    signals = grouped(REF / "series.csv.gz")
    outcomes = grouped(REF / "after.csv.gz")
    pool = grouped(S1 / "pool.csv.gz")
    samples = grouped(A / "examples.csv.gz")
    snaps = grouped(S2 / "snapshots.csv")
    exits = index(read(S3 / "exits.csv"), "signal", "series")
    gaps = index(read(S4 / "p_next_gaps.csv"), "signal", "series")
    early = index(
        read(S4 / "early_comparison.csv"), "signal", "mask", "sessions_including_signal"
    )
    history = []
    answer = []
    for i, stamp in enumerate(cal[:-1]):
        d = stamp["signal"]
        month = d[:7]
        end = cal[i + 1]["signal"]
        labels = take(signals, d)
        need(len(labels) == int(stamp["intervals"]), d)
        future = take(outcomes, d, labels.keys())
        lots = take(pool, d, labels.keys())
        saved = (
            take(snaps, d, labels.keys())
            if month in ("1996-12", "2020-01", "2021-11")
            else None
        )
        current = {
            (key, row["spell"])
            for key, row in labels.items()
            if row["history_adj"] == "253" and row["conflict"] == "0"
        }
        one = {
            (key, spell) for key, spell in current if labels[key]["sources253"] == "1"
        }
        # Текущий состав фиксируется до обращения к исходам месяца
        windows = {}
        for length in (12, 24, 36, 60):
            window = history[max(0, i - length - 1) : max(0, i - 1)]
            windows[length] = (
                current.intersection(*(m["common"] for m in window))
                if len(window) == length
                else set()
            )
        strict = (
            one.intersection(*(m["one"] for m in window))
            if len(window) == 60
            else set()
        )
        cut = (
            windows[60]
            if len(window) == 60 and window[0]["month"] >= "2000-01"
            else set()
        )
        for key, row in labels.items():
            pos = (key, row["spell"])
            same(
                lots[key],
                spell=pos[1],
                p=int(pos in current),
                h60_one_source=int(pos in strict),
                h60_cut2000=int(pos in cut),
                **{f"h{n}": int(pos in keys) for n, keys in windows.items()},
            )
            if saved is not None:
                same(saved[key], **row, order_allowed=0, order_status="STOP")
                need(
                    (saved[key]["p_status"] == "P") == (pos in current),
                    ("adapter", key),
                )
        # Исход нужен только для сверки и будущей истории
        valid = {k for k, s in current if future[k]["adj_end"] == "1"}
        examples = take(samples, d, valid)
        common = set()
        clean = set()
        left = left_p = miss_next = miss_end = exit_gap = h_gap = 0
        for key, f in future.items():
            same(f, month_end=end)
            need(d < f["next_session"] <= end, (d, key))
            spell = labels[key]["spell"]
            pos = (key, spell)
            member = f["member_end"] == "1"
            elig = pos in current
            if key in examples:
                good = member and f["same_source_end"] == "1"
                same(
                    examples[key],
                    spell=spell,
                    month_end=end,
                    member_end=f["member_end"],
                    same_source_end=f["same_source_end"],
                    strict=int(good),
                )
                if member:
                    common.add(pos)
                if good and pos in one:
                    clean.add(pos)
            if i < 11:
                continue
            if not member:
                left += 1
                left_p += int(elig)
                same(
                    exits.pop((d, key[0])),
                    spell=spell,
                    p=int(elig),
                    next_session=f["next_session"],
                    month_end=end,
                    close_next=f["close_next"],
                    close_end=f["close_end"],
                    identity_status="UNKNOWN",
                    cash_status="UNKNOWN",
                )
            if elig and f["close_next"] == "0":
                miss_next += 1
                same(
                    gaps.pop((d, key[0])),
                    spell=spell,
                    next_session=f["next_session"],
                    close_next=0,
                    member_end=f["member_end"],
                )
            if elig and f["close_end"] == "0":
                miss_end += 1
                exit_gap += int(not member)
                h_gap += int(pos in windows[60])
        history.append(
            {
                "month": month,
                "common": common,
                "one": clean,
                "basic": len(valid),
                "strict": sum(int(x["strict"]) for x in examples.values()),
            }
        )
        if i < 11:
            continue
        n = len(labels)
        p = len(current)
        at, lt, st, rt, ct = [t.pop((month,)) for t in tables]
        for r in (at, lt, st, rt, ct):
            same(r, return_month=end[:7], rows=n)
        for r in (at, lt, st, ct):
            same(r, p_count=p)
        for r in (lt, st, ct):
            same(r, signal=d)
        train = int(
            len(window) == 60 and p >= 16 and min(m["basic"] for m in window) >= 16
        )
        same(
            at,
            train60=train,
            train60_strict=int(bool(train) and min(m["strict"] for m in window) >= 16),
            train60_cut2000=int(bool(train) and window[0]["month"] >= "2000-01"),
        )
        same(
            lt,
            h60_one_source=len(strict),
            h60_cut2000=len(cut),
            **{f"h{n}": len(k) for n, k in windows.items()},
        )
        same(rt, p_rows=p, exits=left, exit_p=left_p)
        same(
            st,
            confirmed_next=p - miss_next,
            unknown_next=miss_next,
            blocked_for_orders=n,
        )
        same(ct, p_missing_next=miss_next)
        if month < "2000-01":
            for mask in ("close", "bars"):
                for size in (21, 63, 253):
                    prior = early.pop((d, mask, str(size)))
                    covered = sum(
                        int(r["history_" + mask]) >= size for r in labels.values()
                    )
                    same(
                        prior,
                        r102_members=n,
                        r102_covered_same_length=covered,
                        actual_overlap_status="UNKNOWN",
                    )
        answer.append(
            dict(
                signal=d,
                return_month=end[:7],
                rows=n,
                p=p,
                train60=train,
                **{f"h{n}": len(keys) for n, keys in windows.items()},
                h60_one_source=len(strict),
                h60_cut2000=len(cut),
                after_exits=left,
                after_p_exits=left_p,
                after_p_no_next=miss_next,
                after_p_no_end=miss_end,
                after_p_exit_no_end=exit_gap,
                after_h60_no_end=h_gap,
                allowed_orders=0,
            )
        )
    need(next(signals)[0] == cal[-1]["signal"], "terminal")
    need(
        not any(tables) and not (exits or gaps or early) and len(answer) == 300,
        "extra rows",
    )
    need(
        all(next(g, None) is None for g in (outcomes, signals, pool, samples, snaps)),
        "extra dates",
    )
    return answer


def lengths(months):
    result = []
    for key in (
        "p",
        "train60",
        "h12",
        "h24",
        "h36",
        "h60",
        "h60_one_source",
        "h60_cut2000",
    ):
        good = [r for r in months if r[key] >= (1 if key == "train60" else 16)]
        years = Counter(r["return_month"][:4] for r in good)
        need(good and months[-len(good) :] == good, key)
        result.append(
            {
                "condition": key,
                "first_signal": good[0]["signal"],
                "first_month": good[0]["return_month"],
                "months": len(good),
                "years": sum(n == 12 for n in years.values()),
                "market_status": "UNKNOWN",
            }
        )
    return result


def lesson(months):
    orders = index(read(S2 / "orders.csv"), "month", "symbol")
    events = index(read(S3 / "example.csv"), "scenario", "as_of")
    records = index(read(S2 / "ledger.csv"), "month")
    capital = nav = cash = 100_000_000_000
    sales = rights = total_fee = total_earned = 0
    pos = (0, 0)
    out = []
    for row in months:
        dt = row["return_month"]
        m = int(dt[-2:])
        ledger = records.pop((dt,))
        goals = {1: (100, 50), 7: (60, 80), 12: (40, 70)}
        aim = goals.get(m, pos)
        opening = cash + sales + rights
        fees = buy = proceeds = earned = value = 0
        for symbol, old, target, price, div in zip(
            ("TEST_A", "TEST_B"), pos, aim, (1000, 2000), (250000, 100000)
        ):
            value += target * price * 10000
            if m not in goals:
                continue
            move = target - old
            gross = abs(move) * price * 10000
            fee = gross * 3 // 10000
            charge = gross + fee if move > 0 else 0
            claim = old * div if m in (7, 12) else 0
            same(
                orders.pop((dt, symbol)),
                old=old,
                target=target,
                submitted=move,
                filled=move,
                closing=target,
                limit_cents=price,
                execution_cents=price,
                reserve_micro=charge,
                gross_micro=gross,
                fee_micro=fee,
                earned_micro=claim,
            )
            fees += fee
            buy += charge
            proceeds += gross - fee if move < 0 else 0
            earned += claim
        need(buy <= opening, dt)
        new_cash = opening - buy
        new_nav = new_cash + proceeds + earned + value
        need(new_nav - nav == earned - fees, dt)
        same(
            ledger,
            scope="TEST",
            status="OK",
            previous_cash_micro=cash,
            sale_paid_micro=sales,
            rights_paid_micro=rights,
            opening_cash_micro=opening,
            reserve_micro=buy,
            buy_paid_micro=buy,
            sale_credited_next_micro=proceeds,
            earned_micro=earned,
            fees_micro=fees,
            cash_micro=new_cash,
            sales_micro=proceeds,
            rights_micro=earned,
            stocks_micro=value,
            nav_micro=new_nav,
            prior_nav_micro=nav,
            expected_delta_micro=earned - fees,
            TEST_A_old=pos[0],
            TEST_B_old=pos[1],
            TEST_A_closing=aim[0],
            TEST_B_closing=aim[1],
        )
        total_earned += earned
        total_fee += fees
        pos = aim
        nav, cash, sales, rights = new_nav, new_cash, proceeds, earned
        if dt == "2020-12":
            for scenario in ("FULL", "DELAY_B", "NO_PLAN"):
                same(
                    events[scenario, "2020-12-31"],
                    rights_open_micro=rights,
                    sales_open_micro=sales,
                    available_micro=0,
                )
                offset = 0 if scenario == "FULL" else 8_000_000
                same(
                    events[scenario, "2021-01-04"],
                    credited_blocked_micro=sales + rights - offset,
                    available_micro=0,
                    rights_open_micro=offset,
                )
                same(
                    events[scenario, "2021-01-05"],
                    available_micro=sales + rights - offset,
                    rights_open_micro=offset,
                )
                late = offset if scenario == "NO_PLAN" else 0
                same(
                    events[scenario, "2021-01-11"],
                    available_micro=sales + rights - late,
                    rights_open_micro=late,
                )
        if m == 12:
            out.append(
                {
                    "scope": "TEST",
                    "month": dt,
                    "nav_micro": nav,
                    "cash_micro": cash,
                    "open_sale_micro": sales,
                    "rights_micro": rights,
                    "stock_micro": value,
                    "cumulative_div_micro": total_earned,
                    "cumulative_fee_micro": total_fee,
                    "change_micro": nav - capital,
                }
            )
    need(not orders and not records and len(out) == 25, "TEST")
    return out


if __name__ == "__main__":
    target = Path(sys.argv[1])
    months = monthly()
    spans = lengths(months)
    decembers = lesson(months)
    target.mkdir()
    for name, rows in [("months", months), ("lengths", spans), ("demo", decembers)]:
        write(target / f"{name}.csv", rows)
