"""Какие продажи подтвердить и сколько покупок можно оставить в заданной очереди"""

import argparse
import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
R = HERE.parent / "results"
PREVIOUS = HERE.parents[1] / "r106"


def module(name, path):
    spec = spec_from_file_location(name, path)
    mod = module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


d = module("previous", PREVIOUS / "acceptance/decision.py")
confirmations = module("conditions", R / "astra/confirmations.py").confirmations
allocate = module("amounts", R / "sol_1/allocate.py").allocate


def proposed(p, buys):
    rows = {}
    for k, r in p["rows"].items():
        sent = min(0, r["sent"]) + buys.get(k, 0)
        rows[k] = {**r, "sent": sent, "limit": r["limit"] if sent else None}
    return {**p, "rows": rows}


def decide(p):
    original = confirmations(p)
    rules = {}
    for mode in ("I", "II"):
        action = allocate(p, mode)
        if action["status"] == "STOP":
            d.check(
                not d.ok(d.certified(proposed(p, {}), mode)), "проверка без покупок"
            )
            rules[mode] = {"action": action, "risk": None}
            continue
        adjusted = proposed(p, action["buys"])
        risk = d.certified(adjusted, mode)
        d.check(d.ok(risk), "лимиты")
        d.check(d.reserve(p) - d.reserve(adjusted) == action["released"], "резерв")
        rules[mode] = {"action": action, "risk": risk}
    return {"original": original, **rules}


def display(p, report):
    original = report["original"]
    print("Проверка по ценам сигнала до новых прав и переоценки")
    print(
        "Доступные деньги",
        d.amount(p["opening"]),
        "USD, исходный резерв",
        d.amount(d.reserve(p)),
        "USD",
    )
    if original["status"] == "FREE":
        print("Для исходного пакета подтверждений не требуется")
    elif original["status"] == "STOP":
        print("Для всех исходных покупок недостаточно даже полного исполнения продаж")
    else:
        print("Для всех исходных покупок требуется полное исполнение выбранных продаж")
        print("Минимальный набор по числу строк с учетом лимитов")
        for k in original["required"]:
            r = p["rows"][k]
            print(
                k, "| акций", -r["sent"], "| цена от", d.amount(r["limit"], 100), "USD"
            )
    if original["status"] != "STOP":
        print("Запасы при выполнении условия, " + d.render(original))
    for mode, caption in [
        ("I", "без гарантии исполнения продаж"),
        ("II", "при полном исполнении всех продаж"),
    ]:
        print(f"\n{mode}, {caption}")
        out = report[mode]["action"]
        if out["status"] == "STOP":
            print("STOP. Даже снятие всех покупок не гарантирует оба предела")
            continue
        print("Покупка | исходное количество | оставить | лимит, USD")
        for k, r in sorted(p["rows"].items()):
            if r["sent"] > 0:
                print(
                    k,
                    r["sent"],
                    out["buys"].get(k, 0),
                    d.amount(r["limit"], 100),
                    sep=" | ",
                )
        print("Высвобождаемый резерв", d.amount(out["released"]), "USD")
        print("Запасы, " + d.render(report[mode]["risk"]))
    print("\nПродажи остаются в пакете. Выручка недоступна на этом шаге")


def main():
    parser = argparse.ArgumentParser(
        description="Две проверки учебного пакета, без направления на биржу"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--model", choices=list("HBM"))
    group.add_argument("--input", type=Path)
    parser.add_argument("--step", type=int)
    parser.add_argument("--json", action="store_true")
    arg = parser.parse_args()
    if (arg.model is None) != (arg.step is None):
        parser.error("Для примера нужны метод и шаг, для своего JSON только --input")
    if arg.input:
        p = json.loads(
            arg.input.read_text(encoding="utf-8"), object_pairs_hook=d.unique
        )
    else:
        p = d.example(arg.model, arg.step)
    report = decide(p)
    if arg.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        display(p, report)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
