"""Контроль общей кассы на сохраненных планах США"""

import argparse
import csv
import json
import sys
from decimal import Decimal
from pathlib import Path


REVISION = "04689b93fe01160e8ccb3f9e99b1a50361aa6ea3"
ACCEPTED = "10709994328bb6690e2d10bb97cfa8f7e9104963"
UNKNOWN = "UNKNOWN"
YEAR_FIELDS = ("pair", "year", "phase", "first_end", "last_end", "months", "evaluated_months",
               "crossed_months", "crossed_keys", "monetary_period_first_end", "monetary_period_last_end")
PERIOD_FIELDS = (
    "pair", "phase", "first_end", "last_end", "months", "evaluated_months", "crossed_months",
    "crossed_keys", "status", "gross_usd", "net_usd", "crossed_one_side_usd", "unchanged_exit_usd",
    "commission_before_usd", "commission_after_usd", "saving_usd", "cumulative_saving_usd",
    "separate_final_usd", "combined_final_usd", "difference_from_separate_usd",
)


def _csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _value(value):
    return str(value).replace(".", ",") if value is not None else UNKNOWN


def _usd(value):
    return format(Decimal(value), ",.2f").replace(",", " ").replace(".", ",") if value is not None else UNKNOWN


def _row(pair, title, result):
    fields = ("gross_usd", "net_usd", "saving_usd", "crossed_months", "combined_final_usd",
              "difference_from_best_usd", "annual_vs_best_bp")
    values = [(_usd if k.endswith("_usd") else _value)(result.get(k)) for k in fields]
    return f"| {pair} | {title} | " + " | ".join(values) + " |"


