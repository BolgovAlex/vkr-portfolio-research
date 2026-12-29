"""Воспроизводимая статическая проверка прав Сол 3 в R90."""

from collections import Counter
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from compatibility import solve
from rights import (BOOKS, KNOWN, PERIOD, PHASES, STOP, UNKNOWN, Refusal, apply_quantity, assemble,
                    book_rights, price_move, require)


BASE = "7a2a2e0c25919eb5c8f829b69de497cb01bde48e"
R90 = Path("research/hq_reviews/r90")
R80 = Path("research/hq_reviews/r80/results/sol_3/output")
INPUTS = (
    R90 / "shared/accounts.csv", R90 / "shared/positions.csv", R90 / "shared/outside.csv",
    R80 / "intervals.csv", R80 / "interval_events.csv",
)
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))


def version_inputs(root):
    manifest = R90 / "sol_3.sha256"
    files = {}
    require((root / manifest).is_file(), manifest, "MISSING_MANIFEST")
    for line in (root / manifest).read_text(encoding="utf-8").splitlines():
        terms = line.split(maxsplit=1)
        require(len(terms) == 2, manifest, "INVALID_MANIFEST_LINE")
        digest, name = terms
        path = root / name
        require(name not in files and path.is_file() and sha256(path.read_bytes()).hexdigest() == digest,
                name, "INPUT_HASH_MISMATCH")
        files[name] = digest
    require(all(p.as_posix() in files for p in INPUTS), manifest, "DATA_FILES_OUTSIDE_MANIFEST")
    return {"base_commit": BASE, "manifest": manifest.as_posix(), "sha256": files}


def _read(root, name):
    with (root / name).open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        rows = list(reader)
        header = reader.fieldnames or []
        require(header and len(set(header)) == len(header)
                and all(None not in row and None not in row.values() for row in rows),
                name, "CSV_ROW_SHAPE_MISMATCH")
        if name == R90 / "shared/outside.csv":
            require(tuple(header) == (*PERIOD, "security_id", *(f"q_{m}" for m in BOOKS)),
                    name, "OUTSIDE_KEY_OR_SCHEMA_MISMATCH")
        return rows


def load(root):
    try:
        return assemble(*(_read(root, source) for source in INPUTS))
    except KeyError as exc:
        raise Refusal("input_csv", f"MISSING_FIELD_{exc.args[0]}") from None


def _difference(a, b):
    return None if a is None or b is None else a - b


def _bp(amount, nav):
    return None if amount is None else amount * 10000 / nav


def _status(value):
    return UNKNOWN if value is None else KNOWN


def _key(period):
    return dict(zip(PERIOD, period.key, strict=True))


def right_rows(periods):
    rights, pairs, events = [], [], []
    for period in periods:
        key = _key(period)
        books = {}
        for i, book in enumerate(period.accounts):
            amounts, known, unknown_held = book_rights(period, i)
            checks = tuple(value is not None for value in amounts)
            accrued, paid, available = amounts
            reasons = []
            for pos in period.positions:
                if pos.quantity[i] and None in pos.amounts:
                    reasons.append(f"{pos.security_id} {pos.blockers or pos.first_problem or UNKNOWN}")
            row = {
                **key, "model": book.model,
                **{f"{mode}_usd": value for mode, value in zip(PHASES, amounts, strict=True)},
                "known_accrued_usd": known, "unknown_held": unknown_held,
                "nav_start_usd": book.nav,
                **{f"{mode}_status": _status(value) for mode, value in zip(PHASES, amounts, strict=True)},
                "all_phases_known": all(checks), "reason": " | ".join(reasons),
                "unknown_accruals_with_zero_quantity": sum(
                    pos.amounts[0] is None and not pos.quantity[i] for pos in period.positions
                ),
                **{f"{mode}_bp": _bp(value, book.nav) for mode, value in zip(PHASES, amounts, strict=True)},
                "accrued_minus_paid_usd": _difference(accrued, paid),
                "paid_minus_available_usd": _difference(paid, available),
                "accrued_minus_available_usd": _difference(accrued, available),
            }
            rights.append(row)
            books[book.model] = row
            for pos in period.positions:
                q = pos.quantity[i]
                for e in pos.events:
                    events.append({
                        **key, "model": book.model, "ordinal": pos.ordinal, "security_id": pos.security_id,
                        "event_date": e.day, "kind": e.kind, "included": e.included, "quantity": q,
                        "event_class": e.event_class, "source_status": e.status, "rate_usd_per_share": e.rate,
                        "scheduled": e.scheduled, "plan_close": e.close, "available_open": e.opening,
                        **{f"{mode}_usd": apply_quantity(q, value)
                           for mode, value in zip(PHASES, e.amounts, strict=True)},
                    })
        for a, b in PAIRS:
            left, right = books[a], books[b]
            gaps = {f"{m}_bp": _difference(left[f"{m}_bp"], right[f"{m}_bp"]) for m in PHASES}
            pairs.append({
                **key, "pair": f"{a}-{b}", **gaps,
                **{f"{m}_status": _status(gaps[f"{m}_bp"]) for m in PHASES},
                "both_books_all_phases": left["all_phases_known"] and right["all_phases_known"],
                "all_three_books_all_phases": all(row["all_phases_known"] for row in books.values()),
                "accrued_minus_paid_bp": _difference(gaps["accrued_bp"], gaps["paid_bp"]),
                "paid_minus_available_bp": _difference(gaps["paid_bp"], gaps["available_bp"]),
                "accrued_minus_available_bp": _difference(gaps["accrued_bp"], gaps["available_bp"]),
            })
    return rights, pairs, events


