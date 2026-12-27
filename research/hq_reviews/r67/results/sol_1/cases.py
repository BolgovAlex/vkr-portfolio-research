"""Локальные испытания решения и одного закрытия на общем искусственном примере"""

from copy import deepcopy
from pathlib import Path
from typing import Any

from adapter import load_module, process


CONTROL_CASE = Path(__file__).resolve().parents[2] / "control_case.py"
CENT_MICRO = 10_000
MICRO = 1_000_000


def closed_account(model, signal, payload, stock, cash, unsettled=()):
    held_marks = {sid: payload["marks_cents"][sid] for sid in stock}
    equity = sum(stock[sid] * held_marks[sid] * CENT_MICRO for sid in stock)
    pending = sum(item["amount_micro"] for item in unsettled)
    return dict(model=model, date=signal, stock=dict(stock), marks_cents=held_marks, cash_micro=cash,
                unsettled=list(unsettled), rights=[], nav_micro=equity + cash + pending)


def decision(signal, payload, account) -> dict[str, Any]:
    return dict(op="decision", model=account["model"], signal=signal, account=deepcopy(account), **deepcopy(payload))


def accepted(answer, key):
    if answer["status"] != "OK":
        raise ValueError(f"{key} - {answer}")
    return answer


def force_price(prices, sid, cents):
    """Точное изменение двух строк только в искусственном будущем закрытии"""
    if not sid.startswith("SYN.") or any(not row["security_id"].startswith("SYN.")
                                        for rows in (prices["closes"], prices["execution"]) for row in rows):
        raise ValueError("изменение цены допустимо только в искусственном примере")
    text = f"{cents // 100}.{cents % 100:02d}"
    for table in ("closes", "execution"):
        row, = [item for item in prices[table] if item["security_id"] == sid]
        row.update(source_close_usd=text, admissible_close_usd=text)


def roundtrip(example, request, close, rights, advance, sid, date, close_override=None) -> dict[str, Any]:
    """До запроса будущих данных проверяется подача из своего счета"""
    package = process(request)
    if package["status"] != "OK":
        return dict(decision=package, future_requested=False)
    actions, prices, pair = example.inputs(request["signal"], date)
    if pair is not None:
        raise ValueError("ожидается обычная искусственная сессия")
    if close_override is not None:
        force_price(prices, sid, close_override)
    base = dict(model=request["model"], signal=request["signal"], date=date, days=example.days,
                account=deepcopy(request["account"]))
    market = close(dict(op="close", **base, orders=package["orders"], **prices))
    income = rights(dict(op="rights", **base, **actions))
    if market["status"] != "OK" or income["status"] != "OK":
        return dict(decision=package, future_requested=True, market=market, income=income)
    following = advance(dict(op="advance", **base, orders=package["orders"], market=market, income=income))
    return dict(decision=package, future_requested=True, market=market, income=income, advance=following)


def buy_totals(answer):
    orders = [row for row in answer["orders"] if row["change"] > 0]
    return dict(buy_orders=len(orders), buy_shares=sum(row["change"] for row in orders),
                reserve_micro=answer["reserve_micro"], raw_reserve_micro=answer["evidence"]["reserve_before_cash_cut_micro"],
                buy_cash_factor=answer["evidence"]["buy_cash_factor"])


