"""Сопоставление преград с установленными фазами и проверка необходимости запроса."""

import json
from collections import Counter, defaultdict
from pathlib import Path

from api import DATED_UNIT, PRIMARY_CLOSE, address, evidence, positive
from observations import END, Need, r68, r70, records

UNKNOWN = "UNKNOWN"
FROZEN_SIGNALS = {
    (22, "2019-10-31"), (142, "2019-10-31"), (1, "2019-11-29"),
    (311, "2019-11-29"), (41, "2020-08-31"), (258, "2020-09-30"),
}
PHASE_FIELDS = {
    "POSITION_CLOSE": "POSITION_MARK", "POSITION_SIGNAL": "POSITION_MARK",
    "ORDER_SIGNAL": "SIGNAL_MARK", "ORDER_CHECK": "SESSION_TRADE_PRICE", "FILL": "SESSION_TRADE_PRICE",
    "EARNED_RIGHT": "RIGHT_ON_PRIOR_POSITION",
}
QUEUE_FIELDS = (
    "issue", "need_date", "missing_field", "unit", "venue", "effect", "book_phase_links",
)
LINK_FIELDS = (
    "issue", "need_date", "missing_field", "unit", "venue", "reason_date", "reason",
    "phase", "version", "year", "book", "effect",
)


def _session_records(folder, name):
    rows = {}
    for row in records(folder, name):
        key = address(row)
        if key in rows or key[1] > END:
            raise ValueError(f"STOP повтор или дата вне допуска {name}: {key}")
        rows[key] = row
    return rows


def _order_key(ref):
    return ref.version, ref.year, ref.model, ref.issue, ref.signal


def _check_signal(row, ref):
    if row is None:
        return "SIGNAL_MARK_UNKNOWN", None, None
    if int(row["qty"]) != ref.quantity or int(row["limit_cents"]) != ref.limit_cents:
        raise ValueError("STOP сигнальная опора ссылается на другую заявку")
    ordinal = int(row["ordinal"]) if row["ordinal"] else 0
    mark = int(row["mark_cents"]) if row["mark_cents"] else 0
    if row["rows"] != "1" or not 1 <= ordinal <= 16 or row["status"] != "CONDITIONAL" or mark <= 0:
        return "SIGNAL_MARK_UNKNOWN", None, None
    expected = (105 * mark) // 100 if ref.quantity > 0 else (95 * mark + 99) // 100
    conclusion = "COMPATIBLE_SIGNAL_ONLY" if expected == ref.limit_cents else "LIMIT_MISMATCH"
    if (row["compatibility"] == "MATCH") != (conclusion == "COMPATIBLE_SIGNAL_ONLY"):
        raise ValueError("STOP расходится сохраненная совместимость сигнала")
    return conclusion, mark, expected


def signal_check(folder, needs, lookup, outside):
    signals = {}
    following = {}
    for ref in needs:
        if ref.phase == "ORDER_SIGNAL" and ref.key in outside:
            key = _order_key(ref)
            if key in signals:
                raise ValueError("STOP неоднозначная заявка без дневного пути")
            signals[key] = ref
        elif ref.phase == "ORDER_CHECK":
            following[_order_key(ref)] = ref
    if {ref.key for ref in signals.values()} != FROZEN_SIGNALS or outside != FROZEN_SIGNALS:
        raise ValueError("STOP нарушена закрепленная выборка сигналов")

    supports = {}
    for row in records(folder, "signal_support"):
        issue, date = address(row, "signal")
        key = row["version"], int(row["year"]), row["model"], issue, date
        if key in supports or key not in signals:
            raise ValueError("STOP лишняя или повторная привязка сигнальной опоры")
        supports[key] = row

    result = []
    for key, ref in sorted(signals.items(), key=lambda item: (item[1].date, item[1].issue, item[0])):
        support = supports.get(key)
        conclusion, mark, computed = _check_signal(support, ref)
        check = following.get(key)
        next_day = check.date if check is not None else UNKNOWN
        next_coverage = lookup[check.key]["reason"] if check is not None else UNKNOWN
        result.append({
            "issue": ref.issue, "signal": ref.date, "phase": ref.phase,
            "version": ref.version, "year": ref.year, "book": ref.model,
            "signed_quantity": ref.quantity, "limit_cents": ref.limit_cents,
            "mark_cents": mark, "computed_limit_cents": computed,
            "rows_in_support": support["rows"] if support else UNKNOWN,
            "support_ordinal": support["ordinal"] if support else UNKNOWN,
            "source_status": support["status"] if support else UNKNOWN,
            "source_reason": support["reason"] if support else UNKNOWN,
            "conclusion": conclusion, "next_session": next_day, "next_session_s04": next_coverage,
            "execution_use": "STOP", "new_source_needed_for_signal_test": (
                False if conclusion == "COMPATIBLE_SIGNAL_ONLY" else None
            ),
        })
    return result


