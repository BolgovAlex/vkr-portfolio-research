"""Статическая сетка по архивным ценам для искусственного стакана"""

from collections import defaultdict
from fractions import Fraction
from math import ceil, floor
from xml.sax.saxutils import escape

from ladder import walk


DEPTHS = (5, 25, 100)
SIDES = ("buy", "sell")
STANDARD_SHARES = 100


def _limit_rows(row):
    close = int(row["close_cents"])
    if close <= 5:
        raise ValueError("NONPOSITIVE_ARTIFICIAL_PRICE")
    for side in SIDES:
        whole = int(row[f"{side}_limit_cents"])
        exact = Fraction(row[f"{side}_unrounded_limit_cents"])
        required = floor(exact) if side == "buy" else ceil(exact)
        if exact <= 0 or whole != required:
            raise ValueError(f"{side}: ROUNDED_LIMIT_CONFLICT")
        yield side, close, whole, exact


def _calculation(row_fields, close, whole, exact):
    side = row_fields["side"]
    depth = row_fields["first_level_shares"]
    rounded = walk(side, STANDARD_SHARES, close, whole, depth)
    continuous = walk(side, STANDARD_SHARES, close, exact, depth)
    values = {}
    for label, result in (("rounded", rounded), ("continuous", continuous)):
        if result["status"] != "OK":
            raise ValueError(f"{label}: ARTIFICIAL_WALK_{result['status']}")
        values[f"capacity_{label}_shares"] = sum(
            level["available"] for level in result["levels"] if level["within_limit"]
        )
        values[f"filled_{label}_shares"] = result["filled"]
        values[f"residual_{label}_shares"] = result["unfilled"]
        vwap = result["vwap_cents"]
        values[f"vwap_{label}_cents"] = str(vwap) if vwap is not None else None
    return {
        **row_fields, "status": "OK", "close_cents": close, "limit_rounded_cents": whole,
        "limit_continuous_cents": str(exact), **values,
        "limit_capacity_changed": values["capacity_rounded_shares"] != values["capacity_continuous_shares"],
        "fill_changed": rounded["filled"] != continuous["filled"],
        "vwap_changed": rounded["vwap_cents"] != continuous["vwap_cents"],
        "close_passes": close <= whole if side == "buy" else close >= whole,
        "mean_loss_to_close_cents": (
            str(Fraction(rounded["close_loss_cents"], rounded["filled"])) if rounded["filled"] else None
        ),
    }


def _unavailable(row_fields):
    return {
        **row_fields, "status": "UNKNOWN", "close_cents": None, "limit_rounded_cents": None,
        "limit_continuous_cents": None, "capacity_rounded_shares": None, "filled_rounded_shares": None,
        "residual_rounded_shares": None, "vwap_rounded_cents": None, "capacity_continuous_shares": None,
        "filled_continuous_shares": None, "residual_continuous_shares": None, "vwap_continuous_cents": None,
        "limit_capacity_changed": None, "fill_changed": None, "vwap_changed": None,
        "close_passes": None, "mean_loss_to_close_cents": None,
    }


def _counts(rows):
    known = [row for row in rows if row["status"] == "OK"]
    mean_losses = [Fraction(row["mean_loss_to_close_cents"]) for row in known if row["mean_loss_to_close_cents"] is not None]
    close_margins = [abs(row["limit_rounded_cents"] - row["close_cents"]) for row in known if row["close_passes"]]
    return {
        "keys": len(rows),
        "known_keys": len(known),
        "unknown_keys": len(rows) - len(known),
        "close_limit_refusals": sum(not row["close_passes"] for row in known),
        "first_level_refusals_after_close_pass": sum(
            row["close_passes"] and row["capacity_rounded_shares"] == 0 for row in known
        ),
        "some_levels_allowed_after_close_pass": sum(
            row["close_passes"] and 0 < row["capacity_rounded_shares"] < 15 * row["first_level_shares"]
            for row in known
        ),
        "zero_fills": sum(row["filled_rounded_shares"] == 0 for row in known),
        "partial_fills": sum(0 < row["filled_rounded_shares"] < STANDARD_SHARES for row in known),
        "full_fills": sum(row["filled_rounded_shares"] == STANDARD_SHARES for row in known),
        "vwap_defined": len(mean_losses),
        "min_close_margin_among_pass_cents": min(close_margins, default=None),
        "min_mean_loss_to_close_cents": str(min(mean_losses)) if mean_losses else None,
        "max_mean_loss_to_close_cents": str(max(mean_losses)) if mean_losses else None,
        "capacity_differences": sum(row["limit_capacity_changed"] for row in known),
        "fill_differences": sum(row["fill_changed"] for row in known),
        "vwap_differences": sum(row["vwap_changed"] for row in known),
    }


def _different_cutoffs(rows):
    by_period = defaultdict(list)
    for row in rows:
        side_depth = row["side"], row["first_level_shares"]
        by_period["ALL", "", "", *side_depth].append(row)
        by_period["DATE", row["signal"], row["date"], *side_depth].append(row)
    return [
        {"scope": scope, "signal": signal, "date": date, "side": side, "first_level_shares": depth, **_counts(group)}
        for (scope, signal, date, side, depth), group in sorted(by_period.items())
    ]


