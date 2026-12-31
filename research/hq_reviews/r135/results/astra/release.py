"""Только открытое представление уже рассчитанных агрегатов"""


def rounded(x):
    return round(x, 3) if x is not None else None


def public(tables):
    out = {k:[row.copy() for row in table] for k, table in tables.items()}
    # Единичный перевод выше численного допуска можно вычислить и из смежных пар
    protected = {m["name"] for m in out["models"]
                 if m["period"] == "STRICT" and m["moved"] - m["tiny"] < 2}
    for r in out["models"]:
        hidden = r["name"] in protected
        r["transfer_bp"] = None if hidden else rounded(r["transfer_bp"])
        r["transfer_release"] = "WITHHELD" if hidden else "AGGREGATE"
    for r in out["decisions"]:
        hidden = r["left"] in protected or r["right"] in protected
        # В расширении у пар разные наборы пропусков. Не отдавать пересекающиеся суммы
        overlap = r["period"] != "STRICT" and r["right"] != "keep"
        r["release"] = "WITHHELD" if hidden else "PARTIAL" if overlap else "AGGREGATE"
        for field in list(r):
            if field.endswith("_bp"):
                omit = hidden or (overlap and field.startswith(("simple_", "lost_value_")))
                r[field] = None if omit else rounded(r[field])
    for r in out["intervals"]:
        if r["metric"] in ("rho","quarter"):
            continue
        hidden = r["left"] in protected or r["right"] in protected
        overlap = r["period"] != "STRICT" and r["right"] != "keep"
        hide = hidden or (overlap and r["metric"] == "lost_value")
        if hide and r["status"] == "OK":
            r["status"] = "WITHHELD"
        for field in ("estimate","lower","upper"):
            r[field] = None if hide else rounded(r[field])
    return out
