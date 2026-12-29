"""Панель R95, точные пороги, достигающие настройки и раздел ВКР"""

from decimal import Decimal, localcontext
from fractions import Fraction

from analysis import ASSUMPTIONS, Pair, influence, subtract
from archive import INPUTS, MANIFEST_SHA256, REVISION, YEARS, Book, complete_sum, reasons, status
from bounds import DRAWDOWN_LIMIT, RADII, TURNOVER_LIMIT, Threshold


PAIR_KEY = ("year", "pair", "status", "reason")
PANEL = (*PAIR_KEY, "turnover_start_diff_q", "turnover_proxy_diff_q", "dd_diff_q", "strict_turnover_status",
         "proxy_within_25", "dd_within_5", "strict_turnover_reason", "turnover_shift_diff_q", "buy_shift_diff_q",
         "sell_shift_diff_q", "growth_left_q", "growth_right_q", "growth_diff_bp", "nominal_left_usd",
         "nominal_right_usd", "missing_left_count", "missing_right_count")
BOOK = ("year", "model", "status", "reason", "growth_q", "dd_q", "dd_peak_date", "dd_trough_date", "dd_peak_usd",
        "dd_trough_usd", "buy_usd", "sell_usd", "gross_usd", "turnover_start_q", "turnover_proxy_q",
        "total_shift_q", "buy_shift_q", "sell_shift_q", "fixed_turnover_q", "uncertain_proxy_turnover_q",
        "strict_turnover_status", "submitted_count", "recorded_count", "missing_count")
PART = ("year", "model", "month", "execution", "status", "reason", "strict_base_status", "buy_usd", "sell_usd",
        "gross_usd", "fees_usd", "nav_after_usd", "pre_proxy_usd", "turnover_start_q", "turnover_proxy_q",
        "buy_turnover_start_q", "buy_turnover_proxy_q", "sell_turnover_start_q", "sell_turnover_proxy_q",
        "total_shift_q", "buy_shift_q", "sell_shift_q", "submitted_count", "recorded_count", "missing_count")
ROOT = ("kind", "reason", "exact_q", "lower_q", "upper_q", "gap_q", "slope_q", "quadratic_q", "discriminant_q")
THRESHOLD = (*PAIR_KEY, "dependence", "turnover_limit_q", "dd_limit_q", "dd_within_5", "fixed_diff_q",
             "uncertain_left_q", "uncertain_right_q", "effective_left_q", "effective_right_q", "at_zero_q",
             "lower_limit_at_one", "lower_limit_finite_q", "upper_limit_at_one", "upper_limit_finite_q",
             *(f"{name}_{item}" for name in ("possible", "guarantee") for item in ROOT))
ATTAIN = (*PAIR_KEY, "dependence", "radius_q", "turnover_lower_q", "turnover_upper_q", "fixed_error_q",
          "lower_left_unknown_error_q", "lower_right_unknown_error_q", "upper_left_unknown_error_q",
          "upper_right_unknown_error_q", "turnover_possible", "turnover_guaranteed", "dd_within_5",
          "both_possible", "both_guaranteed")
INFLUENCE = ("year", "pair", "side", "model", "month", "execution", "gross_usd", "pre_proxy_usd", "strict_base",
             "uncertain_weight_q", "at_radius_q", "lower_drop_q", "upper_gain_q", "denominator_change_for_low_usd",
             "largest_in_book", "largest_at_possible_radius", "drop_at_possible_low_q", "drop_at_possible_high_q")


def flag(item):
    return None if item is None else int(item)


def as_decimal(ratio: Fraction) -> Decimal:
    return Decimal(ratio.numerator) / Decimal(ratio.denominator)


def annual_diff_bp(left, right) -> str:
    if left is None or right is None:
        return ""
    with localcontext() as ctx:
        ctx.prec = 72
        return format(10_000 * as_decimal(left / right).ln(), ".12f")


def serial(row: dict) -> dict:
    return {key: str(value) if isinstance(value, Fraction) else value for key, value in row.items()}


def pair_key(pair: Pair) -> dict:
    return dict(year=pair.year, pair=pair.name, status=pair.status, reason=pair.reason)


