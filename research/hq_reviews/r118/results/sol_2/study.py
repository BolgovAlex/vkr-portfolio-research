"""Проверка готового регистра R79 на раздельных годовых книгах R70."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from math import gcd

from api import MISSING, exact, inspect_valuation, iso_date


MODELS = ("H", "B", "M")
YEARS = ("2019", "2020", "2021")
AMOUNTS = ("main_usd", "cta_usd")
UNIT_GAPS = {"OUTSIDE", "NO_MARK_ROW", "UNIT_UNKNOWN", "CARRY_AT_SEGMENT_START", "UNIT_CARRY_UNKNOWN"}


@dataclass
class Snapshot:
    source: dict
    positions: dict
    pre_count: int
    post_count: int
    status: str
    reason: str


def unique(rows, *fields):
    indexed = {}
    for row in rows:
        key = tuple(row[name] for name in fields)
        if key in indexed:
            raise ValueError(f"Дубликат {fields}: {key}")
        indexed[key] = row
    return indexed


def quantity(value) -> int | None:
    if value in MISSING:
        return None
    if type(value) not in (str, int) or int(value) < 0:
        raise ValueError(f"Некорректное количество: {value!r}")
    return int(value)


def study_date(day, year=None):
    iso_date(day)
    if day > "2021-12-31":
        raise ValueError(f"Дата за границей допуска: {day}")
    if year is not None and (year not in YEARS or
                             not (day[:4] == year or day == f"{int(year) - 1}-12-31")):
        raise ValueError(f"Дата вне годовой книги: {(year, day)}")
    return day


def phase_name(before, after):
    if before is None or after is None:
        return "UNKNOWN"
    if not before:
        return "ENTRY" if after else "ZERO"
    return "HELD" if after else "EXIT"


def check_snapshots(book_rows, position_rows):
    book_index = unique(book_rows, "year", "date", "model")
    pos_index = unique(position_rows, "year", "date", "issue")
    calendars = defaultdict(set)
    for year, day, model in book_index:
        if model not in MODELS:
            raise ValueError(f"Неизвестная книга: {model}")
        calendars[year].add(study_date(day, year))

    registry = defaultdict(dict)
    for (year, day, issue), row in pos_index.items():
        if day not in calendars[year]:
            raise ValueError(f"Строка регистра вне календаря: {(year, day, issue)}")
        sizes = tuple((quantity(row[f"pre_{model}"]), quantity(row[f"post_{model}"])) for model in MODELS)
        if all(pre == post == 0 for pre, post in sizes):
            raise ValueError(f"Пустая строка объединения остатков: {(year, day, issue)}")
        registry[year, day][issue] = sizes

    snapshots = {}
    for year in sorted(calendars):
        days = sorted(calendars[year])
        seed = f"{int(year) - 1}-12-31"
        for number, model in enumerate(MODELS):
            before_expected = {}
            chain_open = days[0] == seed
            for day in days:
                key = year, day, model
                source = book_index.get(key, {})
                located = {issue: sizes[number] for issue, sizes in registry[year, day].items()
                           if sizes[number] != (0, 0)}
                before = {issue: pre for issue, (pre, _) in located.items() if pre}
                after = {issue: post for issue, (_, post) in located.items() if post}

                status, reason = "OK", "READY"
                if not source:
                    status, reason = "UNKNOWN", "NO_BOOK_ROW"
                elif source["signal"] not in ("0", "1") or source["has_fills"] not in ("0", "1"):
                    raise ValueError(f"Некорректная фаза счета: {key}")
                elif any(pre is None or post is None for pre, post in located.values()):
                    status, reason = "UNKNOWN", "QUANTITY_UNKNOWN"
                elif quantity(source["position_count"]) is None:
                    status, reason = "UNKNOWN", "POSITION_COUNT_UNKNOWN"
                elif quantity(source["position_count"]) != len(after):
                    status, reason = "UNKNOWN", "POSITION_COUNT_MISMATCH"
                elif day == seed and (before or after):
                    status, reason = "STOP", "NONEMPTY_START"
                elif source["has_fills"] == "0" and before != after:
                    status, reason = "STOP", "CHANGE_WITHOUT_FILLS"
                elif not chain_open:
                    status, reason = "UNKNOWN", "UPSTREAM_COMPOSITION"
                elif before != before_expected:
                    status, reason = "STOP", "CARRY_MISMATCH"

                snapshots[key] = Snapshot(source, located, len(before), len(after), status, reason)
                chain_open = status == "OK"
                before_expected = after
    return snapshots


def conditional_dependencies(cases, snapshots):
    results = []
    for (issue, day), row in sorted(cases.items(), key=lambda item: (item[0][1], int(item[0][0]))):
        study_date(day)
        if (row["version"], row["phase"], row["direct_position_requirement"]) != ("R70", "POSITION_COMPOSITION", "UNKNOWN"):
            raise ValueError(f"Неподходящая фаза или статус R117: {(issue, day)}")
        if study_date(row["reason_date"]) > day:
            raise ValueError(f"Причина появится позже проверяемой даты: {(issue, day)}")
        listed = row["possible_books"].split("|")
        if len(set(listed)) != len(listed) or len(listed) != quantity(row["possible_book_count"]):
            raise ValueError(f"Неполная или неоднозначная опись книг R117: {(issue, day)}")
        for book in sorted(listed):
            year, model = book.split("/")
            if model not in MODELS:
                raise ValueError(f"Неизвестная книга R117: {book}")
            study_date(day, year)
            shot = snapshots.get((year, day, model))
            if shot is None or shot.status != "OK":
                before, after = None, None
                status = "UNKNOWN"
                conditional_reason = shot.reason if shot else "NO_SESSION"
            else:
                before, after = shot.positions.get(issue, (0, 0))
                status = "EXPOSED" if before or after else "ZERO_EXPOSURE"
                conditional_reason = "R79_CONDITIONAL"
            results.append(dict(year=year, date=day, model=model, issue=issue, phase=row["phase"],
                                r70_status=row["direct_position_requirement"], r117_reason=row["reason"],
                                reason_date=row["reason_date"], pre=before, post=after, r79_status=status,
                                r79_reason=conditional_reason, signal=shot.source.get("signal", "") if shot else "",
                                has_fills=shot.source.get("has_fills", "") if shot else ""))
    return results


def value_snapshots(snapshots, marks):
    days_out, boundaries, limits = [], [], []
    phase_counts = Counter()
    start_keys = set()
    gaps = defaultdict(set)
    for (year, day, model), shot in sorted(snapshots.items()):
        gap = gaps[year, model]
        known = dict.fromkeys(AMOUNTS, Fraction(0))
        unresolved = dict.fromkeys(AMOUNTS, 0)
        if shot.status == "OK":
            for issue, (before, after) in sorted(shot.positions.items(), key=lambda row: int(row[0])):
                phase = phase_name(before, after)
                phase_counts[year, model, phase] += 1
                source = marks.get((issue, day), {})
                values, reason = inspect_valuation(before, after, source, carry_unknown=issue in gap)
                if reason in UNIT_GAPS:
                    gap.add(issue)
                if phase == "EXIT":
                    gap.discard(issue)
                if reason == "FRESH_SEGMENT":
                    start_keys.add((year, day, issue))
                if phase == "EXIT" or reason == "FRESH_SEGMENT":
                    boundaries.append(dict(year=year, date=day, model=model, issue=issue, pre=before,
                                           post=after, phase=phase, reason=reason,
                                           main_usd=values["main_usd"], cta_usd=values["cta_usd"]))
                for amount in AMOUNTS:
                    if values[amount] is None:
                        unresolved[amount] += 1
                        limits.append(dict(year=year, date=day, model=model, issue=issue, post=after,
                                           scenario=amount, reason=reason))
                    else:
                        known[amount] += values[amount]

        saved = exact(shot.source.get("marked_positions_usd"))
        if saved is not None and saved < 0:
            raise ValueError(f"Отрицательная стоимость акций: {(year, day, model)}")
        result = dict(year=year, date=day, model=model, signal=shot.source.get("signal", ""),
                      has_fills=shot.source.get("has_fills", ""), composition_status=shot.status,
                      composition_reason=shot.reason, pre_count=shot.pre_count, post_count=shot.post_count,
                      position_count=quantity(shot.source.get("position_count")), saved_usd=saved)
        for field in AMOUNTS:
            label = field.removesuffix("_usd")
            total = known[field] if shot.status == "OK" and not unresolved[field] else None
            result[field] = total
            result[f"{label}_known_usd"] = known[field] if shot.status == "OK" else None
            result[f"{label}_unresolved_positions"] = unresolved[field] if shot.status == "OK" else None
            result[f"{label}_gap_usd"] = total - saved if total is not None and saved is not None else None
        days_out.append(result)
    return days_out, boundaries, limits, phase_counts, start_keys


def book_coverage(days, limits, phase_counts):
    by_book = defaultdict(list)
    by_limit = defaultdict(list)
    for row in days:
        by_book[row["year"], row["model"]].append(row)
    for row in limits:
        by_limit[row["year"], row["model"], row["scenario"]].append(row)

    coverage = []
    for (year, model), rows in sorted(by_book.items()):
        rows.sort(key=lambda row: row["date"])
        for label in ("main", "cta"):
            missing = [row for row in rows if row[f"{label}_gap_usd"] is None]
            differences = [(row["date"], row[f"{label}_gap_usd"]) for row in rows if row[f"{label}_gap_usd"]]
            first_limit = missing[0]["date"] if missing else ""
            first_gap, first_delta = differences[0] if differences else ("", None)
            max_gap, max_delta = max(differences, key=lambda fact: abs(fact[1])) if differences else ("", Fraction(0))
            if len(missing) == len(rows):
                max_delta = None
            prefix_stop = min((day for day in (first_limit, first_gap) if day), default="")
            prefix = [row["date"] for row in rows if not prefix_stop or row["date"] < prefix_stop]
            problems = by_limit[year, model, f"{label}_usd"]
            first_reason = ""
            if missing:
                first_row = missing[0]
                if first_row["composition_status"] != "OK":
                    first_reason = first_row["composition_reason"]
                elif first_row["saved_usd"] is None:
                    first_reason = "SAVED_VALUE_UNKNOWN"
                else:
                    first_reason = "|".join(sorted({entry["reason"] for entry in problems if entry["date"] == first_limit}))
            coverage.append(dict(
                year=year, model=model, scenario=label, dates=len(rows), signals=sum(row["signal"] == "1" for row in rows),
                complete_signals=sum(row["signal"] == "1" and row["composition_status"] == "OK" for row in rows),
                compared_dates=len(rows) - len(missing), exact_dates=len(rows) - len(missing) - len(differences),
                comparable_prefix=sum(not first_limit or row["date"] < first_limit for row in rows),
                exact_prefix=len(prefix), prefix_end=prefix[-1] if prefix else "", first_limit=first_limit,
                first_limit_reason=first_reason,
                first_gap=first_gap, first_gap_usd=first_delta if first_gap else "",
                max_gap=max_gap, max_abs_gap_usd=abs(max_delta) if max_delta is not None else None,
                full_exits=phase_counts[year, model, "EXIT"], entries=phase_counts[year, model, "ENTRY"],
                held=phase_counts[year, model, "HELD"],
                unresolved_price_unit_rows=len(problems), largest_unresolved_position=max((p["post"] for p in problems), default=0),
                unresolved_composition_dates=sum(row["composition_status"] != "OK" for row in rows),
            ))
    return coverage


def rank(columns):
    pivots = {}
    for column in columns:
        reduced = list(map(Fraction, column))
        for index, basis in pivots.items():
            mult = reduced[index]
            reduced = [value - mult * entry for value, entry in zip(reduced, basis)]
        for index, value in enumerate(reduced):
            if value:
                pivots[index] = [entry / value for entry in reduced]
                break
        if len(pivots) == 3:
            return 3
    return len(pivots)


def common_prices(snapshots, day_values, marks):
    matrix_rows = {(row["year"], row["date"], row["model"]): row for row in day_values}
    identifiability = []
    for year, day in sorted({(y, d) for y, d, _ in snapshots}):
        shots = [snapshots[year, day, model] for model in MODELS]
        fitted = [all(matrix_rows[year, day, model][f"{scenario}_gap_usd"] == 0 for model in MODELS)
                  for scenario in ("main", "cta")]
        keys = sorted({issue for shot in shots for issue, (_, post) in shot.positions.items() if post}, key=int)
        if any(shot.status != "OK" for shot in shots):
            identifiability.append(dict(year=year, date=day, issue_count=None, rank=None,
                                        free_prices=None, identified=None, identified_issues="", status="UNKNOWN"))
            continue

        cols = [tuple(shot.positions.get(issue, (0, 0))[1] for shot in shots) for issue in keys]
        dimension = rank(cols)
        fixed = [issue for i, issue in enumerate(keys) if rank(cols[:i] + cols[i + 1:]) < dimension]
        status = "OK" if any(fitted) else "UNKNOWN"
        identifiability.append(dict(year=year, date=day, issue_count=len(keys), rank=dimension,
                                    free_prices=len(keys) - dimension, identified=len(fixed) if any(fitted) else None,
                                    identified_issues="|".join(fixed) if any(fitted) else "", status=status))

    witness = two_issue_witness(snapshots, matrix_rows, marks)
    return identifiability, witness


def two_issue_witness(snapshots, matrix_rows, marks):
    # Два удерживаемых выпуска с пропорциональными остатками во всех трех книгах
    year, day = "2020", "2020-09-01"
    left, right = "45", "120"
    selected = []
    for model in MODELS:
        shot = snapshots.get((year, day, model))
        if shot is None or shot.status != "OK" or matrix_rows[year, day, model]["main_gap_usd"] != 0:
            return []
        pre_a, q_a = shot.positions.get(left, (0, 0))
        pre_b, q_b = shot.positions.get(right, (0, 0))
        if min(pre_a, q_a, pre_b, q_b) <= 0:
            return []
        selected.append((model, q_a, q_b))
    _, q_a, q_b = selected[0]
    divisor = gcd(q_a, q_b)
    da, db = Fraction(q_b, 100 * divisor), Fraction(-q_a, 100 * divisor)
    pa, pb = exact(marks[left, day]["main"]), exact(marks[right, day]["main"])
    if pa is None or pb is None or pa + da <= 0 or pb + db <= 0:
        return []
    if (pa * 100).denominator != 1 or (pb * 100).denominator != 1:
        return []
    if any(n * da + m * db for _, n, m in selected):
        return []
    return [
        dict(year=year, date=day, model=model, issue_a=left, qty_a=n, price_a_usd=pa, alt_a_usd=pa + da,
             issue_b=right, qty_b=m, price_b_usd=pb, alt_b_usd=pb + db, delta_stock_usd=n * da + m * db,
             saved_usd=matrix_rows[year, day, model]["saved_usd"])
        for model, n, m in selected
    ]


def analyze(tables):
    snapshots = check_snapshots(tables["books"], tables["positions"])
    marks = unique(tables["marks"], "issue", "date")
    for _, day in marks:
        study_date(day)
    cases = unique(tables["unknown"], "issue", "need_date")
    links = conditional_dependencies(cases, snapshots)
    days, boundaries, limits, phases, starts = value_snapshots(snapshots, marks)
    coverage = book_coverage(days, limits, phases)
    rank_rows, witness = common_prices(snapshots, days, marks)
    return dict(book_days=days, r70_cases=links, boundaries=boundaries, valuation_limits=limits,
                coverage=coverage, price_rank=rank_rows, price_witness=witness, start_keys=starts)
