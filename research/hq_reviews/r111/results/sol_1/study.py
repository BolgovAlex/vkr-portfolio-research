"""Моменты при трех спариваниях и смене окна на общих ключах."""

from collections import Counter
from math import fsum, sqrt
from statistics import median

MODES = ("SYNC", "SHIFT", "SORT")
MEASURES = ("trace", "trace_square", "dimension", "mean_cov")


def reshape(matrix, mode):
    if mode == "SYNC":
        return [row[:] for row in matrix]
    if mode == "SHIFT":
        n = len(matrix)
        return [[matrix[(s + 7 * j) % n][j] for j in range(len(matrix[0]))] for s in range(n)]
    if mode == "SORT":
        columns = [sorted(col) for col in zip(*matrix)]
        return [[column[s] for column in columns] for s in range(len(matrix))]
    raise ValueError(f"STOP: неизвестное спаривание {mode}")


def describe(means, cov):
    from moments import dimension

    d = len(cov)
    variances = [cov[i][i] for i in range(d)]
    pairs = [cov[i][j] for i in range(d) for j in range(i + 1, d)]
    diag_square = fsum(v * v for v in variances)
    offdiag_square = 2 * fsum(v * v for v in pairs)
    trace_square = fsum((diag_square, offdiag_square))
    effective = dimension(cov)
    pooled_mean = fsum(means) / d if d else None
    return dict(
        trace=fsum(variances), trace_square=trace_square, dimension=effective,
        mean_cov=fsum(pairs) / len(pairs) if pairs else None,
        diag_square=diag_square, offdiag_square=offdiag_square,
        offdiag_share=offdiag_square / trace_square if trace_square else None,
        mean_return=pooled_mean,
        mean_range=max(means) - min(means) if d else None,
        mean_std=sqrt(fsum((mu - pooled_mean) ** 2 for mu in means) / d) if d else None,
        min_variance=min(variances) if d else None, max_variance=max(variances) if d else None,
        undefined_dimension=("ZERO_COV" if d else "NO_COMMON_KEYS") if effective is None else "",
        undefined_mean_cov="LESS_THAN_TWO_COLUMNS" if d < 2 else "",
    )


def compare_modes(matrices):
    from moments import moments

    rows, sync = [], {}
    for (t, group), matrix in sorted(matrices.items()):
        distributions = [sorted(col) for col in zip(*matrix)]
        old_means = old_variances = None
        for mode in MODES:
            shifted = reshape(matrix, mode)
            if [sorted(col) for col in zip(*shifted)] != distributions:
                raise ValueError(f"STOP: {mode} изменил одномерную выборку {t}/{group}")
            means, cov = moments(shifted)
            variances = [cov[i][i] for i in range(len(cov))]
            stats = describe(means, cov)
            if mode == "SYNC":
                sync[t, group] = stats
                old_means, old_variances = means, variances
            rows.append(dict(
                t=t, group=group, mode=mode, **stats,
                max_mean_delta=max(abs(a - b) for a, b in zip(means, old_means, strict=True)),
                max_variance_delta=max(abs(a - b) for a, b in zip(variances, old_variances, strict=True)),
            ))
    return rows, sync


def split_measure(result, field, full1, full2, shared1, shared2):
    a, b = full1[field], full2[field]
    c, d = (shared1[field], shared2[field]) if shared1 is not None else (None, None)
    if a is None or b is None:
        total = None
    else:
        total = fsum((b, -a))
    if None in (a, b, c, d):
        window = removed = entered = composition = residual = None
    else:
        window, removed, entered = fsum((d, -c)), fsum((c, -a)), fsum((b, -d))
        composition = fsum((removed, entered))
        residual = fsum((total, -window, -composition))
    result.update({
        f"{field}_old_full": a, f"{field}_new_full": b, f"{field}_old_common": c, f"{field}_new_common": d,
        f"{field}_total": total, f"{field}_window": window, f"{field}_remove": removed,
        f"{field}_enter": entered, f"{field}_composition": composition, f"{field}_residual": residual,
    })


