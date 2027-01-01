"""Подтвержденное закрытие и перенос счета TEST-184"""

from copy import deepcopy
from itertools import chain
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from r184 import feed


_FILL_FIELDS = ("qty", "price", "fee", "net")
_PAYMENT_FIELDS = ("claims", "credited", "earned", "sales_net")


def _signed(value):
    feed.require(value is not None, "нет целого числа", "UNKNOWN")
    feed.require(type(value) is int, "формат целого")
    return value


def _trade(qty, price):
    if not qty:
        return {"qty": 0, "price": None, "fee": 0, "net": 0}
    fee = feed.FEE_BP * abs(qty) * price
    return {"qty": qty, "price": price, "fee": fee, "net": -feed.CENT * qty * price - fee}


def _check_fills(fills, marks, selling):
    feed.require(fills is not None, "нет ответов об исполнении", "UNKNOWN")
    feed.require(type(fills) is dict, "формат исполнений")
    for key, row in fills.items():
        feed.require(isinstance(key, str) and feed.ISSUE.fullmatch(key), "выпуск TEST")
        feed.require(key in marks, "отметка выпуска на сигнале", "UNKNOWN")
        feed.exact(row, _FILL_FIELDS)
        qty = _signed(row["qty"])
        feed.require(qty <= 0 if selling else qty >= 0, "знак исполнения")
        if qty:
            feed.integer(row["price"], 1)
        else:
            feed.require(row["price"] is None, "цена при нулевом исполнении")
        feed.integer(row["fee"])
        _signed(row["net"])
        feed.require(row == _trade(qty, row["price"]), "суммы исполнения")


def _positions(old, sales, buys):
    positions = old.copy()
    for key, row in sales.items():
        left = positions.get(key, 0) + row["qty"]
        feed.require(left >= 0, "продажа сверх остатка")
        positions[key] = left
    for key, row in buys.items():
        positions[key] = positions.get(key, 0) + row["qty"]
    return {key: qty for key, qty in positions.items() if qty}


def _check_payments(ctx, sales, payments):
    old_claims = ctx["claims"]
    claims = payments["claims"]
    credited = sum(v for k, v in old_claims.items() if k not in claims)
    feed.require(credited == payments["credited"], "погашение старых требований")
    for key in old_claims.keys() & claims.keys():
        feed.require(claims[key] == old_claims[key], "сумма перенесенного требования")

    new_sales = {}
    earned = 0
    for key in claims.keys() - old_claims.keys():
        step, kind, issue = key.split("/")
        feed.require(step == str(ctx["step"]), "дата нового требования")
        if kind == "S":
            new_sales[issue] = claims[key]
        else:
            qty = ctx["old"].get(issue, 0)
            feed.require(qty > 0 and claims[key] % qty == 0, "дивидендное право по входящему остатку")
            earned += claims[key]

    expected_sales = {k: row["net"] for k, row in sales.items() if row["qty"]}
    feed.require(new_sales == expected_sales, "требования по исполненным продажам")
    feed.require(sum(new_sales.values()) == payments["sales_net"], "итог выручки по продажам")
    feed.require(earned == payments["earned"], "итог дивидендных прав")


def _costs(marks, sales, buys):
    fees = slippage = 0
    for key, row in chain(sales.items(), buys.items()):
        fees += row["fee"]
        if row["qty"]:
            slippage += row["qty"] * (row["price"] - marks[key]) * feed.CENT
    return fees, slippage


def _breaches(positions, marks, nav):
    values = [qty * marks[key] * feed.CENT for key, qty in positions.items()]
    return {
        "breach80": 10 * sum(values) > 8 * nav,
        "breach10": 10 * max(values, default=0) > nav,
    }


def finish(book, sales, buys, payments, next_bar):
    """Провести подтвержденный шаг и вернуть новый счет при нулевой невязке"""
    ctx = feed.snapshot(book)
    t = ctx["step"]
    marks = ctx["marks"]
    _check_fills(sales, marks, selling=True)
    _check_fills(buys, marks, selling=False)
    positions = _positions(ctx["old"], sales, buys)
    cash_after_buys = ctx["cash"] + sum(row["net"] for row in buys.values())
    feed.require(cash_after_buys >= 0, "покупки превышают входящую кассу")
    feed.exact(payments, _PAYMENT_FIELDS)
    for key in ("credited", "earned", "sales_net"):
        feed.integer(payments[key])
    feed.check_bar(next_bar, t + 1, marks)
    next_marks = next_bar["marks"]
    cash = cash_after_buys + payments["credited"]
    claims = payments["claims"]
    nav = feed.check_state(t + 1, cash, positions, claims, next_marks)
    _check_payments(ctx, sales, payments)

    fees, slippage = _costs(marks, sales, buys)
    repricing = sum(qty * (next_marks[key] - marks[key]) * feed.CENT for key, qty in positions.items())
    residual = nav - ctx["nav"] + fees + slippage - payments["earned"] - repricing
    feed.require(residual == 0, "денежная невязка")
    next_book = {
        "schema": feed.VERSION,
        "step": t + 1,
        "cash": cash,
        "old": positions,
        "claims": claims.copy(),
        "history": deepcopy([*book["history"][1:], next_bar]),
    }
    return {
        "book": next_book,
        "nav": nav,
        "fees": fees,
        "slippage": slippage,
        "repricing": repricing,
        "residual": residual,
        **_breaches(positions, next_marks, nav),
    }


