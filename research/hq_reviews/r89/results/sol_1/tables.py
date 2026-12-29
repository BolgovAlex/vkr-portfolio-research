"""Выходы с явными знаменателями и статусами"""

from fractions import Fraction

from inputs import DAY, PAIR, ObservedDay
from missing import METRICS, DayBounds
from order import CONTRASTS, CRITERIA, DENOMINATOR, LABEL, MODELS, Graph
from study import (COHORTS, PANELS, WEIGHTINGS, Counts, DayScores, Deletion, ReturnCounts, accuracy,
                   average_return, mean, ordering_change, pair_kind, return_delta, subset)


DISPLAY_SCALE = 1_000_000_000
TIE_METRICS = ("prediction_ties", "outcome_ties", "both_ties")


def decimal(value: Fraction | int | None) -> str:
    if value is None:
        return ""
    ticks = round(Fraction(value) * DISPLAY_SCALE)
    whole, rest = divmod(abs(ticks), DISPLAY_SCALE)
    return f"{'-' if ticks < 0 else ''}{whole}.{rest:09d}"


def exact(value: Fraction | None) -> str:
    return "" if value is None else str(value)


def direction_rows(days: list[ObservedDay]):
    for day in days:
        for pair in day.pairs:
            forecast = pair.forecast
            d = forecast.directions
            yield (*forecast.key, pair.status, *(LABEL[value] for value in d),
                   "" if pair.actual is None else LABEL[pair.actual],
                   day.entry, day.exit, day.sessions, *(exact(value) for value in pair.returns), pair.reason,
                   *forecast.counts, *(decimal(Fraction(n, DENOMINATOR)) for n in forecast.counts),
                   *(str(gap) for gap in forecast.means), *forecast.scenario_ties,
                   *(pair_kind(d[i], d[i + 2]) for i in range(len(MODELS))),
                   *(decimal(return_delta(pair, i)) for i in range(len(MODELS))))


def daily_scores(scores: list[DayScores]):
    for day in scores:
        for i in sorted(range(len(CRITERIA)), key=CRITERIA.__getitem__):
            c = day.counts[i]
            yield (*day.key, CRITERIA[i], day.total, c.known,
                   day.total - c.known if day.complete_horizon else 0, 0 if day.complete_horizon else day.total,
                   c.correct, c.wrong, day.forecast_ties[i], c.prediction_ties, c.outcome_ties, c.both_ties,
                   decimal(c.fraction("accuracy")), exact(c.fraction("accuracy")),
                   *(decimal(c.fraction(field)) for field in TIE_METRICS),
                   "OK" if c.known else ("UNKNOWN" if day.complete_horizon else "NO_HORIZON"))


def accuracy_rows(scores: list[DayScores]):
    rows = []
    for year in COHORTS:
        for panel in PANELS:
            selected = subset(scores, year, panel)
            for weighting in WEIGHTINGS:
                used = [day for day in selected if day.known
                        and (weighting != "COMPLETE_DATES" or day.known == day.total)]
                for i, method in enumerate(CRITERIA):
                    c = sum((day.counts[i] for day in used), start=Counts())
                    ratio = accuracy(selected, i, weighting)
                    rows.append((year, panel, weighting, method, len(selected), sum(day.total for day in selected),
                                 sum(day.known for day in selected), len(used), c.known, c.correct, c.wrong,
                                 c.prediction_ties, c.outcome_ties, c.both_ties, decimal(ratio), exact(ratio),
                                 *(decimal(accuracy(selected, i, weighting, field)) for field in TIE_METRICS),
                                 "OK" if ratio is not None else "UNKNOWN"))
    return sorted(rows, key=lambda row: row[:4])


def return_rows(returns: list[ReturnCounts]):
    for row in sorted(returns, key=lambda item: (*item.key, item.model, item.scope)):
        parts = tuple(decimal(value / row.known) if row.known else ""
                      for value in (row.gain, row.positive_gain, row.negative_gain))
        yield (*row.key, row.model, row.scope, row.total, row.known, row.unknown, row.no_horizon, row.yes, row.no,
               row.equal, *parts, "OK" if row.known else ("NO_COMPARISONS" if not row.total
                                                         else "UNKNOWN" if row.unknown else "NO_HORIZON"))


def return_summary(returns: list[ReturnCounts]):
    rows = []
    for year in COHORTS:
        for panel in PANELS:
            group = subset(returns, year, panel)
            for model in MODELS:
                for scope in ("ALL_PAIRS", "STRICT_CONFLICT"):
                    selected = [row for row in group if row.model == model and row.scope == scope]
                    total, known = sum(row.total for row in selected), sum(row.known for row in selected)
                    unknown, no_horizon = sum(row.unknown for row in selected), sum(row.no_horizon for row in selected)
                    for weighting in WEIGHTINGS:
                        effect, used = average_return(selected, weighting)
                        positive, _ = average_return(selected, weighting, "positive_gain")
                        negative, _ = average_return(selected, weighting, "negative_gain")
                        rows.append((year, panel, model, scope, weighting, total, known, unknown, no_horizon,
                                     len(used), sum(row.known for row in used), sum(row.yes for row in used),
                                     sum(row.no for row in used), sum(row.equal for row in used), decimal(effect),
                                     decimal(positive), decimal(negative),
                                     "OK" if effect is not None else ("NO_COMPARISONS" if not total else "UNKNOWN")))
    return sorted(rows, key=lambda row: row[:5])


