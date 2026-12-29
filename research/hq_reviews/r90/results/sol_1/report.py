"""Вывод для главы с воспроизводимыми примерами по архивным долям"""

from collections import Counter
from fractions import Fraction

from attribution import BP, PAIRS, Comparison, Study, mean
from inputs import ISSUES, MANIFEST_HASH, MODELS, REVISION, YEARS
from tables import COHORTS, Deletion, agreement_status, bp, decimal, exact, form_values, order_counts


def ru(value: Fraction | int | None) -> str:
    return decimal(value).replace(".", ",") if value is not None else "UNKNOWN"


def percent(value: Fraction | None) -> str:
    return ru(100 * value if value is not None else None)


def by_pair(study: Study, pair: str) -> Comparison:
    return study.comparisons[PAIRS.index(pair)]


def composition_example(studies: list[Study]) -> Study:
    rows = [study for study in studies if study.books[0].support == study.books[2].support
            and by_pair(study, "H-M").allocation_tv is not None]
    return max(rows, key=lambda study: by_pair(study, "H-M").allocation_tv or Fraction(0))


def summary(studies: list[Study], removed: list[Deletion], account_agg: list[dict], pair_agg: list[dict],
            hashes: dict[str, str]) -> dict:
    source_stats = Counter(pos.status for study in studies for pos in study.period.positions)
    sample = composition_example(studies)
    full = next(study for study in studies if study.period.key[2] == "2021-01-29")
    negative = by_pair(full, "B-H")
    first_gap = next(study for study in studies if any(pos.outcome is None for pos in study.period.positions))
    incomplete = by_pair(first_gap, "H-M")
    discarded = next(row for row in removed if row.comparison.pair == "B-H" and row.sign_change == "REVERSED")
    return dict(status="OK", market_use="STOP", input_revision=REVISION, declared_input_manifest_sha256=MANIFEST_HASH,
                inputs=hashes, periods=len(studies), book_states=len(studies) * len(MODELS),
                pair_states=len(studies) * len(PAIRS), outcomes_by_status=source_stats, outside_positions=0,
                concentrations=account_agg, comparisons=pair_agg,
                same_composition_example=dict(signal=sample.period.key[2], period=sample.period.key[1],
                                              support=len(sample.books[0].support),
                                              normalized_tv={row.pair: exact(row.allocation_tv) for row in sample.comparisons}),
                negative_majority_example=dict(signal=full.period.key[2], pair=negative.pair,
                                               strict=order_counts(negative).strict, correct=order_counts(negative).correct,
                                               selection_bp=bp(negative.selection.value),
                                               projection_bp=bp(negative.projection.value),
                                               archive_gap_bp=bp(negative.archive_gap), fee_gap_bp=bp(negative.fee_gap),
                                               residual_bp=bp(negative.residual)),
                first_incomplete_example=dict(signal=first_gap.period.key[2], pair=incomplete.pair,
                                             selection_status=form_values(incomplete.selection)[0],
                                             projection_bp=bp(incomplete.projection.value),
                                             unresolved=incomplete.selection.unresolved),
                deletion_example=dict(signal=discarded.study.period.key[2], pair=discarded.comparison.pair,
                                      security_id=discarded.study.period.positions[discarded.issue].security_id,
                                      divisor=ISSUES, full_bp=bp(discarded.comparison.selection.value),
                                      without_bp=bp(discarded.result.value)))


