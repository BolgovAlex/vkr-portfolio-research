"""Ввод USD и отчет по подтвержденным этапам счета TEST-184"""

from copy import deepcopy
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from r184.feed import VERSION as BOOK_SCHEMA
from r184.results.sol_2.api import load, save
from r184.results.sol_4.api import fill
from r185 import feed


_USD_INPUT = re.compile(r"[0-9]+(?:\.[0-9]{1,6})?")
_STAGES = ("plan", "sales", "buys", "close")


def _field(obj, key):
    feed.require(obj is not None, "нет документа этапа", "UNKNOWN")
    feed.require(type(obj) is dict, "формат документа этапа")
    feed.require(key in obj and obj[key] is not None, f"нет поля {key}", "UNKNOWN")
    return obj[key]


def _micro_usd(value):
    feed.require(value is not None, "нет суммы USD", "UNKNOWN")
    feed.require(isinstance(value, str) and _USD_INPUT.fullmatch(value), "формат суммы USD")
    whole, _, fraction = value.partition(".")
    try:
        return int(whole) * feed.USD + int(fraction.ljust(6, "0"))
    except ValueError:
        raise ValueError("STOP диапазон суммы USD") from None


def _usd(value):
    whole, fraction = divmod(abs(value), feed.USD)
    sign = "-" if value < 0 else ""
    return f"{sign}{whole}.{fraction:06}"


def make_book(history, cash_usd, positions, claims_usd):
    """Собрать проверенный TEST-184 из истории, целых акций и строк USD"""
    feed.require(history is not None, "нет истории", "UNKNOWN")
    feed.require(type(history) is list, "тип истории")
    feed.require(len(history) >= 73, "короткая история", "UNKNOWN")
    feed.require(len(history) == 73, "длина истории")
    feed.require(positions is not None and claims_usd is not None, "нет остатков", "UNKNOWN")
    feed.require(type(positions) is dict and type(claims_usd) is dict, "формат остатков")
    book = {
        "schema": BOOK_SCHEMA,
        "step": _field(history[-1], "step"),
        "cash": _micro_usd(cash_usd),
        "old": positions.copy(),
        "claims": {key: _micro_usd(amount) for key, amount in claims_usd.items()},
        "history": deepcopy(history),
    }
    feed.snapshot(book)
    return book


def _confirmed(orders, rows):
    feed.require(rows is not None, "нет исполнений", "UNKNOWN")
    feed.require(type(rows) is dict, "формат исполнений")
    reports = {}
    for key, row in rows.items():
        feed.exact(row, ("qty", "price", "fee", "net"))
        feed.integer(row["fee"])
        feed.require(row["net"] is not None, "нет суммы исполнения", "UNKNOWN")
        feed.require(type(row["net"]) is int, "формат суммы исполнения")
        reports[key] = [row["qty"], row["price"]]
    feed.require(fill(orders, reports) == rows, "расхождение сумм исполнения")
    return rows


def _add_fills(holdings, rows, selling):
    for key, row in rows.items():
        qty = row["qty"]
        feed.require(qty <= 0 if selling else qty >= 0, "сторона исполнения")
        left = holdings.get(key, 0) + qty
        feed.require(left >= 0, "продажа сверх остатка")
        if left:
            holdings[key] = left
        else:
            holdings.pop(key, None)


def _balance(step, cash, holdings, marks, claims_total, next_step=None):
    feed.require(holdings.keys() <= marks.keys(), "цены имеющихся позиций", "UNKNOWN")
    held_marks = {key: marks[key] for key in holdings}
    equity = sum(qty * held_marks[key] * feed.CENT for key, qty in holdings.items())
    return {
        "step": step,
        "cash": cash,
        "nav": feed.integer(cash + equity + claims_total, 1),
        "equity": equity,
        "claims_total": claims_total,
        "holdings": holdings,
        "marks": held_marks,
        "next_step": next_step,
    }


def _check_old_claims(close, before, after, credited):
    credits = _field(_field(_field(close, "reply"), "data"), "credits")
    old_claims = before["claims"]
    feed.exact(credits, old_claims)
    remaining = {}
    paid = 0
    for key, amount in old_claims.items():
        event = _field(credits, key)
        feed.require(type(event) is bool, "подтверждение требования")
        if event:
            paid += amount
        else:
            remaining[key] = amount
    retained = {k: after["claims"][k] for k in old_claims.keys() & after["claims"].keys()}
    feed.require(paid == credited and retained == remaining, "погашение и перенос старых требований")


