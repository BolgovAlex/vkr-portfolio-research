"""Текст ВКР формируется только из разрешенных сводок"""


def number(v, digits=4):
    return "скрыто" if v is None else f"{v:.{digits}f}".replace(".",",")


def section(data):
    if data["status"] != "COMPLETE":
        return "## Граница прогнозной потери\n\nSTOP. Причина в summary.json, результат UNKNOWN"
    metrics = {(r["rule"],r["metric"]):r for r in data["forecasts"] if r["period"] == "STRICT"}
    lines = ["## Граница прогнозной потери", "",
             "| Правило | Граница, б.п. | Потеря, б.п. | Запас, б.п. |",
             "|---|---:|---:|---:|"]
    for name in ("floor","half","full","history","robust"):
        values = [number(metrics[name,k]["mean_bp"]) for k in ("bound","regret","slack")]
        lines.append("| "+" | ".join([name, *values])+" |")
    return "\n".join(lines)
