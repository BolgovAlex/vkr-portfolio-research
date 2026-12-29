"""Вымышленный счет на меняющемся составе. Подача отделена от учета"""

import argparse
import csv
import importlib.util
import json
import re
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
P = HERE.parent
CENT = 10_000


def module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def role(owner, name):
    return module(P / "results" / owner / (name + ".py"))


tape = module(P / "fixture.py")
kelly = role("astra", "kelly")
markowitz = role("sol_1", "markowitz")
account = role("sol_2", "account")
rights = role("sol_3", "rights")
execution = role("sol_4", "execution")
MODELS = ("H", "B", "M")
MODES = ("NEXT", "EVEN")


def plan(state, signal, model, mode):
    rule = markowitz if model == "M" else kelly
    return account.plan(
        state, signal, model, mode, rule.target, rights.release, execution.prepare
    )


def post(ticket, later):
    return account.post(ticket, later, execution.settle, rights.accrue)


def usd(micro):
    if micro is None:
        return "UNKNOWN"
    return f"{Decimal(micro) / 1_000_000:,.6f}".replace(",", " ").replace(".", ",")


def custom(signal, cash, positions):
    if cash is not None and not re.fullmatch(r"[0-9]{1,14}(?:[.][0-9]{1,6})?", cash):
        raise ValueError("STOP cash-usd")
    old = {}
    for pair in positions:
        name, _, qty = pair.partition("=")
        if (
            name not in signal["marks"]
            or name in old
            or not re.fullmatch("[1-9][0-9]*", qty)
        ):
            raise ValueError("STOP position " + name)
        old[name] = int(qty)
    return {
        "step": signal["step"] - 1,
        "cash": int(Decimal(cash or "100000") * 1_000_000),
        "old": old,
        "marks": {k: signal["marks"][k] for k in old},
        "claims": {},
    }


def unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("STOP duplicate")
    return result


def decode(raw):
    state = json.loads(raw, object_pairs_hook=unique)
    if (
        not isinstance(state, dict)
        or type(state.get("step")) is not int
        or not -1 <= state["step"] < 600
    ):
        raise ValueError("STOP state")
    return state


def outcome(path, step):
    data = {"step": step, "prices": {}, "units": {}, "close": {}}
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != ["step", "key", "price", "unit", "close"]:
            raise ValueError("STOP outcome/header")
        for r in reader:
            name = r["key"]
            if (
                r["step"] != str(step)
                or name in data["prices"]
                or name not in tape.KEYS
                or None in r
                or None in r.values()
            ):
                raise ValueError("STOP outcome/key")
            for src, dst in (
                ("price", "prices"),
                ("unit", "units"),
                ("close", "close"),
            ):
                data[dst][name] = int(r[src]) if r[src] else None
    return data


def package_lines(ticket, active):
    order = ticket["package"]["orders"]
    for k in sorted(ticket["old"].keys() | ticket["target"].keys()):
        sent, limit = order.get(k, (0, None))
        old = ticket["old"].get(k, 0)
        target = ticket["target"].get(k, 0)
        if k not in active:
            why = "выбытие"
        elif k not in ticket["selected"]:
            why = "вне восьмерки"
        elif old == target:
            why = "удержание"
        elif sent < target - old:
            why = "касса"
        else:
            why = "цель"
        yield {
            "key": k,
            "old": old,
            "target": target,
            "sent": sent,
            "mark": ticket["marks"][k],
            "limit": limit,
            "reason": why,
        }