def _close_balance(s, before, holdings, cash, sales_net):
    close = _field(s, "close")
    payments = _field(close, "payments")
    result = _field(close, "result")
    next_book = _field(result, "book")
    after = feed.snapshot(next_book)
    feed.require(
        after["step"] == before["step"] + 1 and next_book["history"][:-1] == s["book"]["history"][1:],
        "перенос истории счета",
    )
    credited = feed.integer(_field(payments, "credited"))
    earned = feed.integer(_field(payments, "earned"))
    _check_old_claims(close, before, after, credited)
    feed.require(feed.integer(_field(payments, "sales_net")) == sales_net, "сумма продаж закрытия")
    feed.require(after["cash"] == cash + credited and after["old"] == holdings, "остатки при закрытии")
    claims_total = sum(after["claims"].values())
    feed.require(after["claims"] == _field(payments, "claims"), "требования закрытия")
    feed.require(
        claims_total == sum(before["claims"].values()) + sales_net + earned - credited,
        "баланс требований",
    )
    feed.require(
        after["nav"] == feed.integer(_field(result, "nav"), 1)
        and feed.integer(_field(result, "residual")) == 0,
        "капитал при закрытии",
    )
    return _balance(
        before["step"], after["cash"], holdings, after["marks"], claims_total, after["step"],
    )


def account(s):
    """Показать актуальные остатки, не читая документы этапов"""
    ctx = feed.snapshot(_field(s, "book"))
    stage = feed.stage(s)
    step, cash, marks = (ctx[k] for k in ("step", "cash", "marks"))
    holdings = ctx["old"].copy()
    claims_total = sum(ctx["claims"].values())
    if stage == "plan":
        return _balance(step, cash, holdings, marks, claims_total)

    model = _field(s, "model")
    feed.require(model in feed.MODELS, "метод")
    choice = _field(_field(s, "choices"), model)
    sales_doc = _field(s, "sales")
    sales = _confirmed(_field(_field(choice, "ticket"), "sells"), _field(sales_doc, "sales"))
    _add_fills(holdings, sales, selling=True)
    sales_net = sum(row["net"] for row in sales.values())
    if stage == "sales":
        return _balance(step, cash, holdings, marks, claims_total + sales_net)

    allowed = _field(_field(sales_doc, "guard"), "buys")
    buys = _confirmed(allowed, _field(_field(s, "buys"), "buys"))
    _add_fills(holdings, buys, selling=False)
    cash += sum(row["net"] for row in buys.values())
    feed.integer(cash)
    if stage == "buys":
        return _balance(step, cash, holdings, marks, claims_total + sales_net)
    return _close_balance(s, ctx, holdings, cash, sales_net)


def _with_gap(report):
    return {**report, "gap": report["nav"] - report["cash"]}


def _stages(s):
    prefix = {key: s[key] for key in ("book", "model", "choices")}
    reports = {"plan": _with_gap(account(prefix))}
    for stage in _STAGES[1:]:
        prefix[stage] = s[stage]
        reports[stage] = _with_gap(account(prefix))
    return reports


def _case(model, mode, work):
    s = feed.closed(model, mode)
    reports = _stages(s)
    final = s["close"]["result"]["book"]
    path = work / f"{model}-{mode}.json"
    save(path, final)
    restored = load(path)
    resumed = _with_gap(account({"book": restored}))
    close = reports["close"]
    feed.require(
        restored == final and resumed == {**close, "step": close["next_step"], "next_step": None},
        "начальный баланс после загрузки",
    )
    return {
        "model": model,
        "mode": mode,
        "stages": reports,
        "cash_to_next_signal": {
            "opening": reports["plan"]["cash"],
            "spent_on_buys": reports["sales"]["cash"] - reports["buys"]["cash"],
            "credited": close["cash"] - reports["buys"]["cash"],
            "next_opening": resumed["cash"],
        },
        "continued_from_file": {
            "account": resumed,
            "claims": restored["claims"],
            "history_first": restored["history"][0]["step"],
            "history_last": restored["history"][-1]["step"],
        },
    }


def _max_gap(cases, stages):
    case, stage = max(
        ((case, stage) for case in cases for stage in stages),
        key=lambda item: item[0]["stages"][item[1]]["gap"],
    )
    r = case["stages"][stage]
    return {
        "model": case["model"], "mode": case["mode"], "stage": stage,
        **{key: r[key] for key in ("step", "cash", "nav", "gap", "equity", "claims_total")},
    }


def _input_example():
    opening = feed.plan("H")["book"]
    claim = f"{opening['step'] - 1}/D/TEST_B"
    cash_usd = "100.123456"
    book = make_book(opening["history"], cash_usd, {"TEST_A": 2}, {claim: "0.000007"})
    r = account({"book": book})
    return {
        "input_cash_usd": cash_usd,
        "input_claim_usd": "0.000007",
        "account": r,
        "cash_usd": _usd(r["cash"]),
        "claims_total_usd": _usd(r["claims_total"]),
        "nav_usd": _usd(r["nav"]),
    }


def study():
    with TemporaryDirectory() as work:
        cases = [_case(m, mode, Path(work)) for m in feed.MODELS for mode in feed.MODES]
    return {
        "unit": "micro_usd",
        "cases": cases,
        "max_gap": _max_gap(cases, _STAGES),
        "max_close_gap": _max_gap(cases, ("close",)),
        "input_example": _input_example(),
    }
