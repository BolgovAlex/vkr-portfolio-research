"""Независимая сверка годовых границ, законов и решений М05 перебором вершин"""

from argparse import ArgumentParser
from dataclasses import dataclass
from fractions import Fraction as Q
import gzip
from hashlib import sha256
from itertools import combinations, pairwise, product
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
ZERO, ONE, HALF = Q(0), Q(1), Q(1, 2)


@dataclass(frozen=True)
class Segment:
    left: Q
    right: Q
    intercept: Q
    slope: Q

    def value(self, q):
        return self.intercept + self.slope * q


def curve_segments(points):
    vertices = [(Q(q), Q(y)) for q, y in points]
    assert vertices[0][0] == ZERO and vertices[-1][0] == ONE
    segments = []
    for (left, low), (right, high) in pairwise(vertices):
        assert left < right
        slope = (high - low) / (right - left)
        segments.append(Segment(left, right, low - slope * left, slope))
    return segments


def vertex_segments(masses, slopes, intercept):
    """Фиксировать все координаты, кроме одной, на границах допустимого параллелепипеда"""
    segments = []
    for free in masses:
        fixed = [group for group in masses if group != free]
        for chosen in product((False, True), repeat=len(fixed)):
            active = [group for group, bit in zip(fixed, chosen, strict=True) if bit]
            left = sum((masses[group] for group in active), ZERO)
            total = intercept + sum(masses[group] * slopes[group] for group in active)
            segments.append(Segment(left, left + masses[free], total - left * slopes[free], slopes[free]))
    return segments


def points_of_change(segments, threshold=None):
    points = {point for segment in segments for point in (segment.left, segment.right)}
    for first, second in combinations(segments, 2):
        if first.slope != second.slope:
            q = (second.intercept - first.intercept) / (first.slope - second.slope)
            if max(first.left, second.left) < q < min(first.right, second.right):
                points.add(q)
    if threshold is not None:
        for segment in segments:
            if segment.slope:
                q = (threshold - segment.intercept) / segment.slope
                if segment.left < q < segment.right:
                    points.add(q)
    return points


def probes(points):
    ordered = sorted(points)
    return sorted(points | {(left + right) / 2 for left, right in pairwise(ordered)})


def envelope(segments, q, choose):
    return choose(segment.value(q) for segment in segments if segment.left <= q <= segment.right)


def closed_intervals(raw_intervals):
    intervals = [(Q(left), Q(right)) for left, right in raw_intervals]
    assert all(ZERO <= left <= right <= ONE for left, right in intervals)
    assert all(first[1] < second[0] for first, second in pairwise(intervals))
    return intervals


def check_envelope(vertices, published, choose, threshold=None, admitted=()):
    segments = curve_segments(published)
    knots = points_of_change(vertices + segments, threshold)
    knots.update(q for interval in admitted for q in interval)
    verify_at = probes(knots)
    for q in verify_at:
        bound = envelope(vertices, q, choose)
        assert envelope(segments, q, max) == bound, (q, bound)
        if threshold is not None:
            assert (bound <= threshold) == any(a <= q <= b for a, b in admitted), (q, bound)
    return len(verify_at)


def groups_from_calibration(calibration):
    groups = {"independent": {"all": []}, "first_sign": {}, "full_path": {}}
    returns = {}
    masses = {}
    for regime in calibration["regimes"]:
        mode, levels = regime["id"], regime["levels"]
        past, first_close = map(lambda value: Q(str(value)), levels[:2])
        first_return = (first_close - past) / past
        sign = "negative" if first_return < ZERO else "positive" if first_return > ZERO else "zero"
        digest = sha256(json.dumps(levels, separators=(",", ":")).encode()).hexdigest()
        groups["independent"]["all"].append(mode)
        groups["first_sign"].setdefault(sign, []).append(mode)
        groups["full_path"].setdefault(digest, []).append(mode)
        returns[mode] = first_return
        masses[mode] = Q(regime["weight"])
    assert sum(masses.values()) == ONE
    return groups, masses, returns


def dated_losses(reports, key, haircut, masses, cases):
    losses = {}
    masks = reports[0]["masks"]
    for report in reports:
        mode = report["mode"]
        assert Q(report["market"]["weight"]) == masses[mode]
        assert report["masks"] == masks and report["results"][key].keys() == cases.keys()
        marks = {}
        for case, book in report["results"][key].items():
            assert book["complete"] and book["marks"] == 253
            marks[case] = Q(book["loss_usd"]) + haircut * Q(book["retained_equity_usd"])
        losses[mode] = marks
    return losses, {case: set(spec["dates"]) for case, spec in masks.items()}


