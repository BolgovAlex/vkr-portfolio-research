"""US-1997-2021. Общие границы времени и два состава без объединения выпусков"""

import csv
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = "US-1997-2021"
INPUTS = (
    "r119/shared/months.csv",
    "r124/acceptance/output/decisions.csv",
    "r129/shared/outcomes.csv",
    "r129/results/sol_4/output/coverage.csv",
    "r130/results/sol_1/output/identity.csv",
    "r130/acceptance/output/access.csv",
    "r181/acceptance/output/calendar.csv",
)
SIGNAL = "day broad p60 members entered exited incomplete_entries core full candidates size common good hm ready reason strict_in".split()
OUTCOME = "day end strict quoted strict60 quoted60 exits known missing missing_exit strict_out covered priced transfer clear".split()
FLAGS = {
    "hm",
    "ready",
    "strict_in",
    "strict_out",
    "covered",
    "priced",
    "transfer",
    "clear",
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def _parse(k, x):
    if k in ("day", "end", "reason"):
        return x
    if k in FLAGS:
        if k in ("priced", "transfer", "clear") and not x:
            return None
        return {"True": True, "False": False}[x]
    return int(x)


def _load(file, fields):
    with (HERE / "shared" / file).open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f, strict=True)
        require(reader.fieldnames == fields, "Схема файла")
        return [{k: _parse(k, v) for k, v in row.items()} for row in reader]


def signals():
    """Входы без чтения файла последующих событий"""
    rows = _load("signals.csv", SIGNAL)
    require(len(rows) == 300 and rows[0]["day"] == "1996-12-31", "Период")
    for i, r in enumerate(rows):
        d = date.fromisoformat(r["day"])
        require(12 * (d.year - 1997) + d.month == i, "Сигнал")
        require(
            r["broad"] >= r["p60"] >= 0
            and r["members"]
            >= r["core"]
            >= r["full"]
            == r["candidates"]
            >= r["size"]
            >= 0,
            "Кандидаты",
        )
        require(
            0 <= r["incomplete_entries"] <= r["entered"] <= r["members"]
            and r["exited"] >= 0,
            "Состав",
        )
        if i:
            require(
                rows[i - 1]["members"] + r["entered"] - r["exited"] == r["members"],
                "Изменение состава",
            )
        require(
            0 <= r["common"] <= 60 and 0 <= r["good"] <= 60 and r["size"] <= 16, "Окно"
        )
        require(
            r["hm"] == (r["size"] >= 8 and r["common"] >= 36)
            and r["ready"] == (r["hm"] and r["good"] >= 36),
            "Допуск",
        )
    return rows


def cases():
    s = signals()
    a = _load("outcomes.csv", OUTCOME)
    require(len(a) == len(s), "Число исходов")
    strict = True
    pairs = []
    for i, (r, o) in enumerate(zip(s, a, strict=True)):
        nxt = s[i + 1] if i + 1 < len(s) else None
        require(
            r["day"] == o["day"] and o["end"] == (nxt["day"] if nxt else "2021-12-31"),
            "Граница исхода",
        )
        if nxt:
            require(o["exits"] == nxt["exited"], "Выходы за период")
        require(
            0 <= o["missing_exit"] <= o["exits"] <= r["members"]
            and 0 <= o["missing"] - o["missing_exit"] <= r["members"] - o["exits"]
            and o["known"] + o["missing"] == r["members"],
            "Исходы состава",
        )
        require(
            0 <= o["strict"] <= o["quoted"] <= r["broad"]
            and 0 <= o["strict60"] <= o["quoted60"] <= r["p60"]
            and o["strict60"] <= o["strict"]
            and o["quoted60"] <= o["quoted"],
            "Исходы широкой выборки",
        )
        require(
            r["strict_in"] == strict and (strict or not o["strict_out"]),
            "Зависимость входа",
        )
        strict = o["strict_out"]
        require(
            all(
                (o[k] is not None) == o["covered"]
                for k in ("priced", "transfer", "clear")
            ),
            "Охват входов",
        )
        pairs.append(dict(signal=r, after=o))
    return pairs
