"""Открытые счетчики проверки годового порога"""

import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from api import feed, quantiles


def counts(rows):
    limits = quantiles(rows)
    n = len(rows)
    all_pass = all_fail = aligned_exceeds = aligned_is_worst = 0
    exceed_at_aligned_max = aligned_exceeds_below_max = need_other_for_breach = 0
    for row, low, high, aligned in zip(rows, limits["low"], limits["high"], limits["aligned"], strict=True):
        feed.require(
            low <= row["q_adj"] <= high and low <= row["q_ind"] <= high
            and low <= aligned <= high, "Проверка допустимых связей",
        )
        all_pass += high <= feed.LIMIT
        all_fail += low > feed.LIMIT
        aligned_is_worst += aligned == high
        aligned_exceeds += aligned > feed.LIMIT
        if high > feed.LIMIT:
            exceed_at_aligned_max += aligned == high
            aligned_exceeds_below_max += feed.LIMIT < aligned < high
            need_other_for_breach += aligned <= feed.LIMIT
    worst_exceeds = n - all_pass
    feed.require(
        exceed_at_aligned_max + aligned_exceeds_below_max == aligned_exceeds
        and aligned_exceeds + need_other_for_breach == worst_exceeds,
        "Разбиение превышений",
    )
    return dict(
        months=n, all_pass=all_pass, all_fail=all_fail, depends=n - all_pass - all_fail,
        aligned_exceeds=aligned_exceeds, aligned_pass=n - aligned_exceeds,
        worst_exceeds=worst_exceeds, aligned_is_worst=aligned_is_worst,
        exceed_at_aligned_max=exceed_at_aligned_max,
        aligned_exceeds_below_max=aligned_exceeds_below_max,
        need_other_for_breach=need_other_for_breach,
    )