def cycle_rows(graphs: list[Graph]):
    for graph in sorted(graphs, key=lambda item: (*item.day.key, item.model)):
        ids = graph.day.securities
        witness = graph.strongest
        winner = graph.winner
        yield (*graph.day.key, graph.model, graph.triples, graph.strict_cycles, graph.with_tie, graph.strict_transitive,
               winner, ids[winner - 1] if winner is not None else "",
               "|".join(str(i) for i in graph.max_mean), "|".join(ids[i - 1] for i in graph.max_mean),
               int(winner in graph.max_mean) if winner is not None else "",
               "|".join(str(i) for i in witness.order) if witness is not None else "",
               "|".join(ids[i - 1] for i in witness.order) if witness is not None else "",
               "|".join(str(n) for n in witness.wins) if witness is not None else "",
               decimal(Fraction(witness.margin, DENOMINATOR) if witness is not None else None),
               "OK" if witness is not None else "NO_STRICT_CYCLE")


def missing_rows(bounds: list[DayBounds]):
    rows = []
    for row in bounds:
        for outcome in row.extrema:
            extremes = ["|".join(f"{sid}={value}" for sid, value in zip(row.unknown_ids, witness, strict=True))
                        for witness in (outcome.low_example, outcome.high_example)]
            rows.append((*row.key, outcome.name, row.pairs, row.known, row.pairs - row.known,
                         "|".join(row.unknown_ids), row.samples, decimal(outcome.low), decimal(outcome.high),
                         str(outcome.low), str(outcome.high), *extremes))
    return sorted(rows, key=lambda row: row[:3])


def missing_summary(bounds: list[DayBounds]):
    rows = []
    for year in COHORTS:
        for panel in PANELS:
            group = subset(bounds, year, panel)
            for i, metric in enumerate(METRICS):
                low = mean([row.extrema[i].low for row in group])
                high = mean([row.extrema[i].high for row in group])
                rows.append((year, panel, metric, len(group), sum(row.pairs for row in group), sum(row.known for row in group),
                             decimal(low), decimal(high), exact(low), exact(high), "OK" if group else "UNKNOWN"))
    return sorted(rows, key=lambda row: row[:3])


def deletion_rows(deleted: list[Deletion]):
    rows = []
    for removal in deleted:
        for (comparison, _, _), (before, after) in zip(CONTRASTS, removal.differences, strict=True):
            rows.append((removal.year, removal.security_id, comparison, removal.forecast_dates_removed_from,
                         removal.pairs_removed, removal.known_pairs_removed, removal.dates_after, decimal(before),
                         decimal(after), exact(before), exact(after), ordering_change(before, after)))
    return sorted(rows, key=lambda row: row[:3])


def all_tables(days: list[ObservedDay], scores: list[DayScores], returns: list[ReturnCounts], graphs: list[Graph],
               bounds: list[DayBounds], deleted: list[Deletion]):
    return (
        ("directions", (*PAIR, "status", "h_probability", "b_probability", "h_mean", "b_mean", "winner", "entry", "exit",
                        "sessions", "y_i", "y_j", "reason", "h_numerator", "b_numerator", "h_p", "b_p",
                        "h_mean_gap_exact", "b_mean_gap_exact", "h_scenario_ties", "b_scenario_ties", "h_comparison",
                        "b_comparison", "h_realized_probability_minus_mean_bp", "b_realized_probability_minus_mean_bp"),
         direction_rows(days)),
        ("daily_scores", (*DAY, "criterion", "forecast_pairs", "known_pairs", "unknown_pairs", "no_horizon_pairs",
                          "strict_correct", "strict_wrong", "forecast_ties_all", *TIE_METRICS, "accuracy",
                          "accuracy_exact", *(f"{name}_share" for name in TIE_METRICS), "status"), daily_scores(scores)),
        ("accuracy", ("year", "panel", "weighting", "criterion", "forecast_dates", "forecast_pairs", "known_pairs_in_panel",
                      "dates_used", "pairs_used", "strict_correct", "strict_wrong", *TIE_METRICS, "accuracy",
                      "accuracy_exact", *(f"{name}_share" for name in TIE_METRICS), "status"), accuracy_rows(scores)),
        ("return_by_date", (*DAY, "model", "scope", "forecast_pairs", "known_pairs", "unknown_pairs", "no_horizon_pairs",
                            "probability_better", "mean_better", "equal", "mean_probability_minus_mean_bp",
                            "positive_contribution_bp", "negative_contribution_bp", "status"),
         return_rows(returns)),
        ("return_summary", ("year", "panel", "model", "scope", "weighting", "forecast_pairs", "known_pairs",
                            "unknown_pairs", "no_horizon_pairs", "dates_used", "pairs_used", "probability_better",
                            "mean_better", "equal", "mean_probability_minus_mean_bp", "positive_contribution_bp",
                            "negative_contribution_bp", "status"), return_summary(returns)),
        ("cycles", (*DAY, "model", "triples", "strict_cycles", "triples_with_tie", "strict_transitive",
                    "strict_winner_ordinal", "strict_winner", "max_mean_ordinals", "max_mean_issues", "winner_at_max_mean",
                    "strongest_cycle_ordinals", "strongest_cycle_securities", "edge_numerators", "min_margin", "cycle_status"),
         cycle_rows(graphs)),
        ("missing_bounds", (*DAY, "metric", "pairs", "known_pairs", "unknown_pairs", "unknown_securities",
                            "representative_assignments", "low", "high", "low_exact", "high_exact",
                            "attaining_low_returns", "attaining_high_returns"), missing_rows(bounds)),
        ("missing_summary", ("year", "panel", "metric", "dates", "pairs", "known_pairs", "low", "high", "low_exact",
                             "high_exact", "status"), missing_summary(bounds)),
        ("deletions", ("year", "security_id", "comparison", "forecast_dates_affected", "forecast_pairs_removed",
                       "known_pairs_removed", "score_dates_after", "baseline_difference", "after_difference",
                       "baseline_exact", "after_exact", "ordering"), deletion_rows(deleted)),
    )
