"""США. Чувствительность роста и риска к календарю, без исходных рядов"""

from pathlib import Path
import argparse, sys, json
from hashlib import sha256

PAIRS = ("B-M", "H-M", "B-H", "H-E", "B-E", "M-E")


def num(x):
    return f"{x:,}".replace(",", " ")


def pct(x, n):
    return f"{x * 100 / n:.3f}".replace(".", ",") + "%"


def select(data, pair):
    return dict(
        pair=pair,
        scope="US_DEVELOPMENT_STRICT",
        calendar=data["calendar"],
        comparison=data["pairs"][pair],
        hmb_strict=data["hmb_strict"],
        annual_forecast="UNKNOWN",
    )


def describe(row):
    x = row["comparison"]
    c = row["calendar"]
    n = c["n"]
    left, right = row["pair"].split("-")

    def count(k):
        return num(k) + " из " + num(n) + "  (" + pct(k, n) + ")"

    return "\n".join(
        [
            f"США   {left} относительно {right}   270 месяцев по июнь 2019 года",
            "H - исторический Келли, B - бустинг, M - Марковиц, E - равные веса",
            f"По 22 года без общих переходов. Встречаются {c['used']} из {c['windows']} годовых окон",
            "",
            f"Чистый рост {left} выше                         "
            + count(x["net"]["positive"]),
            "Годовой рост отношения выше 0,5%           "
            + count(x["growth"]["positive"]),
            "Рост выше порога и оборот в пределах       " + count(x["joint"]),
            "Снятие прямой комиссии меняет знак         " + count(x["flips"]),
            "",
            f"Собственный ES95 у {left} ниже                  "
            + count(x["own"]["negative"]),
            "Изменение знака при общем отборе потерь    " + count(x["inversions"]),
            "Порядок ES95 от меньшего к большему H M B  " + count(row["hmb_strict"]),
            "",
            "ES95 - средняя потеря в худших 5% по массе. Оборот сравнивается с порогом +25 п.п.",
            "Наборы многократно используют одну историю. Их доли не оценивают вероятность выигрыша",
        ]
    )


def read_summary():
    folder = Path(__file__).parent
    blob = (folder / "output/data.json").read_bytes()
    item = "research/hq_reviews/r217/acceptance/output/data.json"
    values = [
        line.partition("  ")[0]
        for line in (folder / "checks.sha256").read_text(encoding="utf-8").splitlines()
        if line.partition("  ")[2] == item
    ]
    if values != [sha256(blob).hexdigest()]:
        raise ValueError("изменена сводка")
    return json.loads(blob)


def main(args=None):
    p = argparse.ArgumentParser(prog="vkr.py years", description=__doc__)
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
        print("STOP - проверьте сводки R217", file=sys.stderr)
        return 2
    return 0
