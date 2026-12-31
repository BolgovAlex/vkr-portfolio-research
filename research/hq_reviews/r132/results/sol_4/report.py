"""Публичные таблицы целых покупок и сгруппированные денежные результаты"""

import csv
import json
from collections import Counter
from decimal import Decimal
from fractions import Fraction

from r132 import feed
from r132.results.sol_4.run import FAMILIES, PRIORS

PROTOCOL = "7d93ab2242e6f372053a48e3a66dea9647671e64"
MASKED = "WITHHELD"
UNKNOWN = "UNKNOWN"
STAGES = ("ALL", *PRIORS)
COUNTS = (
    "attempted", "ok", "stopped", "active", "all_known", "any_purchase", "all_buy",
    "targets", "priced", "missing", "positive", "zero", "compared", "compared_targets",
    "compared_priced", "reduced", "lost_all", "first_touches", "integer_touches",
)


def _decimal(value, digits):
    ratio = Fraction(value)
    return f"{Decimal(ratio.numerator) / Decimal(ratio.denominator):.{digits}f}"


def _divide(top, bottom, *, scale=1, digits=6, mask=False):
    if not bottom:
        return UNKNOWN
    if mask:
        return MASKED
    return _decimal(Fraction(top) * scale / Fraction(bottom), digits)


def _pct(top, bottom, *, mask=False):
    return _divide(top, bottom, scale=100, mask=mask)


def _text(number, digits=2):
    if number is None or number in (MASKED, UNKNOWN):
        return number or UNKNOWN
    return _decimal(number, digits).replace(".", ",")


def _group(totals, book, prior, bp):
    if prior != "ALL":
        return totals.get((book, prior, bp), Counter())
    combined = Counter()
    for part in (*PRIORS, UNKNOWN):
        combined.update(totals.get((book, part, bp), {}))
    return combined


def availability(study, book):
    """Проверить переходы между опубликованными ставками во всех атомах входа"""
    pending = {(prior, family): set() for prior in PRIORS for family in FAMILIES}
    basis_count = {"notional": "positive", "changed_budget": "reduced", "zero_budget": "zero"}
    result = {}
    for bp in feed.BPS:
        scopes = [_group(study.totals, book, prior, bp) for prior in PRIORS]
        flags = {}
        for family in FAMILIES:
            for prior in PRIORS:
                pending[prior, family].update(study.transitions.get((book, prior, bp, family), ()))
            blocked = any(
                len(pending[prior, family]) == 1 for prior in PRIORS
            ) or any(
                row[basis_count[family]] == 1 or row["stopped"] or row["compared"] != row["ok"]
                for row in scopes
            )
            flags[family] = blocked or bool(study.totals.get((book, UNKNOWN, bp), {}).get("stopped"))
            if not flags[family]:
                for prior in PRIORS:
                    pending[prior, family].clear()
        flags["missing_budget"] = any(row["missing"] == 1 for row in scopes)
        result[bp] = flags
    return result