def _max_element(keys, first, second, diagonal):
    pairs = [(i, j) for i in range(len(keys)) for j in range(i if diagonal else i + 1, len(keys))]
    if not pairs:
        return None
    return max(pairs, key=lambda ix: abs(second[ix[0]][ix[1]] - first[ix[0]][ix[1]]))


def _pair_detail(prefix, keys, indices, first, second, numerators=None):
    if indices is None:
        return {prefix + field: None for field in ("key_i", "key_j", "old", "new", "delta", "numerator")}
    i, j = indices
    return {
        prefix + "key_i": keys[i], prefix + "key_j": keys[j],
        prefix + "old": first[i][j], prefix + "new": second[i][j],
        prefix + "delta": second[i][j] - first[i][j],
        prefix + "numerator": numerators[i][j] if numerators is not None else None,
    }


def compare_window(t, group, old_keys, old_rows, new_keys, new_rows, full1, full2):
    from moments import moments
    from rolling import common_columns, replace_first

    keys, old, new = common_columns(old_keys, old_rows, new_keys, new_rows)
    others = (len(old_keys) - len(keys), len(new_keys) - len(keys))
    new_index = {key: i for i, key in enumerate(new_keys)}
    shifted = sum(i != new_index[key] for i, key in enumerate(old_keys) if key in new_index)
    result = dict(
        t=t, next_t=t + 1, group=group, kept=len(keys), removed=others[0], entered=others[1], shifted=shifted,
        remove_s=t - 61, add_s=t - 1, common_status="OK" if keys else "UNKNOWN",
    )
    old_summary = new_summary = None
    cov1 = cov2 = rolling = numerators = None
    mean_error = denominator = None
    if not keys:
        update_status, reason = "UNKNOWN", "NO_COMMON_KEYS"
    else:
        means1, cov1 = moments(old)
        means2, cov2 = moments(new)
        old_summary, new_summary = describe(means1, cov1), describe(means2, cov2)
        if old[1:] == new[:-1]:
            update_status, reason = "OK", ""
            updated_means, rolling, numerators, denominator = replace_first(old, new[-1])
            mean_error = max(abs(a - b) for a, b in zip(updated_means, means2, strict=True))
        else:
            update_status, reason = "UNKNOWN", "OVERLAP_VALUES_DIFFER"
    result.update(
        update_status=update_status, update_reason=reason, update_mean_abs_error=mean_error,
        update_denominator=denominator,
    )
    for field in MEASURES:
        split_measure(result, field, full1, full2, old_summary, new_summary)
    for tag, diagonal in (("change_", True), ("cross_change_", False)):
        change = _max_element(keys, cov1, cov2, diagonal) if keys else None
        result.update(_pair_detail(tag, keys, change, cov1, cov2, numerators))
    idx = _max_element(keys, cov2, rolling, True) if rolling is not None else None
    result.update(_pair_detail("update_", keys, idx, cov2, rolling, numerators))
    if keys:
        distance = sqrt(fsum(
            (a - b) ** 2 for row1, row2 in zip(cov1, cov2, strict=True) for a, b in zip(row1, row2, strict=True)
        ))
    else:
        distance = None
    result["common_cov_frobenius_delta"] = distance
    return result


def compare_windows(matrices, members, sync):
    out = []
    for t, group in sorted(matrices):
        a, b = (t, group), (t + 1, group)
        if b in matrices:
            out.append(compare_window(t, group, members[a], matrices[a], members[b], matrices[b], sync[a], sync[b]))
    return out


def statistics(values):
    actual = [v for v in values if v is not None]
    if not actual:
        return dict(n=0, mean=None, median=None, minimum=None, maximum=None)
    return dict(n=len(actual), mean=fsum(actual) / len(actual), median=median(actual), minimum=min(actual), maximum=max(actual))


def _mode_summary(rows):
    fields = (*MEASURES, "diag_square", "offdiag_square", "offdiag_share",
              "mean_range", "mean_std", "min_variance", "max_variance")
    return {f: statistics([row[f] for row in rows]) for f in fields}


