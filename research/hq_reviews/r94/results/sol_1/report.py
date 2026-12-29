"""Панель R94, полные пороговые таблицы и материал для ВКР"""

from decimal import localcontext
from fractions import Fraction

from frontier import common_span, comparison, dd_value, relation
from metrics import (INPUTS, MANIFEST_SHA256, MODELS, PAIRS, PARTS, REVISION, YEARS, Book,
                     decimal_value, issue_status, log_bp, reasons)


SPAN = ("year", "window", "start", "end")
PANEL = (*SPAN, "pair", "status", "reason", "dd_left_q", "dd_right_q", "turnover_left_q", "turnover_right_q",
         "dominance", "growth_left_q", "growth_right_q", "growth_diff_bp", "growth_sign", "left_better_by",
         "right_better_by", "equal_by", "dominance_GD", "dominance_GT", "dominance_DT",
         "submitted_left_count", "submitted_right_count", "recorded_left_count", "recorded_right_count",
         "missing_left_count", "missing_right_count")
BOOK = (*SPAN, "model", "status", "reason", "start_usd", "end_usd", "growth_q", "growth_bp",
        "drawdown_q", "peak_date", "trough_date", "peak_usd", "trough_usd", "buy_usd", "sell_usd",
        "nominal_usd", "turnover_q", "submitted_count", "recorded_count", "missing_count")
CELL = (*SPAN, "status", "reason", "d_lower_q", "d_upper_q", "d_unbounded", "t_lower_q", "t_upper_q",
        "t_unbounded", "cell_result", "eligible", "leaders", "leaders_d_only", "leaders_t_only", "different_from_both")
AXIS = (*SPAN, "status", "reason", "axis", "lower_q", "upper_q", "unbounded", "cell_result", "eligible", "leaders")
WITNESS = (*SPAN, "model", "status", "reason", "own_d_q", "own_t_q", "nondominated", "dominated_by", "can_lead",
           "witness_d_q", "witness_t_q", "eligible_at_own_corner", "leaders_at_own_corner", "higher_growth_blockers")
BRIDGE = ("year", "model", "status", "reason", "year_start_usd", "core_start_usd", "year_nominal_usd",
          "initial_nominal_usd", "core_nominal_usd", "tail_nominal_usd", "year_turnover_q", "core_turnover_q",
          "core_turnover_year_denominator_q", "nominal_effect_q", "denominator_effect_q", "core_minus_year_q")
SIGNS = {-1: "-", 0: "0", 1: "+", None: ""}


def exact(value) -> str:
    return "" if value is None else str(value)


def money(value: Fraction | None) -> str:
    if value is None:
        return ""
    with localcontext() as ctx:
        ctx.prec = 72
        return format(decimal_value(value), "f")


def codes(items) -> str:
    return "|".join(items)


def panel_rows(books_by: dict) -> list[dict]:
    result = []
    for (year, window), books in books_by.items():
        by_model = {book.model: book for book in books}
        for a, b in PAIRS:
            left, right = by_model[a], by_model[b]
            start, end, mismatch = common_span([left, right])
            issues = left.issues + right.issues
            if mismatch:
                issues += (mismatch,)
            signs = comparison(left, right) if not mismatch else dict.fromkeys(("G", "D", "T"))
            ratio = left.growth / right.growth if signs["G"] is not None else None
            result.append(dict(
                year=year, window=window, start=start, end=end, pair=f"{a}-{b}", status=issue_status(issues),
                reason=reasons(issues), dd_left_q=exact(dd_value(left)), dd_right_q=exact(dd_value(right)),
                turnover_left_q=exact(left.turnover), turnover_right_q=exact(right.turnover),
                growth_left_q=exact(left.growth), growth_right_q=exact(right.growth), growth_diff_bp=log_bp(ratio),
                growth_sign=SIGNS[signs["G"]], dominance=relation(signs),
                left_better_by=codes(key for key, sign in signs.items() if sign == 1),
                right_better_by=codes(key for key, sign in signs.items() if sign == -1),
                equal_by=codes(key for key, sign in signs.items() if sign == 0),
                dominance_GD=relation(signs, ("G", "D")), dominance_GT=relation(signs, ("G", "T")),
                dominance_DT=relation(signs, ("D", "T")),
                submitted_left_count=left.submitted, submitted_right_count=right.submitted,
                recorded_left_count=left.recorded, recorded_right_count=right.recorded,
                missing_left_count=left.missing, missing_right_count=right.missing,
            ))
    return result


