"""Материал для главы о границах номиналов и расходов"""

from fractions import Fraction


def number(value, places=2):
    return format(Fraction(value), f".{places}f").replace(".", ",") if value is not None and value != "" else "UNKNOWN"


def section(summary, tables):
    bounds = tables["boundaries"]
    details = tables["window_details"]
    concentration = {(r["year"], r["model"], r["window"]): r for r in tables["concentration"] if r["side"] == "GROSS"}
    detail = {(r["year"], r["model"], r["window"]): r for r in details}
    example = next(r for r in bounds if (r["year"], r["model"]) == ("2020", "H"))
    e_year = detail["2020", "H", "YEAR"]
    annual = [r for r in details if r["window"] == "YEAR"]
    inner = [r for r in details if r["window"] == "CORE"]
    counts_year = {name: sum(r[name] for r in annual) for name in (
        "submitted", "recorded", "buy_submitted", "buy_recorded", "sell_submitted", "sell_recorded",
    )}
    counts_core = {name: sum(r[name] for r in inner) for name in ("submitted", "recorded")}
    start = [Fraction(r["opening_pct_year_fee"]) for r in bounds if r["opening_pct_year_fee"]]
    start_min, start_max = min(start, default=None), max(start, default=None)
    start_count = sum(r["opening_submitted"] for r in bounds)
    start_recorded = sum(r["opening_recorded"] for r in bounds)
    end_count = sum(r["last_submitted"] for r in bounds)
    b_h = next(r for r in tables["ranks"] if r["year"] == "2019" and r["pair"] == "B-H")
    hhi_down = sum(
        Fraction(concentration[r["year"], r["model"], "YEAR"]["hhi_exact"])
        < Fraction(concentration[r["year"], r["model"], "CORE"]["hhi_exact"])
        for r in bounds if all(concentration[r["year"], r["model"], w]["hhi_exact"] for w in ("YEAR", "CORE"))
    )
    half_changes = sum(
        concentration[r["year"], r["model"], "YEAR"]["batches_to_half"]
        > concentration[r["year"], r["model"], "CORE"]["batches_to_half"]
        for r in bounds if all(concentration[r["year"], r["model"], w]["batches_to_half"] for w in ("YEAR", "CORE"))
    )
    table = []
    for r in bounds:
        year, model = r["year"], r["model"]
        full, core = detail[year, model, "YEAR"], detail[year, model, "CORE"]
        full_c, core_c = concentration[year, model, "YEAR"], concentration[year, model, "CORE"]
        table.append(
            f"| {year} {model} | {number(core['gross_pct_initial'], 3)} | {number(full['gross_pct_initial'], 3)} | "
            f"{number(core['fee_usd'], 6)} | {number(full['fee_usd'], 6)} | "
            f"{core_c['batches_to_half']} / {full_c['batches_to_half']} |"
        )
    table = "\n".join(table)

    return f"""# Что меняется при включении первой партии и хвоста года

Сравниваем архивные книги H, B и M в трех отдельных стартах США 2019, 2020 и 2021 годов на версии {summary['source_sha']}. Весь год YEAR идет от начального закрытия с 100 000 USD до последнего закрытия календаря. CORE идет от закрытия после первой партии до закрытия после последней. Потоки относятся к $(start,end]$. Поэтому первая покупка попадает только в YEAR, последняя декабрьская партия входит в оба окна, а последующий декабрьский хвост выделен в отрезок 12 [Границы и суммы](screen.csv)

## Сколько известно о подачах

По дате execution на трех годах вместе учтено {counts_year['submitted']} подач. Из них {counts_year['recorded']} имеют одновременно FILLED и PRESENT. По покупкам это {counts_year['buy_recorded']} из {counts_year['buy_submitted']}, по продажам {counts_year['sell_recorded']} из {counts_year['sell_submitted']}. Во внутреннем окне запись есть у {counts_core['recorded']} из {counts_core['submitted']} подач. Первая партия добавляет {start_count} подач, с записью исполнения у {start_recorded} из них. Внутри CORE {counts_core["submitted"] - counts_core["recorded"]} подач без подтвержденной записи

У {summary['missing_reference_status'].get('NO_PRICE_REFERENCE', 0)} пропусков отсутствует ссылка на цену. У {summary['missing_reference_status'].get('OTHER_BOOK_CONTEXT_ONLY', 0)} есть только контекст другой книги. Эти поля описывают ценовой контекст. Причина отсутствия записи остается UNKNOWN во всех {summary['missing_submission_count']} случаях [Подачи и исходные статусы](submissions.csv), [Пропуски](missing.csv)

## Номиналы и комиссии

Номинал - сумма абсолютных подтвержденных покупок и продаж. Номинал в процентах измеряется от фиксированных начальных 100 000 USD каждой книги. Ставка комиссии в б.п. равна отношению суммы комиссии к подтвержденному номиналу соответствующей стороны или всего пакета, умноженному на 10 000. По покупкам, продажам и комиссии с R78 сверились {summary["batch_amount_checks"].get("MATCH", 0)} из {summary["batch_rows"]} партий. В архиве комиссия составляет 3 б.п. от исполненного номинала. По декабрьскому хвосту в каждой книге нет подач, подтвержденные суммы равны нулю, процент с записью и ставка комиссии не определены [Детализация по сторонам](window_details.csv), [Партии по датам](batches.csv)

| Год и книга | CORE, % начальных 100 000 | YEAR, % начальных 100 000 | Комиссия CORE, USD | Комиссия YEAR, USD | Партий до 50%, CORE / YEAR |
| --- | ---: | ---: | ---: | ---: | ---: |
{table}

Первая партия объясняет от {number(start_min, 4)}% до {number(start_max, 4)}% годовой комиссии. В последней партии есть {end_count} подач на девяти счетах. Ее суммы уже входят в CORE. По всем трем годам порядок суммарного номинала сохраняется B > M > H. В 2019 разность B минус H составляет {number(b_h['core_gap_usd'])} USD внутри года и {number(b_h['year_gap_usd'])} USD за весь год. Изменение разрыва на {number(b_h['change_due_to_edges_usd'])} USD относится к разнице первых покупок [Вклад двух краев](boundaries.csv), [Разности и порядок](ranks.csv)

## Концентрация

Для каждой партии берем долю ее номинала в сумме по окну. HHI - сумма квадратов этих долей. Для границы 50% упорядочиваем партии по номиналу и берем первый набор, достигший половины. Прибавление первой партии уменьшает HHI в {hhi_down} из {len(bounds)} годовых книг. Число крупнейших партий до 50% растет в {half_changes} книгах. Таблица сохраняет достигающие даты и сумму по предыдущему, еще недостаточному набору [Концентрация всего номинала и сторон](concentration.csv)

**Пример H, 2020 год.** Книга начинает {example['year_start']} и заканчивает {example['year_end']}. Первая партия {example['opening_execution']} добавляет {number(example['opening_gross_usd'])} USD номинала и {number(example['opening_fee_usd'], 6)} USD комиссии. Последняя партия {example['last_execution']} дает еще {number(example['last_gross_usd'])} USD номинала и {number(example['last_fee_usd'], 6)} USD комиссии, уже учтенных в CORE. За год покупки составляют {number(e_year['buy_usd'])} USD с комиссией {number(e_year['buy_fee_usd'], 6)} USD, продажи - {number(e_year['sell_usd'])} USD с комиссией {number(e_year['sell_fee_usd'], 6)} USD. HHI меняется с {number(concentration['2020', 'H', 'CORE']['hhi'], 6)} до {number(concentration['2020', 'H', 'YEAR']['hhi'], 6)}, число партий до половины номинала растет с {concentration['2020', 'H', 'CORE']['batches_to_half']} до {concentration['2020', 'H', 'YEAR']['batches_to_half']}

## Область применения

Сравнение описывает сохраненные исполнения прежней условной версии на данных разработки. Фиксированный знаменатель показывает объем операций относительно исходного капитала. Стоимость счета до подачи, фактическое исполнение на рынке, причины отсутствия записи и проскальзывание остаются за пределами этой проверки
"""