def _overlap_summary(rows):
    changed = [r for r in rows if r["removed"] or r["entered"]]
    changes = {field: {
        part: statistics([abs(r[f"{field}_{part}"]) if r[f"{field}_{part}"] is not None else None for r in rows])
        for part in ("total", "window", "composition", "remove", "enter", "residual")
    } for field in MEASURES}
    return dict(
        transitions=len(rows), full_overlap=sum(r["removed"] == r["entered"] == 0 for r in rows),
        changing=len(changed),
        min_common=min(row["kept"] for row in rows), max_common=max(row["kept"] for row in rows),
        shifted_positions=sum(row["shifted"] for row in rows),
        update_status=dict(Counter(row["update_status"] for row in rows)),
        max_mean_update_error=max(
            (r["update_mean_abs_error"] for r in rows if r["update_mean_abs_error"] is not None), default=None
        ),
        changing_dimension=statistics([
            abs(r["dimension_composition"]) if r["dimension_composition"] is not None else None for r in changed
        ]),
        magnitude=changes,
    )


def _biggest(rows, field):
    candidates = [r for r in rows if r[field] is not None]
    return max(candidates, key=lambda row: abs(row[field])) if candidates else None


def analyze(calendar, members, matrices):
    from inputs import GROUPS

    mode_rows, sync = compare_modes(matrices)
    movements = compare_windows(matrices, members, sync)
    evaluated = [e for e in calendar.values() if e["status"] == "READY"]
    years = Counter(r["return_month"][:4] for r in evaluated)
    dimensions = {(r["t"], r["group"], r["mode"]): r["dimension"] for r in mode_rows}
    summary_modes, summary_windows = {}, {}
    for group in GROUPS:
        group_rows = [r for r in mode_rows if r["group"] == group]
        summary_modes[group] = {
            mode: _mode_summary([r for r in group_rows if r["mode"] == mode]) for mode in MODES
        }
        paired = {}
        for mode in ("SHIFT", "SORT"):
            deltas = [
                dimensions[t, group, mode] - dimensions[t, group, "SYNC"]
                for t, g in sync if g == group and dimensions[t, group, "SYNC"] is not None
                and dimensions[t, group, mode] is not None
            ]
            paired[mode] = dict(
                **statistics(deltas), increased=sum(v > 0 for v in deltas),
                decreased=sum(v < 0 for v in deltas), unchanged=sum(v == 0 for v in deltas),
            )
        summary_modes[group]["paired_dimension"] = paired
        summary_windows[group] = _overlap_summary([r for r in movements if r["group"] == group])
    first_t = min(t for t, _ in matrices)
    dates = sorted((t, row["signal"]) for t, row in calendar.items() if row["status"] == "READY")
    receipt = dict(
        calendar_status=dict(Counter(row["status"] for row in calendar.values())),
        date_count=len(evaluated), first_t=dates[0][0], first_signal=dates[0][1], last_t=dates[-1][0],
        last_signal=dates[-1][1], full_calendar_years_with_input=sorted(y for y, count in years.items() if count == 12),
        first_return_month=calendar[dates[0][0]]["return_month"], last_return_month=calendar[dates[-1][0]]["return_month"],
        matrix_count=len(matrices), transition_count=len(movements),
        modes=summary_modes, windows=summary_windows,
        max_mean_drift=max(r["max_mean_delta"] for r in mode_rows),
        max_variance_drift=max(r["max_variance_delta"] for r in mode_rows),
        max_update_mean_error=max(
            (x["max_mean_update_error"] for x in summary_windows.values() if x["max_mean_update_error"] is not None),
            default=None,
        ),
        worst_update=_biggest(movements, "update_delta"),
        worst_covariance_move=_biggest(movements, "cross_change_delta"),
        worst_matrix_element_move=_biggest(movements, "change_delta"),
        biggest_dimension_composition=_biggest(movements, "dimension_composition"),
        example=[r for r in mode_rows if r["t"] == first_t and r["group"] == "FIRST"],
    )
    return mode_rows, movements, receipt
