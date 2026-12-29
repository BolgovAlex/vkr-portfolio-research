"""Условный пакет и список продаж до допуска покупок"""

import argparse
import json
import sys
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


def proposed(p, buys):
    rows = {}
    for k, r in p["rows"].items():
        sent = min(0, r["sent"]) + buys.get(k, 0)
        rows[k] = {**r, "sent": sent, "limit": r["limit"] if sent else None}
    return {**p, "rows": rows}


certify = module("consent", R / "astra/certify.py").certify
rules = module("queue", R / "sol_1/allocate.py")


def decide(p, k):
    whole = certify(p, k)
    choice = rules.allocate(p, k)
    d.check(
        (choice["status"] == "FULL") == (whole["status"] != "STOP"), "полная заявка"
    )
    report = {"original": whole, "action": choice, "guarantee": None}
    if choice["status"] == "STOP":
        d.check(certify(proposed(p, {}), k)["status"] == "STOP", "нулевые покупки")
        return report
    adjusted = proposed(p, choice["buys"])
    risk = certify(adjusted, k)
    d.check(d.ok(risk) if risk["status"] != "STOP" else False, "оба лимита")
    d.check(choice["required"] == risk["required"], "выбор продаж")
    d.check(d.reserve(p) - d.reserve(adjusted) == choice["released"], "резерв")
    report["guarantee"] = risk
    return report


def display(p, report):
    a = report["action"]
    print(
        "Касса",
        d.amount(p["opening"]),
        "USD, исходный резерв",
        d.amount(d.reserve(p)),
        "USD",
    )
    print("Пакет с учетом лимитов", a["status"])
    if a["status"] == "STOP":
        print("Даже при нуле покупок нет гарантии обоих лимитов в заданном бюджете")
        return
    print("Продажа | количество | лимит, USD | дождаться полного исполнения")
    for k, r in sorted(p["rows"].items()):
        if r["sent"] < 0:
            print(
                k,
                -r["sent"],
                d.amount(r["limit"], 100),
                "да" if k in a["required"] else "нет",
                sep=" | ",
            )
    if a["required"]:
        print("Покупки разрешены только после подтверждения всех указанных продаж")
    print("Покупка | исходно | разрешено | лимит, USD")
    for k, r in sorted(p["rows"].items()):
        if r["sent"] > 0:
            print(
                k, r["sent"], a["buys"].get(k, 0), d.amount(r["limit"], 100), sep=" | "
            )
    print("Разрешено акций к покупке", a["keep"])
    print(
        "Резерв покупок",
        d.amount(d.reserve(p) - a["released"]),
        "USD, высвобождается",
        d.amount(a["released"]),
        "USD",
    )
    print("Худшие запасы по отметкам сигнала,", d.render(report["guarantee"]))
    print("Выручка недоступна на этом шаге. Исполнение и новые цены неизвестны")


def main():
    parser = argparse.ArgumentParser(
        description="Условие для покупки, без направления на биржу"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--model", choices=list("HBM"))
    group.add_argument("--input", type=Path)
    parser.add_argument("--step", type=int)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--budget",
        required=True,
        help="Неотрицательное целое число строк продаж или ALL",
    )
    arg = parser.parse_args()
    if (arg.model is None) != (arg.step is None):
        parser.error("Для примера нужны метод и шаг, для своего JSON только --input")
    if arg.input:
        p = json.loads(
            arg.input.read_text(encoding="utf-8"), object_pairs_hook=d.unique
        )
    else:
        p = d.example(arg.model, arg.step)
    k = sys.maxsize if arg.budget == "ALL" else int(arg.budget)
    report = decide(p, k)
    if arg.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        display(p, report)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
