"""Два месяца вымышленного счета с заранее заданными ответами функций."""

import csv
from copy import deepcopy


SHARED = "research/hq_reviews/r104/shared"
PRIOR = {"2019-11/S": 830_000_000}
DECEMBER_RIGHTS = ("2019-12/A", "2019-12/B")
DECEMBER_ALL = ("2019-12/S", *DECEMBER_RIGHTS)

PLANS = {
    "december": {
        "confirmed": ("2019-11/A",), "opening": 11_650_000, "pending": PRIOR,
        "nav": 911_770_000, "codes": "ND", "target": (2, 0),
        "package": {"submitted": (0, -2), "limits": (0, 2317), "reserve": 0},
    },
    "january": {
        "confirmed": DECEMBER_ALL, "opening": 58_676_098, "pending": PRIOR,
        "nav": 912_076_098, "codes": "UD", "target": (7, 0),
        "package": {"submitted": (5, 0), "limits": (1171, 0), "reserve": 58_567_565},
    },
    "delayed_right": {
        "confirmed": ("2019-12/S", "2019-12/A"), "opening": 58_476_098,
        "pending": {**PRIOR, "2019-12/B": 200_000},
        "nav": 912_076_098, "codes": "UD", "target": (7, 0),
        "package": {"submitted": (4, 0), "limits": (1171, 0), "reserve": 46_854_052},
    },
    "current_sale": {
        "confirmed": DECEMBER_RIGHTS, "opening": 12_350_000, "pending": PRIOR,
        "nav": 911_550_000, "codes": "UD", "target": (7, 0),
        "package": {"submitted": (1, -2), "limits": (1171, 2288), "reserve": 11_713_513},
    },
}

RIGHTS = {"2019-12/A": 500_000, "2019-12/B": 200_000}
# Цены, суммы исполнения и ответ начисления заданы независимо от account.py
POSTS = {
    "december": (
        (1186, 2317), {"filled": (0, -2), "paid": 0, "sale": 46_326_098, "fee": 13_902},
        {"2019-12/S": 46_326_098, **RIGHTS},
    ),
    "december_refusal": (
        (1186, 2316), {"filled": (0, 0), "paid": 0, "sale": 0, "fee": 0}, RIGHTS,
    ),
    "january": (
        (1171, 2293), {"filled": (5, 0), "paid": 58_567_565, "sale": 0, "fee": 17_565}, {},
    ),
    "limit_refusal": (
        (1172, 2293), {"filled": (0, 0), "paid": 0, "sale": 0, "fee": 0}, {},
    ),
    "delayed_right": (
        (1171, 2293), {"filled": (4, 0), "paid": 46_854_052, "sale": 0, "fee": 14_052}, {},
    ),
    "current_sale": (
        (1171, 2293),
        {"filled": (1, -2), "paid": 11_713_513, "sale": 45_846_242, "fee": 17_271},
        {"2020-01/S": 45_846_242},
    ),
}


def read_month(repo, table, month):
    path = repo / SHARED / f"{table}.csv"
    with path.open(newline="", encoding="utf-8") as source:
        for row in csv.DictReader(source):
            if row["month"] == month:
                return {field: value if field in {"h", "b", "month"} else int(value)
                        for field, value in row.items()}
    raise ValueError(f"UNKNOWN {table}/{month}")


def start():
    return dict(as_of="2019-11", cash=10_650_000, old=(2, 2), marks=(1187, 2319),
                claims={**PRIOR, "2019-11/A": 1_000_000})


def stub(name, trace, expected, result):
    def answer(*args):
        trace.append(name)
        if args != expected:
            raise AssertionError(f"{name}: получено {args!r}, ожидалось {expected!r}")
        return deepcopy(result)
    return answer


def make_plan(account, state, signal, key):
    answer = PLANS[key]
    confirmed = answer["confirmed"]
    trace = []
    release = stub("release", trace, (state["cash"], state["claims"], confirmed),
                   (answer["opening"], answer["pending"]))
    target = stub("target", trace, (answer["nav"], state["old"], answer["codes"], state["marks"]),
                  answer["target"])
    prepare = stub("prepare", trace, (state["old"], answer["target"], answer["opening"], state["marks"]),
                   answer["package"])
    ticket = account.plan(state, signal, "H", confirmed, target, release, prepare)
    return ticket, trace