def _path(path):
    feed.require(path is not None, "нет пути к счету", "UNKNOWN")
    try:
        target = Path(path)
    except (TypeError, ValueError):
        raise ValueError("STOP формат пути к счету") from None
    feed.require("\0" not in str(target), "формат пути к счету")
    return target


def save(path, book):
    """Записать проверенный счет в новый файл без перезаписи"""
    target = _path(path)
    feed.snapshot(book)
    payload = json.dumps(book, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, delete_on_close=False,
        ) as pending:
            pending.write(payload)
            pending.flush()
            os.fsync(pending.fileno())
            os.link(pending.name, target)
    except FileExistsError:
        raise ValueError("STOP файл счета уже существует") from None
    except OSError:
        raise ValueError("STOP запись счета") from None


def load(path):
    """Прочитать файл счета и проверить состояние и окно истории"""
    book = feed.read(_path(path))
    feed.snapshot(book)
    return book


def _brief(result):
    b = result["book"]
    return {
        **{key: value for key, value in result.items() if key != "book"},
        "step": b["step"],
        "cash": b["cash"],
        "old": b["old"],
        "claims": b["claims"],
        "claims_total": sum(b["claims"].values()),
        "history_first": b["history"][0]["step"],
        "history_last": b["history"][-1]["step"],
    }


def study():
    book = feed.initial()
    ctx = feed.snapshot(book)
    ex = feed.example()
    sales = ex["sales"]
    full_buys = {key: _trade(qty, price) for key, (qty, price) in ex["ticket"]["buys"].items()}
    full_positions = _positions(ctx["old"], sales, full_buys)
    reserve = -sum(row["net"] for row in full_buys.values())
    signal_fees, signal_slippage = _costs(ctx["marks"], sales, full_buys)
    signal_nav = ctx["nav"] - signal_fees - signal_slippage
    signal_risk = _breaches(full_positions, ctx["marks"], signal_nav)

    end = feed.closing()
    feed.require(end["step"] == ctx["step"], "шаг документа закрытия")
    payments = ex["payments"]
    first = finish(book, sales, ex["buys"], payments, end["next"])
    full = finish(book, sales, full_buys, payments, end["next"])
    unpaid = {
        **payments, "credited": 0,
        "claims": payments["claims"] | ctx["claims"],
    }
    carried = finish(book, sales, ex["buys"], unpaid, end["next"])

    with TemporaryDirectory() as work:
        path = Path(work) / "account.json"
        save(path, first["book"])
        restored = load(path)
    feed.require(restored == first["book"], "сохранение счета")
    # На втором вымышленном шаге явно подтверждена только прежняя продажа TEST_A
    collected = f"{ctx['step']}/S/TEST_A"
    remaining = restored["claims"].copy()
    credit = remaining.pop(collected)
    second_payments = {"claims": remaining, "credited": credit, "earned": 0, "sales_net": 0}
    next_bar = {**restored["history"][-1], "step": restored["step"] + 1}
    continued = finish(restored, {}, {}, second_payments, next_bar)
    return {
        "unit": "micro_usd",
        "opening": {"step": ctx["step"], "nav": ctx["nav"], "cash": ctx["cash"]},
        "partial": {**_brief(first), "credited": payments["credited"], "earned": payments["earned"],
                    "sales_net": payments["sales_net"]},
        "unpaid": {
            **_brief(carried),
            "nav_delta_vs_partial": carried["nav"] - first["nav"],
            "cash_delta_vs_partial": carried["book"]["cash"] - first["book"]["cash"],
        },
        "full_purchase": {
            "at_signal": {
                "nav": signal_nav, "reserve": reserve, "cash_sufficient": reserve <= ctx["cash"],
                **signal_risk,
            },
            "at_close": _brief(full),
        },
        "continued_from_file": {**_brief(continued), "paid_claim": collected, "credited": credit},
    }
