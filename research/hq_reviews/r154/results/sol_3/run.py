"""Одна проверка пяти уровней доступности выручки без чтения исходов"""

import csv
from itertools import combinations
import json
from math import fsum, isfinite
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import EPS, aggregate, measure, required_proceeds


RATES = (0, 25, 50, 75, 100)
TARGET = 0.8
SUPPORT = 5
TERMS = ("cash", "sales", "total", "a", "b", "hold", "caps")


class Stop(ValueError):
    """Причина остановки, которую можно публиковать"""


def check_money(row, pct):
    cash, sales, total, a, b = (row[key] for key in TERMS[:5])
    net_sales = (1 - b) * sales
    available = cash + pct / 100 * net_sales
    expected = min(total, available / (1 + a))
    expected_a = 1 - a * expected - b * sales
    if (
        not all(isfinite(x) for x in (expected, row["budget"], row["A"]))
        or row["A"] <= 0
        or abs(row["budget"] - expected) > EPS
        or abs(row["A"] - expected_a) > EPS
    ):
        raise Stop("Нарушена денежная формула или оценка капитала после затрат")
    if row["ready"]:
        threshold = required_proceeds(cash, total, a, net_sales)
        # При полном доступе у структуры E остаются деньги
        if threshold is None or threshold > 1 + EPS:
            raise Stop("План E не оплачивается при полной доступности выручки")


def enough(values):
    return sum(abs(x) > EPS for x in values) >= SUPPORT


def supported(columns, rates):
    # Проверяем отклонения от известной полной доли, денежные остатки
    # и восстановимые сравнения одновременно выпускаемых величин
    vectors = [v for pct in rates for v in columns[pct]]
    if any(not enough(v) for v in vectors):
        return False
    for first, second in combinations(vectors, 2):
        if not enough(a - b for a, b in zip(first, second, strict=True)):
            return False
    for low, mid, high in combinations((*rates, 100), 3):
        part = (mid - low) / (high - low)
        for left, center, right in zip(columns[low], columns[mid], columns[high], strict=True):
            residual = (
                b - ((1 - part) * a + part * c)
                for a, b, c in zip(left, center, right, strict=True)
            )
            if not enough(residual):
                return False
    return True


def mark_full_identity(level, active_months):
    if level["full"] != active_months:
        return False
    level.update(equity=TARGET, uncovered=0.0, money_status="IDENTITY")
    return True


def publish_means(by_rate, observations):
    columns = {}
    for pct, months in observations.items():
        gaps = tuple(TARGET - m.equity for m in months)
        uncovered = tuple(m.uncovered for m in months)
        columns[pct] = gaps, uncovered, tuple(a - b for a, b in zip(gaps, uncovered, strict=True))
    # При полной оплате по модели доля E задана и непокрытых покупок нет
    columns[100] = ((0.0,) * len(observations[100]),) * 3

    released = []
    for level in by_rate:
        pct = level["proceeds_pct"]
        months = observations[pct]
        if mark_full_identity(level, len(months)):
            continue
        if enough(m.equity for m in months) and supported(columns, (*released, pct)):
            released.append(pct)
            level.update(
                uncovered=fsum(m.uncovered for m in months) / len(months), money_status="OK"
            )
        else:
            level.update(equity=None, uncovered=None, money_status="SUPPRESSED")


def analyze(panels):
    calendar = None
    envelope = None
    previous = None
    by_rate = []
    transitions = []
    observations = {}
    for pct, rows in zip(RATES, panels, strict=True):
        dates = tuple((row["day"], row["end"], bool(row["ready"])) for row in rows)
        terms = tuple(tuple(row[key] for key in TERMS) for row in rows)
        if calendar is None:
            if len({day for day, _, _ in dates}) != len(dates):
                raise Stop("Месяц повторяется в общей шкале")
            calendar = dates
            envelope = terms
        elif calendar != dates or envelope != terms:
            raise Stop("При смене доли выручки изменился календарь или исходный пакет")

        for row in rows:
            check_money(row, pct)
        months = tuple(measure(row) for row in rows if row["ready"])
        if not months:
            raise Stop("В календаре отсутствуют активные месяцы")
        if pct == 100 and any(
            not m.full or m.changed or abs(m.equity - TARGET) > EPS for m in months
        ):
            raise Stop("Полный доступ к выручке не восстановил структуру E")

        result = aggregate(months)
        by_rate.append({"proceeds_pct": pct, **result})
        observations[pct] = months
        if previous is not None:
            paired = tuple(zip(previous, months, strict=True))
            if any(
                y.uncovered > x.uncovered + EPS or y.equity + EPS < x.equity
                or (x.full and not y.full)
                for x, y in paired
            ):
                raise Stop("При большей доступности выручки сократилось финансирование")
            transitions.append({
                "from_pct": pct - 25,
                "to_pct": pct,
                "choice_gained": sum(not x.choice and y.choice for x, y in paired),
                "choice_lost": sum(x.choice and not y.choice for x, y in paired),
            })
        previous = months
    publish_means(by_rate, observations)
    return {
        "status": "OK",
        "months": len(calendar),
        "active_months": len(previous),
        "levels": by_rate,
        "transitions": transitions,
        "funding_monotone": True,
        "growth_status": "UNKNOWN",
    }


