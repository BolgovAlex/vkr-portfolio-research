"""Сравнение способов учета дивиденда на парах R89."""

from collections import Counter, defaultdict
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from rights import (KEY, KNOWN, MODES, NO_HORIZON, UNKNOWN, InvalidInput, brier, compare_pair, event_credit,
                    forecast_probability, leg_key, one_leg_tie, pair_key, parse_leg, removed_events, require,
                    transition)


BASE = "ba8a4c46742b74d2368c71a3e1b87d855b869bc3"
R89 = Path("research/hq_reviews/r89")
R80 = Path("research/hq_reviews/r80/results/sol_3/output")
YEARS = ("2019", "2020", "2021")
EDGES = tuple(combinations(MODES, 2))
HAVE_WINNER = ("I", "J", "TIE")
STRICT_FLIPS = ("I_TO_J", "J_TO_I")
TIE_EDGES = ("I_TO_TIE", "J_TO_TIE", "TIE_TO_I", "TIE_TO_J")
AUGUST = ("2021", "2021-08-31")


def versions(root):
    manifest = R89 / "sol_3.sha256"
    files = {}
    for line in (root / manifest).read_text(encoding="utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        path = root / name
        require(path.is_file() and sha256(path.read_bytes()).hexdigest() == digest,
                name, "INPUT_HASH_MISMATCH")
        files[name] = digest
    return {"base_commit": BASE, "manifest": manifest.as_posix(), "sha256": files}


def _read(root, name):
    with (root / name).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def index(rows, name, key):
    found = {}
    for row in rows:
        k = key(row)
        require(k not in found, (name, *k), "DUPLICATE_KEY")
        found[k] = row
    return found


def same_keys(first, second, name):
    different = first.keys() ^ second.keys()
    if different:
        raise InvalidInput("/".join(map(str, (name, *min(different)))), "KEY_SET_MISMATCH")


def load(root):
    intervals = index(_read(root, R80 / "intervals.csv"), "intervals", leg_key)
    event_rows = _read(root, R80 / "interval_events.csv")
    events = defaultdict(list)
    for row in event_rows:
        key = leg_key(row)
        require(key in intervals, key, "EVENT_WITHOUT_INTERVAL")
        events[key].append(row)
    legs = {key: parse_leg(row, events[key]) for key, row in intervals.items()}
    forecasts = index(_read(root, R89 / "shared/forecasts.csv"), "forecasts", pair_key)
    outcomes = index(_read(root, R89 / "shared/outcomes.csv"), "outcomes", pair_key)
    same_keys(forecasts, outcomes, "forecast_and_outcome")
    by_date = defaultdict(set)
    by_year = Counter()
    seen_legs = set()
    pairs = []
    for key, outcome in sorted(outcomes.items()):
        y, s, i, j, sid_i, sid_j = key
        a, b = (y, s, i, sid_i), (y, s, j, sid_j)
        require(a in legs and b in legs and (i, j) not in by_date[y, s], key, "PAIR_LEG_OR_ORDINAL_MISMATCH")
        by_date[y, s].add((i, j))
        seen_legs.update((a, b))
        pairs.append(compare_pair(forecasts[key], outcome, legs[a], legs[b]))
    expected = set(combinations(range(1, 17), 2))
    for (year, signal), ordinals in by_date.items():
        require(ordinals == expected, (year, signal), "INCOMPLETE_PAIR_ROSTER")
        by_year[year] += 1
    require(by_year == {year: 12 for year in YEARS} and (len(legs), len(event_rows), len(pairs)) == (576, 169, 4320)
            and seen_legs == legs.keys(), "shared", "UNEXPECTED_PINNED_COUNTS")
    require(Counter(p.status for p in pairs) == {KNOWN: 3752, UNKNOWN: 208, NO_HORIZON: 360},
            "outcomes", "UNEXPECTED_SOURCE_STATUS_COUNTS")
    return pairs, legs


def _mean(values):
    return sum(values, Fraction(0)) / len(values) if values else None


def _advantage(diff):
    if diff is None:
        return UNKNOWN
    return "H" if diff > 0 else ("B" if diff < 0 else "TIE")


def _difference(values):
    return values[1] - values[0] if values[0] is not None else None


def _date_record(key, pairs, before, after):
    categories = Counter()
    coverage = Counter()
    scored = []
    preference_changes = 0
    for pair in pairs:
        first, second = pair.winners[before], pair.winners[after]
        categories[transition(first, second)] += 1
        left, right = first in HAVE_WINNER, second in HAVE_WINNER
        coverage[left, right] += 1
        if left and right:
            b, a = pair.scoring(before), pair.scoring(after)
            scored.append((*b, *a))
            preference_changes += _advantage(_difference(b)) != _advantage(_difference(a))
    n = len(scored)
    vector = tuple(_mean(list(col)) for col in zip(*scored)) if n else (None,) * 8
    return {
        "year": key[0], "signal": key[1],
        "before": before, "after": after,
        "entry": pairs[0].left.entry if pairs[0].status != NO_HORIZON else "", "exit": pairs[0].left.exit,
        "pair_total": len(pairs), "n_common": n, "before_only": coverage[True, False],
        "after_only": coverage[False, True],
        "both_unknown": coverage[False, False] - categories[NO_HORIZON], "no_horizon": categories[NO_HORIZON],
        "strict_reversals": sum(categories[t] for t in STRICT_FLIPS),
        "tie_transitions": sum(categories[t] for t in TIE_EDGES),
        "strict_to_tie": categories["I_TO_TIE"] + categories["J_TO_TIE"],
        "tie_to_strict": categories["TIE_TO_I"] + categories["TIE_TO_J"],
        "i_to_j": categories["I_TO_J"], "j_to_i": categories["J_TO_I"],
        "unchanged": categories["UNCHANGED"], "pair_preference_changes": preference_changes,
        "status": "OK" if n else (NO_HORIZON if categories[NO_HORIZON] == len(pairs) else UNKNOWN),
        "score_vector": vector,
    }


def _scores(vector):
    output = {}
    for offset, label in ((0, "before"), (4, "after")):
        scores = vector[offset:offset + 4]
        d = _difference(scores)
        fields = ("brier_h", "brier_b", "accuracy_h", "accuracy_b")
        output.update({f"{f}_{label}": v for f, v in zip(fields, scores, strict=True)})
        output[f"brier_b_minus_h_{label}"] = d
        output[f"favored_{label}"] = _advantage(d)
    d0, d1 = output["brier_b_minus_h_before"], output["brier_b_minus_h_after"]
    output["brier_gap_change"] = d1 - d0 if d0 is not None and d1 is not None else None
    return output


def dated(pairs):
    groups = defaultdict(list)
    for pair in pairs:
        groups[pair.key[:2]].append(pair)
    return [_date_record(key, group, before, after)
            for key, group in sorted(groups.items()) for before, after in EDGES]


def aggregate(dates):
    table = []
    scenarios = [("ALL_SIGNALS", years) for years in (*YEARS, "ALL")]
    scenarios.extend(("WITHOUT_2021_08_31", years) for years in ("2021", "ALL"))
    for scope, year in scenarios:
        scoped = [row for row in dates if (year == "ALL" or year == row["year"])
                  and (scope == "ALL_SIGNALS" or (row["year"], row["signal"]) != AUGUST)]
        for before, after in EDGES:
            group = [row for row in scoped if (row["before"], row["after"]) == (before, after)]
            n = sum(row["n_common"] for row in group)
            for weighting in ("EQUAL_DATE", "EQUAL_PAIR", "FULL_DATES"):
                selected = [row for row in group if row["n_common"] and (weighting != "FULL_DATES"
                            or row["n_common"] == row["pair_total"])]
                weight = [row["n_common"] if weighting == "EQUAL_PAIR" else 1 for row in selected]
                vectors = [row["score_vector"] for row in selected]
                scores = (tuple(sum(v[i] * w for v, w in zip(vectors, weight, strict=True)) / sum(weight)
                                for i in range(8)) if weight else (None,) * 8)
                used = sum(row["n_common"] for row in selected)
                reversals = sum(row["strict_reversals"] for row in selected)
                table.append({
                    "year": year, "scope": scope, "before": before, "after": after, "weighting": weighting,
                    "total_dates": len(group), "used_dates": len(selected),
                    "horizon_pairs": sum(row["pair_total"] - row["no_horizon"] for row in group),
                    "no_horizon_pairs": sum(row["no_horizon"] for row in group),
                    "common_pairs": n, "before_only": sum(row["before_only"] for row in group),
                    "after_only": sum(row["after_only"] for row in group),
                    "both_unknown": sum(row["both_unknown"] for row in group),
                    "used_pairs": used, "strict_reversals": reversals,
                    "strict_reversal_share": Fraction(reversals, used) if used else None,
                    "tie_transitions": sum(row["tie_transitions"] for row in selected),
                    "strict_to_tie": sum(row["strict_to_tie"] for row in selected),
                    "tie_to_strict": sum(row["tie_to_strict"] for row in selected),
                    "pair_preference_changes": sum(row["pair_preference_changes"] for row in selected),
                    **_scores(scores),
                    "preferring_other_model_dates": sum(
                        _advantage(_difference(row["score_vector"][:4])) !=
                        _advantage(_difference(row["score_vector"][4:])) for row in selected
                    ),
                    "status": "OK" if used else UNKNOWN,
                })
    return table


def _pair_fields(pair):
    return dict(zip(KEY, pair.key, strict=True))


def _exact(value):
    return f"{value.numerator}/{value.denominator}" if value is not None else ""


def _bp(value):
    return 10000 * value if value is not None else None


def rights_row(pair):
    return {
        **_pair_fields(pair), "status": pair.status, **pair.winners,
        "entry": pair.left.entry if pair.status != NO_HORIZON else "", "exit": pair.left.exit,
        "reason_i": pair.left.reason, "reason_j": pair.right.reason,
        **{f"{mode}_gap_bp": _bp(value) for mode, value in pair.margins.items()},
    }


def changed_pairs(pairs):
    changes, linked = [], []
    for pair in pairs:
        if pair.status != KNOWN:
            continue
        for before, after in EDGES:
            w0, w1 = pair.winners[before], pair.winners[after]
            change = transition(w0, w1)
            if change in ("UNCHANGED", UNKNOWN, NO_HORIZON):
                continue
            g0, g1 = pair.margins[before], pair.margins[after]
            d0 = _difference(pair.scoring(before))
            d1 = _difference(pair.scoring(after))
            links = list(removed_events(pair, before, after))
            require(links and sum((link[4] for link in links), Fraction(0)) == g1 - g0,
                    pair.key, "CHANGED_MARGIN_NOT_RECONCILED_TO_EVENTS")
            changes.append({
                **_pair_fields(pair), "before": before, "after": after, "transition": change,
                "entry": pair.left.entry, "exit": pair.left.exit,
                "gap_before_bp": _bp(g0), "gap_after_bp": _bp(g1),
                "gap_before_exact": _exact(g0), "gap_after_exact": _exact(g1),
                "p_h": pair.p_h, "p_b": pair.p_b,
                "brier_b_minus_h_before": d0, "brier_b_minus_h_after": d1, "brier_gap_change": d1 - d0,
                "favored_before": _advantage(d0), "favored_after": _advantage(d1), "linked_events": len(links),
            })
            for side, leg, event, delta, gap_delta in links:
                tie = one_leg_tie(g1, leg.entry_cents, side)
                linked.append({
                    **_pair_fields(pair), "before": before, "after": after, "transition": change,
                    "side": side, "event_security_id": leg.key[-1], "event_date": event["event_date"],
                    "kind": event["kind"], "scheduled": event["scheduled"],
                    "plan_close": event["plan_close"], "available_open": event["available_open"],
                    "event_full_usd": event["cash_usd"], "right_change_usd": delta,
                    "right_change_exact": _exact(delta), "gap_change_bp": _bp(gap_delta),
                    "gap_change_exact": _exact(gap_delta), "tie_addition_from_after_usd": tie,
                    "tie_addition_exact": _exact(tie),
                })
    return changes, linked


def overlap(changes, pairs):
    rows = []
    for year in (*YEARS, "ALL"):
        sample = [p for p in pairs if year == "ALL" or p.key[0] == year]
        keyed = defaultdict(set)
        for event in changes:
            if event["before"] == "accrued" and (year == "ALL" or event["year"] == year):
                keyed[event["after"]].add(tuple(event[k] for k in KEY))
        for a, b in combinations(MODES[1:], 2):
            common = {p.key for p in sample if all(p.winners[mode] in HAVE_WINNER
                                                  for mode in ("accrued", a, b))}
            group_a, group_b = keyed[a] & common, keyed[b] & common
            shared = len(common)
            aa_bb = len(group_a & group_b)
            rows.append({
                "year": year, "variant_a": a, "variant_b": b, "n_comparable_all_three": shared,
                "changed_a": len(group_a), "changed_b": len(group_b),
                "both_changed": aa_bb, "only_a_changed": len(group_a - group_b),
                "only_b_changed": len(group_b - group_a), "either_changed": len(group_a | group_b),
            })
    return rows


def issue_concentration(changes, events):
    group = defaultdict(set)
    denominators = Counter((row["before"], row["after"]) for row in changes)
    metadata = {}
    for row in events:
        k = (row["before"], row["after"], row["event_security_id"])
        key = tuple(row[name] for name in KEY)
        group[k].add(key)
        metadata[key, k[:2]] = row["transition"]
    return [{
        "before": before, "after": after, "security_id": sid, "affected_pairs": len(keys),
        "strict_reversals": sum(metadata[key, (before, after)] in STRICT_FLIPS for key in keys),
        "affected_dates": len({key[:2] for key in keys}),
        "changed_pairs_denominator": denominators[before, after],
        "share_of_changed_pairs": Fraction(len(keys), denominators[before, after]),
    } for (before, after, sid), keys in sorted(group.items())]


def boundary_rows(legs):
    rows = []
    for leg in legs.values():
        for event in leg.events:
            paths = [("RIGHT_ON_ENTRY", event["event_date"] == leg.entry),
                     ("RIGHT_ON_EXIT", event["event_date"] == leg.exit),
                     ("PAY_AT_EXIT_CLOSE", event["plan_close"] == leg.exit and event["paid_by_exit"] == "True"),
                     ("AVAILABLE_AT_EXIT_OPEN", event["available_open"] == leg.exit
                      and event["available_by_exit_open"] == "True")]
            for boundary, condition in paths:
                if not condition:
                    continue
                rows.append({
                    **dict(zip(("year", "signal", "ordinal", "security_id"), leg.key, strict=True)),
                    "entry": leg.entry, "exit": leg.exit, "boundary": boundary,
                    "event_date": event["event_date"], "eligibility": event["eligibility"],
                    "kind": event["kind"], "source_status": event["source_status"],
                    "source_event_usd": event["cash_usd"], "plan_close": event["plan_close"],
                    "available_open": event["available_open"],
                    **{f"credited_{mode}_usd": event_credit(event, mode) for mode in MODES},
                })
    return rows


def _display(value, places=12):
    if not isinstance(value, Fraction):
        return value
    with localcontext() as ctx:
        ctx.prec = max(80, len(str(abs(value.numerator))) + places + 2)
        return f"{Decimal(value.numerator) / Decimal(value.denominator):.{places}f}"


def _human(value, places=9):
    return str(_display(value, places)).replace(".", ",")


def _as_json(value):
    if isinstance(value, Fraction):
        return _display(value)
    if isinstance(value, dict):
        return {key: _as_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_as_json(item) for item in value]
    return value


def _dated_output(row):
    return {**{k: v for k, v in row.items() if k != "score_vector"}, **_scores(row["score_vector"])}


def diagnostics():
    p = Fraction(7, 10)
    fake = dict(zip(KEY, ("2021", "2021-08-31", 1, 2, "CUSIP.ZZ0000001", "CUSIP.ZZ0000002"), strict=True))
    bad = {**fake, "i": "1", "j": "2", "h_wins": "60", "h_ties": "1", "h_numerator": "120"}
    output = [{
        **fake, "case": "EXACT_TIE_BRIER", "status": "OK",
        "value": brier(p, "TIE"), "reason": "EQUAL_WEIGHT_OF_OUTCOME_LOSSES",
    }, {
        **fake, "case": "STRICT_TO_TIE", "status": "OK",
        "value": "", "reason": transition("I", "TIE"),
    }, {
        **fake, "case": "TIE_TO_STRICT", "status": "OK",
        "value": "", "reason": transition("TIE", "J"),
    }, {
        **fake, "case": "UNKNOWN_PRESERVED", "status": UNKNOWN,
        "value": "", "reason": transition(UNKNOWN, "I"),
    }]
    try:
        forecast_probability(bad, "h")
    except InvalidInput as exc:
        output.append({**fake, "case": "FORECAST_COUNT_CONFLICT", "status": "STOP",
                       "value": "", "reason": exc.issue["reason"]})
    require(len(output) == 5 and output[0]["value"] == Fraction(29, 100),
            "synthetic", "SYNTHETIC_PROBE_FAILED")
    return output


def summary(pairs, dates, scores, changes, events, by_issue, boundary, overlaps):
    by_variant = {mode: dict(Counter(pair.winners[mode] for pair in pairs)) for mode in MODES}
    primary = [r for r in scores if r["weighting"] == "EQUAL_DATE" and r["scope"] == "ALL_SIGNALS"]
    example_pair = next(p for p in pairs if p.key ==
                        ("2019", "2019-01-31", 3, 14, "CUSIP.233331107", "CUSIP.92939U106"))
    example_event = next(r for r in events if tuple(r[k] for k in KEY) == example_pair.key
                         and (r["before"], r["after"]) == ("paid", "available"))
    example_change = next(r for r in changes if tuple(r[k] for k in KEY) == example_pair.key
                          and (r["before"], r["after"]) == ("paid", "available"))
    threshold_usd = example_event["tie_addition_from_after_usd"]
    require(example_event["side"] == "J" and example_change["linked_events"] == 1
            and 0 < threshold_usd < -example_event["right_change_usd"],
            example_pair.key, "TIMING_EXAMPLE_DID_NOT_BRACKET_THRESHOLD")
    concentrations = {}
    for before, after in EDGES:
        edge = before + "_to_" + after
        active = [r for r in dates if (r["before"], r["after"]) == (before, after)
                  and r["strict_reversals"] + r["tie_transitions"]]
        active.sort(key=lambda r: (-(r["strict_reversals"] + r["tie_transitions"]), r["year"], r["signal"]))
        top_dates = [{k: r[k] for k in ("year", "signal", "exit", "strict_reversals", "tie_transitions")}
                     for r in active[:5]]
        names = [r for r in by_issue if (r["before"], r["after"]) == (before, after)]
        names.sort(key=lambda r: (-r["affected_pairs"], r["security_id"]))
        concentrations[edge] = {
            "changed_dates": len(active), "top_dates": top_dates, "top_issues": names[:5],
        }
    date_changes = [
        {k: r[k] for k in ("year", "signal", "before", "after", "n_common", "brier_b_minus_h_before",
                           "brier_b_minus_h_after", "favored_before", "favored_after")}
        for r in map(_dated_output, dates) if r["before"] == "accrued" and r["n_common"]
        and r["favored_before"] != r["favored_after"]
    ]
    principal = {r["before"] + "_to_" + r["after"]: r for r in primary if r["year"] == "ALL"}
    full_to_price = next(r for r in scores if r["year"] == "ALL" and r["scope"] == "ALL_SIGNALS"
                         and r["weighting"] == "FULL_DATES"
                         and (r["before"], r["after"]) == ("accrued", "price_only"))
    return {
        "status": "OK", "base_commit": BASE, "scope": "STATIC_US_DEVELOPMENT_PAIR_SENSITIVITY",
        "source_statuses": dict(Counter(p.status for p in pairs)),
        "winner_statuses": by_variant, "primary_equal_date_comparisons": principal,
        "full_dates_accrued_to_price_only": full_to_price,
        "overlap_by_mode": [r for r in overlaps if r["year"] == "ALL"],
        "concentration": concentrations, "date_model_advantage_changes": date_changes,
        "boundaries": dict(Counter(r["boundary"] for r in boundary)),
        "example": {
            **example_change, **{k: example_event[k] for k in ("event_security_id", "event_date", "kind", "scheduled",
                                                               "plan_close", "available_open",
                                                               "tie_addition_exact", "tie_addition_from_after_usd")},
            "full_event_rate_usd": -example_event["right_change_usd"],
            "entry_i_cents": example_pair.left.entry_cents, "exit_i_cents": example_pair.left.exit_cents,
            "entry_j_cents": example_pair.right.entry_cents, "exit_j_cents": example_pair.right.exit_cents,
        },
        "actual_holdings": UNKNOWN, "actual_payment": UNKNOWN, "actual_cash_availability": UNKNOWN,
    }


def _chapter(report):
    main = report["primary_equal_date_comparisons"]
    principal = main["accrued_to_paid"]
    common_label = f"{principal['common_pairs']:,}".replace(",", " ")
    full_dates = report["full_dates_accrued_to_price_only"]
    example = report["example"]
    date_switch = next(r for r in report["date_model_advantage_changes"] if r["after"] == "paid"
                       and r["signal"] == "2019-04-30")
    nearest = report["concentration"]["accrued_to_price_only"]
    top_day, top_issue = nearest["top_dates"][0], nearest["top_issues"][0]
    overlaps = next(row for row in report["overlap_by_mode"]
                    if (row["variant_a"], row["variant_b"]) == ("paid", "available"))
    text = [
        "## Срок учета дивиденда и точность выбора акции",
        "",
        "На трех календарях разработки США за 2019-2021 годы сравниваются пары из одного сигнального состава. "
        "Горизонт от первого закрытия после сигнала до первого закрытия после следующего сигнала. "
        "Прогнозная вероятность H или B относится к дате сигнала, исход становится известен после выхода. "
        f"Из 3 960 пар на 33 завершенных интервалах {common_label} сравнимы во всех вариантах. "
        "У 208 пар исход UNKNOWN, еще 360 пар без полного горизонта учтены отдельно. "
        "[Прогнозы](../../../shared/forecasts.csv) и [исходные пары](../../../shared/outcomes.csv)",
        "",
        "Для входа $E$, выхода $X$ и суммы прав $D$ в USD на акцию используем $(X-E+D)/E$. "
        "Подставляем полные начисленные права, погашенные к закрытию выхода, доступные к открытию "
        "выхода или ноль. Цены для каждой бумаги одинаковы во всех четырех вариантах. "
        "Оценка Брайера на ничьей равна средней потере при двух возможных победителях. "
        "Основное среднее потерь сначала считается по общим парам на дате, затем по датам с равными весами",
        "",
        "| Вариант учета | Строгих разворотов против начисления | Доля общих пар, % | Переходов через ничью | Брайер B минус H |",
        "|---|---:|---:|---:|---:|",
        f"| Начисление | 0 | 0 | 0 | {_human(principal['brier_b_minus_h_before'])} |",
    ]
    titles = {"paid": "Погашено к закрытию", "available": "Доступно к открытию", "price_only": "Только цена"}
    for mode, title in titles.items():
        row = main[f"accrued_to_{mode}"]
        text.append(
            f"| {title} | {row['strict_reversals']} | {_human(row['strict_reversal_share'] * 100, 3)} "
            f"| {row['tie_transitions']} | {_human(row['brier_b_minus_h_after'])} |"
        )
    timing = main["paid_to_available"]
    text += [
        "",
        f"Погашение к закрытию и доступность на открытии выхода дают противоположный порядок в "
        f"{timing['strict_reversals']} парах "
        f"на {report['concentration']['paid_to_available']['changed_dates']} сигналах. "
        f"Из разворотов против начисления у погашений и доступных денег совпадают {overlaps['both_changed']}, "
        f"только у погашений меняются {overlaps['only_a_changed']}, только у доступных денег - {overlaps['only_b_changed']}. "
        "Во всех четырех вариантах средняя ошибка H ниже. На отдельных датах вывод меняется. "
        f"На {date_switch['signal']} разность B минус H меняется с "
        f"{_human(date_switch['brier_b_minus_h_before'])} на +{_human(date_switch['brier_b_minus_h_after'])} "
        f"на тех же {date_switch['n_common']} парах. [Сравнения по датам](date_scores.csv)",
        "",
        f"На {full_dates['used_dates']} датах с полным покрытием преимущество H при исключении прав сокращается "
        f"с {_human(full_dates['brier_b_minus_h_before'])} до {_human(full_dates['brier_b_minus_h_after'])}. "
        "На общей выборке оно растет. H также сохраняет меньшую ошибку при равном весе общих пар "
        "и при исключении сигнала 31.08.2021. [Чувствительность к весам и составу дат](scores.csv)",
        "",
        f"Для пары {example['security_i']} и {example['security_j']} с входом {example['entry']} и выходом "
        f"{example['exit']} право второй бумаги на {_human(example['full_event_rate_usd'], 2)} USD "
        f"возникло {example['event_date']}, погашается по модели {example['plan_close']} на закрытии "
        f"и доступно с {example['available_open']}. На кассовом срезе открытия выхода первая бумага выше "
        f"на {_human(example['gap_after_bp'], 6)} б.п. Погашение к закрытию дает преимущество второй "
        f"бумаге на {_human(-example['gap_before_bp'], 6)} б.п. Разность потерь B минус H на этой паре "
        f"меняется с {_human(example['brier_b_minus_h_before'])} при погашении на "
        f"+{_human(example['brier_b_minus_h_after'])} при доступности",
        "",
        f"При фиксированных остальных суммах и цене входа второй бумаги "
        f"{_human(example['entry_j_cents']/100, 2)} USD к ее праву в срезе открытия надо добавить "
        f"{example['tie_addition_exact']} USD на акцию, примерно "
        f"{_human(example['tie_addition_from_after_usd'])}, чтобы сравнять прирост. "
        "При большей сумме вторая бумага строго выше. "
        "[Движение сумм и точные пороги](changed_events.csv)",
        "",
        "Включаем право с датой строго позже входа и не позже выхода. По CUSIP.723484101 на 01.11.2019 "
        "0,7825 USD относятся к выходу предыдущего интервала. В следующем интервале то же 01.11.2019 "
        "становится датой входа, сумма исключена. В проекции три события на входе и три на выходе. "
        "В 24 строках погашение на закрытии входит только в срез к закрытию, "
        "в 17 строках выплата становится доступна ровно на открытии выхода. "
        "[Границы интервалов и выплат](boundaries.csv) и "
        "[проекция событий R80](../../../../r80/results/sol_3/output/interval_events.csv)",
        "",
        f"При полном исключении дивидендов развороты распределены по {nearest['changed_dates']} сигналам. "
        f"Наибольший вклад одной даты - {top_day['strict_reversals']} пар на {top_day['signal']}. "
        f"Самый частый вклад среди выпусков связан с {top_issue['security_id']}, "
        f"{top_issue['affected_pairs']} из {main['accrued_to_price_only']['strict_reversals']} разворотов. "
        "Обе бумаги одной пары могут внести вклад, поэтому строки по выпускам пересекаются. "
        "Частичный учет активов служит проверкой чувствительности измерения прогноза. Фактическое "
        "удержание, зачисление и расходуемость остаются UNKNOWN. "
        "[Вклады выпусков](issues.csv) и [перекрытие разворотов](overlap.csv)",
    ]
    return "\n".join(text) + "\n"


def _write_csv(target, filename, rows, key):
    rows = sorted(rows, key=key)
    with (target / filename).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: _display(value) for name, value in row.items()})


