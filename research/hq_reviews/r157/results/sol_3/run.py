"""Сводка переводов по четырем сохраненным счетам до годового исхода"""

import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import CENTS, cash


BOOKS = ("H", "B", "M", "E")
ORIGINS = tuple(range(60, 259))


class Stop(ValueError):
    """Причина остановки для открытой сводки"""


def report(panel):
    if set(panel) != set(BOOKS):
        raise Stop("Не подтверждены четыре счета")
    books = {}
    for book in BOOKS:
        rows = panel[book]
        if tuple(row["t"] for row in rows) != ORIGINS:
            raise Stop("Не подтверждены 199 срезов в общем порядке")
        if any(
            not 0 <= row["z_d"] <= row["z_s"] <= row["z_r"] <= 1
            or row["z_d"] > row["cap_d"]
            for row in rows
        ):
            raise Stop("Нарушен порядок долей или потолок просадки")
        counts = cash(rows)
        if counts["over_d"] or not counts["peak"] <= counts["changed"] == counts["over_r"]:
            raise Stop("Противоречие денежных счетчиков при одном критерии роста")
        books[book] = counts
    return {"books": books}


def section(summary):
    if summary.get("status") == "STOP":
        return "# Влияние просадки на сумму перевода\n\nSTOP - " + summary["reason"] + "\n"

    lines = [
        "# Влияние просадки на сумму перевода",
        "",
        "На учебном капитале 100 000 USD перевод по доле z составляет "
        "m = ⌊N z⌋ центов, где N = 10 000 000. Снаружи остается N − m центов. "
        "Деньги внутри управляемого счета уже входят в его множитель и повторно "
        "не зачисляются. При нулевом и полном переводе сумма двух частей остается равной N",
        "",
        "Использованы 199 дат для каждого из четырех счетов, на каждой доступны "
        "предыдущие 60 месяцев. Цель роста едина. Доля r учитывает конечную потерю, "
        "s - падение от стартовой стоимости, d - просадку от достигнутого пика. "
        "Потолок cap_d ограничивает вероятность просадки свыше 25% уровнем 5% "
        "при любой допустимой связи полугодий",
        "",
        "Поскольку сумма m целая, m/N > cap_d точно тогда, когда m > ⌊N cap_d⌋. "
        "Равенство допустимо. Для дополнительного цента проверяем m_d < N "
        "и m_d + 1 > ⌊N cap_d⌋. Первое условие оставляет только случаи, где кассы "
        "на цент хватает. Если непрерывная доля d меньше r, ее ограничивает cap_d. "
        "Тогда разница между округленными переводами r и d возникает ровно там, "
        "где перевод r еще выше нового потолка",
        "",
        "| Счет | Перевод r отличается от d | Перевод s отличается от d | "
        "r выше cap_d | d выше cap_d | Лишний цент в d выше cap_d |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, row in summary["books"].items():
        lines.append(
            f"| {book} | {row['changed']} | {row['peak']} | {row['over_r']} | "
            f"{row['over_d']} | {row['cent']} |"
        )
    h = summary["books"]["H"]
    lines += [
        "",
        f"Для H ограничение просадки меняет округленный перевод на {h['changed']} "
        f"из {len(ORIGINS)} дат. На {h['peak']} датах сумма d ниже суммы s, "
        "поэтому снижение сохраняется при переходе от стартовой стоимости к пику. "
        f"У перевода d нет превышений. При достаточной кассе еще один цент "
        f"превысил бы потолок на {h['cent']} датах",
        "",
        "В вымышленном примере управляемая часть меняется с 1 до 3/2, падает до 17/16 "
        "и восстанавливает пик в четвертом месяце. Для пары пика и дна условие "
        "просадки строже 25% равносильно z × (1 + 3 × 3/2 − 4 × 17/16) > 1. "
        "Остальные пары этого пути дают менее жесткую границу. Отсюда максимальный перевод "
        "80 000 USD и внешний остаток 20 000 USD",
        "",
        "Весь капитал на пике составляет 140 000 USD, на дне - 105 000 USD. "
        "Потеря 35 000 USD составляет ровно 25% от пика. Восстановление занимает "
        "два месяца от дна. Перевод 80 000,01 USD дает просадку строго выше лимита. "
        "При полном переводе путь с падением и плавный путь заканчиваются на 150 000 USD, "
        "при этом их просадки составляют 29,166667% и 0% от пика",
        "",
        "Результат относится к отдельным пробам на сохраненных счетах с комиссией "
        "3 б.п. на сторону, нулевой внешней доходностью и линейным масштабированием. "
        "Сценарные пути используют месячные закрытия. Фактические просадки следующих "
        "лет остаются UNKNOWN в этой проверке",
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
    sys.path.insert(0, str(root / "research" / "hq_reviews"))
    try:
        from r157 import feed

        if feed.CENTS != CENTS:
            raise Stop("Изменен размер учебного счета")
        panel = feed.panel(data)
        summary = report(panel)
    except Stop as exc:
        summary = {"books": {}, "status": "STOP", "reason": str(exc)}
    except (ImportError, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        summary = {"books": {}, "status": "STOP", "reason": "Ошибка входа " + type(exc).__name__}
    write(out, summary)
    return 1 if summary.get("status") == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
