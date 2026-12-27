"""Парная ценовая диагностика с равными весами сигналов."""

from fractions import Fraction
from html import escape
from math import ceil, floor


LEVELS = (("d05_bp", Fraction(1, 20)), ("d50_bp", Fraction(1, 2)), ("d95_bp", Fraction(19, 20)))
HORIZONS = ("aligned", "calendar")
METRICS = (
    "aligned_loss_bp", "calendar_loss_bp", "calendar_minus_aligned_bp",
    *(f"{horizon}_{model}_bp" for horizon in HORIZONS for model in ("h", "b")),
    *(f"{horizon}_{name}" for horizon in HORIZONS for name, _ in LEVELS),
    *(f"calendar_minus_aligned_{name}" for name, _ in LEVELS),
)


def exact(value):
    """JSON и CSV сохраняют дробь без округления."""
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else str(value)
    return value


def serialized(row):
    return {key: exact(value) for key, value in row.items()}


def mean(values):
    return sum(values, Fraction(0)) / len(values) if values else "UNKNOWN"


def pinball(y, q, quantile):
    error = y - q
    return (quantile - (error < 0)) * error


def preference(delta):
    if delta == "UNKNOWN":
        return "UNKNOWN"
    return "B" if delta < 0 else ("H" if delta > 0 else "TIE")


def directions(aligned, calendar):
    a, c = preference(aligned), preference(calendar)
    return {"aligned_preference": a, "calendar_preference": c,
            "strict_flip": {a, c} == {"B", "H"},
            "tie_transition": "TIE" in (a, c) and ("B" in (a, c) or "H" in (a, c))}


def pair_losses(record):
    aligned, calendar = (record[name] for name in HORIZONS)
    if aligned is None or calendar is None:
        return dict.fromkeys(METRICS, "UNKNOWN")

    output = {}
    for horizon, y in (("aligned", aligned), ("calendar", calendar)):
        h = [10_000 * pinball(y, q, t) for q, (_, t) in zip(record["h"], LEVELS, strict=True)]
        b = [10_000 * pinball(y, q, t) for q, (_, t) in zip(record["b"], LEVELS, strict=True)]
        output[f"{horizon}_h_bp"] = mean(h)
        output[f"{horizon}_b_bp"] = mean(b)
        for (name, _), value_h, value_b in zip(LEVELS, h, b, strict=True):
            output[f"{horizon}_{name}"] = value_b - value_h
        output[f"{horizon}_loss_bp"] = output[f"{horizon}_b_bp"] - output[f"{horizon}_h_bp"]
    for field in ("loss_bp", *(name for name, _ in LEVELS)):
        key = "calendar_minus_aligned_bp" if field == "loss_bp" else f"calendar_minus_aligned_{field}"
        output[key] = output[f"calendar_{field}"] - output[f"aligned_{field}"]
    return output


def transitions(rows):
    return {
        "strict_flips": sum(row["strict_flip"] for row in rows),
        "aligned_h_to_calendar_b": sum(
            (row["aligned_preference"], row["calendar_preference"]) == ("H", "B") for row in rows
        ),
        "aligned_b_to_calendar_h": sum(
            (row["aligned_preference"], row["calendar_preference"]) == ("B", "H") for row in rows
        ),
        "tie_transitions": sum(row["tie_transition"] for row in rows),
    }


def aggregate(rows):
    result = {field: mean([row[field] for row in rows]) for field in METRICS}
    return result | directions(result["aligned_loss_bp"], result["calendar_loss_bp"])


def group_rows(rows, field):
    grouped = {}
    for row in rows:
        grouped.setdefault(row[field], []).append(row)
    return dict(sorted(grouped.items()))


def by_date(completed, selected):
    groups = group_rows(selected, "signal")
    return [
        {"signal": signal, "completed_pairs": len(all_on_date), "paired_pairs": len(groups.get(signal, [])),
         "gross_unknown_with_price": sum(row["source_status"] == "UNKNOWN" for row in groups.get(signal, [])),
         **aggregate(groups.get(signal, [])), **transitions(groups.get(signal, []))}
        for signal, all_on_date in group_rows(completed, "signal").items()
    ]


def scope_summary(scope, pairs, dates):
    actual_dates = [row for row in dates if row["paired_pairs"]]
    result = aggregate(actual_dates)
    return {
        "scope": scope, "paired_dates": len(actual_dates), "paired_pairs": len(pairs), **result,
        **{f"key_{key}": value for key, value in transitions(pairs).items()},
        **{f"date_{key}": value for key, value in transitions(actual_dates).items()},
    }


def issuer_rows(known, dates):
    weights = {row["signal"]: Fraction(1, len(dates) * row["paired_pairs"]) for row in dates}
    rows = []
    for issuer, pairs in group_rows(known, "security_id").items():
        rows.append({
            "security_id": issuer, "paired_dates": len(pairs),
            **aggregate(pairs), **transitions(pairs),
            "weight_in_date_equal_mean": sum(weights[row["signal"]] for row in pairs),
            **{f"contribution_{field}": sum(weights[row["signal"]] * row[field] for row in pairs)
               for field in ("aligned_loss_bp", "calendar_loss_bp", "calendar_minus_aligned_bp")},
        })
    return rows


