"""Расчет состава NAV, знаков и границ денежной интерпретации R91."""

from collections import Counter
import csv
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from ledger import (KEY, MODELS, PAIRS, SCREEN, SOURCE_STOCKS, STOCKS, STOP, UNKNOWN, YEARS, InputError,
                    assemble, percent, relations, require, shares, usd)


BASE = "d514967cf24541b1e4406b4f94a77ce922c656c6"
R91 = Path("research/hq_reviews/r91")
DAILY = Path("research/hq_reviews/r70/archive/daily.csv")
GRID = R91 / "shared/windows.csv"
VIEWS = ("YEAR", "CORE", "0", "12")
MEASURES = ("level", "daily_change")
COMPARATORS = ("cash", "cash_sales", "cash_claims")
PAIR_INDICES = tuple((f"{a}-{b}", MODELS.index(a), MODELS.index(b)) for a, b in PAIRS)


def verify_inputs(root):
    manifest = R91 / "sol_3.sha256"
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
    require(all(p.as_posix() in files for p in (DAILY, GRID)), manifest, "INPUT_NOT_IN_MANIFEST")
    return {"base_commit": BASE, "manifest": manifest.as_posix(), "sha256": files}


def read_csv(root, path, required):
    with (root / path).open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        rows = list(reader)
        header = reader.fieldnames or ()
        require(len(header) == len(set(header)) and set(required) <= set(header),
                path, "REQUIRED_CSV_COLUMNS_MISSING")
        require(all(None not in row and None not in row.values() for row in rows), path, "INVALID_CSV_ROW")
        return rows


def load(root):
    daily = read_csv(root, DAILY, ("year", "date", "model", *SOURCE_STOCKS))
    grid = read_csv(root, GRID, ("year", "period", "model", "kind", "start", "end", "transitions",
                                    "start_usd", "end_usd"))
    return assemble(daily, grid)


def _stocks(values, prefix=""):
    items = values if values is not None else (None,) * len(STOCKS)
    return {f"{prefix}{name}_usd": x for name, x in zip(STOCKS, items, strict=True)}


def _claims_totals(values, prefix=""):
    return {
        f"{prefix}claims_usd": values.claims if values is not None else None,
        f"{prefix}cash_sales_usd": values.cash_sales if values is not None else None,
        f"{prefix}cash_claims_usd": values.cash_claims if values is not None else None,
    }


def _shares(values, prefix=""):
    return {f"{prefix}{name}_share_pct": value for name, value in zip(STOCKS[:4], shares(values), strict=True)}


def _relation_columns(values, prefix):
    labels = relations(values) if values is not None else (None,) * len(COMPARATORS)
    return {f"{prefix}{name}_vs_nav": label for name, label in zip(COMPARATORS, labels, strict=True)}


def claim_diagnostic(change):
    """Проверка того, что могут и чего не могут установить остатки."""
    sales_down = change.sales < 0
    rights_down = change.rights < 0
    total_down = change.claims < 0
    if not (sales_down or rights_down):
        return None
    net_match = total_down and change.cash == -change.claims
    if not total_down:
        total_test = "NO_TOTAL_CLAIM_DECREASE"
    elif not net_match:
        total_test = "NET_CASH_AND_CLAIM_CHANGES_DIFFER"
    elif change.sales > 0 or change.rights > 0:
        total_test = "NET_MATCH_WITH_GROWING_COMPONENT"
    else:
        total_test = "CONSISTENT_WITH_RECLASSIFICATION"
    return {
        "sales_down": sales_down, "rights_down": rights_down, "total_claims_down": total_down,
        "cash_rises": change.cash > 0,
        "cash_matches_sales_drop": sales_down and change.cash == -change.sales,
        "cash_matches_rights_drop": rights_down and change.cash == -change.rights,
        "cash_matches_total_drop": net_match,
        "total_stock_test": total_test, "cause_status": UNKNOWN,
    }


