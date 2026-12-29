"""Результаты для главы и точные контрольные примеры"""

from fractions import Fraction
from itertools import combinations

from inputs import MANIFEST_HASH, REVISION
from limits import BP, INITIAL_CENTS, METHODS, Day, Example, Issue, Scan, quantity_bound
from tables import PAIRED_DATE, compare, comparison_counts, decimal, make_threshold_inputs, ru, state_label


def starts_by_year(days: list[Day]) -> dict:
    output = {}
    for year in ("2019", "2021"):
        in_year = [day for day in days if day.key[0] == year]
        methods = {}
        for i, method in enumerate(METHODS):
            rows = [day.methods[i] for day in in_year]
            max_bp = max(zip(in_year, rows, strict=True), key=lambda row: row[1].excess_bp())
            max_usd = max(zip(in_year, rows, strict=True), key=lambda row: row[1].excess_usd())
            methods[method] = dict(known=sum(row.known for row in rows), breached=sum(row.breaches for row in rows),
                                   unknown=sum(len(row.states) - row.known for row in rows),
                                   max_excess_bp=decimal(max_bp[1].excess_bp(), upper=True),
                                   max_excess_bp_date=max_bp[0].key[2],
                                   max_excess_usd=decimal(max_usd[1].excess_usd(), upper=True),
                                   max_excess_usd_date=max_usd[0].key[2])
        output[year] = dict(dates=len(in_year), cases=sum(len(day.issues) for day in in_year), methods=methods)
    return output


def describe(example: Example, result: Scan) -> dict:
    model, marked = result.model, example.marked
    amounts = dict(quantities=list(example.quantities), cash_usd=decimal(model.usd(marked.cash)),
                   nav_usd=decimal(model.usd(marked.nav)), nav_usd_exact=str(model.usd(marked.nav)),
                   stocks_usd=[decimal(model.usd(value)) for value in marked.stocks],
                   rights_usd=[decimal(model.usd(value)) for value in marked.rights],
                   new_share_bp=[decimal(Fraction(BP * value, marked.nav)) for value in marked.stocks],
                   old_share_bp=[decimal(Fraction(BP * value, model.start)) for value in marked.stocks])
    issues = tuple(mark.issue for mark in model.marks)
    return dict(**amounts, state=state_label(marked.current_mask, issues),
                state_old_nav=state_label(marked.old_mask, issues))


def rights_effect(day: Day) -> list[dict]:
    output = []
    for result in day.methods:
        model = result.model
        for index, issue in enumerate(day.issues):
            affected = None
            raw_changes = clipped_changes = 0
            for others in make_threshold_inputs(day, index):
                bound = quantity_bound(model, index, others)
                raw_change = (bound.raw_max is not None and bound.raw_without_other_right is not None
                              and bound.raw_max > bound.raw_without_other_right)
                raw_changes += raw_change
                clipped_changes += (bound.maximum is not None and bound.without_other_right is not None
                                    and bound.maximum > bound.without_other_right)
                if raw_change and affected is None and bound.rhs is not None and bound.rhs_without_other_right is not None:
                    affected = dict(other_quantity=sum(others), with_right_raw=bound.raw_max,
                                    without_right_raw=bound.raw_without_other_right,
                                    with_right=bound.maximum, without_right=bound.without_other_right,
                                    other_right_usd=decimal(model.usd(bound.rhs - bound.rhs_without_other_right)))
            output.append(dict(method=model.method, symbol=issue.symbol, raw_max_changes=raw_changes,
                               initial_grid_max_changes=clipped_changes, first_raw_change=affected))
    return output