def _example(rows):
    eligible = [
        row for row in rows if row["side"] == "sell" and row["first_level_shares"] == 5
        and row["status"] == "OK" and 0 < row["filled_rounded_shares"] < STANDARD_SHARES
    ]
    if not eligible:
        return None
    selected = next((
        row for row in eligible if row["symbol"] == "PEG" and row["date"] == "2020-04-01"
    ), eligible[0])
    example = walk("sell", STANDARD_SHARES, selected["close_cents"], selected["limit_rounded_cents"], 5)
    deeper = walk("sell", STANDARD_SHARES, selected["close_cents"], selected["limit_rounded_cents"], 25)
    return {
        "symbol": selected["symbol"], "date": selected["date"], "signal": selected["signal"],
        "security_id": selected["security_id"], "close_cents": selected["close_cents"],
        "rounded_limit_cents": selected["limit_rounded_cents"], "continuous_limit_cents": selected["limit_continuous_cents"],
        "requested_shares": STANDARD_SHARES, "filled_shares": example["filled"], "residual_shares": example["unfilled"],
        "vwap_cents": str(example["vwap_cents"]), "levels": example["levels"],
        "deeper_filled_shares": deeper["filled"], "deeper_vwap_cents": (
            str(deeper["vwap_cents"]) if deeper["vwap_cents"] is not None else None
        ),
    }


def static_books(limit_rows):
    """Сравнивает допуск целочисленных цен по двум лимитам"""
    rows = []
    issues = []
    keys = set()
    for source in sorted(limit_rows, key=lambda row: (row["signal"], row["execution"], row["security_id"])):
        key_pieces = source["signal"], source["execution"], source["security_id"]
        key = "/".join(key_pieces)
        if key_pieces in keys:
            issues.append({"key": key, "reason": "DUPLICATE_STATIC_KEY"})
            return {"status": "STOP", "issues": issues, "summary": {}, "rows": {}}
        keys.add(key_pieces)
        facts = {
            "signal": key_pieces[0], "date": key_pieces[1], "security_id": key_pieces[2],
            "symbol": source["symbol"], "cohort": source["cohort"], "requested_shares": STANDARD_SHARES,
            "mark_issue": source.get("mark_issue", ""), "close_issue": source.get("close_issue", ""),
            "execution_issue": source.get("execution_issue", ""),
        }
        try:
            if source["status"] == "UNKNOWN":
                issues.append({"key": key, "reason": source.get("close_issue") or "STATIC_PRICE_UNKNOWN"})
                for side in SIDES:
                    for depth in DEPTHS:
                        rows.append(_unavailable({**facts, "side": side, "first_level_shares": depth}))
            elif source["status"] == "OK":
                for side, close, whole, exact in _limit_rows(source):
                    for depth in DEPTHS:
                        rows.append(_calculation({**facts, "side": side, "first_level_shares": depth}, close, whole, exact))
            else:
                raise ValueError("INCONSISTENT_STATIC_STATUS")
        except (ValueError, KeyError, ZeroDivisionError) as error:
            issues.append({"key": key, "reason": str(error)})
            return {"status": "STOP", "issues": issues, "summary": {}, "rows": {}}

    if not keys:
        issues.append({"key": "annual_depth", "reason": "NO_STATIC_KEYS"})
    known = [row for row in rows if row["status"] == "OK"]
    known_keys = len(known) // (len(SIDES) * len(DEPTHS))
    return {
        "status": "UNKNOWN" if issues else "OK",
        "issues": issues,
        "summary": {
            "scope": "SYNTHETIC_LADDER_STATIC", "requested_shares": STANDARD_SHARES,
            "first_level_depths_shares": list(DEPTHS), "execution_dates": len({date for _, date, _ in keys}),
            "keys": len(keys), "known_keys": known_keys, "unknown_keys": len(keys) - known_keys,
            "comparison_rows": len(rows), "known_comparisons": len(known),
            "capacity_differences": sum(row["limit_capacity_changed"] for row in known),
            "fill_differences": sum(row["fill_changed"] for row in known),
            "vwap_differences": sum(row["vwap_changed"] for row in known),
            "example": _example(rows),
        },
        "rows": {"annual_depth.csv": rows, "annual_depth_summary.csv": _different_cutoffs(rows)},
    }


def _line(x1, y1, x2, y2, cls):
    return f'<line class="{cls}" x1="{x1:.2f}" x2="{x2:.2f}" y1="{y1:.2f}" y2="{y2:.2f}"/>'


def _label(x, y, label, cls, anchor="start"):
    return f'<text class="{cls}" x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}">{escape(str(label))}</text>'


def _decimal(value):
    return f"{float(Fraction(value)):.3f}".rstrip("0").rstrip(".").replace(".", ",")


