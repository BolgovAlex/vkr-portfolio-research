"""Статическая обработка агрегатов США и отдельной учебной ленты R110."""

from collections import Counter, defaultdict
from itertools import product

from quotes import bounds, price

HORIZONS = (25, 35, 40, 50)
SIZES = (8, 500, 2000)
J_CASES = ("FREE", "MIN", "MAX")
DATES = 600
SERIES_COUNTS = ("f", "k", "no_next", "exit_positive")
SUPPORT_FIELDS = ("t", "f", "k", "positive", "exit_positive", "other_positive", "missing")
PRICE_STATES = ("ABSENT", "BLANK", "ZERO", "NEGATIVE", "POSITIVE_IN_LIST", "POSITIVE_OUTSIDE")
QUOTE_CASES = ("STRICT", "ABS_NEGATIVE_TEST", "PRIOR_POSITIVE_TEST", "DROP_OUTSIDE_TEST")
TAPE_COUNTS = ("month", "published", "rev", "eligible", "price", "num", "den", "cash", "complete")


def _nonnegative(value):
    return value is None or (type(value) is int and value >= 0)


def make_support(series):
    """Проверить ось и разложить P на K, положительные выходы и остаток."""
    date_keys = [row["t"] for row in series]
    if date_keys != list(range(DATES)) or any(type(t) is not int for t in date_keys):
        raise ValueError("STOP нарушена ось из 600 сигналов")
    result = []
    for row in series:
        t, f, k, missing, exits = (row[name] for name in ("t", *SERIES_COUNTS))
        if not all(_nonnegative(value) for value in (f, k, missing, exits)):
            raise ValueError(f"STOP недопустимый счетчик на t={t}")
        if row["status"] not in ("OK", "UNKNOWN") or (row["status"] == "UNKNOWN") != (f is None):
            raise ValueError(f"STOP статус среза расходится с f на t={t}")
        next_f = series[t + 1]["f"] if t < DATES - 1 else None
        if next_f is None or f is None:
            if any(value is not None for value in (k, missing, exits)):
                raise ValueError(f"STOP есть исход перехода при недоступном срезе t={t}")
        elif k is not None and k > next_f:
            raise ValueError(f"STOP K превосходит следующий F на t={t}")
        p = f - missing if f is not None and missing is not None else None
        if p is not None and (p < 0 or (k is not None and k > p)):
            raise ValueError(f"STOP P несовместимо с F или K на t={t}")
        if f is not None and k is not None and k > f:
            raise ValueError(f"STOP K превосходит F на t={t}")
        other = p - k - exits if p is not None and k is not None and exits is not None else None
        if other is not None and other < 0:
            raise ValueError(f"STOP положительные выходы превышают P за пределами K на t={t}")
        result.append(dict(zip(SUPPORT_FIELDS, (t, f, k, p, exits, other, missing), strict=True)))
    return result


def compare_bounds(row, c, mode):
    """Показать оценки и эффект подмены P на K на одном сигнале."""
    t, f, k, missing = (row[name] for name in ("t", "f", "k", "missing"))
    j = j_min = j_max = None
    available = wrong = None
    if f is not None and f < c:
        status, reason = "STOP", "F_BELOW_C"
    elif f is None or k is None or missing is None:
        status, reason = "UNKNOWN", "RIGHT_EDGE" if t == DATES - 1 else "INCOMPLETE_COUNTS"
    else:
        status, reason = "OK", ""
        j_min, j_max = max(0, c - (f - k)), min(c, k)
        j = {"FREE": None, "MIN": j_min, "MAX": j_max}[mode]
        available = bounds(f, k, missing, c, j)
        wrong = bounds(f, k, f - k, c, j)
    lo, hi = available if available is not None else (None, None)
    wrong_lo, wrong_hi = wrong if wrong is not None else (None, None)
    return {
        "t": t, "c": c, "scenario": mode, "status": status, "reason": reason, "f": f, "k": k,
        "positive": row["positive"], "j_min": j_min, "j_max": j_max, "j": j,
        "positive_lower": lo, "positive_upper": hi,
        "missing_lower": c - hi if hi is not None else None, "missing_upper": c - lo if lo is not None else None,
        "wrong_positive_lower": wrong_lo, "wrong_positive_upper": wrong_hi,
    }