def book_rows(books_by: dict):
    for (year, window), books in books_by.items():
        for book in books:
            dd = book.dd
            yield dict(year=year, window=window, start=book.start, end=book.end, model=book.model,
                       status=book.status, reason=reasons(book.issues), start_usd=money(book.start_nav),
                       end_usd=money(book.end_nav), growth_q=exact(book.growth), growth_bp=log_bp(book.growth),
                       drawdown_q=exact(dd_value(book)), peak_date=dd.peak_date if dd else "", trough_date=dd.trough_date if dd else "",
                       peak_usd=money(dd.peak_usd) if dd else "", trough_usd=money(dd.trough_usd) if dd else "",
                       buy_usd=money(book.buy), sell_usd=money(book.sell), nominal_usd=money(book.nominal),
                       turnover_q=exact(book.turnover), submitted_count=book.submitted, recorded_count=book.recorded,
                       missing_count=book.missing)


def base(year, window, item) -> dict:
    return dict(year=year, window=window, start=item.start, end=item.end,
                status=item.status, reason=reasons(item.issues))


def cell_rows(frontiers: dict):
    for (year, window), item in frontiers.items():
        fields = base(year, window, item)
        if item.status != "OK":
            yield fields
        for cell in item.cells:
            yield fields | dict(d_lower_q=exact(cell.d.lower), d_upper_q=exact(cell.d.upper), d_unbounded=int(cell.d.upper is None),
                                t_lower_q=exact(cell.t.lower), t_upper_q=exact(cell.t.upper), t_unbounded=int(cell.t.upper is None),
                                cell_result="FEASIBLE" if cell.joint.eligible else "EMPTY",
                                eligible=codes(cell.joint.eligible), leaders=codes(cell.joint.leaders),
                                leaders_d_only=codes(cell.d_only.leaders), leaders_t_only=codes(cell.t_only.leaders),
                                different_from_both=int(cell.differs_from_both))


def axis_rows(frontiers: dict):
    for (year, window), item in frontiers.items():
        fields = base(year, window, item)
        for axis, entries in (("D", item.d_axis), ("T", item.t_axis)):
            if item.status != "OK":
                yield fields | dict(axis=axis)
            for band, choice in entries:
                yield fields | dict(axis=axis, lower_q=exact(band.lower), upper_q=exact(band.upper),
                                    unbounded=int(band.upper is None), cell_result="FEASIBLE" if choice.eligible else "EMPTY",
                                    eligible=codes(choice.eligible), leaders=codes(choice.leaders))


def witness_rows(frontiers: dict):
    for (year, window), item in frontiers.items():
        fields = base(year, window, item)
        if item.status != "OK":
            for model in MODELS:
                yield fields | dict(model=model)
        for witness in item.witnesses:
            yield fields | dict(model=witness.model, own_d_q=exact(witness.own_d), own_t_q=exact(witness.own_t),
                                nondominated=int(not witness.dominators), dominated_by=codes(witness.dominators),
                                can_lead=int(witness.can_lead), witness_d_q=exact(witness.own_d) if witness.can_lead else "",
                                witness_t_q=exact(witness.own_t) if witness.can_lead else "",
                                eligible_at_own_corner=codes(witness.corner.eligible), leaders_at_own_corner=codes(witness.corner.leaders),
                                higher_growth_blockers=codes(witness.blockers))


def bridge_row(year: str, model: str, by_window: dict[str, Book]) -> dict:
    whole, core, first, last = (by_window[name] for name in ("YEAR", "CORE", "0", "12"))
    pieces = [by_window[name] for name in PARTS]
    fields = dict(year=year, model=model, year_start_usd=money(whole.start_nav), core_start_usd=money(core.start_nav),
                  year_nominal_usd=money(whole.nominal), initial_nominal_usd=money(first.nominal), core_nominal_usd=money(core.nominal),
                  tail_nominal_usd=money(last.nominal), year_turnover_q=exact(whole.turnover), core_turnover_q=exact(core.turnover))
    if any(book.nominal is None or not all(book.span) for book in by_window.values()) or whole.turnover is None or core.turnover is None:
        statuses = {book.status for book in by_window.values()}
        state = "STOP" if "STOP" in statuses else "UNKNOWN"
        return fields | dict(status=state, reason="нет полной денежной связи YEAR, CORE и частей")
    correct_spans = (whole.start == first.start and whole.end == last.end and core.start == first.end == pieces[1].start
                     and core.end == last.start == pieces[-2].end
                     and all(a.end == b.start for a, b in zip(pieces, pieces[1:])))
    correct_sums = all(getattr(whole, field) == sum(getattr(book, field) for book in pieces)
                       and getattr(core, field) == sum(getattr(book, field) for book in pieces[1:-1])
                       for field in ("buy", "sell"))
    if not correct_spans or not correct_sums:
        return fields | dict(status="STOP", reason="части расходятся по границам или записанным номиналам")
    old_denominator = core.nominal / whole.start_nav
    nominal_effect = old_denominator - whole.turnover
    denominator_effect = core.turnover - old_denominator
    return fields | dict(status="OK", reason="", core_turnover_year_denominator_q=exact(old_denominator),
                         nominal_effect_q=exact(nominal_effect), denominator_effect_q=exact(denominator_effect),
                         core_minus_year_q=exact(core.turnover - whole.turnover))