def december_plan(account, repo):
    return make_plan(account, start(), read_month(repo, "signal", "2019-12"), "december")


def post_known(account, ticket, later, key, trace):
    prices, amounts, claims = POSTS[key]
    settle = stub("settle", trace, (ticket["package"], prices), amounts)
    accrue = stub("accrue", trace, (ticket["month"], ticket["old"], (later["unit_a"], later["unit_b"]),
                                  amounts["sale"]), claims)
    return account.post(ticket, later, settle, accrue)


def capture(function, prefix):
    try:
        function()
    except ValueError as error:
        if str(error).startswith(prefix + " "):
            return str(error)
        raise
    raise AssertionError(f"Ожидался статус {prefix}")


def scenario(account, key, title, before, plan_key, planned, later, post_key, modified):
    ticket, planned_trace = planned
    trace = list(planned_trace)
    error = None
    if key == "unknown_execution":
        state, detail = None, None
        unexpected = stub("unexpected", trace, (), None)
        error = capture(lambda: account.post(ticket, later, unexpected, unexpected), "UNKNOWN")
    else:
        state, detail = post_known(account, ticket, later, post_key, trace)
    return dict(key=key, title=title, before=before, confirmed=PLANS[plan_key]["confirmed"], ticket=ticket,
                later=later, state=state, detail=detail, error=error, calls=trace, modified=modified)


def build_examples(account, repo, checkpoint):
    before_december = start()
    planned_december = december_plan(account, repo)
    december_later = read_month(repo, "later", "2019-12")
    december = scenario(account, "december", "Декабрь / продажа по лимиту", before_december,
                        "december", planned_december, december_later, "december", None)
    checkpoint.write_text(account.save_state(december["state"]) + "\n", encoding="utf-8")
    january_open = account.load_state(checkpoint.read_text(encoding="utf-8"))
    if january_open != december["state"]:
        raise AssertionError("Снимок не совпадает с закрытием декабря")
    december_refusal = scenario(account, "december_refusal", "Декабрь / отказ в продаже",
                                before_december, "december", planned_december,
                                {**december_later, "price_b": 2316}, "december_refusal", "price_b")
    january_other_open = december_refusal["state"]
    january_signal = read_month(repo, "signal", "2020-01")
    planned_january = make_plan(account, january_open, january_signal, "january")
    planned_delay = make_plan(account, january_open, january_signal, "delayed_right")
    planned_sale = make_plan(account, january_other_open, january_signal, "current_sale")
    january_later = read_month(repo, "later", "2020-01")
    touch = {**january_later, "price_a": 1171}
    cases = [
        december,
        scenario(account, "january", "Январь / покупка по лимиту", january_open, "january",
                 planned_january, touch, "january", "price_a"),
        scenario(account, "limit_refusal", "Январь / отказ в покупке", january_open, "january",
                 planned_january, january_later, "limit_refusal", None),
        scenario(account, "unknown_execution", "Январь / пропуск цены исполнения", january_open, "january",
                 planned_january, {**january_later, "price_a": None}, None, "price_a"),
        scenario(account, "unknown_close", "Январь / пропуск отметки закрытия", january_open, "january",
                 planned_january, {**touch, "close_a": None}, "january", "price_a,close_a"),
        scenario(account, "delayed_right", "Январь / задержка выплаты по B", january_open, "delayed_right",
                 planned_delay, touch, "delayed_right", "price_a"),
        december_refusal,
        scenario(account, "current_sale", "Январь / выручка от новой продажи", january_other_open, "current_sale",
                 planned_sale, touch, "current_sale", "price_a"),
    ]

    def incorrect_fee(package, prices):
        return {**POSTS["january"][1], "fee": 0}

    def unexpected(*args):
        raise AssertionError("Проверка должна завершиться до начисления")

    wrong_fee = capture(lambda: account.post(planned_january[0], touch, incorrect_fee, unexpected), "STOP")
    return cases, wrong_fee
