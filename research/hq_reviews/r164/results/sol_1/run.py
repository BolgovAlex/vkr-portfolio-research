"""Открытая сводка знаков SPLIT минус CUT на пробах R164"""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from api import COMPONENTS, SIGNS, _comparison, _price_root, _summaries, feed


def triple(counts):
    return " / ".join(str(counts[key]) for key in SIGNS)


def bp_of_capital(value):
    return f"{10000 * value:+.4f}".replace(".", ",")


def example():
    """Вымышленная дробная корзина, решение фиксируется раньше исхода"""
    entry, vectors = feed.decision({
        "c": (0.25, 0.04, 0.0), "e": 0.65, "x": (0.10, 0.10, 0.10), "fee": 0.0,
    })
    marked = feed.close(entry, vectors, (0.0, 0.0015, 0.0015))
    free, worst, parts = _comparison(marked, feed.PRIMARY)
    root = _price_root(free, marked["plans"][feed.PRIMARY]["split"]["D"])
    return free, worst, parts, root


def section(summary):
    counts, subset, parts = (summary[k] for k in ("result", "delayed_only", "components"))
    primary = str(feed.PRIMARY)
    h, m = counts["H"][primary], counts["M"][primary]
    table = [
        "| Книга | Предел цены, б.п. | Дат с переносом FULL | Все даты, z = 0 | Все даты, z = s | Перенос FULL, z = 0 | Перенос FULL, z = s | Потеря плюса |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for book, rates in counts.items():
        for bp, item in rates.items():
            delayed = subset[book][bp]
            table.append(
                f"| {book} | {bp} | {item['delayed']} | {triple(item['free'])} | {triple(item['worst'])} | "
                f"{triple(delayed['free'])} | {triple(delayed['worst'])} | {item['lost_positive']} |"
            )
    table = "\n".join(table)

    component_table = [
        "| Книга | Исход пропущенных покупок | Дополнительная комиссия | Масштаб при подготовке | Возврат ценового запаса |",
        "|---|---:|---:|---:|---:|",
    ]
    for book, rates in parts.items():
        component_table.append(
            f"| {book} | " + " | ".join(triple(rates[primary][name]) for name in COMPONENTS) + " |"
        )
    component_table = "\n".join(component_table)
    free, worst, terms, root = example()
    r, fee, scale, refund = (bp_of_capital(term) for term in terms)
    price_root = f"{root:.4f}".replace(".", ",")

    return rf"""# Что меняет завершение покупки после зачисления продаж

При пределе второй цены 10 б.п. SPLIT дает положительную простую разность к CUT на **{h['free']['positive']} из 270 дат у H** без надбавки и на **{h['worst']['positive']}** при оплате по пределу. У M результат положителен на **{m['free']['positive']} и {m['worst']['positive']}** датах соответственно. Цена убирает исходный плюс на {h['lost_positive']} датах у H и на {m['lost_positive']} у M. Уже без надбавки разность отрицательна на {h['free']['negative']} датах у H и на {m['free']['negative']} у M

## Четыре вклада в разность

Пусть A₀ - капитал FULL после расходов, Aₛ - гарантированный капитал SPLIT при пределе s, G = 1 + Σwᵢrᵢ - множитель исхода целевых весов. CUT сохраняет продажи FULL и пропускает покупки на номинал m. Если mᵢ - пропуск по выпуску, то R = Σmᵢrᵢ. За счет экономии комиссии капитал CUT по исходным отметкам равен A₀ + f m. К следующей оценке он равен A₀G + f m − R

При надбавке z и пределе s, выраженных в б.п. цены, следующая оценка SPLIT равна AₛG + (s−z)Dₛ/10000. Здесь Dₛ - оплата второй покупки по исходной отметке с комиссией, а (s−z)Dₛ/10000 - оставшийся в деньгах ценовой запас. Тождество простой разности в долях входящего счета имеет вид

$$
\Delta(z) = R - f m + (A_s-A_0)G + (s-z)D_s/10000.
$$

Первый член измеряет исход покупок, которые CUT пропустил. Второй показывает комиссию на этот номинал в переходе от CUT к FULL, у них одни продажи. Третий включает пересчет масштаба SPLIT и связанных с ним покупок, продаж и издержек. Его умножаем на G, поскольку размещенный капитал переоценивается. Четвертый член остается деньгами и исчезает при оплате по пределу. Так как Dₛ включает комиссию по отметке, множитель 1 + z/10000 в платеже учитывает комиссию и на надбавку. При нулевом пределе остаются исход пропущенных покупок и комиссия. Тождество сверено с прямыми оценками при обеих ценах на всех пробах

Логарифмический эффект равен ln(1 + Δ(z)/V_CUT), где V_CUT - положительная следующая оценка CUT. Его знак совпадает со знаком простой разности. Четыре вклада суммируются в простой разности. Величина логарифмического эффекта зависит также от V_CUT

## Знаки на данных разработки

Порядок чисел в ячейках - плюс / равенство / минус. Для равенства используется полоса ±10⁻¹⁰ входящего счета. Все 270 переходов входят в счетчики. Столбцы с переносом оставляют даты, на которых FULL требовал второй оплаты. Потеря плюса означает переход из положительной разности при z = 0 в нуль или минус при z = s

{table}

Знаки компонентов при s = 10 б.п. и z = 0 по всем 270 датам показаны ниже. При z = s меняется только последний компонент, он равен нулю

{component_table}

## Цена безразличия

При Dₛ > 0 разность убывает с ценой второй покупки. Алгебраическая граница равна z* = 10000 Δ(0)/Dₛ в б.п. цены. На допустимом отрезке положительный эффект получается при z < z*, при z = z* оценки равны, выше границы CUT дает большую оценку. Если Δ(0) < 0, даже покупка без надбавки уступает CUT. Если Δ(0) = 0, равенство достигается при нулевой надбавке. Если z* > s, плюс сохраняется на всем отрезке. Если Dₛ = 0, разность постоянна и отдельной цены безразличия нет

В вымышленном портфеле с входящими долями 0,25 и 0,04 по двум из трех выпусков обязательный выход равен 0,65. Цели после затрат составляют по 0,10 на три выпуска. При исходах 0%, 0,15% и 0,15% вклады при z = 0 составляют {r}, {fee}, {scale} и {refund} б.п. входящего капитала. Простая разность равна {bp_of_capital(free)} б.п. капитала без надбавки и {bp_of_capital(worst)} б.п. при цене на пределе. Цена безразличия равна {price_root} б.п. цены второй покупки. Количества в обеих оценках одни и те же

## Область вывода

Это диагностика известных исходов на отдельных сохраненных состояниях разработки США при комиссии 0,10% на сторону. Цена безразличия использует исход месяца и доступна только после него. Вторая покупка в модели требует зачисления всех продаж и цены в заранее заданном диапазоне. Средний логарифмический эффект оценивается по парным интервалам в общей сводке. Реальные цены исполнения, фактическое время зачисления и годовой риск остаются UNKNOWN
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    out = args.out.resolve()
    if root != HERE.parents[4] or out.is_relative_to(root) or out.exists():
        raise SystemExit("STOP - укажите корень копии и новый каталог выхода вне копии")
    try:
        rows = feed.panel(args.data, with_close=True)
        result, delayed_only, components = _summaries(rows, detail=True)
    except FileNotFoundError:
        raise SystemExit("UNKNOWN - отсутствует обязательный файл входа") from None
    except (ValueError, KeyError, TypeError, ArithmeticError, StopIteration):
        raise SystemExit("STOP - нарушен контракт входа или тождество оценки") from None

    summary = {"result": result, "delayed_only": delayed_only, "components": components}
    out.mkdir(parents=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