def daily_tables(archive):
    books, pairs, claims = [], [], []
    for i, (stamp, phase) in enumerate(zip(archive.dates, archive.phases(), strict=True)):
        states = archive.states[i]
        before = archive.states[i - 1] if i else None
        key = {"year": archive.year, "date": stamp, "period": phase,
               "previous_date": archive.dates[i - 1] if i else ""}
        for j, model in enumerate(MODELS):
            values = states[j]
            change = None if before is None else values.minus(before[j])
            books.append({
                **key, "model": model, **_stocks(values), **_shares(values), **_claims_totals(values),
                **_stocks(change, "delta_"), **_claims_totals(change, "delta_"),
                **_relation_columns(change, "change_"),
            })
            diagnostic = claim_diagnostic(change) if change is not None else None
            if diagnostic is not None:
                claims.append({
                    **key, "model": model, **_stocks(before[j], "start_"), **_stocks(values, "end_"),
                    **_stocks(change, "delta_"), "delta_claims_usd": change.claims,
                    "delta_cash_with_total_claims_usd": change.cash_claims,
                    **diagnostic,
                })
        for label, a, b in PAIR_INDICES:
            level = states[a].minus(states[b])
            change = None if before is None else level.minus(before[a].minus(before[b]))
            pairs.append({
                **key, "pair": label, **_stocks(level, "gap_"), **_claims_totals(level, "gap_"),
                **_relation_columns(level, "level_"), **_stocks(change, "delta_gap_"),
                **_claims_totals(change, "delta_gap_"), **_relation_columns(change, "daily_change_"),
            })
    return books, pairs, claims


def _counts(rows, measure):
    baseline = [r for r in rows if r[f"{measure}_cash_vs_nav"] == "OPPOSITE"]
    n, m = len(rows), len(baseline)
    sales = Counter(r[f"{measure}_cash_sales_vs_nav"] for r in baseline)
    claims = Counter(r[f"{measure}_cash_claims_vs_nav"] for r in baseline)
    return {
        "dates": n,
        "cash_opposite": m,
        "cash_opposite_pct": Fraction(m, n) if n else None,
        "sales_aligned": sales["ALIGNED"],
        "sales_tied": sales["COMPONENT_ZERO"],
        "sales_opposite": sales["OPPOSITE"],
        "sales_aligned_pct_of_cash_opposite": Fraction(sales["ALIGNED"], m) if m else None,
        "claims_aligned": claims["ALIGNED"],
        "claims_tied": claims["COMPONENT_ZERO"],
        "claims_opposite": claims["OPPOSITE"],
        "claims_aligned_pct_of_cash_opposite": Fraction(claims["ALIGNED"], m) if m else None,
        "rights_new_alignment": sum(r[f"{measure}_cash_sales_vs_nav"] != "ALIGNED"
                                    and r[f"{measure}_cash_claims_vs_nav"] == "ALIGNED" for r in baseline),
        "rights_undo_alignment": sum(r[f"{measure}_cash_sales_vs_nav"] == "ALIGNED"
                                     and r[f"{measure}_cash_claims_vs_nav"] != "ALIGNED" for r in baseline),
    }


def _claim_counts(rows):
    return {
        "any_claim_decrease": len(rows),
        "sales_decrease": sum(r["sales_down"] for r in rows),
        "sales_decrease_cash_matches": sum(r["cash_matches_sales_drop"] for r in rows),
        "rights_decrease": sum(r["rights_down"] for r in rows),
        "rights_decrease_cash_matches": sum(r["cash_matches_rights_drop"] for r in rows),
        "total_claims_decrease": sum(r["total_claims_down"] for r in rows),
        "total_decrease_cash_matches": sum(r["cash_matches_total_drop"] for r in rows),
        "total_decrease_with_cash_rise": sum(r["total_claims_down"] and r["cash_rises"] for r in rows),
        "total_decrease_consistent_with_only_reclassification": sum(
            r["total_stock_test"] == "CONSISTENT_WITH_RECLASSIFICATION" for r in rows
        ),
        "total_decrease_net_mismatch": sum(
            r["total_stock_test"] == "NET_CASH_AND_CLAIM_CHANGES_DIFFER" for r in rows
        ),
        "total_decrease_net_match_with_growing_component": sum(
            r["total_stock_test"] == "NET_MATCH_WITH_GROWING_COMPONENT" for r in rows
        ),
    }


