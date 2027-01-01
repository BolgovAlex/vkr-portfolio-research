"""Сводка последующих исходов с выпуском одного среднего для H"""

from math import fsum
import json
from pathlib import Path
import sys


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import YEAR, _metrics, _windows, feed


COUNTERS = ("over_i", "over_r", "prevented", "better", "worse", "equal", "support")
SUPPORT_MIN = 5


def _phases(windows):
    groups = [[] for _ in range(YEAR)]
    for row in windows:
        groups[row.t % YEAR].append(row.effect)
    totals = [fsum(group) for group in groups]
    return dict(positive=sum(x > 0 for x in totals), negative=sum(x < 0 for x in totals),
                zero=sum(x == 0 for x in totals))


def summarize(panel, outcomes):
    calendar = tuple(range(60, 60 + feed.ORIGINS))
    if set(panel) != set(feed.BOOKS) or set(outcomes) != set(feed.BOOKS):
        raise ValueError("Состав книг")
    books = {}
    phases = {}
    delta_h = None
    for book in feed.BOOKS:
        rows, actual = panel[book], outcomes[book]
        if tuple(row["t"] for row in rows) != calendar or len(actual) != feed.ORIGINS:
            raise ValueError("Календарь годовых исходов")
        windows = _windows(rows, actual)
        stats = _metrics(windows)
        if stats["over_i"] != stats["over_r"] + stats["prevented"]:
            raise ValueError("Порог потери при меньшей доле")
        books[book] = {key: stats[key] for key in COUNTERS}
        phases[book] = _phases(windows)
        if book == "H" and stats["support"] >= SUPPORT_MIN:
            delta_h = round(10_000 * stats["delta"], 6)
    return dict(status="OK", books=books, delta_h_bp=delta_h, phases=phases)


def section(result):
    title = "# Что изменила защита после выбора годовой доли"
    if result["status"] != "OK":
        return f"{title}\n\n**{result['status']}** - {result['reason']}\n"

    lines = [
        title,
        "",
        "На каждом из четырех прежних счетов США оценены 199 выборов годовой доли. "
        "Вариант i ограничивает долю по VaR95 при независимости полугодий, вариант r использует "
        "верхнюю границу VaR95 по допустимым связям. Цель выбора одинакова. Доли фиксируются "
        "по предыдущим 60 месяцам. Для оценки берется потеря l прежнего счета за следующие "
        "12 месяцев. При доле z итоговый множитель полного капитала равен 1 − z l",
        "",
        "| Счет | Потеря >25% у i | Потеря >25% у r | Предотвращено | Капитал r выше | Ниже | Равен | Опора |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, row in result["books"].items():
        lines.append(f"| {book} | " + " | ".join(str(row[key]) for key in COUNTERS) + " |")
    lines.extend([
        "",
        "Все счетчики исходов приведены из 199 на счет. Превышение строгое, точная потеря 25% "
        "допустима. Предотвращено означает превышение только у i. Опора - наибольшее число "
        "годовых окон без общих месяцев с модулем вклада в разность логарифмов больше 10⁻¹⁰",
        "",
        "| Счет | Фаз с положительным средним r минус i | С отрицательным | С нулевым |",
        "| --- | ---: | ---: | ---: |",
    ])
    for book, row in result["phases"].items():
        lines.append(f"| {book} | {row['positive']} | {row['negative']} | {row['zero']} |")
    lines.extend([
        "",
        "Фаза определяется остатком t при делении на 12. Внутри нее годовые исходы "
        "разнесены по месяцам, между фазами окна перекрываются. Направления средних логарифмов "
        "посчитаны численно и служат описательной проверкой",
        "",
    ])
    lines.extend(_findings(result))
    lines.extend([
        "",
        "Расчет относится к линейному масштабированию прежних счетов разработки "
        "при комиссии 3 б.п. внутри счета, с отдельным денежным остатком без процентов. "
        "Он оценивает разовые годовые решения. Применимость к новым данным и гарантия на рынке остаются UNKNOWN",
    ])
    return "\n".join(lines) + "\n"


def _findings(result):
    h = result["books"]["H"]
    delta = result["delta_h_bp"]
    if delta is None:
        average = (
            f"Для выпуска среднего эффекта H нужны {SUPPORT_MIN} непересекающихся годовых окон. "
            f"Опора равна {h['support']}, средний эффект остается UNKNOWN"
        )
    else:
        rendered = format(delta, "+.3f").replace(".", ",")
        average = f"Средняя разность логарифмов r минус i для H за год равна {rendered} б.п. на всех 199 окнах"
    text = [
        average,
        "",
        f"На H итоговый капитал r выше в {h['better']} окнах, ниже в {h['worse']} "
        f"и совпадает в {h['equal']}. Предотвращенных превышений 25% было {h['prevented']}",
    ]
    if h["over_i"] == 0 and h["better"] == 0 and h["worse"] > 0:
        text.extend([
            "",
            "В наблюдаемом H уменьшение доли проявилось в меньшем участии в росте базового счета. "
            "Потерь свыше 25% при варианте i не наблюдалось",
        ])
    if delta is None and result["phases"]["H"]["negative"] == YEAR:
        text.extend([
            "",
            f"Во всех {YEAR} фазах H направление отрицательное. При подсчете опоры годовые окна "
            "проверяются вместе, с учетом перекрытий между фазами",
        ])
    equal = result["books"]["E"]
    if equal["over_r"] > 0 and equal["over_r"] == equal["over_i"]:
        text.extend([
            "",
            "По E последующее превышение 25% сохраняется при обоих вариантах. "
            "Сценарный потолок r применяется к VaR95 при заданных маргинальных выборках",
        ])
    return text


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                    encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")


def main(root, out, data):
    if Path(feed.__file__).resolve().parents[3] != root.resolve():
        raise ValueError("Путь к копии")
    out.mkdir()
    try:
        panel, outcomes = feed.panel(data, evaluate=True)
        result = summarize(panel, outcomes)
    except FileNotFoundError:
        result = dict(status="UNKNOWN", books={}, delta_h_bp=None, phases={},
                      reason="Недоступен закрепленный вход")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        result = dict(status="STOP", books={}, delta_h_bp=None, phases={},
                      reason="Нарушена структура, оценка позиции или календарь")
    write(out, result)
    print(result["status"])
    return int(result["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
