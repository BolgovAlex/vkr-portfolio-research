"""Единая проверка двух платежей без повторного поиска предложений"""

from pathlib import Path
import json
import sys
from collections import Counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r170 import feed
from r170.feed import require, Q, F, ONE, ZERO, BUDGET
from r170.results.astra.api import certify
from r170.results.sol_1.api import bridges
from r170.results.sol_2.api import outcomes
from r170.results.sol_3.api import settle
from r170.results.sol_4.api import execution


def signals(closed):
    return tuple({k: v for k, v in r.items() if k != "actual"} for r in closed)


def audit(rows, key, parts):
    a, b, c, d, e = parts
    names = ("active", "prop", "alloc", "stop", "unknown", "staged")
    require(
        all(all(part[k] == a[k] for k in names) for part in parts), "Разные допуски"
    )
    count = Counter()
    for r in rows:
        if not r["ready"]:
            continue
        book = r["books"][key]
        s = book["status"]
        count["active"] += 1
        count[s.lower()] += 1
        count["search"] += int(
            book["prop_risk"] > BUDGET
            and book["U"] > 0
            and sum(v > 0 for v in book["d"]) > 1
        )
        require((s == "PROP") == (book["prop_risk"] <= BUDGET), "Сравнение с PROP")
        if s not in ("PROP", "ALLOC"):
            require(book["chosen"] is None, "Недопустимый пакет")
            continue
        p = book["chosen"]
        step = feed.partial(book, p)
        due = step["due"]
        require(
            sum(p, ZERO) == book["U"] and step["cash"] >= 0 and step["final_cash"] >= 0,
            "Оплата",
        )
        if s == "ALLOC":
            require(
                book["U"] > 0 and book["witness"]["upper"] <= BUDGET,
                "Дополнительный план",
            )
        rem = tuple(x - v for x, v in zip(book["d"], p, strict=True))
        require(feed.add(step["y"], rem) == book["z"] and min(rem) >= 0, "Цель")
        fee = step["fee"] + F * sum(rem, ZERO)
        require(
            fee
            == F
            * (
                book["e"]
                + sum(abs(x - y) for x, y in zip(book["c"], book["z"], strict=True))
            ),
            "Повторный оборот",
        )
        require(step["final_cash"] + sum(book["z"], ZERO) + fee == 1, "Итог")
        if sum(rem, ZERO):
            count["staged"] += int(book["U"] > 0)
            for pct in (0, 25, 50, 75, 100):
                count[str(pct)] += int(
                    step["cash"] + due * Q(pct, 100) >= (ONE + F) * sum(rem, ZERO)
                )
    require(
        all(count[k] == a[k] for k in names) and a["positive"] == a["alloc"],
        "Первый платеж",
    )
    paid = a["prop"] + a["alloc"]
    require(
        paid
        == d["no_buy"] + d["full_now"] + d["wait_all"] + a["staged"]
        == b["whole_segments"] + b["exposed"],
        "Структура",
    )
    require(all(count[k] == v for k, v in d["credit"].items()), "Зачисление")
    require(c["better"] + c["worse"] + c["same"] == a["staged"], "Последующее закрытие")
    require(
        e["omitted"] == a["staged"] + d["full_now"]
        and e["endpoint_safe"] <= e["breaches"] <= e["omitted"],
        "Отмена",
    )
    return dict(
        **{k: a[k] for k in names},
        search=count["search"],
        now=d["full_now"],
        credit=d["credit"],
        exposed=b["exposed"],
        segments=b["whole_segments"],
        omitted=e["omitted"],
        breaches=e["breaches"],
        endpoint_safe=e["endpoint_safe"],
        short=e["short"],
        better=c["better"],
        worse=c["worse"],
        hits_first=c["hits_first"],
        hits_final=c["hits_final"],
    )


def calculate(root):
    closed = feed.panel(root, with_close=True)
    rows = signals(closed)
    parts = []
    for role, fn in zip(
        ("astra", "sol_1", "sol_2", "sol_3", "sol_4"),
        (certify, bridges, outcomes, settle, execution),
        strict=True,
    ):
        saved = json.loads(
            (HERE.parent / "results" / role / "output" / "summary.json").read_text()
        )
        result = fn(closed if role == "sol_2" else rows)
        require(result == saved["result"], "Интерфейс " + role)
        parts.append(result)
    return {book: audit(rows, book, [p[book] for p in parts]) for book in feed.BOOKS}


if __name__ == "__main__":
    try:
        print(json.dumps(calculate(Path(sys.argv[1])), sort_keys=True, indent=2))
    except Exception:
        raise SystemExit("STOP - совместный расчет не подтвержден") from None