def summarize(panel):
    calendar = list(range(feed.HISTORY, feed.LAST + 1))
    feed.require(set(panel) == set(feed.BOOKS), "Состав счетов")
    by_book = {}
    for book in feed.BOOKS:
        rows = panel[book]
        feed.require(
            [row["t"] for row in rows] == calendar and len(rows) == feed.ORIGINS,
            "Префикс календаря",
        )
        feed.require(all(row["den"] == row["unit"] ** 2 for row in rows), "Единая шкала")
        by_book[book] = counts(rows)
    return dict(
        status="OK",
        scope=dict(months_per_book=feed.ORIGINS, lookback_months=feed.HISTORY,
                   pairs=feed.PAIRS, ascending_product_rank=feed.PAIRS // 20 + 1),
        books=by_book,
    )


def section(summary):
    books = summary["books"]
    h = books["H"]
    fields = (
        ("Дат на счет", "months"),
        ("Весь диапазон проходит лимит", "all_pass"),
        ("Весь диапазон превышает лимит", "all_fail"),
        ("Допуск зависит от связи", "depends"),
        ("Худшая связь превышает лимит", "worst_exceeds"),
        ("Одинаковые ранги превышают лимит", "aligned_exceeds"),
        ("В том числе одинаковые ранги дают худший VaR", "exceed_at_aligned_max"),
        ("В том числе одинаковые ранги превышают лимит при VaR ниже худшего", "aligned_exceeds_below_max"),
        ("Для превышения нужна другая связь", "need_other_for_breach"),
        ("Одинаковые ранги достигают худшего VaR, дат", "aligned_is_worst"),
    )
    table = [
        "| Показатель | " + " | ".join(books) + " |",
        "| --- | " + " | ".join("---:" for _ in books) + " |",
        *("| " + title + " | " + " | ".join(str(r[key]) for r in books.values()) + " |" for title, key in fields),
    ]
    evidence = (
        "На всех датах с возможным превышением одинаковые ранги дают VaR строго ниже худшего"
        if all(r["worst_exceeds"] > 0 and r["exceed_at_aligned_max"] == 0 for r in books.values())
        else ""
    )
    return "\n".join([
        "# Как связь полугодий меняет вывод о VaR95",
        "",
        "Для каждого из четырех сохраненных счетов на 199 сигналах берем только предыдущие 60 месяцев. Первые и вторые полугодия образуют два списка из 49 значений, каждое наблюдение имеет массу 1/49. Потеря за условный год равна 1 − XY. Лимит проходит при VaR95 ≤ 25%, произведение ровно 0,75 допустимо. Перестановка меняет только связь при сохранении обоих распределений",
        "",
        f"У основного счета H на {h['depends']} из {h['months']} дат возможны как допуск, так и превышение. Для {h['need_other_for_breach']} дат соединение одинаковых рангов проходит лимит, хотя другая связь дает превышение",
        "",
        *table,
        "",
        *([evidence, ""] if evidence else []),
        "## Точные границы без сетки",
        "",
        "VaR95 - наименьшая потеря, при которой накопленная масса достигает 95%. При перестановке это 47-я потеря по возрастанию, то есть 1 минус третье наименьшее произведение. Масса строго выше порога не должна превышать 5%, поэтому из 49 пар допустимы два строгих превышения. При совпадениях учитываются все вхождения значения, а интерполяция между соседними потерями отсутствует",
        "",
        "Отсортируем оба списка положительных множителей по возрастанию и обозначим их a и b. Чтобы минимизировать третье произведение, достаточно получить три малых произведения. Среди любых выбранных трех элементов каждого списка замена на три наименьших по рангу не увеличивает произведения. Внутри этих троек обратное соединение минимизирует максимальное произведение. При обмене двух одинаково упорядоченных пар обе новые величины не больше прежней большей. Максимум трех обратных произведений дает нижнюю границу третьего произведения",
        "",
        "Для верхней границы третьего произведения нужно 47 больших произведений. Берем 47 наибольших элементов каждого списка, что может только увеличить произведения. Обратное соединение теперь максимизирует минимум. При том же обмене обе новые величины не меньше прежней меньшей. Минимум обратных произведений дает верхнюю границу третьего произведения. В обоих случаях оставшиеся пары можно дополнить до перестановки. При переходе от произведения к потере границы меняются местами. Одинаковые ранги дают произведение третьего a на третье b",
        "",
        "В целых числителях нижняя граница третьего произведения равна max(a₁b₃, a₂b₂, a₃b₁), верхняя - min(aᵢb₅₂₋ᵢ) по i от 3 до 49. Для нижней границы VaR из единицы вычитаем верхнюю границу произведения, деленную на общий годовой знаменатель. Для верхней границы VaR так же используем нижнюю границу произведения",
        "",
        "Любую матрицу масс с равными суммами строк и столбцов можно разложить в смесь перестановок. В положительной опоре есть совершенное паросочетание по теореме Холла, поскольку любая группа строк направляет свою суммарную массу в столбцы с ограниченной емкостью, и таких столбцов не меньше, чем строк. Вычитаем минимальную массу вдоль паросочетания и повторяем. При каждом шаге исчезает минимум одна положительная ячейка. При совпадениях значений можно распределить массу пары значений поровну между всеми их вхождениями",
        "",
        "Ниже минимального VaR перестановок каждая из их функций распределения имеет массу меньше 95%, значит и смесь имеет массу меньше 95%. На максимальном VaR каждая имеет массу не ниже 95%, как и смесь. Поэтому границы для произвольных дробных связей совпадают с достигаемыми границами перестановок. Это границы дискретного квантиля, промежуточные значения ограничены возможными потерями",
        "",
        "## Вымышленный пример ступеньки квантиля",
        "",
        "Пусть в каждом списке два множителя равны 0,70, а остальные 47 равны 1. При одинаковых рангах два произведения равны 0,49, третье равно 1 и VaR95 равен нулю. Если соединить каждый из четырех низких множителей с единицей другой стороны, четыре произведения равны 0,70 и VaR95 становится 30%. При смешивании этих двух связей с долей второго варианта λ масса строгих потерь больше 25% равна (2 + 2λ)/49. При λ = 9/40 она ровно 5%, квантиль еще нулевой, а при любом большем λ сразу равен 30%",
        "",
        "Это проверка чувствительности на прежних счетах США при комиссии 3 б.п. Перестановки моделируют зависимость двух фиксированных маргиналей. Совместимость состояний счета между полугодиями и зависимость на независимом периоде остаются UNKNOWN. Годовой расчет S08 с повторным принятием решений сохраняет отдельную постановку",
    ]) + "\n"


def write(output, summary):
    output.mkdir()
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")
    data = [dict(book=k, **values) for k, values in summary["books"].items()]
    with (output / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(data[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    feed.require(root.resolve() == HERE.parents[4], "Корень копии")
    panel = feed.panel(data)
    write(output, summarize(panel))