def window_tables(archive, daily_books, daily_pairs, claims):
    screen, books, pairs, date_counts = [], [], [], []
    for window in archive.windows:
        key = archive.window_key(window)
        start, end = key["start"], key["end"]
        before, after = archive.states[window.left], archive.states[window.right]
        for j, model in enumerate(MODELS):
            left, right = before[j], after[j]
            change = right.minus(left)
            screen.append({**key, "model": model, **_stocks(right)})
            full = [r for r in daily_books if r["model"] == model and start < r["date"] <= end]
            decreases = [r for r in claims if r["model"] == model and start < r["date"] <= end]
            books.append({
                **key, "model": model, "transitions": window.transitions,
                **_stocks(left, "start_"), **_stocks(right, "end_"), **_stocks(change, "delta_"),
                **_shares(left, "start_"), **_shares(right, "end_"), **_claims_totals(change, "delta_"),
                **_relation_columns(change, "change_"),
                "daily_cash_nav_opposite": sum(r["change_cash_vs_nav"] == "OPPOSITE" for r in full),
                **_claim_counts(decreases),
            })
        for label, a, b in PAIR_INDICES:
            opening = before[a].minus(before[b])
            level = after[a].minus(after[b])
            change = level.minus(opening)
            growth_comparison = after[a].nav * before[b].nav - after[b].nav * before[a].nav
            pairs.append({
                **key, "pair": label, "transitions": window.transitions,
                **_stocks(opening, "start_gap_"), **_stocks(level, "end_gap_"), **_stocks(change, "change_gap_"),
                **_claims_totals(level, "end_gap_"), **_claims_totals(change, "change_gap_"),
                **_relation_columns(level, "end_level_"), **_relation_columns(change, "window_change_"),
                "left_minus_right_nav_growth_sign": (growth_comparison > 0) - (growth_comparison < 0),
            })
            sample = [r for r in daily_pairs if r["pair"] == label and start < r["date"] <= end]
            require(len(sample) == window.transitions, (archive.year, window.code, label),
                    "WINDOW_DAILY_SAMPLE_MISMATCH")
            for measure in MEASURES:
                date_counts.append({**key, "pair": label, "measure": measure, **_counts(sample, measure)})
    return screen, books, pairs, date_counts


def _join_counts(rows):
    counts = {}
    for key in ("dates", "cash_opposite", "sales_aligned", "sales_tied", "sales_opposite", "claims_aligned",
                "claims_tied", "claims_opposite", "rights_new_alignment", "rights_undo_alignment"):
        counts[key] = sum(r[key] for r in rows)
    n = counts["dates"]
    counts["cash_opposite_pct"] = Fraction(counts["cash_opposite"], n) if n else None
    return counts


def _window_stats(rows, interval, prefix):
    included = tuple(str(i) for i in range(1, 12)) if interval == "INTERIOR" else (interval,)
    selected = [r for r in rows if r["window"] in included]
    baseline = [r for r in selected if r[f"{prefix}cash_vs_nav"] == "OPPOSITE"]
    return {
        "window": interval, "measure": prefix.rstrip("_"), "observations": len(selected),
        "cash_opposite": len(baseline),
        "sales_aligned": sum(r[f"{prefix}cash_sales_vs_nav"] == "ALIGNED" for r in baseline),
        "claims_aligned": sum(r[f"{prefix}cash_claims_vs_nav"] == "ALIGNED" for r in baseline),
        "claims_opposite": sum(r[f"{prefix}cash_claims_vs_nav"] == "OPPOSITE" for r in baseline),
    }


def _find(rows, **key):
    return next(r for r in rows if all(r.get(k) == v for k, v in key.items()))


