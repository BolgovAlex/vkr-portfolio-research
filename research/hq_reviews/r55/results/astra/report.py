"""Таблицы роста, денежных границ и порогов при двух правилах тарифа"""

from decimal import localcontext
from fractions import Fraction as Q

from account import DATES, FEES, MODELS, PAIRS, PREP, SCOPE, check, status
from effects import Curve, D, DELTA, PERIODS, TARGETS, separate, sign, text


def reserve_rows(books, preparation):
    for model in MODELS:
        book = books[model]
        signals = (2,) if preparation else (0, 1)
        for i in signals:
            line = book.reserves[i]
            prior = (0, book.jan.u, book.feb.u)[i]
            limit = line.u - prior
            for b in FEES:
                margin = line(b)
                row = dict(model=model, fee_bp=b, signal=DATES[i], prior_u=prior, limit_u=limit,
                           cash_micro=margin + (10000 + b) * limit,
                           required_micro=(10000 + b) * limit, free_micro=margin,
                           signal_cap_bp=line.limit, prefix_cap_bp=book.cap,
                           covered="YES" if margin >= 0 else "NO",
                           status="FIXED" if b <= (line.limit if i == 0 else book.cap) else "PRO_FORMA")
                if preparation:
                    row.update(scope=PREP, submission="STOP")
                yield row


def measured(curve, fee):
    v = curve.values(fee)
    j, f, m = (v[h] for h in PERIODS)
    ratios = curve.ratios(fee)
    return dict(jan_bp=text(j), feb_bp=text(f), mean_bp=text(m),
                jan_ratio=ratios["jan"], feb_ratio=ratios["feb"], total_ratio=ratios["mean"],
                delta_bp=text(DELTA), mean_minus_plus_bp=text(m - DELTA),
                mean_minus_negative_bp=text(m + DELTA),
                jan_to_plus_bp=text((j - DELTA) / 2), feb_to_plus_bp=text((f - DELTA) / 2),
                jan_to_negative_bp=text((j + DELTA) / 2), feb_to_negative_bp=text((f + DELTA) / 2))


def missing(pair, curve):
    mean = curve.values(10)["mean"]
    t = curve.ratios(10)["mean"]
    for s, label in TARGETS.items():
        target = s * DELTA
        required = (6 * target - 2 * mean) / 4
        yield dict(pair=pair, fee_bp=10, status="FIXED", target=label, target_bp=text(target),
                   mean_bp=text(mean), needed_four_mean_bp=text(required),
                   exp_eight_needed=D ** s / t ** 2, kind="ALGEBRA_ONLY")


