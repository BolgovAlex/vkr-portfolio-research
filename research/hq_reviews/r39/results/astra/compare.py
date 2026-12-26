"""Два распределения одного портфеля с локальным порядком сценариев"""
from dataclasses import dataclass
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q

from research.hq_reviews.r22.results.astra.common import FEE, V, U
from research.hq_reviews.r38.results.astra.fee import number
from research.hq_reviews.r38.results.astra.inputs import require


@dataclass(frozen=True)
class Forecast:
    ids: tuple
    returns: tuple
    probability: Q
    period: tuple

    def __post_init__(self):
        require(len(self.ids) == len(set(self.ids)) and all(type(k) is str and k for k in self.ids), "security keys")
        require(len(self.returns) == 60 and self.probability == Q(1,60), "scenario weights")
        require(all(len(row) == len(self.ids) and all(v >= -1 for v in row) for row in self.returns),
                "row shape or return")


def weight(n):
    return min(Q(1,20), V/(n*(1+FEE*V))) if n else Q(0)


def budget(n, w):
    invested = n*w
    fee = FEE*invested
    capital = 1-fee
    require(0 <= w <= U*capital and 0 <= invested <= V*capital and capital > 0, "post-fee constraints")
    return invested, fee, capital-invested


def distribution(forecast, keep, w):
    _, fee, _ = budget(len(keep), w)
    column = {name:i for i,name in enumerate(forecast.ids)}
    indices = [column[name] for name in keep]
    gross = [Q(1)-fee+w*sum(row[i] for i in indices) for row in forecast.returns]
    require(min(gross) > 0, "log domain")
    # Сортируем только для воспроизводимости суммы при перестановке сценариев
    logs = sorted((D(g.numerator)/D(g.denominator)).ln() for g in gross)
    mean = sum(logs)/len(logs)
    return gross, mean


def fmt(value):
    return format(value, ".24f")


def compare(history, boosted, mode):
    with localcontext() as ctx:
        ctx.prec = 60
        return _compare(history, boosted, mode)


def _compare(history, boosted, mode):
    require(history.period == boosted.period, "forecast horizon")
    h, b = set(history.ids), set(boosted.ids)
    common = sorted(h & b)
    w = weight(len(common))
    invested, fee, cash = budget(len(common), w)
    capital = 1-fee
    rows, summary, omitted = [], [], []
    means = {}
    for model, forecast in (("H",history),("B",boosted)):
        gross, mean = distribution(forecast, common, w)
        means[model] = mean
        summary.append(dict(interpolation=mode, model=model, scenarios=len(gross), minimum=number(min(gross)),
                            below_one=sum(x < 1 for x in gross), mean_ln=fmt(mean), mean_ln_bp=fmt(10000*mean)))
        for k,g in enumerate(gross,1):
            rows.append(dict(interpolation=mode, model=model, local_scenario=k, multiplier=number(g), below_one=g<1))
    delta = (means["B"]-means["H"])*10000
    comparison = dict(interpolation=mode, common=len(common), h_only=len(h-b), b_only=len(b-h),
                      requested_weight=number(Q(1,20)), requested_feasible=len(common)*Q(1,20)*(1+FEE*V) <= V,
                      weight_exact=str(w), weight=number(w), invested=number(invested), fee=number(fee),
                      cash=number(cash), stock_margin=number(V*capital-invested), issue_margin=number(U*capital-w),
                      feasible=True, b_minus_h_bp=fmt(delta))
    for sid in common:
        keep = [k for k in common if k != sid]
        _, left = distribution(history, keep, w)
        _, right = distribution(boosted, keep, w)
        _, new_fee, new_cash = budget(len(keep), w)
        new_delta = 10000*(right-left)
        omitted.append(dict(interpolation=mode, security_id=sid, other_weight=number(w),
                            fee=number(new_fee), cash=number(new_cash), mean_ln_h=fmt(left), mean_ln_b=fmt(right),
                            b_minus_h_bp=fmt(new_delta), change_bp=fmt(new_delta-delta)))
    omitted.sort(key=lambda r:(-abs(D(r["change_bp"])),r["security_id"]))
    for i,row in enumerate(omitted,1):
        row["rank_abs_change"] = i
    universe = [dict(security_id=sid, in_h=sid in h, in_b=sid in b, common=sid in h & b,
                     weight_exact=str(w if sid in common else 0)) for sid in sorted(h|b)]
    return dict(universe=universe, comparison=[comparison], summary=summary, scenarios=rows, leave_one_out=omitted)
