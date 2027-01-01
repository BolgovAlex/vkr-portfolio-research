"""Два хода одного вымышленного счета для защиты"""

import argparse
from fractions import Fraction as Q
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r169 import feed as forecast
from r171.results.sol_2 import account

F, ONE, ZERO = forecast.F, forecast.ONE, forecast.ZERO
NAMES = ("TEST_A", "TEST_B", "TEST_C")
ACTIONS = {
    "WAIT_SALES": "Ждать продажи",
    "SUBMIT": "Можно подать покупку",
    "WAIT_CONFIRMATION": "Ждать подтверждение",
    "WAIT_REMAINDER": "Ждать остаток",
    "WAIT_CREDIT": "Ждать зачисление",
    "COMPLETE": "План завершен",
    "STOP": "Стоп, новых заявок нет",
}


def sample():
    before = (Q("0.045"), ZERO, Q("0.01"))
    held = (before[0], ZERO, ZERO)
    target = (Q("0.085"), Q("0.03"), ZERO)
    cash = (ONE + F) * Q("0.035")
    exiting = ONE - sum(before) - cash
    orders = ((1, Q("0.015")), (0, Q("0.02")))
    plan = account.Plan(before, exiting, held, target, cash, exiting + before[2], (orders, orders))
    paths = {
        "H": ((Q(-1), Q("1.4"), ZERO),),
        "B": ((Q(-1), Q("1.3"), ZERO),),
    }
    return plan, paths


def risk(paths, positions, fee):
    laws = (tuple(forecast.raw_loss(positions, r) for r in paths[k]) for k in ("H", "B"))
    return forecast.risks(*laws)[0]["ROBUST"] + fee


def simple_risk(plan, paths):
    i, size = max(plan.orders[0], key=lambda order: (order[1], -order[0]))
    positions = list(plan.after_sales)
    positions[i] += size
    return NAMES[i], risk(paths, positions, F * (plan.gross_sales + size))


def trace(plan, cancel_remainder=False):
    state = account.initial(plan)
    steps = [("До продаж", state)]
    state = account.confirm_sales(plan, state, plan.gross_sales)
    steps.append(("Продажи подтверждены", state))
    for leg, orders in enumerate(plan.orders):
        if leg == 1 and state.due:
            state = account.credit(plan, state, state.due)
            steps.append(("Выручка зачислена", state))
        for number, (i, _) in enumerate(orders):
            state = account.submit(plan, state)
            key = state.pending.key
            steps.append((f"Подана {NAMES[i]}", state))
            if leg == number == 0:
                state = account.confirm(plan, state, key, Q(1, 2))
                steps.append((f"Исполнена 1/2 {NAMES[i]}", state))
                if cancel_remainder:
                    state = account.cancel(state, key)
                    steps.append(("Остаток отменен", state))
                    if state.due:
                        state = account.credit(plan, state, state.due)
                        steps.append(("Выручка после отмены", state))
                    return steps
            state = account.confirm(plan, state, key, ONE)
            steps.append((f"Исполнена вся {NAMES[i]}", state))
    return steps


def percent(value):
    return f"{100 * float(value):.4f}%"


def show(title, steps, paths):
    print(f"\n{title}")
    titles = (*NAMES, "Касса", "Ожидается", "Комиссия", "ES95")
    print(f'{"Событие":<24}' + " ".join(f"{label:>10}" for label in titles) + "  Следующее действие")
    for event, state in steps:
        values = (*state.positions, state.cash, state.due, state.fee)
        worst = risk(paths, state.positions, state.fee) if state.phase != "SALES" else None
        forecast.require(worst is None or worst <= forecast.BUDGET, "Риск учебного порядка")
        cells = (*map(percent, values), "-" if worst is None else percent(worst))
        print(f"{event:<24}" + " ".join(f"{value:>10}" for value in cells) + f"  {ACTIONS[state.next_action]}")


def main():
    parser = argparse.ArgumentParser(description="Синтетический счет с двумя очередями покупок")
    parser.add_argument("--scenario", choices=("all", "complete", "cancel"), default="all")
    args = parser.parse_args()
    plan, paths = sample()
    paper, loss = simple_risk(plan, paths)
    print("Все суммы в процентах входящего капитала. Цены постоянны")
    print(f"Выбывающая позиция до подтверждения продаж {percent(plan.exiting)}")
    print(f"Если в первом этапе начать с {paper}, ES95 {percent(loss)} при лимите 5%")
    print("В обоих этапах допустим порядок TEST_B, затем TEST_A")
    if args.scenario != "cancel":
        show("Полное исполнение обеих очередей", trace(plan), paths)
    if args.scenario != "complete":
        show("Отмена остатка первой покупки", trace(plan, cancel_remainder=True), paths)


if __name__ == "__main__":
    main()
