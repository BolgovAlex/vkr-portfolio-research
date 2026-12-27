"""Фрагмент главы об определимости цен по одновременным оценкам акций"""

from decimal import Decimal, localcontext
from fractions import Fraction


def number(value, places=2):
    ratio = Fraction(value)
    with localcontext(prec=50):
        exact = Decimal(ratio.numerator) / Decimal(ratio.denominator)
        return f"{exact:,.{places}f}".replace(",", " ").replace(".", ",")


def count(value):
    return f"{value:,}".replace(",", " ")


def held_table(years):
    lines = [
        "| Старт | Сессий | Выпусков по датам | Определены из сумм | Определены с гипотезой | Из них без своей цены исполнения | Полные срезы с гипотезой |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for key in ("2019", "2020", "2021", "all"):
        row = years[key]
        label = "Все" if key == "all" else key
        lines.append(f"| {label} | {count(row['sums']['sessions'])} | {count(row['held_coordinates'])} | "
                     f"{count(row['sums']['conditional_coordinates'])} | {count(row['with_execution']['conditional_coordinates'])} | "
                     f"{count(row['extra_determined_without_direct_anchor'])} | {count(row['with_execution']['full_rank_occupied_sessions'])} |")
    return "\n".join(lines)


def active_table(years):
    lines = [
        "| Старт | Требуемых отметок на сигналах | Вне системы | Не определены внутри системы | Определены из сумм | Определены только с гипотезой |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for key in ("2019", "2020", "2021", "all"):
        row = years[key]
        a = row["active_coverage"]
        label = "Все" if key == "all" else key
        lines.append(f"| {label} | {row['active_signal_coordinates']} | {a['OUTSIDE_SYSTEM']} | {a['UNKNOWN_IN_SYSTEM']} | "
                     f"{a['DETERMINED_FROM_SUMS']} | {a['ONLY_WITH_EXECUTION_HYPOTHESIS']} |")
    return "\n".join(lines)


def render(summary):
    years = summary["systems_by_year"]
    whole = years["all"]
    sums, extended = (whole[name] for name in ("sums", "with_execution"))
    ambiguous = summary["examples"]["signal_null_direction"]
    determined = summary["examples"]["inferred_with_execution"]
    return f"""# Определимость отметок по трем одновременным оценкам

Может ли дневная оценка акций заменить исходные котировки для нового решения? Проверка выполнена на трех отдельных стартах США с 31.12.2018 по 31.12.2021 по готовым таблицам прежней версии R70. В расчет входят {sums['sessions']} сочетаний старта и сессии, в каждом по три оценки H, B и M. Количество и оценка сведены по ключу старта, сессии и книги. Использованы остатки после сделок из регистра штаба, собранного из сохраненных условных исполнений без иных изменений количества. Для каждой сессии используется отдельная система

## Уравнение и проверяемые свидетельства

Для каждого выпуска из объединения положительных конечных остатков введем общую для трех книг отметку $p_i$ в USD. Матрица $A$ содержит количества, строка $j$ соответствует книге. Правая часть $v_j$ равна ее сохраненной оценке акций `marked_positions_usd`. Тогда $Ap=v$, то есть $v_j=\\sum_i A_{{ji}}p_i$. Дополнительный вариант добавляет уравнение $p_i=p_i^{{exec}}$ при единственной архивной цене собственного условного исполнения выпуска на этом же закрытии. При нескольких разных ценах по выпуску такое уравнение не добавляется

Отметка фиксирована среди всех рациональных решений, когда найдется комбинация строк $w^\\mathsf{{T}}A=e_i^\\mathsf{{T}}$. Тогда ее значение равно $w^\\mathsf{{T}}v$. Если $Az=0$ и $z_i\\ne0$, добавление кратного $z$ меняет нужную цену при тех же трех оценках. Если $w^\\mathsf{{T}}A=0$, а $w^\\mathsf{{T}}v\\ne0$, система противоречива и срез имеет статус STOP. Все равенства проверяются точно. Неположительное алгебраически фиксированное значение исключается из ценового покрытия. Проверка охватывает линейную определимость, существование положительного решения при свободных координатах не проверялось. [Системы и остатки](systems.csv), [отметки и ссылки на доказательства](held_marks.csv), [свидетельства](witnesses.jsonl)

{held_table(years)}

Без дополнительных цен ранг равен 3 на всех {sums['occupied_sessions']} сессиях с позициями. Три начальных состояния пусты. Ни одна из {count(whole['held_coordinates'])} координат не фиксируется тремя суммами. Допущение дает {whole['used_anchors']} собственных ценовых равенств внутри систем и еще {whole['extra_determined_without_direct_anchor']} отметок из сочетания этих равенств с суммами. Всего определяются {extended['conditional_coordinates']} координат на {extended['full_rank_occupied_sessions']} сессиях полного ранга, а {count(extended['unknown_coordinates'])} остаются неопределенными. На совместимых срезах остаток каждого равенства равен нулю. Противоречивых срезов, конфликтующих цен одного выпуска и известных неположительных отметок в выданных данных нет

Из {summary['execution_price_keys']} ключей с собственной архивной ценой у {summary['unique_anchors_outside_system']} выпусков на соответствующем закрытии нет конечного остатка ни в одной книге. Эти цены не входят в уравнения. У {summary['absent_exec_prices']} подач отсутствует запись исполнения, их собственная цена остается UNKNOWN. [Кандидаты на ценовые равенства](execution_candidates.csv) и [подачи без исполнения](missing_execution.csv)

## Почему оценка счета и цена выпуска различаются

На сигнале {ambiguous['date']} имеется {ambiguous['columns']} выпусков, ранг равен {ambiguous['rank']}, размерность неопределенности {ambiguous['nullity']}. Оценка акций B равна {number(ambiguous['marked_B_usd'])} USD. В книге B числятся {ambiguous['first_quantity'][1]} акций `{ambiguous['first_issue']}` и {ambiguous['second_quantity'][1]} акций `{ambiguous['second_issue']}`, в H и M этих двух выпусков нет. При изменении первой отметки на $+8t$ USD, а второй на $-7t$ USD изменение суммы B равно $105\\cdot8t-120\\cdot7t=0$. Суммы H и M тоже сохраняются. Второй выпуск входит в состав на сигнале и при этом его отметка меняется в семействе рациональных решений

На закрытии {determined['date']} система содержит {determined['positions']} выпусков. Если приравнять {determined['anchors']} отметок к архивным ценам исполнения, известная часть оценки B равна {number(determined['anchored_contribution_B_usd'])} USD. Из остатка оценки {number(determined['marked_B_usd'])} USD и {determined['target_quantity']} акций `{determined['security_id']}` следует условное значение {number(determined['conditional_value_usd'])} USD за акцию. У этой координаты нет своей записи исполнения на дату. Число следует из совпадения остальных отметок с ценами условных сделок

## Покрытие входов на сигнале

{active_table(years)}

Из {whole['active_signal_coordinates']} нужных отметок {whole['active_coverage']['OUTSIDE_SYSTEM']} относятся к выпускам вне конечных остатков всех трех книг на соответствующем сигнале. Для остальных {whole['active_coverage']['UNKNOWN_IN_SYSTEM']} есть ненулевая колонка системы, но цену можно изменить вдоль нулевого направления. В архиве сигнальные сессии и сессии исполнения не совпали, поэтому равенства по исполнениям не добавили ни одной отметки к входам на сигналах. Для переноса нужны датированные котировки по активному составу и по фактически перенесенным остаткам. Даже определенная в системе отметка сохраняет условный статус. Биржевое исполнение, глубина стакана и фактическое проскальзывание остаются UNKNOWN. [Покрытие по каждому сигналу и выпуску](signal_coverage.csv)
"""
