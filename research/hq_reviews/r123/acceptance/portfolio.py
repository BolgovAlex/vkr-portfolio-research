"""Портфель по сохраненным сделкам и документированным ретроспективным условиям"""

import argparse
import importlib.util
import json
import sys
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OLD = ROOT.parent / "r122" / "acceptance"
RESULTS = ROOT / "results"
OUTPUT = HERE / "output"


def load(name, source):
    spec = importlib.util.spec_from_file_location("r123_" + name, source)
    unit = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = unit
    spec.loader.exec_module(unit)
    return unit


archive = load("archive", OLD / "portfolio.py")
ledger = load("ledger", RESULTS / "sol_2/api.py")


def event(row):
    return row["date"], row["issue"]


def accepted(days, folder=OUTPUT):
    """Только карточки событий из календаря запрошенной книги"""
    changes = {}
    for meta in archive.read(folder / "events.csv"):
        d, i = event(meta)
        if d not in days:
            continue
        if not i.isdecimal() or (d, i) in changes:
            raise ValueError(f"Недопустимый ключ {d} {i}")
        raw = (folder / f"event-{d}-{i}.json").read_bytes()
        if sha256(raw).hexdigest() != meta["sha256"]:
            raise ValueError(f"Изменилась карточка {d} {i}")
        correction = json.loads(raw)
        if event(correction) != (d, i):
            raise ValueError(f"Чужая карточка {d} {i}")
        changes[d, i] = correction
    return changes


def patch(rows, changes):
    updated = []
    applied = set()
    for r in rows:
        k = event(r)
        if k not in changes:
            updated.append(r)
            continue
        if k in applied:
            raise ValueError(f"Повтор события {k}")
        applied.add(k)
        fact = changes[k]
        current = r.copy()
        for field in ("rate", "due"):
            old, new = r[field], fact[field]
            if old == "UNKNOWN":
                current[field] = new
            elif (
                new != "UNKNOWN"
                and old != new
                and (field != "rate" or Fraction(old) != Fraction(new))
            ):
                raise ValueError(f"Перезапись {k} {field}")
        updated.append(current)
    if applied != changes.keys():
        raise ValueError("Нет исходной строки события")
    return updated


def recalculate(data, changes):
    actions = patch(data["actions"], changes)
    conditions = {event(r): r for r in actions if r["rate"] or r["due"]}
    states = archive.history({**data, "actions": actions})
    claims = []
    for s in states:
        s["evidence"] = {}
        for i, value in s["claims"].items():
            k = s["date"], i
            terms = conditions.get(k)
            if k in changes:
                s["evidence"][i] = changes[k]
            claims.append(
                {
                    "year": s["year"],
                    "model": s["model"],
                    "date": s["date"],
                    "issue": i,
                    "prior": str(s["prior"][i]),
                    "rate": terms["rate"] if terms else "UNKNOWN",
                    "due": terms["due"] if terms else "UNKNOWN",
                    "amount": ledger.cell(value),
                }
            )
    schedule = ledger.schedule(data["calendar"], claims)
    for s, record in zip(states, schedule, strict=True):
        if archive.key(s) != archive.key(record):
            raise ValueError("Несовместимый календарь требований")
        s["nominal"] = record
    return states, claims


def history(year, model, day, folder=OUTPUT):
    data = archive.inputs(year, model, day)
    events = accepted({r["date"] for r in data["calendar"]}, folder)
    return recalculate(data, events)[0]


def show(s):
    archive.describe(s)
    for i, r in s["evidence"].items():
        label = {
            "EX": "дата ex из сообщения эмитента",
            "PAY": "условная связь по плановому платежу",
            "UNKNOWN": "связь не установлена",
        }[r["match"]]
        print(f"Выпуск {i} - {label}, ставка {r['rate']} USD, источник {r['refs']}")
    n = s["nominal"]
    print("\nНоминалы с начала опыта без учета погашений, отдельно от NAV")
    for title, part, total in (
        ("Все начисления", "known_open", "open_total"),
        ("Срок наступил", "known_due", "due_total"),
    ):
        print(
            f"{title} - известно {archive.number(Fraction(n[part]))} USD, всего {archive.number(ledger.exact(n[total], total))} USD"
        )
    print(
        "Уточнения ретроспективные, факт выплаты и доступность средств по ним неизвестны"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("year", choices=("2019", "2020", "2021"))
    parser.add_argument("model", choices=("H", "B", "M"))
    parser.add_argument("asof", metavar="YYYY-MM-DD")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        state = history(args.year, args.model, args.asof)[-1]
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(state, default=str, ensure_ascii=False, sort_keys=True))
    else:
        show(state)


if __name__ == "__main__":
    main()
