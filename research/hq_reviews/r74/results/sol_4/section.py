"""Воспроизводимый раздел о происхождении и двух ошибках передачи цены"""

from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction


def formatted(value, digits=4):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 64
        number = Decimal(value.numerator) / Decimal(value.denominator)
        number = number.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
        return format(number, ",f").replace(",", " ").replace(".", ",")


def count(value):
    return format(value, ",").replace(",", " ")


def render_section(receiver, calendar, errors, schedule):
    coverage = calendar["summary"]
    study = errors["summary"]
    examples = study["examples"]
    repeated_same = sum(row["repeat_unchanged"] for row in study["regimes"].values())
    nominal_same = sum(row["nominal_unchanged"] for row in study["regimes"].values())
    nonunit_same = sum(row["repeat_same_nonunit"] for row in study["regimes"].values())
    repeated = examples["repeat_max_abs"]
    nominal = examples["nominal_max_abs"]
    coincidence = examples["unchanged_nonunit"]
    synthetic = {row["case"]: row for row in receiver["rows"]["synthetic_source_checks.csv"]}
    verified = synthetic["VERIFIED_CLOSE"]
    phase_counts = []
    for row in errors["rows"]["price_errors.csv"]:
        phase_counts.append(
            f"| {row['regime']} | {row['phase']} | {count(row['known'])} | "
            f"{row['repeat_unchanged']} ({formatted(Fraction(row['repeat_unchanged_fraction']) * 100)}%) | "
            f"{row['nominal_unchanged']} ({formatted(Fraction(row['nominal_unchanged_fraction']) * 100)}%) |"
        )
    phases = "\n".join(phase_counts)
    bounds = "\n".join(
        f"| {regime} | {formatted(row['repeat_min_bp'])} … {formatted(row['repeat_max_bp'])} | "
        f"{formatted(row['nominal_min_bp'])} … {formatted(row['nominal_max_bp'])} |"
        for regime, row in study["regimes"].items()
    )
    return f"""# Происхождение цены и две ошибки передачи сценарной отметки

Производная цена выбирается после проверки исходной версии. Для обычной
цены получатель сверяет фазу, сигнал, дату и выпуск, а также равенство
переданного проверенного номинала полю source_cents. Пусть `c` -
этот номинал в центах, `s` - шкала на ту же дату. При
`q = round_even(cs)` выбирается только совпавшее с `q` отдельное поле
режима. Исходная строка, номинал и статус остаются отдельно от
`quote_usd`, который получает потребитель. Пустая исходная проекция
со статусом UNKNOWN остается неизвестной во всех шкалах

На вымышленном выпуске R59 подтвердил исходную пару
{verified['raw_source_close_usd']} / {verified['raw_admissible_close_usd']} USD.
Шкала {verified['requested_scale']} дала отдельную цену
{verified['consumer_quote_usd']} USD. Хеш исходной строки совпал до и после
передачи. Если в исходной паре сразу указать 2.00 / 2.40 USD, R59 вернет
CLOSE_VALUE_CONFLICT еще до применения шкалы. Передача уже выбранных
240 центов как исходного номинала дала STOP, так же как замена
производного поля результатом второго умножения. [Вымышленные
проверки](synthetic_source_checks.csv)

## Календарная изоляция

На {coverage['dates']} датах для {count(coverage['ordinary_rows'])}
обычных строк проверены ответы по четырем шкалам. На обрезанном и полном
наборах совпали все {count(coverage['prefix_matches'])} ответов, включая
{count(coverage['unknown_checks'])} UNKNOWN. В нужную фазу передается только
строка этой даты. Стык сигнала и оценки дал
{coverage['signal_close_shared']} общих ключей, стык проверки лимита
и оценки - {coverage['execution_close_shared']}. В каждом из двух наборов
пересечений по одному общему ключу осталось UNKNOWN в обеих фазах.
Три условных предложения исключены из обычного канала. Как подтвердить исходное равенство цены
через R59, проверено на вымышленных строках. На настоящем календаре
использованы только статические проекции и признаки доступности.
[Карта фаз](coverage.csv), [физические префиксы](projection_prefixes.csv),
[условные исключения](conditional_exclusion.csv)

## Численные отклонения

При повторном преобразовании получается `r = round_even(qs)`.
При ошибочной выдаче номинала вместо `q` возвращается `c`. Отклонения
равны `10 000 × (r/q − 1)` и `10 000 × (c/q − 1)` б.п.
Знаменатель в обоих расчетах - правильная однократная сценарная
цена на тот же ключ. Наблюдение для долей - строка соответствующей
фазы, поэтому совпадающие роли одной цены учитываются раздельно.
На каждом режиме доступны {count(study['known_price_rows'])}
обычных известных строк. Исключены {study['unknown_price_rows']} UNKNOWN
и {study['excluded_conditional_rows']} условные строки

| Режим | Фаза | Известных строк | Повтор не меняет число | Номинал совпадает с выбранной ценой |
| --- | --- | ---: | ---: | ---: |
{phases}

Всего из {count(study['known_regime_selections'])} выборок повтор оставил
то же число центов в {repeated_same} случаях, подстановка
номинала - в {nominal_same}. При неединичной шкале найдено
{nonunit_same} таких совпадения

Для целого `x` значение `round_even(xs)` равно `x` внутри области
`|x(s − 1)| < 1/2` цента и на ее границе при четном `x`.
Для повтора подставляется `x = q`, для подстановки номинала
`x = c`. В режиме {coincidence['regime']} на {coincidence['date']}
по {coincidence['security_id']} номинал, выбранная цена и повтор дали
{coincidence['correct_cents']} центов при `s = {coincidence['scale']}`.
Эта область требует явного доказательства происхождения входа:
целое число центов совпадает при разных способах его получения

| Режим | Знаковые границы повтора, б.п. | Знаковые границы подстановки номинала, б.п. |
| --- | ---: | ---: |
{bounds}

Наибольшее абсолютное отклонение повтора составило
{formatted(repeated['error_bp'])} б.п. в режиме {repeated['regime']} по
{repeated['security_id']} на {repeated['date']}. Повтор заменяет
{repeated['correct_cents']} на {repeated['repeated_cents']} центов.
Для подстановки номинала наибольшее отклонение составляет
{formatted(nominal['error_bp'])} б.п. в режиме {nominal['regime']} по
{nominal['security_id']} на {nominal['date']}. В этом примере
вместо {nominal['correct_cents']} передаются {nominal['nominal_cents']}
центов. [Точные границы](price_errors.csv), [достигающие
примеры](price_error_examples.csv)

Это ошибки передачи расчетной цены. Для рыночного проскальзывания
нужны подтвержденное исполнение и сравнение с котировкой, доступной
в момент заявки. Из статического пропуска цены нельзя определить
зависимость конкретного счета и его годовой исход. Все
{schedule['total_slots']} мест расписания имеют статус NOT_GRANTED
"""
