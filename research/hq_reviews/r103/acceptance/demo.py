"""Учебный пример. Два вымышленных выпуска, сценарии и цены заданы заранее."""

import argparse
import csv
import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHARED = HERE.parent / "shared"
BASE = 100_000_000_000
MARK = (1000, 2000)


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


def tape(name):
    with (SHARED / name).open(encoding="utf-8", newline="") as src:
        for record in csv.DictReader(src):
            yield {
                k: v if k in ("month", "h", "b") else int(v) for k, v in record.items()
            }


def start(cash=BASE, old=(0, 0)):
    return {"cash": cash, "old": old, "sale": 0, "right": 0}


def move(state, signal, later, model):
    target = markowitz.target if model == "M" else kelly.target
    return account.step(
        state,
        signal,
        later,
        model,
        target,
        rights.accrue,
        rights.available,
        execution.fill,
    )


def simulate(model, initial=None, through="2021-12", first="1997-01"):
    state = initial if initial is not None else start()
    for before, after in zip(
        tape("test_signal.csv"), tape("test_later.csv"), strict=True
    ):
        if before["month"] < first:
            continue
        if before["month"] > through:
            break
        new, step = move(state, before, after, model)
        yield state, before, after, step, new
        state = new


def usd(x):
    return f"{'-' if x < 0 else ''}{abs(x) // 1000000},{abs(x) % 1000000:06d}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--month",
        default="1997-01",
        help="Месяц с января 1997 по декабрь 2021 в виде ГГГГ-ММ",
    )
    parser.add_argument("--model", choices=("H", "B", "M"), default="H")
    parser.add_argument(
        "--cash-usd",
        type=int,
        default=100000,
        help="Свободная сумма перед первым решением в целых USD",
    )
    parser.add_argument(
        "--positions",
        type=int,
        nargs=2,
        default=(0, 0),
        metavar=("A", "B"),
        help="Дополнительные стартовые позиции",
    )
    parser.add_argument(
        "--at-signal",
        action="store_true",
        help="Взять введенную кассу и позиции непосредственно перед решением выбранного месяца",
    )
    opts = parser.parse_args()
    if opts.month not in {r["month"] for r in tape("test_signal.csv")}:
        parser.error("нет такого учебного месяца")
    if min(opts.cash_usd, *opts.positions) < 0 or not any(
        (opts.cash_usd, *opts.positions)
    ):
        parser.error("нужны неотрицательные остатки и положительный капитал")
    initial = start(opts.cash_usd * 1_000_000, tuple(opts.positions))
    old, signal, after, step, state = list(
        simulate(
            opts.model, initial, opts.month, opts.month if opts.at_signal else "1997-01"
        )
    )[-1]
    codes = signal["b" if opts.model == "B" else "h"]
    print("Учебный счет", opts.model, opts.month, "| Цены и прогнозы вымышлены")
    print(
        "Переданные остатки на выбранный сигнал"
        if opts.at_signal
        else "Перенос счета с января 1997"
    )
    print("До решения, USD", usd(step["nav_before"]), "доступно", usd(step["opening"]))
    for i, symbol in enumerate("AB"):
        code = codes[i]
        reason = {
            "U": "цель 10%",
            "D": "цель 0%",
            "N": "удержание до 7,5%" if opts.model == "M" else "удержание до 10%",
        }[code]
        submitted = step["submitted"][i]
        trade = step["filled"][i]
        limit = MARK[i] + (1 if submitted > 0 else -1) * (i + 1) if submitted else None
        print(
            f"TEST_{symbol}",
            reason,
            "| было",
            old["old"][i],
            "цель",
            step["target"][i],
            "заявка",
            submitted,
            "исполнено",
            trade,
            "остаток",
            state["old"][i],
        )
        if submitted:
            print(
                "Отметка в центах",
                MARK[i],
                "лимит",
                limit,
                "цена",
                after[f"price_{symbol.lower()}"],
                "вне лимита" if not trade else "в пределах лимита",
            )
            if trade:
                price = after[f"price_{symbol.lower()}"]
                bp = (1 if trade > 0 else -1) * (price - MARK[i]) * 10000 // MARK[i]
                pct = f"{bp / 100:+.2f}%".replace(".", ",") if bp else "0,00%"
                print(
                    "Проскальзывание от отметки",
                    pct,
                    f"({bp} б.п.)",
                    "комиссия, USD",
                    usd(3 * price * abs(trade)),
                )
            else:
                print("Исполнения нет, проскальзывание не определено, комиссия 0 USD")
        if submitted != step["target"][i] - old["old"][i]:
            print("Покупка ограничена доступной кассой")
    print(
        "Резерв покупок, USD",
        usd(step["reserve"]),
        "списано за покупки",
        usd(step["paid"]),
        "всего комиссий",
        usd(step["fee"]),
    )
    print(
        "На конец, USD",
        usd(step["nav_after"]),
        "касса",
        usd(state["cash"]),
        "продажи к расчету",
        usd(state["sale"]),
        "права",
        usd(state["right"]),
    )


if __name__ == "__main__":
    main()