def summary(archives, daily_books, daily_pairs, claims, book_windows, pair_windows, counts):
    date_summary = []
    for year in (*YEARS, "ALL"):
        for window in VIEWS:
            for measure in MEASURES:
                rows = [r for r in counts if (year == "ALL" or year == r["year"]) and r["window"] == window
                        and r["measure"] == measure]
                date_summary.append({"year": year, "window": window, "measure": measure, **_join_counts(rows)})
    windows = (*VIEWS, "INTERIOR")
    cuts = [_window_stats(pair_windows, w, prefix) for w in windows
            for prefix in ("end_level_", "window_change_")]
    return {
        "status": "OK", "base_commit": BASE, "scope": "STATIC_US_OLD_ACCOUNTS_2019_2021",
        "screen_rows": len(book_windows), "daily_account_rows": len(daily_books),
        "daily_pair_rows": len(daily_pairs),
        "year_grid": [{
            "year": a.year, "year_start": a.dates[a.windows[0].left], "year_end": a.dates[a.windows[0].right],
            "core_start": a.dates[a.windows[1].left], "core_end": a.dates[a.windows[1].right],
            "year_transitions": a.windows[0].transitions, "core_transitions": a.windows[1].transitions,
        } for a in archives],
        "pair_date_summary": date_summary, "pair_window_summary": cuts,
        "book_windows_cash_opposite": {
            w: _window_stats(book_windows, w, "change_") for w in windows
        },
        "daily_book_opposite": [{
            "year": y, "window": w,
            "daily_cash_nav_opposite": sum(r["daily_cash_nav_opposite"] for r in book_windows
                                           if r["window"] == w and (y == "ALL" or r["year"] == y)),
        } for y in (*YEARS, "ALL") for w in VIEWS],
        "claim_decrease_summary": [{
            "year": y, **_claim_counts([r for r in claims if y == "ALL" or r["year"] == y]),
        } for y in (*YEARS, "ALL")],
        "examples": {
            "year_2020_B_H": _find(pair_windows, year=2020, window="YEAR", pair="B-H"),
            "core_2020_B_H": _find(pair_windows, year=2020, window="CORE", pair="B-H"),
            "open_2020_B": _find(book_windows, year=2020, window="0", model="B"),
            "close_2020_B": _find(book_windows, year=2020, window="12", model="B"),
            "sale_receivable_level_2019": _find(daily_pairs, year=2019, date="2019-06-03", pair="H-M"),
            "rights_daily_change_2019": _find(daily_pairs, year=2019, date="2019-06-28", pair="B-H"),
            "matching_claim_2019": _find(claims, year=2019, date="2019-02-06", model="B"),
            "nonmatching_claim_2019": _find(claims, year=2019, date="2019-02-06", model="H"),
        },
        "actual_spendable_cash": UNKNOWN,
        "settlement_timing_and_cause_of_claim_decreases": UNKNOWN,
    }


def _money(value):
    return usd(value).replace(".", ",")


