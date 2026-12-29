"""Эффект последней даты и постоянного состава по обезличенным счетчикам."""


TERMINAL_FIELDS = {"n": "kept", "positive": "positive_kept", "full": "full_kept"}
WINDOW_FIELDS = ("years", "unique_ids", "always", "both_ends", "ever_full", "always_full")


def _count(value, location) -> int:
    if value is None:
        raise ValueError(f"UNKNOWN {location}")
    if type(value) is not int or value < 0:
        raise ValueError(f"STOP {location}")
    return value


def _check_nested(values, location):
    known = [value for value in values if value is not None]
    if any(left < right for left, right in zip(known, known[1:])):
        raise ValueError(f"STOP {location}")


def align_terminal(rows, terminal):
    """Соединить ретроспективное пересечение строго по дате сигнала."""
    indexed = {}
    previous = ""
    for item in terminal:
        signal = item.get("signal")
        if signal is None:
            raise ValueError("UNKNOWN terminal/signal")
        if not isinstance(signal, str) or signal <= previous:
            raise ValueError(f"STOP terminal/{signal}/order")
        indexed[signal] = item
        previous = signal
    signals = {row["signal"] for row in rows}
    missing = signals - indexed.keys()
    extra = indexed.keys() - signals
    if missing:
        raise ValueError(f"UNKNOWN terminal/{min(missing)}")
    if extra:
        raise ValueError(f"STOP terminal/{min(extra)}")
    last_signal = rows[-1]["signal"]
    final_n = rows[-1]["n"]
    result = []
    for row in rows:
        signal = row["signal"]
        losses = []
        matched = []
        for field, column in TERMINAL_FIELDS.items():
            current = row[field]
            reported = indexed[signal].get(column)
            kept = None if reported is None else _count(reported, f"terminal/{signal}/{column}")
            if kept is not None:
                if final_n is not None and kept > final_n:
                    raise ValueError(f"STOP terminal/{signal}/{column}")
                if current is not None and (kept > current or (signal == last_signal and kept != current)):
                    raise ValueError(f"STOP terminal/{signal}/{column}")
            matched.append(kept)
            if current is None or final_n is None:
                kept = None
            status = "UNKNOWN" if kept is None else "OK"
            lost = current - kept if kept is not None else None
            losses.append(lost)
            result.append(dict(signal=signal, return_month=row["return_month"], field=field,
                               pairs=current, kept=kept, lost=lost, status=status))
        _check_nested(matched, f"terminal/{signal}/kept_nesting")
        _check_nested(losses, f"terminal/{signal}/lost_nesting")
    return result


def terminal_total(rows, field):
    selected = [row for row in rows if row["field"] == field]
    count = sum(row["status"] == "OK" for row in selected)
    status = "OK" if selected and count == len(selected) else "UNKNOWN"
    totals = {key: sum(row[key] for row in selected) if status == "OK" else None for key in ("pairs", "kept", "lost")}
    return dict(field=field, months=len(selected), known_months=count, **totals, status=status)


def fixed_bounds(monthly, terminal, window):
    """Точные размеры общих n и full, доказуемый интервал для positive."""
    years, unique, always, both, ever_full, always_full = (
        _count(window.get(field), f"windows/{field}") for field in WINDOW_FIELDS
    )
    if not 0 <= always_full <= always <= both <= unique or not always_full <= ever_full <= unique:
        raise ValueError(f"STOP windows/{years}/nesting")
    grouped = {field: [row for row in terminal if row["field"] == field] for field in TERMINAL_FIELDS}
    if not monthly or any(len(items) != len(monthly) for items in grouped.values()):
        raise ValueError(f"UNKNOWN windows/{years}/months")
    first = grouped["n"][0]["kept"]
    if first is not None and first != both:
        raise ValueError(f"STOP windows/{years}/both_ends")
    known_widths = {field: [row[field] for row in monthly if row[field] is not None] for field in TERMINAL_FIELDS}
    known_kept = {field: [row["kept"] for row in items if row["kept"] is not None] for field, items in grouped.items()}
    for field, union, intersection in (("n", unique, always), ("full", ever_full, always_full)):
        if known_widths[field] and union < max(known_widths[field]):
            raise ValueError(f"STOP windows/{years}/{field}/union")
        if known_kept[field] and intersection > min(known_kept[field]):
            raise ValueError(f"STOP windows/{years}/{field}/intersection")
    excluded = [n["kept"] - positive["kept"] for n, positive in zip(grouped["n"], grouped["positive"])
                if n["kept"] is not None and positive["kept"] is not None]
    lower = always_full
    if len(excluded) == len(monthly):
        lower = max(lower, always - sum(excluded))
    upper = min([always, *known_kept["positive"]])
    if lower > upper:
        raise ValueError(f"STOP windows/{years}/positive")
    return {
        "n": dict(fixed_lower=always, fixed_upper=always),
        "positive": dict(fixed_lower=lower, fixed_upper=upper),
        "full": dict(fixed_lower=always_full, fixed_upper=always_full),
    }


def fixed_comparison(minimum, lower, upper, threshold):
    """Сравнить заданную ширину для обновляемого и одного состава."""
    if minimum is None:
        return "UNKNOWN"
    if minimum < threshold:
        return "MONTHLY_BELOW"
    if upper < threshold:
        return "MONTHLY_ONLY"
    if lower >= threshold:
        return "FIXED_WIDTH"
    return "UNKNOWN"
