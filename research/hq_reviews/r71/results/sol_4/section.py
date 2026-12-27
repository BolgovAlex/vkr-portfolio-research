"""Воспроизводимый раздел о ценовых полях и округлении в сценариях М04"""

from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction


def formatted(value, digits=2):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 64
        number = Decimal(value.numerator) / Decimal(value.denominator)
        number = number.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
        return format(number, ",f").replace(",", " ").replace(".", ",")


def count(value):
    return format(value, ",").replace(",", " ")


def render_section(keys, arithmetic, edges, repeats):
    coverage = keys["summary"]
    result = arithmetic["summary"]
    unknown_reasons = coverage["closes_unknown_by_reason"]
    zero_days = " и ".join(day for _, day in result["zero_stops"])
    maximum = result["max_abs_rounding_error_case"]
    conditional = keys["rows"]["conditional_links.csv"]
    mark_gap = next(row for row in keys["rows"]["coverage_gaps.csv"] if row["source"] == "marks")
    execution_gap = next(row for row in keys["rows"]["coverage_gaps.csv"] if row["source"] == "execution")
    binary_edge = next(row for row in edges if row["case"] == "BINARY_NEAR_HALF")

    repeat_table = "\n".join(
        f"| {side} | {row['source_cents']} | {row['scale']} | {row['limit_cents']} | "
        f"{row['scaled_once_cents']} | {row['scaled_twice_cents']} | "
        f"{formatted(row['once_shift_bp_from_source'], 0)} / "
        f"{formatted(row['twice_shift_bp_from_source'], 0)} |"
        for side, row in zip(("Покупка", "Продажа"), repeats)
    )
    plan_table = "\n".join(
        f"| {row['date']} | {row['security_id']} | {row['conditional_scheduled_date']} | "
        f"{'Да' if row['conditional_scheduled_calendar'] == 'SESSION' else 'За горизонтом'} |"
        for row in conditional
    )
    return f"""# Единая цена закрытия и округление в годовых сценариях М04

На горизонте 31.12.2019-30.12.2020 проверены ключи {coverage['windows']} окон и
{coverage['sessions']} последующих сессий. Для числовой диагностики
использованы только вымышленные цены. Множитель из общего индексного
сценария применяется один раз к номинальной отметке своей даты

| Поле | Роль | Проверка выданных ключей |
| --- | --- | --- |
| marks | Отметка на закрытии сигнала | {coverage['marks_keys']} ключей, у {coverage['marks_unknown']} отсутствует номинальный допуск, строгие статусы UNKNOWN у всех {coverage['marks_strict_unknown']} |
| closes | Переоценка на текущей сессии | {count(coverage['closes_keys'])} ключей, {coverage['closes_unknown']} со статусом UNKNOWN |
| execution | Проверка лимита на первом закрытии после сигнала | {coverage['first_close_shared_keys']} общих ключей с closes, все признаки доступности совпали, {coverage['execution_unknown']} UNKNOWN |
| conditional | Зависимость условной отметки от денежного события | {coverage['conditional_keys']} связанных ключа, для допуска нужны оба компонента |

Для оценки и проверки лимита на первой сессии используется один результат
преобразования исходного закрытия по общему ключу. Сверка подтверждает
совпадение ключей и статусов. Для числовой сверки рыночной цены нужны
исходные суммы и отдельный допуск. У {unknown_reasons['cash_failure']}
неизвестных закрытий установлен признак проблемы с денежным событием,
у {unknown_reasons['basis_failure']} - с базой цены. У
{unknown_reasons['flags_missing']} оба признака пусты, у
{unknown_reasons['unknown_nominal_close']} они ложны. Пропуски marks
и execution относятся к {mark_gap['security_id']} на {mark_gap['date']}
и {execution_gap['date']}. Зависимость счета от пропуска определяется
составом и остатками. [Сверка окон](coverage.csv), [пробелы по ключам](coverage_gaps.csv)

Для трех записей PLAN_CLOSE_3 найден тот же ключ выпуска и даты в
закрытиях и денежных событиях. Исходная дата выплаты отсутствует,
а условная записана отдельно. Одно условное событие имеет плановый срок
за границей периода. Арифметический успех фазы conditional_close
сам по себе не дает допуска условной цены. [Связи событий](conditional_links.csv)

| Дата права и оценки | Выпуск | Условный срок | В календаре |
| --- | --- | --- | --- |
{plan_table}

## Ошибка округления

Пусть `c` - исходная цена в центах, `s > 0` - точная шкала,
`x = cs` - цена без округления, `q` - ближайший к ней целый цент.
Расстояние до ближайшего целого на отрезке между соседними целыми
не превышает половины цента. На точной половине выбирается четное
целое. Поэтому `|q − x| ≤ 1/2` цента, или 0,005 USD на акцию.
Это дает `10 000 × |q − x|/c ≤ 5 000/c` б.п. от исходной цены и
`10 000 × |q − x|/x ≤ 5 000/x` б.п. от плавной сценарной цены.
Разность сдвигов после и до округления равна
`10 000 × (q − cs)/c` б.п. При `s = 1` целое `c` восстанавливается
без ошибки

Каждый из {result['scale_rows']} опубликованных коэффициентов проверен на
вымышленных ценах 1, 2, 5, 10, 100, 1 000, 10 000 и 100 000 центов.
В {count(result['synthetic_cases'])} случаях максимальное абсолютное
отклонение от плавной цены составило
{formatted(result['max_abs_rounding_error_cents'], 8)} цента. Оно
достигнуто при исходных {maximum['source_cents']} центах в режиме
{maximum['regime']} на {maximum['date']}. Во всех
{result['unit_scale_cases']} случаях с единичной шкалой цена сохранилась.
Округление 1 цента дало STOP в режиме 0 на {zero_days}. По контракту
нулевая округленная цена недопустима, исходный пропуск дает UNKNOWN

Для имитации binary64 коэффициент вычисляется как
`float(L)/(float(A)/float(A0))`. Исходные USD в binary64 умножаются на
коэффициент, затем на 100. Результат округляется к ближайшему четному
целому. На закрепленной сетке целые результаты совпали во всех
{count(result['synthetic_cases'])} случаях. В этой сетке нет точных половин. В отдельном вымышленном
тесте 5 центов и `s = 7/10` дают ровно 3,5 цента и округление
до {binary_edge['admitted_cents']}. В binary64 значение
`{binary_edge['binary64_unrounded_cents']}` цента округляется
до {binary_edge['binary64_rounded_cents']}. При вымышленных 3 и 5 центах
со шкалой 1/2 получаются соответственно 1,5 и 2,5 цента, обе цены
округляются до 2. При 1 центе и той же шкале четный ноль дает STOP.
[Сетка](rounding.csv), [точные половины и пропуски](edge_cases.csv)

## Повторное применение шкалы

Вымышленные примеры ниже используют неизменный лимит и сдвиг в б.п.
от исходной цены. Правильное преобразование проходит проверку лимита
в обоих примерах. Пусть `q₁` - цена после одного преобразования,
а `q₂` - после повторного. Для покупки повтор создает отказ при
`q₁ ≤ L < q₂`, для продажи при `q₂ < L ≤ q₁`

| Сторона | Исходно, центы | Шкала | Лимит, центы | Один раз, центы | Дважды, центы | Сдвиг один раз / дважды, б.п. |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
{repeat_table}

В примере покупки отношение сценарной цены 12 USD к исходным 10 USD дает
+2 000 б.п. Для вымышленных 100 акций изменение условной оценки составляет
200 USD, или 0,2% от 100 000 USD начального капитала. Проверка лимита
относится к назначенному закрытию. Проскальзывание покупки измеряется
как `10 000 × (p − ask)/ask`, продажи как `10 000 × (bid − p)/bid`.
Здесь `p` - цена сделки, `ask` и `bid` - лучшие котировки на выбранный
момент. Для этой проверки доступны только ключи, признаки и шкала.
Рыночное исполнение остается UNKNOWN, расчет годового рыночного риска
имеет статус NOT_GRANTED
"""