def print_plan(t, active):
    print(f"TEST | шаг {t['step']} | {t['model']} | {t['mode']} | вымышленные условия")
    print(
        "Оценка, USD",
        usd(t["nav_before"]),
        "| доступно",
        usd(t["opening"]),
        "| в расчетах",
        usd(sum(t["pending"].values())),
    )
    print("Код   Было  Цель  Подано   Цена   Лимит USD   Основание")
    for row in package_lines(t, active):
        limit = f"{row['limit'] / 100:.2f}" if row["limit"] is not None else "-"
        print(
            f"{row['key']} {row['old']:>5} {row['target']:>5} {row['sent']:>+7} {row['mark'] / 100:>7.2f} {limit:>7}       {row['reason']}"
        )
    print("Резерв покупок с комиссией, USD", usd(t["package"]["reserve"]), flush=True)


def print_result(t, later, state, info):
    print("Исполнение | количество | цена, USD | сдвиг от отметки")
    for k in t["package"]["orders"]:
        fill = info["filled"].get(k, 0)
        if fill:
            price = later["prices"][k]
            mark = t["marks"][k]
            bp = (price - mark) * (1 if fill > 0 else -1) * 10000 / mark
            print(
                f"{k} {fill:+d} | {price / 100:.2f} | {bp / 100:+.4f}% ({bp:+.2f} б.п.)"
            )
        else:
            print(k, "отказ по лимиту")
    print(
        "Комиссия",
        usd(info["fee"]),
        "| проскальзывание",
        usd(info["slippage"]),
        "| начислено",
        usd(info["earned"]),
        "| переоценка",
        usd(info["revaluation"]),
    )
    print(
        "Итог, USD",
        usd(info["nav_after"]),
        "| касса",
        usd(state["cash"]),
        "| требования",
        usd(sum(state["claims"].values())),
    )
    print(
        "Позиции",
        ", ".join(f"{k} {n}" for k, n in sorted(state["old"].items())) or "нет",
    )
    if info["status"] == "OK":
        exp = account.exposure(state)
        print(
            "Запас до 80%, USD",
            usd(Decimal(exp["slack80"]) / 10),
            "| до 10%",
            usd(Decimal(exp["slack10"]) / 10),
        )


def main():
    parser = argparse.ArgumentParser(
        description="Счет TEST на меняющемся составе из 500 имен"
    )
    parser.add_argument("--step", type=int, default=1)
    parser.add_argument("--model", choices=MODELS, default="H")
    parser.add_argument("--mode", choices=MODES, default="NEXT")
    parser.add_argument("--at-signal", action="store_true")
    parser.add_argument("--cash-usd")
    parser.add_argument("--position", action="append", default=[])
    parser.add_argument("--state", type=Path)
    parser.add_argument("--save", type=Path)
    parser.add_argument("--outcome", type=Path)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    tape.valid(args.step)
    if args.plan_only and (args.save or args.outcome):
        parser.error("В режиме подачи нет исхода и снимка после исполнения")
    if args.state:
        if args.at_signal or args.cash_usd is not None or args.position:
            parser.error("Объединять снимок и новые начальные суммы нельзя")
        state = decode(args.state.read_text(encoding="utf-8"))
        start = state["step"] + 1
        if start > args.step:
            parser.error("Укажите шаг после снимка")
    else:
        start = args.step if args.at_signal else 0
        state = custom(tape.signal(start), args.cash_usd, args.position)
    for step in range(start, args.step + 1):
        signal = tape.signal(step)
        ticket = plan(state, signal, args.model, args.mode)
        shown = step == args.step
        if shown:
            print_plan(ticket, signal["active"])
            if args.plan_only:
                return
        later = (
            outcome(args.outcome, step)
            if shown and args.outcome
            else tape.outcome(step)
        )
        state, info = post(ticket, later)
        if shown:
            print_result(ticket, later, state, info)
            if args.save:
                with args.save.open("x", encoding="utf-8") as file:
                    print(json.dumps(state, sort_keys=True), file=file)
                if args.outcome and state["old"]:
                    print(
                        "Для продолжения цены закрытия оставшихся позиций должны "
                        "совпасть с отметками следующего сигнала TEST"
                    )
        if info["status"] != "OK":
            raise ValueError(f"UNKNOWN close {step}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