def bridge_rows(books_by: dict) -> list[dict]:
    return [bridge_row(year, model, {window: books_by[year, window][i] for window in ("YEAR", "CORE", *PARTS)})
            for year in YEARS for i, model in enumerate(MODELS)]


def tables(books_by, frontiers, panel, bridge):
    return (("panel", PANEL, panel), ("books", BOOK, book_rows(books_by)), ("budget_map", CELL, cell_rows(frontiers)),
            ("axes", AXIS, axis_rows(frontiers)), ("frontier", WITNESS, witness_rows(frontiers)),
            ("turnover_bridge", BRIDGE, bridge))


def changes(entries: tuple) -> list[dict]:
    result = []
    previous = None
    for band, choice in entries:
        if choice.leaders != previous:
            result.append(dict(from_q=exact(band.lower), leaders=choice.leaders))
            previous = choice.leaders
    return result


def window_summary(year, window, item) -> dict:
    data = base(year, window, item)
    if item.status == "OK":
        data |= dict(unrestricted_leaders=item.baseline.leaders, nondominated=item.nondominated,
                     possible_leaders=[w.model for w in item.witnesses if w.can_lead],
                     joint_only_leaders=item.joint_only_leaders, cells=len(item.cells),
                     empty_cells=sum(not cell.joint.eligible for cell in item.cells),
                     joint_differs_from_both_nonempty=sum(cell.differs_from_both and bool(cell.joint.eligible) for cell in item.cells),
                     joint_differs_from_both_empty=sum(cell.differs_from_both and not cell.joint.eligible for cell in item.cells),
                     drawdown_leader_steps=changes(item.d_axis), turnover_leader_steps=changes(item.t_axis))
    return data


def summary(books_by, frontiers, panel, bridge, inputs) -> dict:
    windows = [window_summary(year, window, item) for (year, window), item in frontiers.items()]
    statuses = {row["status"] for row in [*windows, *panel, *bridge]}
    state = "STOP" if "STOP" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "OK"
    annual_books = [book for year in YEARS for book in books_by[year, "YEAR"]]
    counts = {}
    for field in ("submitted", "recorded", "missing"):
        tally = [getattr(book, field) for book in annual_books]
        counts[field] = sum(tally) if None not in tally else None
    two_axis_differences = [row for row in panel if row["status"] == "OK" and row["pair"] == "B-M"
                            and row["dominance"] != row["dominance_GD"]]
    return dict(status=state, input_revision=REVISION, declared_input_manifest_sha256=MANIFEST_SHA256, inputs=inputs,
                approved_input_files=list(INPUTS), scope="US_ARCHIVED_CONDITIONAL_DEVELOPMENT",
                new_market_run="STOP", missing_execution_mechanics="UNKNOWN", panel_rows=len(panel),
                panel_ok=sum(row["status"] == "OK" for row in panel), exact_windows=sum(row["status"] == "OK" for row in windows),
                map_cells=sum(row.get("cells", 0) for row in windows), year_only_submission_counts=counts,
                windows=windows, year_turnover_bridge=bridge, growth_drawdown_vs_all_BM=len(two_axis_differences),
                first_growth_drawdown_example=two_axis_differences[0] if two_axis_differences else None)


def pct(value, *, plus=False) -> str:
    with localcontext() as ctx:
        ctx.prec = 72
        pattern = "+.6f" if plus else ".6f"
        return format(100 * decimal_value(Fraction(value)), pattern).replace(".", ",")


def leader_steps(entries: tuple) -> str:
    return ", ".join(f'{"/".join(row["leaders"])} от {pct(row["from_q"])}%' for row in changes(entries) if row["leaders"])


