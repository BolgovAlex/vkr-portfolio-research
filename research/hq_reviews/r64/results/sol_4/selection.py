"""Отбор наблюдений по лимиту на панели изменений между закрытиями."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from fractions import Fraction
from math import ceil
from xml.etree import ElementTree as ET

BUFFERS = (0, 100, 200, 500)
SIDES = ("buy", "sell")
SIDE_LABELS = {"buy": "Покупка", "sell": "Продажа"}
ZERO = Fraction(0)


@dataclass(frozen=True)
class Observation:
    signal: str
    security_id: str
    adverse_bp: Fraction | None
    min_buffer_bp: int | None


def ratio(numerator, denominator):
    return Fraction(numerator, denominator) if denominator else None


def mean(values):
    return ratio(sum(values, ZERO), len(values))


def summarise(observations, buffer):
    known = [(row.adverse_bp, row.min_buffer_bp) for row in observations
             if row.adverse_bp is not None and row.min_buffer_bp is not None]
    all_moves = [value for value, _ in known]
    inside = [value for value, minimum in known if minimum <= buffer]
    excluded = [value for value, minimum in known if minimum > buffer]
    adverse = [value for value in all_moves if value > 0]
    all_mean, inside_mean, excluded_mean = map(mean, (all_moves, inside, excluded))
    dropped_fraction = ratio(len(excluded), len(known))
    bias = all_mean - inside_mean if all_mean is not None and inside_mean is not None else None
    severity = excluded_mean - inside_mean if excluded_mean is not None and inside_mean is not None else None
    product = None
    if dropped_fraction is not None and inside_mean is not None:
        product = dropped_fraction * severity if severity is not None else ZERO
    adverse_magnitude = sum(adverse, ZERO)
    excluded_magnitude = sum(excluded, ZERO)
    unknown = len(observations) - len(known)
    return {
        "status": "OK" if not unknown and inside else "UNKNOWN",
        "observations": len(observations), "known_count": len(known), "unknown_count": unknown,
        "inside_count": len(inside), "excluded_count": len(excluded),
        "inside_share_known": ratio(len(inside), len(known)), "excluded_share_known": dropped_fraction,
        "adverse_count": len(adverse),
        "favorable_count": sum(value < 0 for value in all_moves),
        "flat_count": sum(value == 0 for value in all_moves),
        "excluded_adverse_count": len(excluded),
        "adverse_count_excluded_share": ratio(len(excluded), len(adverse)),
        "adverse_magnitude_bp": adverse_magnitude if known else None,
        "excluded_adverse_magnitude_bp": excluded_magnitude if known else None,
        "adverse_magnitude_excluded_share": ratio(excluded_magnitude, adverse_magnitude),
        "mean_all_bp": all_mean, "mean_inside_bp": inside_mean, "mean_excluded_bp": excluded_mean,
        "excluded_minus_inside_bp": severity, "bias_bp": bias,
        "frequency_times_severity_bp": product,
    }


def parse_observations(observations):
    by_side = defaultdict(list)
    issues = []
    keys = set()
    for row in observations:
        side, signal, security_id = row.get("side"), row.get("signal"), row.get("security_id")
        key = f"{signal}/{security_id}/{side}"
        if side not in SIDES or not isinstance(signal, str) or not signal or not isinstance(security_id, str) or not security_id:
            return {}, [{"key": key, "reason": "INVALID_SELECTION_KEY"}]
        if key in keys:
            return {}, [{"key": key, "reason": "DUPLICATE_SELECTION_KEY"}]
        keys.add(key)
        status = row.get("status")
        if status == "UNKNOWN":
            issues.append({"key": key, "reason": "UNKNOWN_ADVERSE_CHANGE"})
            by_side[side].append(Observation(signal, security_id, None, None))
        elif status == "OK":
            raw_value, minimum = row.get("adverse_bp"), row.get("min_buffer_bp")
            if type(raw_value) not in (str, int, Fraction) or type(minimum) is not int:
                return {}, [{"key": key, "reason": "INVALID_EXACT_CHANGE_OR_BUFFER"}]
            try:
                value = Fraction(raw_value)
            except (ValueError, ZeroDivisionError):
                return {}, [{"key": key, "reason": "INVALID_EXACT_CHANGE_OR_BUFFER"}]
            if minimum != max(0, ceil(value)):
                return {}, [{"key": key, "reason": "INCONSISTENT_MIN_BUFFER"}]
            by_side[side].append(Observation(signal, security_id, value, minimum))
        else:
            return {}, [{"key": key, "reason": "INVALID_SELECTION_STATUS"}]
    return by_side, issues


def leave_one_date_out(observations, side, buffer, total):
    result = []
    for signal in sorted({row.signal for row in observations}):
        kept = [row for row in observations if row.signal != signal]
        subset = summarise(kept, buffer)
        full_bias, subset_bias = total["bias_bp"], subset["bias_bp"]
        result.append({
            "side": side, "buffer_bp": buffer, "excluded_signal": signal,
            "status": subset["status"], "remaining_known_count": subset["known_count"],
            "remaining_unknown_count": subset["unknown_count"], "remaining_inside_count": subset["inside_count"],
            "remaining_adverse_count": subset["adverse_count"],
            "remaining_excluded_adverse_count": subset["excluded_adverse_count"],
            "date_excluded_adverse_count": total["excluded_adverse_count"] - subset["excluded_adverse_count"],
            "remaining_excluded_adverse_magnitude_share": subset["adverse_magnitude_excluded_share"],
            "mean_all_bp": subset["mean_all_bp"], "mean_inside_bp": subset["mean_inside_bp"],
            "bias_bp": subset_bias,
            "change_in_bias_bp": subset_bias - full_bias
            if subset_bias is not None and full_bias is not None else None,
        })
    return result


def by_issuer(observations, side, buffer, total):
    grouped = defaultdict(list)
    for row in observations:
        grouped[row.security_id].append(row)
    result = []
    for security_id, group in sorted(grouped.items()):
        known = [row.adverse_bp for row in group if row.adverse_bp is not None]
        adverse = [value for value in known if value > 0]
        excluded = [value for value in known if value > buffer]
        n = len(excluded)
        excluded_magnitude = sum(excluded, ZERO)
        inside_mean = total["mean_inside_bp"]
        contribution = (ratio(excluded_magnitude - n * inside_mean, total["known_count"])
                        if inside_mean is not None and known else None)
        result.append({
            "side": side, "buffer_bp": buffer, "security_id": security_id,
            "known_count": len(known), "unknown_count": len(group) - len(known),
            "adverse_count": len(adverse), "excluded_adverse_count": n,
            "adverse_magnitude_bp": sum(adverse, ZERO) if known else None,
            "excluded_adverse_magnitude_bp": excluded_magnitude if known else None,
            "share_of_all_excluded_magnitude": ratio(excluded_magnitude, total["excluded_adverse_magnitude_bp"])
            if known else None,
            "bias_contribution_bp": contribution,
        })
    return result


def exact_records(records: Iterable[dict]):
    return [{key: str(value) if isinstance(value, Fraction) else value for key, value in row.items()}
            for row in records]


def selection_analysis(observations):
    """Оценивает разницу полных и условных средних, сохраняя точные дроби."""
    grouped, issues = parse_observations(observations)
    if not grouped:
        status = "STOP" if issues else "UNKNOWN"
        issues = issues or [{"key": "selection", "reason": "NO_OBSERVATIONS"}]
        return {"status": status, "issues": issues, "summary": {}, "rows": {}}

    totals, dates, issuers = [], [], []
    for side in SIDES:
        if side not in grouped:
            continue
        for buffer in BUFFERS:
            total = {"side": side, "buffer_bp": buffer, **summarise(grouped[side], buffer)}
            if not total["inside_count"]:
                issues.append({"key": f"{side}/{buffer}", "reason": "NO_INSIDE_LIMIT_OBSERVATIONS"})
            without_date = leave_one_date_out(grouped[side], side, buffer, total)
            usable = [row for row in without_date if row["change_in_bias_bp"] is not None]
            extrema = [row["bias_bp"] for row in usable]
            leading = max(usable, key=lambda row: abs(row["change_in_bias_bp"])) if usable else None
            totals.append({**total, "loo_defined_dates": len(usable),
                           "loo_min_bias_bp": min(extrema) if extrema else None,
                           "loo_max_bias_bp": max(extrema) if extrema else None,
                           "loo_most_influential_signal": leading["excluded_signal"] if leading else None,
                           "loo_largest_change_in_bias_bp": leading["change_in_bias_bp"] if leading else None})
            dates.extend(without_date)
            issuers.extend(by_issuer(grouped[side], side, buffer, total))

    totals = exact_records(totals)
    return {
        "status": "UNKNOWN" if issues else "OK", "issues": issues,
        "summary": {
            "signal_count": len({row.signal for rows in grouped.values() for row in rows}),
            "by_direction": {side: {str(row["buffer_bp"]): row for row in totals if row["side"] == side}
                             for side in SIDES if side in grouped},
        },
        "rows": {"selection_summary.csv": totals, "selection_by_issuer.csv": exact_records(issuers),
                 "selection_leave_one_date.csv": exact_records(dates)},
    }


def selection_svg(result):
    """Показывает долю отсечения и смещение среднего по направлениям лимита."""
    svg = ET.Element("svg", {"xmlns": "http://www.w3.org/2000/svg", "width": "960", "height": "622",
                             "viewBox": "0 0 960 622", "role": "img", "aria-labelledby": "heading description"})
    ET.SubElement(svg, "title", id="heading").text = "Отсечение изменений цен лимитом"
    ET.SubElement(svg, "desc", id="description").text = (
        "Доли числа и величины неблагоприятных изменений, отсеченные лимитом, и разность средних до и после отсечения"
    )
    ET.SubElement(svg, "style").text = (
        ".grid{stroke:#dbe3eb;stroke-width:1}.axis{stroke:#8493a3;stroke-width:1}"
    )
    ET.SubElement(svg, "rect", x="0", y="0", width="960", height="622", fill="#fff")

    text_style = {
        "header": {"font-size": "25", "font-weight": "bold"},
        "sub": {"font-size": "14", "fill": "#4a5a6c"},
        "label": {"font-size": "16", "font-weight": "bold"},
        "tick": {"font-size": "12", "fill": "#45566c"},
    }

    def label(x, y, value, style="", anchor=None):
        attrs = {"x": str(x), "y": str(y), "font-family": "DejaVu Sans,Arial,sans-serif",
                 "font-size": "13", "fill": "#16263b", **text_style.get(style, {})}
        if anchor:
            attrs["text-anchor"] = anchor
        ET.SubElement(svg, "text", attrs).text = value

    def line(x1, y1, x2, y2, **attrs):
        ET.SubElement(svg, "line", {"x1": str(x1), "y1": str(y1), "x2": str(x2), "y2": str(y2), **attrs})

    def panel(x, y, width, height, limit, percent=False):
        def xx(index):
            return x + width * (0.05 + 0.9 * BUFFERS[index] / BUFFERS[-1])

        def yy(value):
            return y + height * (1 - float(Fraction(value) / limit))

        for tick in range(5):
            value = Fraction(tick * limit, 4)
            level = yy(value)
            line(x, level, x + width, level, **{"class": "grid"})
            label(x - 10, level + 4, f"{tick * 25}%" if percent else f"{value:g}", "tick", "end")
        line(x, y + height, x + width, y + height, **{"class": "axis"})
        for index, buffer in enumerate(BUFFERS):
            label(xx(index), y + height + 21, str(buffer), "tick", "middle")
        return xx, yy

    def series(by_buffer, field, xx, yy, color, square=False):
        group = []
        for index, buffer in enumerate(BUFFERS):
            value = by_buffer.get(str(buffer), {}).get(field)
            if value is None:
                group.append(None)
                continue
            group.append((xx(index), yy(value)))
        for old, new in zip(group, group[1:]):
            if old and new:
                line(*old, *new, stroke=color, **{"stroke-width": "2.5", "stroke-dasharray": "6 4" if square else "none"})
        for point in group:
            if point is None:
                continue
            x, y = point
            if square:
                ET.SubElement(svg, "rect", {"x": f"{x - 3.5:.2f}", "y": f"{y - 3.5:.2f}", "width": "7", "height": "7",
                                            "fill": "#fff", "stroke": color, "stroke-width": "2"})
            else:
                ET.SubElement(svg, "circle", cx=f"{x:.2f}", cy=f"{y:.2f}", r="3.5", fill=color)

    def legend(x, y, color, value, dashed=False):
        line(x, y - 4, x + 24, y - 4, stroke=color,
             **{"stroke-width": "3", "stroke-dasharray": "6 4" if dashed else "none"})
        label(x + 33, y, value)

    summary = result["summary"]
    directions = summary.get("by_direction", {})
    label(52, 36, "Отсечение изменений цен лимитом", "header")
    if not directions:
        label(52, 62, "Недостаточно данных для оценки", "sub")
        return ET.tostring(svg, encoding="unicode") + "\n"
    known_count = max(row["known_count"] for data in directions.values() for row in data.values())
    label(52, 62, f"Изменение между закрытиями, известные пары {known_count}, даты сигнала {summary['signal_count']}", "sub")
    legend(52, 95, "#285f9e", "Доля отсеченных неблагоприятных случаев")
    legend(478, 95, "#a84b29", "Доля отсеченной суммы неблагоприятных движений", True)
    for side, start in zip(SIDES, (88, 553)):
        label(start, 130, SIDE_LABELS[side], "label")
        xx, yy = panel(start, 148, 353, 153, 1, percent=True)
        data = directions.get(side, {})
        series(data, "adverse_count_excluded_share", xx, yy, "#285f9e")
        series(data, "adverse_magnitude_excluded_share", xx, yy, "#a84b29", True)
    label(492, 344, "Буфер лимита, б.п.", "sub", "middle")

    label(52, 377, "Снижение среднего при отборе по лимиту, б.п.", "label")
    legend(654, 377, "#285f9e", "Покупка")
    legend(777, 377, "#a84b29", "Продажа", True)
    biases = [Fraction(row["bias_bp"]) for data in directions.values() for row in data.values() if row["bias_bp"] is not None]
    limit = max(100, 100 * ceil(max(biases, default=ZERO) / 100))
    xx, yy = panel(88, 403, 818, 147, limit)
    series(directions.get("buy", {}), "bias_bp", xx, yy, "#285f9e")
    series(directions.get("sell", {}), "bias_bp", xx, yy, "#a84b29", True)
    label(492, 595, "Буфер лимита, б.п.", "sub", "middle")
    return ET.tostring(svg, encoding="unicode") + "\n"
