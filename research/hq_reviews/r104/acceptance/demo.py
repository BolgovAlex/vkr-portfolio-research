"""Учебный счет на двух вымышленных бумагах, без сетевых обращений"""

import argparse
import csv
import importlib.util
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHARED = HERE.parent / "shared"
BASE = 100_000_000_000


def module(role, name):
    path = HERE.parent / "results" / role / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


kelly = module("astra", "kelly")
markowitz = module("sol_1", "markowitz")
account = module("sol_2", "account")
rights = module("sol_3", "rights")
execution = module("sol_4", "execution")
MODES = ("FLAT", "MOVING", "DELAY")


def rows(mode, part):
    if mode not in MODES:
        raise ValueError("STOP mode")
    path = (
        HERE.parents[1] / "r103" / "shared" / f"test_{part}.csv"
        if mode == "FLAT"
        else SHARED / f"{part}.csv"
    )
    with path.open(encoding="utf-8", newline="") as src:
        for record in csv.DictReader(src):
            row = {
                k: v if k in ("month", "h", "b") else int(v) for k, v in record.items()
            }
            if mode == "FLAT" and part == "later":
                row.update(close_a=1000, close_b=2000)
            yield row


def initial(signal, cash=BASE, old=(0, 0)):
    year, m = map(int, signal["month"].split("-"))
    return {
        "as_of": f"{year - (m == 1):04}-{m - 1 if m > 1 else 12:02}",
        "cash": cash,
        "old": old,
        "marks": (signal["mark_a"], signal["mark_b"]),
        "claims": {},
    }


