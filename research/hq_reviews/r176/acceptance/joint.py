"""Сверка доступных целых исполнений, платежей и конечного счета"""

import csv
from fractions import Fraction
from io import StringIO
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import feed, run
from r176.results.sol_2.api import decode, encode

check = feed.require


def all_fills(row, marks):
    """Перебор размеров вместо округления формул четырех потолков"""
    before = row["before"]
    order = row["order"]
    name = order["name"]
    chosen = row["decision"]["size"]
    amounts = {s: n * marks[s] * 10000 for s, n in before["qty"].items()}
    stocks = sum(amounts.values())
    biggest = max(amounts.values())
    unsettled = sum(before["due"].values())

    def evaluate(n):
        trade = n * order["limit"] * 10000
        cash = before["cash"] - trade - trade // 1000
        value = n * marks[name] * 10000
        shares = stocks + value
        total = shares + cash + unsettled
        issue = max(biggest, amounts[name] + value)
        failed = []
        if cash < 0:
            failed.append("cash")
        if 5 * shares > 4 * total:
            failed.append("stock")
        if 10 * issue > total:
            failed.append("issue")
        if 121 * shares > 95 * total:
            failed.append("ES95")
        return failed, shares, total

    for n in range(chosen + 1):
        failed, shares, total = evaluate(n)
        check(not failed, "Недопустимое частичное исполнение")
    risk = Fraction(121 * shares, 1900 * total)
    check(
        row["filled"] == chosen
        and total == row["limits"]["nav"]
        and risk == Fraction(row["limits"]["es"]),
        "Оценка на подаче",
    )
    if chosen == order["qty"]:
        return None
    failed, shares, total = evaluate(chosen + 1)
    check(failed, "Упущенная акция")
    return dict(
        name=name,
        size=chosen,
        next_size=chosen + 1,
        es=str(risk),
        next_es=str(Fraction(121 * shares, 1900 * total)),
        failed="+".join(failed),
    )


def terminal(k, bp, r):
    m = r["buys"][-1]["filled"]
    sold = min(m, 50)
    third = r["third"]
    last = third["state"]
    check(r["sold"] == sold and last["qty"]["M"] == m - sold, "Продажа M")
    check(
        last["due"] == ({"sale_M": sold * 96903000} if sold else {}),
        "Незачисленная продажа",
    )
    check(r["second"]["state"]["due"] == {"div_I": k * feed.UNIT}, "Дивиденд I")
    fees = (240 + k) * 100000 + (240 + m) * (10000 + bp) * 10 + sold * 97000
    total = (100000 + 4 * k - 3 * m) * feed.UNIT - fees - bp * (240 + m) * feed.CENT
    check(last["fees"] == fees and third["limits"]["nav"] == total, "Конечная оценка")
    return dict(M=m, sold=sold, fees=fees, nav=total)


def study():
    baseline = {}
    primary = []
    witnesses = []
    reductions = []
    checks = orders = at_ex = at_mark = at_sale = 0
    for k, early, bp in feed.cases():
        snap = feed.first(k)
        restored = decode(encode(snap))
        check(snap == restored, "Перенос счета")
        control = run(restored, early, bp, False)
        active = run(restored, early, bp)
        check(restored == snap, "Изменен вход")
        a = terminal(k, bp, control)
        b = terminal(k, bp, active)
        baseline[k, early, bp] = (a["M"], control["buys"][-1]["limits"]["tail"])
        if (k, early, bp) in feed.PRIMARY:
            primary.append(
                dict(
                    k=k,
                    early=early,
                    bp=bp,
                    cash=a,
                    strict=b,
                    delta={x: b[x] - a[x] for x in a},
                )
            )
        for old, row in zip(control["buys"], active["buys"], strict=True):
            orders += 1
            checks += 1 + row["filled"]
            edge = all_fills(row, snap["prices"])
            if row["order"]["name"] != "M":
                check(row["filled"] == old["filled"] == 80, "Покупки J-L")
            if row["filled"] != old["filled"]:
                check(
                    row["before"] == old["before"] and edge is not None,
                    "Парное сравнение",
                )
                witnesses.append(
                    {
                        "k": k,
                        "early": early,
                        "bp": bp,
                        "original": old["filled"],
                        **edge,
                    }
                )
        at_ex += active["second"]["limits"]["tail"]
        at_mark += active["repriced"]["tail"]
        at_sale += active["third"]["limits"]["tail"]
        reductions.append(a["M"] - b["M"])
    crossing = 0
    for k in range(81):
        for bp in feed.BPS:
            x, rx = baseline[k, True, bp]
            y, ry = baseline[k, False, bp]
            crossing += x == 79 and y < 79 and rx and not ry
    check(crossing == 62 and len(baseline) == 648, "Контроль R175")
    check(
        min(reductions) >= 0 and len(witnesses) == sum(n > 0 for n in reductions),
        "Число изменений",
    )
    partial = {
        str(m): terminal(80, 0, run(feed.first(80), True, 0, reported_m=m))
        for m in (0, 25)
    }
    return dict(
        money="micro-USD",
        cases=len(baseline),
        paired_control_crossings=crossing,
        primary=primary,
        attempts=orders,
        feasible_fill_checks=checks,
        failures_at_execution=0,
        changed=len(witnesses),
        largest_cut=max(reductions),
        changes_by_bp={
            str(bp): sum(x["bp"] == bp for x in witnesses) for bp in feed.BPS
        },
        strict_es_breaches=dict(
            after_dividend=at_ex, after_marks=at_mark, after_sale=at_sale
        ),
        reported_M=partial,
    ), witnesses


def outputs():
    data, edges = study()
    f = StringIO()
    w = csv.DictWriter(f, fieldnames=list(edges[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(edges)
    return {
        "joint.json": (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode(),
        "cuts.csv": f.getvalue().encode(),
    }


if __name__ == "__main__":
    try:
        for name, raw in outputs().items():
            target = HERE / "output" / name
            if sys.argv[1:] == ["--save"]:
                with target.open("xb") as f:
                    f.write(raw)
            else:
                check(
                    not sys.argv[1:] and target.read_bytes() == raw,
                    "Расхождение " + name,
                )
        print("MATCH R176")
    except (ValueError, KeyError, OSError) as exc:
        sys.exit(
            "STOP - " + (str(exc) if isinstance(exc, ValueError) else "Опись или входы")
        )