def chapter(report):
    dates = report["pair_date_summary"]
    cuts = report["pair_window_summary"]
    total = _find(dates, year="ALL", window="YEAR", measure="level")
    core = _find(dates, year="ALL", window="CORE", measure="level")
    edge = _find(dates, year="ALL", window="12", measure="level")
    daily_change = _find(dates, year="ALL", window="YEAR", measure="daily_change")
    year_end = _find(cuts, window="YEAR", measure="end_level")
    core_end = _find(cuts, window="CORE", measure="end_level")
    interiors = _find(cuts, window="INTERIOR", measure="end_level")
    claims = _find(report["claim_decrease_summary"], year="ALL")
    ex = report["examples"]
    annual, inside = ex["year_2020_B_H"], ex["core_2020_B_H"]
    opening, close = ex["open_2020_B"], ex["close_2020_B"]
    own_interior = report["book_windows_cash_opposite"]["INTERIOR"]
    level, change = ex["sale_receivable_level_2019"], ex["rights_daily_change_2019"]
    match, mismatch = ex["matching_claim_2019"], ex["nonmatching_claim_2019"]
    lines = [
        "## Расчетная касса, требования и NAV на границах года",
        "",
        "На трех календарных стартах США 2019-2021 годов проверяем архивные счета прежней версии. "
        f"Ревизия проекций штаба `{report['base_commit']}`. "
        "Год начинается последним закрытием предыдущего календаря и заканчивается декабрьским закрытием. "
        "Внутреннее окно идет от закрытия после первого пакета до закрытия после последнего, "
        "включая 11 полных периодов. NAV равен сумме расчетной кассы, выручки к расчету, "
        "открытых дивидендных прав и стоимости акций. Каждую долю считаем от NAV той же книги на ту же дату. "
        "[Календарь](../../../shared/windows.csv), [суммы для экрана](screen.csv) и [суммы и доли](book_windows.csv)",
        "",
        "Разрыв означает первую книгу минус вторую в USD. Сравниваем строгие знаки разрывов по кассе и NAV "
        "на одной дате. Совпадение с нулем выделяем отдельно. Для доли дат берем наблюдения (начало, конец], "
        "по одному на каждую пару на закрытие. Начальную отметку сохраняем отдельно, "
        "поэтому крайние и внутренние отрезки дают год в сумме. [Закрытия по парам](daily_pairs.csv)",
        "",
        "| Старт | Касса против NAV в году | Касса против NAV внутри | Противоположные знаки на краях | В году выручка выравнивает знак |",
        "|---|---:|---:|---:|---:|",
    ]
    for y in (*YEARS, "ALL"):
        annual_row = _find(dates, year=y, window="YEAR", measure="level")
        core_row = _find(dates, year=y, window="CORE", measure="level")
        n_edge = annual_row["dates"] - core_row["dates"]
        opposite_edge = annual_row["cash_opposite"] - core_row["cash_opposite"]
        label = "Всего" if y == "ALL" else y
        lines.append(
            f"| {label} | {annual_row['cash_opposite']}/{annual_row['dates']} | "
            f"{core_row['cash_opposite']}/{core_row['dates']} | {opposite_edge}/{n_edge} | "
            f"{annual_row['sales_aligned']}/{annual_row['cash_opposite']} |"
        )
    lines += [
        "",
        f"На конечных закрытиях года касса и NAV дают противоположное сравнение в "
        f"{year_end['cash_opposite']} из {year_end['observations']} пар, на конце внутреннего окна "
        f"в {core_end['cash_opposite']} из {core_end['observations']}, на всех 11 внутренних выходах "
        f"в {interiors['cash_opposite']} из {interiors['observations']}. На дневной сетке "
        f"все {edge['cash_opposite']} пропущенных при усечении случаев относятся к последнему отрезку. "
        f"Выручка устраняет {total['sales_aligned']} из {total['cash_opposite']} расхождений в году и "
        f"{core['sales_aligned']} из {core['cash_opposite']} внутри. "
        "Добавление прав на этих же закрытиях сохраняет этот результат. "
        f"В остальных {total['claims_opposite']} случаях разность стоимости акций меняет знак суммы кассы "
        "и открытых требований. [Концы окон](pair_windows.csv) и [доли дат](date_counts.csv)",
        "",
        f"На 03.06.2019 разрыв H минус M по кассе равен {_money(level['gap_cash_usd'])} USD, "
        f"а по NAV +{_money(level['gap_nav_usd'])} USD. Разница по выручке к расчету "
        f"+{_money(level['gap_sales_usd'])} USD меняет знак денежного разрыва. "
        f"Вклад прав +{_money(level['gap_rights_usd'])} USD и акций "
        f"{_money(level['gap_equity_usd'])} USD доводят сумму до разрыва по NAV",
        "",
        "При сравнении изменений между соседними закрытиями результат другой. "
        f"Из {daily_change['cash_opposite']} противоположных изменений "
        f"выручка дает совпадение знаков в {daily_change['sales_aligned']}, "
        f"касса со всеми требованиями - в {daily_change['claims_aligned']}. "
        f"В {daily_change['claims_tied']} случаях изменение денежного разрыва стало ровно нулевым. "
        f"С 27.06 на 28.06.2019 у B минус H разрыв по кассе вырос на {_money(change['delta_gap_cash_usd'])} USD, "
        f"по NAV упал на {_money(-change['delta_gap_nav_usd'])} USD. Выручка не изменила разрыв, "
        f"а разность изменений прав {_money(change['delta_gap_rights_usd'])} USD "
        f"развернула изменение денежного разрыва до {_money(change['delta_gap_cash_claims_usd'])} USD",
        "",
        "За полный год и внутри 11 периодов у каждой из девяти книг касса падает, а NAV растет. "
        f"В {own_interior['cash_opposite']} из {own_interior['observations']} отдельных внутренних окон "
        "эти изменения тоже противоположны. На входном отрезке 31.12.2019-02.01.2020 у B касса "
        f"снизилась на {_money(-opening['delta_cash_usd'])} USD, стоимость акций выросла "
        f"на {_money(opening['delta_equity_usd'])} USD, а NAV снизился на {_money(-opening['delta_nav_usd'])} USD. "
        f"На 01.12-31.12.2020 у B касса выросла на {_money(close['delta_cash_usd'])} USD "
        f"при снижении NAV на {_money(-close['delta_nav_usd'])} USD. "
        f"Выручка к расчету изменилась на {_money(close['delta_sales_usd'])} USD, "
        f"права на {_money(close['delta_rights_usd'])} USD, стоимость акций на "
        f"{_money(close['delta_equity_usd'])} USD. На конце внутреннего окна у B минус H касса "
        f"{_money(inside['end_gap_cash_usd'])} USD при разрыве NAV +{_money(inside['end_gap_nav_usd'])} USD. "
        f"На годовом закрытии оба разрыва положительны, +{_money(annual['end_gap_cash_usd'])} "
        f"и +{_money(annual['end_gap_nav_usd'])} USD. [Движение каждой книги](book_windows.csv)",
        "",
        f"Выручка к расчету снижается на {claims['sales_decrease']} переходах книг, открытые права "
        f"на {claims['rights_decrease']}. Сумма двух статей падает на {claims['total_claims_decrease']} переходах. "
        f"На {claims['total_decrease_cash_matches']} из них касса растет ровно на сумму снижения. "
        f"Например, у B на 06.02.2019 касса выросла и выручка снизилась на "
        f"{_money(match['delta_cash_usd'])} USD каждая, права не изменились. "
        f"На {claims['total_decrease_net_mismatch']} переходах изменения не совпадают. "
        f"У H в ту же дату рост кассы {_money(mismatch['delta_cash_usd'])} USD и уменьшение выручки "
        f"{_money(-mismatch['delta_sales_usd'])} USD совпадают по модулю, а открытые права выросли "
        f"на {_money(mismatch['delta_rights_usd'])} USD. Одним переводом требований в кассу "
        "совместное изменение трех остатков объяснить нельзя. [Снижения требований](claim_decreases.csv)",
        "",
        "Даже точное совпадение сумм допускает разные операции. Снижение остатка равно выплатам и прочим "
        "уменьшениям за вычетом новых требований, а касса меняется и по другим проводкам. "
        "Например, при совпадении у B те же два изменения дала бы выплата на 1 USD меньше "
        "с уменьшением требования по иной причине на 1 USD и другим поступлением в кассу на 1 USD. "
        "Дневные снимки подтверждают остатки и их разности. Причина погашения, дата фактического перечисления, "
        "возможность расходовать деньги и применимость выводов к новым стратегиям остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def _present(name, value):
    if name.endswith("_usd"):
        return usd(value)
    if name.endswith("_pct"):
        return percent(value)
    return value


def _jsonable(value):
    if isinstance(value, dict):
        return {k: _jsonable(_present(k, v)) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(v) for v in value]
    if isinstance(value, Fraction):
        return str(value)
    return value


def write_json(target, name, obj):
    (target / name).write_text(json.dumps(_jsonable(obj), ensure_ascii=False, sort_keys=True,
                                         allow_nan=False, indent=2) + "\n", encoding="utf-8")


def write_csv(target, name, rows, header=None):
    if header is None:
        header = tuple(rows[0])
    with (target / name).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=header, lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: _present(k, v) for k, v in row.items()} for row in rows)


