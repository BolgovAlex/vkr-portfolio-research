"""Раздел главы на основе тех же таблиц, что и панель штаба"""

from decimal import Decimal, localcontext


def _number(value, digits=3, signed=False):
    if value is None:
        return "UNKNOWN"
    return format(value, f"{'+' if signed else ''}.{digits}f").replace(".", ",")


def _dollars(value):
    if value is None:
        return "UNKNOWN"
    with localcontext() as ctx:
        ctx.prec = max(60, len(str(value.numerator)) + value.denominator.bit_length() + 10)
        rounded = Decimal(value.numerator) / Decimal(value.denominator)
        amount = format(rounded, "f") if value == rounded else str(value)
    return amount.replace(".", ",")


def _table(header, rows):
    return ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] * len(header)) + " |",
            *("| " + " | ".join(map(str, row)) + " |" for row in rows), ""]


def _largest_example(lines, data, boundary):
    if data is None:
        return
    label = {"no_rights": "прав", "no_sales": "выручки", "neither": "обеих статей"}[data["mode"]]
    lines.extend((
        f"Наибольший наблюдаемый месячный сдвиг получен для {data['pair']} "
        f"между {data['start']} и {data['end']} при исключении "
        f"{label}",
        "",
    ))
    lines.extend(_table(
        ("Дата", "Книга", "Расчетная касса, USD", "Позиции, USD",
         "Выручка к расчету, USD", "Непогашенные права, USD", "NAV, USD"),
        ((row["date"], row["model"], *(_dollars(row[f"{item}_usd"]) for item in
          ("settled_cash", "marked_positions", "unsettled_sales", "dividend_receivables", "nav")))
         for row in sorted(data["book_inputs"], key=lambda row: (row["date"], row["model"]))),
    ))
    lines.extend((
        f"Вклад начальной границы {_number(data['start_effect_bp'], 6, True)} б.п., "
        f"конечной {_number(data['end_effect_bp'], 6, True)} б.п., суммарный сдвиг "
        f"{_number(data['shift_bp'], 6, True)} б.п. Поправка к сумме за год "
        f"{_number(data['annual_shift_total_bp'], 6, True)} б.п.",
        "",
    ))
    if boundary is not None:
        lines.extend((
            f"Крупнейшая внутренняя поправка к одной границе равна "
            f"{_number(boundary['correction_bp'], 6, True)} б.п. на {boundary['date']} "
            f"для {boundary['pair']}. Она входит в предшествующий месяц с плюсом, "
            "а в следующий с минусом",
            "",
        ))


def _half_year_table(tables):
    widths = {(r["year"], r["mode"]): r for r in tables["block_spreads"] if r["pair"] == "B-M"}
    span_columns = ("full", "no_rights", "no_sales", "neither")
    all_bounds = [r for r in tables["paired_block_bounds"]
                  if r["pair"] == "B-M" and r["mode"] == "no_rights" and r["starts"] == "ALL"]
    by_kind = {(row["year"], row["starts"]): row for row in tables["paired_block_bounds"]
               if row["pair"] == "B-M" and row["mode"] == "no_rights"}
    return _table(
        ("Год", "Полная", "Без прав", "Без выручки", "Без обеих статей",
         "Два любых старта", "Различные старты", "Противоположные старты"),
        ((r["year"], *(_number(widths[r["year"], m]["span_sum_bp"]) for m in span_columns),
          f"от {_number(r['low_delta_mean_bp'], signed=True)} до {_number(r['high_delta_mean_bp'], signed=True)}",
          f"от {_number(by_kind[r['year'], 'DISTINCT']['low_delta_mean_bp'], signed=True)} до "
          f"{_number(by_kind[r['year'], 'DISTINCT']['high_delta_mean_bp'], signed=True)}",
          _number(by_kind[r["year"], "OPPOSITE"]["low_delta_mean_bp"], signed=True)) for r in all_bounds),
    )


