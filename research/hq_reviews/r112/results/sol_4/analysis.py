"""Расчет частот, калибровки и эффекта отбора по закрепленным таблицам R112."""

from collections import Counter, defaultdict
from datetime import date, datetime, time, timezone
from fractions import Fraction
from itertools import combinations, product
from math import comb, isfinite
from zoneinfo import ZoneInfo

from calibration import counts, shift_bounds

T_RANGE = tuple(range(425, 600))
GROUPS = ("FIRST", "LAST")
K_VALUES = (3, 6, 12)
METHODS = ("SYNC", "IND", "SHIFT", "SORT")
SLOTS = tuple(range(16))
PAIRS = tuple(combinations(SLOTS, 2))
PAIR_SET = frozenset(PAIRS)
FREQ_NAMES = ("known", "hit", "known_pairs", "joint", "min_joint", "max_joint")
FREQ_FIELDS = ("t", "group", "k", *FREQ_NAMES)


def _require(valid, detail):
    if not valid:
        raise ValueError(f"STOP {detail}")


def _put(mapping, key, item):
    _require(key not in mapping, "повтор ключа входа")
    mapping[key] = item


def _aware(text):
    if not isinstance(text, str):
        raise ValueError("STOP отсутствует время известного исхода или сигнала")
    stamp = datetime.fromisoformat(text)
    _require(stamp.tzinfo is not None and stamp.utcoffset() is not None, "время без зоны")
    return stamp.astimezone(timezone.utc)


def outcome_value(row, expected):
    _require(row["end_expected"] == expected, "ожидаемый конец не совпадает с календарем")
    if row["state"] != "KNOWN":
        _require(row["state"] in ("STATUS", "END", "TIME", "VALUE", "NO_ROW") and row["value"] is None,
                 "неизвестный результат с неподходящей причиной или значением")
        return None
    valid_sources = ("observed_archive_proxy", "observed_saved_snapshot_proxy")
    _require(row["source"] in valid_sources and row["end"] == expected, "источник или конец известного исхода")
    closing = datetime.combine(date.fromisoformat(expected), time(16), ZoneInfo("America/New_York"))
    limit = datetime(2022, 1, 1, tzinfo=timezone.utc)
    _require(closing < _aware(row["available"]) < limit, "доступность исхода вне разрешенного интервала")
    value = row["value"]
    _require(type(value) is float and isfinite(value), "нефинитный или нечисловой известный исход")
    return value


