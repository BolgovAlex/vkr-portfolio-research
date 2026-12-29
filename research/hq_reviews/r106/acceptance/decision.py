"""Проверка лимитов до исполнения, без обращения к результатам R105"""

import argparse
import csv
import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
INBOX = ROOT / "shared"


def load(role, name):
    spec = spec_from_file_location(name, ROOT / "results" / role / (name + ".py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, name)


guard = load("astra", "guard")
prefix = load("sol_1", "prefix")
position = load("sol_2", "position")


def check(ok, why):
    if not ok:
        raise ValueError(f"STOP {why}")


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def example(model, t):
    meta = [
        r
        for r in read(INBOX / "packages.csv")
        if r["model"] == model and r["step"] == str(t)
    ]
    check(len(meta) == 1, "состояние")
    rows = [
        r
        for r in read(INBOX / "signals.csv")
        if r["model"] == model and r["step"] == str(t)
    ]
    return problem(meta[0], rows)


def problem(meta, rows):
    p = {"nav": int(meta["nav"]), "opening": int(meta["opening"]), "rows": {}}
    for r in rows:
        k = r["key"]
        check(
            k not in p["rows"] and all(meta[c] == r[c] for c in ("model", "step")),
            "ключ",
        )
        p["rows"][k] = {
            c: int(r[c]) if r[c] else None for c in ("old", "sent", "mark", "limit")
        }
    return p


def prices(p, fill):
    return {k: p["rows"][k]["limit"] for k in fill}


def reserve(p):
    return sum(
        r["sent"] * r["limit"] * 10003 for r in p["rows"].values() if r["sent"] > 0
    )


def certified(p, mode):
    result = guard(p, mode)
    for name in ("80", "10"):
        fill = result["fill" + name]
        if mode == "II":
            check(
                all(
                    fill.get(k) == r["sent"]
                    for k, r in p["rows"].items()
                    if r["sent"] < 0
                ),
                "продажи",
            )
        observed = position(p, fill, prices(p, fill))
        check(observed["s" + name] == result["s" + name], "край " + name)
        if name == "10":
            check(observed["issue"] == result["issue"], "выпуск")
    return result


def ok(g):
    return min(g["s80"], g["s10"]) >= 0


def truncate(p, n):
    rows = {}
    for k, r in sorted(p["rows"].items()):
        v = r["sent"]
        if v > 0:
            v = min(v, n)
            n -= v
        rows[k] = {**r, "sent": v, "limit": r["limit"] if v else None}
    check(n == 0, "длина очереди")
    return {**p, "rows": rows}


def decide(p, mode):
    full = certified(p, mode)
    action = prefix(p, mode)
    check(ok(full) == (action["status"] == "FULL"), "исходный пакет")
    report = {
        "mode": mode,
        "full": full,
        "action": action,
        "limit": None,
        "failure": None,
    }
    if action["status"] == "STOP":
        zero = certified(truncate(p, 0), mode)
        check(not ok(zero), "нулевые покупки")
        return {**report, "failure": zero}
    n = action["keep"]
    left = truncate(p, n)
    buys = {k: r["sent"] for k, r in left["rows"].items() if r["sent"] > 0}
    check(
        buys == action["buys"] and reserve(p) - reserve(left) == action["released"],
        "резерв",
    )
    accepted = full if action["status"] == "FULL" else certified(left, mode)
    check(ok(accepted), "сокращение")
    report["limit"] = accepted
    if action["status"] == "CUT":
        edge = certified(truncate(p, n + 1), mode)
        check(not ok(edge), "граничная акция")
        report["failure"] = edge
    return report


def amount(v, unit=1000000):
    return (
        ("-" if v < 0 else "")
        + str(abs(v) // unit)
        + ","
        + str(unit + abs(v) % unit)[1:]
    )


def render(g):
    return f"80% {amount(g['s80'], 10000000)} USD, 10% {amount(g['s10'], 10000000)} USD ({g['issue']})"


def display(p, report):
    mode = report["mode"]
    action = report["action"]
    print(
        "I. Возможны частичное исполнение и отказ по каждой продаже"
        if mode == "I"
        else "II. Только если подтверждено полное исполнение всех продаж"
    )
    print("Худшие запасы исходной заявки, " + render(report["full"]))
    if action["status"] == "STOP":
        print("STOP. Оба предела нельзя гарантировать даже без покупок")
        print("При снятии всех покупок, " + render(report["failure"]))
        return
    print(
        f"{action['status']}. Акций к покупке {action['keep']}, высвобождаемый резерв {amount(action['released'])} USD"
    )
    print("Ключ | подано | оставить | лимит, USD")
    for k, r in sorted(p["rows"].items()):
        if r["sent"]:
            print(
                k,
                r["sent"],
                action["buys"].get(k, min(0, r["sent"])),
                amount(r["limit"], 100),
                sep=" | ",
            )
    print("После ограничения, " + render(report["limit"]))
    if report["failure"]:
        print("При добавлении одной акции, " + render(report["failure"]))


def unique(pairs):
    fields = dict(pairs)
    check(len(fields) == len(pairs), "повтор поля в JSON")
    return fields


def main():
    parser = argparse.ArgumentParser(
        description="Проверить заявки по отметкам сигнала без исполнения сделок"
    )
    select = parser.add_mutually_exclusive_group(required=True)
    select.add_argument("--model", choices=list("HBM"))
    select.add_argument("--input", type=Path)
    parser.add_argument("--step", type=int)
    parser.add_argument("--mode", choices=["I", "II"])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if (args.model is None) != (args.step is None):
        parser.error("Для примера нужны и метод, и шаг, для своего JSON только --input")
    if args.input:
        p = json.loads(args.input.read_text(encoding="utf-8"), object_pairs_hook=unique)
    else:
        p = example(args.model, args.step)
    output = [decide(p, mode) for mode in ([args.mode] if args.mode else ["I", "II"])]
    if args.json:
        print(json.dumps(output, sort_keys=True, ensure_ascii=False))
    else:
        print("Расчет по сигнальным ценам без новых выплат и переоценки")
        for r in output:
            display(p, r)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
