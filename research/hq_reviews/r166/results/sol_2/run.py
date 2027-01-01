"""Открытый счет доступных действий R166"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import actions, feed

BOOKS = ("H", "M", "B")


def section(payload):
    heading = "# R166. Действия по известным бумагам при заморозке остальных"
    if payload["status"] == "STOP":
        return heading + (
            "\n\nSTOP - проверка входа или допусков не пройдена\n\n"
            "Число доступных действий UNKNOWN\n"
        )
    result = payload["result"]
    main = str(feed.PRIMARY)
    lines = [
        heading,
        "",
        f"В знаменателе все {payload['rows']} остановок при составлении целых заявок R165. "
        "Сделки возможны только по известным сигнальным ценам. Для замороженных бумаг "
        "задается верхняя граница исходного номинала. Любая стоимость от нуля до нее "
        "совместима с моделью, а разница с верхней границей остается в деньгах",
        "",
        "Для каждого состояния один пакет рассчитан под независимую переоценку ±1%. "
        "TARGET применяет целевой вес ко всем бумагам. LIMIT применяет к замороженным "
        "бумагам лимит 10% на выпуск. Цели известных бумаг и общий потолок 80% "
        "сохраняются в обоих режимах",
        "",
        "## Независимая переоценка ±1%",
        "",
        "| Книга | Режим | Состояния | Допуски | Действия | Даты | "
        "С покупками | Только продажи | Вторая покупка | Пустые | Отказы |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book in BOOKS:
        for mode in feed.MODES:
            v = result[book][mode][main]
            fields = (
                book, mode, v["n"], v["passed"], v["actions"], v["dates"],
                v["buys"], v["sales_only"], v["pending"], v["empty"], v["n"]-v["passed"],
            )
            lines.append("| " + " | ".join(map(str, fields)) + " |")
    gains = {b: result[b]["LIMIT"][main]["actions"] - result[b]["TARGET"][main]["actions"]
             for b in BOOKS}
    text = ", ".join(f"{n} у {b}" for b, n in gains.items())
    lines.extend(["", f"Дополнительные действия LIMIT при ±1% - {text}"])
    if all(gains[b] > 0 for b in "HM"):
        lines.append(
            "У обеих основных книг есть действия, доступные по LIMIT при отказе TARGET. "
            "Они относятся к частичному управлению с отступлением от цели"
        )
    elif all(result[b]["TARGET"][main]["n"] > 0 for b in "HM"):
        lines.append("Совместная гипотеза о прибавке действий в обеих основных книгах не подтвердилась")
    else:
        lines.append("Совместный вывод UNKNOWN из-за пустой группы")
    lines.extend([
        "",
        "Действием считается покупка или продажа известной бумаги из текущего состава. "
        "Один подтвержденный выход за пределами списка входит в выручку. При одном таком "
        "выходе допуск отражается в графе пустых действий",
        "",
        "## Чувствительность неизменного пакета",
        "",
        "| Переоценка, б.п. | H TARGET | H LIMIT | M TARGET | M LIMIT | B TARGET | B LIMIT |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for bp in feed.BPS:
        cells = [result[b][mode][str(bp)]["actions"] for b in BOOKS for mode in feed.MODES]
        lines.append("| " + " | ".join(map(str, (bp, *cells))) + " |")
    lines.extend([
        "",
        "В таблице число состояний со сделкой. Переоценка замороженных бумаг влияет "
        "на проверку допустимости уже заданных количеств. Отдельная надбавка "
        "к цене второй покупки ограничена 10 б.п. Вторая покупка ждет полного "
        "зачисления чистой выручки",
        "",
        "В учебном примере верхняя граница одной замороженной позиции 90 USD входит "
        "в базу 2 262 USD. Первая покупка требует 202,202 USD. До зачисления "
        "1 903,095 USD касса находится в пределах от 37,798 до 127,798 USD. "
        "После полного условного зачисления и второй покупки по лимиту остается "
        "от 1 564,140624 до 1 654,140624 USD. [Учебная программа](../app.py)",
        "",
        "Оценивается допуск конкретного пакета на условных отметках. При отказе "
        "вывод относится к проверенному пакету. Фактическое исполнение, зачисление "
        "и последующая доходность остаются UNKNOWN",
    ])
    return "\n".join(lines) + "\n"


def calculate(data):
    try:
        rows = feed.panel(Path(data))
        feed.require(len(rows) == sum(feed.SCOPE.values()), "Срез остановок R165")
        result = actions(rows)
    except (ArithmeticError, KeyError, OSError, StopIteration, TypeError, ValueError):
        return {"result": None, "status": "STOP", "reason": "Проверка входа или допусков"}
    return {"result": result, "status": "OK", "rows": len(rows)}


def main(root, out, data):
    if Path(root).resolve() != Path(__file__).resolve().parents[5]:
        raise SystemExit("STOP - корень копии не совпадает с путем программы")
    output = Path(out)
    output.mkdir(parents=True, exist_ok=False)
    payload = calculate(data)
    (output / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    (output / "section.md").write_text(section(payload), encoding="utf-8")
    return 2 if payload["status"] == "STOP" else 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
