"""Оборот и максимальная просадка после заключительной продажи"""

from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r213 import feed


TURN_LIMIT = D(25)
DD_LIMIT = D(5)
QUANTUM = D("1e-18")
MAX_SLIP = max(feed.SLIPS)


def _known(values):
    return all(v is not None and v != "" for v in values)


def _bounds(row):
    if row and _known(row.get(k) for k in ("low", "high")):
        return feed.bounds(row)
    return None


def _interval(pair):
    if pair is None:
        return None
    lower = pair[0].quantize(QUANTUM, rounding=ROUND_FLOOR)
    upper = pair[1].quantize(QUANTUM, rounding=ROUND_CEILING)
    return dict(low=format(lower, "f"), high=format(upper, "f"))


def _number(value):
    return format(value.quantize(QUANTUM), "f")


def _status(bounds, ceiling):
    if bounds is None:
        return "UNKNOWN"
    if bounds[1] <= ceiling:
        return "PASS"
    if bounds[0] > ceiling:
        return "FAIL"
    return "UNKNOWN"


def _add(base, change):
    if base is None or change is None:
        return None
    return base[0] + change[0], base[1] + change[1]


def _turn_added(weights, months, slip):
    if weights is None or months is None:
        return None
    scale = D(1200) / months * (1 - D(slip) / feed.BP)
    return tuple(share * scale for share in weights)


def _draw_upper(gap, left_loss, right_loss):
    """Верх разности просадок для заданной разности до выхода, все в долях"""
    right_lo, right_hi = max(D(0), -gap), min(D(1), 1 - gap)
    right_dd = min(right_hi, max(right_lo, right_loss))
    left_dd = right_dd + gap
    return gap + left_loss * (1 - left_dd) - max(D(0), right_loss - right_dd)


def _draw_ranges(prior, upper, reverse_upper):
    """Внешние границы новой разности и ее приращения, обе в п.п."""
    lo, hi = prior
    final = -100 * reverse_upper(-lo), 100 * upper(hi)
    added = 100 * (-reverse_upper(-hi) - hi), 100 * (upper(lo) - lo)
    return final, added


def _book_increase(prior_low, prior_high, loss):
    return 100 * max(D(0), loss - prior_high), 100 * loss * (1 - prior_low)


def _continuous_upper(gap, left_weight, right_weight, fee, max_impact):
    """Максимум верхней границы по всему диапазону общего сдвига"""
    candidates = [fee, max_impact]
    if right_weight:
        critical = (
            -gap / right_weight, (1 - gap) / right_weight,
            (1 - gap) / (2 * right_weight),
        )
        candidates.extend(t for t in critical if fee <= t <= max_impact)
    return max(_draw_upper(gap, left_weight * t, right_weight * t) for t in candidates)


def _metrics(turn, dd):
    return dict(
        turnover_pp=_interval(turn), drawdown_pp=_interval(dd),
        turn_status=_status(turn, TURN_LIMIT), dd_status=_status(dd, DD_LIMIT),
    )


def _at_shift(base_turn, prior_dd, additions, losses):
    turn_change = turn_added = None
    if additions is not None:
        left, right = additions
        gap = left - right
        turn_change = (gap, gap)
        turn_added = dict(left=_number(left), right=_number(right), difference=_number(gap))

    draw = draw_added = None
    if prior_dd is not None and losses is not None:
        left_loss, right_loss = losses
        draw, gap_change = _draw_ranges(
            prior_dd, lambda d: _draw_upper(d, left_loss, right_loss),
            lambda d: _draw_upper(d, right_loss, left_loss),
        )
        lo, hi = prior_dd
        draw_added = dict(
            left=_interval(_book_increase(max(D(0), lo), min(D(1), 1 + hi), left_loss)),
            right=_interval(_book_increase(max(D(0), -hi), min(D(1), 1 - lo), right_loss)),
            difference=_interval(gap_change),
        )

    turn = _add(base_turn, turn_change)
    row = dict(_metrics(turn, draw), turnover_added_pp=turn_added, drawdown_added_pp=draw_added)
    row["status"] = "OK" if turn is not None and draw is not None else "UNKNOWN"
    if row["status"] == "UNKNOWN":
        row["reason"] = "MISSING_TURNOVER_DRAWDOWN_OR_CLOSE"
    return row


def _through_max_slip(base_turn, prior_dd, additions, weights, rate):
    turn_change = separate = None
    if additions is not None:
        left, right = additions
        discount = 1 - D(MAX_SLIP) / feed.BP
        gap = left - right
        turn_change = min(gap, gap * discount), max(gap, gap * discount)
        separate = left * discount - right, left - right * discount

    draw = draw_change = None
    if prior_dd is not None and weights is not None:
        fee = D(rate) / feed.BP
        max_impact = fee + (1 - fee) * D(MAX_SLIP) / feed.BP
        left, right = weights
        draw, draw_change = _draw_ranges(
            prior_dd, lambda d: _continuous_upper(d, left, right, fee, max_impact),
            lambda d: _continuous_upper(d, right, left, fee, max_impact),
        )

    return dict(
        _metrics(_add(base_turn, turn_change), draw),
        turnover_change_pp=_interval(turn_change), drawdown_change_pp=_interval(draw_change),
        turnover_change_separate_slips_pp=_interval(separate),
    )


