"""Тарифная чувствительность на фиксированном исполнении R23"""

from collections import Counter
from fractions import Fraction

from r186 import feed

FEES = ("0", "3", "10")
THRESHOLD_BP = 10
BP = 10_000


def _check(condition):
    if not condition:
        raise ValueError("STOP несовместимая строка исполнения")


def _number(value):
    _check(type(value) in (int, Fraction))
    return Fraction(value)


def _exact_budget(r):
    _check(type(r) is dict)
    status, scope = r.get("status"), r.get("scope")
    side, q, upper = r.get("side"), r.get("q_lo"), r.get("q_hi")
    _check(side in ("BUY", "SELL") and type(q) is int and type(upper) is int and 0 <= q <= upper)
    if status == "UNKNOWN":
        _check(scope == "VISIBLE_ONLY" and r.get("reason") == "DEPTH" and q < upper)
    else:
        _check(status in ("FULL", "PARTIAL", "REJECT") and scope == "COMPLETE" and q == upper)
        _check((q == 0) == (status == "REJECT"))

    answer = dict(case_id=r.get("case_id"), status=status, scope=scope)
    _check(isinstance(answer["case_id"], str) and bool(answer["case_id"]))
    if not q:
        return dict(
            answer, max_fee_bp=None, feasible_zero=None, p_bp=None,
            signal_base_usd=None, gross_usd=None, pre_fee_usd=None,
            limit_usd=None, limit_per_share_usd=None, fee_room_usd=None,
            fee_room_per_share_usd=None,
            **{name: dict.fromkeys(FEES) for name in (
                "t_by_fee", "over_by_fee", "mixed_t_by_fee", "mixed_over_by_fee", "mixed_error_by_fee",
            )},
        )

    mid, price, gross, pre_fee = (
        _number(r.get(key)) for key in ("signal_mid_usd", "vwap_usd", "gross_usd", "pre_fee_usd")
    )
    _check(mid > 0 and price > 0 and gross == q * price)
    base = q * mid
    sign = 1 if side == "BUY" else -1
    _check(pre_fee == sign * (gross - base))
    fee = r.get("fee_usd")
    if fee is not None:
        _check(_number(fee) == gross * Fraction(3, BP))

    limit = base * Fraction(THRESHOLD_BP, BP)
    room = limit - pre_fee
    price_bp = BP * pre_fee / base
    correct = {rate: price_bp + int(rate) * gross / base for rate in FEES}
    mixed = {rate: price_bp + int(rate) for rate in FEES}
    posted = r.get("total_bps_signal")
    if posted is not None:
        _check(_number(posted) == correct["3"])

    return dict(
        answer,
        max_fee_bp=BP * room / gross,
        feasible_zero=room >= 0,
        p_bp=price_bp,
        signal_base_usd=base, gross_usd=gross, pre_fee_usd=pre_fee,
        limit_usd=limit, limit_per_share_usd=limit / q,
        fee_room_usd=room, fee_room_per_share_usd=room / q,
        t_by_fee=correct,
        over_by_fee={key: x > THRESHOLD_BP for key, x in correct.items()},
        mixed_t_by_fee=mixed,
        mixed_over_by_fee={key: x > THRESHOLD_BP for key, x in mixed.items()},
        mixed_error_by_fee={key: mixed[key] - x for key, x in correct.items()},
    )


def _json(value):
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json(item) for item in value]
    return value


def budget(r):
    """Проверить порог на положительном известном или видимом количестве"""
    return _json(_exact_budget(r))


