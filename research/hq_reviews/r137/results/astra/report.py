"""Раздел главы по открытым счетчикам"""


def section(summary):
    if summary["status"] != "COMPLETE":
        return "## Удержание позиций\n\nSTOP. Причина в summary.json, результат UNKNOWN"
    lines = ["## Удержание позиций", "",
             "| Правило | Выручка | Число месяцев | Строгое преимущество | Совпадение пакетов в допуске |",
             "|---|---|---:|---:|---:|"]
    for row in summary["counts"]:
        if row["period"] == "STRICT":
            lines.append("| {name} | {mode} | {n} | {strict} | {close_vector} |".format(**row))
    return "\n".join(lines)
