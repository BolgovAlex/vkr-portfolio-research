"""Сводка денежных проверок SPLIT без использования исходов"""

import json
from pathlib import Path
import sys


def report(rows):
    from api import Stop, evaluate

    if len(rows) != 270 or sum(row["ready"] for row in rows) != 205:
        raise Stop("Не подтверждены 270 сигналов и 205 допусков")
    counts, stops = evaluate(rows)
    summary = {"result": counts, "receipt_stops": stops}
    if any(t["full_cash"] for cases in counts.values() for t in cases.values()):
        summary.update(status="STOP", reason="Нехватка при полном зачислении")
    return summary


def section(summary):
    if summary.get("status") == "STOP":
        return "# Касса двух этапов SPLIT\n\nSTOP - " + summary["reason"] + "\n"

    lines = [
        "# Касса двух этапов SPLIT",
        "",
        "На 270 сигналах четырех сохраненных счетов США продажа сначала создает "
        "требование L после комиссии 10 б.п. Это требование еще не дает денег "
        "для покупок. Первая покупка с комиссией F уменьшает доступную кассу "
        "с C до C − F. Если пришла доля g выручки, касса равна C − F + gL, "
        "а непогашенное требование - (1 − g)L",
        "",
        "Вторая покупка заблокирована до полного поступления L. После "
        "подтверждения выплаты проверяются цена z ≤ s и касса для списания "
        "(1 + z/10000)D, где z и предел s здесь в б.п. При отказе деньги "
        "и акции первой части сохраняются, а второй расход отсутствует. "
        "Поступившая выручка при этом уже в кассе, непоступившая остается требованием",
        "",
        "Если S - продажи и P - покупки по отметке, то после первой части "
        "стоимость акций равна 1 − C − S + F/(1 + f). Вместе с кассой и требованием "
        "она дает 1 − fS − fF/(1 + f). Перенос требования в кассу оставляет "
        "эту стоимость прежней. После второй покупки денежный остаток равен "
        "C − F + L − (1 + z/10000)D. Совместно с акциями он дает B = "
        "1 − f(P + S) − zD/10000 = A + (s − z)D/10000. "
        "Поэтому разница остатков при z = 0 и z = s равна sD/10000",
        "",
        "Обе цены проверены на одном пакете без пересмотра количества. "
        "В таблице показан основной предел 10 б.п. Нехватка при 0% и 50% "
        "означает, что вторую часть нельзя было бы оплатить по предельной цене. "
        "Колонки «только правило» показывают отдельные остановки при "
        "неполном зачислении и достаточной кассе. Ни одна из этих проб "
        "не получает результат полного портфеля",
        "",
        "| Книга | Есть вторая покупка | Есть обе покупки | Нехватка 0% | "
        "Только правило 0% | Нехватка 50% | Только правило 50% | Нехватка 100% |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, levels in summary["result"].items():
        c = levels["10"]
        s = summary["receipt_stops"][book]["10"]
        lines.append(
            f"| {book} | {c['pending']} | {c['both']} | {c['no_cash']} | "
            f"{s['no_rule_only']} | {c['half_cash']} | {s['half_rule_only']} | {c['full_cash']} |"
        )

    h, m = (summary["result"][book]["10"] for book in ("H", "M"))
    h_stop, m_stop = (summary["receipt_stops"][book]["10"] for book in ("H", "M"))
    lines += [
        "",
        f"При 10 б.п. две покупки нужны на {h['both']} из 270 дат у H "
        f"и на {m['both']} у M. При половине выручки допуск останавливает "
        f"вторую покупку даже при достаточной кассе на {h_stop['half_rule_only']} датах "
        f"у H и на {m_stop['half_rule_only']} у M. При полном зачете "
        "расчетных нехваток на готовых планах не было",
        "",
        "В вымышленном счете на 100 000 USD начальная касса составляет 20 020 USD. "
        "Продажа на 32 000 USD создает требование 31 968 USD. "
        "Покупка первой части на 20 000 USD стоит 20 020 USD и исчерпывает кассу. "
        "Без поступления второй расход 10 020,01 USD недоступен. "
        "После половины выплаты в кассе 15 984 USD, столько же остается к расчету. "
        "Кассы уже хватает, но вторая часть остановлена до полного поступления",
        "",
        "Когда суммарное подтверждение меняется с 15 984 на 31 968 USD, "
        "прибавляются только оставшиеся 15 984 USD. По предельной цене 10 б.п. "
        "после второй покупки остаются 21 947,99 USD в кассе и 77 980 USD в акциях. "
        "По отметке при тех же объемах касса составила бы 21 958 USD. "
        "Разница 10,01 USD - неиспользованный запас цены второй покупки",
        "",
        "Результат относится к локальным пробам с условным зачислением и "
        "фиксированными номиналами. Фактический срок зачисления, возможность "
        "исполнения по лимиту и последующий рост остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, summary):
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(root, out, data):
    if out.resolve().is_relative_to(root.resolve()):
        raise SystemExit("Выход должен быть вне рабочей копии")
    out.mkdir()
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(root / "research" / "hq_reviews")]
    try:
        from r164 import feed
        from api import Stop

        rows = feed.panel(data)
        try:
            summary = report(rows)
        except Stop as exc:
            summary = {"result": {}, "status": "STOP", "reason": str(exc)}
    except (ImportError, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        summary = {"result": {}, "status": "STOP", "reason": "Ошибка входа " + type(exc).__name__}
    write(out, summary)
    return 1 if summary.get("status") == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
