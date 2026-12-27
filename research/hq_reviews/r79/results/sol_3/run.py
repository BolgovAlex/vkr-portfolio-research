"""Совместимость изменений открытых прав трех книг с одним начислением."""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path


BASE_SHA = "667befc6b4d16ecb31bdf8b2c286aa98ed4b2824"
R79 = Path("research/hq_reviews/r79")
DAILY = Path("research/hq_reviews/r70/archive/daily.csv")
SESSIONS = R79 / "shared/sessions.csv"
HOLDINGS = R79 / "shared/holdings.csv"
MODELS = ("H", "B", "M")
YEARS = {"2019": 253, "2020": 254, "2021": 253}
PHASES = ("pre", "post")
NEGATIVE_REASON = "NEGATIVE_AMOUNT_CHANGE"
COUNT_REASON = "COUNT_CHANGE_OUTSIDE_0_1"
UNHELD_REASON = "AMOUNT_CHANGE_WITHOUT_COUNT_INCREASE"
SUPPORT_REASON = "NO_MATCHING_HOLDING_PATTERN"
RATE_REASON = "NO_COMMON_RATE"
MODEL_REASONS = (COUNT_REASON, NEGATIVE_REASON, UNHELD_REASON, SUPPORT_REASON, RATE_REASON)


class InputStop(ValueError):
    def __init__(self, source, key, reason):
        super().__init__(f"{source}:{key}:{reason}")
        self.issue = {"status": "STOP", "source": source, "key": key, "reason": reason, "dependent_status": "UNKNOWN"}


@dataclass(frozen=True)
class Close:
    count: int | None
    amount: Fraction | None
    positions: int


@dataclass(frozen=True)
class Session:
    positions: int
    has_fills: bool


@dataclass(frozen=True)
class Holding:
    pre: tuple[int, int, int]
    post: tuple[int, int, int]


def read_csv(root, path, pinned, hashes):
    name = path.as_posix()
    try:
        raw = (root / path).read_bytes()
    except FileNotFoundError:
        raise InputStop("ledger.sha256", name, "REQUIRED_INPUT_MISSING") from None
    digest = sha256(raw).hexdigest()
    if digest != pinned.get(name):
        raise InputStop("ledger.sha256", name, "HASH_MISMATCH")
    hashes[name] = digest
    return csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""))


def record_key(row, source):
    year, day = row["year"], row["date"]
    try:
        valid = date.fromisoformat(day).isoformat() == day
    except (ValueError, TypeError):
        valid = False
    if year not in YEARS or not valid:
        raise InputStop(source, f"{year}/{day}", "INVALID_YEAR_OR_SESSION")
    return year, day


def put(mapping, key, value, source):
    if key in mapping:
        raise InputStop(source, "/".join(key), "DUPLICATE_KEY")
    mapping[key] = value


def nonnegative(text, converter, source, key, allow_missing=False):
    if text == "" and allow_missing:
        return None
    try:
        value = converter(text)
    except (ValueError, ZeroDivisionError, TypeError):
        raise InputStop(source, key, "INVALID_NUMBER") from None
    if value < 0:
        raise InputStop(source, key, "NEGATIVE_LEVEL_OR_QUANTITY")
    return value


