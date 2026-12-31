"""Таблицы для главы по агрегатам"""

def fmt(x, digits=3):
    return "UNKNOWN" if x is None else f"{x:.{digits}f}".replace(".",",")


def section(summary, tables):
    if summary["status"] != "COMPLETE":
        return "## Прогноз рангов внутри J16\n\nSTOP. Причина в summary.json, результат UNKNOWN"
    lines = ["## Прогноз рангов внутри J16", "",
             "| Участок | Прогноз | Контроль | Пар | Разность корреляций | Верхняя четверть, разность в б.п. |",
             "|---|---|---|---:|---:|---:|"]
    for row in tables["paired"]:
        lines.append("| {period} | {left} | {right} | {rho_n} | ".format(**row)
                     +fmt(row["rho_diff"],4)+" | "+fmt(row["quarter_diff_bp"])+" |")
    return "\n".join(lines)
