"""Сопоставление пяти результатов на двух горизонтах. Исходные бумаги не читаются"""

import csv
import json
import sys
from itertools import product
from math import isclose, log
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent / "results"
BASE = HERE.parents[1] / "r131/acceptance/output"
BOOKS = "HBME"
ENDS = {"2019-06-28": "strict", "2021-12-31": "flat"}
RATES = (0, 1, 5, 10, 25, 50, 100)
PAIRS = ("B/H", "M/H", "E/H", "B/M", "B/E", "M/E")


def require(ok, *where):
    if not ok:
        raise ValueError(where)


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def rows(role, name):
    return read(RESULTS / role / "output" / (name + ".csv"))


def index(records, *fields):
    tab = {tuple(row[k] for k in fields): row for row in records}
    require(len(tab) == len(records), "Дубликат", fields)
    return tab


def same(x, y):
    require(isclose(float(x), float(y), rel_tol=1e-9, abs_tol=1e-9), x, y)


def controls(ref, records):
    require(
        [(r["end"], r["book"]) for r in records] == list(product(ENDS, BOOKS)),
        "Контроль",
    )
    for row in records:
        v = ref[ENDS[row["end"]]]["books"][row["book"]]
        for field in ("substitutions", "months"):
            require(int(row[field]) == v[field], field)
        same(row["nav"], v["nav"])


def ratio(nav, pair):
    i, j = pair.split("/")
    return 10000 * log(nav[i] / nav[j])


def ranking(nav):
    order = sorted(BOOKS, key=nav.get, reverse=True)
    require(
        all(ratio(nav, i + "/" + j) > 0.0001 for i, j in zip(order, order[1:])), "Ничья"
    )
    return " > ".join(order)


def compare(ref):
    for role in ("astra", "sol_1", "sol_2"):
        controls(ref, rows(role, "control"))
    a = index(rows("astra", "books"), "end", "version", "book")
    z = index(rows("sol_1", "accounts"), "end", "fee_bp", "slip_bp", "book")
    p = index(rows("astra", "pairs"), "end", "pair")
    q = index(rows("sol_1", "pairs"), "end", "fee_bp", "slip_bp", "pair")
    require((len(a), len(z), len(p), len(q)) == (16, 64, 12, 96), "Сетка")
    result = []
    for end, label in ENDS.items():
        control = {k: ref[label]["books"][k]["nav"] for k in BOOKS}
        for k in BOOKS:
            same(a[end, "R131", k]["nav"], control[k])
            same(z[end, "3", "0", k]["nav"], control[k])
        for method, f, s in [
            ("LIMIT", 3, 0),
            ("FREE", 0, 0),
            *(("FIXED", 3, bp) for bp in RATES),
        ]:
            limited = method == "LIMIT"
            nav = {}
            for k in BOOKS:
                row = a[end, method, k] if limited else z[end, str(f), str(s), k]
                require(
                    row["status"] == (label.upper() if limited else "OK")
                    and int(row["months"]) == ref[label]["months"],
                    method,
                    end,
                    k,
                )
                nav[k] = float(row["nav"])
                if limited:
                    require(float(row["gap"]) <= 1e-7, "Зазор")
                else:
                    require(float(row["a_residual"]) <= 1e-12, "Баланс")
                    same(
                        row["cost_usd"],
                        float(row["commission_usd"]) + float(row["slippage_usd"]),
                    )
            for pair in PAIRS:
                r = p[end, pair] if limited else q[end, str(f), str(s), pair]
                value = ratio(nav, pair)
                same(value, r["limited_bp" if limited else "d_bp"])
                same(
                    value - ratio(control, pair),
                    r["effect_bp" if limited else "change_vs_control_bp"],
                )
            result.append(
                dict(
                    end=end, case=method, fee_bp=f, slip_bp=s, order=ranking(nav), **nav
                )
            )
    return result


def grid():
    orders = rows("sol_2", "order_counts")
    pairs = rows("sol_2", "pairs")
    require(
        sum(int(r["vectors"]) for r in orders) == 243
        and {r["pair"] for r in pairs} == set(PAIRS)
        and len(pairs) == 6,
        "Сетка пяти пропусков",
    )
    report = json.loads((RESULTS / "sol_2/output/summary.json").read_text())
    summary = report["grid"]["order"]
    baseline = summary["baseline"]
    require(
        len(index(orders, "order")) == len(orders)
        and summary["complete"] == 243
        and summary["stop"] == 0
        and summary["tied"] == 0,
        "Порядки с пропусками",
    )
    for group in orders:
        labels = group["order"].split(" > ")
        require(
            sorted(labels) == sorted(BOOKS)
            and group["leaders"] == labels[0]
            and 0 <= int(group["min_nonzero"]) <= 5,
            "Состав порядка",
        )
    switches = [r for r in orders if r["leaders"] != baseline[0]]
    minimum = min((int(r["min_nonzero"]) for r in switches), default=None)
    require(
        minimum == summary["min_nonzero_for_leader_switch"]
        and sum(int(r["vectors"]) for r in switches) == summary["leader_switches"],
        "Смена лидера",
    )
    minima = {r["pair"]: r["min_nonzero_for_switch"] for r in report["pairs"]}
    for row in pairs:
        i, j = row["pair"].split("/")
        diff = [
            r
            for r in orders
            if (r["order"].index(i) < r["order"].index(j))
            != (baseline.index(i) < baseline.index(j))
        ]
        low = min((int(r["min_nonzero"]) for r in diff), default=None)
        require(
            low == minima[row["pair"]]
            and row["min_nonzero_for_switch"] == ("NONE" if low is None else str(low)),
            "Минимум",
            i,
            j,
        )
        pos = sum(
            int(r["vectors"])
            for r in orders
            if r["order"].index(i) < r["order"].index(j)
        )
        require(
            pos == int(row["positive"])
            and int(row["negative"]) == 243 - pos
            and int(row["complete"]) == 243,
            "Порядки",
            i,
            j,
        )
        same(
            row["strict_switches"], pos if float(row["control_bps"]) < 0 else 243 - pos
        )
    accounts = index(rows("sol_2", "feedback"), "case", "book")
    contrasts = index(rows("sol_2", "feedback_pairs"), "case", "pair")
    require(
        len(accounts) == 12
        and len(contrasts) == 18
        and sum(int(x["solve_calls"]) for x in accounts.values()) == 261,
        "Продолжения",
    )
    managed = {}
    for case in ("LOSS", "FLAT", "DOUBLE"):
        v = {k: accounts[case, k] for k in BOOKS}
        require(all(r["status"] == "OK" for r in v.values()), case)
        for k, r in v.items():
            same(float(r["nav"]) - float(r["fixed_nav"]), r["difference_vs_fixed_usd"])
            if case == "FLAT":
                same(r["nav"], r["zero_nav"])
                same(r["nav"], r["fixed_nav"])
        for field, name in (("nav", "adaptive_bps"), ("fixed_nav", "fixed_bps")):
            nav = {k: float(v[k][field]) for k in BOOKS}
            for pair in PAIRS:
                same(ratio(nav, pair), contrasts[case, pair][name])
            if field == "nav":
                managed[case] = ranking(nav)
    return dict(orders={r["order"]: int(r["vectors"]) for r in orders}, managed=managed)


