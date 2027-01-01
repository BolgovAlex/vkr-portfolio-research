"""Ведомость расходов и поиск по прежним модельным исходам одной сессии."""

import argparse
import csv
from collections import defaultdict
from fractions import Fraction as Q
import io
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r186 import feed
from r186.results.astra.api import classification
from r186.results.sol_1.api import compare
from r186.results.sol_2.api import account
from r186.results.sol_3.api import budget
from r186.results.sol_4 import api as orderbook

LIMIT = 10


def require(test, name):
    if not test:
        raise ValueError(f"STOP {name}")


def fields(row, names):
    return {f: row[f] for f in names.split()}


def explain(r, first):
    a = classification(r)
    money = account(r)
    tariff = budget(r)
    book = orderbook.depth(r)
    key = r["case_id"]
    for part in (a, money, tariff, book):
        require(all(part[k] == r[k] for k in ("case_id", "status", "scope")), key)
    require(
        a["a_bp"] == book["a_floor_bp"]
        and a["t_bp"] == book["t_floor_bp"] == tariff["t_by_fee"]["3"]
        and a["p_bp"] == tariff["t_by_fee"]["0"],
        key,
    )
    require(
        Q(money["residual_usd"]) == 0 and Q(money["total_usd"]) == r["total_usd"], key
    )
    positive = r["q_lo"] > 0
    unknown = r["scope"] == "VISIBLE_ONLY"
    reason = None
    worst = None
    bounds = {}
    if positive:
        worst = orderbook._worst_vwap(r, first) if unknown else r["vwap_usd"]
        bounds = orderbook._events(r, worst)
        require(
            bounds["t_over"][0] == a["t_over"] and bounds["a_over"][0] == a["a_over"],
            key,
        )
        if not unknown:
            require(bounds["a_le_10_t_over_10"] == (a["missed"], a["missed"]), key)
            if a["missed"]:
                reason = "BEFORE_FEE" if a["p_over"] else "WITH_FEE"
    result = fields(
        r,
        "case_id order_id symbol side delay_ms shares offset_bp status scope l1_status q_lo q_hi signal_mid_usd arrival_mid_usd vwap_usd movement_usd spread_usd depth_usd fee_usd total_usd",
    )
    result.update(fields(a, "a_bp p_bp t_bp"))
    result.update(fields(money, "nav_change_usd available_usd pending_usd"))
    result["max_fee_bp"] = tariff["max_fee_bp"]
    result["t_at_fee10_bp"] = tariff["t_by_fee"]["10"]
    result["worst_bound_usd"] = worst
    result["miss_exact_cause"] = reason
    for name, event in zip(
        ("arrival", "total", "miss"), ("a_over", "t_over", "a_le_10_t_over_10")
    ):
        result[name + "_certain"], result[name + "_possible"] = bounds.get(
            event, (None, None)
        )
    return result


def clusters(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["order_id"]].append(r)
    for group in groups.values():
        group.sort(key=lambda r: r["delay_ms"])
        pairs = compare(group)
        items = {r["delay_ms"]: explain(r, group[0]) for r in group}
        for pair in pairs["pairs"]:
            early = items[pair["early_ms"]]
            late = items[pair["late_ms"]]
            joint = all(
                r["scope"] == "COMPLETE" and r["q_lo"] > 0 for r in (early, late)
            )
            delta = Q(late["t_bp"]) - Q(early["t_bp"]) if joint else None
            require(
                pair["delta_t_bp"] == (str(delta) if joint else None), pairs["order_id"]
            )
        for r in items.values():
            r.update(fields(pairs, "all_positive all_full"))
        yield list(items.values())


def summarize(label, rows):
    exact = [r for r in rows if r["scope"] == "COMPLETE" and r["q_lo"]]
    unknown = [r for r in rows if r["scope"] == "VISIBLE_ONLY"]
    missed = sum(r["miss_certain"] for r in exact)
    count = sum(not r["arrival_certain"] for r in exact)
    result = dict(
        group=label,
        n=len(rows),
        exact_positive=len(exact),
        unknown=len(unknown),
        rejected=len(rows) - len(exact) - len(unknown),
        arrival_over=len(exact) - count,
        pre_fee_over=sum(Q(r["p_bp"]) > LIMIT for r in exact),
        total_over=sum(r["total_certain"] for r in exact),
        at_fee10_over=sum(Q(r["t_at_fee10_bp"]) > LIMIT for r in exact),
        missed=missed,
        before_fee=sum(r["miss_exact_cause"] == "BEFORE_FEE" for r in exact),
        with_fee=sum(r["miss_exact_cause"] == "WITH_FEE" for r in exact),
        reverse=sum(r["arrival_certain"] and not r["total_certain"] for r in exact),
        missed_fraction=Q(missed, len(exact)) if exact else None,
        missed_given_pass=Q(missed, count) if count else None,
        visible_positive=len(exact) + len(unknown),
    )
    for name in ("arrival", "total", "miss"):
        for suffix in ("certain", "possible"):
            col = name + "_" + suffix
            result[col] = sum(r[col] for r in exact + unknown)
    return result


