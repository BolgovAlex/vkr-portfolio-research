"""Фрагмент рукописи и короткий ответ комиссии из расчетных строк"""

from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction

from deliverables import Study
from sources import FEE


def fmt(value, places: int = 0, *, signed=False) -> str:
    f = Fraction(value)
    with localcontext() as ctx:
        ctx.prec = 72
        pattern = ("+" if signed else "") + f",.{places}f"
        result = format(Decimal(f.numerator) / Decimal(f.denominator), pattern)
    return result.replace(",", " ").replace(".", ",")


def day(value: str) -> str:
    return date.fromisoformat(value).strftime("%d.%m.%Y")


def math_number(value, places: int = 0) -> str:
    return fmt(value, places).replace(",", "{,}").replace(" ", r"\,")


def chosen(result: Study, year="2019") -> dict:
    return {row["model"]: row for row in result.opening[year].data or [] if row["case"] == "separate/exact"}


def opening_text(result: Study) -> str:
    books = chosen(result)
    if not books:
        return "Точная начальная арифметика выбранного примера остается UNKNOWN. Доступные лоты приведены в приложении"
    h, m = books["H"], books["M"]
    other = chosen(result, "2021")
    same = bool(other) and all(books[model][key] == other[model][key] for model in books
                               for key in ("weight_q", "signal_price_usd", "target_shares", "submitted_shares", "filled_shares"))
    sample_scope = "В обоих учебных календарях получились одинаковые начальные доли и заявки" if same else "Ниже приведена начальная арифметика календаря 2019 года"
    display = "\n".join(f'| {row["model"]} | {fmt(row["weight_pct"], 6)} | {fmt(row["continuous_shares_q"], 5)} | '
                        f'{row["target_shares"]} | {row["submitted_shares"]} | {row["filled_shares"]} |'
                        for row in (h, m))
    return rf"""
В учебных календарях США 2019 и 2021 годов обе книги получают одну и ту же матрицу прогноза и начинают с {fmt(h["start_usd"])} USD без акций. H обозначает Келли с историческим прогнозом, M - календарный Марковиц. Выпуски, цены и начисления заданы искусственно

Пусть $x$ - доля исходного капитала в выделенной акции, $f$ - комиссия {fmt(h["fee_bp"])} б.п. от номинала. При одной покупке после комиссии остается $1-fx$ исходного капитала, поэтому ограничение {fmt(h["cap_after_fee_pct"])}% на выпуск дает $x\le u=1/(10+f)$. В каждом из {h["scenario_count"]} равновероятных сценариев множитель капитала равен $1+x(r_i-f)$. Келли максимизирует средний логарифм этих множителей. На потолке производная по $x$ еще положительна, около {fmt(h["kelly_slope"], 8)}, так что вогнутая функция достигает максимума на потолке. В остальных столбцах доходности отрицательны во всех сценариях. Удаление их позиций уменьшает комиссию и повышает сценарный капитал, поэтому решение по одной оси годится и для полной задачи

Марковиц на той же оси максимизирует $1+(\mu-f)x-\gamma\sigma^2x^2/2$. При $\gamma={m["gamma"]}$, среднем около {fmt(h["mean_bp"])} б.п. и дисперсии {fmt(h["variance"], 8)} условие нулевой производной дает $x=(\mu-f)/(3\sigma^2)\approx {fmt(m["weight_pct"], 6)}\%$. Это внутренняя доля. Производные по остальным координатам с учетом ковариаций отрицательны, а положительная определенность ковариации обеспечивает единственность решения. Различие долей появляется в целевых функциях при общей информации о доходностях

Сигнальная отметка ZZ0000016 равна {fmt(h["signal_price_usd"], 2)} USD за акцию. Непрерывное количество равно доле, умноженной на исходный NAV и деленной на эту цену. Целая цель H получается как $\left\lfloor \frac{{{math_number(h["start_usd"])}}}{{{math_number(h["signal_price_usd"], 2)}}}\frac{{{h["weight_q"].numerator}}}{{{h["weight_q"].denominator}}}\right\rfloor={h["target_shares"]}$. Для M внутренняя доля дает $\frac{{{math_number(m["start_usd"])}}}{{{math_number(m["signal_price_usd"], 2)}}}\times {math_number(m["weight_q"], 10)}\approx {math_number(m["continuous_shares_q"], 5)}$, откуда целая цель равна {m["target_shares"]}. {sample_scope}

| Книга | Доля исходного NAV, % | Непрерывное количество | Целая цель | Подано | Исполнено в модели |
| --- | ---: | ---: | ---: | ---: | ---: |
{display}

На первом сигнале остаток нулевой, поэтому размеры покупок совпадают с целями. На втором сигнале цель ZZ0000016 уже нулевая у обеих книг. Их заявки на продажу составляют {fmt(h["next_submitted_shares"])} и {fmt(m["next_submitted_shares"])} акций со знаком продажи, поскольку желаемое изменение равно цели минус имеющийся остаток. Так одинаковая цель по одному выпуску дает разные заявки из-за истории счета
""".strip()


