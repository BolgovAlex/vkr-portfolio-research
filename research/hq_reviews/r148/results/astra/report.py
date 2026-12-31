"""Фрагмент рукописи по открытым счетчикам"""


def section(result):
    active = [r for r in result["counts"] if r["sample"] == "ACTIVE" and r["pct"] == 0]
    n = sum(r["ok"] for r in active)
    joint = sum(r["risk_cash"] for r in active)
    lines = []
    for r in active:
        fields = ["book", "ok", "stop", "free_zero", "risk_cash", "plateau", "dry_hold"]
        lines.append("| " + " | ".join(str(r[k]) for k in fields) + " |")
    table = "\n".join(lines)
    return f"""### Как определить размер вложений до зачисления выручки

На сигналах с выбором акций касса и годовая защита были одновременно исчерпаны в {joint} из {n} допустимых планов

| Счет | Допущено | Отказ | Нулевая касса | Касса и защита | Плато | Удержание без покупок при нулевой кассе |
|---|---:|---:|---:|---:|---:|---:|
{table}

Проверены разовые решения. Реальное зачисление выручки и годовой VaR самостоятельной политики остаются неизвестными"""
