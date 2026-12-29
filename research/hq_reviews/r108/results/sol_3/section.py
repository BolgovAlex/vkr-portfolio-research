"""Готовит фрагмент ВКР из таблиц роли R108."""


def number(value):
    return 'UNKNOWN' if value is None else f'{value:,}'.replace(',', ' ')


def rate(value):
    return 'UNKNOWN' if value is None else value.replace('.', ',') + '%'


def interval(a, b):
    return f'{number(a)} - {number(b)}'


def render(summary, tables):
    if summary['calculation_status'] == 'UNKNOWN':
        return ('# Учет прежних позиций\n\nЧасть переходов имеет статус UNKNOWN. '
                'Числа по измеримым переходам сохранены в transition_details.csv. '
                'Поля, требующие полного ряда, остаются пустыми. Рыночный счет STOP\n')
    domains = {row['years']: row for row in tables['transition_details']}
    bounds = {(row['years'], row['held']): row for row in tables['baskets']}
    peak = {(row['years'], row['metric']): row for row in reversed(tables['peaks'])}
    base, wide = domains[25], domains[50]
    last = summary['terminal_without_outgoing_pair']
    annual_peak = max(tables['years'], key=lambda row: row['full_no_positive'] or 0)
    witness = tables['attaining_baskets'][-1]
    lines = [
        '# Учет прежних позиций при потере допуска и положительного PRC', '',
        'Исходный full требует положительного PRC по ключу выпуска на каждой из 253 сессий до сигнала '
        'включительно. На следующей дате отдельно проверяются допуск к базовому списку по текущим кодам '
        'и положительности PRC. Коды отбора и знак цены описывают архивную строку. Переходы считаются '
        'после фиксации исходного среза, обе даты входят в календарное окно', '',
        '| Лет | Соседние пары | Исходные full | Полный допуск сохранен | В списке, full утрачен | '
        'Строки нет | Код неизвестен | Код исключает |',
        '| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |',
    ]
    for row in domains.values():
        fields = ('years', 'transitions', 'initial_full', 'full_kept', 'full_broken', 'full_absent',
                  'full_unknown', 'full_excluded')
        lines.append('| ' + ' | '.join(number(row[key]) for key in fields) + ' |')
    lines.extend([
        '', 'Вне следующего списка лежат отсутствующие строки, строки с неизвестным кодом и строки '
        'с исключенным кодом. Из этой суммы вычитается число строк с положительным PRC вне списка. '
        'Остаток вычитается из всех прежних full без положительного PRC, получая число пропусков внутри списка. '
        'У сохранивших full положительный PRC следует из самого условия отбора', '',
        '| Лет | В списке без full, PRC положителен | В списке, PRC не положителен или отсутствует | '
        'Вне списка с положительным PRC | Вне списка без положительного PRC | '
        'Всего без положительного PRC | Доля от исходных full | Пары с пропуском |',
        '| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |',
    ])
    for row in domains.values():
        fields = ('years', 'broken_positive', 'broken_no_positive', 'full_exit_positive', 'full_off_no_positive',
                  'full_no_positive')
        lines.append('| ' + ' | '.join(number(row[key]) for key in fields)
                     + f" | {rate(row['no_positive_rate_pct'])} | {number(row['transitions_with_full_gap'])} |")
    lines.extend([
        '', f"За 25 лет из {number(base['full_off_candidates'])} прежних full, покинувших базовый список, "
        f"у {base['full_exit_positive']} сохранился положительный PRC. Эти случаи приходятся на "
        f"{base['transitions_with_positive_off']} перехода. Если позиция еще на счете, ее требуется вести вне "
        'актуального списка даже при доступной отметке. Среди оставшихся кандидатов потерю full при '
        f"положительном текущем PRC показывают {number(base['broken_positive'])} строк. "
        f"Из {number(base['full_no_positive'])} пропусков в {number(base['full_absent'])} случаях отсутствует сама строка, "
        f"в {number(base['broken_no_positive'])} случаях строка осталась в списке, еще в {base['off_row_no_positive']} "
        'строка есть вне списка. На этой проекции число выходов с неизвестным кодом в исходном full равно нулю', '',
        'Число записей с пустым полем PRC среди оставшихся без положительной цены ограничено агрегатами. '
        'Если M - число всех неположительных или пустых PRC в новом списке, m - число пустых полей среди них, '
        'а B - число прежних full в этой группе, пересечение лежит от max(0, B + m - M) до min(B, m). '
        'Оба края достигаются выбором сначала непустых либо сначала пустых полей для B строк. '
        'Для сохранившихся строк вне списка знак и пустота отдельно неизвестны, диапазон пустых полей '
        'от нуля до числа этих строк без положительного PRC. За 25 лет суммы покомпонентных границ для '
        f"пустого PRC в списке составляют {interval(base['broken_blank_lower'], base['broken_blank_upper'])}, "
        f"вне списка при существующей строке {interval(base['off_row_blank_lower'], base['off_row_blank_upper'])}. "
        f"Вместе с отсутствующими строками получается {interval(base['no_row_or_blank_lower'], base['no_row_or_blank_upper'])} "
        'из 6 512 случаев. Одинаковые общие счетчики допускают обе раскладки пустых и неположительных полей', '',
        f"На 50-летнем окне максимальная потеря full равна {peak[50, 'full_not_kept']['count']} в переходе "
        f"из {peak[50, 'full_not_kept']['return_month']} в {peak[50, 'full_not_kept']['next_return_month']}. "
        f"Больше всего прежних full выпало из базового списка на границе {peak[50, 'full_off_candidates']['return_month']} "
        f"и {peak[50, 'full_off_candidates']['next_return_month']}, всего {peak[50, 'full_off_candidates']['count']}. "
        f"Пик новых full равен {peak[50, 'new_full']['count']} между {peak[50, 'new_full']['return_month']} "
        f"и {peak[50, 'new_full']['next_return_month']}. Пик входа в базовый список равен "
        f"{number(peak[50, 'entered']['count'])} между {peak[50, 'entered']['return_month']} "
        f"и {peak[50, 'entered']['next_return_month']}. За 50 лет было {wide['year_crossings']} переходов через "
        f"конец года с {wide['measured_crossing_gap_rows']} пропусками, отнесенными к исходному месяцу управления. "
        f"За 25 лет годовой максимум числа пропусков из full равен {annual_peak['full_no_positive']} "
        f"в {annual_peak['management_year']} году. На заключительном сигнале {last['signal']} остаются "
        f"{number(last['initial_full'])} full, исходящий переход за пределами окна", '',
        '## Границы для неизвестной корзины', '',
        'Если из N исходных full у D нет положительного PRC на следующей дате, среди k различных '
        'прежних позиций потеря цены лежит от max(0, k - (N - D)) до min(k, D). Для нижней '
        'границы сначала набираются позиции с положительным PRC, для верхней сначала позиции без '
        'него. Это расположение можно заполнить внутри шести наблюдаемых категорий. Такую же '
        'границу применяем к подмножеству без положительного PRC вне следующего списка', '',
        '| Лет | Измеримые пары | 8 позиций | 16 позиций | 50 позиций | 100 позиций |',
        '| ---: | ---: | ---: | ---: | ---: | ---: |',
    ])
    for years, row in domains.items():
        ranges = [interval(bounds[years, k]['no_positive_sum_lower'], bounds[years, k]['no_positive_sum_upper'])
                  for k in (8, 16, 50, 100)]
        lines.append(f"| {years} | {row['measured_transitions']} | " + ' | '.join(ranges) + ' |')
    lines.extend([
        '', f"Для 100 позиций в переходе из {witness['return_month']} верхней границы 53 достигают "
        f"{witness['absent_no_positive']} отсутствующих строк, {witness['off_row_no_positive']} строки вне списка "
        f"без положительной цены и {witness['broken_no_positive']} строк в списке без нее. Еще "
        f"{witness['kept_positive']} позиций можно выбрать среди сохранивших full. При выборе всех 100 из "
        'сохранивших full нижняя граница равна нулю. Суммы в таблице относятся к независимым '
        f"помесячным корзинам. На 50-летнем окне цена может отсутствовать в {wide['transitions_with_full_gap']} "
        f"из {wide['transitions']} пар для каждого из четырех размеров. Минимальный full по сигналам "
        f"равен {wide['min_full_on_known_months']}, поэтому все размеры измеримы на всех парах. "
        'При неизвестном составе гарантия '
        'отсутствия пропуска действует только при D = 0', '',
        'В будущем счете количество сохраняется до подтвержденного исполнения или доказанного прекращения '
        'прав по выпуску. Отдельно сохраняются устойчивый ключ выпуска и класса, дата и статус последней '
        'подтвержденной оценки, идентификатор события, количество на дату права и открытое требование. '
        'При неизвестной цене сохраненной позиции оценка и зависящее от нее решение остаются UNKNOWN. '
        'Сумму, валюту, дату погашения и дату доступности денег подтверждают документы по событию и учетная запись. '
        'Движение кассы относится к подтвержденному поступлению. Рыночный счет STOP, подтвержденных лет управления '
        'по этому срезу 0', '',
        'Источник агрегатов R108 - вторичная копия meliodaz на Kaggle версии 1 из S02. '
        'Историческая полнота, доступность версии в момент сигнала и цена исполнения остаются UNKNOWN. '
        '[Описание поставки](https://www.kaggle.com/datasets/meliodaz/crsp-with-mkt-ret-68-24)', '',
    ])
    return '\n'.join(lines)