def summary(issues: list[Issue], days: list[Day], hashes: dict[str, str]) -> dict:
    paired = next(day for day in days if day.key[2] == PAIRED_DATE)
    paired_methods = {}
    for result in paired.methods:
        paired_methods[result.model.method] = dict(
            known=result.known, breached=result.breaches, both_breached=result.both_breached,
            old_nav_only=result.old_only, new_nav_only=result.new_only,
            max_excess_bp=decimal(result.excess_bp(), upper=True), max_excess_usd=decimal(result.excess_usd(), upper=True),
            max_share_bp=[decimal(Fraction(BP * ex.marked.stocks[i], ex.marked.nav), upper=True)
                          for i, ex in enumerate(result.max_share)],
        )
    transitions = [comparison_counts(compare(a, b)) for a, b in combinations(paired.methods, 2)]
    denominator = next(result for result in paired.methods if result.model.method == "PEERS")
    example = denominator.denominator_example
    all_results = [(day, result) for day in days for result in day.methods]
    largest_bp = max(all_results, key=lambda row: row[1].excess_bp())
    largest_usd = max(all_results, key=lambda row: row[1].excess_usd())
    peaks = {}
    for label, (day, result), example_peak, value in (
        ("bp", largest_bp, largest_bp[1].max_bp, largest_bp[1].excess_bp()),
        ("usd", largest_usd, largest_usd[1].max_usd, largest_usd[1].excess_usd()),
    ):
        peaks[label] = dict(date=day.key[2], method=result.model.method, value=decimal(value, upper=True),
                            value_exact=str(value), witness=describe(example_peak, result))
    return dict(status="OK", market_use="STOP", actual_holding="UNKNOWN", actual_payment="UNKNOWN",
                input_revision=REVISION, declared_input_manifest_sha256=MANIFEST_HASH, inputs=hashes,
                previous_nav_usd=INITIAL_CENTS // 100, issue_cap="0.10", cases=len(issues), dates=len(days),
                rates_known=sum(issue.model_rate_usd is not None for issue in issues),
                rates_by_source=dict(r86=sum(issue.rates_basis == "R86" for issue in issues),
                                     supplement_cusip=sum(issue.rates_basis == "SUPPLEMENT" and
                                                          issue.identity == "CUSIP_IN_TABLE" for issue in issues),
                                     supplement_symbol=sum(issue.rates_basis == "SUPPLEMENT" and
                                                           issue.identity == "SIGNAL_SYMBOL" for issue in issues)),
                missing_rates=[dict(date=issue.key[2], symbol=issue.symbol, reason=issue.rates_basis)
                               for issue in issues if issue.model_rate_usd is None],
                starts=starts_by_year(days), peaks=peaks,
                paired_date=dict(date=PAIRED_DATE, symbols=[row.symbol for row in paired.issues],
                                 inclusive_initial_caps=[row.initial_max for row in paired.issues],
                                 grid=len(paired.grid), comparisons=len(transitions),
                                 largest_switch_count=max(row["different_limit_answer"] for row in transitions),
                                 largest_overlap_of_breaches=max(row["both_breached"] for row in transitions),
                                 methods=paired_methods, rights_effect=rights_effect(paired),
                                 denominator_example=describe(example, denominator) if example is not None else None))


