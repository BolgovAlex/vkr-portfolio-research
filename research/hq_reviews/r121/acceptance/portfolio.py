"""Восстановление счета на закрытие из сохраненных операций, без выбора новых сделок"""

import argparse
import csv
import importlib.util
import json
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "shared"
ROLES = ROOT / "results"
CLOCK = {
    "calendar": "date",
    "submitted": "signal",
    "outcomes": "execution",
    "marks": "date",
    "entries": "date",
    "accruals": "origin",
    "settlements": "date",
}


def module(name, file):
    spec = importlib.util.spec_from_file_location("r121_" + name, file)
    obj = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = obj
    spec.loader.exec_module(obj)
    return obj


income = module("income", ROOT / "income.py")
weights, limits, books, documents, execution = (
    module(r, ROLES / r / "api.py") for r in ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
)


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def slot(table, row):
    if table == "patches":
        return "*", row["case_id"].split("|")[1]
    return row["model"], row[CLOCK[table]]


def byte_index(root, tables, dest):
    """Однократная подготовка адресов записей статического CSV до запуска счета"""
    with dest.open("w", encoding="ascii", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["table", "model", "day", "start", "length"])
        for table in tables:
            with (root / (table + ".csv")).open("rb") as f:
                columns = next(csv.reader([f.readline().decode("utf-8")]))
                previous = None
                while raw := f.readline():
                    fields = next(csv.reader([raw.decode("utf-8")], strict=True))
                    book, when = slot(table, dict(zip(columns, fields, strict=True)))
                    if previous and (book, when) == previous[:2]:
                        previous[3] += len(raw)
                    else:
                        if previous:
                            writer.writerow([table, *previous])
                        previous = [book, when, f.tell() - len(raw), len(raw)]
                if previous:
                    writer.writerow([table, *previous])


def prefix(root, table, model, asof, ranges):
    result = []
    owner = "*" if table == "patches" else model
    with (root / (table + ".csv")).open("rb", buffering=0) as f:
        header = f.readline().decode("utf-8")
        for r in ranges:
            if r["table"] != table or r["model"] != owner or r["day"] > asof:
                continue
            f.seek(int(r["start"]))
            chunk = f.read(int(r["length"]))
            if len(chunk) != int(r["length"]):
                raise ValueError(f"{table} - неполный срез")
            for row in csv.DictReader([header, *chunk.decode("utf-8").splitlines()]):
                if slot(table, row) != (owner, r["day"]):
                    raise ValueError(f"{table} - нарушен индекс")
                result.append(row)
    return result


def inputs(model, asof, mode, root=SHARED):
    """После отбора по часам событий в расчет поступает только физический префикс"""
    if model not in ("H", "B", "M") or mode not in ("documented", "recorded"):
        raise ValueError("Неизвестная книга или версия")
    if date.fromisoformat(asof).isoformat() != asof:
        raise ValueError("Дата нужна в формате ГГГГ-ММ-ДД")
    result = {}
    ranges = read((Path(__file__).parent if root == SHARED else root) / "offsets.csv")
    sources = ("accruals", "settlements") if mode == "documented" else ("entries",)
    for name in ("calendar", "submitted", "outcomes", "marks", *sources):
        result[name] = prefix(root, name, model, asof, ranges)
    if not any(r["date"] == asof for r in result["calendar"]):
        raise ValueError(f"{model} {asof} - нет закрытия в календаре")
    if mode == "documented":
        result["patches"] = prefix(root, "patches", model, asof, ranges)
    return result


def events(data, mode):
    """Формируем открытия и погашения по ключу, без вывода ставки из результата"""
    facts = defaultdict(list)
    if mode == "recorded":
        flows = income.recorded(data["calendar"], data["entries"])
        for r in data["entries"]:
            facts[r["date"]].append((r["kind"], r["issue"], r["origin"], int(r["amount_micro"])))
    else:
        p = data["patches"]
        evidence = json.loads((ROLES / "sol_3/evidence.json").read_text(encoding="utf-8"))
        if evidence:
            raise ValueError("Новые свидетельства требуют допуска вне фиксированной ревизии")
        patches = documents.terms(p, evidence)
        flows, keys = income.documented(data["calendar"], data["accruals"], data["settlements"], patches)
        for k in keys:
            facts[k["origin"]].append(("earned", k["issue"], k["origin"], k["accrued_micro"]))
            if k["settlement_date"]:
                facts[k["settlement_date"]].append(("paid", k["issue"], k["origin"], k["posted_micro"]))
    return flows, facts


