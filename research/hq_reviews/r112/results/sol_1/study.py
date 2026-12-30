"""Оценка на общем наборе пар и разложение разностей потерь."""

from collections import Counter
from math import fsum


CONTROLS = ("IND", "SHIFT", "SORT")
TOP = 5


def mean(total, count):
    return total / count if count else None


def sign(value):
    if value is None:
        return "UNKNOWN"
    if value < 0:
        return "NEGATIVE"
    if value > 0:
        return "POSITIVE"
    return "ZERO"


def loss_parts(p, q, actual):
    """Разность потерь SYNC минус контроль, квадраты и перекрестный член."""
    difference = p - q
    delta = difference * ((p - actual) + (q - actual))
    forecast_square = difference * (p + q)
    cross = -2 * actual * difference
    return delta, forecast_square, cross


def mode_scores(block, forecasts, values):
    from dispersion import score

    scores = []
    for mode, spreads in forecasts.items():
        count, sse, predicted, realised = score(spreads, values)
        missed = len(spreads) - count
        scores.append(dict(
            t=block["t"], group=block["group"], mode=mode, known_pairs=count,
            sse=sse, pred_sum=predicted, actual_sum=realised,
            signal=block["signal"], outcome_end=block["outcome_end"],
            mse=mean(sse, count), mean_signed_error=mean(fsum((predicted, -realised)), count),
            unknown_pairs=missed, mean_status="OK" if count else "UNKNOWN",
            full_status="UNKNOWN" if missed else "OK",
            reason="MISSING_OUTCOME" if missed else "",
        ))
    return scores


def _largest(rows):
    return sorted(
        rows, key=lambda row: (-abs(row["delta_sse"]), row.get("t", -1), row.get("i", -1), row.get("j", -1))
    )[:TOP]


def _pair_attribution(pairs, realisations, keys, forecasts, control):
    attributed = []
    for (i, j), actual, p, q in zip(pairs, realisations, forecasts["SYNC"], forecasts[control], strict=True):
        if actual is not None:
            delta, square, cross = loss_parts(p, q, actual)
            attributed.append(dict(
                i=i, j=j, key_i=keys[i], key_j=keys[j], pred_sync=p, pred_other=q, actual=actual,
                delta_sse=delta, forecast_square_sse=square, cross_sse=cross,
            ))
    return attributed


def compare_block(block, forecasts, keys, values, scores):
    from dispersion import _actual_spreads
    from inputs import PAIRS

    comparisons, largest = [], []
    indexed = {row["mode"]: row for row in scores}
    actuals = _actual_spreads(values)
    sync = indexed["SYNC"]
    for mode in CONTROLS:
        rows = _pair_attribution(PAIRS, actuals, keys, forecasts, mode)
        other = indexed[mode]
        if not (len(rows) == sync["known_pairs"] == other["known_pairs"]):
            raise ValueError(f'STOP: способы используют разные пары, {block["t"]}/{block["group"]}')
        largest.extend(dict(block, control=mode, **item) for item in _largest(rows))
        delta, square, cross, absolute = (
            fsum(r["delta_sse"] for r in rows),
            fsum(r["forecast_square_sse"] for r in rows),
            fsum(r["cross_sse"] for r in rows),
            fsum(abs(r["delta_sse"]) for r in rows),
        )
        comparisons.append(dict(
            **block, control=mode, known_pairs=len(rows), unknown_pairs=sync["unknown_pairs"],
            sync_sse=sync["sse"], other_sse=other["sse"], delta_sse=delta, delta_mse=mean(delta, len(rows)),
            delta_signed_error=mean(fsum((sync["pred_sum"], -other["pred_sum"])), len(rows)),
            forecast_square_sse=square, cross_sse=cross, absolute_pair_sse=absolute,
            decomposition_residual=fsum((delta, -square, -cross)),
            direct_residual=fsum((delta, -sync["sse"], other["sse"])),
            sign=sign(mean(delta, len(rows))), reason="MISSING_OUTCOME" if sync["unknown_pairs"] else "",
        ))
    return comparisons, largest


def _totals(rows):
    count = sum(r["known_pairs"] for r in rows)
    sse, pred, actual = (fsum(r[field] for r in rows) for field in ("sse", "pred_sum", "actual_sum"))
    return dict(
        known_pairs=count, unknown_pairs=sum(r["unknown_pairs"] for r in rows),
        sse=sse, pred_sum=pred, actual_sum=actual, mse=mean(sse, count),
        mean_pred=mean(pred, count), mean_actual=mean(actual, count),
        mean_signed_error=mean(fsum((pred, -actual)), count),
    )


def _comparison_total(rows):
    count = sum(r["known_pairs"] for r in rows)
    delta = fsum(r["delta_sse"] for r in rows)
    return dict(
        known_pairs=count, delta_sse=delta, delta_mse=mean(delta, count),
        forecast_square_sse=fsum(r["forecast_square_sse"] for r in rows),
        cross_sse=fsum(r["cross_sse"] for r in rows),
        absolute_date_sse=fsum(abs(r["delta_sse"]) for r in rows),
        absolute_pair_sse=fsum(r["absolute_pair_sse"] for r in rows),
        dated_signs=dict(Counter(r["sign"] for r in rows)),
    )