def _can_close(c, source):
    for side in ("left", "right"):
        account = c.get(side) or {}
        if not _known(account.get(k) for k in ("nav3_usd", "cash3_usd")):
            return False
        if _bounds(source.get(side + "_usd")) is None:
            return False
    return True


def limits(c):
    """Добавляет последнюю продажу и проверяет односторонние лимиты S01"""
    months = c.get("months")
    if months is not None:
        feed.require(type(months) is int and months > 0, "число месяцев")
    levels, extra = {}, {}
    sources = c.get("levels") or {}
    with localcontext() as ctx:
        ctx.prec = 55
        for rate in feed.RATES:
            key = str(rate)
            source = sources.get(key) or {}
            base_turn = _bounds(source.get("turnover_pp"))
            base_dd = _bounds(source.get("drawdown_pp"))
            prior_dd = None
            if base_dd is not None:
                feed.require(-100 <= base_dd[0] <= base_dd[1] <= 100, "разность просадок")
                prior_dd = tuple(v / 100 for v in base_dd)
            before = dict(turn_status=_status(base_turn, TURN_LIMIT), dd_status=_status(base_dd, DD_LIMIT))

            scenarios = {}
            can_close = _can_close(c, source)
            weights = None
            for slip in feed.SLIPS:
                losses = None
                if can_close:
                    closed = [feed.close(c, side, rate, slip) for side in ("left", "right")]
                    weights = tuple(x["weight"] for x in closed)
                    losses = tuple(1 - x["factor"] for x in closed)
                additions = _turn_added(weights, months, slip)
                scenarios[str(slip)] = _at_shift(base_turn, prior_dd, additions, losses)

            levels[key] = scenarios
            extra[key] = dict(
                before=before,
                changed_on_grid={
                    field: {slip: row[field] for slip, row in scenarios.items() if row[field] != old}
                    for field, old in before.items()
                },
                through_100=_through_max_slip(
                    base_turn, prior_dd, _turn_added(weights, months, 0), weights, rate,
                ),
            )

    complete = all(row["status"] == "OK" for scenarios in levels.values() for row in scenarios.values())
    result = dict(status="OK" if complete else "UNKNOWN", levels=levels, extra=extra)
    if not complete:
        result["reason"] = "MISSING_INPUT"
    return result


def _display(value, rounding=None):
    if value is None:
        return "UNKNOWN"
    point = D(value).quantize(D("0.000001"), rounding=rounding)
    return f"{point if point else D(0):,.6f}".replace(",", " ").replace(".", ",")


def _display_interval(bounds):
    if bounds is None:
        return "UNKNOWN"
    lo = _display(bounds["low"], ROUND_FLOOR)
    hi = _display(bounds["high"], ROUND_CEILING)
    return f"{lo} до {hi}"


def _panel(cases):
    primary = cases["STRICT/H-M"]["levels"]["10"]["0"]
    answer = "H-M на 270 месяцах STRICT при продаже по отметке и комиссии 10 б.п."
    if primary["turn_status"] == primary["dd_status"] == "PASS":
        turn = _display(primary["turnover_pp"]["high"], ROUND_CEILING)
        dd = _display(primary["drawdown_pp"]["high"], ROUND_CEILING)
        answer += (f" сохраняет оба лимита. Верх разности оборота {turn} п.п., "
                   f"просадки {dd} п.п.")
    rows = []
    for key, case in cases.items():
        row = case["levels"]["10"]["0"]
        added = row["turnover_added_pp"] or {}
        rows.append([
            key.replace("/", " "), _display(added.get("difference")),
            _display_interval(row["turnover_pp"]), row["turn_status"],
            _display_interval(row["drawdown_pp"]), row["dd_status"],
        ])
    return dict(
        title="Лимиты оборота и просадки после продажи",
        answer=answer,
        columns=[
            "Окно и пара", "Добавка к разности оборота, п.п.", "Годовой оборот, разность п.п.",
            "Лимит +25 п.п.", "Макс. просадка, разность п.п.", "Лимит +5 п.п.",
        ],
        rows=rows,
        note=(
            "Левая книга минус правая. Комиссия 10 б.п. на сторону, продажа по отметке "
            "после последней оценки. Годовой оборот приведен по числу всех месяцев. "
            "Границы просадки учитывают неизвестное положение последней отметки относительно пиков. "
            "FLAT включает условное продолжение"
        ),
    )


def study():
    cases = {c["id"]: limits(c) for c in feed.cases()}
    primary = cases["STRICT/H-M"]["levels"]["10"]["0"]
    summary = dict(
        primary="STRICT/H-M", primary_fee_bp=10, primary_slip_bp=0,
        at_primary={
            k: primary[k] for k in ("turnover_pp", "drawdown_pp", "turn_status", "dd_status")
        },
        through_100_at_10={
            key: {k: case["extra"]["10"]["through_100"][k] for k in ("turn_status", "dd_status")}
            for key, case in cases.items()
        },
    )
    return dict(cases=cases, summary=summary, panel=_panel(cases))
