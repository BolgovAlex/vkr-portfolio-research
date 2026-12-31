"""Представление сводок в числах рукописи"""

from .diagnosis import UNKNOWN


def fmt(value, digits=3):
    return UNKNOWN if value is None else f"{value:,.{digits}f}".replace(","," ").replace(".",",")


def section(summary, tables):
    if summary["status"] != "COMPLETE":
        return "## Качество прогноза\n\nSTOP. Причина в summary.json, выводы за незавершенный участок остаются UNKNOWN"
    scope = summary["scope"]
    scores = {(r["period"],r["weight"],r["level"]):r for r in tables["quality"]}
    periods = {"STRICT":"До 28.06.2019", "LATE":"Последние 30 месяцев", "ALL":"Весь период"}
    lines = ["## Как связаны ошибка прогноза, порядок акций и капитал", "",
             f'Знаменатель evaluated - {scope["evaluated"]} допущенных дат строгого участка с хотя бы одним наблюдаемым ответом для девяти квантилей при равной массе выпусков. Строгий участок содержит {scope["strict_signals"]} месяцев. Всего рассмотрено {scope["signals"]} месяцев, в том числе {scope["ready"]} с допуском', "",
             "| Уровень | H | B | Полусумма | B минус H | Попадание H, % | Попадание B, % |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for row in tables["quality"]:
        if row["period"]!="STRICT" or row["weight"]!="EQUAL":
            continue
        name = {"THREE":"Три опорных","NINE":"Все девять","OTHER_SIX":"Остальные шесть"}.get(
            row["level"],row["level"]+"%")
        data = [fmt(row[k]) for k in ("H_bp","B_bp","MID_bp","B_minus_H_bp")]
        data.extend(fmt(100*row[k],2) if row[k] is not None else "-" for k in ("H_hit","B_hit"))
        lines.append("| "+" | ".join([name,*data])+" |")
    lines.extend(["","### Вес акций в оценке потерь","",
                  "| Участок | Веса | Месяцы | H | B | Полусумма | B минус H |",
                  "|---|---|---:|---:|---:|---:|---:|"])
    for period, name in periods.items():
        for key in ("EQUAL","H","B"):
            row = scores[period,key,"NINE"]
            data = [fmt(row[k]) for k in ("H_bp","B_bp","MID_bp","B_minus_H_bp")]
            lines.append("| "+" | ".join([name,"Поровну" if key=="EQUAL" else key,str(row["months"]),*data])+" |")
    lines.extend(["","### Ранжирование","",
                  "| Участок | Месяцы | Корреляция H | Корреляция B | Разброс H | Разброс B | Разброс факта |",
                  "|---|---:|---:|---:|---:|---:|---:|"])
    for row in tables["ranks"]:
        data = [fmt(row[k],4) for k in ("H_rho","B_rho")]
        data.extend(fmt(row[k],2) for k in ("H_sd_bp","B_sd_bp","actual_sd_bp"))
        lines.append("| "+" | ".join([periods[row["period"]],str(row["paired"]),*data])+" |")
    return "\n".join(lines)