def _phase_summary(needs):
    groups = defaultdict(list)
    version_year = defaultdict(list)
    for ref in needs:
        groups[ref.version, ref.year, ref.phase].append(ref)
        version_year[ref.version, ref.year].append(ref)
    table = []
    for (version, year, phase), group in sorted(groups.items()):
        table.append({
            "version": version, "year": year, "phase": phase, "field": PHASE_FIELDS[phase],
            "issue_date_pairs": len({ref.key for ref in group}),
            "book_phase_links": len(group),
        })
    totals = [
        {
            "version": version, "year": year, "issue_date_pairs": len({ref.key for ref in group}),
            "distinct_field_needs": len({(*ref.key, PHASE_FIELDS[ref.phase]) for ref in group}),
            "book_phase_links": len(group),
        }
        for (version, year), group in sorted(version_year.items())
    ]
    return table, totals


def _native_price_status(ref, row):
    mark = positive(row["main"])
    if ref.native_cents is not None:
        if mark is None:
            return "OWN_PRICE_ONLY"
        return "NUMERIC_AGREEMENT" if 100 * mark == ref.native_cents else "PRIMARY_CHECK_IF_SUBSTITUTING"
    if mark is None:
        return UNKNOWN
    if evidence(row)["unit_needed"] is not False:
        return "CURRENT_UNIT_ONLY"
    return "S04_NOMINAL_AVAILABLE_IF_UNITS_MATCH"


def native_checks(needs, lookup):
    groups = defaultdict(Counter)
    for ref in needs:
        phases = ("POSITION_CLOSE", "ORDER_CHECK") if ref.version == "R68" else ("FILL",)
        if ref.phase in phases:
            status = _native_price_status(ref, lookup[ref.key])
            groups[ref.version, ref.year, ref.phase][status] += 1
    statuses = (
        "NUMERIC_AGREEMENT", "OWN_PRICE_ONLY", "PRIMARY_CHECK_IF_SUBSTITUTING",
        "S04_NOMINAL_AVAILABLE_IF_UNITS_MATCH", "CURRENT_UNIT_ONLY", UNKNOWN,
    )
    return [
        {
            "version": version, "year": year, "phase": phase,
            **{name: tally[name] for name in statuses},
        }
        for (version, year, phase), tally in sorted(groups.items())
    ]


def _unknown_positions(obstacles, unknown_holdings):
    return [
        {
            "issue": issue, "need_date": date, "version": "R70", "phase": "POSITION_COMPOSITION",
            "possible_books": "|".join(f"{year}/{book}" for year, book in sorted(unknown_holdings[date])),
            "possible_book_count": len(unknown_holdings[date]),
            "reason": row["reason"], "reason_date": row["first_unknown"] or date,
            "price_needed_if_exposed": flags["price_needed"], "unit_needed_if_exposed": flags["unit_needed"],
            "direct_position_requirement": UNKNOWN,
        }
        for (issue, date), (row, flags) in sorted(obstacles.items(), key=lambda item: (item[0][1], item[0][0]))
        if unknown_holdings.get(date)
    ]


def _pareto(obstacles, direct, unknown_keys):
    groups = defaultdict(list)
    for (issue, _), (row, flags) in obstacles.items():
        if flags["unit_needed"] is True:
            groups[issue, row["first_unknown"]].append(row)
    price_counts = {root: sum(bool(row["main"]) for row in rows) for root, rows in groups.items()}
    ranks = sorted(groups, key=lambda root: (-price_counts[root], root[1], root[0]))
    result = []
    for rank, (issue, root) in enumerate(ranks, 1):
        rows = groups[issue, root]
        with_prices = {(issue, row["date"]) for row in rows if row["main"]}
        touches = with_prices & direct.keys()
        result.append({
            "rank": rank, "issue": issue, "root_date": root, "top_15": rank <= 15,
            "dependent_pairs_all": len(rows), "priced_unit_unknown_pairs": len(with_prices),
            "direct_priced_pairs": len(touches),
            "direct_priced_book_phase_links": sum(len(direct[key]) for key in touches),
            "root_direct_book_phase_links": len(direct.get((issue, root), [])),
            "r70_priced_position_unknown_pairs": len(with_prices & unknown_keys),
        })
    return result