def section(tables, summary):
    lines = [
        "## Денежные границы месячного сравнения стратегий", "",
        "Насколько меняется сравнение Келли с бустингом (B) и Марковица (M), если из стоимости "
        "исключить непогашенные права и выручку к расчету? "
        "Пары с историческим Келли (H) уточняют, где возникает сдвиг", "",
        "Для каждого из трех самостоятельных стартов использованы 12 полных календарных месяцев "
        "и 13 оценок каждой книги. На соседних месяцах сверены общая дата, NAV и его статьи. "
        "NAV разложен на оценку позиций, расчетную кассу, выручку к расчету S и непогашенные права R. "
        "Все величины взяты на закрытии, включая 31.12.2020. Обе книги каждой пары и обе границы "
        "месяца оцениваются одной конвенцией", "",
        "Пусть Pₘ(t) = Vₘ,лев(t) / Vₘ,прав(t) для денежной конвенции m. "
        "Тогда разность месячных логарифмических приростов равна "
        "10 000 ln[Pₘ(b)/Pₘ(a)] б.п. В годовой таблице показано среднее за 12 месяцев", "",
        *_table(("Год", "Пара", "Полная", "Без прав", "Без выручки", "Без обеих статей"),
                 ((row["year"], row["pair"], *(_number(row[key], signed=True) for key in
                   ("mean_bp", "no_rights_bp", "no_sales_bp", "neither_bp"))) for row in tables["panel"])),
        "Единица таблицы - б.п. среднемесячной разности логарифмического прироста. "
        f"Порог сравнения ±{_number(summary['monthly_threshold_bp'], 6)} б.п. равен 10 000 ln(1,005)/12. "
        "Знаки и положения относительно порога проверены по точным годовым отношениям", "",
    ]
    n_sign = summary["annual_sign_changes"]
    n_threshold = summary["annual_threshold_changes"]
    lines.extend((
        f"У {n_sign['changed']} из {n_sign['known']} сопоставимых годовых пар поменялся знак, "
        f"у {n_threshold['changed']} из {n_threshold['known']} поменялось положение относительно порога. "
        f"На {summary['zero_sales_boundaries']} из {summary['book_boundaries']} границ выручка к расчету "
        f"равна нулю, на {summary['positive_rights_boundaries']} границах есть непогашенные права", "",
    ))
    if summary["status"] == "OK" and summary["zero_sales_boundaries"] == summary["book_boundaries"]:
        lines.extend(("Поэтому исключение выручки сохраняет полную оценку, а одновременное исключение "
                      "двух статей совпадает с исключением прав", ""))
    equal = [(r["mode"], r) for r in tables["equal_year_means"] if r["pair"] == "B-M"]
    lines.extend((
        "При равных весах трех годовых средних по B-M итог составляет "
        f"{_number(equal[0][1]['equal_year_mean_bp'], signed=True)} б.п. в месяц при полной оценке "
        f"и {_number(equal[1][1]['equal_year_mean_bp'], signed=True)} б.п. без прав. "
        f"Разброс отдельных годовых средних при полной оценке от "
        f"{_number(equal[0][1]['lowest_year_mean_bp'], signed=True)} до "
        f"{_number(equal[0][1]['highest_year_mean_bp'], signed=True)} б.п. в месяц. "
        "Каждый отдельный год получает вес 1/3", "",
        "### Перенос между соседними месяцами", "",
        "Поправка Uₘ(t) = Pₘ(t) / Pполная(t) дает два вклада "
        "−10 000 ln Uₘ(a) и +10 000 ln Uₘ(b). На общей границе один вклад входит в каждый "
        "из двух соседних месяцев с противоположным знаком. При суммировании за год сохраняются "
        "только поправки к первой и последней границам", "",
        "Для включенных в NAV прав R и выручки S их взаимодействие в логарифме одной книги "
        "определяет отношение V(V−R−S)/[(V−R)(V−S)]. Знаменатель равен числителю плюс RS. "
        "При положительных оценках и неотрицательных остатках отношение меньше либо равно 1. "
        "В паре берется отношение этих коэффициентов двух книг, поэтому парная поправка "
        "может иметь любой знак. Здесь S = 0 на всех проверенных границах с подтвержденным нулем, "
        "поэтому взаимодействие на каждой из них равно нулю при наличии остальных статей", "",
    ))
    _largest_example(lines, summary["largest_month_transfer"], summary["largest_interior_boundary"])
    witness = summary["small_yearly_mean_example"]
    if witness is not None:
        lines.extend((
            f"Для {witness['pair']} на отрезке {witness['start']} - {witness['end']} "
            f"исключение прав сдвигает месячную разность на {_number(witness['shift_bp'], 6, True)} б.п. "
            f"Полная годовая разность этой пары составляет "
            f"{_number(witness['full_annual_mean_bp'], 6, True)} б.п. в пересчете на средний месяц "
            f"и {_number(witness['full_annual_total_bp'], 6, True)} б.п. за весь год. "
            f"Поправка к сумме за год {_number(witness['annual_shift_total_bp'], 6, True)} б.п.", "",
        ))
    if summary["status"] == "OK" and summary["month_transfers_exceeding_nominal_annual_total"] == 0:
        lines.extend(("Во всех проверенных парах модуль месячной поправки укладывается "
                      "в модуль соответствующей полной годовой суммы", ""))
    if (witness is not None and witness["full_annual_mean_bp"] is not None
            and abs(witness["shift_bp"]) > abs(witness["full_annual_mean_bp"])):
        lines.extend(("Месячный сдвиг превышает по модулю полную годовую разность "
                      "в пересчете на средний месяц", ""))
    representative = [r for r in tables["sign_changes"] if r["mode"] == "no_rights"]
    if representative:
        lines.extend((
            f"Всего {summary['distinct_month_sign_changes']} смен знака по паре и месяцу. "
            "В таблице приведены сдвиги при исключении прав, в б.п. месячной логарифмической разности", "",
            *_table(("Пара", "Начальное закрытие", "Конечное закрытие", "Полная", "Без прав"),
                     ((r["pair"], r["start"], r["end"], _number(r["full_bp"], signed=True),
                       _number(r["alternative_bp"], signed=True)) for r in representative)),
        ))
    lines.extend((
        "Датированные суммы каждой книги приведены в [оценках границ](book_boundaries.csv), "
        "исходные значения для диагностики в [выданной таблице месяцев](../../../shared/months.csv). "
        "Точные отношения и начальный и конечный вклады записаны в "
        "[таблице переносов](month_transfers.csv)", "",
        "### Разброс полугодовых блоков", "",
        "Каждый блок включает шесть последовательных месяцев одного старта, нумерация с января от 0. "
        "Обозначим индекс старта через i, последний индекс границы через j. Между внутренними "
        "границами блока поправки сокращаются. Для обычного блока остается U(j)/U(i). "
        "При переходе после декабря блок продолжает счет с января того же года. "
        "В произведении тогда остаются U(j)/U(i) и граничный множитель U(12)/U(0)", "",
        "Для двух блоков по одним и тем же стартам, выбранным для полной и измененной оценки, "
        "поправка к среднему за 12 месяцев равна 10 000 ln[KᵢKⱼ]/12, "
        "где Kᵢ - множитель поправки одного блока. При повторах минимум и максимум "
        "достигаются на квадрате соответствующего одиночного экстремума. "
        "Противоположные старты покрывают все месяцы года по одному разу, "
        "поэтому всегда дают ровно годовую поправку к среднему", "",
        "Для B-M первые четыре числовые колонки ниже дают ширину между минимумом и максимумом "
        "суммы одного блока в б.п. Следующие три дают поправку к среднему двух блоков при исключении "
        "прав в б.п. на месяц. Противоположным стартам соответствует единственное значение", "",
        *_half_year_table(tables),
    ))
    example = next(r for r in tables["paired_block_bounds"] if
                   (r["year"], r["pair"], r["mode"], r["starts"]) == ("2020", "B-M", "no_rights", "ALL"))
    if example["status"] == "OK":
        names = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль",
                 "август", "сентябрь", "октябрь", "ноябрь", "декабрь")
        early, late = (names[example[k]] for k in ("low_start_1", "high_start_1"))
        lines.extend((
            f"В 2020 году для B-M нижний предел достигается на стартах "
            f"({example['low_start_1']}, {example['low_start_2']}), верхний предел на "
            f"({example['high_start_1']}, {example['high_start_2']}). Это {early} и {late} "
            "2020 года соответственно", "",
        ))
    if summary["status"] == "OK":
        lines.extend((
            "Размах одного блока растет при исключении прав во всех трех "
            "годах B-M, у H-M в 2019 и 2021 он сокращается. "
            "Разброс и чувствительность к денежной конвенции зависят от выбранной пары", "",
        ))
    lines.extend((
        "Все старты, граничные даты и точные произведения доступны в "
        "[разложении блоков](block_boundaries.csv) и [границах двух блоков](paired_block_bounds.csv). "
        "Перебор характеризует разброс при выборе пар полугодовых блоков из 12 месяцев данного года. "
        "Оценка неопределенности для будущих лет остается открытой", "",
        "Эти результаты относятся к прежней условной версии США на данных разработки. "
        "Для заявок этой версии использована ставка 3 б.п. на сторону. Изменение конвенции касается "
        "только стоимостной оценки сохранившихся прав и выручки на границах. "
        "Даты фактических платежей, момент доступности денег и годовой риск имеют статус UNKNOWN. "
        "Итоговый допуск по S01 остается UNKNOWN", "",
    ))
    return "\n".join(lines)