def section(days: list[Day], result: dict) -> str:
    paired = result["paired_date"]
    table_parts = []
    for method, row in paired["methods"].items():
        p, w = (value.replace(".", ",") for value in row["max_share_bp"])
        table_parts.append(f'| {method} | {p} | {w} | {row["breached"]} | {row["old_nav_only"]} |')
    table = "\n".join(table_parts)
    p_cap, w_cap = paired["inclusive_initial_caps"]
    grid_text = f'{paired["grid"]:,}'.replace(",", " ")
    ex = paired["denominator_example"]
    effect = next(row["first_raw_change"] for row in paired["rights_effect"]
                  if row["method"] == "MEAN5" and row["symbol"] == "PPL")
    nee = next(day for day in days if day.key[2] == "2019-05-31")
    rates = {row.model.method: row for row in nee.methods}
    old_vs_mean = comparison_counts(compare(rates["CANDIDATE"], rates["MEAN5"]))
    mean_vs_med = comparison_counts(compare(rates["MEAN5"], rates["MED5"]))
    peak_bp, peak_usd = result["peaks"]["bp"], result["peaks"]["usd"]
    sources = result["rates_by_source"]
    peers_2019 = result["starts"]["2019"]["methods"]["PEERS"]["breached"]
    peers_2021 = result["starts"]["2021"]["methods"]["PEERS"]["breached"]
    return f"""# Лимит доли после переоценки с дивидендным правом

На каждой из 19 дат задан отдельный условный счет с предыдущим NAV 100 000 USD. По предыдущей цене каждого спорного выпуска можно держать до 10% этой суммы целыми акциями. Остаток составляет касса, количество акций в день события постоянно. Сумма права входит в NAV, а числитель доли бумаги равен стоимости акций. Ставка задана для {result["rates_known"]} из {result["cases"]} пар «выпуск и дата». Из R86 взяты {sources["r86"]}, еще {sources["supplement_cusip"]} определены по CUSIP, а {sources["supplement_symbol"]} требуют допущения о тождестве обыкновенной акции по историческому тикеру. При положительной позиции в MRK 12.03.2021, T 08.04.2021 или O 30.04.2021 ставка неизвестна. При нулевой позиции недостающая ставка на этот счет не влияет. [Цены и статусы](quotes.csv)

## Целочисленная граница

Пусть $V_0$ - предыдущий NAV, $p_{{0,i}}$ и $p_i$ - предыдущая и выбранная цены, $d_i$ - номинал права на акцию в той же единице, $q_i$ - целое число акций. Тогда $V=V_0+\\sum_i q_i(p_i+d_i-p_{{0,i}})$. Доля $i$ не выше 10%, когда $10q_i p_i\\le V$. Отсюда

$$q_i(9p_i+p_{{0,i}}-d_i)\\le V_0+\\sum_{{j\\ne i}}q_j(p_j+d_j-p_{{0,j}})$$

При положительном коэффициенте слева берем целую часть отношения правой части к коэффициенту и ограничиваем ее исходным максимумом $\\lfloor V_0/(10p_{{0,i}})\\rfloor$. Равенство допустимо. Правая часть положительна, поскольку в примерах на остальные спорные выпуски приходится до 10% исходного NAV и их новая стоимость с правами неотрицательна. При неположительном коэффициенте действует весь исходный диапазон. Для одного выпуска правая часть равна $V_0$. В искусственном примере с предыдущей ценой 1 000 USD, новой 1 300 USD и правом 200 USD граница равна 8 акциям. При 8 акциях доля ровно 10%, при 7 ниже, при 9 выше, хотя все три количества входят в исходный диапазон от 0 до 10. [Границы и соседние количества](thresholds.csv)

## PPL и WMT, 09.12.2021

Исходная сетка содержит {grid_text} составов с количеством от 0 до {p_cap} акций PPL и от 0 до {w_cap} акций WMT. Номиналы права равны 0,415 и 0,55 USD на акцию. Каждый из семи способов цены применен сразу к обеим бумагам. Для _EX право вычитается из цены акции и один раз признается в NAV

| Метод | Максимум доли PPL, б.п. | Максимум доли WMT, б.п. | Нарушений с новым NAV | Нарушений только со старым NAV |
| --- | ---: | ---: | ---: | ---: |
{table}

При лимите 1 000 б.п. все семь методов соблюдают лимит в каждом составе, поэтому превышение равно 0 б.п. и 0 USD. Среди {paired["comparisons"]} пар методов нет ни смены ответа, ни совпавших нарушений. В PEERS прежний знаменатель дает {paired["methods"]["PEERS"]["old_nav_only"]} превышения для PPL, от нуля до 72 акций WMT при 342 акциях PPL. В составе {ex["quantities"][0]} PPL и {ex["quantities"][1]} WMT стоимость PPL составляет {ex["stocks_usd"][0].replace(".", ",")} USD. Доля равна {ex["old_share_bp"][0].replace(".", ",")} б.п. при прежнем NAV и {ex["new_share_bp"][0].replace(".", ",")} б.п. при новом NAV {ex["nav_usd"].replace(".", ",")} USD. [Достигающие примеры](witnesses.csv)

Право WMT прибавляет к правой части ограничения PPL по 0,55 USD на каждую акцию WMT. В MEAN5 при {effect["other_quantity"]} акциях WMT прибавка {effect["other_right_usd"].replace(".", ",")} USD сдвигает формальную границу PPL с {effect["without_right_raw"]} до {effect["with_right_raw"]} акций. Исходный предел {p_cap} акций PPL сохраняется. На всей парной сетке права соседней бумаги местами меняют формальную границу, а после ограничения исходными количествами число допустимых лотов в этих примерах совпадает

## Где выбор цены меняет результат

На 31.05.2019 в NEE смена CANDIDATE на MEAN5 меняет ответ для {old_vs_mean["only_second_breached"]} из {old_vs_mean["both_known"]} составов. Совпадающих нарушений у пары MEAN5 и MED5 оказалось {mean_vs_med["both_breached"]}. PEERS дает {peers_2019} нарушения на датах 2019 и {peers_2021} на датах 2021 года. Наибольшее превышение равно {peak_bp["value"].replace(".", ",")} б.п. от нового NAV на {peak_bp["date"]} при {peak_bp["method"]}. Отдельный максимум в деньгах равен {peak_usd["value"].replace(".", ",")} USD на {peak_usd["date"]} при {peak_usd["method"]}. Денежный избыток равен разности между стоимостью позиции в акциях и 10% нового NAV. По каждому составу берется наибольшее положительное превышение по выпуску. [Дневные пределы](limits.csv), [попарные совпадения и смены](method_pairs.csv)

Частоты относятся к заданной сетке целых количеств. Для этой сетки распределение вероятностей не задавалось. Два старта рассмотрены по отдельности. Реальное удержание и доступность выплаты остаются UNKNOWN
"""