def by_model(books_by: dict, year: str, window="YEAR") -> dict[str, Book]:
    return {book.model: book for book in books_by[year, window]}


def chapter(books_by: dict, frontiers: dict, bridge: list[dict], result: dict) -> str:
    heading = "# Когда ограничения меняют лидера по росту\n"
    if any(frontiers[y, w].status != "OK" for w in ("YEAR", "CORE") for y in YEARS) or any(row["status"] != "OK" for row in bridge):
        return heading + ("\nГодовое сравнение или связь YEAR и CORE имеют пробелы. Подтвержденные пары, области "
                          "и причины STOP или UNKNOWN сохранены в [панели](panel.csv) и [сводке](summary.json)\n")
    year_rows = []
    for year in YEARS:
        pieces = by_model(books_by, year)
        item = frontiers[year, "YEAR"]
        bm = pct(pieces["B"].growth - pieces["M"].growth, plus=True)
        year_rows.append(f'| {year} | {"/".join(item.baseline.leaders)} | {bm} | {", ".join(item.nondominated)} | '
                         f'{leader_steps(item.d_axis)} | {leader_steps(item.t_axis)} |')
    year_table = "\n".join(year_rows)
    witness_rows_year = []
    for year in YEARS:
        entries = [f'{pct(w.own_d)} / {pct(w.own_t)}' if w.can_lead else f'нет, выше {", ".join(w.blockers)}'
                   for w in frontiers[year, "YEAR"].witnesses]
        witness_rows_year.append(f'| {year} | {" | ".join(entries)} |')
    witness_table = "\n".join(witness_rows_year)
    bridge_body = []
    for row in bridge:
        bridge_body.append(f'| {row["year"]} | {row["model"]} | {pct(row["year_turnover_q"])} | {pct(row["core_turnover_q"])} | '
                           f'{pct(row["nominal_effect_q"], plus=True)} | {pct(row["denominator_effect_q"], plus=True)} |')
    bridge_table = "\n".join(bridge_body)

    books19 = by_model(books_by, "2019")
    books20 = by_model(books_by, "2020")
    b, h, m = (books20[code] for code in ("B", "H", "M"))
    core_m = by_model(books_by, "2020", "CORE")["M"]
    m_cell = next(cell for cell in frontiers["2020", "YEAR"].cells if cell.d.lower == dd_value(m)
                  and cell.t.lower == m.turnover)
    missing = result["year_only_submission_counts"]
    part = next((item for item in result["windows"] if item.get("joint_only_leaders") and item["window"] not in ("YEAR", "CORE")), None)
    part_text = (f'В части {part["window"]} старта {part["year"]} ({part["start"]} - {part["end"]}) '
                 f'только совместные ограничения позволяют вывести в лидеры {"/".join(part["joint_only_leaders"])}. '
                 'Части описывают вложенные отрезки одного старта') if part else "Части описывают вложенные отрезки одного старта"

    return heading + rf"""
Проверяем, сохраняется ли преимущество B перед M после издержек при ограничениях на просадку и записанный номинал операций. Сначала сравниваем отдельные полные старты 2019, 2020 и 2021 годов с капиталом 100 000 USD на книгу. Затем рассматриваем CORE и части внутри каждого года

## Как определяются рост, просадка и торговая нагрузка

Для окна $[a,b]$ рост $G=NAV(b)/NAV(a)$ включает уже учтенную комиссию. Просадка $D=\max_{{a\le s\le b}}(1-NAV(s)/\max_{{a\le u\le s}}NAV(u))$ использует только пики внутри этого же окна, включая старт. Торговая нагрузка $T=(\mathrm{{покупки}}+\mathrm{{продажи}})/NAV(a)$ использует записанные модельные исполнения за $(a,b]$ и номиналы обеих сторон. Точный порог входит в область допустимости. В панели разность роста в б.п. равна $10\,000\ln(G_L/G_R)$ и рассчитана с 72 значащими цифрами до вывода 12 знаков. Знаки и границы определены точными дробями

Доминирующая книга имеет не меньший рост, не большую просадку и не больший номинал относительно старта, со строгим преимуществом хотя бы по одному критерию. Для фиксированных лимитов $D\le d$ и $T\le t$ лидер максимизирует $G$ среди допустимых. Состав допустимых постоянен в ячейках с включенной нижней и исключенной верхней границей. Последняя ячейка на каждой оси продолжается до бесконечности. Карта включает пустые ячейки и все ничьи. Книга может стать лидером при своих минимальных лимитах ровно тогда, когда при этих лимитах отсутствует книга со строго большим ростом. Любая такая книга остается допустимой при ослаблении обоих лимитов

## Полные годы

В двух правых колонках области показаны при свободном втором лимите. До первого указанного порога допустимый набор пуст. На каждом следующем пороге начинает действовать новый лидер. Пороговые проценты ниже округлены для чтения

| YEAR | Лидер без лимитов | B минус M, п.п. роста | Недоминируемые | Верхний предел D | Верхний предел T |
| --- | --- | ---: | --- | --- | --- |
{year_table}

В 2019 году снижение лимита просадки меняет H на M, затем на B. Один лимит оборота оставляет H до потери допустимости. Если взять точные пороги B по просадке и H по обороту, около {pct(dd_value(books19["B"]))}% и {pct(books19["H"].turnover)}%, их пересечение пусто. В 2021 году H имеет наибольший рост, наименьшую просадку и наименьший относительный номинал. Поэтому при любых лимитах либо лидирует H, либо допустимых книг нет

В 2020 году B превзошла M по росту на {pct(b.growth-m.growth)} п.п. и просела меньше, {pct(dd_value(b))}% против {pct(dd_value(m))}%. Минимум обеих книг пришелся на {m.dd.trough_date}. У B записано {pct(b.turnover)}% стартового NAV операций, у M {pct(m.turnover)}%. Поэтому по росту и просадке B доминирует, а по трем критериям обе книги остаются недоминируемыми

При точных нижних границах области M, около {pct(m_cell.d.lower)}% просадки и {pct(m_cell.t.lower)}% оборота, лимит просадки по отдельности оставляет лидером {"/".join(m_cell.d_only.leaders)}, лимит оборота по отдельности дает {"/".join(m_cell.t_only.leaders)}, совместно допустима {"/".join(m_cell.joint.eligible)}. Область M продолжается до {pct(dd_value(h))}% просадки и {pct(b.turnover)}% оборота без включения этих верхних границ. Ни на одной отдельной оси M лидером в этом году не бывает. Если каждый лимит по отдельности сохраняет исходного лидера, он допустим и при пересечении лимитов. {part_text}

В годовом сравнении B опережает M только в 2020 году. H выше M по итоговому росту во всех трех YEAR. Пара B-H сопоставляет исторический прогноз и бустинг внутри правила Келли, H-M показывает разницу с Марковицем при историческом прогнозе. Это отдельные описательные сопоставления сохраненных счетов

Минимальные пары лидера для полного года приведены в порядке D и T, оба порога в процентах. Для недостижимых книг указаны книги с большим ростом, которые уже допустимы при минимальной паре этой книги

| YEAR | B, D / T | H, D / T | M, D / T |
| --- | ---: | ---: | ---: |
{witness_table}

## Что меняется при переходе к CORE

CORE начинается после первого закрытия с операциями и заканчивается на последнем таком закрытии. Из числителя уходят окно 0 и хвост 12. При фиксированном годовом знаменателе эффект номинала равен $(N_{{CORE}}-N_{{YEAR}})/NAV_{{YEAR}}(a)$. Отдельный эффект базы равен $N_{{CORE}}(1/NAV_{{CORE}}(a)-1/NAV_{{YEAR}}(a))$. Здесь $N$ - записанный номинал обеих сторон

| Старт | Книга | T YEAR, % | T CORE, % | Эффект номинала, п.п. | Эффект базы, п.п. |
| --- | --- | ---: | ---: | ---: | ---: |
{bridge_table}

В CORE 2020 M снова лидирует при совместных лимитах на ее порогах {pct(dd_value(core_m))}% просадки и {pct(core_m.turnover)}% оборота. На трех стартах порядок книг по обороту и максимум просадки каждой книги сохраняются. Изменение порога оборота по большей части дает исключение первого пакета, а собственная начальная оценка CORE отдельно сдвигает знаменатель. YEAR, CORE и части относятся к одним и тем же траекториям внутри старта

Из {missing["submitted"]} годовых подач у {missing["missing"]} нет записи исполнения. Анализ использует только записанный номинал условной версии США на данных разработки. Фактическое исполнение, полное покрытие затрат и результат нового годового рыночного опыта остаются неизвестными

[Панель](panel.csv), [карта лимитов](budget_map.csv), [минимальные пороги и доказательства недостижимости](frontier.csv), [сверка оборота](turnover_bridge.csv)
"""
