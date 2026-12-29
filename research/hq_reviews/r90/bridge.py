"""Доли сохраненных счетов на датах оценки одной акции, без расчета сделок"""

import csv
import hashlib
import sys
from collections import defaultdict
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
MODELS = "HBM"
BASE = "year period signal start end"
QTY = [f"q_{m}" for m in MODELS]
PERIODS = "r78/shared/periods.csv"
BATCHES = "r78/shared/batches.csv"
LEDGER = "r70/archive/daily.csv"
EXEC = "r70/results/sol_4/output/execution.csv"
ACTIVE = "r79/shared/active.csv"
HOLDINGS = "r79/shared/holdings.csv"
SESSIONS = "r79/shared/sessions.csv"
OUTCOMES = "r80/outcomes.csv"
RIGHTS = "r80/results/sol_3/output/intervals.csv"


def load():
    data = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        sha, name = line.split("  ", 1)
        path = HERE.parents[2] / name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == sha, name
        with path.open(encoding="utf-8", newline="") as stream:
            data[str(path.relative_to(HQ))] = list(csv.DictReader(stream, strict=True))
    return data


def index(rows, columns, n=None):
    cols = columns.split()
    result = {}
    for row in rows:
        key = tuple(row[c] for c in cols)
        assert all(key) and key not in result and None not in row and None not in row.values(), key
        result[key] = row
    if n is not None:
        assert len(result) == n, columns
    return result


def same_quantities(dates, holdings, model):
    # Первое закрытие уже после пакета, последнее учитываем до выходного пакета
    q = holdings[dates[0], model, "post"]
    for date in dates[1:]:
        assert holdings[date, model, "pre"] == q, (date, model, "pre")
        if date != dates[-1]:
            assert holdings[date, model, "post"] == q, (date, model, "post")
    return q


def inventories(data, daily):
    sessions = index(data[SESSIONS], "year date model", 2280)
    assert sessions.keys() == daily.keys()
    held = defaultdict(dict)
    for (year, date, code), row in index(data[HOLDINGS], "year date security_id", 10660).items():
        for m in MODELS:
            assert (year, date, m) in daily
            for side in ("pre", "post"):
                q = int(row[f"{side}_{m}"])
                assert q >= 0
                if q:
                    held[(year, date), m, side][code] = q
    for (y, date, m), row in sessions.items():
        n = len(held[(y, date), m, "post"])
        assert n == int(row["positions"]) == int(daily[y, date, m]["position_count"])
        assert F(daily[y, date, m]["nav_usd"]) > 0
    return held


def batches(data, daily):
    table = index(data[BATCHES], "year execution model", 108)
    fees = defaultdict(F)
    rows = index(data[EXEC], "year model execution security_id", 1412)
    for (y, m, d, _), row in rows.items():
        k = y, d, m
        assert row["signal"] == table[k]["signal"]
        if row["fill_record"] == "PRESENT":
            assert row["outcome"] == "FILLED"
            fees[k] += F(row["fee_usd"])
        else:
            assert row["fill_record"] == "ABSENT" and not row["fee_usd"]
    for k, row in table.items():
        assert F(row["fees_usd"]) == fees[k]
        assert F(row["nav_after_usd"]) == F(daily[k]["nav_usd"])
    return table


def one_share(assets, outcomes, rights, y, signal, n, start, end):
    k = y, signal, str(n)
    code = assets[k]["security_id"]
    r, t = outcomes[k], rights[k]
    assert r["security_id"] == t["security_id"] == code, k
    assert (r["entry"], r["exit"]) == (t["entry"], t["exit"]) == (start, end), k
    assert r["status"] == t["status"] and r["status"] in {"CONDITIONAL", "UNKNOWN"}
    for field in ("entry_cents", "exit_cents"):
        assert r[field] == t[field] and (not r[field] or int(r[field]) > 0)
    if r["status"] == "CONDITIONAL":
        e = F(r["entry_cents"]) / 100
        x = F(r["exit_cents"]) / 100
        assert F(r["rights_usd"]) == F(t["accrued_usd"])
        assert F(r["outcome"]) == (x - e + F(r["rights_usd"])) / e
    else:
        assert not r["outcome"]
    return [
        n,
        code,
        assets[k]["replaced"],
        r["entry_cents"],
        r["exit_cents"],
        t["accrued_usd"],
        r["outcome"],
        r["status"],
        r["first_problem"],
    ]


def build(data):
    daily = index(data[LEDGER], "year date model", 2280)
    positions = inventories(data, daily)
    batches_by_key = batches(data, daily)
    assets, outcomes, rights = [
        index(data[name], "year signal ordinal", 576) for name in (ACTIVE, OUTCOMES, RIGHTS)
    ]
    assert assets.keys() == outcomes.keys() == rights.keys()
    periods = index(data[PERIODS], "year i", 39)
    accounts, active, outside = [], [], []
    for y in ("2019", "2020", "2021"):
        cal = sorted((year, d) for year, d, m in daily if year == y and m == "H")
        for period in range(1, 12):
            p = periods[y, str(period)]
            start, end = p["start"], p["end"]
            dates = [d for d in cal if start <= d[1] <= end]
            assert p["kind"] == "complete" and len(dates) == 1 + int(p["sessions"])
            assert dates[0][1] == start and dates[-1][1] == end and start < end
            assert periods[y, str(period - 1)]["end"] == start
            signal = batches_by_key[y, start, "H"]["signal"]
            assert signal < start
            key = [y, period, signal, start, end]
            lots = {}
            for m in MODELS:
                assert batches_by_key[y, start, m]["signal"] == signal
                assert not any((y, d, m) in batches_by_key for _, d in dates[1:-1])
                lots[m] = same_quantities(dates, positions, m)
                accounts.append(
                    [
                        *key,
                        m,
                        daily[y, start, m]["nav_usd"],
                        daily[y, end, m]["nav_usd"],
                        batches_by_key[y, end, m]["fees_usd"],
                        len(lots[m]),
                        p["sessions"],
                    ]
                )
            codes = set()
            for n in range(1, 17):
                values = one_share(assets, outcomes, rights, y, signal, n, start, end)
                code = values[1]
                assert code not in codes
                codes.add(code)
                active.append([*key, *values, *(lots[m].get(code, 0) for m in MODELS)])
            for code in sorted(set().union(*lots.values()) - codes):
                outside.append([*key, code, *(lots[m].get(code, 0) for m in MODELS)])
    return {
        "accounts": (
            BASE.split() + "model nav_start_usd nav_end_usd exit_fee_usd positions transitions".split(),
            accounts,
        ),
        "positions": (
            BASE.split()
            + "ordinal security_id replaced entry_cents exit_cents accrued_usd outcome status first_problem".split()
            + QTY,
            active,
        ),
        "outside": (BASE.split() + ["security_id"] + QTY, outside),
    }


def main(out):
    tables = build(load())
    out.mkdir()
    for name, (header, rows) in tables.items():
        with (out / (name + ".csv")).open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows)
        print(name, len(rows))


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Нужны включенные проверки")
    main(Path(sys.argv[1]))
