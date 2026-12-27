"""Воспроизводимый раздел о выборе ценовой фазы и ошибке движения"""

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


def render_section(delivered, phases, motion):
    delivery = delivered["summary"]
    phase = phases["summary"]
    movement = motion["summary"]
    example = movement["overall_example"]

    metrics = {(line["regime"], line["band_usd"]): line for line in movement["annual_bins"]}
    errors = []
    for mode in ("source", "0", "1", "2"):
        for band, label in (("<50", "< 50"), ("50-<100", "от 50 до < 100"), (">=100", "≥ 100")):
            row = metrics[mode, band]
            error = formatted(row["median_abs_error_bp"])
            maximum = formatted(row["max_abs_error_bp"])
            start = formatted(row["median_abs_start_bp"])
            start_max = formatted(row["max_abs_start_bp"])
            end = formatted(row["median_abs_end_bp"])
            end_max = formatted(row["max_abs_end_bp"])
            errors.append(f"| {mode} | {label} | {count(row['observations'])} | {error} / {maximum} | "
                          f"{start} / {start_max} | {end} / {end_max} |")
    table = "\n".join(errors)
    return f"""# Цена для назначенной фазы и ошибка движения на соседних закрытиях

Рассмотрены {phase['windows']} окон американского календаря
31.12.2019-30.12.2020. Ценовой вход выбирается по назначению, сигналу,
физической дате и выпуску. `signal` относится к закрытию сигнала,
`close` - к дневной оценке, `execution` - к проверке цены на первой
сессии после сигнала. Для исходной шкалы коэффициент равен единице и
выдается `source_cents`. Для режима проверяется, что отдельная цена
`m0_cents`, `m1_cents` или `m2_cents` равна результату ровно одного
умножения исходной цены на точную шкалу и округления к ближайшему целому
с выбором четного на половине. Значение исходной цены сохраняется отдельно

| Стык фаз | Общих ключей | Доступны в обеих фазах | UNKNOWN в обеих фазах |
| --- | ---: | ---: | ---: |
| Сигнал и закрытие на стыке окон | {phase['signal_close_shared']} | {phase['signal_close_known']} | {phase['signal_close_unknown']} |
| Исполнение и закрытие первой сессии | {phase['execution_close_shared']} | {phase['execution_close_known']} | {phase['execution_close_unknown']} |

На доступных общих ключах совпали исходные и все три новые цены. При
выдаче проведено {count(delivery['ok_calls'])} успешных проверок «строка и
шкала» и сохранено {count(delivery['unknown_calls'])} таких сочетаний с
UNKNOWN. На {phase['prefix_checks']} датированных границах проверены
физически обрезанные входы цены и шкалы. Все
{count(phase['prefix_pick_checks'])} выборок совпали с результатом
на полном наборе. В вымышленном контрольном запросе
замена исходных 200 центов производными 240 при шкале 6/5 дала STOP.
Вторая проверенная проекция при этом осталась доступной.
[Покрытие](coverage.csv), [изоляция](prefix_isolation.csv),
[вымышленные подмены](synthetic_failures.csv)

Три условные строки остаются предложениями SCENARIO_ONLY. Для будущего
допуска каждой требуется согласовать закрытие и право на одном ключе
с сохранением двух исходных отпечатков. В этой проверке доступны
подготовленная проекция и ключи предложения. Обычный получатель
блокирует выдачу conditional_close. [Статусы предложений](conditional_proposals.csv)

## Округление на последовательных закрытиях

Для каждого полного перехода `t₀ → t₁` в одном окне пусть `cᵢ` -
исходная цена в центах, `xᵢ = cᵢsᵢ` - точная сценарная цена,
`qᵢ` - ее целое округление. Ошибка измерения движения составляет
`10 000 × (q₁/q₀ − x₁/x₀)` б.п. Знаменатели относятся к началу
перехода в каждой из двух шкал измерения. Вклад конца равен
`10 000 × (q₁ − x₁)/q₀`, вклад начала -
`10 000 × x₁ × (1/q₀ − 1/x₀)`. Вклады складываются со знаком.
Обе погрешности цены не превосходят половины цента. Поскольку
`|1/q₀ − 1/x₀| = |q₀ − x₀|/(q₀x₀)`, абсолютная ошибка движения ограничена `5 000 × (1 + x₁/x₀)/q₀` б.п.

На {movement['calendar_transitions']} смежных календарных переходах
найдено {count(movement['expected_key_pairs'])} пар «выпуск и переход»,
из них {count(movement['complete_key_pairs'])} полных. У
{count(movement['unknown_endpoint_key_pairs'])} пар минимум один конец
имеет статус UNKNOWN. Группы определены исходной ценой `c₀/100` в USD.
По каждой шкале приведены медиана и максимум абсолютной ошибки и
абсолютных вкладов обоих концов

| Шкала | Исходная цена, USD | Наблюдений | Вся ошибка, б.п. | Вклад начала, б.п. | Вклад конца, б.п. |
| --- | --- | ---: | ---: | ---: | ---: |
{table}

В режиме 0 у бумаг дешевле 50 USD медиана абсолютной ошибки
{formatted(metrics['0', '<50']['median_abs_error_bp'])} б.п., у бумаг от
100 USD она составляет {formatted(metrics['0', '>=100']['median_abs_error_bp'])} б.п.
Наибольшее отклонение получено на {example['security_id']} с
{example['first_date']} по {example['last_date']} в режиме {example['regime']}.
Исходные цены {example['first_source_cents']} и {example['last_source_cents']}
центов преобразованы в {example['first_selected_cents']} и
{example['last_selected_cents']} центов. Отношение округленных цен дает
{formatted(example['rounded_change_bp'])} б.п., точный сценарий дает
{formatted(example['smooth_change_bp'])} б.п. Ошибка
{formatted(example['error_bp'])} б.п. складывается из
{formatted(example['start_component_bp'])} б.п. от начала и
{formatted(example['end_component_bp'])} б.п. от конца.
[Ошибки по окнам и группам](movement_rounding.csv),
[пары с пропуском](movement_gaps.csv)

Это оценка дискретности номинальных закрытий. Для оценки цены входа и
проскальзывания нужны цена сделки, сторона и лучшая доступная котировка
в заданный момент. Фактическое рыночное исполнение остается UNKNOWN.
Применение цен к счету имеет статус NOT_GRANTED
"""
