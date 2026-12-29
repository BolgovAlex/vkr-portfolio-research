"""Воспроизведение таблиц Sol 1 на выданных входах R99"""

import csv
import json
import sys
from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis_r99 import analyze, constraint_counts
from archive import REVISION, read_archive


TABLES = {
    "front": ("year", "x", "y", "sum_usd", "left_fail", "down_fail", "status"),
    "choice": ("year", "equal_usd", "opt_x", "opt_y", "saving_usd", "status", "sum_equal_usd",
               "sum_opt_usd", "saving_pct_of_equal", "pareto_points", "optimal_pairs",
               "limiting_books", "equal_below_fail", "upper_usd", "evidence"),
    "constraints": ("year", "x", "y", "move", "tested_x", "tested_y", "date", "model",
                    "phase", "constraint", "edge_margin", "tested_margin", "deficit", "security_id"),
    "books": ("year", "model", "equal_usd", "status"),
    "ties": ("year", "x", "y", "sum_usd", "selected"),
    "tradeoffs": ("year", "x_prev", "y_prev", "x", "y", "extra_buy_usd", "lower_sell_usd",
                  "sell_per_buy", "sum_change_usd"),
}


def csv_out(path, rows, columns):
    if rows and path.stem != "choice":
        additional = [name for name in rows[0] if name not in columns]
        columns = (*columns, *additional)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def json_number(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def number(value, digits=0):
    if value is None:
        return "-"
    value = Fraction(value)
    with localcontext() as ctx:
        ctx.prec = 40
        result = Decimal(value.numerator) / Decimal(value.denominator)
        return f"{result:,.{digits}f}".replace(",", " ").replace(".", ",")


def usd(micro):
    return number(Fraction(micro, 1_000_000), 6)


def make_summary(books, hashes, out, conflicts):
    orders = [order for group in books.values() for book in group
              for packet in book.packets for order in packet.orders]
    incomplete = [order for order in orders if order.status == "UNKNOWN"]
    return dict(
        revision=REVISION, inputs_sha256=hashes, scope="US_ARCHIVE_STATIC",
        limits=dict(
            new_trade_decisions="STOP", new_market_runs=0, actual_market_depth="UNKNOWN",
            actual_execution="UNKNOWN", actual_payment_and_cash_availability="UNKNOWN",
        ),
        counts=dict(
            orders=len(orders), recorded=len(orders) - len(incomplete), unknown=len(incomplete),
            unknown_buys=sum(order.submitted > 0 for order in incomplete),
            unknown_sells=sum(order.submitted < 0 for order in incomplete),
            pareto_points=len(out["front"]), front_statuses=dict(Counter(r["status"] for r in out["front"])),
            boundary_causes=len(out["constraints"]), adjacent_changes=len(out["trades"]),
            immediate_neighbors=len(out["front"]) * 2,
        ),
        choices=out["choice"],
        books=out["books"],
        price_base_conflicts=conflicts,
        constraint_counts=constraint_counts(out["constraints"]),
        jump_example=out["jump_example"],
    )


def chapter(out, summary):
    main_table = [
        "| Год | Одинаковая глубина | Сумма при равных сторонах | Минимальная пара (x, y) | Минимум x+y | Разность | Доля от равной суммы |",
        "| ---: | ---: | ---: | :---: | ---: | ---: | ---: |",
    ]
    for row in out["choice"]:
        if row["status"] != "OK":
            main_table.append(f'| {row["year"]} | {row["status"]} | - | - | - | - | - |')
            continue
        main_table.append(
            f'| {row["year"]} | {number(row["equal_usd"])} | {number(row["sum_equal_usd"])}'
            f' | ({number(row["opt_x"])}, {number(row["opt_y"])}) | {number(row["sum_opt_usd"])}'
            f' | {number(row["saving_usd"])} | {number(row["saving_pct_of_equal"], 2)}% |'
        )
    if any(row["status"] != "OK" for row in out["choice"]):
        return (
            "# Глубина двух сторон в архивной модели\n\n" + "\n".join(main_table)
            + "\n\nСтатусы и причины в [сводке](summary.json) и [проверках](constraints.csv)\n"
            + "\nФактическая глубина и исполнимость остаются UNKNOWN\n"
        )

    book_table = [
        "| Год | H | B | M | Книги, задающие общий минимум |",
        "| ---: | ---: | ---: | ---: | :--- |",
    ]
    for choice in out["choice"]:
        year = choice["year"]
        values = [number(row["equal_usd"]) for row in out["books"] if row["year"] == year]
        models = choice["limiting_books"].replace("|", ", ")
        book_table.append(f'| {year} | {" | ".join(values)} | {models} |')

    counts = summary["counts"]
    low_2020 = {
        row["move"]: row for row in out["constraints"]
        if row["year"] == 2020 and row["model"] == "M" and row["move"] in {"LEFT", "DOWN"}
    }
    left, down = low_2020["LEFT"], low_2020["DOWN"]
    extremes_2019 = [row for row in out["trades"] if row["year"] == 2019]
    largest_2019 = max(extremes_2019, key=lambda row: row["lower_sell_usd"])
    rate_2019 = max(extremes_2019, key=lambda row: row["sell_per_buy"])
    jump = out["jump_example"]
    edge, cash, changes = jump["edge"], jump["cash"], jump["buy_changes"]
    largest_buy = changes[0]
    cash_gain = cash["edge_margin"] - cash["tested_margin"]
    border_2021 = next(
        row for row in out["constraints"] if row["year"] == 2021
        and row["move"] == "DOWN" and row["phase"] == "EXECUTION"
    )

    return f"""# Требуемая глубина покупок и продаж для прежних количеств

## Что измеряет граница

Для США отдельно рассмотрены три старта по 100 000 USD и альтернативы H, B и M. Целые параметры x и y заданы в USD номинала на один ценовой уровень одного выпуска по его исходной цене. Покупки используют x, продажи используют y. Книги проверяются на одних параметрах и не расходуют объем друг друга. Сумма x+y служит показателем необходимой сценарной глубины двух сторон. Денежная поправка к кассе считается отдельно

При записанной цене C в центах, количестве n и глубине D один уровень вмещает k=⌊100D/C⌋ целых акций. Шаг h=⌈C/10000⌉ центов задает 1 б.п. от цены с округлением вверх. При k=0 запись не помещается ни на одну ступень. Иначе последняя акция стоит C+s h⌊(n−1)/k⌋, где s=1 для покупки и −1 для продажи. Последняя цена должна быть положительной и удовлетворять лимиту включительно. При n=ka+r добавочный расход с изменением комиссии в миллионных USD равен

$$
E(D)=h\\bigl(k a(a-1)/2+ar\\bigr)(10000+3s)
$$

У покупки неблагоприятная цена увеличивает и номинал, и комиссию. У продажи потерю выручки уменьшает снижение комиссии. На сигнале t проверяется Sₜ=Cₜ−Rₜ−Σᵢ∈PₜEᵢ(Dᵢ)≥0, где Cₜ свободная касса, Rₜ полный резерв поданных покупок, а Pₜ охватывает записанные исполнения прежних партий с подтвержденным переносом денег. Текущие продажи и права в эту кассу не добавляются

Увеличение D не уменьшает k, поэтому номера уровней для каждой акции и добавочные расходы не растут. Допустимость сохраняется при увеличении любой координаты. В каждом интервале готовой границы достаточно проверить его левый конец x₀ и минимальный y₀. Каждая допустимая пара имеет на границе пару с такими же или меньшими координатами. Отсюда минимум суммы min(x₀+y₀) и минимальная диагональная глубина min(max(x₀,y₀)). При равной сумме выбирается наименьший x. Проверены все {counts["pareto_points"]} пар штаба и {counts["immediate_neighbors"]} непосредственных соседей. Для каждого соседа установлена первая причина остановки. [Граница](front.csv) [Хронология причин](constraints.csv)

## Сколько требует одинаковая глубина

Каждая глубина и каждое слагаемое суммы измеряются в USD номинала на уровень. Последний столбец делит разность сумм на 2D одинаковых сторон

{chr(10).join(main_table)}

Годовые минимумы суммы единственны. В 2020 году у границы лишь одна пара. Уменьшение x на 1 USD дает нулевую вместимость при покупке выпуска {left["security_id"]} на исполнении {left["date"]}. Уменьшение y на 1 USD дает нулевую вместимость при продаже того же выпуска {down["date"]}. По каждому из двух событий сохранены причины всех трех книг. Поэтому увеличение глубины одной стороны здесь не заменяет недостающую вместимость другой. [Выбор и точные отношения](choice.csv) [Достигающие пары](ties.csv)

## Какая книга задает общую диагональ

{chr(10).join(book_table)}

В 2019 году минимальную одинаковую глубину задает резерв M на сигнале 2019-03-29. У соседей вдоль границы встречается также резерв B на более позднем сигнале. В 2021 году минимальную диагональ задает резерв B на сигнале 2021-11-30. У правого конца границы B ограничена также вместимостью продажи {border_2021["security_id"]} на исполнении {border_2021["date"]}. В 2020 году ценовая лестница останавливает все три книги одновременно. Общий минимум равен максимуму трех индивидуальных минимумов. [Проверки девяти книг](books.csv) [Запасы и дефициты](constraints.csv)

## Почему обмен глубин идет скачками

В 2019 году наибольшее снижение соседнего y равно {number(largest_2019["lower_sell_usd"])} USD при росте x на {number(largest_2019["extra_buy_usd"])} USD. На самом крутом участке снижение достигает {number(rate_2019["sell_per_buy"])} USD на 1 USD дополнительной глубины покупок. В 2020 году соседних пар нет. В 2021 году переход от ({edge["x_prev"]}, {edge["y_prev"]}) к ({edge["x"]}, {edge["y"]}) уменьшает y на {number(edge["lower_sell_usd"])} USD при увеличении x на {edge["extra_buy_usd"]} USD. Это конечные разности между целыми точками. [Обмен на каждом участке](tradeoffs.csv)

Если удержать y={number(edge["y"])} USD, при x={cash["tested_x"]} USD на сигнале {cash["date"]} у {cash["model"]} возникает дефицит {usd(cash["deficit"])} USD. При x={edge["x"]} USD после вычета резерва в размере {usd(cash["reserve_micro"])} USD остается {usd(cash["edge_margin"])} USD. Резерв и добавочный расход прежних продаж одинаковы. Добавочный расход прежних покупок снижается на {usd(cash_gain)} USD, из них {usd(largest_buy["expense_drop_micro"])} USD дает покупка {largest_buy["qty"]} акций {largest_buy["security_id"]} от {largest_buy["date"]}. Ее исходная цена {number(largest_buy["price_cents"])} центов. Вместимость растет с {largest_buy["before_k"]} до {largest_buy["after_k"]} акций на ступень, а последняя цена снижается с {number(largest_buy["before_last_cents"])} до {number(largest_buy["after_last_cents"])} центов. Пройденный порог кассы позволяет перейти на существенно меньший параметр глубины продаж. [Денежная сверка](constraints.csv) [Разложение скачка](summary.json)

Вывод действует для условной лестницы, прежних записанных количеств и сохраненного денежного учета. Из {number(counts["orders"])} подач у {counts["unknown"]} отсутствует запись исполнения. В резерв входят {counts["unknown_buys"]} покупок без такой записи. Реальная глубина, фактическое исполнение и доступность выручки UNKNOWN
"""


def run(repo, out):
    books, frontiers, points, conflicts, hashes = read_archive(repo)
    results = analyze(books, frontiers, points, conflicts)
    summary = make_summary(books, hashes, results, conflicts)
    manuscript = chapter(results, summary)
    out.mkdir(parents=True, exist_ok=True)
    for name, fields in TABLES.items():
        key = "trades" if name == "tradeoffs" else name
        csv_out(out / f"{name}.csv", results[key], fields)
    (out / "summary.json").write_text(
        json.dumps(summary, default=json_number, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (out / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата>")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
