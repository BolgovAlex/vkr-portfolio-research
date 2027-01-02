"""Масштаб эффекта и статистическое правило роста S01"""

from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r212 import feed


BLOCKS = ("6", "3", "12")
BASE_BP = 3
YEAR_HURDLE = D("1.005")
YEAR_HURDLE_PCT = (YEAR_HURDLE - 1) * 100


def _decimal(value):
    whole, _, frac = format(value if value else D(0), "f").partition(".")
    return f"{whole}.{frac.ljust(9, '0')}"


def _interval(lower, upper):
    return dict(low=_decimal(lower), high=_decimal(upper))


def _known(values):
    return all(v is not None and v != "" for v in values)


def _growth_rule(estimate, lower, upper):
    threshold = feed.DELTA
    negative = threshold.copy_negate()
    if estimate >= threshold and lower > 0:
        return "CANDIDATE_ADVANTAGE"
    if negative < lower and upper < threshold:
        return "PRACTICALLY_EQUAL"
    if estimate <= negative and upper < 0:
        return "CONTROL_ADVANTAGE"
    return "INCONCLUSIVE"


def _block(row):
    fields = tuple(row.get(k) for k in ("mean_bps", "lower_bps", "upper_bps"))
    if not _known(fields):
        return dict(statistical="UNKNOWN", reason="MISSING_INTERVAL", estimate_bp=None, interval_bp=None)
    estimate, lower, upper = map(D, fields)
    feed.require(all(v.is_finite() for v in (estimate, lower, upper)) and lower <= upper,
                 "парный интервал")
    return dict(
        statistical=_growth_rule(estimate, lower, upper),
        estimate_bp=_decimal(estimate), interval_bp=_interval(lower, upper),
    )


def _capital_bounds(c, rate):
    bands = []
    for side in ("left", "right"):
        levels = ((c.get(side) or {}).get("bands") or {})
        row = levels.get(rate) or {}
        fields = (row.get("nav_lo"), row.get("nav_hi"))
        if not _known(fields):
            return None
        lower, upper = map(D, fields)
        feed.require(lower.is_finite() and upper.is_finite() and 0 < lower <= upper,
                     "граница капитала")
        bands.append((lower, upper))
    return bands


def _economic(lower, upper):
    if upper <= 0:
        return "NONPOSITIVE"
    if lower >= feed.DELTA:
        return "AT_OR_ABOVE_HURDLE"
    if lower > 0 and upper < feed.DELTA:
        return "POSITIVE_BELOW_HURDLE"
    return "UNKNOWN"


def _effect(bands, months):
    (l_lo, l_hi), (r_lo, r_hi) = bands
    lo = (l_lo / r_hi).ln()
    hi = (l_hi / r_lo).ln()
    mean_lo, mean_hi = (v * feed.BP / months for v in (lo, hi))
    year_lo, year_hi = (((v * 12 / months).exp() - 1) * 100 for v in (lo, hi))
    target = YEAR_HURDLE ** (D(months) / 12)
    status = _economic(mean_lo, mean_hi)
    effect = dict(
        status="OK", economic=status,
        mean_bp=_interval(mean_lo, mean_hi),
        relative_year_pct=_interval(year_lo, year_hi),
        hurdle_gap_bp=_interval(mean_lo - feed.DELTA, mean_hi - feed.DELTA),
        hurdle_gap_year_pp=_interval(year_lo - YEAR_HURDLE_PCT, year_hi - YEAR_HURDLE_PCT),
        capital_gap_usd=_interval(l_lo - r_hi, l_hi - r_lo),
        hurdle_gap_usd=_interval(l_lo - target * r_hi, l_hi - target * r_lo),
    )
    if status == "UNKNOWN":
        effect["economic_reason"] = "BAND_TOUCHES_OR_STRADDLES_BOUNDARY"
    return effect