def _request_fields(row, flags, ref):
    if flags["outside"] or ref.native_cents is not None:
        return []
    fields = []
    if flags["price_needed"] and ref.phase != "EARNED_RIGHT":
        fields.append((
            PRIMARY_CLOSE, "USD_PER_CURRENT_SHARE", ref.date, "ESTABLISH_NOMINAL_PRICE_ON_REQUIRED_SESSION",
        ))
    old_basis_required = ref.phase in ("POSITION_CLOSE", "POSITION_SIGNAL", "EARNED_RIGHT") or ref.quantity < 0
    if flags["unit_needed"] and old_basis_required:
        fields.append((
            DATED_UNIT, "CURRENT_SHARES_PER_PRIOR_SHARE", row["first_unknown"],
            "ESTABLISH_OLD_QUANTITY_CONVERSION",
        ))
    return fields


def requested_evidence(obstacles, direct):
    by_field = defaultdict(list)
    by_case = defaultdict(set)
    for key in obstacles.keys() & direct.keys():
        row, flags = obstacles[key]
        for ref in direct[key]:
            for field, unit, reason_day, effect in _request_fields(row, flags, ref):
                by_field[ref.issue, ref.date, field, unit, UNKNOWN].append({
                    "issue": ref.issue, "need_date": ref.date, "missing_field": field,
                    "unit": unit, "venue": UNKNOWN, "reason_date": reason_day, "reason": flags["reason"],
                    "phase": ref.phase, "version": ref.version, "year": ref.year, "book": ref.model,
                    "effect": effect,
                })
                by_case[ref].add(field)
    queue, links = [], []
    ordered = sorted(by_field, key=lambda key: (key[1], key[0], key[2]))
    for key in ordered:
        group = by_field[key]
        unique = {tuple(row[field] for field in LINK_FIELDS): row for row in group}
        links.extend(unique[fields] for fields in sorted(unique))
        queue.append({
            **{field: group[0][field] for field in QUEUE_FIELDS if field in group[0]},
            "book_phase_links": len(unique),
        })
    ranked_cases = sorted(by_case, key=lambda ref: (ref.date, ref.issue, ref.version, ref.year, ref.model, ref.phase))
    earliest = [
        row for row in links if (
            row["issue"], row["need_date"], row["version"], row["year"], row["book"], row["phase"]
        ) == (
            ranked_cases[0].issue, ranked_cases[0].date, ranked_cases[0].version,
            ranked_cases[0].year, ranked_cases[0].model, ranked_cases[0].phase,
        )
    ] if ranked_cases else []
    return queue, links, earliest, len({ref.key for ref, fields in by_case.items() if len(fields) > 1})


def _cause_summary(obstacles, direct, unknown_keys, requests, lookup_outside, support, corrections):
    reasons = defaultdict(list)
    for key, (row, flags) in obstacles.items():
        reasons[row["reason"], flags["price_needed"], flags["unit_needed"]].append(key)
    requested = {(row["issue"], row["need_date"]) for row in requests}
    out = []
    for (reason, need_price, need_unit), entries in sorted(reasons.items(), key=lambda item: str(item[0])):
        keys = set(entries)
        present = direct.keys() & keys
        fields = [
            field for field, needed in ((PRIMARY_CLOSE, need_price), (DATED_UNIT, need_unit)) if needed
        ]
        out.append({
            "scope": "PRICE_OR_UNIT", "reason": reason,
            "price_needed_if_exposed": need_price, "unit_needed_if_exposed": need_unit,
            "obstacle_pairs": len(keys), "direct_pairs": len(present),
            "direct_book_phase_links": sum(len(direct[key]) for key in present),
            "r70_position_requirement_unknown_pairs": len(keys & unknown_keys),
            "pairs_requiring_new_source_in_observed_phases": len(keys & requested),
            "distinguishing_fields_if_exposed": "|".join(fields),
            "source_status": "FIELD_REQUIRED" if keys & requested else "NO_NEW_SOURCE_IN_OBSERVED_PHASES",
        })
    supported = all(row["conclusion"] == "COMPATIBLE_SIGNAL_ONLY" for row in support)
    out.extend((
        {
            "scope": "SIGNAL", "reason": "OUTSIDE",
            "price_needed_if_exposed": None, "unit_needed_if_exposed": None,
            "obstacle_pairs": len(lookup_outside), "direct_pairs": len(lookup_outside & direct.keys()),
            "direct_book_phase_links": len(support), "r70_position_requirement_unknown_pairs": "",
            "pairs_requiring_new_source_in_observed_phases": 0 if supported else None,
            "distinguishing_fields_if_exposed": "",
            "source_status": "SIGNAL_SUPPORT_AVAILABLE" if supported else UNKNOWN,
        },
        {
            "scope": "RIGHT_CORRECTION", "reason": "DOCUMENTED_CORRECTION",
            "price_needed_if_exposed": False, "unit_needed_if_exposed": False,
            "obstacle_pairs": len(corrections), "direct_pairs": len(corrections & direct.keys()),
            "direct_book_phase_links": sum(len(direct[key]) for key in corrections & direct.keys()),
            "r70_position_requirement_unknown_pairs": "",
            "pairs_requiring_new_source_in_observed_phases": 0,
            "distinguishing_fields_if_exposed": "",
            "source_status": "PRICE_REQUEST_OUT_OF_SCOPE",
        },
    ))
    return out