def panel_rows(pairs: list[Pair]):
    for pair in pairs:
        left, right = pair.left, pair.right
        book_status = pair.strict_status
        strict_reason = {"OK": "", "UNKNOWN": "нет доказанных баз всех партий с ненулевым номиналом",
                         "STOP": "противоречие в данных для денежной базы"}[book_status]
        shifts = {side: subtract(subtract(left.proxy_turn(side), left.start_turn(side)),
                                 subtract(right.proxy_turn(side), right.start_turn(side))) for side in ("buy", "sell")}
        proxy_ok = None if pair.proxy_diff is None else pair.proxy_diff <= TURNOVER_LIMIT
        yield pair_key(pair) | dict(turnover_start_diff_q=pair.start_diff, turnover_proxy_diff_q=pair.proxy_diff,
                                    dd_diff_q=pair.dd_diff, strict_turnover_status=book_status, proxy_within_25=flag(proxy_ok),
                                    dd_within_5=flag(pair.dd_pass), strict_turnover_reason=strict_reason,
                                    turnover_shift_diff_q=subtract(pair.proxy_diff, pair.start_diff),
                                    buy_shift_diff_q=shifts["buy"], sell_shift_diff_q=shifts["sell"], growth_left_q=left.growth,
                                    growth_right_q=right.growth, growth_diff_bp=annual_diff_bp(left.growth, right.growth),
                                    nominal_left_usd=complete_sum(batch.gross for batch in left.batches),
                                    nominal_right_usd=complete_sum(batch.gross for batch in right.batches),
                                    missing_left_count=left.counts[2], missing_right_count=right.counts[2])


def book_rows(books: dict[tuple[str, str], Book]):
    for (year, model), book in books.items():
        dd, split = book.dd, book.split()
        submitted, recorded, missing = book.counts
        yield dict(year=year, model=model, status=status(book.issues), reason=reasons(book.issues), growth_q=book.growth,
                   dd_q=dd.value if dd else None, dd_peak_date=dd.peak_date if dd else "", dd_trough_date=dd.trough_date if dd else "",
                   dd_peak_usd=dd.peak_nav if dd else None, dd_trough_usd=dd.trough_nav if dd else None,
                   **{f"{side}_usd": complete_sum(getattr(b, side) for b in book.batches) for side in ("buy", "sell", "gross")},
                   turnover_start_q=book.start_turn(), turnover_proxy_q=book.proxy_turn(),
                   total_shift_q=subtract(book.proxy_turn(), book.start_turn()),
                   buy_shift_q=subtract(book.proxy_turn("buy"), book.start_turn("buy")),
                   sell_shift_q=subtract(book.proxy_turn("sell"), book.start_turn("sell")),
                   fixed_turnover_q=split[0] if split is not None else None,
                   uncertain_proxy_turnover_q=split[1] if split is not None else None, strict_turnover_status=book.strict_status,
                   submitted_count=submitted, recorded_count=recorded, missing_count=missing)


def part_rows(books: dict[tuple[str, str], Book]):
    for book in books.values():
        for batch in book.batches:
            submitted, recorded, missing = batch.count
            yield dict(year=batch.year, model=batch.model, month=batch.month, execution=batch.execution,
                       status=status(batch.issues), reason=reasons(batch.issues),
                       strict_base_status="OK" if batch.fixed else "UNKNOWN" if batch.fixed is False else "",
                       buy_usd=batch.buy, sell_usd=batch.sell, gross_usd=batch.gross, fees_usd=batch.fees,
                       nav_after_usd=batch.after, pre_proxy_usd=batch.proxy, turnover_start_q=batch.start_turn(),
                       turnover_proxy_q=batch.proxy_turn(), buy_turnover_start_q=batch.start_turn("buy"),
                       buy_turnover_proxy_q=batch.proxy_turn("buy"), sell_turnover_start_q=batch.start_turn("sell"),
                       sell_turnover_proxy_q=batch.proxy_turn("sell"), total_shift_q=subtract(batch.proxy_turn(), batch.start_turn()),
                       buy_shift_q=subtract(batch.proxy_turn("buy"), batch.start_turn("buy")),
                       sell_shift_q=subtract(batch.proxy_turn("sell"), batch.start_turn("sell")),
                       submitted_count=submitted, recorded_count=recorded, missing_count=missing)


def root_fields(test: Threshold, prefix: str) -> dict:
    fields = dict(kind=test.kind, reason=test.reason)
    if test.root is not None:
        root = test.root
        fields |= dict(exact_q=root.exact, lower_q=root.low, upper_q=root.high, gap_q=root.gap, slope_q=root.slope,
                       quadratic_q=root.quadratic, discriminant_q=root.discriminant)
    return {f"{prefix}_{name}": value for name, value in fields.items()}


