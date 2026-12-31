"""Проверка двух исходных способов сокращения на общей кассовой шкале"""

from collections import Counter, defaultdict
from itertools import combinations
import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FEE, MODES, ONE, ZERO, coordinates, funded_vectors, speeds_and_cap


BOOKS = ("H", "B", "M")
PCTS = (0, 50, 100)
EPS = Q(1, 10**10)
FIELDS = ("book", "day", "ready", "status", "c", "x", "e", "a", "due", "remaining", "clip", "ray")
STOP_REASONS = {"BALANCE", "COVERAGE", "DUPLICATE_SIGNAL", "FUNDING_INTERSECTION",
                "FUNDING_MAXIMUM", "FULL_REFERENCE", "PROTECTION", "SCOPE"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def settled_cash(point, share):
    return point["cash"] - (1 - share) * (1 - FEE) * point["sells"]


def verified_point(feed, row, mode, answer, share):
    plan = row[mode]
    if answer.q == plan["q"]:
        point = plan
    else:
        point = feed.point(row, answer.q)
        require(answer.margin == 0, "FUNDING_INTERSECTION")
        target = plan["q"]
        speed, cap = speeds_and_cap(target, mode)
        # Проверяем строго отрицательный запас справа на том же участке
        right = cap
        for c, goal, step in zip(row["c"], target, speed, strict=True):
            if goal:
                if c < goal and c > answer.parameter * step:
                    right = min(right, c / step)
                if goal > answer.parameter * step:
                    right = min(right, goal / step)
        require(answer.parameter < right, "FUNDING_MAXIMUM")
        probe_q = coordinates(target, mode, (answer.parameter + right) / 2)
        require(settled_cash(feed.point(row, probe_q), share) < 0, "FUNDING_MAXIMUM")

    require(answer.margin == settled_cash(point, share) and answer.margin >= 0, "BALANCE")
    require(min(point["margins"]) >= 0, "PROTECTION")
    require(share != 1 or answer.q == plan["q"], "FULL_REFERENCE")
    return point


def record(slot, row, points, baseline):
    slot["common"] += 1
    slot["active"] += bool(row["ready"])
    clip, ray = points["clip"], points["ray"]
    gap = clip["stock"] - ray["stock"]
    if gap > 0:
        slot["clip_larger"] += 1
    elif gap < 0:
        slot["ray_larger"] += 1
    else:
        slot["equal"] += 1
    slot["clip_material"] += gap > EPS
    slot["ray_material"] += gap < -EPS
    slot["base_advantage"] += baseline > 0
    slot["base_material"] += baseline > EPS
    slot["advantage_lost"] += baseline > 0 and gap == 0
    slot["sign_reversed"] += baseline > 0 and gap < 0
    slot["material_lost"] += baseline > EPS and abs(gap) <= EPS
    slot["material_reversed"] += baseline > EPS and gap < -EPS

    for mode, point in points.items():
        slot[f"{mode}_cut"] += point["q"] != row[mode]["q"]
        slot[f"{mode}_no_buy"] += point["buys"] == 0
    if clip["buys"] > 0 and ray["buys"] > 0:
        slot["buy_both"] += 1
    elif clip["buys"] > 0:
        slot["buy_only_clip"] += 1
    elif ray["buys"] > 0:
        slot["buy_only_ray"] += 1
    else:
        slot["buy_neither"] += 1
    slot["clip_buys_more"] += clip["buys"] > ray["buys"]
    slot["ray_buys_more"] += ray["buys"] > clip["buys"]
    return gap


def enough(series):
    return sum(abs(value) > EPS for value in series) >= 5


def independent_from_open_basis(anchors, candidates):
    """Проверка независимости в любой четверке из восьми блоков дат"""
    import numpy as np

    if not candidates or len(candidates[0]) < 8:
        return False

    def normalized(columns):
        values = np.asarray(columns, dtype=float).T
        norms = np.linalg.norm(values, axis=0)
        return values[:, norms > 0] / norms[norms > 0]

    base = normalized(anchors)
    new = normalized(candidates)
    if new.shape[1] != len(candidates):
        return False
    together = np.column_stack((base, new))

    def rank(data):
        return np.count_nonzero(np.linalg.svd(data, compute_uv=False) > 1e-9)

    blocks = np.array_split(np.arange(len(base)), 8)
    for selection in combinations(blocks, 4):
        idx = np.concatenate(selection)
        if rank(together[idx]) != rank(base[idx]) + len(candidates):
            return False
    return True


def disclosure(gaps, anchors, common):
    """Показать изменение преимущества к полному расчету при достаточной опоре"""
    accepted = []
    output = {}
    base = gaps[100]
    for pct in (0, 50):
        current = gaps[pct]
        change = [a - b for a, b in zip(current, base, strict=True)]
        status = "UNKNOWN" if not common else "SUPPRESSED"
        value = None
        if common and not any(change):
            status, value = "STRUCTURAL_ZERO", 0.0
        elif (common and enough(current) and enough(change)
              and all(enough(a - b for a, b in zip(change, prior, strict=True)) for prior in accepted)
              and independent_from_open_basis(anchors, [*accepted, change])):
            accepted.append(change)
            status = "OK"
            value = round(float(100 * sum(change, ZERO) / common), 6)
        output[f"pct_{pct}"] = dict(value_pp=value, status=status, denominator=common)
    return output


def summarize(rows, feed, expected_days):
    signals = [{key: row[key] for key in FIELDS} for row in rows]
    scope = feed.scope(signals)
    counts = defaultdict(Counter)
    months = defaultdict(set)
    daily = {pct: defaultdict(Q) for pct in PCTS}
    anchor = defaultdict(dict)
    for row in signals:
        book, day = row["book"], row["day"]
        require(book in BOOKS and book not in months[day], "DUPLICATE_SIGNAL")
        months[day].add(book)
        stopped = row["status"] == "STOP"
        require(stopped == (row["clip"] is None) == (row["ray"] is None), "SCOPE")
        anchor[book, "raw"][day] = sum(row["x"], ZERO)
        anchor[book, "ordinary"][day] = sum(row["a"], ZERO)
        for key in ("stock", "high"):
            for mode in MODES:
                anchor[book, mode, key][day] = row[mode][key] if not stopped else ZERO
        if stopped:
            for pct in PCTS:
                counts[book, pct]["stop"] += 1
            continue

        base = row["clip"]["stock"] - row["ray"]["stock"]
        require(base >= 0, "FULL_REFERENCE")
        for pct in PCTS:
            share = Q(pct, 100)
            result = funded_vectors(row, pct)
            points = {mode: verified_point(feed, row, mode, answer, share) for mode, answer in result.items()}
            daily[pct][day] += record(counts[book, pct], row, points, base)

    require(set(months) == set(expected_days) and all(books == set(BOOKS) for books in months.values()), "COVERAGE")
    table = []
    headers = ("common", "active", "stop", "base_advantage", "base_material",
               "clip_larger", "equal", "ray_larger", "clip_material", "ray_material",
               "advantage_lost", "sign_reversed", "material_lost", "material_reversed",
               "clip_cut", "ray_cut", "clip_no_buy", "ray_no_buy",
               "buy_both", "buy_only_clip", "buy_only_ray", "buy_neither", "clip_buys_more", "ray_buys_more")
    for book in BOOKS:
        for pct in PCTS:
            n = counts[book, pct]
            require(n["common"] + n["stop"] == len(months) and n["stop"] == scope[book]["STOP"], "SCOPE")
            require(n["clip_larger"] + n["equal"] + n["ray_larger"] == n["common"], "SCOPE")
            require(sum(n[k] for k in ("buy_both", "buy_only_clip", "buy_only_ray", "buy_neither")) == n["common"], "SCOPE")
            table.append(dict(book=book, available_pct=pct, **{k: n[k] for k in headers}))

    dates = tuple(expected_days)
    gaps = {pct: [daily[pct][d] for d in dates] for pct in PCTS}
    anchors = [[ONE for _ in dates], *([values[d] for d in dates] for values in anchor.values())]
    anchors.append(gaps[100])
    common = sum(counts[book, 100]["common"] for book in BOOKS)
    metrics = disclosure(gaps, anchors, common)
    return dict(status="OK", actual_settlement="UNKNOWN", annual_var="UNKNOWN", scope=scope,
                dates=len(dates), funding=table, change_from_full=metrics)


def metric_text(metric):
    if metric["value_pp"] is None:
        return "изменение скрыто по порогу публикации" if metric["status"] == "SUPPRESSED" else "изменение UNKNOWN"
    value = metric["value_pp"]
    if value == 0:
        return "преимущество сохранилось"
    verb = "снизилось" if value < 0 else "выросло"
    return f"преимущество {verb} на " + f"{abs(value):.5f}".replace(".", ",") + " п.п. входящего капитала"


def section(result):
    by_pct = {}
    lines = [
        "# Сохраняет ли преимущество единый потолок при задержке выручки",
        "",
        f"На {result['dates']} датах США с декабря 1996 по июнь 2019 сравнили два способа "
        "сокращения из одного входящего состояния каждого счета H, B и M. Комиссия в обоих "
        "случаях равна 10 б.п. на сторону",
        "",
        "| Доступность выручки | Общая база | Номинал выше с потолком | Поровну | "
        "Номинал выше с пропорцией | Прежнее преимущество исчезло | Прежнее преимущество сменило знак |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for pct in PCTS:
        rows = [r for r in result["funding"] if r["available_pct"] == pct]
        total = {key: sum(r[key] for r in rows) for key in rows[0] if key not in ("book", "available_pct")}
        by_pct[pct] = total
        cells = (total["common"], total["clip_larger"], total["equal"], total["ray_larger"],
                 total["advantage_lost"], total["sign_reversed"])
        lines.append(f"| {pct}% | " + " | ".join(map(str, cells)) + " |")

    zero = by_pct[0]
    full = by_pct[100]
    m0 = result["change_from_full"]["pct_0"]
    m50 = result["change_from_full"]["pct_50"]
    lines += [
        "",
        f"При полном расчете номинал с потолком был строго выше на {full['clip_larger']} парах "
        f"«счет, дата». Без выручки на {zero['advantage_lost']} из них номиналы сравнялись, "
        f"а на {zero['sign_reversed']} выше оказался номинал с пропорцией. "
        f"При пороге 10⁻¹⁰ входящего капитала содержательная смена знака произошла "
        f"на {zero['material_reversed']} из {full['base_material']} пар с исходным преимуществом, "
        f"при доступности половины выручки - на {by_pct[50]['material_reversed']}. "
        f"Без выручки оба способа сохранили возможность покупки на {zero['buy_both']} парах. "
        f"Число исходных STOP равно {full['stop']}",
        "",
        f"Изменение среднего номинального преимущества измерено относительно полного расчета "
        f"на {m0['denominator']} общих допустимых парах, включая денежные месяцы. "
        f"При доступности 0% {metric_text(m0)}, при доступности 50% {metric_text(m50)}",
        "",
        "На текущем сигнале доступные деньги после покупки равны 1 − Σc − e плюс доступная доля "
        "чистых продаж (1 − f)L минус платеж (1 + f)P. При росте потолка t или пропорционального "
        "масштаба покупки по отметке не убывают, а выручка не растет. Узлы потолка возникают при "
        "достижении исходной цели и при смене продажи покупкой. На каждом участке запас линейный. "
        "Берем последний допустимый параметр, в том числе правый край участка с нулевым запасом",
        "",
        "В пределах каждого исходного защищенного пути запасы до двух сроков и двух лимитов "
        "сохраняются при движении к нулю. На участке потолка крупнейшая позиция растет на единицу "
        "на единицу t, а его сумма растет на число еще не насыщенных позиций. Издержки меняются "
        "не более чем на 0,001 на единицу изменения номинала. Поэтому оба срока и оба лимита "
        "дают верхние границы. По пропорциональному пути те же запасы вогнуты по масштабу. "
        "Отложенное чистое поступление входит в защиту ближайшей оценки после гарантированного погашения",
        "",
        "Вымышленный пример. Старые позиции составляют 45%, 45% и 0% капитала, обязательный выход "
        "равен 9%. Предложение составляет 9%, 9% и 4%, пороги сроков равны 94% и 95%. "
        "При полном расчете потолок сохраняет около 9,80% капитала в акциях, пропорциональное "
        "сокращение - около 8,80%. До зачисления продаж свободен 1% капитала. Покупается только "
        "третья бумага, ее номинал после учета комиссии упирается в 10/1001 капитала. "
        "Потолок тогда оставляет 30/1001 капитала в акциях, пропорция - 55/1001. "
        "Знак меняется при одинаковом объеме покупки",
        "",
        "Результат характеризует два заданных способа. Оптимальность при задержке выручки "
        "среди всех структур, фактическое зачисление и годовой VaR остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    with (out / "funding.csv").open("w", newline="", encoding="utf-8") as file:
        rows = result["funding"]
        table = csv.DictWriter(file, fieldnames=tuple(rows[0]))
        table.writeheader()
        table.writerows(rows)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r147 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            days = feed.DAYS[:-1]
            require(len(days) == 270 and feed.BOOKS == BOOKS and feed.rates(0) == (FEE, FEE), "COVERAGE")
            result = summarize(feed.walk(data), feed, days)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in STOP_REASONS else type(error).__name__
            stop = dict(status="STOP", reason=reason, scope=None, actual_settlement="UNKNOWN", annual_var="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(f"# STOP\n\nПричина остановки {reason}. Результат UNKNOWN\n", encoding="utf-8")
            raise SystemExit(1) from None
    write(out, result)


if __name__ == "__main__":
    main()