def _summary(records):
    n = len(records)
    flags = {rate: [r["over_by_fee"][rate] for r in records] for rate in FEES}
    rates = {}
    for rate, over in flags.items():
        count = sum(over)
        mixed = [r["mixed_over_by_fee"][rate] for r in records]
        false_over = sum(b and not a for a, b in zip(over, mixed, strict=True))
        missed = sum(a and not b for a, b in zip(over, mixed, strict=True))
        rates[rate] = dict(
            over=count, within=n - count,
            at_limit=sum(r["t_by_fee"][rate] == THRESHOLD_BP for r in records),
            over_share=Fraction(count, n) if n else None,
            changed_by_mixed_base=false_over + missed, false_over=false_over, missed_over=missed,
        )
    transitions = {}
    for early, late in (("0", "3"), ("3", "10"), ("0", "10")):
        eligible = rates[early]["within"]
        crossed = sum(not a and b for a, b in zip(flags[early], flags[late], strict=True))
        transitions[f"{early}_to_{late}"] = dict(
            crossed=crossed, within_at_lower_fee=eligible,
            crossed_share=Fraction(crossed, eligible) if eligible else None,
        )
    return dict(positive=n, impossible_at_zero=rates["0"]["over"], fees=rates, transitions=transitions)


def _example(pair):
    row, result = pair
    return dict(
        result, side=row["side"], symbol=row["symbol"], delay_ms=row["delay_ms"],
        quantity=row["q_lo"], signal_mid_usd=row["signal_mid_usd"], vwap_usd=row["vwap_usd"],
    )


def _max_errors(exact):
    errors = {}
    for rate in FEES:
        row, values = max(exact, key=lambda pair: abs(pair[1]["mixed_error_by_fee"][rate]))
        error = values["mixed_error_by_fee"][rate]
        errors[rate] = dict(
            absolute_bp=abs(error), signed_bp=error, case_id=row["case_id"],
            correct_t_bp=values["t_by_fee"][rate], mixed_t_bp=values["mixed_t_by_fee"][rate],
        )
    return errors


def _synthetic():
    sample = dict(
        case_id="TEST_BUY_EQUAL_ON_MIXED_BASE", status="FULL", scope="COMPLETE",
        side="BUY", q_lo=100, q_hi=100, signal_mid_usd=Fraction(100),
        vwap_usd=Fraction("100.07"), gross_usd=Fraction(10007), pre_fee_usd=Fraction(7),
    )
    return _example((dict(sample, symbol="TEST", delay_ms=0), _exact_budget(sample)))


def study():
    """Сравнить тарифы на неизменных результатах, видимую часть оставить отдельно"""
    rows = feed.cases()
    results = [(r, _exact_budget(r)) for r in rows]
    exact = [(r, b) for r, b in results if b["feasible_zero"] is not None and b["scope"] == "COMPLETE"]
    visible = [b for _, b in results if b["feasible_zero"] is not None and b["scope"] == "VISIBLE_ONLY"]
    _check(bool(exact))

    def filtered(*, side=None, delay=None):
        return _summary([
            b for r, b in exact if (side is None or r["side"] == side)
            and (delay is None or r["delay_ms"] == delay)
        ])

    sides = ("BUY", "SELL")
    delays = (0, 100, 1000)
    return _json(dict(
        source_cases=len(rows),
        threshold_bp=Fraction(THRESHOLD_BP),
        status_counts=dict(Counter(r["status"] for r in rows)),
        exact=dict(
            overall=_summary([b for _, b in exact]),
            by_side={side: filtered(side=side) for side in sides},
            by_delay_ms={str(delay): filtered(delay=delay) for delay in delays},
            by_side_delay_ms={
                side: {str(delay): filtered(side=side, delay=delay) for delay in delays}
                for side in sides
            },
            full_only=_summary([b for _, b in exact if b["status"] == "FULL"]),
        ),
        visible_only=_summary(visible),
        max_mixed_error=_max_errors(exact),
        examples=dict(
            low_signal_price=_example(min(exact, key=lambda pair: pair[0]["signal_mid_usd"])),
            high_signal_price=_example(max(exact, key=lambda pair: pair[0]["signal_mid_usd"])),
            zero_fee_impossible=_example(min(exact, key=lambda pair: pair[1]["max_fee_bp"])),
            synthetic_boundary=_synthetic(),
        ),
    ))