def decision(c):
    """Перевод внешних пределов капитала в эффект и расстояние до порога S01"""
    months = c.get("months")
    if months is not None:
        feed.require(type(months) is int and months > 0, "число месяцев")
    source = c.get("blocks") or {}
    blocks = {b: _block(source.get(b) or {}) for b in BLOCKS}
    levels = {}
    with localcontext() as ctx:
        ctx.prec = 55
        for bp in feed.RATES:
            rate = str(bp)
            bands = _capital_bounds(c, rate)
            if months is None or bands is None:
                level = dict(
                    status="UNKNOWN", economic="UNKNOWN", reason="MISSING_CAPITAL_OR_MONTHS",
                    mean_bp=None, relative_year_pct=None, hurdle_gap_bp=None,
                    hurdle_gap_year_pp=None, capital_gap_usd=None, hurdle_gap_usd=None,
                )
            else:
                level = _effect(bands, months)

            if bp == BASE_BP:
                level["statistical"] = blocks["6"]["statistical"]
                if level["statistical"] == "UNKNOWN":
                    level["statistical_reason"] = blocks["6"]["reason"]
            else:
                level["statistical"] = "UNKNOWN"
                level["statistical_reason"] = "NO_INTERVAL_AT_FEE"
            levels[rate] = level

    complete = all(x["status"] == "OK" for x in levels.values()) and all(
        x["statistical"] != "UNKNOWN" for x in blocks.values()
    )
    result = dict(status="OK" if complete else "UNKNOWN", levels=levels, blocks=blocks)
    if not complete:
        result["reason"] = "MISSING_INPUT"
    return result


def _display(bounds, decimals):
    if bounds is None:
        return "UNKNOWN"
    unit = D(1).scaleb(-decimals)
    values = [
        D(bounds[k]).quantize(unit, rounding=r)
        for k, r in (("low", ROUND_FLOOR), ("high", ROUND_CEILING))
    ]
    ends = [f"{v if v else D(0):,.{decimals}f}".replace(",", " ").replace(".", ",") for v in values]
    return " до ".join(ends)


def _panel(cases):
    primary = cases["STRICT/H-M"]["levels"]["10"]
    answer = (
        'При 10 б.п. эффект H-M за 270 месяцев STRICT лежит в пределах от '
        f'{_display(primary["relative_year_pct"], 6)} % в год, ниже порога 0,5 %'
        if primary["economic"] == "POSITIVE_BELOW_HURDLE" else
        "Аналитические границы H-M на 270 месяцах STRICT при 10 б.п."
    )
    names = {
        "PRACTICALLY_EQUAL": "Практически равно",
        "INCONCLUSIVE": "Неопределенно",
        "CANDIDATE_ADVANTAGE": "Преимущество кандидата",
        "CONTROL_ADVANTAGE": "Преимущество контроля",
        "UNKNOWN": "UNKNOWN",
    }
    rows = []
    for key, case in cases.items():
        level = case["levels"]["10"]
        rows.append([
            key.replace("/", " "),
            _display(level["mean_bp"], 6), _display(level["relative_year_pct"], 6),
            _display(level["capital_gap_usd"], 2), _display(level["hurdle_gap_usd"], 2),
            names[case["levels"]["3"]["statistical"]],
        ])
    return dict(
        title="Эффект при комиссии 10 б.п. и порог S01",
        answer=answer,
        columns=[
            "Окно и пара", "Эффект, лог. б.п. в месяц", "Отношение роста за год, %",
            "Разница капитала, USD", "Разница к порогу, USD", "Правило роста при 3 б.п.",
        ],
        rows=rows,
        note=(
            "Числа относятся к комиссии 10 б.п. на сторону без проскальзывания. "
            "Статистическое правило роста в последнем столбце относится к 3 б.п. и блоку "
            "6 месяцев. Долларовый порог равен капиталу правой книги, умноженному на "
            "1,005 в степени числа месяцев, деленного на 12. FLAT включает условное продолжение"
        ),
    )


def study():
    raw = {c["id"]: c for c in feed.cases()}
    cases = {}
    for period in feed.PERIODS:
        for pair in feed.PAIRS:
            key = f"{period}/{pair}"
            cases[key] = decision(raw[key])
    summary = dict(
        primary="STRICT/H-M", primary_fee_bp=10,
        hurdle=dict(mean_bp=_decimal(feed.DELTA), relative_year_pct=_decimal(YEAR_HURDLE_PCT)),
        economic_at_10={key: case["levels"]["10"]["economic"] for key, case in cases.items()},
        h_m_statistical_at_3={
            period: {b: row["statistical"] for b, row in cases[f"{period}/H-M"]["blocks"].items()}
            for period in feed.PERIODS
        },
    )
    return dict(cases=cases, summary=summary, panel=_panel(cases))