def analyze_curve(out, books, pair, curve, fixed_control):
    x, y = books[pair[0]], books[pair[2]]
    mode = "FIRST_ONLY" if fixed_control else "COMMON"
    start = 10 if fixed_control else 0
    check(x.cap >= 10 and y.cap >= 10, "reference funding")
    cap = min(50, x.cap) if fixed_control else min(50, x.cap, y.cap)

    def state(b):
        return status(books, pair, b, 10 if fixed_control else b)

    # В каждом режиме проверены концы и последняя финансируемая ставка
    for b in sorted({start, cap, 50}):
        control = 10 if fixed_control else b
        out["endpoints"].append(dict(pair=pair, mode=mode, fee_bp=b, control_bp=control,
            fixed_through_bp=cap, status=state(b), **measured(curve, b)))

    for h in PERIODS:
        coefficients = curve.derivative(h, start, 50)
        increasing = sign(coefficients[0]) > 0
        low, high = (start, 50) if increasing else (50, start)
        out["extrema"].append(dict(pair=pair, mode=mode, period=h, fee_bp=start, end_bp=50,
            bernstein_0=coefficients[0], bernstein_1=coefficients[1], bernstein_2=coefficients[2],
            direction="INCREASING" if increasing else "DECREASING",
            min_fee_bp=low, min_bp=text(curve.values(low)[h]), min_status=state(low),
            max_fee_bp=high, max_bp=text(curve.values(high)[h]), max_status=state(high),
            min_argument=curve.ratios(low)[h], max_argument=curve.ratios(high)[h]))

        for s, label in TARGETS.items():
            left, right = curve.side(h, start, s), curve.side(h, 50, s)
            interval = curve.isolate(h, s, start, 50)
            at_cap = curve.side(h, cap, s)
            if interval is None:
                check(left == right != 0, "missing crossing")
                kind = "ABOVE_THROUGHOUT" if left > 0 else "BELOW_THROUGHOUT"
                lo = hi = extra_lo = extra_hi = root_status = None
            else:
                lo, hi = interval
                check(0 <= hi - lo <= Q(1, 10**9), "width")
                check(curve.side(h, lo, s) * curve.side(h, hi, s) <= 0, "bracket")
                kind = "EQUALITY"
                extra_lo, extra_hi = lo - start, hi - start
                root_status = "FIXED" if left * at_cap <= 0 else "PRO_FORMA"
                for b in sorted({lo, hi}):
                    out["witnesses"].append(dict(pair=pair, mode=mode, period=h, target=label,
                        fee_bp=b, extra_bp=b-start, control_bp=10 if fixed_control else b,
                        status=state(b), sign=curve.side(h, b, s),
                        first_free_1_micro=x.reserves[0](b), first_free_2_micro=x.reserves[1](b),
                        **measured(curve, b)))
            out["thresholds"].append(dict(pair=pair, mode=mode, period=h, target=label,
                target_bp=text(s * DELTA), fee_bp=start, end_bp=50,
                start_sign=left, end_sign=right, end_status=state(50),
                fixed_through_bp=cap, fixed_end_sign=at_cap,
                result=kind, fee_lo_bp=lo, fee_hi_bp=hi,
                extra_lo_bp=extra_lo, extra_hi_bp=extra_hi, root_status=root_status))


def orders(books, fee):
    factors = {}
    for model in MODELS:
        book = books[model]
        factors[model] = (Q(book.jan(fee), 100_000_000_000),
                          Q(book.feb(fee), book.jan(fee)), Q(book.feb(fee), 100_000_000_000))
    funded = all(fee <= book.cap for book in books.values())
    for model in MODELS:
        ranks = {period + "_rank": 1 + sum(f[i] > factors[model][i] for f in factors.values())
                 for i, period in enumerate(PERIODS)}
        yield dict(model=model, fee_bp=fee, status="FIXED" if funded else "PRO_FORMA", **ranks)


def tables(books):
    with localcontext() as ctx:
        ctx.prec = 70
        out = {k: [] for k in ("growth", "extrema", "thresholds", "witnesses", "endpoints", "missing")}
        curves = {}
        for pair in PAIRS:
            x, y = books[pair[0]], books[pair[2]]
            curve = curves[pair] = Curve.from_books(x, y)
            for b in FEES:
                out["growth"].append(dict(pair=pair, fee_bp=b, status=status(books, pair, b),
                                          **measured(curve, b)))
            analyze_curve(out, books, pair, curve, False)
            analyze_curve(out, books, pair, Curve.from_books(x, y, True), True)
            out["missing"].extend(missing(pair, curve))
        out["separation"] = list(separate(curves))
        for r in out["separation"]:
            cap = min(books[p[i]].cap for p in (r["pair"], r["lower_pair"]) for i in (0, 2))
            r.update(fixed_through_bp=min(cap, r["end_bp"]),
                     end_status="FIXED" if r["end_bp"] <= cap else "PRO_FORMA")
        out["orders"] = [row for b in FEES for row in orders(books, b)]
        out["funding"] = list(reserve_rows(books, False))
        out["preparation"] = list(reserve_rows(books, True))
        out["levels"] = [dict(model=m, fee_bp=b, jan_micro=v.jan(b), feb_micro=v.feb(b),
                              jan_u=v.jan.u, cumulative_u=v.feb.u,
                              jan_at_zero_micro=v.jan.a, feb_at_zero_micro=v.feb.a,
                              status="FIXED" if b <= v.cap else "PRO_FORMA")
                         for m, v in books.items() for b in FEES]
        return {k: [dict(scope=SCOPE) | r for r in rows] for k, rows in out.items()}