def _mean(values):
    values = tuple(values)
    return sum(values, Fraction(0)) / len(values) if values else None


def _strict_reversal(a, b):
    return a * b < 0


def right_summaries(rights, pairs):
    years = (2019, 2020, 2021, "ALL")
    accounts, differences = [], []
    for year in years:
        for model in BOOKS:
            rows = [r for r in rights if r["model"] == model and (year == "ALL" or year == r["year"])]
            common = [r for r in rows if r["all_phases_known"]]
            accounts.append({
                "year": year, "model": model, "total_states": len(rows),
                **{f"{mode}_known_states": sum(r[f"{mode}_usd"] is not None for r in rows) for mode in PHASES},
                "common_states": len(common), "outside_common": len(rows) - len(common),
                "unknown_held": sum(r["unknown_held"] for r in rows),
                "unknown_with_zero_quantity": sum(r["unknown_accruals_with_zero_quantity"] for r in rows),
                **{f"sum_{mode}_usd": sum((r[f"{mode}_usd"] for r in common), Fraction(0)) if common else None
                   for mode in PHASES},
                **{f"mean_{mode}_bp": _mean(r[f"{mode}_bp"] for r in common) for mode in PHASES},
            })
        for a, b in PAIRS:
            label = f"{a}-{b}"
            rows = [r for r in pairs if r["pair"] == label and (year == "ALL" or year == r["year"])]
            for field in ("both_books_all_phases", "all_three_books_all_phases"):
                common = [r for r in rows if r[field]]
                differences.append({
                    "year": year, "pair": label, "cohort": field, "total_periods": len(rows),
                    **{f"{mode}_known_periods": sum(r[f"{mode}_bp"] is not None for r in rows) for mode in PHASES},
                    "common_periods": len(common), "outside_common": len(rows) - len(common),
                    **{f"mean_{mode}_bp": _mean(r[f"{mode}_bp"] for r in common) for mode in PHASES},
                    "mean_accrued_minus_paid_bp": _mean(r["accrued_minus_paid_bp"] for r in common),
                    "mean_paid_minus_available_bp": _mean(r["paid_minus_available_bp"] for r in common),
                    "mean_accrued_minus_available_bp": _mean(r["accrued_minus_available_bp"] for r in common),
                    **{f"strict_{left}_to_{right}": sum(_strict_reversal(r[f"{left}_bp"], r[f"{right}_bp"])
                                                       for r in common)
                       for left, right in (("accrued", "paid"), ("paid", "available"), ("accrued", "available"))},
                })
    return accounts, differences


def _equations(period, rights, variables):
    key = _key(period)
    results = []
    for i, book in enumerate(period.accounts):
        known = rights[book.model]["known_accrued_usd"]
        move = price_move(period, i)
        change = book.end_nav - book.nav
        rhs = None if move is None else change + book.exit_fee - move - known
        results.append({
            **key, "model": book.model, "nav_start_usd": book.nav, "nav_end_usd": book.end_nav,
            "nav_change_usd": change, "exit_fee_usd": book.exit_fee, "price_move_usd": move,
            "known_accrued_usd": known, "rhs_usd": rhs, "status": _status(rhs),
            "positive_missing_coefficients": sum(p.quantity[i] > 0 for p in variables),
        })
    return results


