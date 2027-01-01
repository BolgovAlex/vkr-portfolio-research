"""Проверка кассы и переходов совместимости без последующих исходов"""

from itertools import pairwise
import json
from math import fsum, isfinite, log1p
from pathlib import Path
import sys


class Stop(ValueError):
    """Причина остановки для открытой сводки"""


FIXED = ("c", "e", "cash", "hold", "caps", "total", "sales", "a", "b")


def money(row, rate):
    from api import EPS

    a, b = row["a"], row["b"]
    if (row["rho_pct"], row["slip_bp"]) != (rate, 0) or (a, b) != (0.001, 0.001):
        raise Stop("Неверное условие доступности, сдвига или комиссии")
    cash, sales, p, d, nav = (row[k] for k in ("cash", "sales", "budget", "total", "A"))
    current, hold, exit_ = row["c"], row["hold"], row["e"]
    gross = fsum((exit_, *(c - h for c, h in zip(current, hold, strict=True))))
    net = (1 - b) * sales
    available = fsum((cash, rate / 100 * net))
    spent = (1 + a) * p
    free = fsum((available, -spent))
    pending = (1 - rate / 100) * net
    fee = fsum((a * p, b * sales))
    residuals = (
        fsum((cash, exit_, *current, -1.0)),
        sales - gross,
        d - fsum(row["caps"]),
        p - min(d, available / (1 + a)),
        nav - fsum((1.0, -fee)),
        nav - fsum((*hold, p, free, pending)),
    )
    if (
        min(p, sales, d) < 0 or nav <= 0 or free < -EPS
        or any(not isfinite(v) or abs(v) > EPS for v in residuals)
    ):
        raise Stop("Нарушено денежное тождество или оплата из доступной кассы")
    return fee


def transitions(panels):
    from api import EPS, RATES, full

    steps = [
        dict(from_pct=left, to_pct=right, budget_up=0, fee_up=0, lost=0, restored=0,
             newly_full=0, restored_at_full=0, unknown=0)
        for left, right in pairwise(RATES)
    ]
    lost_days, restored_days, restored_full_days = set(), set(), set()
    for i, rows in enumerate(zip(*(panels[rate] for rate in RATES), strict=True)):
        base = rows[0]
        scope = tuple(base[k] for k in ("day", "end", "ready", *FIXED))
        fees = []
        for rate, row in zip(RATES, rows, strict=True):
            if tuple(row[k] for k in ("day", "end", "ready", *FIXED)) != scope:
                raise Stop("Условия сравниваются на разных входах или изменились продажи")
            fees.append(money(row, rate))
        for step, pair, charges in zip(steps, pairwise(rows), pairwise(fees), strict=True):
            left, right = pair
            delta = right["budget"] - left["budget"]
            fee_change = charges[1] - charges[0]
            if delta < -EPS or abs(fee_change - left["a"] * delta) > EPS:
                raise Stop("Изменение выручки нарушило баланс покупок и комиссии")
            entered_full = full(right) and not full(left)
            status = left["status"], right["status"]
            lost = status == ("YES", "NO")
            restored = status == ("NO", "YES")
            step["budget_up"] += delta > EPS
            step["fee_up"] += fee_change > EPS
            step["lost"] += lost
            step["restored"] += restored
            step["newly_full"] += entered_full
            step["restored_at_full"] += restored and entered_full
            step["unknown"] += "UNKNOWN" in status
            if lost:
                lost_days.add(i)
            if restored:
                restored_days.add(i)
                if entered_full:
                    restored_full_days.add(i)
    return steps, dict(lost=len(lost_days), restored=len(restored_days),
                       both=len(lost_days & restored_days),
                       restored_at_full=len(restored_full_days))


def report(panels):
    from api import settlement

    result = settlement(panels)
    if any(len(rows) != 270 or sum(row["ready"] for row in rows) != 205 for rows in panels.values()):
        raise Stop("Не подтверждены 270 входов и 205 активных дат")
    if len({row["day"] for row in panels[0]}) != 270:
        raise Stop("В календаре повторяется месяц")
    steps, unique = transitions(panels)
    return {"result": result, "transitions": steps, "unique": unique}


def illustration():
    """Точное по постановке симметричное решение с двумя покупками"""
    fee, cash, sales, ret = 0.001, 0.01, 0.30, 0.06
    hold = 1 - cash - sales
    total = (0.8 * (1 - fee * sales) - hold) / (1 + 0.8 * fee)
    cap = total / 2
    target = (hold + total) / 10
    small = target - cap
    answer = []
    for rate in (0, 25, 50):
        budget = min(total, (cash + rate / 100 * (1 - fee) * sales) / (1 + fee))
        nav = 1 - fee * (budget + sales)
        gain = ret * (min(cap, budget) - budget / 2)
        regret = log1p(gain / (nav + ret * (small + budget / 2)))
        answer.append((rate, budget, regret))
    return answer


