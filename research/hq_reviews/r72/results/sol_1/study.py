"""Декомпозиция относительных цен и частоты на общих ключах"""

from collections import defaultdict
from fractions import Fraction as F
from typing import Any

from adapter import EDGE_BP, band_of


MODES = ("source", "0", "1", "2")
ACTIVITIES = ("ALL", "ACTIVE", "INACTIVE")
RANK = {"BELOW": -1, "INSIDE": 0, "ABOVE": 1}
STAGES = ("scale", "rounding", "total")


def sign(value):
    return int(value > 0) - int(value < 0)


def transition(first, last):
    if first == last:
        return "UNCHANGED"
    if first == "INSIDE":
        return "OUT"
    if last == "INSIDE":
        return "IN"
    return "OPPOSITE_SIDE"


def decompose(source_first: int, source_last: int, first: int, last: int, scale_start: F, scale_end: F) -> dict:
    source = F(source_last, source_first)
    scale_ratio = scale_end / scale_start
    continuous = source * scale_ratio
    observed = F(last, first)
    source_bp, continuous_bp, observed_bp = (10_000 * (ratio - 1) for ratio in (source, continuous, observed))
    source_band, continuous_band, observed_band = map(band_of, (source_bp, continuous_bp, observed_bp))
    scale_change = transition(source_band, continuous_band)
    rounding_change = transition(continuous_band, observed_band)
    total_change = transition(source_band, observed_band)
    return dict(
        source_multiplier=source, scale_ratio=scale_ratio, continuous_multiplier=continuous,
        rounding_multiplier=observed / continuous, observed_multiplier=observed,
        continuous_scale_min=F(19, 20) / source, continuous_scale_max=F(21, 20) / source,
        source_bp=source_bp, continuous_bp=continuous_bp, change_bp=observed_bp,
        scale_effect_bp=continuous_bp - source_bp, rounding_effect_bp=observed_bp - continuous_bp,
        lower_bp=observed_bp + EDGE_BP, upper_bp=EDGE_BP - observed_bp,
        source_band=source_band, continuous_band=continuous_band, band=observed_band,
        scale_transition=scale_change, rounding_transition=rounding_change, total_transition=total_change,
        scale_boundaries=abs(RANK[source_band] - RANK[continuous_band]),
        rounding_boundaries=abs(RANK[continuous_band] - RANK[observed_band]),
        total_boundaries=abs(RANK[source_band] - RANK[observed_band]),
        rounding_only_change=scale_change == "UNCHANGED" and rounding_change != "UNCHANGED",
        rounding_cancels_scale=scale_change != "UNCHANGED" and rounding_change != "UNCHANGED" and total_change == "UNCHANGED",
        source_direction=sign(source_bp), continuous_direction=sign(continuous_bp), direction=sign(observed_bp),
    )


def known_prices(quote, modes):
    return all(quote.get(mode) is not None for mode in modes)


def observations(keys, prices, scales):
    result = []
    for (signal, sid), (execution, active) in sorted(keys.items()):
        first = prices["signal", signal, sid]
        last = prices["execution", signal, sid]
        missing = [phase for phase, row in (("signal", first), ("execution", last)) if not known_prices(row, MODES)]
        for mode in MODES:
            row: dict[str, Any] = dict(
                signal=signal, execution=execution, security_id=sid, regime=mode,
                activity="ACTIVE" if active else "INACTIVE", status="UNKNOWN" if missing else "OK",
                missing_phases=" ".join(missing),
            )
            if not missing:
                start = F(1) if mode == "source" else scales[mode, signal]
                end = F(1) if mode == "source" else scales[mode, execution]
                row.update(decompose(first["source"], last["source"], first[mode], last[mode], start, end))
            result.append(row)
    return result


def frequencies(rows, signal, mode, activity, single_window) -> dict[str, Any]:
    valid = [row for row in rows if row["status"] == "OK"]
    n = len(valid)
    below = sum(row["band"] == "BELOW" for row in valid)
    above = sum(row["band"] == "ABOVE" for row in valid)
    counts = dict(
        scope="WINDOW" if single_window else "ALL_WINDOWS", signal=signal, regime=mode, activity=activity,
        comparison_status="OK" if n else "UNKNOWN", expected_pairs=len(rows), common_pairs=n,
        unknown_pairs=len(rows) - n, below=below, inside=n - below - above, above=above, outside=below+above,
        outside_key_fraction=F(below+above, n) if n else None,
        rounding_only_changes=sum(row["rounding_only_change"] for row in valid),
        rounding_cancels_scale=sum(row["rounding_cancels_scale"] for row in valid),
        direction_changes=sum(row["source_direction"] != row["direction"] for row in valid),
        opposite_nonzero_directions=sum(row["source_direction"] * row["direction"] < 0 for row in valid),
    )
    for stage in STAGES:
        outcomes = [row[f"{stage}_transition"] for row in valid]
        counts.update({
            f"{stage}_changed_keys": sum(outcome != "UNCHANGED" for outcome in outcomes),
            f"{stage}_went_out": outcomes.count("OUT"), f"{stage}_went_inside": outcomes.count("IN"),
            f"{stage}_opposite_side": outcomes.count("OPPOSITE_SIDE"),
            f"{stage}_crossed_boundaries": sum(row[f"{stage}_boundaries"] for row in valid),
        })
    return counts


def bands(rows, signals):
    groups = defaultdict(list)
    for row in rows:
        for activity in ("ALL", row["activity"]):
            groups[row["signal"], row["regime"], activity].append(row)
    result = []
    for mode in MODES:
        for activity in ACTIVITIES:
            windows = [frequencies(groups[signal, mode, activity], signal, mode, activity, True) for signal in signals]
            rates = [row["outside_key_fraction"] for row in windows if row["outside_key_fraction"] is not None]
            for row in windows:
                row.update(outside_equal_signal_fraction=row["outside_key_fraction"],
                           signals_in_rate=int(row["outside_key_fraction"] is not None))
            combined = [row for signal in signals for row in groups[signal, mode, activity]]
            overall = frequencies(combined, "", mode, activity, False)
            overall.update(outside_equal_signal_fraction=sum(rates, F(0))/len(rates) if rates else None,
                           signals_in_rate=len(rates))
            result.extend([*windows, overall])
    return result


def boundary_distance(value):
    lower, upper = value + EDGE_BP, EDGE_BP - value
    if abs(lower) <= abs(upper):
        return abs(lower), "LOWER", lower
    return abs(upper), "UPPER", upper


def nearest_boundaries(rows):
    output = []
    for mode in MODES:
        valid = [row for row in rows if row["regime"] == mode and row["status"] == "OK"]
        if not valid:
            continue
        series = (("ROUNDED", "change_bp"),) if mode == "source" else (
            ("ROUNDED", "change_bp"), ("CONTINUOUS", "continuous_bp"))
        for name, field in series:
            key = min(valid, key=lambda row: (boundary_distance(row[field])[0], row["signal"], row["security_id"]))
            distance, edge, signed = boundary_distance(key[field])
            output.append(dict(
                regime=mode, series=name, signal=key["signal"], execution=key["execution"], security_id=key["security_id"],
                activity=key["activity"], boundary=edge, distance_bp=distance, signed_buffer_bp=signed,
                change_bp=key[field], band=band_of(key[field]), source_bp=key["source_bp"], scale_ratio=key["scale_ratio"],
                continuous_bp=key["continuous_bp"], rounded_bp=key["change_bp"],
                continuous_scale_min=key["continuous_scale_min"], continuous_scale_max=key["continuous_scale_max"],
            ))
    return output
