"""Сертификаты скобок и оборота на сигналах, без изменения решений"""

from math import fsum, isfinite, log

from r158 import feed
from r158.results.astra.api import TOL, _chord


STEP = 2.0 ** -44


def _product_passes(ratios, lam):
    """Точное сравнение на сохраненных двоичных отношениях с учетом δ"""
    p, q = lam.as_integer_ratio()
    numerator = 1
    bits = 0
    for r in ratios:
        a, b = r.as_integer_ratio()
        denominator = q * b
        factor = denominator + (q - p) * a
        feed.require(factor > 0, "Капитал сценария")
        numerator *= factor
        bits += denominator.bit_length() - 1
    n = len(ratios)
    return numerator**12 * 201**n >= (200**n << (12 * bits))


def _certify(ratios, span):
    lo, hi = span
    feed.require(len(ratios) > 0 and all(isfinite(x) and x > -1 for x in ratios),
                 "Сценарные отношения")
    feed.require(0 <= lo <= hi <= 1 and hi - lo <= STEP, "Ширина скобки")
    if hi == 0:
        feed.require(feed.gain(ratios, 0) >= -feed.DELTA, "Нулевая граница")
    else:
        feed.require(feed.gain(ratios, lo) < -feed.DELTA <= feed.gain(ratios, hi),
                     "Знаки в скобке")
    # Расширение на один шаг проверяет точность, не меняя принятую долю
    if lo > STEP:
        feed.require(not _product_passes(ratios, lo - STEP), "Левее границы есть допуск")
    feed.require(_product_passes(ratios, min(1., hi + STEP)), "Правая граница слишком мала")


def _direct(s, model, name):
    """Разность средних логарифмов непосредственно по вложениям с комиссией"""
    if not s["ready"]:
        return 0.

    def growth_at(rule):
        w = s["weights"][rule]
        paid = 1 - s["t"] * s["turn"][rule]
        return fsum(log(paid + fsum(v * r for v, r in zip(w, scenario, strict=True)))
                    for scenario in s[model]) / len(s[model])

    return growth_at(name) - growth_at("full")


def check_signal(s) -> dict:
    joint, hist = s["lambdas"]["joint"], s["lambdas"]["hist"]
    turn = s["turn"]
    ty = feed.line.turnover(s["c"], s["e"], s["y"])
    span = 2 * min(s["P"], s["N"])
    feed.require(abs(turn["full"] - ty - span) <= feed.EPS and span >= 0,
                 "Необязательный оборот")
    required = max(_chord(s["dh"]), _chord(s["db"]))
    feed.require(hist == s["spans"]["H"][1] and joint == max(hist, s["spans"]["B"][1])
                 and hist <= joint <= required + 2 * STEP, "Переход и хорда")

    for model in feed.MODELS:
        ratios = s["ratios"][model]
        _certify(ratios, s["spans"][model])
        gain = feed.gain(ratios, joint)
        feed.require(abs(gain - _direct(s, model, "joint")) <= TOL, "Рост по пакету")
        feed.require(feed.gain(ratios, required) >= -feed.DELTA - TOL,
                     "Граница по хорде")
    # Отдельная проверка от разности долей и оборота R136
    return dict(optional=span > feed.EPS, floor=span > feed.EPS and joint == 0,
                boosted=span * (joint - hist) > feed.EPS,
                chord=span * (required - joint) > feed.EPS)
