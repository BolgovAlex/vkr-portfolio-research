"""Восстановление счета на закрытие из сохраненных операций, без выбора новых сделок"""

import argparse
import csv
import importlib.util
import json
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "shared"
ROLES = ROOT / "results"


def module(name, file):
    spec = importlib.util.spec_from_file_location("r122_" + name, file)
    obj = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = obj
    spec.loader.exec_module(obj)
    return obj


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


astra, lots, books, rights, market = (
    module(r, ROLES / r / "api.py")
    for r in ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
)
SOURCES = ("calendar", "orders", "packets", "fills", "accounts", "actions", "marks")
INDEX = Path(__file__).with_name("offsets.csv")


def key(row):
    return row.get("year", "*"), row.get("model", "*"), row["date"]


def byte_index(root, dest):
    """Отдельный подготовительный шаг над статической файловой поставкой"""
    with dest.open("w", encoding="ascii", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["table", "year", "model", "date", "start", "length", "digest"])
        for table in SOURCES:
            with (root / (table + ".csv")).open("rb") as f:
                header = f.readline()
                columns = next(csv.reader([header.decode()]))
                last = None
                start, size, digest = 0, 0, sha256(header)
                while line := f.readline():
                    fields = next(csv.reader([line.decode()], strict=True))
                    k = key(dict(zip(columns, fields, strict=True)))
                    if k != last:
                        if last:
                            writer.writerow(
                                [table, *last, start, size, digest.hexdigest()]
                            )
                        last, start, size, digest = (
                            k,
                            f.tell() - len(line),
                            0,
                            sha256(header),
                        )
                    size += len(line)
                    digest.update(line)
                if last:
                    writer.writerow([table, *last, start, size, digest.hexdigest()])


def inputs(year, model, asof, root=SHARED, index=INDEX):
    """Книга получает только данные, доступные в пределах выбранных сессий"""
    if year not in ("2019", "2020", "2021") or model not in ("H", "B", "M"):
        raise ValueError("Неизвестный год старта или книга")
    if date.fromisoformat(asof).isoformat() != asof:
        raise ValueError("Требуется дата ГГГГ-ММ-ДД")
    ranges = defaultdict(list)
    for r in read(index):
        if r["date"] <= asof:
            ranges[r["table"]].append(r)
    data = {}
    sessions = set()
    for table in SOURCES:
        owner = ("*", "*") if table in ("actions", "marks") else (year, model)
        result = data[table] = []
        with (root / (table + ".csv")).open("rb", buffering=0) as f:
            header = f.readline()
            for r in ranges[table]:
                if (r["year"], r["model"]) != owner or (
                    table != "calendar" and r["date"] not in sessions
                ):
                    continue
                f.seek(int(r["start"]))
                block = header + f.read(int(r["length"]))
                if sha256(block).hexdigest() != r["digest"]:
                    raise ValueError(f"{table} {r['date']} - изменен фрагмент входа")
                for record in csv.DictReader(block.decode().splitlines(), strict=True):
                    if key(record) != key(r):
                        raise ValueError(f"{table} - неверный указатель даты")
                    result.append(record)
        if table == "calendar":
            sessions = {c["date"] for c in result}
            if asof not in sessions or len(sessions) != len(result):
                raise ValueError(f"{year} {model} {asof} - нет единственного закрытия")
    return data


