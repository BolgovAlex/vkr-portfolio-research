"""Материал для ВКР из расчетов по опубликованным агрегатам."""

from decimal import Decimal
from fractions import Fraction


def _integer(value):
    return f"{value:,}".replace(",", " ")


def _decimal(value, digits=2):
    return f"{Decimal(value):.{digits}f}".replace(".", ",")


def render(summary):
    widths = {(row["years"], row["field"]): row for row in summary["history"]}
    thresholds = {(row["years"], row["threshold"]): row for row in summary["full_thresholds"]}
    windows = {row["years"]: row for row in summary["unions"]}
    terminal = {(row["years"], row["field"]): row for row in summary["terminal"]}
    panel = {(row["years"], row["field"]): row for row in summary["independent_panel"]}
    fixed = {(row["years"], row["field"], row["threshold"]): row for row in summary["fixed"]}
    loss = widths[25, "full"]
    end_loss = terminal[25, "full"]
    full_kept = Fraction(end_loss["kept"], widths[25, "n"]["pairs"])
    widths_table, reserve_table = [], []
    for years in (25, 35, 40, 50):
        base, full = widths[years, "n"], widths[years, "full"]
        values = [_integer(base["minimum"]), _integer(full["minimum"]), full["median"].replace(".", ","),
                  full["first_min_signal"], _integer(windows[years]["always_full"])]
        widths_table.append("| " + " | ".join([str(years), *values]) + " |")
        suitable = [row for (span, _), row in thresholds.items()
                    if span == years and row["ending_months"] == row["months"]]
        row = max(suitable, key=lambda evidence: evidence["threshold"])
        values = [years, row["threshold"], row["months"], row["reserved_months"], row["after_reserve_passing_years"]]
        reserve_table.append("| " + " | ".join(_integer(value) for value in values) + " |")
    widths_table = "\n".join(widths_table)
    reserve_table = "\n".join(reserve_table)
    narrow, wide, upper = (thresholds[50, width] for width in (1000, 2500, 3000))
    positive = fixed[25, "positive", 1000]
    return f"""### Ширина ценовых входов и непрерывность календаря

Единица счета - пара из выпуска и сигнала, датированная следующим месяцем управления. В базовый срез n входят бумаги с кодом типа 10 или 11 и кодом площадки 1, 2 или 3 на самом сигнале. positive требует положительную цену на сигнале. tail21, tail63 и tail126 требуют последовательности положительных цен соответствующей длины в сессиях XNYS, full - по всем 253 сессиям до сигнала включительно. signed допускает ненулевые котировочные оценки отрицательного знака и служит отдельной характеристикой наблюдаемости

| Лет в окне | Минимум n | Минимум full | Медиана full | Первый сигнал минимума full | Те же выпуски full на всех сигналах |
| ---: | ---: | ---: | ---: | --- | ---: |
{widths_table}

За 25 лет ценовой фильтр full оставляет {_integer(loss['pairs'])} из {_integer(loss['n_pairs'])} пар n и исключает {_integer(loss['lost_from_n'])}, или {_decimal(loss['lost_pct_from_n'])}%. Для signed число пар равно {_integer(widths[25, 'signed']['pairs'])}, минимальная ширина {_integer(widths[25, 'signed']['minimum'])}. В независимой панели R107 число пар panel1 равно {_integer(panel[25, 'panel1']['pairs'])}, panel62 - {_integer(panel[25, 'panel62']['pairs'])}. Это сравнение размеров на общих месяцах. Пересечение ключей и доля покрытия одного источника другим остаются UNKNOWN. [История ширины](history.csv), [сопоставление численностей](panel.csv)

### Сколько лет остается после календарного резерва

Для каждого порога выделены все полные календарные годы и непрерывный участок, заканчивающийся декабрем 2021. Первую дату ниже порога при движении назад считаем границей участка. В таблице показан максимальный из заданных порогов full, выполненный во всех месяцах каждого окна. Первые 60 месяцев внутри окна отводятся под историю

| Лет в окне | Порог full | Месяцев до резерва | Месяцев в резерве | Полных календарных лет после резерва |
| ---: | ---: | ---: | ---: | ---: |
{reserve_table}

При пороге 2 500 полный участок до декабря 2021 начинается в {wide['ending_from']} и длится {wide['ending_months']} месяцев. Число полных календарных лет после отвода его первых 60 месяцев равно {wide['ending_after_training_full_years']}. При пороге 1 000 соответствующий участок начинается в {narrow['ending_from']}, а после такого же резерва остаются {narrow['ending_after_training_full_years']} полных лет. При пороге 3 000 участок до конца начинается в {upper['ending_from']} после месяца ниже порога {upper['ending_previous_month']}, длится {upper['ending_months']} месяцев. Число полных лет после резерва внутри него равно {upper['ending_after_training_full_years']}. Самый длинный участок этого порога расположен в {upper['longest_from']} - {upper['longest_through']} и длится {upper['longest_months']} месяца

В полной таблице указаны два календарных расчета. Первый отводит 60 начальных месяцев каждого исходного окна и показывает ширину в остатке, отдельно отмечая прохождение порога на самом резерве. Второй отводит первые 60 месяцев уже внутри непрерывного участка, доходящего до декабря 2021. Ширина каждого месяца проверена отдельно. Пригодность истории отдельного выпуска для обучения, наличие скорректированных доходностей и доступность тогдашней версии данных остаются UNKNOWN. [Пороги, границы и годы](thresholds.csv)

### Эффект знания последней даты и постоянного состава

Отбор по присутствию в n на последнем сигнале удаляет за 25 лет {_integer(terminal[25, 'n']['lost'])} из {_integer(terminal[25, 'n']['pairs'])} пар n, {_integer(terminal[25, 'positive']['lost'])} из {_integer(terminal[25, 'positive']['pairs'])} пар positive и {_integer(end_loss['lost'])} из {_integer(end_loss['pairs'])} пар full. Для full это {_decimal(end_loss['loss_pct'])}%. После обеих проверок число пар равно {_integer(end_loss['kept'])}, или {format(100 * full_kept, ".2f").replace(".", ",")}% исходных n за окно. Первая потеря относится к ценовому условию, вторая - к знанию будущего состава. Резерв 60 месяцев влияет на календарь управления. [Потери от последней даты](terminal.csv)

На 25 годах ширина full от 1 000 до 2 500 достижима на каждом сигнале при обновлении состава. В постоянном составе только {_integer(windows[25]['always_full'])} выпусков имеют full на каждом из 300 сигналов. В окнах 35, 40 и 50 лет даже порог 500 для full требует смены имен. Для положительной цены за 25 лет точное число постоянных выпусков остается UNKNOWN и лежит между {positive['fixed_lower']} и {positive['fixed_upper']}. Нижнюю границу дают постоянно полные ряды и число постоянно присутствующих за вычетом всех неположительных наблюдений в пересечениях с последней датой. Верхнюю ограничивают постоянно присутствующие и минимальное число положительных наблюдений в тех же пересечениях

Контрпример для positive использует три условных ключа на двух сигналах. Все три входят в n и только A входит в full на обоих сигналах. В одном варианте положительны A и B на обеих датах. В другом на первой дате положительны A и B, на второй - A и C. Месячная ширина и пересечения с конечным n совпадают, а общий положительный состав имеет два или один ключ. [Постоянный и обновляемый состав](fixed.csv)

Расчет использует опубликованные численности вторичной копии meliodaz версии 1 из S02. Ценовые окна измеряют наличие значений PRC. Реальное обучение и рыночный результат UNKNOWN, рыночный допуск STOP. Подтвержденных лет управления единым счетом на широком рынке США по этому срезу - 0. [Источник и область проверки](../../../README.md#происхождение-и-поля)
"""