def analyze(folder: Path):
    lookup = _session_records(folder, "session")
    published = _session_records(folder, "obstacles")
    flags = {key: evidence(row) for key, row in lookup.items()}
    classified = {key: (row, evidence(row)) for key, row in published.items()}
    obstacles = {
        key: (row, state) for key, (row, state) in classified.items()
        if state["price_needed"] is True or state["unit_needed"] is True
    }
    corrections = {key for key, row in published.items() if row["corrected"] == "1"}
    known_r68, unknown_r68, checks_r68, zero_prior_origins = r68(folder)
    known_r70, unknown_r70, checks_r70, unknown_holdings = r70(folder)
    needs = known_r68 + known_r70
    direct = defaultdict(list)
    for ref in needs:
        if ref.key not in lookup:
            raise ValueError(f"STOP отсутствует ожидаемый ключ поиска {ref.key}")
        direct[ref.key].append(ref)
    lookup_only = lookup.keys() - direct.keys()
    outside = {key for key, state in flags.items() if state["outside"] is True}
    support = signal_check(folder, needs, lookup, outside)
    unknown_positions = _unknown_positions(obstacles, unknown_holdings)
    unknown_keys = {(row["issue"], row["need_date"]) for row in unknown_positions}
    pareto = _pareto(obstacles, direct, unknown_keys)
    queue, links, earliest, dual = requested_evidence(obstacles, direct)
    phases, version_year_needs = _phase_summary(needs)
    with (folder / "scope.json").open(encoding="utf-8") as file:
        scope = json.load(file)
    if (
        len(lookup) != scope["unique_lookup_keys"] or len(published) != scope["obstacles_or_corrections"]
        or len(lookup.keys() & obstacles.keys()) != scope["overlap_with_price_or_unit_obstacle"]
        or len(pareto) != scope["unit_roots"] or len(outside) != scope["signal_keys"]
        or checks_r68["batches"] != scope["tables"]["r68_batches"]
        or checks_r70["signals"] != scope["tables"]["r70_signals"]
    ):
        raise ValueError("STOP расходятся контрольные численности проекции")

    pending = [
        {
            "issue": ref.issue, "date": ref.date, "version": ref.version, "year": ref.year,
            "book": ref.model, "phase": ref.phase, "requirement": UNKNOWN, "reason": reason,
        }
        for ref, reason in unknown_r68 + unknown_r70
    ]
    return {
        "lookup_size": len(lookup), "observed_union": len(direct), "obstacle_pairs": len(obstacles),
        "lookup_only_pairs": len(lookup_only),
        "lookup_only_zero_prior_origins": len(lookup_only & zero_prior_origins),
        "overlap_observed_pairs": len(obstacles.keys() & direct.keys()),
        "recorded_right_corrections_observed": len(corrections & direct.keys()),
        "global_dual": sum(bool(state["price_needed"] and state["unit_needed"]) for _, state in obstacles.values()),
        "dual_observed": dual, "queue": queue, "queue_links": links, "earliest": earliest,
        "signal_support": support, "pareto": pareto, "r70_unknown": unknown_positions, "pending_links": pending,
        "phase_coverage": phases, "version_year_needs": version_year_needs,
        "obstacle_causes": _cause_summary(obstacles, direct, unknown_keys, queue, outside, support, corrections),
        "native_price_checks": native_checks(needs, lookup),
        "r68_link_checks": dict(checks_r68), "r70_link_checks": dict(checks_r70),
    }
