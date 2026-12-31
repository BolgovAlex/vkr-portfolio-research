"""Агрегаты четырех счетов без чтения следующих годовых исходов"""

import csv
from fractions import Fraction
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import PAIRS, cash, minimum_share


BOOKS = ("H", "B", "M", "E")
HISTORY_MONTHS = 60
ORIGINS = 199


class Stop(ValueError):
    """Причина остановки для открытой сводки"""


def report(panel):
    if set(panel) != set(BOOKS):
        raise Stop("Не подтверждены четыре счета")
    origins = tuple(range(HISTORY_MONTHS, HISTORY_MONTHS + ORIGINS))
    results = {}
    for book in BOOKS:
        rows = panel[book]
        if tuple(r["t"] for r in rows) != origins:
            raise Stop("Не подтверждены 199 срезов в общем порядке")
        high = cash(rows)
        if any(not 0 <= b <= a <= PAIRS for a, b in zip(high["10"], high["20"], strict=True)):
            raise Stop("Противоречие максимальных счетчиков при увеличении внешней доли")
        protected_10 = sum(20 * count <= PAIRS for count in high["10"])
        protected_20 = sum(20 * count <= PAIRS for count in high["20"])
        results[book] = {
            "origins": ORIGINS,
            "protected_10": protected_10,
            "protected_20": protected_20,
            "not_protected_20": ORIGINS - protected_20,
        }
    return {
        "status": "OK",
        "history_months": HISTORY_MONTHS,
        "pairs_per_origin": PAIRS,
        "books": results,
        "following_year_status": "UNKNOWN",
    }


