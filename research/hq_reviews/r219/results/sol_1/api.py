"""Длительность отставания по отношению двух капиталов"""

from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r219 import feed


R215_ORDER = ("H", "M", "E", "B")


def _sign(left, right):
    return int(left > right) - int(left < right)


def _first_waits(ranks):
    """Расстояние до ближайшего последующего уровня не ниже входного"""
    stack = []
    waits = [None] * len(ranks)
    for i in range(len(ranks) - 1, -1, -1):
        while stack and ranks[stack[-1]] < ranks[i]:
            stack.pop()
        if stack:
            waits[i] = stack[-1] - i
        stack.append(i)
    return waits


def _durations(ranks, horizons):
    start = peak = ranks[0]
    below = current = longest = behind = tied = ahead = ahead_but_below = 0
    for level in ranks[1:]:
        comparison = _sign(level, start)
        behind += comparison < 0
        tied += comparison == 0
        ahead += comparison > 0
        if level < peak:
            below += 1
            current += 1
            longest = max(longest, current)
            ahead_but_below += comparison > 0
        else:
            peak = level
            current = 0

    waits = _first_waits(ranks)
    counts = {}
    for h in horizons:
        eligible = max(0, len(ranks) - h)
        counts[str(h)] = dict(
            eligible=eligible,
            no_return=sum(wait is None or wait > h for wait in waits[:eligible]),
        )
    return dict(
        status="OK", below=below, longest=longest, open=int(current > 0),
        behind=behind, tied=tied, ahead=ahead, finish_sign=_sign(ranks[-1], start),
        ahead_but_below=ahead_but_below, horizons=counts,
    )


def relative(c):
    """Сводные сроки внутри каждой пары по готовым относительным рангам"""
    n = c.get("months")
    if n is not None:
        feed.require(type(n) is int and n == feed.MONTHS, "горизонт")
    series = c.get("relative") or {}
    pairs = {}
    for pair in feed.PAIRS:
        ranks = series.get(pair)
        if ranks is None or n is None:
            pairs[pair] = dict(status="UNKNOWN", reason="MISSING_RELATIVE_RANKS")
            continue
        feed.require(len(ranks) == n + 1, "число оценок")
        if any(v is None for v in ranks):
            pairs[pair] = dict(status="UNKNOWN", reason="MISSING_RELATIVE_RANKS")
            continue
        feed.require(all(type(v) is int for v in ranks), "ранги")
        pairs[pair] = _durations(ranks, feed.HORIZONS)
    if any(row["status"] == "UNKNOWN" for row in pairs.values()):
        return dict(status="UNKNOWN", reason="MISSING_INPUT", n=n, pairs=pairs)
    return dict(status="OK", n=n, pairs=pairs)


def _terminal_order(pairs):
    if any(row["status"] != "OK" for row in pairs.values()):
        return dict(status="UNKNOWN", reason="MISSING_RELATIVE_RANKS")
    for pair, row in pairs.items():
        left, right = pair.split("-")
        expected = _sign(R215_ORDER.index(right), R215_ORDER.index(left))
        feed.require(row["finish_sign"] == expected, "итоговый порядок R215")
    return dict(status="OK", books=list(R215_ORDER))


def _summary(result):
    main = {}
    for pair in ("B-M", "H-M"):
        row = result["pairs"][pair]
        if row["status"] == "UNKNOWN":
            main[pair] = dict(status="UNKNOWN", reason=row["reason"])
        else:
            main[pair] = {k: row[k] for k in (
                "below", "longest", "open", "behind", "tied", "ahead",
                "finish_sign", "ahead_but_below", "horizons",
            )}
    return dict(
        n=result["n"], primary=main, terminal_order_r215=_terminal_order(result["pairs"]),
        scope="Счетчики по месячным закрытиям STRICT. Последний незавершенный участок цензурирован справа",
    )


def _panel(result):
    rows = []
    for pair, row in result["pairs"].items():
        if row["status"] == "UNKNOWN":
            rows.append([pair] + ["UNKNOWN"] * 5)
            continue
        start = " / ".join(str(row[k]) for k in ("behind", "tied", "ahead"))
        waits = " / ".join(str(row["horizons"][str(h)]["no_return"]) for h in feed.HORIZONS)
        rows.append([
            pair, str(row["below"]), str(row["longest"]),
            "Да" if row["open"] else "Нет", start, waits,
        ])
    hm = result["pairs"]["H-M"]
    bm = result["pairs"]["B-M"]
    sentences = []
    if hm["status"] == "OK":
        sentences.append(
            f'H-M ниже лучшего прежнего отношения в {hm["below"]} из {result["n"]} закрытий'
        )
    if bm["status"] == "OK":
        sentences.append(f'Наибольший наблюдаемый срок подряд для B-M равен {bm["longest"]} месяцам')
    return dict(
        title="Сколько месяцев сохранялось относительное отставание",
        answer=". ".join(sentences) or "Итоговые счетчики UNKNOWN",
        columns=[
            "Пара", "Ниже вершины, мес.", "Максимум подряд, мес.", "Эпизод открыт",
            "Ниже / равно / выше старта, мес.", "Без возврата за 12 / 36 / 60 мес., входов",
        ],
        rows=rows,
        note=(
            "Левая книга относительно правой. Для вершины и старта считаются 270 месячных закрытий. "
            "Полных входов на горизонтах 12, 36 и 60 месяцев соответственно 259, 235 и 211. "
            "Касание считается возвратом. Открытый эпизод обрывается на конце наблюдения"
        ),
    )


def study():
    (c,) = feed.cases()
    result = relative(c)
    return dict(cases={"STRICT": result}, summary=_summary(result), panel=_panel(result))