def _metrics(study):
    result = []
    for book in feed.BOOKS:
        gates = availability(study, book)
        for bp in feed.BPS:
            mask = gates[bp]
            for prior in STAGES:
                row = _group(study.totals, book, prior, bp)
                notional = mask["notional"] or mask["missing_budget"]
                changed_budget = mask["changed_budget"]
                zero_budget = mask["zero_budget"]
                record = {
                    "book": book, "bp": bp, "price_shift_pct": _decimal(Fraction(bp, 100), 2),
                    "prior": prior, **{key: row[key] for key in COUNTS},
                    "pct_changed_of_known_count": _pct(row["reduced"], row["compared_priced"]),
                    "pct_changed_of_all_targets_count": _pct(row["reduced"], row["compared_targets"]),
                    "pct_changed_of_known_budget": _pct(row["reduced_budget"], row["compared_priced_usd"], mask=changed_budget),
                    "pct_changed_of_all_target_budget": _pct(row["reduced_budget"], row["compared_targets_usd"], mask=changed_budget),
                    "pct_missing_of_all_target_budget": _pct(row["missing_budget"], row["assigned"], mask=mask["missing_budget"]),
                    "pct_rounding_of_all_target_budget": _pct(row["rounding"], row["assigned"], mask=notional),
                    "pct_nominal_of_all_target_budget": _pct(row["nominal"], row["assigned"], mask=notional),
                    "pct_commission_of_all_target_budget": _pct(row["commission"], row["assigned"], mask=notional),
                    "pct_zero_of_all_target_budget": _pct(row["zero_budget"], row["assigned"], mask=zero_budget or mask["missing_budget"]),
                    "pct_zero_of_known_budget": _pct(row["zero_budget"], row["known_assigned"], mask=zero_budget or mask["missing_budget"]),
                    "pct_cash_of_nav": _pct(row["cash"], row["nav"]),
                    "pct_reserve_of_nav": _pct(row["reserve"], row["nav"], mask=notional),
                    "pct_slices_any_purchase": _pct(row["any_purchase"], row["ok"]),
                    "pct_slices_all_goals_buy": _pct(row["all_buy"], row["ok"]),
                    "pct_active_slices_all_goals_buy": _pct(row["all_buy"], row["active"]),
                    "mean_nav_usd": _divide(row["nav"], row["ok"], digits=2),
                    "mean_assigned_usd": _divide(row["assigned"], row["ok"], digits=2),
                    "mean_missing_usd": _divide(row["missing_budget"], row["ok"], digits=2, mask=mask["missing_budget"]),
                    "mean_zero_budget_usd": _divide(row["zero_budget"], row["ok"], digits=2, mask=zero_budget),
                    "mean_rounding_usd": _divide(row["rounding"], row["ok"], digits=2, mask=notional),
                    "mean_nominal_usd": _divide(row["nominal"], row["ok"], digits=2, mask=notional),
                    "mean_commission_usd": _divide(row["commission"], row["ok"], digits=2, mask=notional),
                    "mean_reserve_usd": _divide(row["reserve"], row["ok"], digits=2, mask=notional),
                    "mean_slippage_on_current_lots_usd": _divide(row["uplift"], row["ok"], digits=2, mask=notional),
                    "mean_removed_at_base_price_usd": _divide(row["removed_nominal"], row["compared"], digits=2, mask=notional),
                    "mean_net_nominal_delta_usd": _divide(row["net_nominal_delta"], row["compared"], digits=2, mask=notional),
                }
                result.append(record)
    return result


def _thresholds(study):
    output = []
    for book in feed.BOOKS:
        for prior in STAGES:
            baselines = PRIORS if prior == "ALL" else (prior,)
            for index, bp in enumerate((*feed.BPS[1:], None)):
                label = str(bp) if bp is not None else "ABOVE_GRID"
                output.append({
                    "book": book, "prior": prior, "bucket": label,
                    "lower_bp_inclusive": feed.BPS[index],
                    "upper_bp_exclusive": bp,
                    "positions": sum(study.thresholds[book, tag, label] for tag in baselines),
                })
    return output


def _csv(output, name, rows, fields=None):
    columns = tuple(rows[0]) if fields is None else fields
    with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, columns, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: value if value is not None else UNKNOWN for key, value in row.items()})


