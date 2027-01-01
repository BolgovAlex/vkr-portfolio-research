"""Эмпирическое сравнение конечных сумм на истории США с дробными позициями"""

import argparse
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r197 import feed
from r197.feed import require
from r197.results.astra.api import concave
from r197.results.sol_1.api import order
from r197.results.sol_2.api import profile, describe
from r197.results.sol_3.api import deficits
from r197.results.sol_4.api import sensitivity


def limit(mean, peak):
    """Порог для строгого преимущества слева и отношение к точке равенства"""
    require(peak >= max(mean, 0), "предел выигрыша")
    if mean > 0:
        return "ALREADY", Q(1)
    if peak == 0:
        return "NEVER", None
    return "ABOVE", 1 - mean / peak


def deficit_change(row, a, b, z):
    return max(0, z - row.value[b]) - max(0, z - row.value[a])


def analyze(group, a, b):
    p = profile(group, a, b)
    d = deficits(group, a, b)
    o = order(group, a, b)
    c = concave(group, a, b)
    s = sensitivity(group, a, b)
    if any(v["status"] == "UNKNOWN" for v in (p, d, o, c, s)):
        raise ValueError("UNKNOWN недостаточно данных")
    require(all(v["status"] == "PASS" for v in (p, d, o, c, s)), "сравнение")
    mean = Q(p["mean_delta"])
    peak = Q(d["max_delta"])
    z = Q(d["max_at"])
    extra = Q(c["supplement"])
    first = Q(o["first_supplement"])
    paired = Q(o["paired_supplement"])
    require(
        mean == Q(d["mean_delta"]) == Q(c["mean_delta"])
        and p["n"] == o["n"] == d["n"] == len(group),
        "масштаб",
    )
    require(
        extra == Q(s["baseline"]) and 0 <= extra <= first <= paired, "порядок добавок"
    )
    require((extra == 0) == c["holds"] == (Q(d["min_delta"]) >= 0), "доминирование")
    require(
        peak * len(group) == sum(deficit_change(g, a, b, z) for g in group),
        "порог цели",
    )
    mode, r = limit(mean, peak)
    return dict(
        a=a,
        b=b,
        years=group[0].years,
        profile=p,
        deficits=d,
        order=o,
        concave=c,
        sensitivity=s,
        mean=mean,
        peak=peak,
        z=z,
        mode=mode,
        ratio=r,
        extra=extra,
        first=first,
        paired=paired,
    )


def decimal(q, digits=2):
    q = Q(q)
    with localcontext() as ctx:
        ctx.prec = max(36, len(str(abs(q.numerator))) + digits + 3)
        return f"{D(q.numerator) / D(q.denominator):,.{digits}f}".replace(
            ",", " "
        ).replace(".", ",")


def target(group, a, b, capital, goal, weight):
    require(
        type(capital) is int
        and capital > 0
        and goal >= 0
        and (goal * 100) % 1 == 0
        and weight >= 1,
        "сумма, цель или вес",
    )
    scale = Q(capital, feed.CAPITAL)
    losses = []
    for name in (a, b):
        values = [max(Q(0), goal - g.value[name] * scale) for g in group]
        losses.append((sum(x > 0 for x in values), sum(values) / len(group)))
    delta = losses[1][1] - losses[0][1]
    mean = scale * sum(g.value[a] - g.value[b] for g in group) / len(group)
    return losses, delta, mean + (weight - 1) * delta


def cent_limit(group, report, capital):
    """На каждом линейном участке оптимум на ближайшем к узлу центе"""
    a, b = report["a"], report["b"]
    scale = Q(capital, feed.CAPITAL)
    candidates = {0}
    for g in group:
        for name in (a, b):
            c = g.value[name] * scale * 100
            candidates.update((c // 1, -(-c // 1)))

    def diff(z):
        return sum(deficit_change(g, a, b, z) for g in group) / len(group)

    peak, neg_z = max((diff(z), -z) for z in (Q(c, 100) / scale for c in candidates))
    require(peak <= report["peak"], "сетка целей")
    mode, threshold = limit(report["mean"], peak)
    return mode, threshold, -neg_z * scale


def render(group, report, capital, goal, weight):
    a, b = report["a"], report["b"]
    losses, delta, score = target(group, a, b, capital, goal, weight)
    mode, threshold, z = cent_limit(group, report, capital)
    winner = lambda x: a if x > 0 else b if x < 0 else "равенство"
    text = [
        "История США  /  1997-2018  /  Дробные позиции  /  Расходы 0,03% на сторону",
        "H - исторический Келли, B - бустинг, M - Марковиц, E - равные веса",
        describe(report["profile"], a, b, report["years"], capital),
        "",
        f"Цель {decimal(goal)} USD. Средняя нехватка по всем отрезкам",
    ]
    for name, (count, m) in zip((a, b), losses):
        text.append(f"{name}   {decimal(m)} USD   ниже цели {count} из {len(group)}")
    text += [
        f"По меньшей нехватке - {winner(delta)}",
        f"При весе доллара до цели {weight} и после цели 1 - {winner(score)}",
        f"Разность средних полезностей {a} минус {b} в условных единицах   {decimal(score, 8 if 0 < abs(score) < Q(1, 100) else 2)}",
        "",
    ]
    if mode == "ABOVE":
        text.extend(
            [
                f"Чтобы {a} опередил {b} хотя бы для одной цели в целых центах, нужен вес выше порога",
                f"Порог около {decimal(threshold, 6)}. Пример цели на границе {decimal(z)} USD",
            ]
        )
    elif mode == "NEVER":
        text.append(
            f"Ни при одной цели в целых центах и конечном весе от 1 у {a} нет строгого преимущества над {b}"
        )
    else:
        text.append(f"По средней сумме при весе 1 уже выше {a}")
    text.extend(
        [
            "",
            "Сравниваются сохраненные счета. Суммы масштабированы, даты могут пересекаться",
            "Оценки на данных разработки, без прогноза будущих результатов и новых сделок",
        ]
    )
    return "\n".join(text)


def main(argv=None):
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument("--pair", default="B-H", choices=feed.DIRECTIONS)
    cmd.add_argument("--years", type=int, default=1, choices=feed.HORIZONS)
    cmd.add_argument(
        "--capital", type=int, default=100000, help="начальная шкала, целые USD"
    )
    cmd.add_argument(
        "--goal", help="цель в USD с точностью до цента, по умолчанию начальная сумма"
    )
    cmd.add_argument(
        "--weight",
        default="1",
        help="ценность доллара до цели относительно доллара выше цели, от 1",
    )
    args = cmd.parse_args(argv)
    try:
        g = feed.outcomes()[args.years]
        report = analyze(g, *args.pair.split("-"))
        print(
            render(
                g,
                report,
                args.capital,
                Q(args.goal if args.goal is not None else args.capital),
                Q(args.weight),
            )
        )
    except FileNotFoundError:
        sys.exit("UNKNOWN нет истории")
    except (ValueError, TypeError, ArithmeticError, KeyError, OSError) as exc:
        sys.exit(
            str(exc)
            if str(exc).startswith(("STOP ", "UNKNOWN "))
            else "STOP формат сравнения"
        )


if __name__ == "__main__":
    main()
