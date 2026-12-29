"""Полные годы описательной ширины по месячным агрегатам архива."""

FIRST, LAST = 1972, 2021
WINDOWS = (1997, 1987, 1982, 1972)
THRESHOLDS = (8, 16, 100, 250, 400)
SERIES = ("x60", "single")
SCOPES = ("ALL", "MASK")


def annual(months, first=FIRST, last=LAST):
    """Сохранить месячные знаменатели и отдельно минимум полного года."""
    years = []
    for year in range(first, last + 1):
        entries = [months[month] for month in (f"{year}-{i:02d}" for i in range(1, 13)) if month in months]
        for scope in SCOPES:
            chosen = entries if scope == "ALL" else [entry for entry in entries if entry["mask"] == 1]
            row = {
                "year": year, "scope": scope, "calendar_months": 12, "rows": len(entries),
                "in_scope_months": len(chosen), "h60_known_months": sum(entry["h60"] is not None for entry in chosen),
            }
            for name in SERIES:
                available = [entry[name] for entry in chosen if entry[name] is not None]
                count = len(available)
                row[f"{name}_known_months"] = count
                row[f"{name}_year_status"] = "FULL" if count == 12 else ("PARTIAL" if count else "UNKNOWN")
                row[f"{name}_monthly_min"] = min(available, default=None)
                row[f"{name}_full_year_min"] = min(available) if count == 12 else None
                row[f"{name}_zero_months"] = available.count(0) if count else None
                for threshold in THRESHOLDS:
                    qualified = sum(width >= threshold for width in available) if count else None
                    row[f"{name}_ge{threshold}_months"] = qualified
            years.append(row)
    return years


def _runs(years, end):
    blocks = []
    for year in years:
        if not blocks or year != blocks[-1][-1] + 1:
            blocks.append([])
        blocks[-1].append(year)
    longest = max(blocks, key=len, default=[])
    tail = blocks[-1] if blocks and blocks[-1][-1] == end else []
    return longest, tail


def _range(block, label):
    return {f"{label}_years": len(block), f"{label}_from": block[0] if block else None,
            f"{label}_through": block[-1] if block else None}


def consecutive(annual_rows, windows=WINDOWS, through=LAST):
    """Посчитать непрерывные полные годы в каждом окне для двух областей."""
    result = []
    for start in windows:
        for scope in SCOPES:
            window = [row for row in annual_rows if row["scope"] == scope and start <= row["year"] <= through]
            in_scope = sum(row["in_scope_months"] for row in window)
            for name in SERIES:
                full = [row for row in window if row[f"{name}_year_status"] == "FULL"]
                partial = sum(row[f"{name}_year_status"] == "PARTIAL" for row in window)
                known = sum(row[f"{name}_known_months"] for row in window)
                for threshold in THRESHOLDS:
                    years = sorted(row["year"] for row in full if row[f"{name}_ge{threshold}_months"] == 12)
                    longest, tail = _runs(years, through)
                    result.append({
                        "from_year": start, "through_year": through, "scope": scope,
                        "series": name, "threshold": threshold, "calendar_months": (through - start + 1) * 12,
                        "in_scope_months": in_scope, "known_months": known, "full_years": len(full),
                        "partial_years": partial, "unknown_years": through - start + 1 - len(full) - partial,
                        "qualifying_years": len(years), **_range(longest, "longest"), **_range(tail, "ending"),
                    })
    return result