def _variable_key(key, omitted, pos):
    return {
        **key, "omitted_model": omitted, "ordinal": pos.ordinal, "security_id": pos.security_id,
        "event_dates": "|".join(e.day for e in pos.unresolved),
    }


def diagnose_period(period, rights):
    """Проверка условных уравнений, ставки остаются в диагностике."""
    key = _key(period)
    variables = [p for p in period.positions if p.amounts[0] is None]
    basis_missing = [p.security_id for p in variables if not p.unresolved
                     or any(e.kind != "dividends" or e.event_class != "UNKNOWN_RATE" for e in p.unresolved)]
    eqs = _equations(period, rights, variables)
    by_model = {r["model"]: r["rhs_usd"] for r in eqs}
    checks, rates, vertices = [], [], []
    for omit in ("", *BOOKS):
        models = tuple(m for m in BOOKS if m != omit)
        selected = tuple(BOOKS.index(m) for m in models)
        a = [tuple(p.quantity[i] for p in variables) for i in selected]
        b = [by_model[m] for m in models]
        why = [f"UNKNOWN_RIGHT_OBJECT:{x}" for x in basis_missing]
        why.extend(f"MISSING_PRICE_ENDPOINT:{m}" for m in models if by_model[m] is None)
        result = None if why else solve(a, b, len(variables))
        if result is None:
            diagnosis = UNKNOWN
        elif not result.linear_compatible:
            diagnosis = "INCONSISTENT_EQUALITIES"
        elif not result.nonnegative_compatible:
            diagnosis = "NO_NONNEGATIVE_SOLUTION"
        else:
            diagnosis = "COMPATIBLE_UNDER_ASSUMPTIONS"
        checks.append({
            **key, "omitted_model": omit, "models": "|".join(models), "equations": len(models),
            "unknown_columns": len(variables), "status": diagnosis, "reason": " | ".join(why),
            "rank": result.rank if result is not None else None,
            "augmented_rank": result.augmented_rank if result is not None else None,
            "linear_compatible": result.linear_compatible if result is not None else None,
            "nonnegative_compatible": result.nonnegative_compatible if result is not None else None,
            "independent_equality_checks": result.independent_checks if result is not None else None,
            "single_book_shift_detected": "|".join(models[i] for i in result.checked_rows)
            if result is not None and result.linear_compatible else "",
            "single_book_shift_count": len(result.checked_rows) if result is not None and result.linear_compatible
            else None,
            "zero_columns": "|".join(variables[j].security_id for j in result.zero_columns)
            if result is not None else "",
            "fixed_rates": sum(result.bounds(j)[2] == "FIXED" for j in range(len(variables)))
            if result is not None else None,
            "vertices": len(result.vertices) if result is not None else None,
        })
        for j, pos in enumerate(variables):
            lo, hi, bounds = result.bounds(j) if result is not None else (None, None, UNKNOWN)
            rate_key = _variable_key(key, omit, pos)
            rates.append({
                **rate_key, "source_status": pos.source_status, "event_status": "|".join(e.status for e in pos.unresolved),
                "rate_reason": pos.blockers or pos.first_problem or UNKNOWN,
                **{f"q_{m}": q for m, q in zip(BOOKS, pos.quantity, strict=True)},
                "column_zero": all(pos.quantity[i] == 0 for i in selected),
                "rank": result.rank if result is not None else None,
                "augmented_rank": result.augmented_rank if result is not None else None,
                "bounds_status": bounds, "min_usd_per_share": lo, "max_usd_per_share": hi,
                "unconstrained_fixed_usd_per_share": result.linear_fixed[j] if result is not None else None,
            })
            if result is not None:
                for v, point in enumerate(result.vertices, 1):
                    vertices.append({**rate_key, "vertex": v, "usd_per_share": point[j]})
    vertices.sort(key=lambda r: (("", *BOOKS).index(r["omitted_model"]), r["vertex"], r["ordinal"]))
    return eqs, checks, rates, vertices