def loss_compare(records):
    """Сравнивает оба горизонта только на общей ценовой выборке."""
    completed, incomplete = [], 0
    loss_by_key = {}
    for record in records:
        if record["status"] == "INCOMPLETE":
            incomplete += 1
            continue
        key = record["signal"], record["security_id"]
        losses = pair_losses(record)
        info = losses | directions(losses["aligned_loss_bp"], losses["calendar_loss_bp"])
        loss_by_key[key] = serialized(info)
        completed.append({"signal": key[0], "security_id": key[1],
                          "source_status": record["status"], **info})

    paired = [row for row in completed if row["aligned_loss_bp"] != "UNKNOWN"]
    dates = by_date(completed, paired)
    known_dates = [row for row in dates if row["paired_pairs"]]
    conditional = [row for row in paired if row["source_status"] == "CONDITIONAL"]
    conditional_dates = by_date(completed, conditional)
    issuers = issuer_rows(paired, known_dates)
    all_summary = scope_summary("PRICE_ENDPOINTS", paired, dates)
    conditional_summary = scope_summary("SOURCE_CONDITIONAL_ONLY_PRICE_ENDPOINTS", conditional, conditional_dates)
    largest_pair = max(paired, key=lambda row: abs(row["calendar_minus_aligned_bp"]), default={})
    largest_date = max(known_dates, key=lambda row: abs(row["calendar_minus_aligned_bp"]), default={})
    summary = {
        "overall": serialized(all_summary), "conditional_only": serialized(conditional_summary),
        "completed_keys": len(completed), "incomplete_excluded": incomplete,
        "endpoint_unknown_excluded": len(completed) - len(paired),
        "gross_unknown_with_price_endpoints": len(paired) - len(conditional),
        "issuer_count": len(issuers),
        **{f"issuer_{key}": value for key, value in transitions(issuers).items()},
        "largest_pair_shift": serialized(largest_pair), "largest_date_shift": serialized(largest_date),
    }
    return {
        "summary": summary, "loss_by_key": loss_by_key,
        "rows": {
            "price_loss_summary.csv": [serialized(row) for row in (all_summary, conditional_summary)],
            "price_loss_by_date.csv": [serialized(row) for row in dates],
            "price_loss_by_issuer.csv": [serialized(row) for row in issuers],
        },
    }


def timing_svg(result):
    """Сопоставляет две датировки по знаку и величине B минус H."""
    by_signal = result["rows"].get("price_loss_by_date.csv", [])
    values = [
        {"signal": row["signal"], "calendar": Fraction(row["calendar_loss_bp"]),
         "aligned": Fraction(row["aligned_loss_bp"])}
        for row in by_signal if row["paired_pairs"]
    ]
    width, header, row_height = 960, 181, 32
    bottom = header + row_height * len(values)
    height = bottom + 59
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title description">',
        '<title id="title">Парная ценовая потеря по двум датировкам</title>',
        '<desc id="description">Ценовая диагностика B минус H по датам сигнала, в базисных пунктах</desc>',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        '<g font-family="system-ui, Arial, sans-serif" fill="#172f39">',
        '<text x="34" y="46" font-size="26" font-weight="650">Разность потерь B минус H по датам сигнала</text>',
        '<text x="34" y="76" font-size="15">Ценовые доходности, базисные пункты, меньше 0 означает меньшую потерю B</text>',
        '<circle cx="40" cy="111" r="5" fill="#067a72"/><text x="54" y="117" font-size="15">Назначенные закрытия</text>',
        '<rect x="271" y="106" width="10" height="10" fill="#af5b1d"/><text x="291" y="117" font-size="15">Сигнал и конец месяца</text>',
    ]
    if not values:
        parts.append('<text x="34" y="164" font-size="15">Нет сопоставимых конечных цен</text>')
        return "\n".join([*parts, "</g>", "</svg>", ""])

    xs = [row[name] for row in values for name in HORIZONS] + [Fraction(0)]
    interval = max(xs) - min(xs)
    step = max(1, ceil(interval / 140) * 20)
    low = min(floor(min(xs) / step) * step, -step)
    high = max(ceil(max(xs) / step) * step, step)

    def x_coord(value):
        return 149 + 765 * (value - low) / (high - low)

    for tick in range(low, high + 1, step):
        x = float(x_coord(tick))
        stroke = "#49626c" if tick == 0 else "#d7dfe3"
        parts.append(f'<line x1="{x:.2f}" y1="147" x2="{x:.2f}" y2="{bottom}" stroke="{stroke}" stroke-width="1"/>')
        parts.append(f'<text x="{x:.2f}" y="{bottom + 24}" text-anchor="middle" font-size="14">{tick}</text>')

    for index, row in enumerate(values):
        y = header + index * row_height
        a, c = (float(x_coord(row[name])) for name in HORIZONS)
        parts.append(f'<text x="34" y="{y + 5}" font-size="14">{escape(row["signal"])}</text>')
        parts.append(f'<line x1="{a:.2f}" y1="{y - 3}" x2="{c:.2f}" y2="{y + 3}" stroke="#a9b5b9" stroke-width="1.5"/>')
        parts.append(f'<circle cx="{a:.2f}" cy="{y - 3}" r="5" fill="#067a72"/>')
        parts.append(f'<rect x="{c - 4.5:.2f}" y="{y - 1.5}" width="9" height="9" fill="#af5b1d"/>')

    return "\n".join([*parts, "</g>", "</svg>", ""])
