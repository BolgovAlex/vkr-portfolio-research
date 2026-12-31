"""Общий контроль заявки, кассы, потери одной акции исполнения и восстановления"""

from collections import Counter
import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r150 import feed
from r150.results.astra.api import frontier
from r150.results.sol_1.api import measure
from r150.results.sol_2.api import plan, trim_buys
from r150.results.sol_3.api import cash
from r150.results.sol_4.api import buffer

require = feed.require


def checked(row, arm, n):
    m = measure(row, arm, n)
    payment = cash(row, arm, n)
    issued = plan(row, arm, n)
    price = buffer(row, arm, n)
    require((price["bp"] is not None) == m["robust"], "Допуск при цене сигнала")
    require(payment["free"] == feed.scores(row, n)["free"], "Доступные деньги")
    require(payment["locked"] == payment["free"] - row["residue"], "Остаток округления")
    for debit, short in [("settled", False), ("short_settled", True)]:
        actual = tuple(
            v + int(short and d < 0) for v, d in zip(n, m["signed"], strict=True)
        )
        stock = sum(feed.mark(row, actual), Q(0))
        turnover = row["e"] + sum(
            (
                abs(v - x)
                for v, x in zip(
                    feed.mark(row, actual), feed.mark(row, row["m"]), strict=True
                )
            ),
            Q(0),
        )
        require(payment[debit] + stock + feed.F * turnover == 1, "Денежный баланс")
    if row["plans"][arm]["status"] == "FULL" and m["robust"]:
        require(
            issued["signed"] == m["signed"]
            and issued["status"] == ("ALLOW" if any(m["signed"]) else "HOLD"),
            "Подача",
        )
        if row["e"]:
            denied = plan(dict(row, exit_confirmed=False), arm, n)
            require(
                denied["status"] == "UNKNOWN" and denied["signed"] is None,
                "Выход не подтвержден",
            )
    else:
        require(
            issued["signed"] is None and issued["status"] == "BLOCK", "Заявки запрещены"
        )
    return m, price["bp"], payment


def inspect(row, arm):
    src = row["plans"][arm]
    step = frontier(row, arm)
    if src["status"] not in feed.USABLE:
        require(
            step is None and plan(row, arm)["signed"] is None,
            "Неопределенное количество",
        )
        return None
    n = src["n"]
    m, bp, payment = checked(row, arm, n)
    if src["status"] == "FULL":
        other = trim_buys(row, arm, n)
        require(
            other["status"] == step["status"] and other.get("n") == step["n"],
            "Два способа сокращения",
        )
    require((step["status"] == "KEEP") == m["robust"], "Проверка статуса")
    if step["status"] == "TRIM":
        lo, hi = step["lo"], step["hi"]
        require(0 <= lo < hi <= 1 and not step["closed"], "Интервал")
        require(
            feed.scale(row, n, lo) == step["n"]
            and checked(row, arm, step["n"])[0]["robust"],
            "Последняя подача",
        )
        require(not measure(row, arm, feed.scale(row, n, hi))["robust"], "Первый отказ")
    if step["status"] == "STOP":
        require(
            not measure(row, arm, feed.scale(row, n, Q(0)))["robust"],
            "Отказ без покупок",
        )
    return dict(
        **m,
        bp=bp,
        status=step["status"],
        locked=payment["locked"] >= 0,
        exit_required=payment["exit_required"],
        retained_buy=step["n"] is not None
        and any(x > c for x, c in zip(step["n"], row["m"], strict=True)),
    )


def pair(k, j):
    return ("neither", "only_J", "only_K", "both")[2 * int(k) + int(j)]


def joint(rows):
    coverage = {arm: Counter() for arm in feed.ARMS}
    months = set()
    counts = Counter()
    by_book = {book: Counter() for book in feed.BOOKS}
    plans = {arm: Counter() for arm in feed.ARMS}
    it = iter(rows)
    for day in feed.DAYS:
        for book in feed.BOOKS:
            row = next(it)
            require(
                (row["day"], row["book"]) == (day, book) and "r" not in row, "Сигнал"
            )
            k, j = (inspect(row, arm) for arm in feed.ARMS)
            for arm in feed.ARMS:
                coverage[arm][row["plans"][arm]["status"]] += 1
            if any(row["plans"][arm]["status"] != "FULL" for arm in feed.ARMS):
                continue
            counts["full_pairs"] += 1
            if not (k["sales"] or j["sales"]):
                continue
            months.add(day)
            counts["primary"] += 1
            counts["full_execution_both"] += int(k["full"] and j["full"])
            key = pair(k["robust"], j["robust"])
            counts[key] += 1
            by_book[book][key] += 1
            counts["after_" + pair(k["status"] != "STOP", j["status"] != "STOP")] += 1
            for arm, entry in zip(feed.ARMS, (k, j), strict=True):
                out = plans[arm]
                out[entry["status"]] += 1
                out["trim_with_buy"] += int(
                    entry["status"] == "TRIM" and entry["retained_buy"]
                )
                out["needs_exit"] += int(entry["exit_required"])
                out["locked_cash_ok"] += int(entry["locked"])
                for bp in (0, 1, 10, 100):
                    out[f"pass_{bp}bp"] += int(
                        entry["bp"] is not None and entry["bp"] >= bp
                    )
    require(next(it, None) is None, "Конец календаря")
    counts["months"] = len(months)
    with (HERE.parent / "results/astra/output/pairs.csv").open(newline="") as src:
        for result in csv.DictReader(src):
            if (result["sample"], result["book"]) != ("PRIMARY", "ALL"):
                continue
            prefix = "after_" if result["stage"] == "after" else ""
            require(int(result["total"]) == counts["primary"], "Пары")
            for key in ("both", "only_K", "only_J", "neither"):
                require(int(result[key]) == counts[prefix + key], "Парная таблица")
    return dict(
        signal_dates=len(feed.DAYS),
        coverage=coverage,
        counts=counts,
        plans=plans,
        by_book=by_book,
        execution="UNKNOWN",
        annual_var="UNKNOWN",
    )


if __name__ == "__main__":
    print(json.dumps(joint(feed.walk(Path(sys.argv[1]))), sort_keys=True, indent=2))