def section(summary):
    if summary.get("status") == "STOP":
        return "# Выручка и совместимость прогнозов\n\nSTOP - " + summary["reason"] + "\n"

    from r161.feed import DELTA

    lines = [
        "# Выручка и совместимость двух прогнозов",
        "",
        "На одних и тех же 270 месячных входах США, включая 205 активных, "
        "сравниваются пять долей зачисленной выручки ρ. Продажи S, удержанные "
        "позиции h и верхние границы покупок dᵢ фиксированы. Сдвиг цены равен "
        "нулю, комиссия f составляет 10 б.п. на сторону",
        "",
        "При кассе C и полном номинале покупок D = ∑dᵢ доступный номинал "
        "P равен min(D, [C + ρ(1 − f)S]/(1 + f)). Комиссия продаж удерживается "
        "из выручки. После покупок в кассе остается C + ρ(1 − f)S − (1 + f)P. "
        "Незачисленная часть (1 − ρ)(1 − f)S остается требованием. Их сумма "
        "со стоимостью акций ∑hᵢ + P дает капитал после сделки A = 1 − f(P + S). "
        "Комиссия уже уплачена в расчете. При неизменных продажах ее прирост "
        "равен fΔP и относится к дополнительным покупкам",
        "",
        "Увеличение ρ расширяет возможность оплатить больший номинал. "
        "На каждом уровне задача распределения использует ровно P, поэтому "
        "ее множество меняется вместе с P. При P = D имеем ∑(dᵢ − pᵢ) = 0 "
        "с неотрицательными слагаемыми, откуда pᵢ = dᵢ для всех бумаг. "
        "Оба оптимума тогда совпадают и минимальное отставание равно нулю. "
        "Полную оплату в таблице отмечаем при D − P ≤ 10⁻¹⁰ капитала",
        "",
        "Статус YES означает, что верхняя численная граница не выше δ. "
        "При NO нижняя граница выше δ. Если численные границы не разрешают "
        "вопрос, сохраняется UNKNOWN",
        "",
        "| Доступная выручка | Полностью оплачено | Есть выбор | YES / NO / UNKNOWN "
        "на всем календаре | YES / NO / UNKNOWN при выборе |",
        "| ---: | ---: | ---: | ---: | ---: |",
    ]

    def statuses(counts):
        return " / ".join(str(counts[k]) for k in ("YES", "NO", "UNKNOWN"))

    for rate, row in summary["result"].items():
        lines.append(
            f"| {rate}% | {row['full']} | {row['choice']} | "
            f"{statuses(row['all_status'])} | {statuses(row['choice_status'])} |"
        )
    lines += [
        "",
        "| Уровни выручки | Покупки выросли | Комиссия выросла | YES → NO | "
        "NO → YES | Стал полным | NO → YES при полной оплате | UNKNOWN на одном из краев |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for step in summary["transitions"]:
        lines.append(
            f"| {step['from_pct']}% → {step['to_pct']}% | {step['budget_up']} | "
            f"{step['fee_up']} | {step['lost']} | {step['restored']} | {step['newly_full']} | "
            f"{step['restored_at_full']} | {step['unknown']} |"
        )
    unique = summary["unique"]
    lines += [
        "",
        f"При переходе на соседний уровень согласие потеряно на {unique['lost']} "
        f"разных датах, восстановлено на {unique['restored']}. Оба события наблюдались "
        f"на {unique['both']} датах. Восстановление при переходе к полной оплате "
        f"произошло на {unique['restored_at_full']} датах",
        "",
    ]
    first_agreement = next(
        ((rate, row) for rate, row in summary["result"].items()
         if row["all_status"]["YES"] == 270),
        None,
    )
    if first_agreement is not None:
        rate, row = first_agreement
        lines += [
            f"Первый проверенный уровень с общим пакетом на всех 270 датах - {rate}%. "
            f"Выбор между покупками на этом уровне сохранялся на {row['choice']} датах",
            "",
        ]
    lines += [
        "В вымышленном примере свободная касса равна 1% входящего капитала, "
        "продажи - 30%. Из десяти бумаг восемь уже имеют полные доли, "
        "две оставшиеся имеют равные остатки h и одинаковый предел покупки d. "
        "При полной оплате акции занимают 80% после комиссии. Во всех сценариях H "
        "первая из двух бумаг дает 6%, а в сценариях B такую доходность дает вторая. "
        "Остальные доходности нулевые. "
        "Собственный оптимум каждой модели покупает min(d, P) своей бумаги, "
        "а минимакс делит P пополам. При A = 1 − f(P + S) точное минимальное "
        "отставание равно ln([A + 0,06(h + min(d, P))]/[A + 0,06(h + P/2)])",
        "",
        "| Выручка в примере | Покупки, % входа | Минимальное отставание, б.п. | "
        "Допуск двух прогнозов |",
        "| ---: | ---: | ---: | --- |",
    ]

    def amount(value):
        return f"{value:.2f}".replace(".", ",")

    for rate, budget, regret in illustration():
        lines.append(
            f"| {rate}% | {amount(100 * budget)} | {amount(10000 * regret)} | "
            f"{'YES' if regret <= DELTA else 'NO'} |"
        )
    lines += [
        "",
        f"Порог в примере равен {amount(10000 * DELTA)} б.п. месячного логарифма. "
        "На каждой сумме P комиссия одинакова для всех распределений. "
        "Каждый прогноз предпочитает добавить покупку в свою бумагу, "
        "поэтому отставание равного распределения сначала растет. "
        "При заполненных границах отставание исчезает",
        "",
        "Оценка относится к дробным номиналам и численным границам на отдельных "
        "сигналах разработки. Фактическое время зачисления и последующий рост "
        "капитала в этой проверке остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, summary):
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(root, out, data):
    if out.resolve().is_relative_to(root.resolve()):
        raise SystemExit("Выход должен быть вне рабочей копии")
    out.mkdir()
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(root / "research" / "hq_reviews")]
    try:
        from r161 import feed
        from api import RATES

        panels = {0: feed.panel(data)}
        for rate in RATES[1:]:
            panels[rate] = feed.panel(data, rho_pct=rate)
        summary = report(panels)
    except Stop as exc:
        summary = {"result": {}, "status": "STOP", "reason": str(exc)}
    except (ImportError, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        summary = {"result": {}, "status": "STOP", "reason": "Ошибка входа " + type(exc).__name__}
    write(out, summary)
    return 1 if summary.get("status") == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