def _write_json(target, name, report):
    (target / name).write_text(json.dumps(_as_json(report), ensure_ascii=False, sort_keys=True,
                                         allow_nan=False, indent=2) + "\n", encoding="utf-8")


def _fields(*names):
    return lambda row: tuple(row[name] for name in names)


def run(root, target):
    inputs = versions(root)
    pairs, legs = load(root)
    dates = dated(pairs)
    scores = aggregate(dates)
    changes, linked = changed_pairs(pairs)
    overlaps = overlap(changes, pairs)
    by_issue = issue_concentration(changes, linked)
    boundary = boundary_rows(legs)
    probes = diagnostics()
    report = summary(pairs, dates, scores, changes, linked, by_issue, boundary, overlaps)
    text = _chapter(report)
    target.mkdir()
    _write_csv(target, "rights.csv", [rights_row(pair) for pair in pairs], _fields(*KEY))
    _write_csv(target, "date_scores.csv", [_dated_output(row) for row in dates],
               _fields("year", "signal", "before", "after"))
    _write_csv(target, "scores.csv", scores, _fields("year", "scope", "before", "after", "weighting"))
    _write_csv(target, "changes.csv", changes, _fields(*KEY, "before", "after"))
    _write_csv(target, "changed_events.csv", linked, _fields(*KEY, "before", "after", "side", "event_date", "kind"))
    _write_csv(target, "overlap.csv", overlaps, _fields("year", "variant_a", "variant_b"))
    _write_csv(target, "issues.csv", by_issue, _fields("before", "after", "security_id"))
    _write_csv(target, "boundaries.csv", boundary,
               _fields("year", "signal", "ordinal", "security_id", "event_date", "boundary"))
    _write_csv(target, "probes.csv", probes, _fields(*KEY, "case"))
    _write_json(target, "summary.json", report)
    _write_json(target, "input_versions.json", inputs)
    (target / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    target = Path(sys.argv[2])
    try:
        run(Path(sys.argv[1]), target)
    except InvalidInput as exc:
        target.mkdir()
        _write_json(target, "summary.json", {"status": "STOP", "base_commit": BASE, "issues": [exc.issue]})
        raise SystemExit(str(exc)) from None