def plan(state, signal, model, mode):
    if mode not in MODES:
        raise ValueError("STOP mode")
    hold = state["as_of"] + "/B" if mode == "DELAY" else None
    confirmed = tuple(k for k in state["claims"] if k != hold)
    rule = markowitz if model == "M" else kelly
    ticket = account.plan(
        state, signal, model, confirmed, rule.target, rights.release, execution.prepare
    )
    remaining = ticket["opening"]
    for wanted, old, mark, sent in zip(
        ticket["target"],
        ticket["old"],
        ticket["marks"],
        ticket["package"]["submitted"],
        strict=True,
    ):
        if wanted > old:
            cost = (mark + mark // 1000) * 10003
            if sent != min(wanted - old, remaining // cost):
                raise ValueError("STOP package/priority")
            remaining -= cost * sent
    return ticket


def outcome(path):
    fields = ("price_a", "price_b", "unit_a", "unit_b", "close_a", "close_b")
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != ["month", *fields]:
            raise ValueError("STOP outcome/header")
        row = next(reader, None)
        if (
            row is None
            or next(reader, None) is not None
            or None in row
            or None in row.values()
        ):
            raise ValueError("STOP outcome/row")
    for k in fields:
        row[k] = int(row[k]) if row[k] else None
    return row


def post(ticket, later):
    return account.post(ticket, later, execution.settle, rights.accrue)


def usd(micro):
    if micro is None:
        return "UNKNOWN"
    return f"{Decimal(micro) / 1_000_000:,.6f}".replace(",", " ").replace(".", ",")


def describe(ticket, signal):
    p = ticket["package"]
    codes = signal["b" if ticket["model"] == "B" else "h"]
    print(
        f"До исполнения, USD | оценка {usd(ticket['nav_before'])} | доступно {usd(ticket['opening'])} | ожидается {usd(sum(ticket['pending'].values()))}"
    )
    for i, name in enumerate(("TEST_A", "TEST_B")):
        reason = {
            "U": "рост, потолок 10%",
            "D": "снижение, выход",
            "N": "нейтрально, удержание до "
            + ("7,5%" if ticket["model"] == "M" else "10%"),
        }[codes[i]]
        order = p["submitted"][i]
        note = (
            " | ограничение кассы"
            if order < ticket["target"][i] - ticket["old"][i]
            else ""
        )
        limit = usd(10000 * p["limits"][i]) if order else "нет заявки"
        print(
            f"{name} | {reason} | было {ticket['old'][i]}, цель {ticket['target'][i]}, подано {order:+d}{note} | отметка {usd(10000 * ticket['marks'][i])}, лимит {limit}"
        )
    print("Резерв покупок с комиссией, USD", usd(p["reserve"]), flush=True)


def describe_post(ticket, later, state, detail):
    for i, key in enumerate(("a", "b")):
        q = detail["filled"][i]
        mark = ticket["marks"][i]
        price = later["price_" + key]
        summary = "вне лимита" if ticket["package"]["submitted"][i] else "без заявки"
        if q:
            bp = (price - mark) * 10000 / mark * (1 if q > 0 else -1)
            pct = f"{bp / 100:+.4f}% ({bp:+.2f}".replace(".", ",")
            summary = f"цена {usd(price * 10000)} USD, проскальзывание {pct} б.п.)"
        print(
            f"TEST_{key.upper()} | исполнено {q:+d}, стало {state['old'][i]} | {summary}"
        )
    print(
        "Изменения, USD |",
        " | ".join(
            f"{label} {usd(detail[k])}"
            for k, label in (
                ("revaluation", "переоценка"),
                ("earned", "права"),
                ("slippage", "проскальзывание"),
                ("fee", "комиссия"),
            )
        ),
    )
    print(
        f"На конец, USD | оценка {usd(detail['nav_after'])} | касса {usd(state['cash'])} | ожидается {usd(sum(state['claims'].values()))}"
    )


def main():
    parser = argparse.ArgumentParser(
        description="Сигнал и последующий расчет учебного счета TEST"
    )
    parser.add_argument("--model", choices=("H", "B", "M"), default="M")
    parser.add_argument("--mode", choices=MODES, default="MOVING")
    parser.add_argument("--month", default="1997-03")
    parser.add_argument("--cash-usd", type=int)
    parser.add_argument("--positions", nargs=2, type=int)
    parser.add_argument("--at-signal", action="store_true")
    parser.add_argument("--state", type=Path)
    parser.add_argument("--save", type=Path)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--outcome", type=Path)
    args = parser.parse_args()
    if args.state and (args.at_signal or args.cash_usd is not None or args.positions):
        parser.error("Снимок уже содержит кассу и позиции")
    if args.plan_only and (args.save or args.outcome):
        parser.error("Режим подачи не принимает исход и не сохраняет новый счет")
    state = (
        account.load_state(args.state.read_text(encoding="utf-8"))
        if args.state
        else None
    )
    later_rows = None
    for signal in rows(args.mode, "signal"):
        month = signal["month"]
        if (
            args.at_signal
            and month != args.month
            or args.state
            and month <= state["as_of"]
        ):
            continue
        if month > args.month:
            break
        if state is None:
            cash = BASE if args.cash_usd is None else args.cash_usd * 1_000_000
            state = initial(signal, cash, tuple(args.positions or (0, 0)))
        ticket = plan(state, signal, args.model, args.mode)
        if month == args.month:
            print(
                "Учебный счет TEST | цены и сигналы вымышлены |",
                month,
                args.model,
                args.mode,
            )
            describe(ticket, signal)
            if args.plan_only:
                return
        if month == args.month and args.outcome:
            later = outcome(args.outcome)
        else:
            if later_rows is None:
                later_rows = rows(args.mode, "later")
            later = next((r for r in later_rows if r["month"] >= month), None)
        if later is None:
            raise ValueError(f"UNKNOWN {month} later")
        state, detail = post(ticket, later)
        if month == args.month:
            describe_post(ticket, later, state, detail)
            if args.save:
                with args.save.open("x", encoding="utf-8") as out:
                    print(account.save_state(state), file=out)
            if detail["status"] != "OK":
                raise ValueError(f"UNKNOWN {month} close")
            return
    parser.error("Укажите доступный месяц 1997-01 ... 2021-12 после даты снимка")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
