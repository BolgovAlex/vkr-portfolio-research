"""Сводка R156 на сохраненных долях до открытия годовых исходов"""

import json
from pathlib import Path
import sys


def _presence(equality):
    return {
        bp: {key: "TOUCH" if count else "NONE" for key, count in row.items()}
        for bp, row in equality.items()
    }


def analyze(panel, feed, api):
    books = {}
    equalities = {}
    status = {}
    expected = tuple(range(60, 259))
    for book in feed.BOOKS:
        try:
            rows = panel[book]
            if tuple(row["t"] for row in rows) != expected or len(rows) != feed.ORIGINS:
                raise ValueError("Календарь")
            fees, equality = api._summarize(rows, feed)
            if any(row["residual"] for row in fees.values()):
                raise ValueError("Уменьшение не восстановило допуск")
        except (ValueError, KeyError):
            books[book] = {str(bp): dict.fromkeys(api.COUNTS) for bp in api.FEES_BP}
            equalities[book] = None
            status[book] = "STOP"
        else:
            books[book] = fees
            equalities[book] = _presence(equality)
            status[book] = "OK"

    return dict(
        status="OK" if all(value == "OK" for value in status.values()) else "STOP",
        windows_per_book=feed.ORIGINS,
        books=books,
        book_status=status,
        equalities=equalities,
        actual_fee="UNKNOWN",
        actual_execution="UNKNOWN",
        future_outcome="UNKNOWN",
    )


def section(summary):
    names = tuple(summary["books"])
    rates = tuple(summary["books"][names[0]])
    h = summary["books"]["H"]["100"]
    h_small = summary["books"]["H"]["10"]
    n = summary["windows_per_book"]
    if summary["book_status"]["H"] == "OK":
        headline = (
            f"На счете H разовая плата 10 б.п. потребовала сокращения в "
            f"{h_small['cut']} из {n} окон, плата 100 б.п. в {h['cut']} из {n}. "
            f"При 100 б.п. нехватка кассы возникла в "
            f"{h['cash']} окнах, превышение лимита годовой потери в {h['risk']}, "
            f"оба нарушения одновременно в {h['both']}. После сокращения осталось "
            f"{h['residual']} окон с нарушением"
        )
    else:
        headline = "Расчет по счету H имеет статус STOP"

    lines = [
        "# Дополнительная плата за передачу капитала",
        "",
        headline,
        "",
        "Доля z передается в начале условного года. Однократная плата a "
        "начисляется на эту сумму и списывается из внешней кассы. После "
        "перевода остается 1 − (1 + a)z. При годовом множителе управляемого "
        "счета XY итоговый капитал равен 1 + z(XY − 1 − a). Поэтому "
        "верхняя оценка VaR95 для всего капитала после платы равна z(q_max + a)",
        "",
        "| Счет | Плата, б.п. перевода | Нехватка кассы | VaR95 выше 25% | "
        "Оба нарушения | Сокращения | Нарушения после сокращения |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    columns = ("cash", "risk", "both", "cut", "residual")
    for book in names:
        for bp in rates:
            row = summary["books"][book][bp]
            values = " | ".join("STOP" if row[key] is None else str(row[key]) for key in columns)
            lines.append(f"| {book} | {bp} | {values} |")

    lines += [
        "",
        f"В каждой строке {n} перекрывающихся окон одного сохраненного "
        "счета США при прежних торговых издержках 3 б.п. на сторону. "
        "Дополнительные 10 и 100 б.п. составляют 0,1% и 1% от перевода. "
        "Сокращения равны объединению двух причин. Равенство нулю по "
        "кассе и равенство 25% по VaR95 допустимы",
        "",
        "Кассовый потолок 1/(1 + a) следует из условия без займа. "
        "Рисковый потолок cap(q_max + a) равен единице при q_max + a ≤ 25%, "
        "в ином случае равен 0,25/(q_max + a). Наибольшая доля в пределах "
        "исходного перевода и двух новых потолков равна их минимуму. "
        "Так восстанавливаются оба допуска для уже полученного решения",
        "",
        "При положительной доле максимальная ставка без сокращения равна "
        "min(1/z − 1, 0,25/z − q_max). На самой границе перевод проходит, "
        "любая строго большая ставка требует уменьшения. При z = 0 "
        "плата равна нулю для любой конечной ставки, деление на z не применяется",
        "",
        "| Счет | Касание кассы при 0/10/100 б.п. | Касание VaR95 при 0/10/100 б.п. | "
        "Оба касания при 0/10/100 б.п. |",
        "| --- | --- | --- | --- |",
    ]
    for book in names:
        equality = summary["equalities"][book]
        if equality is None:
            lines.append(f"| {book} | STOP | STOP | STOP |")
            continue
        cells = " | ".join(
            "/".join(equality[bp][key] for bp in rates) for key in ("cash", "risk", "both")
        )
        lines.append(f"| {book} | {cells} |")

    lines += [
        "",
        "TOUCH означает наличие точного касания у исходной доли, NONE означает "
        "его отсутствие. По отдельному ограничению касание может сочетаться "
        "с нарушением другого",
        "",
        "Вымышленный пример. При капитале 100 000 USD и переводе половины "
        "счета плата 10 б.п. составляет 50 USD. Если показать тот же перевод "
        "как 500 бумаг по 100 USD или 1 000 по 50 USD, ставка 0,10 USD за "
        "бумагу дает 50 или 100 USD. Ставка от переданных денег в обоих "
        "случаях дает 50 USD. При q_max = 50% исходная доля 1/2 касается "
        "лимита 25% без платы. Плата 10 б.п. повышает риск до 25,05%, "
        "а сокращение доли до 250/501 вновь дает ровно 25% и положительный остаток кассы",
        "",
        "Условия относятся к разовому переводу в модель управляемого счета. "
        "Реальные тарифы, банковские проводки, стакан, исполнение и последующий "
        "годовой результат имеют статус UNKNOWN",
        "",
    ]
    return "\n".join(lines)


def write(out, summary):
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(argv):
    repo, out, data = (Path(arg).resolve() for arg in argv)
    if out.exists() or out.is_relative_to(repo):
        raise ValueError("Нужен новый выход вне репозитория")
    sys.path.insert(0, str(repo / "research" / "hq_reviews"))
    from r156 import feed
    from r156.results.sol_4 import api

    try:
        panel = feed.panel(data)
    except (ValueError, OSError):
        panel = {}
    write(out, analyze(panel, feed, api))


if __name__ == "__main__":
    main(sys.argv[1:])