def section(summary):
    if summary["status"] == "STOP":
        return "# Проверка доступности покупок\n\nSTOP - " + summary["reason"] + "\n"

    def show_pct(value):
        return "подавлено" if value is None else f"{100 * value:.2f}%".replace(".", ",")

    lines = [
        "# Когда доступность выручки меняет выбор покупок",
        "",
        "На каждом сигнале продажи S, границы покупок dᵢ и свободная касса C заданы "
        "в долях входящего капитала. При расходах a и b на единицу покупки и продажи "
        "чистые поступления равны Z = (1 − b)S",
        "",
        "Полный план E стоит (1 + a)D, где D = ∑dᵢ. Если касса покрывает расходы, ρ* = 0. "
        "При положительном дефиците и Z > 0 порог равен ρ* = ((1 + a)D − C)/Z. "
        "План доступен при ρ ≥ ρ*. Значение ρ* > 1 означает нехватку даже после выплаты. "
        "Если Z = 0, положительный дефицит не зависит от доли ρ",
        "",
        "Доступный номинал P = min(D, (C + ρZ)/(1 + a)) не убывает по ρ. "
        "Доля акций (∑hᵢ + P)/(1 − aP − bS) тоже не убывает, поскольку рост P "
        "увеличивает числитель и не увеличивает положительный знаменатель",
        "",
        "При P = 0 все покупки нулевые, при P = D все границы заполнены. "
        "Если положительна одна граница, она однозначно получает весь P. "
        "При 0 < P < D и двух положительных границах пропорциональная покупка "
        "pᵢ = dᵢP/D лежит строго между нулем и dᵢ на каждой такой бумаге. "
        "Малый перенос из одной позиции в другую дает второй допустимый пакет. "
        "Расчет применяет допуск 10⁻¹⁰ к объему, недобору, границам и сравнению H с B",
        "",
        "В вымышленном примере при P = 0,10 и единственной границе 0,20 "
        "допустим один пакет. При двух границах по 0,10 тот же недобор 0,10 "
        "оставляет выбор. Можно отдать всю сумму первой бумаге или второй",
        "",
        f"В выборке разработки США с декабря 1996 по июнь 2019 года "
        f"{summary['months']} отдельных месячных переходов, из них {summary['active_months']} "
        "активных. Сводка рассчитана по активным месяцам "
        "при комиссии 10 б.п. на сторону, без сдвига цены. Недобор покупок указан "
        "до расходов в процентах входящего капитала, доля акций измерена после их оплаты",
        "",
        "| Доступная выручка | Полный E | Ограничен | Есть выбор | Разные H и B | "
        "Средняя доля акций | Средний недобор покупок |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for level in summary["levels"]:
        lines.append(
            f"| {level['proceeds_pct']}% | {level['full']} | {level['limited']} | "
            f"{level['choice']} | {level['changed']} | {show_pct(level['equity'])} | "
            f"{show_pct(level['uncovered'])} |"
        )
    baseline = summary["levels"][0]
    first_full = next(
        level for level in summary["levels"] if level["full"] == summary["active_months"]
    )
    lines += [
        "",
        f"При 0% выручки выбор распределения оставался в {baseline['choice']} из "
        f"{summary['active_months']} активных месяцев. H и B выбрали разные покупки в "
        f"{baseline['changed']} из {summary['active_months']} месяцев. Полный E во всех "
        f"активных месяцах впервые получен при {first_full['proceeds_pct']}% "
        "среди проверенных уровней",
        "",
        "| Соседние уровни | Выбор появился | Выбор пропал |",
        "| --- | ---: | ---: |",
    ]
    for jump in summary["transitions"]:
        lines.append(
            f"| {jump['from_pct']}% → {jump['to_pct']}% | "
            f"{jump['choice_gained']} | {jump['choice_lost']} |"
        )
    if all(jump["choice_gained"] == 0 for jump in summary["transitions"]):
        lines += [
            "",
            "При переходе на следующий уровень выручки выбор ни разу не появился",
        ]
    lines += [
        "",
        "Рост доступной суммы может открыть выбор, когда P становится положительным, "
        "и закрыть его, когда P доходит до D. В общем случае число дат с выбором "
        "и различиями H и B может "
        "как расти, так и падать. Обе очередности могут дать один пакет даже при наличии выбора",
        "",
        "Полная оплата восстанавливает заданные 80% в акциях и нулевой недобор "
        "в пределах допуска. Эти значения в таблице следуют из структуры E",
        "",
        "Результат относится к дробным номиналам отдельных проб из общего состояния M. "
        "Доля ρ задает условную доступность чистой выручки на момент покупки. "
        "Доказательство зачисления и влияние на рост капитала остаются UNKNOWN",
    ]
    if any(level["money_status"] == "SUPPRESSED" for level in summary["levels"]):
        lines += [
            "",
            "Часть средних подавлена по правилу пяти месяцев с ненулевым вкладом, "
            "включая разности публикуемых величин",
        ]
    return "\n".join(lines) + "\n"


def write(out, summary):
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary), encoding="utf-8")
    if summary["status"] == "OK":
        for name in ("levels", "transitions"):
            rows = summary[name]
            with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)


def main(root, out, data):
    if out.resolve().is_relative_to(root.resolve()):
        raise SystemExit("Каталог выхода должен быть вне рабочей копии")
    out.mkdir()
    sys.path.insert(0, str(root / "research" / "hq_reviews"))
    try:
        from r154 import feed

        if feed.CASH != RATES or feed.EPS != EPS:
            raise Stop("Изменились уровни доступности или допуск")
        summary = analyze(
            tuple(feed.walk(data, with_close=False, rho_pct=pct, slip_bp=0))
            for pct in feed.CASH
        )
        if (summary["months"], summary["active_months"]) != (270, 205):
            raise Stop("Не подтверждена опора в 270 переходов и 205 активных месяцев")
    except Stop as exc:
        summary = {"status": "STOP", "reason": str(exc)}
    except (ImportError, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        summary = {"status": "STOP", "reason": "Тип ошибки входа " + type(exc).__name__}
    write(out, summary)
    return 0 if summary["status"] == "OK" else 1


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
