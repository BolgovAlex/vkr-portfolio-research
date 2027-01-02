"""ES95 по наборам и по объединению с одинаковой кратностью окон"""

from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r218 import feed


def _threshold(loss):
    return sorted(loss, reverse=True)[len(loss) // 20]


def _at(loss, t):
    """Числитель при пороге t, знаменатель равен числу окон"""
    return len(loss) * t + 20 * sum(x - t for x in loss if x > t)


def _book(loss, sets, copies):
    feed.require(len(loss) == feed.WINDOWS and all(type(x) is int for x in loss),
                 "размер и масштаб потерь")
    t = _threshold(loss)
    pooled = _at(loss, t)
    scores = []
    gap = 0
    for starts in sets:
        sample = [loss[i] for i in starts]
        own = _at(sample, _threshold(sample))
        scores.append(own)
        extra = _at(sample, t) - own
        # Единый порог подходит при любой связке, если она вмещает остаток массы
        fits = 20 * sum(x > t for x in sample) <= len(sample) <= 20 * sum(x >= t for x in sample)
        feed.require(extra >= 0 and (extra == 0) == fits, "минимум по порогу")
        gap += extra
    feed.require(sum(scores) + gap == copies * pooled, "равный охват")
    return scores, pooled, gap


def tails(c):
    """Знаки для шести пар и четырех счетов одной схемы"""
    n, copies, sets = c["n"], c["copies"], c["sets"]
    feed.require(feed.SCHEMES.get(c["id"]) == (n, copies), "схема")
    feed.validate(c["id"], sets)
    denominator = feed.SIZE * n
    feed.require(denominator == feed.WINDOWS * copies, "кратность")

    scores, pooled, books = {}, {}, {}
    for k in feed.BOOKS:
        scores[k], pooled[k], gap = _book(c["books"][k]["loss"], sets, copies)
        books[k] = {"gap_sign": feed.sign(gap, denominator)}

    totals = {k: sum(v) for k, v in scores.items()}
    pairs = {}
    labels = ("negative", "zero", "positive")
    for pair in feed.PAIRS:
        left, right = pair.split("-")
        own = dict.fromkeys(labels, 0)
        for x, y in zip(scores[left], scores[right]):
            own[labels[1 + feed.sign(x - y, feed.SIZE)]] += 1
        pairs[pair] = {
            "own": own,
            "mean_sign": feed.sign(totals[left] - totals[right], denominator),
            "pooled_sign": feed.sign(pooled[left] - pooled[right], feed.WINDOWS),
        }
    strict = sum(feed.sign(h - m, feed.SIZE) < 0 and feed.sign(b - m, feed.SIZE) > 0
                 for h, m, b in zip(scores["H"], scores["M"], scores["B"]))
    return {"status": "OK", "n": n, "pairs": pairs, "books": books, "hmb_strict": strict}


def _lower(pair, sign):
    left, right = pair.split("-")
    return {-1: left, 0: "В полосе", 1: right}[sign]


def _panel(cases):
    rows = []
    for pair in feed.PAIRS:
        for name, result in cases.items():
            row = result["pairs"][pair]
            rows.append([name, pair, f"{row['own']['negative']} из {result['n']}",
                         str(row["own"]["zero"]), _lower(pair, row["mean_sign"]),
                         _lower(pair, row["pooled_sign"])])
    even, run = (cases[k] for k in ("EVEN", "RUN"))
    lower = _lower("B-M", even["pairs"]["B-M"]["pooled_sign"])
    return {
        "title": "У кого меньше ES95 по наборам и по всем годовым окнам?",
        "answer": (f"Потери в худших 5% ниже у B, чем у M, в "
                   f"{even['pairs']['B-M']['own']['negative']} из {even['n']} наборов EVEN "
                   f"и в {run['pairs']['B-M']['own']['negative']} из {run['n']} наборов RUN. "
                   f"По всем окнам ниже риск {lower}"),
        "columns": ["Схема", "Пара", "Слева ниже, наборов", "В полосе, наборов",
                    "Ниже средний ES95", "Ниже ES95 по 259 окнам"],
        "rows": rows,
        "note": ("В наборе 21 год без общих месячных переходов. Внутри схемы охват окон "
                 "одинаков. Наборы перекрываются, их частоты не прогнозируют будущий риск"),
    }


def study():
    cases = {c["id"]: tails(c) for c in feed.cases()}
    feed.require(cases.keys() == feed.SCHEMES.keys(), "обе схемы")
    for pair in feed.PAIRS:
        feed.require(len({c["pairs"][pair]["pooled_sign"] for c in cases.values()}) == 1,
                     "знак по всем окнам")
    summary = {
        "comparisons": {
            name: {"n": c["n"], **{
                p: {"lower_count": row["own"]["negative"], "mean_sign": row["mean_sign"],
                    "pooled_sign": row["pooled_sign"]}
                for p, row in c["pairs"].items() if p in ("B-M", "H-M")
            }} for name, c in cases.items()
        },
        "limit": "Число наборов с меньшим ES95 слева. Обе схемы используют одну историю. "
                 "Будущий годовой риск S08 неизвестен",
    }
    return {"cases": cases, "summary": summary, "panel": _panel(cases)}