def prepare(threshold_rows, pair_rows, outcome_rows, presence_rows):
    """Сверить фиксированный состав до соединения с последующими полями."""
    threshold_groups, metadata, shared_thresholds, clock = defaultdict(dict), {}, {}, {}
    shapes = set(product(T_RANGE, GROUPS, K_VALUES))
    for row in threshold_rows:
        t, group, k, slot = (row[name] for name in ("t", "group", "k", "slot"))
        shape = t, group, k
        key = row["key"]
        _require(shape in shapes and slot in SLOTS and isinstance(key, str) and bool(key), "неверный ключ порога")
        val, hits = row["threshold"], row["hits"]
        _require(type(val) is float and isfinite(val) and type(hits) is int and k <= hits <= 60, "неверный порог или hits")
        _require(metadata.setdefault((t, group, slot), key) == key, "подмена выпуска между порогами")
        _require(shared_thresholds.setdefault((t, key, k), (val, hits)) == (val, hits),
                 "разные пороги общего выпуска")
        stamp = row["signal"], row["cutoff"]
        _require(clock.setdefault(t, stamp) == stamp, "разные даты или отсечки на сигнале")
        _put(threshold_groups[shape], slot, row)
    _require(threshold_groups.keys() == shapes, "неполная сетка порогов")
    for shape, slots in threshold_groups.items():
        _require(set(slots) == set(SLOTS) and len({row["key"] for row in slots.values()}) == 16,
                 f"неполный или повторный состав {shape}")
    for t, (signal, cutoff) in sorted(clock.items()):
        _require(_aware(cutoff).date().isoformat() == signal, "отсечка вне даты сигнала")
        if t > T_RANGE[0]:
            _require(clock[t - 1][0] < signal, "нарушена хронология сигналов")

    probabilities = defaultdict(dict)
    for row in pair_rows:
        shape = row["t"], row["group"], row["k"]
        pair = row["i"], row["j"]
        _require(shape in shapes and pair in PAIR_SET, "неверный ключ вероятности")
        hits_left, hits_right = (threshold_groups[shape][slot]["hits"] for slot in pair)
        lower, upper = 60 * max(0, hits_left + hits_right - 60), 60 * min(hits_left, hits_right)
        _require(row["IND"] == hits_left * hits_right and row["SORT"] == upper, "разошлись контроли IND или SORT")
        _require(all(type(row[name]) is int and lower <= row[name] <= upper and row[name] % 60 == 0
                     for name in ("SYNC", "SHIFT", "SORT")), "неверная частота исторической пары")
        _put(probabilities[shape], pair, tuple(row[name] for name in METHODS))
    _require(probabilities.keys() == shapes and all(len(p) == 120 for p in probabilities.values()),
             "неполная сетка вероятностей")

    expected_keys = {(t, key) for (t, _, _), key in metadata.items()}
    outcomes, states = {}, Counter()
    for row in outcome_rows:
        t, key = row["t"], row["key"]
        _require((t, key) in expected_keys, "исход вне зафиксированного состава")
        expected = clock[t + 1][0] if t < T_RANGE[-1] else "2021-12-31"
        _put(outcomes, (t, key), outcome_value(row, expected))
        states[row["state"]] += 1
    _require(outcomes.keys() == expected_keys, "неполная таблица исходов, включая UNKNOWN")

    presence = {}
    for row in presence_rows:
        t, key, flag = row["t"], row["key"], row["present_next"]
        _require((t, key) in expected_keys and (flag is None or type(flag) is int and flag in (0, 1)),
                 "неверный ключ или флаг следующей панели")
        _require(t != T_RANGE[-1] or flag is None, "следующая панель за правым краем")
        _put(presence, (t, key), flag)
    return threshold_groups, probabilities, clock, outcomes, presence, states


def ratio(num, den):
    return Fraction(num, den) if den else None


def _pair_totals(bits, predictions, slots):
    """Числители зафиксированных вероятностей по тем же парам, что и исходы."""
    picked = [bits[i] for i in slots]
    known, hit, known_pairs, joint, min_joint, max_joint = counts(picked)
    all_forecast = [0] * len(METHODS)
    obs_forecast = [0] * len(METHODS)
    for i, j in combinations(slots, 2):
        nums = predictions[i, j]
        observed = bits[i] is not None and bits[j] is not None
        for index, value in enumerate(nums):
            all_forecast[index] += value
            if observed:
                obs_forecast[index] += value
    return {
        "slots": len(picked), "known": known, "hit": hit, "pairs": comb(len(picked), 2),
        "known_pairs": known_pairs, "joint": joint, "min_joint": min_joint, "max_joint": max_joint,
        "forecast_full": tuple(all_forecast), "forecast_observed": tuple(obs_forecast),
    }


def _summary_totals(rows):
    names = ("slots", "known", "hit", "pairs", "known_pairs", "joint", "min_joint", "max_joint")
    return {
        **{name: sum(row[name] for row in rows) for name in names},
        **{field: tuple(sum(row[field][i] for row in rows) for i in range(len(METHODS)))
           for field in ("forecast_full", "forecast_observed")},
    }