def section(summary):
    if summary["status"] == "STOP":
        return "# Внешние деньги и годовой лимит потери\n\nSTOP - " + summary["reason"] + "\n"

    lines = [
        "# Внешние деньги и годовой лимит потери",
        "",
        "Доля c от всего начального капитала остается вне торгового счета под нулевую ставку "
        "на полный год. Остальные 1 − c воспроизводят сохраненный счет в уменьшенном масштабе, "
        "включая его внутренние деньги и расходы. Годовой множитель всего капитала равен "
        "c + (1 − c)XY, потеря равна (1 − c)(1 − XY)",
        "",
        "При c < 1 потеря больше 25% тогда и только тогда, когда "
        "XY < (3/4 − c)/(1 − c). Для c = 10% критерий на целых числителях имеет вид "
        "18xy < 13 den, для c = 20% - 16xy < 11 den, где den = unit². "
        "Ровно 25% допустимы, поэтому равенство в целочисленном сравнении исключено "
        "из нарушений",
        "",
        "Для максимума нарушений сортируем оба списка по возрастанию. "
        "Очередное y берем с конца. Если оно образует нарушение с наименьшим свободным x, "
        "фиксируем пару. Иначе пропускаем это y. После последнего пропуска все еще "
        "неиспользованные строки x могут дать нарушение только с меньшими столбцами y. "
        "Поэтому все нарушающие ячейки покрыты уже использованными к этому моменту строками "
        "и оставшимися тогда меньшими столбцами. Если таких строк i и столбцов j, "
        "любая допустимая матрица масс дает им суммарно не более (i + j)/49. "
        "Алгоритм дальше создает по паре для каждого из j столбцов, достигает этой "
        "границы и дополняется до перестановки. При отсутствии пропусков достижимы 49 пар",
        "",
        "Лимит гарантирован при любой допустимой связи, когда максимум нарушений не выше "
        "двух из 49. При перестановке VaR95 определяется третьим с конца значением потери "
        "или третьим наименьшим годовым множителем. Та же худшая граница действует для "
        "дробных связей по доказанному пределу массы строгих нарушений. "
        "Если Q - наибольший VaR95 потери исходного счета среди допустимых связей, "
        "внешняя доля умножает этот риск на 1 − c. Минимально достаточная доля равна "
        "нулю при Q ≤ 1/4 и 1 − 1/(4Q) при Q > 1/4. Рост c сужает множество "
        "нарушающих пар и расширяет множество дат с гарантией",
        "",
        "Если вложенный номинал I задан заранее, минимальный внешний резерв равен "
        "I × c*/(1 − c*), где c* измеряется от всего начального капитала",
        "",
        "Для каждого из четырех счетов США на каждой из 199 дат использованы только "
        "предыдущие 60 месяцев и 49 значений в каждом полугодовом списке. "
        "В таблице приведены количества дат. Последний столбец показывает, где "
        "при 20% остается хотя бы одна допустимая связь с VaR95 выше лимита",
        "",
        "| Счет | Дат | Гарантия при 10% | Гарантия при 20% | 20% недостаточно |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for book, row in summary["books"].items():
        lines.append(
            f"| {book} | {row['origins']} | {row['protected_10']} | {row['protected_20']} | "
            f"{row['not_protected_20']} |"
        )

    h = summary["books"]["H"]
    added = h["protected_20"] - h["protected_10"]
    b = summary["books"]["B"]
    example_share = f"{minimum_share(Fraction(5, 16)):.0%}"
    lines += [
        "",
        f"Для основного счета H повышение внешней доли с 10% до 20% дает гарантию "
        f"еще на {added} датах. При 20% гарантия получена на {h['protected_20']} "
        f"из {h['origins']} дат, на {h['not_protected_20']} датах связь по-прежнему "
        "может поднять VaR95 выше 25%. У B число дат с гарантией "
        f"растет с {b['protected_10']} до {b['protected_20']}",
        "",
        "В вымышленном счете три первых полугодовых множителя равны 11/16, "
        "остальные 46 равны единице. Во втором списке 43 единицы и шесть значений 9/8. "
        "Соединение трех слабых первых полугодий с единицами дает три произведения 11/16 "
        "и худший VaR95 потери 31,25%, поскольку 11/16 - наименьшее возможное произведение. "
        "Если соединить те же три с 9/8, строгих нарушений "
        "нет даже без внешней доли. Для гарантии при обоих соединениях и всех остальных "
        f"нужна доля {example_share}",
        "",
        "| Внешняя доля от 100 000 USD | Снаружи на конец года, USD | "
        "Счет на конец года при 11/16, USD | Всего, USD | Потеря |",
        "| ---: | ---: | ---: | ---: | ---: |",
        "| 10% | 10 000 | 61 875 | 71 875 | 28,125% |",
        "| 20% | 20 000 | 55 000 | 75 000 | 25% |",
        "",
        "Если из 55 000 USD внутри счета 8 000 USD приходится на его собственные деньги, "
        "они уже включены в множитель. Сложение только счета и внешних денег дает "
        "75 000 USD. Повторное прибавление 8 000 USD завысило бы итог до 83 000 USD",
        "",
        "Вывод относится к линейному уменьшению масштаба сохраненных счетов при "
        "3 б.п. на сторону и фиксированных полугодовых выборках. Окна перекрываются. "
        "Фактические продажи, совместимость состояний на стыках и риск нового счета "
        "по S08 лежат за пределами модели. Реализованные потери следующих лет "
        "остаются UNKNOWN в этой проверке",
    ]
    return "\n".join(lines) + "\n"


def write(out, summary):
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary), encoding="utf-8")
    if summary["status"] == "OK":
        rows = [{"book": book, **row} for book, row in summary["books"].items()]
        with (out / "cash.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def main(root, out, data):
    if out.resolve().is_relative_to(root.resolve()):
        raise SystemExit("Выход должен быть вне рабочей копии")
    out.mkdir()
    sys.path.insert(0, str(root / "research" / "hq_reviews"))
    try:
        from r155 import feed

        panel = feed.panel(data)
        summary = report(panel)
    except Stop as exc:
        summary = {"status": "STOP", "reason": str(exc)}
    except (ImportError, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        summary = {"status": "STOP", "reason": "Ошибка входа " + type(exc).__name__}
    write(out, summary)
    return 0 if summary["status"] == "OK" else 1


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