def delete_blocks(rows, level):
    if level == "date":
        key = "outcome_end"
    elif level == "outcome_year":
        key = "outcome_year"
    else:
        raise ValueError("Ожидается исключение даты или календарного года исхода")

    before_count = sum(r["known_pairs"] for r in rows)
    before_sign = sign(mean(fsum(r["delta_sse"] for r in rows), before_count))
    result = []
    for block in sorted({r[key] for r in rows}):
        removed = [r for r in rows if r[key] == block]
        remaining = [r for r in rows if r[key] != block]
        excluded_count = sum(r["known_pairs"] for r in removed)
        count = sum(r["known_pairs"] for r in remaining)
        delta = fsum(r["delta_sse"] for r in remaining)
        value = mean(delta, count)
        after = sign(value)
        result.append(dict(
            group=rows[0]["group"], level=level, omitted=block,
            omitted_signals=len(removed), omitted_known_pairs=excluded_count,
            omitted_delta_sse=fsum(r["delta_sse"] for r in removed),
            remaining_signals=len(remaining), remaining_known_pairs=count,
            remaining_delta_sse=delta, remaining_delta_mse=value, full_sign=before_sign, remaining_sign=after,
            sign_changed=None if "UNKNOWN" in (before_sign, after) else before_sign != after,
            reason="NO_KNOWN_PAIRS" if value is None else "",
        ))
    return result


def _sensitivity_summary(rows):
    available = [r for r in rows if r["remaining_delta_mse"] is not None]
    return dict(
        trials=len(rows), sign_counts=dict(Counter(r["remaining_sign"] for r in rows)),
        minimum=min(available, key=lambda r: r["remaining_delta_mse"], default=None),
        maximum=max(available, key=lambda r: r["remaining_delta_mse"], default=None),
        changes=[r for r in rows if r["sign_changed"]],
    )


def _contribution(kind, rank, row, total):
    unit_total = total["absolute_pair_sse"] if kind == "pair" else total["absolute_date_sse"]
    gross = abs(row["delta_sse"]) if kind == "pair" else row["absolute_pair_sse"]
    return dict(
        level=kind, rank=rank, t=row["t"], group=row["group"], control=row["control"],
        signal=row["signal"], outcome_end=row["outcome_end"],
        i=row.get("i"), j=row.get("j"), key_i=row.get("key_i"), key_j=row.get("key_j"),
        known_pairs=row.get("known_pairs", 1), pred_sync=row.get("pred_sync"), pred_other=row.get("pred_other"),
        actual=row.get("actual"), delta_sse=row["delta_sse"],
        forecast_square_sse=row["forecast_square_sse"], cross_sse=row["cross_sse"],
        unit_abs_share=mean(abs(row["delta_sse"]), unit_total),
        absolute_pair_share=mean(gross, total["absolute_pair_sse"]),
        reason="ZERO_ABSOLUTE_CONTRIBUTION" if not unit_total else "",
    )


def analyze(members, signals, forecasts, outcomes, ends):
    from inputs import GROUPS, MODES

    score_rows, comparisons, candidates = [], [], []
    examples = None
    for (t, group), keys in sorted(members.items()):
        members_outcomes = [outcomes[t, key]["value"] for key in keys]
        block = dict(
            t=t, group=group, signal=signals[t].isoformat(),
            outcome_end=ends[t].isoformat(), outcome_year=ends[t].year,
        )
        methods = forecasts[t, group]
        scores = mode_scores(block, methods, members_outcomes)
        changes, largest = compare_block(block, methods, keys, members_outcomes, scores)
        score_rows.extend(scores)
        comparisons.extend(changes)
        candidates.extend(largest)
        if (t, group) == (425, "FIRST"):
            examples = dict(
                **block, key_i=keys[0], key_j=keys[1], values=members_outcomes[:2],
                forecasts={mode: values[0] for mode, values in methods.items()},
            )

    summary, sensitivity, contributions = {}, [], []
    for group in GROUPS:
        group_scores = [r for r in score_rows if r["group"] == group]
        group_comparisons = [r for r in comparisons if r["group"] == group]
        group_pairs = [r for r in candidates if r["group"] == group]
        group_summary = dict(
            modes={mode: _totals([r for r in group_scores if r["mode"] == mode]) for mode in MODES},
            controls={}, stability={},
            affected_dates=sum(r["unknown_pairs"] > 0 for r in group_scores if r["mode"] == "SYNC"),
        )
        for control in CONTROLS:
            dates = [r for r in group_comparisons if r["control"] == control]
            pairs = [r for r in group_pairs if r["control"] == control]
            values = _comparison_total(dates)
            top = {}
            for kind, source in (("pair", pairs), ("date", dates)):
                top[kind] = [_contribution(kind, rank, r, values) for rank, r in enumerate(_largest(source), 1)]
                contributions.extend(top[kind])
            group_summary["controls"][control] = dict(values, largest=top)
            if control == "IND":
                for level in ("date", "outcome_year"):
                    excluded = delete_blocks(dates, level)
                    sensitivity.extend(excluded)
                    group_summary["stability"][level] = _sensitivity_summary(excluded)
        summary[group] = group_summary

    receipt = dict(
        groups=summary, matrix_count=len(members), signal_count=len(signals),
        first_signal=min(signals.values()).isoformat(), last_signal=max(signals.values()).isoformat(),
        first_outcome=min(ends.values()).isoformat(), last_outcome=max(ends.values()).isoformat(),
        states=dict(Counter(r["state"] for r in outcomes.values())),
        unknown_sources=dict(Counter(r["source"] for r in outcomes.values() if r["value"] is None)),
        max_decomposition_residual=max(abs(row["decomposition_residual"]) for row in comparisons),
        max_direct_residual=max(abs(row["direct_residual"]) for row in comparisons),
        example=examples,
    )
    return score_rows, comparisons, contributions, sensitivity, receipt
