"""Парное покрытие годовых итогов и граница отношения на неизвестной массе"""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from math import lcm, prod

from r191 import feed


REGIMES = tuple(range(len(feed.WEIGHTS)))
UNITS = lcm(*(w.denominator for w in feed.WEIGHTS))
WEIGHT_UNITS = tuple(int(w * UNITS) for w in feed.WEIGHTS)
PAIRS = (("B", "H"), ("B", "M"), ("H", "M"))


def _text(number):
    if number is None:
        return None
    return format(number, "f") if number.as_tuple().exponent <= -12 else f"{number:.12f}"


def _sign(ratio):
    if ratio > 1:
        return "POSITIVE"
    if ratio < 1:
        return "NEGATIVE"
    return "ZERO"


def _log(ratio):
    if ratio == 1:
        return Decimal(0)
    # Дополнительные значащие цифры для отношения, очень близкого к единице
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, len(str(ratio.denominator)) + 2)
        return (Decimal(ratio.numerator) / Decimal(ratio.denominator)).ln()


def _values(data, version):
    if set(data) != set(feed.BOOKS):
        raise ValueError("STOP")
    result = {}
    for book in feed.BOOKS:
        rows = data[book]
        if len(rows) != len(REGIMES):
            raise ValueError("STOP")
        values = []
        for i, row in enumerate(rows):
            nav = row["nav_usd"]
            if (
                row["version"] != version
                or row["book"] != book
                or type(row["regime"]) is not int
                or row["regime"] != i
                or row["weight"] != feed.WEIGHTS[i]
            ):
                raise ValueError("STOP")
            if row["status"] == "PASS":
                if not isinstance(nav, Decimal) or not nav.is_finite() or nav <= 0:
                    raise ValueError("STOP")
            elif row["status"] != "UNKNOWN" or nav is not None:
                raise ValueError("STOP")
            values.append(nav)
        result[book] = values
    return result


def _pair(values, left, right, omit=()):
    ratios = {
        i: Fraction(values[left][i]) / Fraction(values[right][i])
        for i in REGIMES
        if i not in omit and values[left][i] is not None and values[right][i] is not None
    }
    paired = sum(WEIGHT_UNITS[i] for i in ratios)
    unknown = UNITS - paired
    product = prod((q ** WEIGHT_UNITS[i] for i, q in ratios.items()), start=Fraction(1))
    log_product = _log(product)
    contribution = 10_000 * log_product / UNITS
    boundary = (-log_product / unknown).exp() if unknown else None

    return {
        "paired_mass": _text(Decimal(paired) / UNITS),
        "unknown_mass": _text(Decimal(unknown) / UNITS),
        "paired_regimes": list(ratios),
        "unknown_regimes": [i for i in REGIMES if i not in ratios],
        "regime_signs": {str(i): _sign(ratios[i]) if i in ratios else None for i in REGIMES},
        "known_log_contribution_bp": _text(contribution),
        "paired_mean_log_gap_bp": _text(10_000 * log_product / paired) if paired else None,
        "paired_gap_sign": _sign(product) if paired else None,
        "gap_status": "UNKNOWN" if unknown else "PASS",
        "gap_sign": None if unknown else _sign(product),
        "log_gap_bp": None if unknown else _text(contribution),
        "ratio_boundary": _text(boundary),
        "shortfall_boundary": _text(1 - boundary) if boundary is not None else None,
    }, product, unknown


def _coverage(early, later):
    values = {"R19": _values(early, "R19"), "R77": _values(later, "R77")}
    result = {
        version: {f"{a}-{b}": _pair(tables, a, b)[0] for a, b in PAIRS}
        for version, tables in values.items()
    }
    return {"status": "PASS", **result}, values


def coverage(early, later):
    """Сравнить покрытия двух версий по одинаковым режимам внутри каждой"""
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 60, ROUND_HALF_EVEN
        try:
            return _coverage(early, later)[0]
        except (KeyError, TypeError, ValueError):
            raise ValueError("STOP") from None


def study():
    """Добавить чувствительность R19 к исключению режимов и контроль маски R77"""
    early, later = feed.books("R19"), feed.books("R77")
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 60, ROUND_HALF_EVEN
        result, values = _coverage(early, later)
        if result["R19"]["B-H"]["gap_status"] != "PASS":
            result["leave_one_out"] = {"status": "UNKNOWN", "most_vulnerable_regime": None, "rows": []}
        else:
            hidden = [_pair(values["R19"], "B", "H", (i,)) for i in REGIMES]
            scale = lcm(*(unknown for _, _, unknown in hidden))
            # Сравниваем одинаковые целые степени порогов точно, до вывода Decimal
            most_vulnerable = max(
                REGIMES,
                key=lambda i: hidden[i][1] ** -(scale // hidden[i][2]),
            )
            result["leave_one_out"] = {
                "status": "PASS",
                "version": "R19",
                "pair": "B-H",
                "most_vulnerable_regime": most_vulnerable,
                "rows": [
                    {"omitted_regime": i, **report} for i, (report, _, _) in enumerate(hidden)
                ],
            }
        missing_later = result["R77"]["B-H"]["unknown_regimes"]
        result["r19_with_r77_mask"] = {
            "version": "R19",
            "pair": "B-H",
            **_pair(values["R19"], "B", "H", missing_later)[0],
        }
    return result