def threshold_rows(pairs: list[Pair]):
    for pair in pairs:
        for name, common in ASSUMPTIONS:
            base = pair_key(pair) | dict(dependence=name, turnover_limit_q=TURNOVER_LIMIT, dd_limit_q=DRAWDOWN_LIMIT,
                                         dd_within_5=flag(pair.dd_pass))
            if pair.model is None:
                yield base
                continue
            model = pair.model
            left, right = model.effective(common)
            low, high = model.limits_at_one(common=common)
            yield base | dict(fixed_diff_q=model.fixed, uncertain_left_q=model.left, uncertain_right_q=model.right,
                              effective_left_q=left, effective_right_q=right, at_zero_q=model.proxy,
                              lower_limit_at_one="NEG_INF" if low is None else "FINITE", lower_limit_finite_q=low,
                              upper_limit_at_one="POS_INF" if high is None else "FINITE", upper_limit_finite_q=high
                              ) | root_fields(model.possible(common=common), "possible") | root_fields(model.guarantee(common=common), "guarantee")


def both_tests(a: bool | None, b: bool | None) -> bool | None:
    if False in (a, b):
        return False
    return None if None in (a, b) else True


def attaining_rows(pairs: list[Pair]):
    for pair in pairs:
        for name, common in ASSUMPTIONS:
            for radius in RADII:
                base = pair_key(pair) | dict(dependence=name, radius_q=radius, dd_within_5=flag(pair.dd_pass))
                if pair.model is None:
                    yield base | dict(both_possible=flag(both_tests(None, pair.dd_pass)), both_guaranteed=flag(both_tests(None, pair.dd_pass)))
                    continue
                band = pair.model.band(radius, common=common)
                possible, guaranteed = band.low <= TURNOVER_LIMIT, band.high <= TURNOVER_LIMIT
                yield base | dict(turnover_lower_q=band.low, turnover_upper_q=band.high, fixed_error_q=0,
                                  lower_left_unknown_error_q=band.low_errors[0], lower_right_unknown_error_q=band.low_errors[1],
                                  upper_left_unknown_error_q=band.high_errors[0], upper_right_unknown_error_q=band.high_errors[1],
                                  turnover_possible=int(possible), turnover_guaranteed=int(guaranteed),
                                  both_possible=flag(both_tests(possible, pair.dd_pass)),
                                  both_guaranteed=flag(both_tests(guaranteed, pair.dd_pass)))


def influences(pairs: list[Pair]):
    for pair in pairs:
        if pair.name == "B-M":
            yield from influence(pair)


def tables(books, pairs):
    return (("panel", PANEL, panel_rows(pairs)), ("books", BOOK, book_rows(books)), ("packets", PART, part_rows(books)),
            ("thresholds", THRESHOLD, threshold_rows(pairs)), ("attainment", ATTAIN, attaining_rows(pairs)),
            ("influence_bm", INFLUENCE, influences(pairs)))


def summary(books, pairs, inputs) -> dict:
    panel = [serial(row) for row in panel_rows(pairs)]
    thresholds = [serial(row) for row in threshold_rows(pairs)]
    totals = [complete_sum(book.counts[i] for book in books.values()) for i in range(3)]
    result = status(tuple(issue for pair in pairs for issue in pair.issues))
    return dict(status=result, s01="UNKNOWN", scope="US_ARCHIVED_CONDITIONAL_DEVELOPMENT", market_run="STOP",
                input_revision=REVISION, declared_input_manifest_sha256=MANIFEST_SHA256, inputs=inputs,
                panel_rows=len(panel), panel_ok=sum(row["status"] == "OK" for row in panel),
                expected_batches=sum(len(book.batches) for book in books.values()),
                modeled_batches=sum(batch.gross is not None for book in books.values() for batch in book.batches),
                proven_denominators=sum(batch.fixed is True for book in books.values() for batch in book.batches),
                submitted_count=totals[0], recorded_count=totals[1], missing_count=totals[2],
                panel=panel, thresholds=thresholds)


def decimal_text(value: Fraction, places: int, *, signed=False) -> str:
    with localcontext() as ctx:
        ctx.prec = 72
        pattern = ("+" if signed else "") + f",.{places}f"
        whole, frac = format(as_decimal(value), pattern).split(".")
        return whole.replace(",", " ") + "," + frac


