"""Время до возврата капитала на пути США в разработке"""

from pathlib import Path
import argparse, sys, json
from hashlib import sha256

PAIRS = ("B-M", "H-M", "B-H", "H-E", "B-E", "M-E")


def select(data, pair, h):
    if (
        (data["scope"], data["months"], data["forecast"])
        != ("US_DEVELOPMENT_STRICT", 270, "UNKNOWN")
        or pair not in PAIRS
        or h not in (12, 36, 60)
    ):
        raise ValueError("горизонт")
    n = data["months"]
    result = dict(
        scope=data["scope"],
        months=n,
        forecast=data["forecast"],
        pair=pair,
        horizon=h,
        books={},
    )
    for k in pair.split("-"):
        b = data["books"][k]
        d = b["horizons"][str(h)]
        if not (
            0 <= b["open_length"] <= b["longest"] <= b["below"] <= n
            and b["open"] == int(b["open_length"] > 0)
            and d["eligible"] == n + 1 - h
            and d["no_return"] + d["fell_again"] == d["end_below"] <= d["eligible"]
        ):
            raise ValueError("период")
        result["books"][k] = dict(
            {key: v for key, v in b.items() if key != "horizons"}, entry=d
        )
    row = data["pairs"][pair]
    q = row["relative"]
    z = q["horizons"][str(h)]
    if not (
        q["behind"] + q["tied"] + q["ahead"] == n
        and 0 <= q["longest"] <= q["below"] <= n
        and 0 <= q["ahead_but_below"] <= min(q["ahead"], q["below"])
        and q["open"] in (0, 1)
        and z["eligible"] == n + 1 - h
        and 0 <= z["no_return"] <= z["eligible"]
    ):
        raise ValueError("пара")
    result["both"] = row["both"]
    result["relative"] = dict(
        {key: v for key, v in q.items() if key not in ("horizons", "status")}, entry=z
    )
    return result


def describe(value):
    pair = value["pair"]
    left, right = pair.split("-")
    x, y = value["books"].values()
    q = value["relative"]
    h = value["horizon"]
    eligible = x["entry"]["eligible"]

    def row(title, a, b):
        return f"{title:<47}{a:>8}{b:>8}"

    text = [
        f"США   |   {pair}   |   270 месяцев разработки до 28.06.2019",
        "H - исторический Келли, B - бустинг, M - Марковиц, E - равные веса",
        "",
        row("От прежней вершины", left, right),
    ]
    for key, label in (
        ("below", "Закрытий ниже вершины"),
        ("longest", "Самая длинная серия ниже нее, мес."),
        ("recovery", "До возврата в завершенных сериях, макс. мес."),
        ("open_length", "Ниже вершины к концу наблюдений, мес."),
        ("gross_below", "Закрытий ниже вершины без прямой комиссии"),
    ):
        text.append(row(label, x[key], y[key]))
    text.extend(
        ["", row(f"От входа за {h} мес., полных входов {eligible}", left, right)]
    )
    for key, label in (
        ("no_return", "Ни разу не достигнут уровень входа"),
        ("fell_again", "После возврата на финише снова ниже"),
        ("end_below", "На финише ниже уровня входа"),
    ):
        text.append(row(label, x["entry"][key], y["entry"][key]))
    text.extend(
        [
            "",
            f"Оба ниже своих вершин на {value['both']} закрытиях",
            f"От общего старта {left} отставал от {right} на {q['behind']} из 270 закрытий",
            f"Отношение {left}/{right} ниже лучшего прежнего на {q['below']} закрытиях",
            f"На финише прежняя вершина отношения {'не достигнута' if q['open'] else 'достигнута'}",
            "Месяц восстановления не входит в число закрытий ниже вершины",
            "Частоты на истории не оценивают вероятность будущего убытка",
        ]
    )
    return "\n".join(text)


def read_summary():
    folder = Path(__file__).parent
    blob = (folder / "output/data.json").read_bytes()
    item = "research/hq_reviews/r219/acceptance/output/data.json"
    values = [
        line.partition("  ")[0]
        for line in (folder / "checks.sha256").read_text(encoding="utf-8").splitlines()
        if line.partition("  ")[2] == item
    ]
    if values != [sha256(blob).hexdigest()]:
        raise ValueError("изменена сводка")
    return json.loads(blob)


def main(args=None):
    p = argparse.ArgumentParser(prog="vkr.py recovery", description=__doc__)
    p.add_argument(
        "--pair", choices=PAIRS, default="H-M", help="левый счет относительно правого"
    )
    p.add_argument("--json", action="store_true", help="счетчики пары и горизонта")
    p.add_argument(
        "--months",
        type=int,
        choices=(12, 36, 60),
        default=12,
        help="срок после входа в месяцах",
    )
    a = p.parse_args(args)
    try:
        v = select(
            read_summary(),
            a.pair,
            a.months,
        )
        print(json.dumps(v, ensure_ascii=False, indent=2) if a.json else describe(v))
    except (OSError, ValueError, TypeError, KeyError, ZeroDivisionError):
        print("STOP - проверьте сводки R219", file=sys.stderr)
        return 2
    return 0
