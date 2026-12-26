"""Таблица сравнения R50, дневное разложение и рисунок."""

import argparse
import csv
from decimal import localcontext
from fractions import Fraction
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r50.results.sol_2.figure import render
from research.hq_reviews.r50.results.sol_2.series import (
    EXECUTION_DATES, MODELS, PAIRS, PERIODS, PRECISION, SCOPE,
    analyze, decimal_text, digest, load, log_bp, ratio,
)


EXPOSURES = ("equity", "cash", "pending", "rights")
COMPONENTS = ("stock", "rights", "fee_effect", "nav_change")
METRICS_FIELDS = (
    "period", "model", "start_date", "end_date", "transitions", "start_micro", "end_micro",
    "growth_ratio", "log_growth_bp", "max_drawdown_ratio", "daily_variance_ratio", "daily_volatility_pct",
    "profitable_sessions", "losing_sessions", "flat_sessions", "turnover_micro", "turnover_ratio",
    "commission_micro", "commission_ratio", "drawdown_episodes", "peak_date", "trough_date", "recovery_date",
    "peak_to_trough_sessions", "max_drawdown_underwater_sessions", "longest_underwater_sessions",
    "longest_peak_date", "longest_trough_date", "longest_recovery_date",
    *(f"mean_held_{key}_ratio" for key in EXPOSURES), "scope",
)
PAIR_FIELDS = (
    "period", "pair", "nav_change_difference_micro", "growth_difference_ratio",
    "log_argument_ratio", "log_growth_difference_bp", "max_drawdown_difference_ratio",
    "daily_volatility_difference_pct", "turnover_difference_micro", "turnover_difference_ratio",
    "commission_difference_micro", *(f"{key}_difference_micro" for key in COMPONENTS[:-1]),
    *(f"{key}_contribution_difference_ratio" for key in COMPONENTS),
    *(f"mean_held_{key}_difference_ratio" for key in EXPOSURES), "scope",
)
DAILY_FIELDS = (
    "model", "date", "step", "session_type", "executions", "start_nav_micro", "end_nav_micro",
    "daily_return_ratio", "signed_nominal_micro", "turnover_micro", "stock_micro", "rights_micro",
    "commission_micro", "nav_change_micro", "conditional_payment_micro", "proceeds_settled_micro",
    *(f"held_{key}_ratio" for key in EXPOSURES), "scope",
)
ATTR_FIELDS = (
    "period", "session_type", "kind", "series", "sessions",
    *(f"{key}_micro" for key in COMPONENTS),
    *(f"{key}_contribution_ratio" for key in COMPONENTS), "scope",
)
DRAWDOWN_FIELDS = (
    "period", "model", "episode", "peak_date", "first_underwater_date", "trough_date",
    "recovery_date", "last_observed_date", "depth_ratio", "peak_to_trough_sessions",
    "underwater_sessions", "peak_to_recovery_or_end_sessions", "status", "scope",
)


def _recovery(episode):
    if episode is None:
        return "NONE"
    return episode.recovery.date if episode.recovery is not None else "OPEN_AT_PERIOD_END"


def _pct(number):
    with localcontext(PRECISION):
        return decimal_text(number * 100)


def metric_rows(periods):
    result = []
    for (period, model), data in periods.items():
        worst, longest = data.worst, data.longest
        result.append(dict(
            period=period, model=model, start_date=data.start.date, end_date=data.end.date,
            transitions=len(data.movements), start_micro=data.start.nav, end_micro=data.end.nav,
            growth_ratio=ratio(data.factor - 1), log_growth_bp=decimal_text(log_bp(data.factor)),
            max_drawdown_ratio=ratio(data.drawdown), daily_variance_ratio=ratio(data.variance),
            daily_volatility_pct=_pct(data.volatility), profitable_sessions=sum(x > 0 for x in data.returns),
            losing_sessions=sum(x < 0 for x in data.returns), flat_sessions=sum(x == 0 for x in data.returns),
            turnover_micro=data.turnover, turnover_ratio=ratio(Fraction(data.turnover, data.start.nav)),
            commission_micro=data.fees, commission_ratio=ratio(Fraction(data.fees, data.start.nav)),
            drawdown_episodes=len(data.episodes), peak_date=worst.peak.date if worst else "NONE",
            trough_date=worst.trough.date if worst else "NONE", recovery_date=_recovery(worst),
            peak_to_trough_sessions=worst.trough.step - worst.peak.step if worst else 0,
            max_drawdown_underwater_sessions=worst.underwater if worst else 0,
            longest_underwater_sessions=longest.underwater if longest else 0,
            longest_peak_date=longest.peak.date if longest else "NONE",
            longest_trough_date=longest.trough.date if longest else "NONE", longest_recovery_date=_recovery(longest),
            **{f"mean_held_{key}_ratio": ratio(value) for key, value in data.exposures().items()},
            scope=SCOPE,
        ))
    return result


def _components(movements):
    return dict(
        stock=sum(day.stock for day in movements),
        rights=sum(day.rights_grant for day in movements),
        fee_effect=-sum(day.fees for day in movements),
        nav_change=sum(day.gain for day in movements),
    )


