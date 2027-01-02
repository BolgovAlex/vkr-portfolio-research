"""США. Частота выигрыша и риск на одних и тех же годовых окнах"""

from pathlib import Path
import argparse, sys, json
from hashlib import sha256

PAIRS = ("B-M", "H-M", "B-H", "H-E", "B-E", "M-E")


def select(data, pair):
    if (
        data["scope"],
        data["windows"],
        data["years_in_set"],
        data["annual_forecast"],
    ) != ("US_DEVELOPMENT_STRICT", 259, 21, "UNKNOWN") or pair not in PAIRS:
        raise ValueError("область сравнения")
    rows = [v for v in data["rows"] if v["pair"] == pair]
    if [(v["scheme"], v["n"]) for v in rows] != [("EVEN", 37), ("RUN", 259)]:
        raise ValueError("схемы")
    if len({(r["mean_log_sign"], r["pooled_es_sign"]) for r in rows}) != 1:
        raise ValueError("равные веса")
    for r in rows:
        n = r["n"]
        for k, v in r.items():
            if k in ("pair", "scheme"):
                continue
            if type(v) is not int or (
                v not in (-1, 0, 1) if k.endswith("_sign") else not 0 <= v <= n
            ):
                raise ValueError("шкала")
        if not (
            r["growth_and_turn"]
            <= r["above_threshold"]
            <= r["higher_log"]
            <= n - r["lower_log"]
            and r["lower_es"] + r["higher_es"] <= n
            and r["es_dd_opposite"]
            <= min(r["lower_es"], n - r["lower_dd"])
            + min(r["higher_es"], r["lower_dd"])
        ):
            raise ValueError("счетчики")
    return dict(data, pair=pair, rows=rows)


def describe(record):
    left, right = record["pair"].split("-")
    x, y = record["rows"]
    lines = [
        f"США   {left} относительно {right}   |   Данные разработки",
        "В каждом наборе 21 год без общих месяцев. Каждая схема охватывает 259 окон",
        f"{'Число наборов':<40}{'EVEN':>12}{'RUN':>14}",
    ]
    for field, name in [
        ("higher_log", f"У {left} выше чистый логарифмический рост"),
        ("above_threshold", "Превышен порог 0,5% в год"),
        ("fee_flips", "Без комиссии знак роста пары обратный"),
        ("lower_es", f"У {left} ниже средняя потеря в худших 5%"),
        ("lower_dd", f"У {left} меньше наихудшая просадка"),
        ("es_dd_opposite", "По ES и просадке разный лидер"),
    ]:

        def score(v):
            return f"{v[field]} из {v['n']}"

        lines.append(f"{name:<40}{score(x):>12}{score(y):>14}")

    def winner(sign):
        return {-1: left, 1: right, 0: "близки"}[sign]

    lines += [
        "",
        f"{'У кого меньше потери':<40}{'EVEN':>12}{'RUN':>14}",
        f"{'Средний ES95 по наборам':<40}{winner(x['mean_es_sign']):>12}{winner(y['mean_es_sign']):>14}",
        f"{'ES95 по всем 259 окнам вместе':<40}{winner(x['pooled_es_sign']):>12}{winner(y['pooled_es_sign']):>14}",
        "",
        "ES95 - средняя потеря в худших 5% по массе. Просадка измерена внутри года",
        "Наборы повторно используют историю. Их доли не оценивают вероятность выигрыша",
    ]
    return "\n".join(lines)


def read_summary():
    folder = Path(__file__).parent
    blob = (folder / "output/data.json").read_bytes()
    item = "research/hq_reviews/r218/acceptance/output/data.json"
    values = [
        line.partition("  ")[0]
        for line in (folder / "checks.sha256").read_text(encoding="utf-8").splitlines()
        if line.partition("  ")[2] == item
    ]
    if values != [sha256(blob).hexdigest()]:
        raise ValueError("изменена сводка")
    return json.loads(blob)


def main(args=None):
    p = argparse.ArgumentParser(prog="vkr.py balanced", description=__doc__)
    p.add_argument(
        "--pair", choices=PAIRS, default="B-M", help="левый счет относительно правого"
    )
    p.add_argument("--json", action="store_true", help="все счетчики выбранной пары")
    a = p.parse_args(args)
    try:
        v = select(
            read_summary(),
            a.pair,
        )
        print(json.dumps(v, ensure_ascii=False, indent=2) if a.json else describe(v))
    except (OSError, ValueError, TypeError, KeyError, ZeroDivisionError):
        print("STOP - проверьте сводки R218", file=sys.stderr)
        return 2
    return 0