def calibration_rates(totals, *, historical_hits, observed_historical_hits, k):
    n, known, hit = (totals[name] for name in ("slots", "known", "hit"))
    den, den_obs = totals["pairs"], totals["known_pairs"]
    joint_lower, joint_upper = ratio(totals["min_joint"], den), ratio(totals["max_joint"], den)
    joint_observed = ratio(totals["joint"], den_obs)
    out = {
        "slots": n, "known_slots": known, "hit": hit, "unknown_slots": n - known,
        "pairs": den, "known_pairs": den_obs, "joint": totals["joint"],
        "min_joint": totals["min_joint"], "max_joint": totals["max_joint"],
        "single_full_lower": ratio(hit, n), "single_full_upper": ratio(hit + n - known, n),
        "single_observed": ratio(hit, known), "single_rank_forecast": Fraction(k, 60),
        "single_hist_forecast_full": ratio(historical_hits, 60 * n),
        "single_hist_forecast_observed": ratio(observed_historical_hits, 60 * known),
        "joint_full_lower": joint_lower, "joint_full_upper": joint_upper, "joint_observed": joint_observed,
    }
    for basis, pred_full, pred_observed in (
        ("rank", out["single_rank_forecast"], out["single_rank_forecast"]),
        ("hist", out["single_hist_forecast_full"], out["single_hist_forecast_observed"]),
    ):
        out[f"single_{basis}_gap_full_lower"] = _subtract(out["single_full_lower"], pred_full)
        out[f"single_{basis}_gap_full_upper"] = _subtract(out["single_full_upper"], pred_full)
        out[f"single_{basis}_gap_observed"] = _subtract(out["single_observed"], pred_observed)
    for i, name in enumerate(METHODS):
        full, obs = ratio(totals["forecast_full"][i], 3600 * den), ratio(totals["forecast_observed"][i], 3600 * den_obs)
        out[f"{name}_forecast_full"] = full
        out[f"{name}_forecast_observed"] = obs
        out[f"{name}_gap_full_lower"] = joint_lower - full if joint_lower is not None and full is not None else None
        out[f"{name}_gap_full_upper"] = joint_upper - full if joint_upper is not None and full is not None else None
        out[f"{name}_gap_observed"] = joint_observed - obs if joint_observed is not None and obs is not None else None
    return out


def _subtract(left, right):
    return left - right if left is not None and right is not None else None


def summarize_presence(records):
    """Четыре непересекающихся слоя пар и сдвиг на общем наборе дат."""
    compared = [row for row in records if row["selected"] is not None]
    all_stats = _summary_totals([row["total"] for row in compared])
    select_stats = _summary_totals([row["selected"] for row in compared])
    a, s = all_stats, select_stats
    obs_all, obs_select = ratio(a["joint"], a["known_pairs"]), ratio(s["joint"], s["known_pairs"])
    shift_obs = _subtract(obs_select, obs_all)
    all_lower, all_upper = ratio(a["min_joint"], a["pairs"]), ratio(a["max_joint"], a["pairs"])
    equal_shift = [shift_bounds(row["kept"], row["excluded"], row["total"]["pairs"], row["selected"]["pairs"])
                   for row in compared]
    pooled_shift = [shift_bounds(row["kept"], row["excluded"], a["pairs"], s["pairs"]) for row in compared]
    full_equal_lower = ratio(sum(x[0] for x in equal_shift), len(compared))
    full_equal_upper = ratio(sum(x[1] for x in equal_shift), len(compared))
    full_pool_lower = sum((x[0] for x in pooled_shift), Fraction()) if compared else None
    full_pool_upper = sum((x[1] for x in pooled_shift), Fraction()) if compared else None

    out = {
        "dates_compared": len(compared),
        "unknown_presence_dates": sum(row["reason"] in ("RIGHT_EDGE", "UNKNOWN_PRESENCE") for row in records),
        "fewer_than_two_dates": sum(row["reason"] == "FEWER_THAN_TWO" for row in records),
        "all_pairs": a["pairs"], "all_observed_pairs": a["known_pairs"], "all_joint_observed": a["joint"],
        "kept_pairs": s["pairs"], "kept_observed_pairs": s["known_pairs"], "kept_joint_observed": s["joint"],
        "kept_missing_price_pairs": s["pairs"] - s["known_pairs"],
        "excluded_observed_price_pairs": a["known_pairs"] - s["known_pairs"],
        "excluded_missing_price_pairs": (a["pairs"] - a["known_pairs"]) - (s["pairs"] - s["known_pairs"]),
        "all_observed_rate": obs_all, "kept_observed_rate": obs_select, "selection_change_observed": shift_obs,
        "all_full_lower": all_lower, "all_full_upper": all_upper,
        "kept_full_pooled_lower": ratio(s["min_joint"], s["pairs"]),
        "kept_full_pooled_upper": ratio(s["max_joint"], s["pairs"]),
        "missing_price_change_lower": _subtract(obs_all, all_upper),
        "missing_price_change_upper": _subtract(obs_all, all_lower),
        "selection_change_full_equal_lower": full_equal_lower,
        "selection_change_full_equal_upper": full_equal_upper,
        "selection_change_full_pooled_lower": full_pool_lower,
        "selection_change_full_pooled_upper": full_pool_upper,
    }
    for m, method in enumerate(METHODS):
        all_obs = ratio(a["forecast_observed"][m], 3600 * a["known_pairs"])
        kept_obs = ratio(s["forecast_observed"][m], 3600 * s["known_pairs"])
        pf_obs = _subtract(kept_obs, all_obs)
        pf_full = ratio(sum(
            Fraction(row["selected"]["forecast_full"][m], 3600 * row["selected"]["pairs"])
            - Fraction(row["total"]["forecast_full"][m], 3600 * row["total"]["pairs"])
            for row in compared
        ), len(compared))
        out[f"{method}_forecast_all_observed"] = all_obs
        out[f"{method}_forecast_kept_observed"] = kept_obs
        out[f"{method}_gap_shift_observed"] = _subtract(shift_obs, pf_obs)
        out[f"{method}_forecast_shift_full_equal"] = pf_full
        out[f"{method}_gap_shift_full_equal_lower"] = _subtract(full_equal_lower, pf_full)
        out[f"{method}_gap_shift_full_equal_upper"] = _subtract(full_equal_upper, pf_full)
    return out