def pct(value: Fraction, places=6, *, signed=False) -> str:
    return decimal_text(100 * value, places, signed=signed)


def cut_text(cut: Threshold, *, end=False) -> str:
    if cut.kind == "OPEN_AT_ONE":
        return "до 100% без включения"
    if cut.root is None:
        return "нет"
    value = cut.root.exact if cut.root.exact is not None else (cut.root.low + cut.root.high) / 2
    percent = pct(value, 9) if value else "0"
    pre = "до " if end else "от "
    return f"{pre}{percent}%"


def chapter(books, pairs, result) -> str:
    title = "# При какой ошибке капитала меняется вывод об обороте\n"
    if result["status"] != "OK" or any(pair.model is None or pair.dd_diff is None for pair in pairs):
        return title + ("\nГодовое сравнение имеет пробелы. Доступные разности и причины STOP или UNKNOWN "
                        "сохранены в [панели](panel.csv) и [сводке](summary.json)\n")
    bm = {pair.year: pair for pair in pairs if pair.name == "B-M"}
    p20 = bm["2020"]
    display = []
    for pair in pairs:
        model = pair.model
        display.append(
            f"| {pair.year} | {pair.name} | {pct(pair.start_diff, signed=True)} | {pct(pair.proxy_diff, signed=True)} | "
            f"{pct(pair.dd_diff, signed=True)} | {cut_text(model.possible())} | {cut_text(model.guarantee(), end=True)} | "
            f"{cut_text(model.possible(common=True))} | {cut_text(model.guarantee(common=True), end=True)} |"
        )
    table = "\n".join(display)
    year_split = {name: subtract(subtract(p20.left.proxy_turn(name), p20.left.start_turn(name)),
                                 subtract(p20.right.proxy_turn(name), p20.right.start_turn(name))) for name in ("buy", "sell")}
    example = [row for row in influence(p20) if row["largest_in_book"]]
    example_table = "\n".join(
        f'| {row["model"]} | {row["execution"]} | {decimal_text(row["gross_usd"], 2)} | '
        f'{decimal_text(row["pre_proxy_usd"], 2)} | {decimal_text(row["denominator_change_for_low_usd"], 2, signed=True)} | '
        f'{pct(row["lower_drop_q"])} |' for row in example
    )
    largest = next(row for row in example if row["largest_at_possible_radius"])
    root_drop = (largest["drop_at_possible_low_q"] + largest["drop_at_possible_high_q"]) / 2
    radius = p20.model.possible().root
    at_cut_change = largest["pre_proxy_usd"] * (radius.low + radius.high) / 2
    common_floor, _ = p20.model.limits_at_one(common=True)
    minimums = ", ".join(f"{year} - {cut_text(bm[year].model.possible())}" for year in YEARS)
    peak_example = books["2020", "M"].dd
    return title + rf"""
Проверяем, может ли неточность капитала до каждой партии изменить вывод о превышении B над M по обороту. Сравнение идет отдельно по трем полным календарным годам с 12 месяцами в каждом. Номиналы берутся из записанных модельных исполнений обеих сторон. Зафиксированные покупки и продажи сохраняются при всех проверках

## Два знаменателя и два ограничения

Постоянная база дает $T_0=\sum_i Q_i/100000$, где $Q_i$ - номинал покупок и продаж партии в USD. По отдельным партиям используем $T_P=\sum_i Q_i/P_i$. В январе база 100 000 USD подтверждена. В остальных месяцах $P_i$ равна NAV после первого закрытия с операциями плюс записанная комиссия партии. Капитал до этих операций остается UNKNOWN. Доля партии при замене базы меняется на $Q_i(1/P_i-1/100000)$. Поэтому сдвиг разлагается на покупки и продажи без переноса денег между месяцами

Разности берутся слева минус справа. Порог сравнения равен +25 п.п. оборота, порог просадки равен +5 п.п. Максимальная просадка каждой книги восстановлена по дневным значениям от пика полного года с начальным закрытием. При равенстве порог выполнен. В 2020 у M максимум просадки приходится на {peak_example.trough_date}, пик был {peak_example.peak_date}

## Границы при ошибке базы

Пусть $F$ - разность подтвержденных долей, $L$ и $R$ - суммы $Q_i/P_i$ непроверенных партий левой и правой книг. Для относительных ошибок в $[-e,e]$ при $0\le e<1$ минимальная разность равна $F+L/(1+e)-R/(1-e)$. Она достигается повышением всех неизвестных баз левой книги и снижением всех неизвестных баз правой. Для максимума знаки меняются, результат $F+L/(1-e)-R/(1+e)$. Нижняя граница убывает, верхняя возрастает. Производные по модулю равны суммам $L/(1\pm e)^2$ и $R/(1\mp e)^2$. При нулевом неподтвержденном обороте обе границы постоянны

При общей относительной ошибке $\delta$ разность равна $F+(L-R)/(1+\delta)$. Знак $L-R$ задает, какой общий конец дает минимум. При равных неизвестных вкладах общая ошибка сокращается полностью. Поэтому независимые ошибки позволяют сильнее сблизить оборот книг

Пусть $K=1/4$. Уравнение достижения порога после умножения на $1-e^2$ равно $(F-K)(1-e^2)+(L-R)\mp(L+R)e=0$. После выбора знака и переноса оно имеет вид $Ae^2-Se+g=0$, где $S=L+R$, а $g$ - положительное расстояние до порога при $e=0$. Первый положительный корень равен $2g/(S+\sqrt{{S^2-4Ag}})$. В анализе общей ошибки используются положительная и отрицательная части $L-R$. При строго убывающей нижней границе касание порога только в пределе $e\to1$ оставляет достижимость пустой. При касании верхней границей только в этом пределе гарантия действует во всей открытой области. Корни и знаки проверены до округления. Для иррациональных корней приведены внешние рациональные границы шириной меньше $10^{{-10}}$

## Три года

Оборот и просадка даны как разности в процентных пунктах. «От» означает минимальный радиус возможного выполнения порога. «До» означает гарантию для всех ошибок, включая числовой конец. Радиусы округлены для чтения

| Год | Пара | Оборот к 100 000 | Оборот по партиям | Просадка | Независимо, возможно | Независимо, гарантировано | Общая ошибка, возможно | Общая ошибка, гарантировано |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{table}

По B-M оборот превышает ориентир при обоих способах расчета во всех трех стартах. Возможность уложиться в +25 п.п. при независимых ошибках появляется при радиусах {minimums}. При общем сдвиге баз B-M остается выше порога даже в открытом пределе. Например, нижний предел 2020 составляет {pct(common_floor)} п.п. при $e$ к 1. B-H дает тот же качественный результат. H-M удовлетворяет порогу по точечному приближению и при любой общей ошибке, а при независимых ошибках теряет гарантию после порога своего года. Все девять разностей просадок укладываются в +5 п.п. при архивной оценке, поэтому для этих пар условное выполнение обоих ограничений определяется оборотом

## Пример B-M за 2020 год

Переход от постоянной базы к расчету по партиям снижает превышение оборота с {pct(p20.start_diff)} до {pct(p20.proxy_diff)} п.п. Сдвиг покупок дает {pct(year_split["buy"], signed=True)} п.п., продаж {pct(year_split["sell"], signed=True)} п.п. Таблица показывает крупнейшую непроверенную партию каждой книги по весу $Q_i/P_i$. Для примера при 5% указано изменение ее базы в достигающей минимум настройке и вклад в снижение нижней границы относительно нулевой ошибки

| Книга | Закрытие партии | Номинал, USD | База P, USD | Сдвиг базы при 5%, USD | Снижение границы, п.п. |
| --- | --- | ---: | ---: | ---: | ---: |
{example_table}

На минимальном радиусе, при котором B-M может уложиться в порог, наибольший вклад дает партия {largest["model"]} от {largest["execution"]}, около {pct(root_drop)} п.п. В достигающей минимум настройке ее база снижается примерно на {decimal_text(at_cut_change, 2)} USD при прежнем записанном номинале

Из {result["submitted_count"]} подач {result["missing_count"]} не имеют записи исполнения. Этот пробел остается отдельным от ошибки знаменателя. Проверки описывают архивную условную версию на данных разработки при записанных номиналах. Фактический оборот и строгий итог S01 остаются UNKNOWN

[Панель](panel.csv), [разложение по партиям](packets.csv), [точные пороги](thresholds.csv), [достигающие настройки](attainment.csv), [вклад партий B-M](influence_bm.csv)
"""