def _chapter(output, all_rows, checks, first, touches, all_slices):
    books = {book: {r["bp"]: r for r in all_rows if r["book"] == book and r["prior"] == "ALL"} for book in feed.BOOKS}
    effects = "\n".join(
        f"| {book} | {first[book] if first[book] is not None else UNKNOWN} | "
        f"{rows[1]['reduced']} | {rows[100]['reduced']} | "
        f"{_text(rows[100]['pct_changed_of_known_count'])} | "
        f"{_text(rows[100]['pct_changed_of_all_targets_count'])} | "
        f"{_text(rows[100]['pct_changed_of_known_budget'])} | "
        f"{_text(rows[100]['pct_changed_of_all_target_budget'])} |"
        for book, rows in books.items()
    )
    affordability = "\n".join(
        f"| {book} | {rows[0]['zero']} | {rows[100]['zero']} | "
        f"{_text(rows[100]['pct_zero_of_all_target_budget'], 4)} | "
        f"{rows[0]['all_buy']} из {rows[0]['ok']} | {rows[100]['all_buy']} из {rows[100]['ok']} |"
        for book, rows in books.items()
    )
    financial = "\n".join(
        f"| {book} | {_text(rows[100]['pct_missing_of_all_target_budget'])} | "
        f"{_text(rows[100]['pct_rounding_of_all_target_budget'])} | "
        f"{_text(rows[100]['pct_nominal_of_all_target_budget'])} | "
        f"{_text(rows[100]['mean_commission_usd'])} | {_text(rows[100]['mean_reserve_usd'])} |"
        for book, rows in books.items()
    )
    regimes = "\n".join(
        f"| {r['book']} | {r['prior']} | {r['ok']} | {r['reduced']} | "
        f"{_text(r['pct_changed_of_all_target_budget'])} | {r['all_buy']} |"
        for r in all_rows if r["bp"] == 100 and r["prior"] != "ALL"
    )
    e = books["E"][100]
    lost_at_max = sum(rows[100]["lost_all"] for rows in books.values())
    any_at_max = sum(rows[100]["any_purchase"] for rows in books.values())
    all_at_max = sum(rows[100]["all_buy"] for rows in books.values())
    max_cases = sum(rows[100]["ok"] for rows in books.values())
    total = f"{all_slices:,}".replace(",", " ")
    section = f"""# Когда удорожание цены меняет целое количество

На четырех сохраненных наборах целей за 137 сигналов отведено {total} независимых срезов. Для каждой политики оставлены собственный входящий капитал R131 и ее исходная цель.
Заданное удорожание - 0, 1, 5, 10, 25, 50 или 100 б.п. от цены покупки. Это от 0 до 1% от условной цены первой сессии. Начальные акции и выручка от продажи равны нулю для каждого среза.
Нулевая ставка совпала с опубликованным контролем количества, пропусков и статуса входа R131 в {checks['matched']} из {checks['expected']} случаев

При бюджете B и цене P исходное количество q0 равно целой части B/P. Если q0 положительно, первый порог равен B/(P q0) - 1 в долях цены.
При касании q0 сохраняется. Строгое превышение уменьшает количество. Например, при бюджете 10,005 USD и цене 10 USD одна акция сохраняется при 5 б.п. и исчезает при 10 б.п.
На закрепленной сетке число касаний первого порога по четырем политикам равно {touches}. Количества проверены прямым расчетом с повышенной ценой

| Политика | Первая ставка с сокращением, б.п. | Целей при 1 б.п. | Целей при 100 б.п. | % от числа с ценой | % от всех положительных целей | % бюджета с ценой | % всего назначенного бюджета |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{effects}

Последние четыре столбца относятся к 100 б.п. Бюджетные доли взвешены по назначенным USD исходного среза. При неизвестной цене капитал входит в общий знаменатель и сохраняется отдельно

| Политика | С известной ценой и 0 акций при 0 б.п. | То же при 100 б.п. | % всего целевого бюджета у нулевого количества при 100 б.п. | Все цели куплены при 0 б.п. | Все цели куплены при 100 б.п. |
| --- | ---: | ---: | ---: | ---: | ---: |
{affordability}

При 100 б.п. переход к нулю затронул {lost_at_max} из исходно положительных покупок. Хотя бы одна покупка есть в {any_at_max} из {max_cases} расчетов на этой ставке.
Все положительные цели дают хотя бы одну акцию в {all_at_max} из {max_cases} расчетов. Дата без цели в этот числитель не входит.
Нулевое количество по известной цене означает, что выделенный бюджет ниже стоимости одной акции. Пропущенная цена требует отдельной проверки

| При 100 б.п. | Бюджет без цены, % целей | Округление, % целей | Номинал, % целей | Средняя комиссия, USD | Средний свободный остаток, USD |
| --- | ---: | ---: | ---: | ---: | ---: |
{financial}

Комиссия в 3 б.п. считается с удорожавшего номинала целых покупок. Свободный остаток складывается из исходной кассы и округления за вычетом комиссии.
У E при 100 б.п. средняя уступка на действительно рассчитанных количествах равна {_text(e['mean_slippage_on_current_lots_usd'])} USD, а снятый номинал по исходной цене равен {_text(e['mean_removed_at_base_price_usd'])} USD.
Их разность дает изменение номинального платежа E на {_text(e['mean_net_nominal_delta_usd'])} USD. Для H изменение платежа равно {_text(books['H'][100]['mean_net_nominal_delta_usd'])} USD.
При 100 б.п. у B количество равно нулю по {books['B'][100]['zero']} известным ценам. На эти цели приходится {_text(books['B'][100]['pct_zero_of_all_target_budget'], 4)}% назначенного бюджета.
Доля B без цены составляет {_text(books['B'][100]['pct_missing_of_all_target_budget'])}%. Бюджет без цены в оплату не поступает

| Политика | Вход | Срезов | Сокращенных целей при 100 б.п. | % всего назначенного бюджета | Все цели куплены |
| --- | --- | ---: | ---: | ---: | ---: |
{regimes}

STRICT и FLAT описывают разные группы дат и входящих капиталов сохраненного счета. Таблица измеряет чувствительность внутри этих групп на тех же целях.
WITHHELD в денежной сводке означает, что разность раскрыла бы единичное назначение. Счетчики сохраняются.
Условная цена назначения дает порог арифметики, а фактическое исполнение, выручка и глубина стакана остаются UNKNOWN. Связный счет с целыми акциями сохраняет STOP
"""
    (output / "section.md").write_text(section, encoding="utf-8")