def history(data):
    cal, orders, packets, fills, accounts, actions, marks = (data[k] for k in SOURCES)
    approved = market.executions(cal, orders, fills, packets, marks)
    moved = {
        (r["execution"], r["issue"]): (r["qty"], r["price"], r["fee"])
        for r in approved
        if r["status"] == "RECORDED"
    }
    if len(moved) != len(fills) or any(
        moved.get((r["date"], r["issue"]))
        != (int(r["qty"]), Fraction(r["price"]), Fraction(r["fee"]))
        for r in fills
    ):
        raise ValueError("Несогласованное движение исполнения")
    inventory = lots.inventory(cal, fills, actions)
    claims = rights.accruals(cal, inventory, actions)
    values = market.value(cal, inventory, marks)
    states = books.account(cal, accounts, fills, values)
    gains = astra.explain(cal, values, states, fills)
    by_day = defaultdict(list)
    requests = {(o["date"], o["issue"]): o for o in orders}
    for r in approved:
        o = requests[r["date"], r["issue"]]
        summary = {**r, "ordered": int(o["qty"]), "limit": Fraction(o["limit"])}
        if r["execution"]:
            by_day[r["execution"]].append(summary)
        by_day[r["date"]].append(
            {
                **summary,
                "status": "PENDING",
                "execution": None,
                "qty": None,
                "price": None,
                "fee": None,
                "mark_match": None,
            }
        )
    output = []
    for c, inv, inc, val, account, delta in zip(
        cal, inventory, claims, values, states, gains, strict=True
    ):
        if any(key(r) != key(c) for r in (inv, inc, val, account, delta)):
            raise ValueError(f"Несогласованная дата {key(c)}")
        output.append(
            {**inv, **inc, **val, **account, **delta, "orders": by_day[c["date"]]}
        )
    return output


def number(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, Fraction):
        return f"{Decimal(value.numerator) / Decimal(value.denominator):,.6f}".replace(
            ",", " "
        )
    return str(value)


def describe(state):
    s = state
    print(f"США   Старт {s['year']}   {s['model']}   Закрытие {s['date']}   USD")
    print("Сохраненные модельные операции, три денежные компоненты из архива")
    for field, label in (
        ("nav", "Стоимость портфеля"),
        ("stocks", "Акции"),
        ("cash", "Касса"),
        ("pending", "Продажи к расчету"),
        ("rights", "Требования"),
        ("earned", "Начислено по ставкам за день"),
        ("gain", "Изменение портфеля"),
        ("costs", "Комиссии"),
        ("other", "Прочий денежный поток"),
    ):
        print(f"{label:<32} {number(s[field]):>18}")
    print("\nВыпуск      Акции     Стоимость       Доля, %     Вклад цены")
    for k in sorted(s["positions"].keys() | s["repricing"].keys(), key=int):
        w = s["weights"].get(k)
        percent = (
            100 * w
            if w is not None
            else (0 if k not in s["positions"] and s["nav"] else None)
        )
        print(
            f"{k:<8} {number(s['positions'].get(k, 0)):>8} {number(s['values'].get(k, 0)):>16} {number(percent):>12} {number(s['repricing'].get(k, 0)):>14}"
        )
    for k, why in s["blockers"].items():
        print(f"Выпуск {k} - {why}")
    for k, claim in s["claims"].items():
        print(f"Право {k} - {number(claim)} USD, плановый срок {number(s['due'][k])}")
    for r in s["orders"]:
        detail = {
            "PENDING": "результат еще неизвестен",
            "NO_RECORD": "записи исполнения нет",
            "RECORDED": f"исполнено {number(r['qty'])} по {number(r['price'])}",
        }[r["status"]]
        if r["status"] == "RECORDED":
            if r["mark_match"] is False:
                detail += ", цена исполнения расходится с отметкой закрытия"
            elif r["mark_match"] is None:
                detail += ", отметка закрытия неизвестна"
        print(
            f"Подача {r['date']} выпуск {r['issue']} - {r['ordered']} по лимиту {number(r['limit'])}, {detail}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("year", choices=("2019", "2020", "2021"))
    parser.add_argument("model", choices=("H", "B", "M"))
    parser.add_argument("asof", metavar="YYYY-MM-DD")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        state = history(inputs(args.year, args.model, args.asof))[-1]
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(state, default=str, ensure_ascii=False, sort_keys=True))
    else:
        describe(state)


if __name__ == "__main__":
    main()
