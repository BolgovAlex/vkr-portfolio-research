"""Воспроизведение таблиц Sol 1 и фрагмента ВКР"""

import csv
import json
import sys
from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis_r100 import analyze
from archive import DISCOUNTS, FEES, REVISION, START_MICRO, read_archive
from turnover_math import ERROR, LIMIT, RANGE_END


TABLES = {
    "monthly": ("year", "model", "month", "execution"),
    "turnover": ("year", "model", "b", "base", "addition", "total"),
    "no_exit": ("year", "pair", "gap", "low", "high", "proxy_test", "strict_status"),
    "limits": ("year", "pair", "b", "gap", "low", "high", "proxy_test", "strict_status"),
    "roots": ("year", "pair", "bound", "status", "b"),
    "witnesses": ("year", "pair", "bound", "status"),
}


def csv_out(path, rows, columns):
    if rows:
        columns = (*columns, *(field for field in rows[0] if field not in columns))
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def json_number(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def number(value, digits=2):
    if value is None:
        return "-"
    value = Fraction(value)
    with localcontext() as ctx:
        ctx.prec = 48
        amount = Decimal(value.numerator) / Decimal(value.denominator)
        return f"{amount:,.{digits}f}".replace(",", " ").replace(".", ",")


def pp(value):
    return number(value * 100) if value is not None else "-"


def usd(micro):
    return number(Fraction(micro, 1_000_000), 6) if micro is not None else "-"


def summarize(result, terminal, hashes):
    limits = result["limits"]
    no_exit = result["no_exit"]
    proxy_changes = [
        row for row in limits if row["proxy_test"] in {"PASS", "FAIL"}
        and row["proxy_test_without_exit"] in {"PASS", "FAIL"}
        and row["proxy_test"] != row["proxy_test_without_exit"]
    ]
    range_changes = [
        row for row in limits if "UNKNOWN" not in (row["range_test"], row["range_test_without_exit"])
        and row["range_test"] != row["range_test_without_exit"]
    ]
    changes_2021 = [row for row in range_changes if (row["year"], row["pair"]) == (2021, "B-H")]
    focus_book = next(row for row in result["turnover"] if (row["year"], row["model"], row["b"]) == (2021, "B", 10))
    return dict(
        revision=REVISION, input_sha256=hashes, turnover_threshold=LIMIT,
        unknown_base_error=ERROR, bp_interval=(0, RANGE_END), discount_bp=DISCOUNTS, fee_bp_in_input=FEES,
        start_cash_micro=START_MICRO, years_are_separate=True,
        counts=dict(
            monthly_packets=len(result["monthly"]),
            approximate_monthly_bases=sum(row["strict_status"] == "UNKNOWN" for row in result["monthly"]),
            recorded=sum(row["recorded"] for row in result["monthly"]),
            unknown_submissions=sum(row["missing"] for row in result["monthly"]),
            terminal_scenarios_in_input=len(terminal), annual_rows=len(result["turnover"]),
            pair_rows=len(limits), no_exit_rows=len(no_exit), exact_roots_tested=len(result["roots"]),
            proxy_changes=len(proxy_changes), range_changes=len(range_changes),
            root_statuses=dict(Counter(row["status"] for row in result["roots"])),
        ),
        proxy_status_without_exit=dict(Counter(row["proxy_test"] for row in no_exit)),
        range_status_without_exit=dict(Counter(row["range_test"] for row in no_exit)),
        proxy_changes=proxy_changes, range_changes=range_changes,
        illustration=dict(
            book=focus_book,
            range_changes_2021_B_H=changes_2021,
            witnesses_2021_B_H=[row for row in result["witnesses"] if (row["year"], row["pair"]) == (2021, "B-H")],
            fee_micro_f0=terminal[2021, "B", 10, 0].fee,
            fee_micro_f3=terminal[2021, "B", 10, 3].fee,
            gross_micro_f0=terminal[2021, "B", 10, 0].gross,
            gross_micro_f3=terminal[2021, "B", 10, 3].gross,
            value_micro_f0=terminal[2021, "B", 10, 0].value,
            value_micro_f3=terminal[2021, "B", 10, 3].value,
        ),
        limits=dict(
            scope="US_ARCHIVE_STATIC",
            actual_execution="UNKNOWN", actual_spendable_cash="UNKNOWN", strict_s01="UNKNOWN",
            new_sales="STOP", new_market_runs=0,
        ),
    )


def chapter(result, summary):
    book_table = [
        "| Год | Книга | Оборот до выхода, % | Прибавка по отметке, п.п. | Прибавка при 10 б.п., п.п. | Эффект месячных баз, п.п. | Эффект базы выхода при 10 б.п., п.п. |",
        "| ---: | :---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in result["turnover"]:
        if row["b"] == 10:
            book_table.append(
                f'| {row["year"]} | {row["model"]} | {pp(row["base"])} | {pp(row["addition_at_mark"])}'
                f' | {pp(row["addition"])} | {pp(row["base_denominator_effect"])}'
                f' | {pp(row["exit_denominator_effect"])} |'
            )

    label = {"PASS_ALL": "проходит на всем интервале", "FAIL_ALL": "нарушен на всем интервале",
             "MIXED": "зависит от базы", "UNKNOWN": "UNKNOWN"}
    compare = {(row["year"], row["pair"]): row for row in result["no_exit"]}
    pair_table = [
        "| Год | Пара | По приближению без выхода, п.п. | По приближению при 10 б.п., п.п. | Интервал при 10 б.п., п.п. | Допуск без выхода | Допуск при 10 б.п. |",
        "| ---: | :---: | ---: | ---: | :---: | :--- | :--- |",
    ]
    for row in result["limits"]:
        if row["b"] == 10:
            pre = compare[row["year"], row["pair"]]
            pair_table.append(
                f'| {row["year"]} | {row["pair"]} | {pp(pre["gap"])} | {pp(row["gap"])}'
                f' | [{pp(row["low"])}; {pp(row["high"])}]'
                f' | {label[pre["range_test"]]} | {label[row["range_test"]]} |'
            )

    count = summary["counts"]
    focus = summary["illustration"]
    book = focus["book"]
    lower = next(row for row in result["witnesses"] if (row["year"], row["pair"], row["bound"]) == (2021, "B-H", "LOW"))
    example = next(row for row in result["limits"] if (row["year"], row["pair"], row["b"]) == (2021, "B-H", 10))
    roots = summary["counts"]["root_statuses"]
    if roots == {"NONE": count["exact_roots_tested"]}:
        root_result = f'Во всех {count["exact_roots_tested"]} зависимостях касаний в 0-500 б.п. нет'
    else:
        root_result = (
            f'В диапазоне 0-500 б.п. получено {roots.get("ROOT", 0)} отдельных касаний, '
            f'{roots.get("ALL", 0)} постоянных равенств и {roots.get("UNKNOWN", 0)} неопределенных проверок'
        )
    if (
        count["proxy_changes"] == 0 and count["range_changes"] == len(DISCOUNTS)
        and len(focus["range_changes_2021_B_H"]) == len(DISCOUNTS)
        and all(row["proxy_test"] != "UNKNOWN" and row["range_test"] != "UNKNOWN" for row in result["limits"])
    ):
        threshold_result = (
            "На приближенных базах однократный выход не переводит ни одну проверку через порог. "
            "При учете неопределенности он меняет единственный парный вывод B−H за 2021 год "
            "с нарушения для всех баз на зависимость от базы"
        )
    else:
        threshold_result = (
            f'На контрольных ставках установлено {count["proxy_changes"]} изменений проверки по приближению '
            f'и {count["range_changes"]} изменений проверки по интервалу баз. '
            "Недостающие проверки сохраняют UNKNOWN"
        )
    if lower["status"] == "OK" and example["low"] is not None:
        pair_example = (
            f'В 2021 году у B−H при назначении баз, достигающем нижней границы, месячная сумма B составляет '
            f'{pp(lower["left_base_turnover"])}%, а H {pp(lower["right_base_turnover"])}%. '
            f'Нижняя разность до выхода составляет {pp(lower["gap_without_exit"])} п.п. '
            f'При скидке 10 б.п. выход добавляет {pp(example["left_addition"])} п.п. к обороту B '
            f'и {pp(example["right_addition"])} п.п. к обороту H. Нижняя разность снижается '
            f'до {pp(example["low"])} п.п., верхняя составляет {pp(example["high"])} п.п. '
            f'При изменении скидки от 0 до 500 б.п. нижняя граница идет от {pp(lower["gap_at_b0"])} '
            f'до {pp(lower["gap_at_b500"])} п.п. '
            f'[Достигающие назначения](witnesses.csv) [Месячные базы](monthly.csv)\n'
        )
    else:
        pair_example = "Зависимые поля примера B−H за 2021 год сохраняют UNKNOWN. [Назначения баз](witnesses.csv)\n"

    return f"""# Как условный выход меняет проверку лимита оборота

## Что прибавляется в конце года

Для трех самостоятельных стартов США оборот прежних операций равен T₀=ΣₘGₘ/Pₘ. В числителе Gₘ стоят записанные покупки и продажи месяца по модулю в ценах исполнения до комиссии. В знаменателе Pₘ стоит капитал до партии. В январе он подтвержден и равен 100 000 USD. Для остальных месяцев вместо него используется оценка, равная капиталу закрытия плюс комиссия партии

В условном выходе на последнем закрытии добавляется только номинал оставшихся акций. При их оценке S, архивном NAV V и скидке b в базисных пунктах получаем

$$
T(b)=T_0+\\frac{{S(1-b/10000)}}{{V}}
$$

Знаменатель V взят до условной продажи и включает права и продажи к расчету. Он одинаков при всех скидках и комиссиях. При b=0 прибавка равна доле акций в NAV. Комиссия применяется к уменьшенному номиналу уже при вычислении стоимости после выхода. Поэтому в таблице оборота одна строка на скидку независимо от тарифа. У B за 2021 год при скидке 10 б.п. номинал равен {usd(book["exit_gross_micro"])} USD, а комиссия 3 б.п. составляет {usd(focus["fee_micro_f3"])} USD. Этот расход уменьшает условную стоимость портфеля, а отношение номинала к исходному NAV остается {pp(book["addition"])}% при обоих тарифах 0 и 3 б.п. Свободные деньги после продажи UNKNOWN

## Вклад знаменателя

Для сравнения с постоянной базой K в 100 000 USD числители оставлены прежними. Эффект месячных баз равен ΣₘGₘ(1/Pₘ−1/K), эффект базы выхода равен S(1−b/10000)(1/V−1/K). Прибавки и эффекты знаменателя показаны в процентных пунктах к годовому обороту

{chr(10).join(book_table)}

У B за 2021 год NAV перед выходом равен {usd(book["denominator_exit_nav_micro"])} USD, из них права составляют {usd(book["exit_rights_in_nav_micro"])} USD. При скидке 10 б.п. тот же номинал дает прибавку {pp(book["exit_addition_fixed_start"])} п.п. при постоянной базе и {pp(book["addition"])} п.п. при базе последнего закрытия. Разность {pp(book["exit_denominator_effect"])} п.п. связана только со знаменателем. [Годовые обороты и разложение](turnover.csv)

## Допуск с неизвестной базой

Истинная база каждого неподтвержденного месяца в проверке может независимо меняться от 0,9 до 1,1 его приближенной базы. При положительном номинале доля оборота убывает с ростом знаменателя. Нижний край суммы книги достигается при множителях 1,1 у всех приближенных баз, верхний при 0,9. Для минимума парной разности берутся нижний край левой книги и верхний правой, для максимума наоборот. Множитель для известной январской базы равен единице. Прибавка за последнюю продажу использует тот же архивный NAV во всех назначениях

Допуск для разности левой и правой книги равен +25 п.п. включительно. Прохождение на всем интервале требует верхней границы не выше +25 п.п. Нарушение на всем интервале требует нижней границы строго выше +25 п.п. Если интервал содержит и допустимые, и недопустимые значения, вывод зависит от базы

{chr(10).join(pair_table)}

{pair_example}
## Может ли скидка изменить эту проверку

После выхода каждая из трех разностей, приближенная и две границы, имеет вид g(b)=g₀+d(1−b/10000), где g₀ соответствующая разность без выхода, а d разность долей акций по последней отметке. При d≠0 единственное возможное касание +25 п.п. имеет ставку 10000(g₀+d−0,25)/d. При d=0 результат постоянен. Проверка обеих границ и приближенной разности точна по всему диапазону, поскольку каждая зависимость линейна. [Точки касания и интервалы прохождения](roots.csv)

{root_result}. {threshold_result}. [Контроль без выхода](no_exit.csv) [Скидки и допуск](limits.csv)

Вывод условен на архивных номиналах и диапазоне баз. Из {number(count["recorded"] + count["unknown_submissions"], 0)} подач для {count["unknown_submissions"]} отсутствует запись исполнения, а {count["approximate_monthly_bases"]} месячных баз остаются приближенными. Строгий допуск S01, фактическое исполнение выхода и доступность выручки UNKNOWN
"""


def run(repo, out):
    books, terminal, hashes = read_archive(repo)
    result = analyze(books, terminal)
    summary = summarize(result, terminal, hashes)
    manuscript = chapter(result, summary)
    out.mkdir(parents=True, exist_ok=True)
    for name, fields in TABLES.items():
        csv_out(out / f"{name}.csv", result[name], fields)
    (out / "summary.json").write_text(
        json.dumps(summary, default=json_number, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (out / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата>")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