def _diagnostic_summary(checks, rates):
    results = []
    for omit in ("", *BOOKS):
        for year in (2019, 2020, 2021, "ALL"):
            period_rows = [r for r in checks if r["omitted_model"] == omit
                           and (year == "ALL" or year == r["year"])]
            affected = [r for r in period_rows if r["unknown_columns"]]
            scoped_rates = [r for r in rates if r["omitted_model"] == omit
                            and (year == "ALL" or year == r["year"])]
            compatible = [r for r in affected if r["nonnegative_compatible"] is True]
            results.append({
                "year": year, "omitted_model": omit, "total_periods": len(period_rows),
                "periods_with_unknown_rights": len(affected),
                "statuses": dict(Counter(r["status"] for r in period_rows)),
                "nonnegative_compatible_affected": len(compatible),
                "fixed_rates": sum(r["bounds_status"] == "FIXED" for r in scoped_rates),
                "unbounded_rates": sum(r["bounds_status"] == "UNBOUNDED" for r in scoped_rates),
                "rank_sum_affected": sum(r["rank"] for r in affected if r["rank"] is not None),
                "independent_equality_checks_affected": sum(r["independent_equality_checks"] for r in affected
                                                            if r["independent_equality_checks"] is not None),
                "single_book_shift_tests": sum(r["equations"] for r in compatible),
                "single_book_equality_shift_detected": sum(r["single_book_shift_count"] for r in compatible),
            })
    return results


def _find(rows, year, n, **key):
    return next(r for r in rows if (r["year"], r["period"]) == (year, n)
                and all(r[k] == v for k, v in key.items()))


def summary(rights, pairs, checked, rates, eqs, accounts_agg, pairs_agg):
    full_rates = [r for r in rates if not r["omitted_model"]]
    all_known = [r for r in rights if r["all_phases_known"]]
    affected_dates = {(r["year"], r["period"]) for r in checked if r["unknown_columns"]}
    all_three = [r for r in pairs if r["pair"] == "B-H" and r["all_three_books_all_phases"]]
    first = _find(rights, 2019, 2, model="B")
    return {
        "status": "OK", "base_commit": BASE, "scope": "STATIC_US_DEVELOPMENT_2019_2021",
        "account_states": len(rights), "all_three_phases_known": len(all_known),
        "unknown_account_states": len(rights) - len(all_known),
        "unknown_rights_positions": len(full_rates), "unknown_rights_periods": len(affected_dates),
        "zero_quantity_unknown_position_books": sum(r["unknown_accruals_with_zero_quantity"] for r in rights),
        "held_unknown_position_books": sum(r["unknown_held"] for r in rights),
        "all_three_books_common_periods": len(all_three),
        "all_three_books_common_by_year": dict(Counter(r["year"] for r in all_three)),
        "sum_usd_on_common_account_states": {m: sum(r[f"{m}_usd"] for r in all_known) for m in PHASES},
        "account_summary": accounts_agg, "pair_summary": pairs_agg,
        "diagnostics_by_omission": _diagnostic_summary(checked, rates),
        "full_example_2021_1": {
            "accounts": [_find(rights, 2021, 1, model=m) for m in BOOKS],
            "comparison": _find(pairs, 2021, 1, pair="B-H"),
        },
        "first_incomplete_2019_2": {
            "account": first, "rate": _find(full_rates, 2019, 2),
            "equation": _find(eqs, 2019, 2, model="B"),
            "after_dropping_B": _find(rates, 2019, 2, omitted_model="B"),
        },
        "zero_column_2019_3": _find(full_rates, 2019, 3),
        "actual_payment": UNKNOWN, "actual_cash_availability": UNKNOWN,
        "price_mark_execution_identity": UNKNOWN, "rate_inference_used_in_rights": False,
    }


def _human(value, digits=4):
    if value is None:
        return UNKNOWN
    with localcontext() as ctx:
        ctx.prec = max(50, len(str(abs(value.numerator))) + digits + 2)
        return f"{Decimal(value.numerator) / Decimal(value.denominator):.{digits}f}".replace(".", ",")