def run(root, target):
    inputs = verify_inputs(root)
    archives = load(root)
    daily_books, daily_pairs, claims, screen, book_windows, pair_windows, date_counts = ([] for _ in range(7))
    for archive in archives:
        b, p, c = daily_tables(archive)
        daily_books.extend(b)
        daily_pairs.extend(p)
        claims.extend(c)
        results = window_tables(archive, b, p, c)
        for out, chunk in zip((screen, book_windows, pair_windows, date_counts), results, strict=True):
            out.extend(chunk)
    require(len(screen) == 135 and all(tuple(r) == SCREEN for r in screen), "screen", "SCREEN_CONTRACT_MISMATCH")
    report = summary(archives, daily_books, daily_pairs, claims, book_windows, pair_windows, date_counts)
    section = chapter(report)
    target.mkdir()
    tables = {
        "screen.csv": screen, "book_windows.csv": book_windows, "pair_windows.csv": pair_windows,
        "daily_books.csv": daily_books, "daily_pairs.csv": daily_pairs, "date_counts.csv": date_counts,
        "claim_decreases.csv": claims,
    }
    for name, rows in tables.items():
        write_csv(target, name, rows, SCREEN if name == "screen.csv" else None)
    write_json(target, "input_versions.json", inputs)
    write_json(target, "summary.json", report)
    (target / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    target = Path(sys.argv[2])
    try:
        run(Path(sys.argv[1]), target)
    except InputError as exc:
        target.mkdir()
        write_json(target, "summary.json", {"status": STOP, "base_commit": BASE,
                                           "issues": [{"key": exc.key, "reason": exc.reason}]})
        raise SystemExit(str(exc)) from None