def pair_rows(periods):
    result = []
    for period in PERIODS:
        for left, right in PAIRS:
            a, b = periods[period, left], periods[period, right]
            ac, bc = _components(a.movements), _components(b.movements)
            ae, be = a.exposures(), b.exposures()
            with localcontext(PRECISION):
                gap_sd = a.volatility - b.volatility
            exact_log_argument = a.factor / b.factor
            result.append(dict(
                period=period, pair=f"{left}-{right}", nav_change_difference_micro=ac["nav_change"] - bc["nav_change"],
                growth_difference_ratio=ratio(a.factor - b.factor),
                log_argument_ratio=ratio(exact_log_argument),
                log_growth_difference_bp=decimal_text(log_bp(exact_log_argument)),
                max_drawdown_difference_ratio=ratio(a.drawdown - b.drawdown),
                daily_volatility_difference_pct=_pct(gap_sd),
                turnover_difference_micro=a.turnover - b.turnover,
                turnover_difference_ratio=ratio(Fraction(a.turnover, a.start.nav) - Fraction(b.turnover, b.start.nav)),
                commission_difference_micro=a.fees - b.fees,
                **{f"{key}_difference_micro": ac[key] - bc[key] for key in COMPONENTS[:-1]},
                **{
                    f"{key}_contribution_difference_ratio": ratio(Fraction(ac[key], a.start.nav) - Fraction(bc[key], b.start.nav))
                    for key in COMPONENTS
                },
                **{f"mean_held_{key}_difference_ratio": ratio(ae[key] - be[key]) for key in EXPOSURES},
                scope=SCOPE,
            ))
    return result


def daily_rows(daily):
    result = []
    for model in MODELS[:-1]:
        for day in daily[model]:
            result.append(dict(
                model=model, date=day.after.date, step=day.after.step,
                session_type=EXECUTION_DATES.get(day.after.date, "NO_TRADES"), executions=day.trade_count,
                start_nav_micro=day.before.nav, end_nav_micro=day.after.nav,
                daily_return_ratio=ratio(Fraction(day.gain, day.before.nav)),
                signed_nominal_micro=day.signed_nominal, turnover_micro=day.turnover,
                stock_micro=day.stock, rights_micro=day.rights_grant, commission_micro=day.fees,
                nav_change_micro=day.gain, conditional_payment_micro=day.payments,
                proceeds_settled_micro=day.proceeds_settled,
                **{f"held_{key}_ratio": ratio(Fraction(getattr(day.before, key), day.before.nav)) for key in EXPOSURES},
                scope=SCOPE,
            ))
    return result


def attribution_rows(periods):
    result = []
    for period in PERIODS:
        chosen = {
            model: {
                group: tuple(day for day in periods[period, model].movements
                             if EXECUTION_DATES.get(day.after.date, "NO_TRADES") == group)
                for group in ("FIRST_EXECUTION", "SECOND_EXECUTION", "NO_TRADES")
            } for model in MODELS[:-1]
        }
        for group, h_days in chosen["H"].items():
            if not h_days:
                continue
            components = {model: _components(chosen[model][group]) for model in chosen}
            fractions = {
                model: {key: Fraction(value, periods[period, model].start.nav) for key, value in c.items()}
                for model, c in components.items()
            }
            base = dict(period=period, session_type=group, sessions=len(h_days), scope=SCOPE)
            for model in components:
                result.append(dict(
                    **base, kind="MODEL", series=model,
                    **{f"{key}_micro": value for key, value in components[model].items()},
                    **{f"{key}_contribution_ratio": ratio(value) for key, value in fractions[model].items()},
                ))
            for a, b in PAIRS:
                result.append(dict(
                    **base, kind="PAIR", series=f"{a}-{b}",
                    **{f"{key}_micro": components[a][key] - components[b][key] for key in COMPONENTS},
                    **{f"{key}_contribution_ratio": ratio(fractions[a][key] - fractions[b][key]) for key in COMPONENTS},
                ))
    return result


def drawdown_rows(periods):
    result = []
    for (period, model), data in periods.items():
        for number, episode in enumerate(data.episodes, 1):
            result.append(dict(
                period=period, model=model, episode=number, peak_date=episode.peak.date,
                first_underwater_date=episode.first_underwater.date, trough_date=episode.trough.date,
                recovery_date=_recovery(episode), last_observed_date=episode.end.date,
                depth_ratio=ratio(episode.depth), peak_to_trough_sessions=episode.trough.step - episode.peak.step,
                underwater_sessions=episode.underwater, peak_to_recovery_or_end_sessions=episode.end.step - episode.peak.step,
                status="RECOVERED" if episode.recovery else "OPEN_AT_PERIOD_END", scope=SCOPE,
            ))
    return result


def run(root, output):
    levels, fills = load(root)
    daily, periods = analyze(levels, fills)
    figure = render(levels)
    tables = (
        ("metrics.csv", METRICS_FIELDS, metric_rows(periods)),
        ("pairs.csv", PAIR_FIELDS, pair_rows(periods)),
        ("daily.csv", DAILY_FIELDS, daily_rows(daily)),
        ("attribution.csv", ATTR_FIELDS, attribution_rows(periods)),
        ("drawdowns.csv", DRAWDOWN_FIELDS, drawdown_rows(periods)),
    )
    output.mkdir(parents=True, exist_ok=False)
    digests = []
    for name, fields, records in tables:
        path = output / name
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
        digests.append(f"{digest(path.read_bytes())}  {name}\n")
    path = output / "trajectories.svg"
    path.write_text(figure, encoding="utf-8")
    digests.append(f"{digest(path.read_bytes())}  trajectories.svg\n")
    (output / "output.sha256").write_text("".join(digests), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)