def chapter(result):
    full = result["full_example_2021_1"]
    example = full["comparison"]
    incomplete = result["first_incomplete_2019_2"]
    first = incomplete["equation"]
    rate = incomplete["rate"]
    zero = result["zero_column_2019_3"]
    diags = {r["omitted_model"]: r for r in result["diagnostics_by_omission"] if r["year"] == "ALL"}
    lines = [
        "## Что меняется при переходе от права к доступным деньгам",
        "",
        "На трех календарях разработки США за 2019-2021 годы взяты 33 полных интервала между закрытиями "
        "после соседних пакетов. Для события используем сохраненное количество непосредственно до торгов "
        "в дату права. Включаем право после входа и до выхода включительно. Начисление равно количеству, "
        "умноженному на валовую ставку в USD на акцию. Суммы погашения к закрытию и доступности на открытии "
        "относятся к этим же правам. Погашение старого требования и перевод требования в деньги "
        "не образуют нового начисления. [События и количества](event_effects.csv)",
        "",
        f"На {result['all_three_phases_known']} из {result['account_states']} состояний счета доступны все три суммы. "
        f"В {result['unknown_account_states']} состояниях есть ненулевая позиция с неизвестной ставкой. "
        f"Доказанный ноль дает нулевой вклад в {result['zero_quantity_unknown_position_books']} сочетаниях "
        "выпуска, периода и книги. Во всех трех книгах одновременно доступны "
        f"{result['all_three_books_common_periods']} периода, по "
        f"{result['all_three_books_common_by_year'][2019]}, {result['all_three_books_common_by_year'][2020]} "
        f"и {result['all_three_books_common_by_year'][2021]} на 2019, 2020 и 2021 год. "
        "USD делим на NAV после входного пакета каждой книги и умножаем на 10 000. "
        "В таблице средняя разность вкладов при равном весе этих периодов, в б.п. от N каждой книги. "
        "[Итоги по книгам](right_summary.csv) и [периоды по парам](pair_impact.csv)",
        "",
        "| Пара | Начисление, б.п. | Погашено к закрытию, б.п. | Доступно на открытии, б.п. |",
        "|---|---:|---:|---:|",
    ]
    for row in result["pair_summary"]:
        if row["year"] == "ALL" and row["cohort"] == "all_three_books_all_phases":
            values = " | ".join(_human(row[f"mean_{phase}_bp"], 6) for phase in PHASES)
            lines.append(f"| {row['pair']} | {values} |")
    lines += [
        "",
        "Смена знака относится к вкладу прав в разность книг. Например, на 04.01-01.02.2021 у B "
        "было 170 акций CUSIP.370334104. Право 0,51 USD на акцию от 07.01 дало 86,70 USD. "
        "По модели оно погашено на закрытии выхода 01.02 и доступно с 02.02. "
        "На тех же количествах итоговые суммы у B составляют 137,74, 86,70 и 0 USD, "
        "у H - 78,24, 65,04 и 32,40 USD. "
        f"Вклад B минус H меняется с {_human(example['accrued_bp'], 6)} б.п. при начислении "
        f"до {_human(example['available_bp'], 6)} б.п. при доступности. [Сверка состояний](rights.csv)",
        "",
        f"На первом неполном интервале 01.02-01.03.2019 в книге B есть {rate['q_B']} акций {rate['security_id']}. "
        f"Известная часть начислений равна {_human(first['known_accrued_usd'])} USD, полная сумма остается UNKNOWN. "
        "Обе другие книги держат по нулю акций этого выпуска и сохраняют сумму прав за интервал",
        "",
        "## Что три NAV говорят о пропущенной ставке",
        "",
        "Для диагностики принимаем концевые цены за отметки старого счета и предполагаем выход по отметке "
        "закрытия с учетом комиссии. Допущения включают отсутствие иных денежных потоков, признание "
        "требования до торгов в дату права и постоянство количеств между пакетами. Остаток b равен изменению NAV "
        "плюс выходная комиссия минус движение цен старых позиций и минус известные начисления. "
        "Каждый столбец системы qD = b соответствует общей для книг неизвестной сумме на акцию за период. "
        "[Денежные слагаемые уравнений](equations.csv) и [допущения штаба](../../../PLAN.md#диагностика-необъясненной-суммы)",
        "",
        f"В первом неполном интервале изменение NAV у B равно {_human(first['nav_change_usd'], 6)} USD. "
        f"Прибавляем {_human(first['exit_fee_usd'], 6)} USD комиссии и вычитаем "
        f"{_human(first['price_move_usd'], 2)} USD движения цен и {_human(first['known_accrued_usd'], 3)} USD "
        f"известных прав. Остаток {_human(first['rhs_usd'], 2)} USD. Из {rate['q_B']} × D = "
        f"{_human(first['rhs_usd'], 2)} "
        f"следует условное D = {_human(rate['min_usd_per_share'], 2)} USD на акцию. "
        "Ранги основной и расширенной матриц равны 1. При исключении B остается только 0 = 0. "
        f"На 01.03-01.04.2019 у {zero['security_id']} все три количества нулевые. Ранги равны 0, "
        "и любая неотрицательная ставка совместима с архивом. Права по этому выпуску по-прежнему UNKNOWN",
        "",
        f"Все {diags['']['periods_with_unknown_rights']} систем с пропусками совместимы с неотрицательными "
        f"ставками. При заданных допущениях {diags['']['fixed_rates']} из {result['unknown_rights_positions']} "
        f"ставок определены однозначно. При исключении H или M определимость та же, без B она падает до "
        f"{diags['B']['fixed_rates']}. На 01.04-03.05.2021 две ставки определяются из любых двух книг, "
        "а третья дает независимую проверку. [Ранги и совместимость](compatibility.csv), "
        "[исключения книг](drop_checks.csv) и [области ставок](rate_bounds.csv)",
        "",
        "Ранги проверяют совместимость равенств без знаковых ограничений. "
        "Затем проверяем неотрицательную область. Каждый ненулевой столбец ограничен "
        "строкой с положительным количеством, поэтому для таких координат достаточно точных вершин. "
        "Нулевой столбец оставляет самостоятельный луч от нуля вверх. "
        "[Вершины совместимых областей](rate_vertices.csv)",
        "",
        f"В {diags['']['single_book_equality_shift_detected']} из {diags['']['single_book_shift_tests']} проверок "
        "ненулевой сдвиг остатка одной книги делает равенства несовместимыми. В четырех остальных "
        "случаях выпуск держит одна книга B, поэтому такой сдвиг может поглотить изменение ее единственной "
        "ставки, пока та остается неотрицательной. Одновременный сдвиг в направлении столбцов количеств "
        "также может остаться незаметным. Диагностические ставки применимы только внутри этой системы",
        "",
        "Если выходная цена сделки отличается от отметки X, появляется денежный член q сделки × (X − цена сделки) "
        "с учетом знака сделки. Его и иные денежные потоки нельзя отнести к правам без дополнительных "
        "свидетельств. Совпадение отметок с ценами сделки и фактическая расходуемость денег остаются UNKNOWN. "
        "Ставки из диагностики в расчет прав и оценку архивных исходов не подставлялись",
    ]
    return "\n".join(lines) + "\n"