def section(data):
    table = [
        "| Пара | Участок | Оборот до, USD | Оборот после, USD | Экономия, USD | Месяцев со встречными | Общий капитал, USD | Разность с лучшей, USD | К лучшей, б.п. в год |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    annual = [
        "| Пара | Нижняя граница к первой за 270, б.п. в год | Факт к первой за 270 | Нижняя граница к первой за 300 | Факт к первой за 300 | Эффект комиссии к раздельному счету за 270 / 300 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for pair in ("H/B", "M/B", "H/M"):
        r = data["pairs"][pair]
        strict, flat = r["strict"], r["flat"]
        table.extend((_row(pair, "270 без замен", strict), _row(pair, "300 с FLAT", flat)))
        annual.append(
            f"| {pair} | {_value(strict.get('annual_floor_vs_first_bp'))} | "
            f"{_value(strict.get('annual_vs_first_bp'))} | {_value(flat.get('annual_floor_vs_first_bp'))} | "
            f"{_value(flat.get('annual_vs_first_bp'))} | {_value(strict.get('annual_vs_separate_bp'))} / "
            f"{_value(flat.get('annual_vs_separate_bp'))} |"
        )
    threshold = [
        "| Пара | Экономия за последние 30, USD | Нужно для равенства с лучшей за 270, USD | За 300, USD |",
        "| --- | ---: | ---: | ---: |",
    ]
    for pair in ("H/B", "M/B", "H/M"):
        r = data["pairs"][pair]
        threshold.append(f"| {pair} | {_usd(r['late'].get('saving_usd'))} | "
                         f"{_usd(r['strict'].get('saving_to_tie_best_usd'))} | "
                         f"{_usd(r['flat'].get('saving_to_tie_best_usd'))} |")
    evaluated = data["scope"]["evaluated"]
    leading = []
    for horizon in ("strict", "flat"):
        valid = [(pair, r[horizon]) for pair, r in data["pairs"].items() if r[horizon]["status"] == "OK"]
        leading.append(sum(r["beats_best"] for _, r in valid))
    return "\n".join([
        "## Сокращение встречных распоряжений в сохраненных планах",
        "",
        "Пары H/B и H/M стартуют с половинами по 50 000 USD, M/B с 90 000 и 10 000 USD. "
        "Масштаб каждой части равен начальной доле, умноженной на ее собственный капитал R131. "
        "Вход на новом месяце учитывает дрейф и прежние выходы. Сэкономленная комиссия остается "
        "в кассе с нулевой ставкой, поэтому цели в обеих частях продолжают исходные планы",
        "",
        "### Условия и доказательство",
        "",
        "Обозначим знаковое распоряжение в USD по одному выпуску как "
        r"$d_{ji}=\alpha_j V_j(x_{ji}-c_{ji})$. При одной цене $p_i>0$ суммарное изменение "
        "числа акций равно $(d_{1i}+d_{2i})/p_i$ и совпадает с изменением при раздельном "
        "исполнении. Выходы без прямой связи остаются отдельными продажами. При противоположных "
        r"знаках величина $m_i=\min(|d_{1i}|,|d_{2i}|)$ сокращает и покупку, и продажу на одинаковую "
        "сумму. При остальных знаках $m_i=0$. Тогда оборот в USD уменьшается на "
        r"$2\sum_i m_i$, а при линейной ставке $f$ на сторону экономия равна $2f\sum_i m_i$",
        "",
        "Покупки и продажи взаимно сокращаются в одинаковом размере, поэтому чистый "
        "денежный поток до комиссии совпадает. После синхронного расчета остаток общей кассы "
        "равен сумме остатков отдельных частей, увеличенной на экономию комиссии и ранее "
        "сбереженные суммы. Если оба исходных плана обеспечены деньгами, общая касса при этих "
        "условиях также неотрицательна. Строгая экономия требует положительной ставки и хотя "
        "бы одного допустимого встречного распоряжения ненулевого размера",
        "",
        r"Для суммарного счета получаем $W=\alpha V_1+(1-\alpha)V_2+S$, где $V_1$ и $V_2$ - "
        "капиталы самостоятельных счетов с одинаковым начальным капиталом, а $S$ - накопленная "
        r"экономия. При $V_1>0$, $V_2\geq0$ и $S\geq0$ отношение $W/V_1\geq\alpha$. "
        "Следовательно, относительная потеря перед первой стратегией не превосходит "
        r"$1-\alpha$, а нижняя граница годового отношения равна $\alpha^{12/n}$. Граница "
        r"достигается при $V_2=0$ и $S=0$. Для лучшей "
        "из двух частей общий счет строго выигрывает тогда, когда $S$ больше разрыва "
        "$|V_1-V_2|$, умноженного на начальную долю более слабой части. Например, при 200 000 и "
        "100 000 USD и равных долях экономия 100 USD дает лишь 150 100 USD при лучшей части "
        "в 200 000 USD",
        "",
        "### Сохраненные планы",
        "",
        f"В основной оценке {evaluated} закрытий до 28.06.2019. Знаменатель включает денежные "
        "месяцы и нулевые совпадения. На следующих 30 закрытиях состояние зависит от FLAT. "
        "В таблице оборот - сумма модулей сделок в USD по месячным входящим капиталам, "
        "процент на сэкономленные деньги равен нулю. Последний раздельный капитал берется из "
        "принятого закрытия R131 на 31.12.2021",
        "",
        *table,
        "",
        *annual,
        "",
        *threshold,
        "",
        f"Число пар, у которых общий капитал превысил лучшую часть, равно {leading[0]} "
        f"на строгом участке и {leading[1]} на 300 месяцах. Годовые итоги рассчитаны по "
        "оценке конца года и соответствующему накопленному денежному остатку. Денежные "
        "периоды с редкими совпадениями объединены, отдельные годовые счетчики сохранены",
        "",
        "### Граница применения",
        "",
        "При покупке на 100 USD по цене 100 и продаже на 100 USD по цене 80 полное "
        "сокращение одинаковых сумм оставит нулевой приказ, хотя исходная суммарная позиция "
        "должна уменьшиться на четверть акции. При продаже другого выпуска с выручкой "
        "60 USD через две сессии и немедленной покупке на 60 USD пустая касса требует "
        "60 USD до расчета, даже если итоговый денежный поток по номиналу равен нулю. "
        "Право на выплату на промежуточную дату и запрет взаимного зачета требуют отдельного "
        "учета, а совпадение выпуска и суммы их не устраняет",
        "",
        "В следующем опыте сокращение встречных планов подходит как простой контроль издержек "
        "при подтвержденных ценах, датах расчета и доступной кассе. Экономический эффект "
        "замены прогноза проверяется на его собственном счете. Рыночное исполнение, права "
        "взаимного зачета и реальное зачисление выручки UNKNOWN, подача STOP",
        "",
    ])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args(argv)
    root = args.repo.resolve() / "research/hq_reviews"
    if root != Path(__file__).resolve().parents[3]:
        parser.error("Нужен корень той же рабочей копии")
    sys.path.insert(0, str(root))
    from r134 import feed
    from r134.results.sol_3.api import fraction
    from r134.results.sol_3.audit import accepted_controls, collect, summarize

    fee = fraction(feed.FEE)
    rows, errors, scope = collect(feed.signals(args.data), feed.DAYS, feed.END, feed.STRICT_END, fee)
    reference = json.loads((root / "r131/acceptance/output/summary.json").read_text(), parse_float=Decimal)
    control, problems, fee_residual = accepted_controls(rows, reference, feed.STRICT_END, feed.END)
    years, periods, pairs = summarize(rows, control)
    data = dict(
        revision=REVISION, accepted_R133=ACCEPTED, scope=scope, pairs=pairs, control=control,
        max_control_fee_residual_usd=str(Decimal(fee_residual.numerator) / Decimal(fee_residual.denominator))
        if fee_residual is not None else None,
        errors=[*errors, *problems], status="STOP" if errors or problems else "COMPLETE_CONDITIONAL",
        execution="STOP", settlement=UNKNOWN,
    )
    args.output.mkdir(parents=True)
    _csv(args.output / "years.csv", YEAR_FIELDS, years)
    _csv(args.output / "periods.csv", PERIOD_FIELDS, periods)
    (args.output / "summary.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (args.output / "section.md").write_text(section(data), encoding="utf-8")


if __name__ == "__main__":
    main()