def _windows(by_signal, support):
    result = []
    for years, c, mode in product(HORIZONS, SIZES, J_CASES):
        start = DATES - years * 12
        cases = [row for row in by_signal if start <= row["t"] < DATES - 1
                 and row["c"] == c and row["scenario"] == mode]
        known = [row for row in cases if row["status"] == "OK"]
        result.append({
            "years": years, "c": c, "scenario": mode, "signals": years * 12, "interior_pairs": len(cases),
            "wide_enough_signals": sum(row["f"] is not None and row["f"] >= c for row in support[start:]),
            "known_pairs": len(known), "short_width_pairs": sum(row["reason"] == "F_BELOW_C" for row in cases),
            "unknown_pairs": sum(row["status"] == "UNKNOWN" for row in cases),
            "possible_loss_dates": sum(row["missing_upper"] > 0 for row in known),
            "certain_loss_dates": sum(row["missing_lower"] > 0 for row in known),
            "certain_all_price_dates": sum(row["missing_upper"] == 0 for row in known),
            "max_missing_observed": max((row["missing_upper"] for row in known), default=None),
            "sum_missing_lower_observed": sum(row["missing_lower"] for row in known),
            "sum_missing_upper_observed": sum(row["missing_upper"] for row in known),
            "wrong_lower_dates": sum(row["wrong_positive_lower"] < row["positive_lower"] for row in known),
            "wrong_upper_dates": sum(row["wrong_positive_upper"] < row["positive_upper"] for row in known),
            "wrong_denies_full_possible_dates": sum(row["wrong_positive_upper"] < c == row["positive_upper"] for row in known),
            "wrong_removes_full_guarantee_dates": sum(row["wrong_positive_lower"] < c == row["positive_lower"] for row in known),
        })
    return result


def analyze_series(series):
    support = make_support(series)
    cases = [{"signal": series[row["t"]]["signal"], **compare_bounds(row, c, mode)}
             for row, c, mode in product(support, SIZES, J_CASES)]
    windows = _windows(cases, support)
    archive = []
    for years in HORIZONS:
        block = support[-12 * years:-1]
        positive = [row for row in block if row["positive"] is not None and row["k"] is not None]
        split = [row for row in positive if row["exit_positive"] is not None]
        archive.append({
            "years": years, "signals": 12 * years, "interior_pairs": 12 * years - 1,
            "known_p_and_k_pairs": len(positive), "known_exit_split_pairs": len(split),
            "positive_outside_k_observed": sum(row["positive"] - row["k"] for row in positive),
            "exit_positive_observed": sum(row["exit_positive"] for row in split),
            "other_positive_observed": sum(row["other_positive"] for row in split),
        })
    return {"support": support, "bounds_by_signal": cases, "windows": windows, "archive": archive}


def quote_index(tape):
    """Индекс Q по постоянному ключу и ревизии для уже выданных ссылок."""
    versions, history = {}, defaultdict(list)
    for row in tape:
        if row.get("kind") == "E":
            continue
        price(row)
        key = row["key"], row["month"], row["rev"]
        if key in versions:
            raise ValueError("STOP дубликат версии Q")
        versions[key] = row
        history[row["key"], row["month"]].append(row)
    for rows in history.values():
        rows.sort(key=lambda row: row["rev"])
        if [row["rev"] for row in rows] != list(range(1, len(rows) + 1)):
            raise ValueError("STOP разрыв нумерации Q")
        if any(before["published"] >= after["published"] for before, after in zip(rows, rows[1:])):
            raise ValueError("STOP нарушен порядок публикаций Q")
    return versions, history


def selected_quote(versions, key, month, revision, asof):
    if revision is None:
        return None
    if type(revision) is not int or revision < 1:
        raise ValueError("STOP недопустимая ссылка на версию Q")
    row = versions.get((key, month, revision))
    if row is None:
        raise ValueError("UNKNOWN ссылка на отсутствующую запись Q")
    if row["published"] > asof or month > asof:
        raise ValueError("STOP версия Q из будущего")
    return row


def prior_positive(history, key, month, asof):
    """Диагностика переноса последнего более раннего положительного наблюдения."""
    for earlier in range(min(month - 1, asof), -1, -1):
        group = history.get((key, earlier), ())
        prior = next((row for row in reversed(group) if row["published"] <= asof), None)
        if price(prior) is not None:
            return prior
    return None


def _quote_state(row, value):
    if row is None:
        return "ABSENT"
    if row["price"] is None:
        return "BLANK"
    if row["price"] == 0:
        return "ZERO"
    if value is None:
        return "NEGATIVE"
    return "POSITIVE_IN_LIST" if row["eligible"] == 1 else "POSITIVE_OUTSIDE"


def _endpoint(lookup, history, key, month, rev, asof):
    q = selected_quote(lookup, key, month, rev, asof)
    strict = price(q)
    status = _quote_state(q, strict)
    num = q["price"] if q is not None else None
    carried = prior_positive(history, key, month, asof) if strict is None else None
    value_carried = price(carried) if carried is not None else strict
    return {
        "month": month, "rev": rev, "published": q["published"] if q is not None else None,
        "eligible": q["eligible"] if q is not None else None, "raw_price": num, "state": status,
        "STRICT": strict, "ABS_NEGATIVE_TEST": -num if num is not None and num < 0 else strict,
        "PRIOR_POSITIVE_TEST": value_carried,
        "DROP_OUTSIDE_TEST": None if status == "POSITIVE_OUTSIDE" else strict,
        "carry_month": carried["month"] if carried is not None else None,
        "carry_published": carried["published"] if carried is not None else None,
        "carry_age": month - carried["month"] if carried is not None else None,
    }