def section(studies: list[Study], removed: list[Deletion], totals: dict) -> str:
    first_table = []
    for model in MODELS:
        books = [study.books[MODELS.index(model)] for study in studies]
        row = next(item for item in totals["concentrations"] if item["year"] == "ALL" and item["model"] == model)
        share = mean([book.stock_share for book in books if book.stock_share is not None])
        first_table.append(f'| {model} | {percent(share)} | {row["mean_positions"].replace(".", ",")} | '
                           f'{row["mean_hhi"].replace(".", ",")} | {row["mean_effective"].replace(".", ",")} |')
    concentrations = "\n".join(first_table)
    mix = composition_example(studies)
    hm = by_pair(mix, "H-M")
    bh, bm = by_pair(mix, "B-H"), by_pair(mix, "B-M")
    hm_total = next(row for row in totals["comparisons"] if row["year"] == "ALL" and row["pair"] == "H-M")
    order_table = []
    for i, pair in enumerate(PAIRS):
        aggregate = next(row for row in totals["comparisons"] if row["year"] == "ALL" and row["pair"] == pair)
        rates = [counts.share for study in studies if (counts := order_counts(study.comparisons[i])).share is not None]
        order_table.append(f'| {pair} | {aggregate["known_pairs"]} | {aggregate["strict_pairs"]} | {aggregate["correct_pairs"]} | '
                           f'{percent(mean([rate for rate in rates if rate is not None]))} | {aggregate["share_ties"]} | '
                           f'{aggregate["return_ties"]} | {aggregate["known_selection"]} / {aggregate["periods"]} |')
    orders = "\n".join(order_table)
    year_rows = []
    for year in COHORTS:
        rows = [next(row for row in totals["comparisons"] if row["year"] == year and row["pair"] == pair)
                for pair in PAIRS]
        label = "Все годы" if year not in YEARS else year
        values = " | ".join(row["mean_selection_common_bp"].replace(".", ",") for row in rows)
        year_rows.append(f'| {label} | {rows[0]["common_selection"]} / {rows[0]["periods"]} | {values} |')
    year_table = "\n".join(year_rows)
    sample = next(study for study in studies if study.period.key[2] == "2021-01-29")
    case = by_pair(sample, "B-H")
    other = next(study for study in studies if study.period.key[2] == "2019-12-31")
    other_case = by_pair(other, "B-H")
    primary = order_counts(case)
    counter = order_counts(other_case)
    ranked = sorted((term for term in case.terms if term.contribution is not None),
                    key=lambda term: -abs(term.contribution or 0))
    top, runner = ranked[:2]
    greatest_gap = max(case.terms, key=lambda term: abs(term.gap_d or 0))
    top_i, top_j = (sample.period.positions[i] for i in (top.first, top.second))
    runner_i, runner_j = (sample.period.positions[i].security_id for i in (runner.first, runner.second))
    gap_i, gap_j = (sample.period.positions[i].security_id for i in (greatest_gap.first, greatest_gap.second))
    gap_note = ("У этой же пары наибольший модуль разности долей." if greatest_gap == runner else
                f"Наибольший модуль разности долей у пары {gap_i} и {gap_j}, ее вклад {bp(greatest_gap.contribution).replace('.', ',')} б.п.")
    first_gap = next(study for study in studies if any(pos.outcome is None for pos in study.period.positions))
    incomplete = by_pair(first_gap, "H-M")
    missing_i = next(i for i, pos in enumerate(first_gap.period.positions) if pos.outcome is None)
    missing = first_gap.period.positions[missing_i]
    deletion = next(row for row in removed if row.comparison.pair == "B-H" and row.sign_change == "REVERSED")
    complete_removals = [row for row in removed if row.sign_change != "UNKNOWN"]
    reversed_removals = sum(row.sign_change == "REVERSED" for row in complete_removals)
    known_selection = sum(row.selection.value is not None for study in studies for row in study.comparisons)
    identified_sign = sum(row.selection.value is None and row.selection.certain_sign is not None
                          for study in studies for row in study.comparisons)
    disagreement = sum(row.selection.value is not None and
                       agreement_status(order_counts(row), row.selection) in {"MAJORITY_RIGHT_NEGATIVE", "MAJORITY_WRONG_POSITIVE"}
                       for study in studies for row in study.comparisons)
    net = ru(BP * case.selection.value) if case.selection.value is not None else "UNKNOWN"
    coeff = incomplete.coefficients[missing_i]
    return f"""# Как распределение долей связано с вкладом выбора

На 33 закрытых интервалах трех отдельных стартов США за 2019, 2020 и 2021 годы восстановлены доли $w_i=q_i E_i/N$ для 16 выпусков. $q_i$ - сохраненное количество после входного пакета, $E_i$ - условная цена входа в USD, $N$ - NAV той же книги после входных операций. Доля акций равна сумме $w_i$. Для концентрации делим каждую долю на эту сумму, затем складываем квадраты полученных долей. Эффективное число выпусков равно обратной величине этой суммы квадратов. Все 99 оценок состава доступны. [Доли и количества](weights.csv), [методика](../../../PLAN.md)

| Книга | Средняя доля акций, % NAV | Среднее число позиций | Средняя концентрация | Среднее эффективное число |
| --- | ---: | ---: | ---: | ---: |
{concentrations}

У H и M положительные позиции совпадают на {hm_total["same_support"]} из {hm_total["periods"]} дат. На сигнале {mix.period.key[2]} у обеих книг {len(hm.first.support)} одинаковых выпусков. Половина суммы абсолютных разностей нормированных долей равна {percent(hm.allocation_tv)}%, максимум среди дат с одинаковым набором. Для B-H и B-M на этой же дате она равна {percent(bh.allocation_tv)}% и {percent(bm.allocation_tv)}%. Метрика описывает различие распределений внутри акций. Коэффициенты вклада выбора используют доли от NAV и сохраняют исходную сумму в акциях. [Концентрация по датам](concentration.csv), [совпадение составов](composition.csv)

## Попарное тождество

Для пары книг $d_i=w_{{1,i}}-w_{{2,i}}$, $r_i$ - условная доходность выпуска с валовыми правами за интервал. При $n=16$ обозначим $D=\\sum_i d_i$ и $\\bar r=\\sum_i r_i/n$. Разность проекций в долях единицы равна $\\sum_i d_i r_i=D\\bar r+S$. Первое слагаемое связано с общей долей акций, а второе определяется как $S=\\sum_i d_i(r_i-\\bar r)$

Раскрытие пары дает $d_i r_i+d_j r_j-d_i r_j-d_j r_i$. В сумме всех пар первый тип слагаемых равен $(n-1)\\sum_i d_i r_i$, второй равен $D\\sum_i r_i-\\sum_i d_i r_i$. Поэтому

$$S=\\frac1{{16}}\\sum_{{i<j}}(d_i-d_j)(r_i-r_j)=\\sum_i(d_i-D/16)r_i$$

При пропуске сначала складываем коэффициенты по одному и тому же выпуску. Отсутствующий исход исключает точный ответ только при ненулевом итоговом коэффициенте. На 14 строках доходность UNKNOWN при известных концевых ценах и неизвестном начислении. Вклад выбора точен в {known_selection} из {totals["pair_states"]} сравнений, по 21 из 33 интервалов для каждой пары. Из пропусков еще в {identified_sign} сравнениях определяется знак при условии $r_i\\ge-1$ с произвольным конечным верхним значением. Границы компонентов рассчитаны на общих исходах, их отдельные экстремумы могут достигаться при разных подстановках. [Сгруппированные коэффициенты](coefficients.csv), [точные значения и границы](order.csv)

## Порядок долей и величина вклада

| Пара | Известных пар выпусков | Строгих с обеих сторон | Совпадений | Средняя по датам доля строгих совпадений, % | Ничьих долей | Ничьих исхода | Известный вклад по периодам |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{orders}

На интервале {sample.period.key[3]} - {sample.period.key[4]} для B-H совпали {primary.correct} из {primary.strict} строгих направлений. Вклад выбора при этом равен {net} б.п. Пара {top_i.security_id} и {top_j.security_id} дает {bp(top.contribution).replace(".", ",")} б.п. Для первой бумаги количества B и H равны {top_i.quantities[1]} и {top_i.quantities[0]}, цена входа {ru(top_i.entry_cents)} цента. Для второй количества равны {top_j.quantities[1]} и {top_j.quantities[0]}, цена входа {ru(top_j.entry_cents)} цента. Входные NAV B и H равны {ru(case.first.account.nav_start)} и {ru(case.second.account.nav_start)} USD. Из них получаем разность $d_i-d_j={ru(top.gap_d)}$ и разность доходностей $r_i-r_j={ru(top.gap_r)}$. Произведение с делением на 16 дает указанный вклад пары в долях единицы, умножение на 10 000 переводит его в б.п.

Следующая по модулю вклада пара {runner_i} и {runner_j} дает {bp(runner.contribution).replace(".", ",")} б.п. {gap_note} Обратный случай есть у B-H после сигнала {other.period.key[2]}. Совпали {counter.correct} из {counter.strict} строгих направлений, вклад выбора равен {bp(other_case.selection.value).replace(".", ",")} б.п. Противоположные знаки большинства и вклада наблюдаются в {disagreement} из {known_selection} точно определенных сравнений книг. [Полный ряд пар и оба ранга](pair_terms.csv)

Средний вклад выбора по общим полностью определенным интервалам, в б.п. за один интервал

| Старт | Общие интервалы из всех | B-H | H-M | B-M |
| --- | ---: | ---: | ---: | ---: |
{year_table}

При исключении всех 15 пар с одним выпуском оставляем делитель 16 и исходные доли. В B-H на {deletion.study.period.key[2]} исключение {deletion.study.period.positions[deletion.issue].security_id} меняет вклад с {bp(deletion.comparison.selection.value).replace(".", ",")} на {bp(deletion.result.value).replace(".", ",")} б.п. Строгая смена знака наблюдается в {reversed_removals} из {len(complete_removals)} проверок, где оба вклада численно известны. [Проверка по каждому выпуску](delete_issue.csv)

## Первый пропуск и связь с архивной разностью

На {first_gap.period.key[2]} у {missing.security_id} доходность UNKNOWN. В H и M по этой бумаге установлены нулевые количества. В прямой разности проекций коэффициент равен нулю, и разность известна ({bp(incomplete.projection.value).replace(".", ",")} б.п.). Для выбора коэффициент $d_i-D/16$ равен {ru(coeff)}, поэтому вклад выбора UNKNOWN. При указанной области доходности верхняя граница равна {bp(incomplete.selection.high).replace(".", ",")} б.п., нижняя не ограничена. Разделение на долю акций и выбор строже по данным, чем прямое сравнение проекций

В полном примере B-H архивная разность прироста равна {bp(case.archive_gap).replace(".", ",")} б.п. Условная проекция дает {bp(case.projection.value).replace(".", ",")} б.п., включая {bp(case.exposure.value).replace(".", ",")} б.п. от разницы общей доли акций. К архивной разности прибавляем разность выходных комиссий от NAV каждой книги ({bp(case.fee_gap).replace(".", ",")} б.п.) и вычитаем проекцию. Остаток по опубликованным числам равен {bp(case.residual).replace(".", ",")} б.п.

Результат описывает сохраненные составы на данных разработки с условными ценами и правами. Расчет использует доли после сделок. Правило выбора до решения, изолированный эффект концентрации и причинный эффект стратегии остаются за пределами этой проверки. [Итоги с равным весом дат по каждому старту](pair_summary.csv)
"""