def law_weights(q, allocations, groups, masses, family, masks):
    assert allocations.keys() == groups.keys() and sum(allocations.values()) == q
    weights = {}
    for group, modes in groups.items():
        total = sum(masses[mode] for mode in modes)
        active = allocations[group]
        assert ZERO <= active <= total
        for mode in modes:
            pair_mass = masses[mode] * active / (2 * total)
            weights[(mode, "base")] = masses[mode] - 2 * pair_mass
            for case in family:
                weights[(mode, case)] = pair_mass
    assert sum(weights.values()) == ONE
    assert not masks["base"]
    dates = masks[family[0]] | masks[family[1]]
    assert len(dates) == 4 and len(masks[family[0]]) == len(masks[family[1]]) == 2
    for date in dates:
        assert sum(weight for (_, case), weight in weights.items() if date in masks[case]) == q / 2
    return weights


def loss_distribution(weights, losses):
    distribution = {}
    for (mode, case), weight in weights.items():
        loss = losses[mode][case]
        distribution[loss] = distribution.get(loss, ZERO) + weight
    return distribution


def probability(distribution, limit):
    return sum((weight for loss, weight in distribution.items() if loss > limit), ZERO)


def var99(distribution, confidence):
    cumulative = ZERO
    for loss, weight in sorted(distribution.items()):
        cumulative += weight
        if cumulative >= confidence:
            return loss
    raise AssertionError("Сумма вероятностей недостаточна для VaR")


def phase_oracle(table, transform):
    values_at = {Q(q): transform(value) for q, value in table["at_q"]}
    knots = sorted(values_at)
    assert list(values_at) == knots and knots[0] == ZERO and knots[-1] == ONE
    intervals = {(Q(left), Q(right)): transform(value) for left, right, value in table["on_open_intervals"]}
    assert list(intervals) == list(pairwise(knots))

    def reported(q):
        if q in values_at:
            return values_at[q]
        return next(v for (left, right), v in intervals.items() if left < q < right)

    return set(knots), reported


def check_risk_law(law, published, groups, masses, family, masks, losses, limit, confidence):
    curve = curve_segments(published)
    stored = {Q(q): {group: Q(weight) for group, weight in row.items()} for q, row in law["allocations"]}
    axis = list(stored)
    assert axis == sorted(axis) and axis[0] == ZERO and axis[-1] == ONE and HALF in stored

    def outcome(q, allocation):
        return loss_distribution(law_weights(q, allocation, groups, masses, family, masks), losses)

    distributions = {q: outcome(q, row) for q, row in stored.items()}
    for q, distribution in distributions.items():
        assert probability(distribution, limit) == envelope(curve, q, max)

    phase_knots, reported_var = phase_oracle(law["var99"], Q)
    n_var = 0
    for left, right in pairwise(axis):
        before, after = distributions[left], distributions[right]
        cumulative_low, cumulative_high = ZERO, ZERO
        changes = {left, right} | {q for q in phase_knots if left <= q <= right}
        loss_marks = sorted(before.keys() | after.keys())
        for loss in loss_marks:
            cumulative_low += before.get(loss, ZERO)
            cumulative_high += after.get(loss, ZERO)
            if min(cumulative_low, cumulative_high) < confidence < max(cumulative_low, cumulative_high):
                cross = left + (right-left) * (confidence-cumulative_low) / (cumulative_high-cumulative_low)
                changes.add(cross)
        changes.update(q for part in curve for q in (part.left, part.right) if left < q < right)
        for q in probes(changes):
            ratio = (q-left) / (right-left)
            interpolated = {
                loss: (1-ratio) * before.get(loss, ZERO) + ratio * after.get(loss, ZERO)
                for loss in loss_marks
            }
            assert probability(interpolated, limit) == envelope(curve, q, max)
            assert var99(interpolated, confidence) == reported_var(q), q
            n_var += 1
    return len(stored), n_var


