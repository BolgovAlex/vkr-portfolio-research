"""Ширина результата при сохраненном бюджете покупок"""

import csv
import json
from math import fsum, isclose
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from api import feed, month
from disclosure import interval_evidence, safe_group, supported


def summarize(rows):
    feed.require(
        [(r["day"], r["end"]) for r in rows] == list(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
        and sum(r["ready"] for r in rows) == 205, "Календарь",
    )
    n = len(rows)
    monthly = [month(row) for row in rows]
    active = sum(row["ready"] for row in rows)
    effects = {
        key: np.array([m[key] for m in monthly], dtype=float)
        for key in ("upper_u", "lower_u", "gap_B", "gap_H", "cash_width", "cash_bound", "B_U", "H_U", "B_H")
    }
    feed.require(
        np.allclose(effects["upper_u"] - effects["gap_B"], effects["B_U"], atol=1e-12, rtol=0)
        and np.allclose(effects["upper_u"] - effects["gap_H"], effects["H_U"], atol=1e-12, rtol=0),
        "Восстанавливаемые разности",
    )
    # Учитываем предусмотренные для Sol 2 парные контрасты на том же календаре
    references = [np.full(n, 1 / n)]
    references.extend(effects[k] / n for k in ("B_U", "H_U", "B_H") if supported(effects[k]))
    estimates = {}
    for key in ("upper_u", "lower_u", "gap_B", "gap_H", "cash_width", "cash_bound"):
        x = effects[key]
        vector = x / n
        protected = True
        if key == "cash_bound" and estimates["cash_width"]["status"] == "OK":
            residual = x - effects["cash_width"]
            protected = not np.any(abs(residual) > 1e-14) or supported(residual)
        publish = supported(x) and protected and safe_group([vector], references)
        estimates[key] = dict(
            mean_bp=10000 * fsum(vector) if publish else None,
            status="OK" if publish else "UNKNOWN",
            support=int(np.count_nonzero(np.abs(x) > feed.EPS)),
        )
        if publish:
            references.append(vector)
        if key == "upper_u":
            upper = feed.interval(x, block=6)
            lo, hi = interval_evidence(x)
            feed.require(
                isclose(fsum(lo), upper["low"], abs_tol=1e-12, rel_tol=1e-10)
                and isclose(fsum(hi), upper["high"], abs_tol=1e-12, rel_tol=1e-10)
                and isclose(fsum(vector), upper["mean"], abs_tol=1e-12, rel_tol=1e-10),
                "Опора верхней границы",
            )
            accepted = publish and min(upper["support"][1:]) >= 5 and safe_group([lo, hi], references)
            estimates[key]["interval"] = dict(
                low_bp=10000 * upper["low"] if accepted else None,
                high_bp=10000 * upper["high"] if accepted else None,
                support_low=upper["support"][1], support_high=upper["support"][2],
                block_months=6, status="OK" if accepted else "UNKNOWN",
            )
            if accepted:
                references.extend((lo, hi))

    limited = sum(r["limited"] for r in monthly)
    choice = sum(r["available_choice"] for r in monthly)
    matters = sum(r["available_choice"] and r["log_width"] > feed.EPS for r in monthly)
    return dict(
        scope=dict(months=n, active_months=active, cash_months=n - active),
        counts=dict(
            limited_months=limited,
            allocatable_choice_months=choice,
            material_log_range_months=matters,
            nonzero_money_range_months=sum(r["available_choice"] and r["cash_width"] > feed.EPS for r in monthly),
            upper_beats_U_months=sum(r["upper_u"] > feed.EPS for r in monthly),
            lower_loses_to_U_months=sum(r["lower_u"] < -feed.EPS for r in monthly),
            tight_money_bound_months=sum(
                r["cash_width"] > feed.EPS and r["cash_bound"] - r["cash_width"] <= feed.EPS for r in monthly
            ),
        ),
        delta_bp=10000 * feed.DELTA,
        estimates=estimates,
    )


def fmt(value, status="UNKNOWN"):
    return status if value is None else f"{value:+.3f}".replace(".", ",")


def section(summary):
    estimates = summary["estimates"]
    scope, counts = summary["scope"], summary["counts"]
    upper = estimates["upper_u"]
    interval = upper["interval"]
    threshold = summary["delta_bp"]
    threshold_text = f"{threshold:.3f}".replace(".", ",")
    if interval["status"] != "OK":
        comparison = "Сравнение с ориентиром оставлено UNKNOWN"
    elif interval["low_bp"] > threshold:
        comparison = "Весь интервал оценки потенциала лежит выше ориентира S01"
    elif upper["mean_bp"] >= threshold and interval["low_bp"] > 0:
        comparison = "Точечная оценка потенциала превышает ориентир S01, нижняя граница интервала выше нуля"
    elif interval["high_bp"] < threshold:
        comparison = "Даже верхняя граница интервала оценки потенциала лежит ниже ориентира S01"
    else:
        comparison = "Интервал и точечная оценка оставляют величину потенциала относительно ориентира неопределенной"

    def value(key):
        r = estimates[key]
        return fmt(r["mean_bp"], r["status"])

    return "\n".join([
        "# Какой выигрыш оставляет выбор покупок при заданном бюджете",
        "",
        "На каждом сигнале сохраненные позиции h, продажи и номинал покупок P одинаковы у U, H и B. Поэтому доля капитала A после затрат и суммарный номинал акций фиксированы. При фактических изменениях r конечный множитель равен A + Σ(hᵢ + pᵢ)rᵢ. Покупки ограничены условиями 0 ≤ pᵢ ≤ dᵢ и Σ pᵢ = P",
        "",
        "Если у бумаги с более высоким r остается свободная граница, а в покупку с более низким r уже направлены деньги, перенос улучшает множитель. Последовательное заполнение по убыванию r исчерпывает такие переносы и дает максимум. Заполнение по возрастанию r дает минимум. Последний уровень может быть заполнен частично, равные r дают одинаковый вклад на единицу покупки. Множитель положителен, поэтому логарифм сохраняет порядок. Эта граница вычисляется после фиксации трех решений и после открытия исхода",
        "",
        f"Из {scope['active_months']} активных месяцев покупки ограничены кассой в {counts['limited_months']}. Бюджет допускает несколько распределений в {counts['allocatable_choice_months']} месяцах. Размах чистого логарифмического роста превышает порог 10⁻¹⁰ в {counts['material_log_range_months']} таких месяцах",
        "",
        f"По всем {scope['months']} месяцам, включая {scope['cash_months']} денежных, верхняя граница выше U в среднем на {value('upper_u')} б.п. чистого логарифмического роста. Ее 95%-ный интервал при блоке шесть месяцев от {fmt(interval['low_bp'], interval['status'])} до {fmt(interval['high_bp'], interval['status'])}. Ориентир S01 равен {threshold_text} б.п. за месяц. {comparison}",
        "",
        "| Сравнение | Среднее за месяц, б.п. |",
        "| --- | ---: |",
        f"| Верхняя граница минус U, логарифм | {value('upper_u')} |",
        f"| Нижняя граница минус U, логарифм | {value('lower_u')} |",
        f"| Недобор H до верхней границы, логарифм | {value('gap_H')} |",
        f"| Недобор B до верхней границы, логарифм | {value('gap_B')} |",
        f"| Верхняя минус нижняя граница, денежный множитель | {value('cash_width')} |",
        f"| Граница по перемещенному номиналу, денежный множитель | {value('cash_bound')} |",
        "",
        f"Последние две строки выражены в базисных пунктах входящего капитала. Пусть T - половина суммы модулей разностей покупок верхнего и нижнего пакета. Суммарное увеличение покупок равно суммарному уменьшению, оба равны T. Поэтому денежная разность ограничена сверху T, умноженным на размах изменений бумаг с положительной границей покупки. Равенство с допуском 10⁻¹⁰ достигнуто в {counts['tight_money_bound_months']} из {counts['nonzero_money_range_months']} месяцев с положительным денежным размахом",
        "",
        "В вымышленном примере доступно 6 USD, границы покупок равны 5, 4 и 3 USD, исходы равны −10%, +20% и +5%. Верхний пакет покупает на 4 USD вторую бумагу и частично, на 2 USD, третью. Нижний покупает на 5 USD первую и на 1 USD третью. Прирост от покупок составляет +0,90 и −0,45 USD. Размах 1,35 USD находится в пределах 1,50 USD, которые дает перенос 5 USD при размахе изменений 30 процентных пунктов",
        "",
        "UNKNOWN отмечает величину с недостаточной опорой для публикации. Границы описывают условные возможности распределения при зафиксированных расходах и знании исхода. Способность H и B заранее выбрать бумаги оценивается отдельным сравнением их готовых решений с U. Независимая доходность и фактическое исполнение остаются UNKNOWN",
    ]) + "\n"


def write(output, summary):
    output.mkdir()
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")
    records = []
    for metric, measure in summary["estimates"].items():
        interval = measure.get("interval", {})
        records.append(dict(
            metric=metric, mean_bp=measure["mean_bp"], status=measure["status"], support=measure["support"],
            low_bp=interval.get("low_bp"), high_bp=interval.get("high_bp"),
            interval_status=interval.get("status", "OUT_OF_SCOPE"),
        ))
    with (output / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    feed.require(root.resolve() == HERE.parents[4], "Корень копии")
    rows = tuple(feed.walk(data, with_close=True, rho_pct=0, slip_bp=0))
    write(output, summarize(rows))
