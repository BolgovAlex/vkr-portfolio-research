"""Календарь R133 с отдельными входами на сигнале и после решения"""

import csv
import json
from datetime import date
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "r133"
BOOKS = "HBME"
GROUPS = ("HBM", BOOKS)
ADMISSION = "results/astra/output/admission.csv"
SIGNALS = "acceptance/output/signals.jsonl"
AFTER = "acceptance/output/after.jsonl"
LOTS = "results/sol_4/output/dates.csv"
RIGHTS = "results/sol_3/output/calendar.csv"
INPUTS = (ADMISSION, SIGNALS, AFTER, LOTS, RIGHTS)


def require(ok, label):
    if not ok:
        raise ValueError(label)


def _records(name):
    with (SOURCE / name).open(encoding="utf-8", newline="") as f:
        if name.endswith(".jsonl"):
            return [json.loads(line) for line in f]
        return list(csv.DictReader(f))


def _flag(value):
    return {"0": False, "1": True, "True": True, "False": False}[value]


def _aligned(rows, days):
    require(
        [(r["day"], r["book"]) for r in rows] == [(d, b) for d in days for b in BOOKS],
        "Ключи книг",
    )
    return {(r["day"], r["book"]): r for r in rows}


def _month(day):
    d = date.fromisoformat(day)
    return 12 * (d.year - 1997) + d.month


def signals():
    """Только сведения, относящиеся к моменту решения"""
    admission = _records(ADMISSION)
    days = [r["day"] for r in admission]
    require([_month(d) for d in days] == list(range(300)), "Календарь сигналов")
    decisions = _aligned(_records(SIGNALS), days)
    out = []
    for r in admission:
        day = r["day"]
        known = {k: int(r[k]) for k in ("size", "eligible", "common", "good")}
        ready = _flag(r["ready"])
        books = {}
        for b in BOOKS:
            item = decisions[day, b]
            dec = item["decision"]
            require(
                dec["ready"] is ready and all(dec[k] == v for k, v in known.items()),
                "Допуск на сигнале",
            )
            require(item["prior"] in ("STRICT", "FLAT"), "Фаза на входе")
            books[b] = dict(
                prior=item["prior"], positive=dec["positive"], method=dec["method"]
            )
        out.append(
            dict(
                day=day,
                ready=ready,
                reason=r["reason"],
                books=books,
                **known,
                **{k: _flag(r[k]) for k in ("empty", "small", "short", "training")},
            )
        )
    return out


def _nominal(lot, rights, end, before):
    require(
        lot["end"] == rights["end"] == end
        and lot["prior"] == rights["prior"] == before["prior"],
        "Время среза",
    )
    require(
        all(
            lot[k] == rights[k]
            for k in ("entry_session", "positive", "missing", "targets")
        ),
        "Разные входы по лотам и правам",
    )
    require(
        (lot["common_session"] or "UNKNOWN") == rights["shared_session"]
        and rights["control"] == "MATCH",
        "Общая сессия",
    )
    lots = {
        k: int(lot[k])
        for k in (
            "targets",
            "positive",
            "missing",
            "zero",
            "transferred",
            "censored",
            "transfer_unknown",
        )
    }
    require(
        lots["targets"]
        == before["positive"]
        == lots["positive"] + lots["zero"] + lots["missing"],
        "Разложение целей",
    )
    require(
        lots["positive"]
        == lots["transferred"] + lots["censored"] + lots["transfer_unknown"],
        "Разложение переноса",
    )
    for k in (
        "any_purchase",
        "priced_all",
        "all_whole",
        "transfer_all",
        "price_and_transfer",
        "all_three",
    ):
        lots[k] = _flag(lot[k])
    lots.update(
        status=lot["status"],
        entry_session=lot["entry_session"],
        common_session=lot["common_session"] or None,
    )
    facts = {
        k: None if v == "UNKNOWN" else int(v)
        for k, v in rights.items()
        if k
        not in (
            "day",
            "book",
            "end",
            "prior",
            "status",
            "reason",
            "control",
            "entry_session",
            "shared_session",
        )
    }
    facts.update(
        status=rights["status"],
        entry_session=lots["entry_session"],
        shared_session=lots["common_session"],
    )
    return lots, facts


def cases():
    """300 календарных переходов, включая 137 дат независимых входов в целые акции"""
    before = signals()
    days = [r["day"] for r in before]
    endings = [r["end"] for r in _records(ADMISSION)]
    require(endings == days[1:] + ["2021-12-31"], "Последовательность закрытий")
    after = _aligned(_records(AFTER), days)
    scope = days[-137:]
    lots = _aligned(_records(LOTS), scope)
    rights = _aligned(_records(RIGHTS), scope)
    phase = dict.fromkeys(BOOKS, "STRICT")
    out = []
    for s, end in zip(before, endings, strict=True):
        day = s["day"]
        result = {}
        for b, x in s["books"].items():
            a = after[day, b]["after"]
            require(
                x["prior"] == phase[b]
                and a["end"] == end
                and type(a["substitution"]) is bool,
                "Начало перехода",
            )
            if a["substitution"]:
                phase[b] = "FLAT"
            require(
                a["phase"] == phase[b] and a["continuous_shares"] == "STOP",
                "Статус продолжения",
            )
            l, r = None, None
            if (day, b) in lots:
                l, r = _nominal(lots[day, b], rights[day, b], end, x)
            result[b] = dict(
                phase=a["phase"],
                substitution=a["substitution"],
                continuous_shares=a["continuous_shares"],
                lots=l,
                rights=r,
            )
        out.append(
            dict(day=day, end=end, signal=s, after=result, nominal=(day, "H") in lots)
        )
    return out


def profile(rows, days):
    """Даты выбраны по сигналу, полные годы и последовательность по концу месяца"""
    chosen = set(days)
    timeline = [r["day"] for r in rows]
    require(
        len(timeline) == len(set(timeline))
        and timeline == sorted(timeline)
        and chosen.issubset(timeline),
        "Ключи периода",
    )
    current = longest = 0
    start = finish = prev = None
    months = {}
    selected = []
    for i, r in enumerate(rows):
        if r["day"] not in chosen:
            current = 0
            continue
        selected.append(r["day"])
        end = r["end"]
        m = _month(end)
        current = current + 1 if prev == m - 1 else 1
        prev = m
        if current > longest:
            longest = current
            start = rows[i - current + 1]["day"]
            finish = end
        months.setdefault(int(end[:4]), set()).add(int(end[5:7]))
    return dict(
        count=len(selected),
        first=selected[0] if selected else None,
        last=selected[-1] if selected else None,
        longest=longest,
        start=start,
        finish=finish,
        years=sorted(y for y, v in months.items() if len(v) == 12),
    )