def read_tables(root):
    manifest_path = R79 / "ledger.sha256"
    try:
        raw = (root / manifest_path).read_bytes()
    except FileNotFoundError:
        raise InputStop("ledger.sha256", manifest_path.as_posix(), "REQUIRED_INPUT_MISSING") from None
    pinned = {}
    for line in raw.decode("utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        pinned[name] = digest
    hashes = {manifest_path.as_posix(): sha256(raw).hexdigest()}

    def rows(path):
        return read_csv(root, path, pinned, hashes)

    sessions, closes, holdings = {}, {}, {}
    for row in rows(SESSIONS):
        year, day = record_key(row, "sessions")
        model = row["model"]
        key = (year, day, model)
        if model not in MODELS or row["has_fills"] not in ("0", "1"):
            raise InputStop("sessions", "/".join(key), "INVALID_MODEL_OR_FILL_FLAG")
        size = nonnegative(row["positions"], int, "sessions", "/".join(key))
        put(sessions, key, Session(size, row["has_fills"] == "1"), "sessions")
    for row in rows(DAILY):
        year, day = record_key(row, "daily")
        model = row["model"]
        key = (year, day, model)
        name = "/".join(key)
        if model not in MODELS:
            raise InputStop("daily", name, "INVALID_MODEL")
        close = Close(
            nonnegative(row["receivable_count"], int, "daily", name, allow_missing=True),
            nonnegative(row["dividend_receivables_usd"], Fraction, "daily", name, allow_missing=True),
            nonnegative(row["position_count"], int, "daily", name),
        )
        put(closes, key, close, "daily")
    for row in rows(HOLDINGS):
        year, day = record_key(row, "holdings")
        security = row["security_id"]
        key = f"{year}/{day}/{security}"
        if not security:
            raise InputStop("holdings", key, "MISSING_SECURITY")
        vectors = tuple(
            tuple(nonnegative(row[f"{phase}_{model}"], int, "holdings", key) for model in MODELS)
            for phase in PHASES
        )
        if not any(value > 0 for vector in vectors for value in vector):
            raise InputStop("holdings", key, "EMPTY_UNION_ROW")
        daily_holdings = holdings.setdefault((year, day), {})
        if security in daily_holdings:
            raise InputStop("holdings", key, "DUPLICATE_KEY")
        daily_holdings[security] = Holding(*vectors)
    return sessions, closes, holdings, {"base_commit": BASE_SHA, "sha256": hashes}


def calendar_for(sessions, closes):
    extra = sorted(closes.keys() - sessions.keys())
    missing = sorted(sessions.keys() - closes.keys())
    if extra or missing:
        differing = min(extra + missing)
        reason = "DAILY_DATE_MISSING" if differing in missing else "DATE_OUTSIDE_SHARED_CALENDAR"
        raise InputStop("daily", "/".join(differing), reason)

    calendar = {}
    for year, expected in YEARS.items():
        by_model = {
            model: {key[1] for key in sessions if key[0] == year and key[2] == model}
            for model in MODELS
        }
        reference = by_model[MODELS[0]]
        for model, dates in by_model.items():
            differing = sorted(dates ^ reference)
            if differing:
                raise InputStop("sessions", f"{year}/{differing[0]}/{model}", "NONALIGNED_MODELS")
        dates = sorted(reference)
        if (
            len(dates) != expected or not dates
            or dates[0] != f"{int(year) - 1}-12-31" or dates[-1] != f"{year}-12-31"
        ):
            raise InputStop("sessions", year, "INCOMPLETE_OR_WRONG_START_BOUNDARIES")
        calendar[year] = dates
    return calendar


def phase_vectors(day_holdings, phase):
    return {security: getattr(holding, phase) for security, holding in day_holdings.items()}


def positive_vectors(vectors):
    return {security: shares for security, shares in vectors.items() if any(shares)}


def verify_holdings(calendar, sessions, closes, holdings):
    allowed = {(year, day) for year, dates in calendar.items() for day in dates}
    extra = sorted(holdings.keys() - allowed)
    if extra:
        raise InputStop("holdings", "/".join(extra[0]), "DATE_OUTSIDE_SHARED_CALENDAR")

    breaks = {}
    for year, dates in calendar.items():
        previous = {}
        for day in dates:
            current = holdings.get((year, day), {})
            before = positive_vectors(phase_vectors(current, "pre"))
            after = positive_vectors(phase_vectors(current, "post"))
            reason = None
            if before != previous:
                reason = "PRE_DIFFERS_FROM_PREVIOUS_POST"
            else:
                for i, model in enumerate(MODELS):
                    key = (year, day, model)
                    count = sum(shares[i] > 0 for shares in after.values())
                    if count != closes[key].positions or count != sessions[key].positions:
                        reason = f"POSITION_COUNT_DISAGREES:{model}"
                        break
                    if not sessions[key].has_fills and any(item.pre[i] != item.post[i] for item in current.values()):
                        reason = f"HOLDING_CHANGE_WITHOUT_FILL:{model}"
                        break
            if reason:
                issue = InputStop("holdings", f"{year}/{day}", reason).issue
                breaks[year] = {**issue, "from_date": day}
                break
            previous = after
    return breaks


def difference(old, new):
    return None if old is None or new is None else new - old


def make_transition(year, prior, day, sessions, closes, day_holdings):
    counts, amounts, row = [], [], {"year": year, "previous_date": prior, "date": day}
    for model in MODELS:
        before, after = closes[year, prior, model], closes[year, day, model]
        count_delta, amount_delta = difference(before.count, after.count), difference(before.amount, after.amount)
        counts.append(count_delta)
        amounts.append(amount_delta)
        row.update({
            f"{model}_count_before": before.count, f"{model}_count_after": after.count,
            f"{model}_count_change": count_delta, f"{model}_rights_before_usd": before.amount,
            f"{model}_rights_after_usd": after.amount, f"{model}_rights_change_usd": amount_delta,
            f"{model}_has_fills": sessions[year, day, model].has_fills,
        })
    tested = any(change is not None and change > 0 for change in counts)
    row["growth_selection"] = "GROWTH" if tested else "UNKNOWN" if None in counts else "NO_GROWTH"
    row["at_least_one_fill"] = any(row[f"{model}_has_fills"] for model in MODELS)
    row["quantity_changed"] = any(item.pre != item.post for item in day_holdings.values())
    return row, tuple(counts), tuple(amounts)


def evaluation(classification, status, reason, candidates=(), supports=(), examined=None, failing=()):
    if not candidates:
        rate_kind = "NONE" if classification == "INCOMPATIBLE" else "UNKNOWN"
    else:
        rate_kind = "ZERO" if candidates[0]["rate_usd_per_share"] == 0 else "POSITIVE"
    return {
        "classification": classification, "status": status, "reason": reason, "rate_kind": rate_kind,
        "candidates": candidates, "supports": supports, "examined": examined, "failing_models": failing,
    }


def identify(counts, amounts, shares_by_security):
    """Перебирает полный регистр на одной дате, сохраняя точную ставку."""
    bad_count = tuple(model for model, change in zip(MODELS, counts) if change is not None and change not in (0, 1))
    negative = tuple(model for model, change in zip(MODELS, amounts) if change is not None and change < 0)
    amount_with_no_count = tuple(
        model for model, count, amount in zip(MODELS, counts, amounts) if count == 0 and amount not in (None, 0)
    )
    for reason, models in ((COUNT_REASON, bad_count), (NEGATIVE_REASON, negative), (UNHELD_REASON, amount_with_no_count)):
        if models:
            return evaluation("INCOMPATIBLE", "STOP", reason, failing=models)
    if None in counts or None in amounts:
        return evaluation("UNKNOWN", "UNKNOWN", "MISSING_COUNT_OR_BALANCE")
    if not any(counts):
        raise ValueError("identify is restricted to sessions with a count increase")

    candidates, supports = [], []
    for security, shares in sorted(shares_by_security.items()):
        if tuple(int(q > 0) for q in shares) != counts:
            continue
        implied = tuple(Fraction(amount, q) if q > 0 else None for amount, q in zip(amounts, shares))
        rates = {rate for rate in implied if rate is not None}
        supports.append({"security_id": security, "shares": shares, "implied_rates_usd_per_share": implied})
        if len(rates) == 1:
            candidates.append({"security_id": security, "shares": shares, "rate_usd_per_share": rates.pop()})

    if not candidates:
        return evaluation(
            "INCOMPATIBLE", "STOP", RATE_REASON if supports else SUPPORT_REASON,
            supports=supports, examined=len(shares_by_security),
        )
    if len(candidates) == 1:
        return evaluation("UNIQUE", "OK", "UNIQUE_UNDER_ASSUMPTIONS", candidates, supports, len(shares_by_security))
    return evaluation(
        "AMBIGUOUS", "UNKNOWN", "MULTIPLE_SECURITY_RATE_PAIRS", candidates, supports, len(shares_by_security),
    )


def candidate_index(result):
    return {(row["security_id"], row["rate_usd_per_share"]): row for row in result["candidates"]}


def order_differences(before, after, day_holdings):
    if any(entry["classification"] == "UNKNOWN" for entry in (before, after)):
        return None
    pre, post = candidate_index(before), candidate_index(after)
    differences = []
    for kind, keys in (("LOST", pre.keys() - post.keys()), ("GAINED", post.keys() - pre.keys())):
        for security, rate in sorted(keys):
            shares = day_holdings[security]
            differences.append({
                "effect": kind, "security_id": security, "rate_usd_per_share": rate,
                **{f"{phase}_{m}": getattr(shares, phase)[i] for phase in PHASES for i, m in enumerate(MODELS)},
            })
    return differences


def analyze(sessions, closes, holdings):
    calendar = calendar_for(sessions, closes)
    breaks = verify_holdings(calendar, sessions, closes, holdings)
    transitions, tests, changes = [], [], []
    for year, dates in calendar.items():
        for prior, day in zip(dates, dates[1:]):
            held = holdings.get((year, day), {})
            transition, counts, amounts = make_transition(year, prior, day, sessions, closes, held)
            block = breaks.get(year)
            if block and day >= block["from_date"]:
                transition["quantity_changed"] = None
            transitions.append(transition)
            if transition["growth_selection"] == "NO_GROWTH":
                continue

            if transition["growth_selection"] == "UNKNOWN":
                pre = post = evaluation("UNKNOWN", "UNKNOWN", "COUNT_GROWTH_UNOBSERVED")
            elif block and day >= block["from_date"]:
                pre = post = evaluation("UNKNOWN", "UNKNOWN", f"HOLDINGS_STOP:{block['key']}")
            else:
                pre = identify(counts, amounts, phase_vectors(held, "pre"))
                post = identify(counts, amounts, phase_vectors(held, "post"))

            effects = order_differences(pre, post, held)
            if effects is not None:
                changes.extend({**effect, "year": year, "previous_date": prior, "date": day} for effect in effects)
            tests.append({
                "year": year, "previous_date": prior, "date": day, "count_change": counts, "amount_change_usd": amounts,
                "growth_selection": transition["growth_selection"], "at_least_one_fill": transition["at_least_one_fill"],
                "quantity_changed": transition["quantity_changed"],
                "registry_securities": len(held) if not block or day < block["from_date"] else None,
                "pre": pre, "post": post, "candidate_sets_changed": None if effects is None else bool(effects),
            })
    return transitions, tests, changes, list(breaks.values())


def phase_counts(tests, phase):
    group = [test[phase] for test in tests]
    classes = Counter((item["classification"], item["rate_kind"]) for item in group)
    causes = Counter(item["reason"] for item in group)
    return {
        "unique_positive": classes["UNIQUE", "POSITIVE"], "unique_zero": classes["UNIQUE", "ZERO"],
        "ambiguous_positive": classes["AMBIGUOUS", "POSITIVE"], "ambiguous_zero": classes["AMBIGUOUS", "ZERO"],
        "incompatible": classes["INCOMPATIBLE", "NONE"], "unknown": classes["UNKNOWN", "UNKNOWN"],
        "incompatibility_reasons": {reason: causes[reason] for reason in MODEL_REASONS},
        "candidate_security_rate_pairs": sum(len(item["candidates"]) for item in group),
        "largest_candidate_set": max((len(item["candidates"]) for item in group), default=0),
    }


def count_group(transitions, tests):
    growth = [row for row in tests if row["growth_selection"] == "GROWTH"]
    return {
        "adjacent_transitions": len(transitions), "dates_with_count_growth": len(growth),
        "count_growth_unknown": sum(row["growth_selection"] == "UNKNOWN" for row in transitions),
        "dates_with_fills_all": sum(row["at_least_one_fill"] for row in transitions),
        "growth_dates_with_fills": sum(row["at_least_one_fill"] for row in growth),
        "growth_dates_with_changed_holdings": sum(row["quantity_changed"] is True for row in growth),
        "growth_dates_with_all_zero_amount_changes": sum(all(amount == 0 for amount in row["amount_change_usd"]) for row in growth),
        "growth_dates_with_zero_amount_where_count_grew": sum(
            any(count is not None and count > 0 and amount == 0 for count, amount in zip(row["count_change"], row["amount_change_usd"]))
            for row in growth
        ),
        "growth_dates_with_changed_candidate_pairs": sum(row["candidate_sets_changed"] is True for row in growth),
        "timing_comparison_unknown": sum(row["candidate_sets_changed"] is None for row in growth),
        **{phase: phase_counts(growth, phase) for phase in PHASES},
    }


def witness_selection(tests):
    unique = [row for row in tests if row["pre"]["classification"] == "UNIQUE"]
    ambiguous = [row for row in tests if row["pre"]["classification"] == "AMBIGUOUS"]
    return {
        "unique_positive": next(
            (row for row in unique if row["pre"]["rate_kind"] == "POSITIVE" and row["count_change"] == (1, 1, 1)),
            next((row for row in unique if row["pre"]["rate_kind"] == "POSITIVE"), None),
        ),
        "unique_zero": next((row for row in unique if row["pre"]["rate_kind"] == "ZERO"), None),
        "ambiguous_positive": min(
            (row for row in ambiguous if row["pre"]["rate_kind"] == "POSITIVE"),
            key=lambda row: (len(row["pre"]["candidates"]), row["year"], row["date"]), default=None,
        ),
        "ambiguous_zero": next((row for row in ambiguous if row["pre"]["rate_kind"] == "ZERO"), None),
        "incompatible": {
            reason: next((row for row in tests if row["pre"]["reason"] == reason), None) for reason in MODEL_REASONS
        },
    }


def summarize(transitions, tests, changes, issues):
    stopped_calendar = not transitions and bool(issues)
    years = {
        year: count_group(
            [row for row in transitions if row["year"] == year], [row for row in tests if row["year"] == year],
        )
        for year in YEARS
    }
    return {
        "base_commit": BASE_SHA, "scope": "US_ARCHIVED_DEVELOPMENT_STARTS",
        "model_order": MODELS,
        "analysis_status": "STOP" if issues else "OK",
        "calendar_status": "UNKNOWN" if stopped_calendar else "OK",
        "by_year": {} if stopped_calendar else years,
        "total": None if stopped_calendar else count_group(transitions, tests),
        "input_stops": issues, "changed_candidate_pairs": changes,
        "representatives": witness_selection(tests),
        "event_identity_real": "UNKNOWN", "payout_occurrence": "UNKNOWN",
        "actual_payment_date": "UNKNOWN", "actual_spendability": "UNKNOWN",
    }


def number(value, digits=4):
    return "UNKNOWN" if value is None else format(Fraction(value), f".{digits}f").replace(".", ",")


def vector(values, format_value=str):
    return "(" + ", ".join(format_value(x) for x in values) + ")"


def md_row(fields):
    return "| " + " | ".join(map(str, fields)) + " |"


def timing_conclusion(total):
    if total["timing_comparison_unknown"]:
        return "Часть сравнений порядка событий UNKNOWN. Указаны только изменения, видимые в проверенной части"
    if total["growth_dates_with_changed_holdings"] == 0 and total["growth_dates_with_fills"] == 0:
        return ("В этом архиве даты роста счетчиков и даты исполнений не пересеклись. "
                "Остатки до и после сделок на всех проверенных датах роста совпали, поэтому множество пар сохранилось")
    return "Изменения множества пар и соответствующие количества показаны в таблице order_effects.csv"


def section(result):
    total = result["total"]
    if total is None:
        source = result["input_stops"][0]
        return "\n".join([
            "## Совместимость изменений открытых прав",
            "",
            f"Расчет остановлен на {source['key']}. Код {source['reason']}, зависимые сравнения UNKNOWN",
            "",
        ])
    groups = [*result["by_year"].items(), ("Всего", total)]
    counts = [
        md_row([
            label, row["adjacent_transitions"], row["dates_with_count_growth"],
            row["pre"]["unique_positive"], row["pre"]["unique_zero"],
            row["pre"]["ambiguous_positive"], row["pre"]["ambiguous_zero"], row["pre"]["incompatible"],
            row["pre"]["unknown"],
        ])
        for label, row in groups
    ]
    causes = {
        COUNT_REASON: "Изменение счетчика вне 0 или 1",
        NEGATIVE_REASON: "Отрицательное изменение суммы",
        UNHELD_REASON: "Сумма изменилась при неизменном счетчике",
        SUPPORT_REASON: "Подходящего набора держателей нет",
        RATE_REASON: "Позиции подходят по счетчикам, общей ставки нет",
    }
    representatives = result["representatives"]
    contrary = []
    for reason in MODEL_REASONS:
        witness = representatives["incompatible"][reason]
        if witness is not None:
            contrary.append(md_row([
                causes[reason], total["pre"]["incompatibility_reasons"][reason], witness["date"],
                vector(witness["count_change"]), vector(witness["amount_change_usd"], number),
            ]))

    examples = []
    for name in ("unique_positive", "unique_zero", "ambiguous_positive", "ambiguous_zero"):
        witness = representatives[name]
        if witness is None:
            continue
        description = "Единственная пара" if name.startswith("unique") else "Все совместимые пары"
        for candidate in witness["pre"]["candidates"]:
            examples.append(md_row([
                witness["date"], description, vector(witness["count_change"]), vector(witness["amount_change_usd"], number),
                candidate["security_id"], vector(candidate["shares"]), str(candidate["rate_usd_per_share"]),
            ]))
    unique_detail = ""
    unique = representatives["unique_positive"]
    if unique is not None:
        candidate = unique["pre"]["candidates"][0]
        rate = candidate["rate_usd_per_share"]
        equalities = [
            f"{model} {shares} × {rate} = {number(amount)}"
            for model, shares, amount in zip(MODELS, candidate["shares"], unique["amount_change_usd"])
        ]
        unique_detail = f"На {unique['date']} одна ставка воспроизводит все три суммы в USD, {' и '.join(equalities)}"
    timing = [
        md_row([
            label, row["dates_with_fills_all"], row["growth_dates_with_fills"],
            row["growth_dates_with_changed_holdings"], row["growth_dates_with_changed_candidate_pairs"],
        ])
        for label, row in groups
    ]

    return "\n".join([
        "## Что можно установить об открытых правах из трех архивных счетов",
        "",
        "На трех отдельных американских стартах 2019-2021 сопоставлены изменения суммы и числа открытых прав между "
        "одними и теми же соседними закрытиями H, B и M. Начальная оценка каждого старта служит левой границей первого перехода. "
        "Переходов между стартами нет",
        "",
        "### Условия одного начисления",
        "",
        "Пусть $n_m$ и $D_m$ - число и сумма открытых прав книги $m$, $q_{m,j}$ - количество акций выпуска $j$ "
        "до сделок дня. При одном начислении по выпуску $j$ без погашений и других изменений должно выполняться",
        "",
        r"$$\Delta n_m=\mathbf{1}\{q_{m,j}>0\},\qquad \Delta D_m=q_{m,j}a,\qquad a\ge0.$$",
        "",
        "Перечисление полное в пределах условного регистра. Выпуск без акций во всех трех книгах "
        "не может дать наблюдаемый рост счетчика. Для каждого выпуска из объединения остатков проверяем "
        "точное совпадение множества держателей с единичными приростами счетчиков. В книге без акций сумма "
        "должна остаться прежней. Для выпуска, прошедшего этот отбор, хотя бы одно положительное количество "
        "однозначно задает ставку как отношение изменения суммы к количеству. Она должна совпасть у всех "
        "держателей. Дроби сравниваются до округления, нулевая ставка допустима",
        "",
        "| Старт | Переходы | Даты роста | Одна пара, ставка > 0 | Одна пара, ставка 0 | Несколько пар, ставки > 0 | Несколько пар, ставки 0 | Противоречие | Неизвестно |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        *counts,
        "",
        f"Число совместимых пар выпуск и ставка по всем датам роста равно {total['pre']['candidate_security_rate_pairs']}. "
        f"Дат, где в книге с ростом счетчика сумма осталась прежней, обнаружено "
        f"{total['growth_dates_with_zero_amount_where_count_grew']}. "
        "Правило отбора учитывает и такие случаи. Даты без роста счетчиков остались в таблице переходов, "
        "их события эта проверка не идентифицирует",
        "",
        "Векторы в порядке H, B, M. Изменения суммы указаны в USD, ставки в USD на акцию",
        "",
        "| Сессия | Тип | Изменение счетчиков | Изменение суммы, USD | Выпуск | Акции до торгов | Ставка |",
        "|---|---|---|---|---|---|---:|",
        *examples,
        "",
        unique_detail,
        "",
        "В неоднозначном примере одно и то же изменение суммы B получается с разными количествами и ставками. "
        "Арифметика определяет ставку при фиксированном выпуске, а выбор выпуска требует дополнительного свидетельства",
        "",
        "Причины несовместимости считаются по первому нарушенному условию. "
        "Сначала проверяются счетчики, потом знак суммы и нуль по книге без нового права, "
        "после этого позиции и единство ставки",
        "",
        "| Первое препятствие | Дат | Свидетельство | Изменение счетчиков | Изменение суммы, USD |",
        "|---|---:|---|---|---|",
        *contrary,
        "",
        "Противоречие отвергает модель одного начисления без других движений на эту дату. "
        "Разделить несколько начислений, погашения и другие изменения агрегаты не позволяют",
        "",
        "### Чувствительность к порядку сделок и начисления",
        "",
        "Тот же тест выполнен по конечным остаткам. Сравнивается полное множество пар из кода выпуска и точной ставки",
        "",
        "| Старт | Даты с исполнениями на всех переходах | Даты роста и исполнения | Даты роста с изменением количества за день | Даты смены множества пар |",
        "|---|---:|---:|---:|---:|",
        *timing,
        "",
        timing_conclusion(total),
        "",
        "Если в иной выборке сделка изменила остаток с нуля на положительный или обратно, изменится условие по счетчику. "
        "При изменении положительного количества могут измениться подразумеваемая ставка и совпадение ставок трех книг",
        "",
        "Для переноса на соседние годы нужен первичный датированный календарь с идентификатором выпуска и события, "
        "моментом возникновения права относительно сделок, правилами допуска позиции и суммой на акцию. "
        "Погашение и платеж требуют отдельных сумм, дат и записей по счету. "
        "Фактические начисления, выплаты и расходуемость из этих условных кандидатов остаются UNKNOWN",
        "",
    ])


BASE_FIELDS = ("year", "previous_date", "date")
TRANSITION_FIELDS = BASE_FIELDS + ("growth_selection", "at_least_one_fill", "quantity_changed") + tuple(
    f"{model}_{field}" for model in MODELS for field in (
        "count_before", "count_after", "count_change", "rights_before_usd", "rights_after_usd", "rights_change_usd", "has_fills",
    )
)
TEST_FIELDS = BASE_FIELDS + (
    "growth_selection", "at_least_one_fill", "quantity_changed", "registry_securities", "candidate_sets_changed",
) + tuple(f"{phase}_{field}" for phase in PHASES for field in (
    "classification", "status", "reason", "rate_kind", "examined", "support_count", "candidate_count", "failing_models",
))
CANDIDATE_FIELDS = BASE_FIELDS + ("phase", "classification", "security_id", "rate_usd_per_share", "shares_H", "shares_B", "shares_M")
EFFECT_FIELDS = BASE_FIELDS + ("effect", "security_id", "rate_usd_per_share") + tuple(
    f"{phase}_{model}" for phase in PHASES for model in MODELS
)


def compact_tests(tests):
    for test in tests:
        info = {field: test[field] for field in TEST_FIELDS if field in test}
        for phase in PHASES:
            item = test[phase]
            info.update({
                **{f"{phase}_{field}": item[field] for field in ("classification", "status", "reason", "rate_kind", "examined")},
                f"{phase}_support_count": len(item["supports"]) if item["examined"] is not None else None,
                f"{phase}_candidate_count": len(item["candidates"]) if item["classification"] != "UNKNOWN" else None,
                f"{phase}_failing_models": " ".join(item["failing_models"]),
            })
        yield info


def list_candidates(tests):
    for test in tests:
        for phase in PHASES:
            item = test[phase]
            for candidate in item["candidates"]:
                yield {
                    **{field: test[field] for field in BASE_FIELDS}, "phase": phase,
                    "classification": item["classification"], "security_id": candidate["security_id"],
                    "rate_usd_per_share": candidate["rate_usd_per_share"],
                    **dict(zip(("shares_H", "shares_B", "shares_M"), candidate["shares"])),
                }


def write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def encode_fraction(item):
    if isinstance(item, Fraction):
        return str(item)
    raise TypeError(type(item).__name__)


def write_json(path, value):
    body = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=encode_fraction)
    path.write_text(body + "\n", encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    versions = {"base_commit": BASE_SHA, "sha256": {}}
    try:
        sessions, closes, holdings, versions = read_tables(args.root)
        transitions, tests, changes, issues = analyze(sessions, closes, holdings)
    except InputStop as exc:
        transitions, tests, changes, issues = [], [], [], [exc.issue]
    result = summarize(transitions, tests, changes, issues)
    args.output.mkdir(parents=True, exist_ok=False)
    write_json(args.output / "input_versions.json", versions)
    write_json(args.output / "summary.json", result)
    write_csv(args.output / "transitions.csv", transitions, TRANSITION_FIELDS)
    write_csv(args.output / "identification.csv", compact_tests(tests), TEST_FIELDS)
    write_csv(args.output / "candidates.csv", list_candidates(tests), CANDIDATE_FIELDS)
    write_csv(args.output / "order_effects.csv", changes, EFFECT_FIELDS)
    (args.output / "section.md").write_text(section(result), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