def money_text(result: Study) -> str:
    sample = result.mechanism["2019"].data
    if not sample:
        return "Расчет выбранного права и контрольных денежных разностей остается UNKNOWN. Подтвержденные накопленные итоги приведены отдельно"
    other = result.mechanism["2021"].data
    available = f' В календаре 2021 года доступность наступает с открытия {day(other["available_open"])}' if other else ""
    return rf"""
На первом закрытии {day(sample["first_date"])} модельная цена покупки составляет {fmt(sample["first_price_usd"], 2)} USD. Разность количества в пользу H равна {sample["qty_gap"]}. Стоимость этих акций, {fmt(sample["first_stock_diff_usd"], 2)} USD, уравновешена денежной оплатой. Дополнительная комиссия составляет $\Delta C={sample["qty_gap"]}\times {math_number(sample["first_price_usd"], 2)}\times {math_number(FEE, 4)}={math_number(-sample["negative_first_fee_diff_usd"], 6)}$ USD. Разность свободной кассы H минус M равна {fmt(sample["first_cash_diff_usd"], 6)} USD, а разность NAV равна {fmt(sample["first_nav_diff_usd"], 6)} USD

К {day(sample["accrual_date"])} разность количества сохраняется. Отметка повышается с {fmt(sample["first_price_usd"], 2)} до {fmt(sample["accrual_price_usd"], 2)} USD, так что вклад переоценки равен {fmt(sample["accrual_price_move_diff_usd"], 2)} USD. Начисление {fmt(sample["accrual_rate_usd"], 2)} USD на входящую акцию дает H право на {fmt(sample["earned_h_usd"], 2)} USD и M право на {fmt(sample["earned_m_usd"], 2)} USD. Разность NAV равна сумме переоценки и разности прав за вычетом разницы комиссий

$$
{sample["qty_gap"]}({math_number(sample["accrual_price_usd"], 2)}-{math_number(sample["first_price_usd"], 2)})+{sample["qty_gap"]}\times{math_number(sample["accrual_rate_usd"], 2)}-{math_number(-sample["negative_first_fee_diff_usd"], 6)}={math_number(sample["accrual_nav_diff_usd"], 6)}\ \text{{USD}}
$$

При одной и той же разнице количества NAV сначала выше у M, а на контрольной дате начисления выше у H. Знак определяют переоценка, новое право и комиссия. В модели право признано в NAV {day(sample["accrual_date"])}. На закрытии {day(sample["pay_close"])} состоялась его условная выплата, новое начисление по этому праву равно нулю. Деньги доступны с открытия {day(sample["available_open"])} в календаре 2019 года.{available}
""".strip()


def year_text(result: Study) -> str:
    rows = [part.data for part in result.year.values() if part.data is not None]
    if not rows:
        return "Итоговое денежное разложение учебных лет остается UNKNOWN"
    display = "\n".join(
        f'| {r["year"]} | {r["quantity_days"]} / {r["closings"]} | {r["composition_days"]} | '
        f'{r["rights_days"]} | {fmt(r["price_move_diff_usd"], 2)} | {fmt(r["earned_diff_usd"], 2)} | '
        f'{fmt(r["negative_fee_diff_usd"], 6)} | {fmt(r["nav_diff_usd"], 6)} |' for r in rows
    )
    if len({(r["later_target_days"], r["later_order_days"]) for r in rows}) == 1 and rows[0]["later_target_days"] == rows[0]["later_order_days"]:
        next_statement = f'Целевые количества и заявки различались на {rows[0]["later_target_days"]} последующих сигналах каждого показанного года'
    else:
        counts = ", ".join(f'{r["year"]} - {r["later_target_days"]} для целей и {r["later_order_days"]} для заявок' for r in rows)
        next_statement = f"Последующие сигналы с различиями по годам: {counts}"
    return rf"""
На каждом закрытии использованы входящие количества для переоценки. Если $\Delta$ означает H минус M, изменение разрыва NAV равно $\Delta$ переоценки плюс $\Delta$ новых прав минус $\Delta$ комиссий. Суммы сверены от общего нулевого начального разрыва до последнего закрытия каждого года

| Учебный год | Разные количества / закрытия | Разный состав, дней | Разные права, дней | Переоценка, USD | Начисления, USD | Вклад комиссий, USD | Разность NAV, USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{display}

{next_statement}. После первого сигнала расчет предельных долей применялся к собственному состоянию каждой книги. Годовой итог включает переоценку следующих позиций, все новые права и комиссии последующих заявок. Он характеризует сохранение разницы между состояниями в построенных календарях
""".strip()


