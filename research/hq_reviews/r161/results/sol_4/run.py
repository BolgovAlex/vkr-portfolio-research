"""Сводка Sol 4 по четырем сигнальным панелям R161"""

import argparse
import json
from pathlib import Path
import sys


def section(summary):
    status = summary["status"]
    if status != "OK":
        reason = {
            "UNKNOWN": "Для сравнения нужен полный разрешенный вход",
            "STOP": "Вход или финансовая выполнимость пересчитанного пакета противоречат контракту",
        }[status]
        return f"# Сдвиг цены, касса и совместимость прогнозов\n\n**{status}**. {reason}\n"

    result = summary["result"]
    rates = (("0", "0"), ("1", "0,01"), ("10", "0,10"), ("100", "1,00"))
    frozen = []
    compared = []
    for bp, pct in rates:
        row = result[bp]
        frozen.append(
            f"| {bp} | {pct} | {row['frozen_cash']} | {row['frozen_stock']} | "
            f"{row['frozen_issue']} | {row['frozen_any']} |"
        )
        all_cells = " | ".join(str(row["all_status"][key]) for key in ("YES", "NO", "UNKNOWN"))
        choice_cells = " | ".join(str(row["choice_status"][key]) for key in ("YES", "NO", "UNKNOWN"))
        compared.append(f"| {bp} | {all_cells} | {row['choice']} | {choice_cells} |")
    frozen_table = "\n".join(frozen)
    compared_table = "\n".join(compared)
    base, first, stressed = result["0"], result["1"], result["100"]
    n = sum(base["all_status"].values())
    return f"""# Сдвиг цены, касса и совместимость прогнозов

Уже при сдвиге 1 б.п. (0,01% цены) исходный пакет C нарушил хотя бы одно финансовое ограничение на {first['frozen_any']} из {n} дат. Пересчет пакета дает финансово допустимый C на каждой дате. Численные границы подтверждают совместимость с обоими прогнозами на {stressed['choice_status']['YES']} из {stressed['choice']} дат с выбором при сдвиге 100 б.п. (1% цены) и на {base['choice_status']['YES']} из {base['choice']} при нулевом сдвиге

## Исходный пакет при новой цене

Все суммы нормированы на стоимость счета до сделки. Пусть P - номинал покупок по отметкам, S - номинал продаж вместе с обязательными выходами, F - свободная касса, t - комиссия 10 б.п. (0,10%), u - неблагоприятный сдвиг в долях цены. Дебет покупок равен P(1 + u)(1 + t). Чистая выручка S(1 - u)(1 - t) входит в оценку счета как сумма к расчету. Для оплаты покупок доступны только F

Если количества и отметки прежние, капитал после затрат равен A₀ - uK, где A₀ = 1 - t(P + S), K = (1 + t)P + (1 - t)S. Совместный предел сдвига - наименьшее отношение начального запаса к его расходу на единицу сдвига

- Касса (F - (1 + t)P) / ((1 + t)P)
- Доля акций (0,8A₀ - W) / (0,8K), где W - сумма позиций по отметкам
- Доля выпуска (0,1A₀ - L) / (0,1K), где L - крупнейшая позиция по отметке

При нулевом знаменателе сдвиг не расходует соответствующий запас. Касание допустимо. В счетчиках нарушение - нехватка свыше 10⁻¹⁰ доли входящей стоимости. Предел в процентах цены получается умножением u на 100, а в б.п. - на 10 000

| Сдвиг, б.п. | Сдвиг, % цены | Касса | Доля акций | Доля выпуска | Любое ограничение |
| ---: | ---: | ---: | ---: | ---: | ---: |
{frozen_table}

Знаменатель каждого счетчика - {n} месячных проб, включая денежные. Причины могут совпадать на одной дате. В правой колонке каждая дата считается один раз

Если при нулевом сдвиге бюджет P исчерпывает свободную кассу, даже небольшой сдвиг требует уменьшить покупки. Если исходный пакет находится на общем лимите акций, снижение капитала после затрат повышает долю тех же позиций по отметкам

## Пересчет пакета

На каждой ставке общий расчет заново определяет продажи, остатки, границы покупок, доступный номинал и капитал после оплаты. В пределах этой суммы он строит компромисс C и оценивает минимальное максимальное отставание от собственных оптимумов двух прогнозов. YES означает подтвержденную совместимость с порогом, NO - доказанное превышение, UNKNOWN - границы пересекают порог

| Сдвиг, б.п. | YES, все | NO, все | UNKNOWN, все | Дат с выбором | YES, с выбором | NO, с выбором | UNKNOWN, с выбором |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{compared_table}

## Вымышленный пример

На счете 10 000 USD, из них 2 003 USD в свободной кассе. По исходным отметкам покупки составляют 2 000 USD, продажи - 3 000 USD. При нулевом сдвиге покупки требуют 2 002 USD, поэтому запас кассы всего 1 USD, что соответствует 4,995 б.п. (0,04995% цены). При сдвиге 1% дебет составит 2 022,02 USD, а чистая выручка к расчету - 2 967,03 USD. Сдвиг увеличит расходы относительно исполнения по отметкам на 49,99 USD с учетом комиссии обеих сторон

## Границы

Это 270 отдельных месячных проб с декабря 1996 по июнь 2019 на прежних состояниях M в данных разработки США с нулевым зачетом выручки. Результат относится к дробным номиналам и прогнозным ограничениям в момент сигнала. Фактические цены исполнения, результат на следующем закрытии и годовой риск остаются UNKNOWN
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.root.resolve() / "research/hq_reviews"))
    from r154.feed import SLIPS
    from r161 import feed
    from r161.results.sol_4.api import friction

    args.out.mkdir(parents=True, exist_ok=False)
    summary = {"status": "UNKNOWN", "result": {}}
    try:
        panels = {0: feed.panel(args.data)}
        panels.update({bp: feed.panel(args.data, slip_bp=bp) for bp in SLIPS if bp})
        summary = {"status": "OK", "result": friction(panels)}
    except (FileNotFoundError, PermissionError):
        pass
    except ValueError:
        summary["status"] = "STOP"
    except RuntimeError as err:
        if not isinstance(err.__cause__, StopIteration):
            raise
        summary["status"] = "STOP"

    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (args.out / "section.md").write_text(section(summary), encoding="utf-8")
    return {"OK": 0, "UNKNOWN": 1, "STOP": 2}[summary["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