def _presence_case(bits, probs, total, flags, t):
    selected, kept, excluded = None, [], []
    missing_flag = flags.count(None)
    if missing_flag:
        reason = "RIGHT_EDGE" if t == T_RANGE[-1] else "UNKNOWN_PRESENCE"
    else:
        slots = [slot for slot, flag in enumerate(flags) if flag == 1]
        if len(slots) < 2:
            reason = "FEWER_THAN_TWO"
        else:
            reason = ""
            kept = [bits[i] for i in slots]
            excluded = [bit for bit, flag in zip(bits, flags, strict=True) if flag == 0]
            selected = _pair_totals(bits, probs, slots)
    return {
        "reason": reason, "total": total, "selected": selected, "kept": kept, "excluded": excluded,
        "unknown_presence_slots": missing_flag, "known_absent_slots": flags.count(0),
    }


def _presence_view(case):
    a, s = case["total"], case["selected"]
    if s is None:
        lower = upper = observed = None
    else:
        lower, upper = shift_bounds(case["kept"], case["excluded"], a["pairs"], s["pairs"])
        observed = _subtract(ratio(s["joint"], s["known_pairs"]), ratio(a["joint"], a["known_pairs"]))
    status = "UNDEFINED" if case["reason"] == "FEWER_THAN_TWO" else "UNKNOWN" if s is None else "OK"
    return {
        "status": status, "reason": case["reason"],
        "unknown_presence_slots": case["unknown_presence_slots"], "known_absent_slots": case["known_absent_slots"],
        "all_pairs": a["pairs"], "all_observed_pairs": a["known_pairs"], "all_joint": a["joint"],
        "all_min_joint": a["min_joint"], "all_max_joint": a["max_joint"],
        "kept_pairs": s["pairs"] if s is not None else None,
        "kept_observed_pairs": s["known_pairs"] if s is not None else None,
        "kept_joint": s["joint"] if s is not None else None,
        "kept_min_joint": s["min_joint"] if s is not None else None,
        "kept_max_joint": s["max_joint"] if s is not None else None,
        "selection_change_observed": observed,
        "selection_change_full_lower": lower, "selection_change_full_upper": upper,
    }