def csv_bytes(rows):
    f = io.StringIO()
    out = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    return f.getvalue().encode()


def tables(rows):
    groups = list(clusters(rows))
    records = [r for g in groups for r in g]
    result = [summarize("all", records)]
    for name, levels in (
        ("delay_ms", [0, 100, 1000]),
        ("side", ["BUY", "SELL"]),
        ("status", ["FULL", "PARTIAL"]),
        ("shares", [100, 500, 2000, 10000]),
    ):
        for value in levels:
            result.append(
                summarize(f"{name}={value}", [r for r in records if r[name] == value])
            )
    pairs = []
    for base in ("all_positive", "all_full"):
        selected = [group for group in groups if group[0][base]]
        for left, right in ((0, 1), (0, 2), (1, 2)):
            changes = [
                (g[left]["total_certain"], g[right]["total_certain"]) for g in selected
            ]
            pairs.append(
                dict(
                    base=base,
                    early_ms=(0, 100, 1000)[left],
                    late_ms=(0, 100, 1000)[right],
                    orders=len(changes),
                    newly_over=changes.count((False, True)),
                    back_inside=changes.count((True, False)),
                    both_over=changes.count((True, True)),
                    both_inside=changes.count((False, False)),
                )
            )
    return {
        "by_case.csv": csv_bytes(records),
        "summary.csv": csv_bytes(result),
        "pairs.csv": csv_bytes(pairs),
    }


def number(x):
    return "н/д" if x is None else format(Q(x), ".6f").replace(".", ",")


def lookup(rows, query):
    orders = {r["order_id"] for r in rows if query in (r["case_id"], r["order_id"])}
    if len(orders) != 1:
        raise ValueError("Нет такого ключа в R23")
    (group,) = clusters([r for r in rows if r["order_id"] in orders])
    lines = [
        "Nasdaq 21.06.2012 | модель IOC | альтернативы одного поручения",
        "Бюджет 10 б.п. от цены решения, комиссия 3 б.п. оборота",
        "A при приходе без комиссии, P от решения без комиссии, T от решения с комиссией",
    ]
    for r in group:
        if query not in (r["case_id"], r["order_id"]):
            continue
        lines.append(f"\n{r['case_id']}   {r['delay_ms']} мс   {r['status']}")
        if not r["q_lo"]:
            lines.append("Отказ, нет сделки. Поток 0 USD, ставки не определены")
            continue
        if r["scope"] == "VISIBLE_ONLY":
            lines.append(
                f"Только видимая часть. Итог неизвестен в [{r['q_lo']}, {r['q_hi']}]"
            )
        lines.append(
            f"Акции {r['q_lo']} из {r['shares']}. Цена сигнала, прихода и сделки в USD"
        )
        lines.append(
            "   ".join(
                number(r[k]) for k in ("signal_mid_usd", "arrival_mid_usd", "vwap_usd")
            )
        )
        lines.append(
            "   ".join(k.upper() + " " + number(r[k + "_bp"]) for k in "apt") + " б.п."
        )
        lines.append("Движение, спред, глубина, комиссия, итог в USD")
        lines.append(
            "   ".join(
                number(r[k + "_usd"])
                for k in ("movement", "spread", "depth", "fee", "total")
            )
        )
        lines.append(
            f"Изменение счета по цене прихода {number(r['nav_change_usd'])} USD, доступно {number(r['available_usd'])}, к расчету {number(r['pending_usd'])}"
        )
        rate = Q(r["max_fee_bp"])
        lines.append(
            "Даже нулевой тариф выше допустимого"
            if rate < 0
            else "Максимальный тариф для показанного исполнения "
            + number(rate)
            + " б.п. оборота"
        )
        for label, name in (("Превышение T", "total"), ("Пропуск по A", "miss")):
            state = (
                "да"
                if r[name + "_certain"]
                else ("возможно" if r[name + "_possible"] else "нет")
            )
            lines.append(f"{label} по итоговому объему - {state}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("key", nargs="?", help="order_id или case_id")
    parser.add_argument("--out", type=Path, help="новая папка для таблиц")
    args = parser.parse_args()
    require(not (args.key and args.out), "options")
    data = feed.cases()
    if args.key:
        print(lookup(data, args.key))
        return
    results = tables(data)
    if args.out:
        args.out.mkdir()
        for filename, blob in results.items():
            (args.out / filename).write_bytes(blob)
    else:
        for filename, blob in results.items():
            require((HERE / "output" / filename).read_bytes() == blob, filename)
        print("MATCH R186", len(data), "cases", len(results), "tables")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(str(exc) if isinstance(exc, ValueError) else "STOP IO")