def artificial_cases() -> dict[str, Any]:
    source = load_module("r67_control_case_sol1", CONTROL_CASE)
    example = source.Example()
    close, rights, advance = (source.practice.kernel(role) for role in ("sol_4", "sol_3", "sol_2"))
    first, second, third = example.windows[:3]
    signal, day = second["signal"], second["days"][0]
    before = example.at_signal(first["signal"])
    payload = example.at_signal(signal)
    old, = [row["security_id"] for row in before["universe"] if row["ordinal"] == "16"]
    current = {row["security_id"] for row in payload["universe"] if row["active"] == "1"}
    if old in current:
        raise ValueError("в ожидаемом искусственном окне выпуск должен выбыть")
    stock = {old: 80}
    cash = 50_000 * MICRO
    starting = closed_account("E", signal, payload, stock, cash)
    request = decision(signal, payload, starting)
    raw = accepted(process(request), "исходный пакет")
    sell_order, = [row for row in raw["orders"] if row["security_id"] == old and row["required_exit"]]
    limit = sell_order["limit_cents"]
    sold = roundtrip(example, request, close, rights, advance, old, day)
    refused = roundtrip(example, request, close, rights, advance, old, day, close_override=limit - 1)
    no_mark_request = deepcopy(request)
    del no_mark_request["marks_cents"][old]
    no_mark = roundtrip(example, no_mark_request, close, rights, advance, old, day)
    conflicting = deepcopy(request)
    conflicting["marks_cents"][old] += 1
    conflict_answer = process(conflicting)
    end_sold = accepted(sold["advance"], "счет после принятого выхода")
    end_refused = accepted(refused["advance"], "счет после непринятого выхода")
    proceeds, = [item for item in end_sold["account"]["unsettled"] if item["security_id"] == old]
    accepted_fill, = [row for row in sold["market"]["fills"] if row["security_id"] == old]
    denied_fill, = [row for row in refused["market"]["fills"] if row["security_id"] == old]

    initial_c = closed_account("C", signal, payload, {}, 100_000 * MICRO)
    idle_payload = deepcopy(payload)
    del idle_payload["marks_cents"][old]
    idle_request = decision(signal, idle_payload, initial_c)
    idle = accepted(process(idle_request), "денежный счет без невостребованной отметки")
    unheld_request = decision(signal, idle_payload, closed_account("E", signal, payload, {}, cash))
    unheld = accepted(process(unheld_request), "равнодолевой счет без невостребованной отметки")

    # Две переоценки одного прежнего количества, остальные отметки и касса совпадают
    higher = deepcopy(payload)
    higher["marks_cents"][old] += 3_000
    higher_request = decision(signal, higher, closed_account("E", signal, higher, stock, cash))
    higher_answer = accepted(process(higher_request), "искусственная переоценка старой позиции")
    higher_sell, = [row for row in higher_answer["orders"] if row["security_id"] == old and row["required_exit"]]
    sid = next(sid for sid in sorted(current)
               if raw["targets"][sid]["shares"] != higher_answer["targets"][sid]["shares"])
    ordinary_before = next((order["change"] for order in raw["orders"] if order["security_id"] == sid), 0)
    ordinary_after = next((order["change"] for order in higher_answer["orders"] if order["security_id"] == sid), 0)
    marked = dict(
        security_id=old, shares_before=stock[old],
        original_mark_cents=payload["marks_cents"][old], revised_mark_cents=higher["marks_cents"][old],
        original_limit_cents=limit, revised_limit_cents=higher_sell["limit_cents"],
        original_reserve_micro=raw["reserve_micro"], revised_reserve_micro=higher_answer["reserve_micro"],
        other_security_id=sid, original_target_shares=raw["targets"][sid]["shares"],
        revised_target_shares=higher_answer["targets"][sid]["shares"], original_order_shares=ordinary_before,
        revised_order_shares=ordinary_after,
    )

    # Отдельные снимки следующего сигнала, в которых меняется только доступность одной выручки
    later = third["signal"]
    later_input = example.at_signal(later)
    stable = {row["security_id"]: 12 for row in later_input["universe"] if row["ordinal"] == "1"}
    base_cash = 400 * MICRO
    later_release = third["days"][0]
    if not proceeds["release"] <= later < later_release:
        raise ValueError("сроки должны находиться по разные стороны сигнала")
    slow_pending = {**proceeds, "release": later_release}
    short_account = closed_account("E", later, later_input, stable, base_cash + proceeds["amount_micro"])
    long_account = closed_account("E", later, later_input, stable, base_cash, [slow_pending])
    settlement, money_cases = [], []
    for name, release, state in (
        ("BEFORE_SIGNAL", proceeds["release"], short_account),
        ("AFTER_SIGNAL", later_release, long_account),
    ):
        money_request = decision(later, later_input, state)
        result = accepted(process(money_request), name)
        money_cases.append(dict(case=name, request=money_request, response=result))
        settlement.append(dict(
            case=name, signal=later, release=release, proceeds_micro=proceeds["amount_micro"], cash_micro=state["cash_micro"],
            unsettled_micro=sum(row["amount_micro"] for row in state["unsettled"]), nav_micro=state["nav_micro"],
            capital_ratio=result["evidence"]["capital_ratio"], **buy_totals(result),
        ))
    variants = [
        dict(case="PASS_LIMIT", decision_status=sold["decision"]["status"], price_check="PASS",
             close_cents=accepted_fill["price_cents"], sell_limit_cents=limit, fill_shares=accepted_fill["filled"],
             unsettled_micro=proceeds["amount_micro"], old_shares_after=end_sold["account"]["stock"].get(old, 0),
             unfilled_exits=bool(end_sold["unfilled_exits"]), future_requested=sold["future_requested"]),
        dict(case="REFUSE_LIMIT", decision_status=refused["decision"]["status"], price_check="FAIL",
             close_cents=denied_fill["price_cents"], sell_limit_cents=limit, fill_shares=denied_fill["filled"],
             unsettled_micro=sum(item["amount_micro"] for item in end_refused["account"]["unsettled"]),
             old_shares_after=end_refused["account"]["stock"][old],
             unfilled_exits=bool(end_refused["unfilled_exits"]), future_requested=refused["future_requested"]),
        dict(case="MISSING_SIGNAL_MARK", decision_status=no_mark["decision"]["status"], price_check="UNKNOWN",
             close_cents=None, sell_limit_cents=None, fill_shares=None, unsettled_micro=None, old_shares_after=None,
             unfilled_exits=None, future_requested=no_mark["future_requested"]),
    ]
    return dict(
        scope="SYNTHETIC_ONLY", signal=signal, execution=day, old=old,
        cases=[
            dict(case="PASS_LIMIT", request=request, response=sold),
            dict(case="REFUSE_LIMIT", request=request, response=refused),
            dict(case="MISSING_SIGNAL_MARK", request=no_mark_request, response=no_mark),
            dict(case="CONFLICTING_SIGNAL_MARK", request=conflicting, response=conflict_answer),
            dict(case="C_UNUSED_MARK", request=idle_request, response=idle),
            dict(case="E_UNUSED_MARK", request=unheld_request, response=unheld),
            dict(case="HIGHER_OLD_MARK", request=higher_request, response=higher_answer),
            *money_cases,
        ],
        variants=variants, marked=marked, settlement=settlement,
    )