def archive_text(result: Study) -> str:
    rows = [part.data for part in result.archive.values() if part.data is not None]
    if not rows:
        return "Сопоставление масштаба с прежней условной программой США остается UNKNOWN"
    display = "\n".join(
        f'| {row["year"]} | {fmt(row["mean_bp_per_month"], 2, signed=True)} | {fmt(row["threshold_bp_per_month"], 3)} | '
        f'от {fmt(row["exact_block_low_bp"], 2, signed=True)} до {fmt(row["exact_block_high_bp"], 2, signed=True)} |'
        for row in rows
    )
    return f"""
Архив прежней условной программы США позволяет оценить наблюдаемый масштаб по календарным месяцам, отдельно для каждого года. Положительные средние разности логарифмического роста H и M ниже принятого ориентира практической величины. При пересборке месяцев полугодовыми блоками внутри года все доступные интервалы содержат ноль

| Год архива | Средняя H минус M, б.п./месяц | Ориентир, б.п./месяц | Интервал пересборки, б.п./месяц |
| --- | ---: | ---: | ---: |
{display}

Учебные годы демонстрируют механизм передачи разных целей в денежный результат. Архивные числа описывают масштаб только для изученных лет разработки. Независимое подтверждение преимущества на рынке, фактического исполнения и годового риска остается открытым
""".strip()


def manuscript(result: Study) -> str:
    return "\n\n".join((
        "### Почему один прогноз приводит к двум портфелям?",
        opening_text(result),
        "#### От акции к праву и стоимости счета",
        money_text(result),
        year_text(result),
        "#### Масштаб на архивных счетах",
        archive_text(result),
    )) + "\n"


def defense(result: Study) -> str:
    books = chosen(result)
    work = result.mechanism["2019"].data
    h, m = books.get("H"), books.get("M")
    intro = ("Доказательный пример частично недоступен. Сохранившиеся численные строки и причины приведены в сводке"
             if not (h and m and work) else
             f"При одном прогнозе в этом примере Келли выбирает потолок, а штраф Марковица за дисперсию дает внутреннюю долю. "
             f"В учебном примере обе книги покупают ZZ0000016 по модельной цене {fmt(work['first_price_usd'], 2)} USD. "
             f"Разность количества в пользу H равна {work['qty_gap']}, поэтому на первом закрытии комиссия уменьшает ее NAV относительно M "
             f"на {fmt(-work['first_nav_diff_usd'], 6)} USD. К {day(work['accrual_date'])} переоценка и право меняют знак, "
             f"разность NAV достигает {fmt(work['accrual_nav_diff_usd'], 6)} USD")
    display = ""
    if h and m and work:
        display = f"""
| Шаг | H | M |
| --- | ---: | ---: |
| Доля до покупки, % исходного NAV | {fmt(h["weight_pct"], 6)} | {fmt(m["weight_pct"], 6)} |
| Целая цель и первая подача, акций | {h["submitted_shares"]} | {m["submitted_shares"]} |
| Признанное учебное право, USD | {fmt(work["earned_h_usd"], 2)} | {fmt(work["earned_m_usd"], 2)} |
| Цель / заявка на втором сигнале, акций | {h["next_target_shares"]} / {h["next_submitted_shares"]} | {m["next_target_shares"]} / {m["next_submitted_shares"]} |
"""
    evidence = ("В архиве три средние разности H-M положительны и ниже ориентира практической величины, "
                "а интервалы полугодовых блоков содержат ноль" if all(part.data for part in result.archive.values())
                else "Архивное сопоставление полностью не подтверждено")
    return f"""# Как объяснить различие H и M

**Короткий ответ**

{intro}
{display}
**Вопрос комиссии. Если бумага одна и разность количества одинакова, почему лидер по NAV меняется и можно ли из этого вывести превосходство Келли?**

На первом закрытии разность стоимости бумаг погашается разностью оплаты, поэтому в NAV остается комиссия. Пока сохраняются акции, движение отметки и новое право меняют сумму. В день выплаты право меняет форму на денежную статью. {evidence}. Учебный пример объясняет механизм, рыночное преимущество требует независимой проверки

[Переход от доли к заявке](opening.csv)

[Арифметика первого закрытия и права](mechanism.csv)

[Годовые слагаемые и счетчики закрытий](year_balance.csv)

[Архивный масштаб и принятый порог](archive_scale.csv)

[Ключи численных утверждений](claims.csv)
"""
