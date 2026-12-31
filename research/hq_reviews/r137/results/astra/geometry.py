"""Независимые линейные неравенства для проверки radial и matched"""

from fractions import Fraction as R

from r137 import feed
from .api import BUY, SELL, CAP, LIMIT, Problem, certificate

TOL = R(feed.TOL)


def ray_stock(p):
    """Максимальное вложение на луче по всем линейным ограничениям его покупок"""
    w = sum(p.w, R(0))
    if not w:
        return R(0), 1-SELL*p.q
    slope = max(w / LIMIT, max(p.w) / CAP) - SELL * w
    k = min(R(1), (1-SELL*p.q)/slope)
    prefixes = sorted((c/x, c, x) for c, x in zip(p.c, p.w, strict=True) if x)
    prior = target = R(0)
    for _, c, x in prefixes:
        prior += c
        target += x
        k = min(k, (1-SELL*p.q+(BUY+SELL)*prior)/(slope+(BUY+SELL)*target))
        if p.delayed:
            k = min(k, (prior+p.cash/(1+BUY))/target)
    purchases = sum((max(k*x-c, R(0)) for c,x in zip(p.c, p.w, strict=True)), R(0))
    return k*w, 1-SELL*(p.q-k*w)-(BUY+SELL)*purchases


def fixed_stock(p, f):
    """При заданном f капитал равен наименьшему корню аффинных ветвей"""
    base = 1 - SELL*p.q - BUY*f
    capital = base + (BUY+SELL)*f
    total = R(0)
    sizes = sorted(min(c, x) for c, x in zip(p.c, p.w, strict=True))
    for j in range(len(sizes)+1):
        slope = (len(sizes)-j)*CAP
        capital = min(capital, (base+(BUY+SELL)*total)/(1-(BUY+SELL)*slope))
        if j < len(sizes):
            total += sizes[j]
    maximum, h = p.ceiling(capital)
    kept = min(f, h)
    if maximum < f or capital != base+(BUY+SELL)*kept:
        raise ValueError("FIXED_STOCK")
    return maximum-f, f+p.q-2*kept, capital


def inspect(s, name, mode):
    plans = s["plans"][name, mode]
    ray, held, matched = (plans[k] for k in ("radial","retain","matched"))
    bounds = certificate(s, name, mode)
    lo, hi = R(bounds["lower"]), R(bounds["upper"])
    p = Problem(s, name, mode)
    f, ray_capital = ray_stock(p)
    slack, minimum, capital = fixed_stock(p, f)
    room = p.ceiling(ray_capital)[0] - f
    if not 0 <= room <= slack or capital < ray_capital:
        raise ValueError("COMPARISON")
    tie = slack == 0
    if (hi < f or lo > hi or (tie and lo > f) or hi-lo > TOL or
            not lo <= R(held["F"]) <= hi or abs(f-R(ray["F"])) > TOL):
        raise ValueError("MAXIMUM")
    if (abs(f-R(matched["F"])) > TOL or abs(capital-R(matched["A"])) > TOL or
            abs(minimum-R(matched["turn"])) > TOL or R(ray["turn"])+TOL < minimum):
        raise ValueError("MATCHED")
    difference = max((abs(a-b) for a,b in zip(held["v"],ray["v"],strict=True)), default=0.)
    return dict(equal_optimum=tie, strict=not tie, separated=lo > f,
                room_at_ray=room > 0, capital_only=room == 0 and not tie,
                material=lo > f+TOL, raw_positive=held["F"] > ray["F"],
                equal_vector=difference == 0, close_vector=difference <= feed.TOL,
                close_stock=abs(held["F"] - ray["F"]) <= feed.TOL,
                narrower_1e14=hi-lo <= R(1,10**14), small_residual=bounds["residual"] <= 1e-15,
                turnover_saved=R(ray["turn"])-minimum > TOL,
                gain=held["F"]-ray["F"], width=float(hi-lo),
                lower_gain=max(lo-f, R(0)), upper_gain=hi-f)