def risk_slopes(losses, masses, groups, families, limit):
    base = sum((masses[mode] for mode in masses if losses[mode]["base"] > limit), ZERO)
    group_masses = {group: sum(masses[mode] for mode in modes) for group, modes in groups.items()}
    effects = {}
    for family, pairs in families.items():
        effects[family] = {}
        for group, modes in groups.items():
            weighted = sum(
                masses[mode] * (sum(losses[mode][case] > limit for case in pairs) * HALF
                                - (losses[mode]["base"] > limit))
                for mode in modes
            )
            effects[family][group] = weighted / group_masses[group]
    return base, group_masses, effects


def check_seriality(seriality, risk_rows, group_masses, effects, groups, masses, families,
                    masks, losses, limit, counts):
    slopes = {group: effects["series"][group] - effects["separated"][group] for group in groups}
    vertices = vertex_segments(group_masses, slopes, ZERO)
    for side, choose in (("lower", min), ("upper", max)):
        published = seriality[f"direct_{side}"]
        counts["contrast_probes"] += check_envelope(vertices, published, choose)
        counts["contrast_envelopes"] += 1
        curve = curve_segments(published)
        witnesses = seriality["attaining_allocations"][side]
        assert [Q(q) for q, _ in witnesses] == [Q(q) for q, _ in published]
        for q, weights in witnesses:
            q = Q(q)
            weights = {group: Q(weight) for group, weight in weights.items()}
            probabilities = {
                family: probability(
                    loss_distribution(law_weights(q, weights, groups, masses, cases, masks), losses),
                    limit,
                )
                for family, cases in families.items()
            }
            assert probabilities["series"]-probabilities["separated"] == envelope(curve, q, max)
            counts["contrast_same_law_witnesses"] += 1

    gap = curve_segments(seriality["upper_difference_when_optimized_separately"])
    series = curve_segments(risk_rows["series"]["upper"])
    separated = curve_segments(risk_rows["separated"]["upper"])
    points = {q for piece in gap + series + separated for q in (piece.left, piece.right)}
    for q in probes(points):
        assert envelope(gap, q, max) == envelope(series, q, max)-envelope(separated, q, max)
        counts["contrast_separately_optimized_probes"] += 1


def check_decision_grid(result, plan, counts):
    for key, phases in result["decisions_full_grid"].items():
        method, rest = key.split("/", 1)
        haircut, info, family = rest.rsplit("/", 2)
        rows = {
            origin: {cap: result["risk_rows"][f"{origin}/{method}/{cap}/{haircut}/{info}/{family}"]
                     for cap in plan["ceiling_percent"]}
            for origin in plan["calendar_origins"]
        }
        published_axis, reported = phase_oracle(phases, lambda value: value)
        expected_axis = {Q(q) for by_cap in rows.values() for row in by_cap.values()
                         for span in row["passing_closed_intervals"] for q in span}
        for q in probes(expected_axis | published_axis):
            by_origin = {
                origin: sorted(cap for cap, row in by_cap.items()
                               if any(left <= q <= right for left, right in
                                      closed_intervals(row["passing_closed_intervals"])))
                for origin, by_cap in rows.items()
            }
            common = sorted(set.intersection(*(set(caps) for caps in by_origin.values())))
            assert reported(q) == {
                "passing_by_origin_pct": by_origin,
                "passing_all_pct": common,
                "selected_all_pct": max(common, default=None),
            }
            counts["decision_grid_probes"] += 1