def _interval_index(rows):
    index = {}
    for row in rows:
        key, end, asof = (row[name] for name in ("key", "end", "asof"))
        if (not isinstance(key, str) or not key or type(end) is not int or type(asof) is not int
                or not 1 <= end <= asof <= min(end + 2, DATES - 1)):
            raise ValueError("STOP ключ интервала или дата знания вне контракта")
        if (key, end, asof) in index:
            raise ValueError("STOP дубликат ключа интервала")
        index[key, end, asof] = row
    return index


def analyze_quotes(tape, versions, normalized):
    lookup, history = quote_index(tape)
    versions_by_key, normalized_by_key = _interval_index(versions), _interval_index(normalized)
    if versions_by_key.keys() != normalized_by_key.keys():
        raise ValueError("UNKNOWN отсутствует парная строка versions или normalized")

    states, scenarios = Counter(), defaultdict(Counter)
    examples, timeline = {}, {}
    longest = None
    for (key, end, asof), revs in sorted(versions_by_key.items()):
        left = _endpoint(lookup, history, key, end - 1, revs["left"], asof)
        right = _endpoint(lookup, history, key, end, revs["right"], asof)
        norms = normalized_by_key[key, end, asof]
        expected = norms["p0"], norms["p1"]
        if any(value is not None and (type(value) is not int or value <= 0) for value in expected):
            raise ValueError("STOP неподходящая нормализованная цена")
        strict = left["STRICT"], right["STRICT"]
        if expected != strict:
            raise ValueError(f"STOP normalized расходится с Q у {key}, end={end}, asof={asof}")
        if (key, end) not in timeline:
            if asof != end:
                raise ValueError("UNKNOWN нет начального среза учебного интервала")
            timeline[key, end] = [strict, strict]
        else:
            timeline[key, end][1] = strict

        for side, item in (("p0", left), ("p1", right)):
            for lag in ("ALL", asof - end):
                states[lag, side, item["state"]] += 1
            if item["state"] != "POSITIVE_IN_LIST":
                example = {"example": item["state"], "key": key, "end": end, "asof": asof, "endpoint": side, **item}
                examples.setdefault(item["state"], example)
                age = item["carry_age"]
                if age is not None and (longest is None or age > longest["carry_age"]):
                    longest = {**example, "example": "LONGEST_CARRY"}
        for case in QUOTE_CASES:
            p0, p1 = left[case], right[case]
            for lag in ("ALL", asof - end):
                counter = scenarios[lag, case]
                counter["checks"] += 1
                counter["p0_known"] += p0 is not None
                counter["p1_known"] += p1 is not None
                counter["both_known"] += p0 is not None and p1 is not None
                counter["added_endpoints"] += int(p0 is not None and strict[0] is None) + int(p1 is not None and strict[1] is None)
                counter["removed_endpoints"] += int(p0 is None and strict[0] is not None) + int(p1 is None and strict[1] is not None)

    state_rows = [{"asof_lag": lag, "endpoint": side, "state": state, "count": states[lag, side, state]}
                  for lag, side, state in product(("ALL", 0, 1, 2), ("p0", "p1"), PRICE_STATES)]
    counts = ("checks", "p0_known", "p1_known", "both_known", "added_endpoints", "removed_endpoints")
    scenario_rows = [{"asof_lag": lag, "scenario": case, **{name: scenarios[lag, case][name] for name in counts}}
                     for lag, case in product(("ALL", 0, 1, 2), QUOTE_CASES)]
    delay = Counter(initial_both=0, latest_both=0, gained_both=0, lost_both=0, valued_pair_revised=0)
    for initial, latest in timeline.values():
        first_full, last_full = None not in initial, None not in latest
        delay.update(initial_both=int(first_full), latest_both=int(last_full),
                     gained_both=int(not first_full and last_full), lost_both=int(first_full and not last_full),
                     valued_pair_revised=int(first_full and last_full and initial != latest))
    return {
        "quote_status": state_rows, "quote_scenarios": scenario_rows,
        "examples": [examples[name] for name in PRICE_STATES if name in examples] + ([longest] if longest else []),
        "quote_audit": {
            "tape_q_versions": len(lookup), "snapshots_checked": len(versions_by_key),
            "normalized_prices_checked": len(versions_by_key) * 2, "normalized_mismatches": 0,
            "unique_key_intervals": len(timeline), "distinct_keys": len({key for key, _ in timeline}),
            "max_carry_age": longest["carry_age"] if longest else None,
            "initial_to_latest": dict(delay),
        },
    }
