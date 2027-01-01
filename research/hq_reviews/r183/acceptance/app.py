"""Поиск по историческому сигналу, закрытию и году"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint
from joint import feed


def check_version(mode):
    checks = Path(__file__).with_name("checks.sha256").read_text(encoding="utf-8")
    pins = {
        path: digest
        for digest, path in (line.split("  ", 1) for line in checks.splitlines())
    }
    files = ["signals.csv"] if mode == "signal" else ["signals.csv", "outcomes.csv"]
    for name in files:
        file = feed.HERE / "shared" / name
        expected = pins["research/hq_reviews/r183/shared/" + name]
        feed.require(
            sha256(file.read_bytes()).hexdigest() == expected, "Версия календаря"
        )


def lookup(mode, key):
    check_version(mode)
    if mode == "signal":
        return joint.signal(next(s for s in feed.signals() if s["day"] == key))
    rows = feed.cases()
    if mode == "month":
        return joint.month(next(r for r in rows if r["after"]["end"] == key))
    if mode == "year":
        group = [r for r in rows if r["after"]["end"][:4] == key]
        return joint.annual(group, [joint.month(r) for r in group])
    return joint.report(rows)[0]


def display(mode, r):
    print(feed.VERSION, "| США, данные разработки")
    if mode == "summary":
        g = r["all"]["index"]
        print(
            f"Закрытия на долях {r['months']}, без подстановки {r['strict_out']}, из них с выбором {r['strict_active']}"
        )
        print(f"Первое зависимое закрытие {r['first_dependent']}")
        print(
            f"Нет исхода по меткам индекса | выход {g['missing_exit']}/{g['exits']} | сохранение {g['missing_stay']}/{g['stays']}"
        )
        print(
            f"Отдельные целые входы без видимых пробелов {r['clear_entries']}/{r['covered']}"
        )
        print("Непрерывный счет в целых акциях STOP")
    elif mode == "year":
        print(
            f"Год закрытия {r['year']} | решений с выбором {r['ready']}/12 | закрытий без подстановки {r['strict_out']}/12"
        )
        print(
            f"Индекс | пропуски {r['missing']}/{r['members']} | среди выходов {r['missing_exit']}/{r['exits']}"
            if r["exits"]
            else f"Индекс | пропуски {r['missing']}/{r['members']} | выходов нет"
        )
        print(f"Широкая выборка | строгие переходы {r['strict']}/{r['broad']}")
        print(
            f"Отдельных входов в охвате {r['covered']}, без видимых пробелов {r['clear_entries']} | непрерывный счет STOP"
        )
    else:
        print(
            f"Сигнал {r['day']} | допуск HBM {r['ready']} | {r['reason']} | мест {r['active_slots']}"
        )
        print(f"Широкая выборка {r['broad']}, из них с 60 полными месяцами {r['p60']}")
        print(
            f"Индекс {r['members']} | кандидаты {r['candidates']} | вошли к сигналу {r['entered']} | вышли к сигналу {r['exited']}"
        )
        if mode == "month":
            print(
                f"Закрытие {r['end']} | выходы за месяц {r['exits']} | пропуски по ним {r['missing_exit']}"
            )
            print(
                f"Метки без исхода {r['missing']}/{r['members']} | их условный вес из 80 000 USD {r['unknown_usd']} USD"
            )
            print(
                "Закрытие на долях без подстановки"
                if r["strict_out"]
                else "Закрытие на долях зависит от подстановки"
            )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "mode",
        nargs="?",
        choices=("summary", "signal", "month", "year"),
        default="summary",
    )
    p.add_argument("key", nargs="?")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    if (args.mode == "summary") != (args.key is None):
        p.error("Укажите дату сигнала, дату закрытия или год для выбранного режима")
    try:
        r = lookup(args.mode, args.key)
    except (ValueError, KeyError, OSError, StopIteration):
        p.exit(1, "STOP - проверьте дату и версию входов\n")
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        display(args.mode, r)


if __name__ == "__main__":
    main()