def run():
    protocol_bytes = (HERE / "protocol.json").read_bytes()
    plan = json.loads(protocol_bytes)
    output_bytes = gzip.decompress((HERE / "result.json.gz").read_bytes())
    result = json.loads(output_bytes)
    sources = {}
    for relative, expected in plan["evidence"].items():
        raw = (HERE.parent / relative).read_bytes()
        assert sha256(raw).hexdigest() == expected, relative
        sources[relative] = raw
    assert result["input_sha256"] == plan["evidence"]
    assert result["protocol_sha256"] == sha256(protocol_bytes).hexdigest()

    baseline = json.loads(sources["protocol.json"])
    families = baseline["families"]
    calendars = {baseline["origin"]: json.loads(gzip.decompress(sources["paths.json.gz"])),
                 **json.loads(gzip.decompress(sources["transfer/paths.json.gz"]))}
    assert sorted(calendars) == plan["calendar_origins"]
    classes, masses, first_returns = groups_from_calibration(json.loads(sources["calibration.json"]))
    assert result["groups"] == classes
    assert {int(mode): Q(value) for mode, value in result["calibration_first_returns"].items()} == first_returns
    limit = Q(plan["loss_event_strictly_greater_than_usd"])
    alpha = Q(plan["maximum_exceedance_probability"])
    confidence = ONE-alpha

    counts = dict.fromkeys((
        "risk_envelopes", "risk_probes", "risk_stored_witnesses", "var99_probes",
        "contrast_envelopes", "contrast_probes", "contrast_same_law_witnesses",
        "contrast_separately_optimized_probes", "decision_grid_probes",
    ), 0)
    seen_risk, seen_contrast = set(), set()
    for origin, method, cap, haircut in product(
        plan["calendar_origins"], plan["methods"], plan["ceiling_percent"], plan["terminal_equity_haircuts"]
    ):
        losses, masks = dated_losses(calendars[origin], f'{plan["profile"]}/{method}/{cap}',
                                    Q(haircut), masses, baseline["access"])
        for info, groups in classes.items():
            key = f"{origin}/{method}/{cap}/{haircut}/{info}"
            base, group_masses, slopes = risk_slopes(losses, masses, groups, families, limit)
            local_rows = {}
            for family, cases in families.items():
                risk_key = f"{key}/{family}"
                row = result["risk_rows"][risk_key]
                local_rows[family] = row
                seen_risk.add(risk_key)
                vertices = vertex_segments(group_masses, slopes[family], base)
                admitted = closed_intervals(row["passing_closed_intervals"])
                for side, choose in (("lower", min), ("upper", max)):
                    counts["risk_probes"] += check_envelope(vertices, row[side], choose,
                                                            alpha if side == "upper" else None,
                                                            admitted if side == "upper" else ())
                    counts["risk_envelopes"] += 1
                    witnesses, var_checks = check_risk_law(row[f"{side}_law"], row[side], groups, masses,
                                                           cases, masks, losses, limit, confidence)
                    counts["risk_stored_witnesses"] += witnesses
                    counts["var99_probes"] += var_checks
            seen_contrast.add(key)
            check_seriality(result["direct_and_separate_seriality"][key], local_rows, group_masses,
                            slopes, groups, masses, families, masks, losses, limit, counts)
    assert seen_risk == result["risk_rows"].keys()
    assert seen_contrast == result["direct_and_separate_seriality"].keys()

    control = {}
    for info, expected in (("independent", Q(91,100)), ("first_sign", Q(95,100)), ("full_path", Q(99,100))):
        row = result["risk_rows"][f"2018-04-30/kelly/60/1/5/{info}/series"]
        assert closed_intervals(row["passing_closed_intervals"]) == [(expected, ONE)]
        exact_var = dict(row["upper_law"]["var99"]["at_q"])[str(expected)]
        reckon = result["hand_check"][info]
        assert Q(reckon["first_passing_q"]) == expected
        assert Q(reckon["upper_at_first_passing_q"]) == alpha
        assert Q(reckon["var99_of_upper_witness_at_first_passing_q_usd"]) == Q(exact_var)
        control[info] = {"first_passing_q": str(expected), "var99_of_upper_witness_usd": exact_var}

    expected_grid = {f"{m}/{h}/{i}/{f}" for m, h, i, f in
                     product(plan["methods"], plan["terminal_equity_haircuts"], classes, families)}
    assert result["decisions_full_grid"].keys() == expected_grid
    check_decision_grid(result, plan, counts)
    return {
        "protocol_sha256": sha256(protocol_bytes).hexdigest(),
        "result_decompressed_sha256": sha256(output_bytes).hexdigest(),
        "counts": counts,
        "manual_control_kelly_60_series_2018_2019_haircut_20": control,
        "method": "Enumerate all bounded-simplex vertex segments. Compare endpoints, exact crossings and interval interiors using rational arithmetic. Independently expand the published attaining allocations into book probabilities, including date marginals and the CDF of losses.",
        "scope": "Saved model books and reported witness laws. This verifier does not regenerate account histories or infer market frequencies.",
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    payload = (json.dumps(run(), indent=2, sort_keys=True) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        if path.read_bytes() != payload:
            raise SystemExit("Хеши или счетчики независимой сверки изменились")
    else:
        path.write_bytes(payload)
    print(payload.decode(), end="")


if __name__ == "__main__":
    main()
