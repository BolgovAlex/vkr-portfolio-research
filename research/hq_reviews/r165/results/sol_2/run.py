"""Открытые счетчики состава STEP на трех размерах счета R165"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FIELDS, evaluate, feed


def _total(result, status, size):
    return {key: sum(result[b][status][size][key] for b in feed.BOOKS) for key in FIELDS}


def section(payload):
    heading = "# R165. Две покупки целыми акциями"
    if payload["status"] == "STOP":
        return heading + (
            "\n\nSTOP - входящие состояния или сверка целых заявок не прошли проверку\n\n"
            "Показатели состава и оплаты UNKNOWN\n"
        )
    result = payload["result"]
    seconds = payload["second_only"]
    main = _total(result, "FULL", "V")
    partial = _total(result, "PARTIAL", "V")
    lines = [
        heading,
        "",
        f"Из {payload['rows']} сочетаний книги и сигнала {main['n']} имеют полное покрытие "
        f"цен и положительную целевую долю, {partial['n']} имеют статус PARTIAL. "
        "Для основного сравнения используем FULL на исходном капитале V каждой книги. "
        "В PARTIAL покупка с неизвестной ценой исключена из заявки без "
        "перераспределения ее целевой доли",
        "",
        f"При исходном V второй этап нужен в {main['pending']} из {main['n']} полных "
        f"состояний, обе покупки ненулевые в {main['both']}. В "
        f"{main['full_debit_short']} полных состояниях входящей кассы "
        "недостаточно для всего пакета даже по исходной цене с комиссией",
        "",
        "| Книга, FULL при V | Состояния | Обе покупки | Только первая | "
        "Только вторая | Без покупок |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for b in ("H", "M", "B"):
        group = result[b]["FULL"]["V"]
        fields = (b, group["n"], group["both"], group["first_only"],
                  seconds[b]["FULL"]["V"], group["none"])
        lines.append("| " + " | ".join(map(str, fields)) + " |")
    lines.extend([
        "",
        "## Сравнение размеров на одних и тех же сигналах",
        "",
        "| Покрытие | Счет, USD | Состояния | Второй этап | Обе покупки | "
        "Только первая | Только вторая | Без покупок |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for status in feed.USABLE:
        for size in feed.SIZES:
            p = _total(result, status, size)
            only_late = sum(seconds[b][status][size] for b in feed.BOOKS)
            label = size if size == "V" else f"{int(size):,}".replace(",", " ")
            fields = (status, label, p["n"], p["pending"], p["both"], p["first_only"],
                      only_late, p["none"])
            lines.append("| " + " | ".join(map(str, fields)) + " |")
    changes = payload["size_sensitive"]
    for status in feed.USABLE:
        pending, pattern = (
            sum(changes[b][status][name] for b in feed.BOOKS)
            for name in ("pending", "stage_pattern")
        )
        n = _total(result, status, "V")["n"]
        lines.extend([
            "",
            f"У {status} потребность во втором этапе зависит от размера счета в "
            f"{pending} из {n} состояний. Сочетание ненулевых этапов меняется "
            f"в {pattern} из {n}. Сравнение сделано внутри одного сигнала книги",
        ])
    lines.extend([
        "",
        "## Как сверены заявки и деньги",
        "",
        "Из входящих целых позиций вычтены заявки продажи и прибавлены обе покупки. "
        "По количествам и исходным ценам отдельно восстановлены номиналы P₁ и P₂. "
        "Списания равны (1 + f)P₁ и (1 + f)(1 + s)P₂ на верхней цене. Из продажи "
        "к расчету идет чистая выручка после комиссии, включая подтвержденный "
        "выход за пределами списка. До ее полного зачисления второй этап остановлен",
        "",
        "При достаточной исходной кассе коэффициент первой покупки равен единице "
        "и весь пакет идет в первый этап. При нехватке коэффициент строго меньше "
        "единицы, поэтому после округления остается хотя бы одна акция для второго "
        "этапа. Если по каждой бумаге округление первой части дает ноль, вся покупка "
        "переходит на второй этап. Случаи с пустой первой заявкой выделены в столбце "
        "«Только вторая»",
        "",
        "В вымышленном счете покупка 1 требует 218,218 USD. До зачисления доступно "
        "21,782 USD, а 1 903,095 USD числятся к получению. При полном условном "
        "зачислении и второй покупке по лимиту остается 1 578,184654 USD. "
        "[Учебная программа](../app.py)",
        "",
        "Вывод относится к условным отметкам сигнала и заданной лестнице целых "
        "позиций. Срок и факт зачисления, возможность исполнения по лимиту "
        "и последующая доходность остаются UNKNOWN",
    ])
    return "\n".join(lines) + "\n"


def calculate(data):
    try:
        rows = feed.panel(Path(data))
        feed.require(len(rows) == 318, "Покрытие R165")
        result, details = evaluate(rows)
    except (ArithmeticError, KeyError, OSError, StopIteration, TypeError, ValueError):
        return {"result": None, "status": "STOP", "reason": "Проверка входа или целых заявок"}
    return {"result": result, "status": "OK", "rows": len(rows), **details}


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
