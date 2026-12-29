"""Статическая диагностика R103. Без вызовов учебных целей или обучения"""

from collections import Counter
import csv
from datetime import date
from functools import cache
import gzip
from itertools import groupby

STAGES = ("p", "basic", "member", "same", "strict")
EDGES = ("1", "5")


class Stop(ValueError):
    """Отказ в расчете при противоречии входов"""


def read(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as src:
        yield from csv.DictReader(src)


@cache
def month(t, delta):
    y, m = map(int, t[:7].split("-"))
    y, m = divmod(y * 12 + m - 1 + delta, 12)
    return f"{y:04d}-{m + 1:02d}"


def bit(s):
    if s not in ("0", "1"):
        raise Stop("Неизвестный двоичный статус")
    return s == "1"


def freeze(signal, rows):
    """Номер группы сохраняется по текущему срезу, без условий на следующий месяц"""
    current = {}
    for row in rows:
        key = row["series"]
        if row["signal"] != signal or not key or not row["spell"] or key in current:
            raise Stop("Нарушена уникальность среза")
        history = int(row["history_adj"])
        if not 0 <= history <= 253:
            raise Stop("Недопустимая глубина цен")
        eligible = not bit(row["conflict"]) and history == 253
        if eligible and row["mom252_group"] not in ("1", "2", "3", "4", "5"):
            raise Stop("У P нет номера группы")
        current[key] = (row["mom252_group"], int(row["sources253"]) == 1) if eligible else None
    return current


def classify(signal, current, end, rows, *, cutoff):
    """Условия применяются по очереди, каждое исключение учитывается один раз"""
    if end >= cutoff:
        return None
    if end[:7] != month(signal, 1):
        raise Stop("Неверная граница месяца")
    seen, counts = set(), Counter()
    for r in rows:
        key = r["series"]
        if (key in seen or key not in current or r["signal"] != signal or r["month_end"] != end):
            raise Stop("Конфликт ключей или правой границы")
        seen.add(key)
        if current[key] is None:
            continue
        level, one_source = current[key]
        checks = (True, bit(r["adj_end"]), bit(r["member_end"]), bit(r["same_source_end"]), one_source)
        if not checks[1] and not checks[2]:
            counts["no_adj_and_exit"] += 1
        for stage, ok in zip(STAGES, checks):
            if not ok:
                break
            counts[stage] += 1
            if level in EDGES:
                counts[stage + "_" + level] += 1
    if seen != current.keys():
        raise Stop("Не хватает строк проверки")
    return counts


def inputs(folder):
    ref = folder / "reference"
    calendar = {}
    for row in read(ref / "calendar.csv"):
        key = row["signal"][:7]
        if key in calendar or date.fromisoformat(row["signal"]).isoformat() != row["signal"]:
            raise Stop("Календарь")
        calendar[key] = row
    if list(calendar) != [month("1965-01", i) for i in range(684)]:
        raise Stop("Границы календаря")
    axis = list(read(folder / "shared/coverage.csv"))
    if [r["signal"][:7] for r in axis] != [month("1971-12", i) for i in range(600)]:
        raise Stop("Ось сигналов")
    snapshots = {}
    for signal, rows in groupby(read(ref / "series.csv.gz"), lambda r: r["signal"]):
        m = signal[:7]
        if m in snapshots or calendar[m]["signal"] != signal:
            raise Stop("Несовпадение дат состава")
        snapshots[m] = freeze(signal, rows)
        if len(snapshots[m]) != int(calendar[m]["intervals"]):
            raise Stop("Знаменатель состава")
    if set(snapshots) != {m for m, r in calendar.items() if r["intervals"]}:
        raise Stop("Отсутствует заявленный срез")
    for row in axis:
        signal = row["signal"]
        m = signal[:7]
        if calendar[m]["signal"] != signal or row["return_month"] != month(m, 1):
            raise Stop("Календарь управления")
        snap = snapshots[m]
        full = all(bit(calendar[month(m, j)]["mask1990"]) for j in range(-61, 1))
        if (int(row["rows"]) != len(snap) or int(row["p"]) != sum(x is not None for x in snap.values())
                or bit(row["full_mask"]) != full):
            raise Stop("Не совпала ось текущих наборов")
    return calendar, axis, snapshots


def past_counts(folder, calendar, axis, snapshots):
    # Первый допустимый момент для каждой проверки известен по календарю
    # Последним двум исходным месяцам до конца оси такой момент не наступает
    past = {}
    for signal, rows in groupby(read(folder / "reference/after.csv.gz"), lambda r: r["signal"]):
        m = signal[:7]
        if m > month(axis[-1]["signal"], -2):
            break
        if m in past or m not in snapshots or signal != calendar[m]["signal"]:
            raise Stop("Прошлый срез не согласован с календарем")
        end = calendar[month(m, 1)]["signal"]
        cutoff = calendar[month(m, 2)]["signal"]
        counts = classify(signal, snapshots[m], end, rows, cutoff=cutoff)
        if counts is None:
            raise Stop("Не завершен прошлый интервал")
        past[m] = (end, counts)
    if set(past) != {m for m in snapshots if m <= month(axis[-1]["signal"], -2)}:
        raise Stop("Неполная проекция исходов")
    return past


def window(signal, past):
    """Не перескакиваем через неизвестный месяц, не берем конец на самом сигнале"""
    history = {}
    for i in range(-61, -1):
        m = month(signal, i)
        entry = past.get(m)
        history[m] = entry[1] if entry is not None and entry[0] < signal else None
    return history


def summarize_window(row, history, stage, calendar):
    known = [(c[stage], m) for m, c in history.items() if c is not None]
    gaps = [m for m, c in history.items() if c is None]
    total = sum(n for n, m in known)
    substantial = sum(n >= 16 for n, m in known)
    narrow, where = min(known) if known else ("", "")
    valid = int(int(row["p"]) >= 16 and substantial == 60) if not gaps else ""
    status = ("UNKNOWN" if gaps else "CURRENT_LT16" if int(row["p"]) < 16
              else "PAST_LT16" if substantial < 60 else "READY")
    return dict(signal=row["signal"], stage=stage, first=next(iter(history)),
                last=next(reversed(history)), known=len(known), missing=len(gaps),
                first_missing=gaps[0] if gaps else "", last_missing=gaps[-1] if gaps else "",
                known_examples=total, known_ge16=substantial, examples=total if not gaps else "",
                ge16=substantial if not gaps else "", minimum=narrow if not gaps else "",
                narrowest=calendar[where]["signal"] if not gaps else "",
                min_ties=sum(n == narrow for n, m in known) if not gaps else "",
                ready=valid, status=status)


def panel(axis, calendar, past):
    months, details = [], []
    for row in axis:
        signal = row["signal"]
        history = window(signal, past)
        records = [summarize_window(row, history, k, calendar) for k in STAGES[1:]]
        details.extend(records)
        if (row["h60"] == "") != (records[0]["ready"] == ""):
            raise Stop("Неверная граница состава в прошлом")
        rec = {k: row[k] for k in ("signal", "return_month", "rows", "p", "h60")}
        rec.update(train60=records[0]["ready"], train60_strict=records[-1]["ready"])
        months.append(rec)
    return months, details