def cash():
    calendar = read(BASE / "calendar.csv")
    data = rows("sol_3", "cash_months")
    info = json.loads((RESULTS / "sol_3/output/summary.json").read_text())["cash"]
    days = [r["day"] for r in data]
    for k in BOOKS:
        require(
            days
            == [r["day"] for r in calendar if r["book"] == k and r["ready"] == "False"],
            "Периоды в деньгах",
            k,
        )
    out = {}
    for label, group, n in (
        ("all", data, 65),
        ("long_block", [r for r in data if r["long_block"] == "True"], 63),
    ):
        stats = info[label]
        require(len(group) == n and all(r["status"] == "PARTIAL" for r in group), label)
        if label == "long_block":
            require(
                all(x["end"] == y["day"] for x, y in zip(group, group[1:])), "Разрыв"
            )
        for key, col in (("rows", "members"), ("known_rows", "known")):
            require(stats[key] == sum(int(r[col]) for r in group), key)
        require(
            abs(
                100 * stats["known_rows"] / stats["rows"] - float(stats["coverage_pct"])
            )
            <= 0.005,
            "Охват",
        )
        for name in ("flat", "exit_loss"):
            for sign in ("positive", "negative", "zero"):
                same(
                    sum(r[name + "_sign"] == sign.upper() for r in group),
                    stats["scenarios"][name][sign],
                )
        out[label] = stats
    return out


def lots():
    rights = rows("sol_3", "rights")
    dates = rows("sol_4", "dates")
    orders = rows("sol_3", "orders")
    base = index(read(BASE / "positions.csv"), "day", "book")
    days = sorted({d for d, k in base})
    require(
        len(days) == 137 and len(base) == 548 and orders == rows("sol_4", "orders"),
        "Контроль срезов",
    )
    sums = {
        bp: dict(positive=0, missing=0, reduced=0, lost=0, pending=0, amount_changed=0)
        for bp in RATES
    }
    for (d, k, bp), o, r, t in zip(
        product(days, BOOKS, RATES), orders, rights, dates, strict=True
    ):
        require(
            (o["day"], o["book"], int(o["bp"])) == (d, k, bp)
            and all(r[f] == t[f] == v for f, v in o.items()),
            "Покупки",
            d,
            k,
            bp,
        )
        require(
            r["status"] == "OK"
            and r["comparison"] == "OK"
            and t["status"] in ("OK", "PARTIAL"),
            "Статус",
            d,
            k,
            bp,
        )
        require(
            int(t["targets"])
            == int(t["positive"]) + int(t["missing"]) + int(t["zero_known"]),
            "Количество",
        )
        require(
            int(t["reduced"]) == int(r["reduced_positive"]) + int(r["positive_to_zero"])
            and r["positive_to_zero"] == t["lost_all"],
            "Сокращения",
        )
        require(
            (r["shared"] == "UNKNOWN") == (r["end"] == "2021-12-31")
            and r["end"] == base[d, k]["end"],
            "Общая сессия",
            d,
            k,
            bp,
        )
        if bp == 0:
            for field in (
                "positive",
                "missing",
                "elapsed",
                "pending",
                "unknown",
                "shared",
                "unresolved",
            ):
                require(r[field] == base[d, k][field], "Права", d, k, field)
        for key, field in zip(
            sums[bp],
            (
                "positive",
                "missing",
                "reduced_positive",
                "positive_to_zero",
                "pending",
                "retained_pending_amount_changed",
            ),
        ):
            sums[bp][key] += int(r[field])
    return sums


def run(output):
    ref = json.loads((BASE / "summary.json").read_text())
    rows_out = compare(ref)
    results = dict(
        gaps=grid(),
        cash=cash(),
        orders=lots(),
        execution="UNKNOWN",
        wide_market_years=0,
    )
    output.mkdir()
    with (output / "leaders.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows_out[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows_out)
    (output / "summary.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