def _write_csv(target, name, rows, header=None):
    if header is None:
        header = tuple(rows[0])
    with (target / name).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=header, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _write_json(target, name, payload):
    (target / name).write_text(json.dumps(payload, default=str, ensure_ascii=False, sort_keys=True,
                                         allow_nan=False, indent=2) + "\n", encoding="utf-8")


def run(root, target):
    versions = version_inputs(root)
    periods = load(root)
    rights, pairs, events = right_rows(periods)
    accounts_agg, pairs_agg = right_summaries(rights, pairs)
    eqs, checks, rates, vertices = [], [], [], []
    right_index = {tuple(r[k] for k in (*PERIOD, "model")): r for r in rights}
    for period in periods:
        related = {m: right_index[(*period.key, m)] for m in BOOKS}
        for dest, records in zip((eqs, checks, rates, vertices), diagnose_period(period, related), strict=True):
            dest.extend(records)
    report = summary(rights, pairs, checks, rates, eqs, accounts_agg, pairs_agg)
    section = chapter(report)
    target.mkdir()
    tables = {
        "rights.csv": rights, "pair_impact.csv": pairs, "event_effects.csv": events,
        "right_summary.csv": accounts_agg, "pair_summary.csv": pairs_agg, "equations.csv": eqs,
        "compatibility.csv": [r for r in checks if not r["omitted_model"]],
        "drop_checks.csv": [r for r in checks if r["omitted_model"]], "rate_bounds.csv": rates,
        "rate_vertices.csv": vertices,
    }
    for name, rows in tables.items():
        if name == "rate_vertices.csv":
            _write_csv(target, name, rows, (*PERIOD, "omitted_model", "ordinal", "security_id", "event_dates",
                                            "vertex", "usd_per_share"))
        else:
            _write_csv(target, name, rows)
    _write_json(target, "summary.json", report)
    _write_json(target, "input_versions.json", versions)
    (target / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    target = Path(sys.argv[2])
    try:
        run(Path(sys.argv[1]), target)
    except Refusal as exc:
        target.mkdir()
        _write_json(target, "summary.json", {"status": STOP, "base_commit": BASE,
                                           "issues": [{"key": exc.key, "reason": exc.reason}]})
        raise SystemExit(str(exc)) from None