def update(claims, records, state):
    for kind, issue, origin, value in sorted(records):
        key = issue, origin
        if value is not None and value != int(value):
            raise ValueError(f"Дробная миллионная доля {key}")
        amount = None if value is None else int(value)
        if kind == "earned":
            if key in claims:
                raise ValueError(f"Повтор права {key}")
            claims[key] = {
                "issue": issue,
                "origin": origin,
                "amount_micro": amount,
                "unverified_payment": False,
            }
        elif amount is None:
            # Непроверенные начисление и погашение относятся к одному праву
            claims[key]["unverified_payment"] = True
        elif claims.pop(key)["amount_micro"] != amount:
            raise ValueError(f"Сумма выплаты {key}")
    known = sum(v["amount_micro"] for v in claims.values() if v["amount_micro"] is not None)
    if known != state["known_rights_micro"]:
        raise ValueError(f"Остаток требований {state['date']}")
    return [dict(v) for _, v in sorted(claims.items()) if v["amount_micro"] != 0]


def history(model, asof, mode="documented", root=SHARED):
    data = inputs(model, asof, mode, root)
    transfers = execution.transfers(data["submitted"], data["outcomes"], asof=asof)
    flows, events_by_day = events(data, mode)
    states = books.account(data["calendar"], transfers, data["marks"], flows)
    marks = defaultdict(list)
    orders = defaultdict(list)
    prior = defaultdict(list)
    for row in data["marks"]:
        marks[row["date"]].append(row)
    for row in data["submitted"]:
        orders[row["signal"]].append(row)
    for row in data.get("accruals", []):
        prior[row["origin"]].append(row)
    claims = {}
    for state in states:
        day = state["date"]
        for key in prior[day]:
            if int(key["prior"]) != state["prior_positions"].get(key["issue"], 0):
                raise ValueError(f"Количество до торгов {model}/{day}/{key['issue']}")
        state["open_rights"] = update(claims, events_by_day[day], state)
        state["mode"] = mode
        state["basis"] = None if state["unknown_mark_issues"] else weights.basis(state, marks[day])
        state["orders"] = orders[day]
        state["packet"] = limits.packet(state, orders[day]) if orders[day] else None
    return states


def usd(n):
    return "UNKNOWN" if n is None else format(Decimal(n) / 1_000_000, ",.6f")


def report(s):
    name = {"H": "Келли по истории", "B": "Келли с бустингом", "M": "Марковиц"}[s["model"]]
    mode = "по условиям выплат" if s["mode"] == "documented" else "по проводкам модели"
    lines = [
        f"{s['date']}  {s['model']} - {name}, {mode}",
        "Сохраненный счет США, суммы в USD",
        f"Стоимость счета  {usd(s['nav_micro'])}",
        f"Акции  {usd(s['stock_micro'])}",
    ]
    for label, col in [("Касса", "cash"), ("Права", "rights")]:
        amount = usd(s["known_" + col + "_micro"])
        if s[col + "_unknown"]:
            amount = "UNKNOWN, известная часть " + amount
        lines.append(label + "  " + amount)
    lines.append("Выручка к расчету  " + usd(s["pending_micro"]))
    for day, n in s["pending_by_date"].items():
        lines.append(f"  открытие {day}  {usd(n)}")
    lines += ["", "Выпуск     Акций         Стоимость      Доля в NAV"]
    for i, qty in sorted(s["positions"].items(), key=lambda x: int(x[0])):
        b = s["basis"]
        w = b["weights"][i] if b else None
        fraction = "UNKNOWN" if w is None else f"{float(w):.4%}"
        value = usd(b["holdings_micro"][i] if b else None)
        lines.append(f"{i:>6} {qty:>9} {value:>18} {fraction:>15}")
    if not s["positions"]:
        lines.append("Позиций нет")
    if s["open_rights"]:
        lines += ["", "Непогашенные или неподтвержденные права"]
        for r in s["open_rights"]:
            label = "  погашение не подтверждено" if r["unverified_payment"] else ""
            lines.append(f"{r['issue']:>6}  {r['origin']}  {usd(r['amount_micro'])}{label}")
    p = s["packet"]
    if p:
        lines += [
            "",
            f"Сохраненная подача на {s['orders'][0]['execution']}  {p['lines']} строк",
            f"Резерв покупок  {usd(p['reserve_micro'])}  {p['coverage']}",
            f"Остаток известной кассы после резерва  {usd(p['known_margin_micro'])}",
            "Выпуск    Изменение акций     Лимит USD",
        ]
        for r in s["orders"]:
            lines.append(f"{r['issue']:>6} {int(r['sent']):>+18} {Decimal(r['limit_cents']) / 100:>13.2f}")
    else:
        lines += ["", "На эту дату нет нового пакета"]
    lines += ["", "Номера выпусков относятся к архиву R117. Реальные сделки не проводятся"]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("book", choices=["H", "B", "M"])
    parser.add_argument("date", metavar="YYYY-MM-DD")
    parser.add_argument("--mode", choices=["documented", "recorded"], default="documented")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        state = history(args.book, args.date, args.mode)[-1]
        print(json.dumps(state, ensure_ascii=False, indent=2, default=str) if args.json else report(state))
    except (ValueError, KeyError) as err:
        parser.error(str(err))


if __name__ == "__main__":
    main()