def multiplicity(frequency):
    rows, at_least = [], []
    for group in GROUPS:
        block = [row for row in frequency if row["group"] == group and row["k"] == 6]
        ranges = [(row["hit"], row["hit"] + 16 - row["known"]) for row in block]
        for hits in range(17):
            guaranteed = sum(low == high == hits for low, high in ranges)
            rows.append({
                "group": group, "hits": hits, "fully_known_exact_dates": guaranteed,
                "min_dates": guaranteed, "max_dates": sum(low <= hits <= high for low, high in ranges),
                "dates_with_observed_hit_count": sum(low == hits for low, _ in ranges),
            })
        at_least.append({
            "group": group, "dates": len(block), "fully_observed_dates": sum(low == high for low, high in ranges),
            "min_dates_with_at_least_4": sum(low >= 4 for low, _ in ranges),
            "max_dates_with_at_least_4": sum(high >= 4 for _, high in ranges),
            "max_hit_lower": max(low for low, _ in ranges),
            "max_hit_upper": max(high for _, high in ranges),
        })
    return rows, at_least


def analyze(threshold_rows, pair_rows, outcome_rows, presence_rows):
    thresholds, probabilities, clock, outcomes, presence, states = prepare(
        threshold_rows, pair_rows, outcome_rows, presence_rows
    )
    frequency, calibration, presence_by_date = [], [], []
    by_group, selected_by_group = defaultdict(list), defaultdict(list)
    examples = []
    for t, group, k in product(T_RANGE, GROUPS, K_VALUES):
        shape = t, group, k
        lines = [thresholds[shape][slot] for slot in SLOTS]
        keys = [row["key"] for row in lines]
        values = [outcomes[t, key] for key in keys]
        bits = [int(value <= line["threshold"]) if value is not None else None
                for value, line in zip(values, lines, strict=True)]
        probs = probabilities[shape]
        total = _pair_totals(bits, probs, SLOTS)
        labels = {"t": t, "group": group, "k": k}
        frequency.append({**labels, **{name: total[name] for name in FREQ_NAMES}})
        ties = {
            "history_hits_sum": sum(row["hits"] for row in lines),
            "known_slots_history_hits_sum": sum(row["hits"] for row, bit in zip(lines, bits, strict=True) if bit is not None),
            "history_threshold_expansions": sum(row["hits"] > k for row in lines),
            "outcome_threshold_equalities": sum(value == row["threshold"] for value, row in zip(values, lines, strict=True)),
        }
        by_group[group, k].append((total, ties))
        calibration.append({
            **labels, "signal": clock[t][0], **ties,
            **calibration_rates(total, historical_hits=ties["history_hits_sum"],
                                observed_historical_hits=ties["known_slots_history_hits_sum"], k=k),
        })
        flags = [presence.get((t, key)) for key in keys]
        case = _presence_case(bits, probs, total, flags, t)
        selected_by_group[group, k].append(case)
        presence_by_date.append({**labels, "signal": clock[t][0], **_presence_view(case)})
        if shape == (425, "FIRST", 6):
            for slot in (0, 1):
                line = lines[slot]
                examples.append({**labels, "slot": slot, "key": keys[slot], "signal": clock[t][0],
                                 "threshold": line["threshold"], "value": values[slot], "bit": bits[slot]})

    cal_summary, pres_summary = [], []
    for group, k in product(GROUPS, K_VALUES):
        block = by_group[group, k]
        totals = _summary_totals([t for t, _ in block])
        ties_total = Counter()
        for _, ties in block:
            ties_total.update(ties)
        cal_summary.append({
            "group": group, "k": k, "dates": len(block), **dict(ties_total),
            **calibration_rates(totals, historical_hits=ties_total["history_hits_sum"],
                                observed_historical_hits=ties_total["known_slots_history_hits_sum"], k=k),
        })
        pres_summary.append({"group": group, "k": k, **summarize_presence(selected_by_group[group, k])})

    distribution, at_least_4 = multiplicity(frequency)
    right_edge = [row for row in presence_by_date if row["t"] == T_RANGE[-1]]
    example = {"members": examples,
               "probabilities": dict(zip(METHODS, (Fraction(n, 3600) for n in probabilities[425, "FIRST", 6][0, 1]), strict=True))}
    return {
        "frequency": frequency, "calibration": calibration, "calibration_summary": cal_summary,
        "multiplicity": distribution, "presence_by_date": presence_by_date, "presence_summary": pres_summary,
        "at_least_four": at_least_4, "right_edge": right_edge, "example": example, "states": dict(sorted(states.items())),
    }