def publish(output, study, checks):
    metrics = _metrics(study)
    thresholds = _thresholds(study)
    first = {
        book: next((row["bp"] for row in metrics if row["book"] == book and row["prior"] == "ALL" and row["reduced"]), None)
        for book in feed.BOOKS
    }
    touches = sum(row["first_touches"] for row in metrics if row["prior"] == "ALL")
    summary = {
        "role": "sol_4", "scope": "US_DEVELOPMENT_ARCHIVE", "protocol_commit": PROTOCOL,
        "reference_r131": "f2266043dcfbf99beb201f0e2f02cfe438b004a5",
        "first_signal": study.orders[0]["day"], "last_signal": study.orders[-1]["day"],
        "last_end": feed.END, "order_slices": len(study.orders),
        "price_shifts_bp": feed.BPS, "r131_control": checks,
        "stop_counts": dict(Counter(row["reason"] for row in study.stops)),
        "first_tested_reduction_bp": first, "first_threshold_touches_all": touches,
        "status": {
            "actual_execution_and_depth": "UNKNOWN", "funds_with_unknown_price": "UNKNOWN",
            "whole_share_account_and_trading": "STOP",
            "r131_matching": "OK" if checks["matched"] == checks["expected"] else "STOP",
        },
        "key_rates": [row for row in metrics if row["bp"] in (0, 1, 100) and row["prior"] == "ALL"],
    }
    for name, rows in (("orders", study.orders), ("dates", study.dates), ("metrics", metrics), ("thresholds", thresholds)):
        _csv(output, name, rows)
    _csv(output, "stops", study.stops, ("day", "book", "bp", "prior", "reason"))
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    _chapter(output, metrics, checks, first, touches, len(study.orders))
