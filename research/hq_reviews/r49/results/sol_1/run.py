"""Инвентарь искусственного дня и проверка устойчивости концентрации"""

import argparse
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
SCOPE = "SYNTHETIC_ONLY"
CENT = 10_000


def _keys(expected, actual, label):
    if expected != actual:
        key = min(expected ^ actual)
        raise ValueError(f"{label} ключ {key}")


def inventory(book, before, day, fills):
    """Вернуть новый остаток и оценку без изменения входного состояния"""
    if not isinstance(day, dict) or day.get("scope") != SCOPE:
        raise ValueError("Ожидается day со scope SYNTHETIC_ONLY")
    t = day.get("t")
    if type(t) is not int or not 0 <= t <= 4:
        raise ValueError(f"Недопустимый индекс t={t}")
    if not isinstance(book, dict) or not isinstance(book.get("positions"), dict):
        raise ValueError("Не задана карта book.positions")
    if not isinstance(before, dict) or not isinstance(fills, dict) or not isinstance(day.get("marks"), dict):
        raise ValueError(f"Не заданы карты before, fills или marks для D{t}")
    positions = book["positions"]
    _keys(positions.keys(), before.keys(), "Отличается before")
    if t and fills:
        raise ValueError(f"Исполнение разрешено только D0, получен ключ {min(fills)} в D{t}")

    requests = {}
    for sid, position in positions.items():
        if not isinstance(position, dict):
            raise ValueError(f"Не задана строка positions {sid}")
        held, change, exit_required = (position.get(key) for key in ("held", "change", "exit"))
        start = before[sid]
        if (type(held) is not int or type(change) is not int or type(start) is not int or
                type(exit_required) is not bool or min(held, start, held + change) < 0):
            raise ValueError(f"Некорректный остаток или изменение {sid}")
        if t == 0 and start != held:
            raise ValueError(f"Исходный остаток D0 отличается по {sid}")
        if change:
            requests[sid] = change
    _keys(requests.keys() if t == 0 else set(), fills.keys(), "Отличается fills")

    after, value, failed_exit = {}, {}, []
    for sid in sorted(positions):
        requested = requests.get(sid, 0)
        executed = fills.get(sid, 0)
        if type(executed) is not int or not min(0, requested) <= executed <= max(0, requested):
            raise ValueError(f"Объем или сторона исполнения не согласованы по {sid}")
        shares = before[sid] + executed
        if shares < 0:
            raise ValueError(f"Продажа выше остатка {sid}")
        after[sid] = shares
        if shares:
            cents = day["marks"].get(sid)
            if type(cents) is not int or cents < 0:
                raise ValueError(f"UNKNOWN отсутствует или некорректна цена {sid} D{t}")
            value[sid] = shares * cents * CENT
            if positions[sid]["exit"]:
                failed_exit.append(sid)
        else:
            value[sid] = 0
    return dict(scope=SCOPE, after=after, value=value, equity=sum(value.values()), failed_exit=failed_exit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    if root != HERE.parents[4]:
        parser.error("Укажи корень репозитория с этим run.py")
    sys.path.insert(0, str(root))
    from research.hq_reviews.r49.results.sol_1.inputs import load
    from research.hq_reviews.r49.results.sol_1.study import assemble, publish

    publish(args.destination, assemble(inventory, *load(root)))


if __name__ == "__main__":
    main()