def depth_svg(result):
    """Рисует искусственные заявки на продажу и неисполненный остаток"""
    example = result["summary"].get("example")
    if not example:
        return '<svg xmlns="http://www.w3.org/2000/svg" width="720" height="60"><text x="20" y="35">Нет доступного примера</text></svg>\n'

    symbol = example["symbol"]
    date = example["date"]
    close = example["close_cents"]
    limit = example["rounded_limit_cents"]
    requested = example["requested_shares"]
    levels = example["levels"]
    filled = example["filled_shares"]
    residual = example["residual_shares"]
    bottom_price = min(limit, *(level["price_cents"] for level in levels)) - 1
    top_price = close + 1

    def x(shares):
        return 106 + 632 * shares / requested

    def y(price):
        return 162 + 232 * (top_price - price) / (top_price - bottom_price)

    nodes = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 840 545" role="img" aria-labelledby="title description">',
        '<title id="title">Искусственный стакан и остаток продажи</title>',
        '<desc id="description">Ступени описывают условные объемы при фиксированном лимите</desc>',
        """<style>
text { font-family: system-ui, Arial, sans-serif; fill: #182b36; }
.heading { font-size: 30px; font-weight: 700; }
.sub { font-size: 16px; }
.caption { font-size: 14px; fill: #334d5c; }
.axis-label { font-size: 15px; font-weight: 600; }
.tick { font-size: 13px; fill: #334d5c; }
.close-label { font-size: 14px; font-weight: 650; fill: #40596a; }
.limit-label { font-size: 14px; font-weight: 650; fill: #a24917; }
.residual-label { font-size: 15px; font-weight: 700; fill: #7d461e; }
.result { font-size: 17px; font-weight: 700; fill: #0c6459; }
.axis { stroke: #c3ced4; }
.close-line { stroke: #8d9da6; stroke-dasharray: 4 5; }
.limit-line { stroke: #a24917; stroke-width: 1.7; stroke-dasharray: 7 5; }
.fill-line { stroke: #44626f; stroke-width: 1.4; stroke-dasharray: 5 5; }
.step { stroke: #167566; stroke-width: 3.2; stroke-linecap: round; }
.blocked-step { stroke: #aa7a58; stroke-width: 2.2; stroke-dasharray: 3 4; }
</style>""",
        '<rect width="840" height="545" fill="#ffffff"/>',
        _label(52, 54, f"Продажа {symbol}, {date}", "heading"),
        _label(52, 82, "Искусственный стакан, 100 акций, 5 акций на первом уровне", "sub"),
        _label(52, 124, "Цена, центы за акцию", "axis-label"),
        f'<rect x="{x(filled):.2f}" y="148" width="{x(requested)-x(filled):.2f}" height="252" fill="#fff1df"/>',
        _line(x(0), 148, x(0), 400, "axis"),
        _line(x(0), 400, x(requested), 400, "axis"),
        _line(x(0), y(close), x(requested), y(close), "close-line"),
        _line(x(0), y(limit), x(requested), y(limit), "limit-line"),
        _line(x(filled), 148, x(filled), 400, "fill-line"),
        _label(x(requested) + 10, y(close) + 5, "Close", "close-label"),
        _label(x(requested) + 10, y(limit) + 5, "Лимит", "limit-label"),
        _label(x(0) - 12, y(close) + 5, close, "tick", "end"),
        _label(x(0) - 12, y(limit) + 5, limit, "tick", "end"),
        _label(x(filled + residual / 2), 163, f"Остаток {residual} акций", "residual-label", "middle"),
    ]
    quantity = 0
    previous_price = None
    ticks = [0]
    for level in levels:
        price = level["price_cents"]
        next_quantity = quantity + level["available"]
        visible_end = min(requested, next_quantity)
        style = "step" if level["within_limit"] else "blocked-step"
        if quantity >= requested:
            break
        if previous_price is not None:
            nodes.append(_line(x(quantity), y(previous_price), x(quantity), y(price), style))
        nodes.append(_line(x(quantity), y(price), x(visible_end), y(price), style))
        if price != limit and (example["close_cents"] - price > 2 or (top_price - bottom_price) < 18):
            nodes.append(_label(x(0) - 12, y(price) + 5, price, "tick", "end"))
        previous_price = price
        quantity = next_quantity
        ticks.append(visible_end)
    for tick in sorted({*ticks, filled, requested}):
        nodes.append(_line(x(tick), 400, x(tick), 406, "axis"))
        nodes.append(_label(x(tick), 423, tick, "tick", "middle"))
    nodes.extend((
        _label(x(requested), 447, "Глубина, акций нарастающим итогом", "axis-label", "end"),
        _label(52, 478, f"Заполнено {filled} из {requested}. Средняя цена {_decimal(example['vwap_cents'])} цента", "result"),
        _label(52, 502, f"При 25 акциях на первом уровне заполнено {example['deeper_filled_shares']} из {requested}"
               f" по {_decimal(example['deeper_vwap_cents'])} центов в среднем", "caption"),
        _label(52, 523, "Ценовой ориентир взят из условного Close, объемы заданы для учебного примера", "caption"),
        "</svg>",
    ))
    return "\n".join(nodes) + "\n"
