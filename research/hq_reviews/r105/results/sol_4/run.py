"""Публичный повтор R105 Sol 4 на TEST и готовых архивных потоках."""

import argparse
import csv
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from flows import comparison_axis, read_flows, window_outputs
from stress import POLICIES, contract_examples, evaluate

R105 = Path("research/hq_reviews/r105")
BASE = "c149f0d5b86a157edb05fea0cfa69230edfce191"


def fixture_module(root):
    spec = importlib.util.spec_from_file_location("r105_role_fixture", root / R105 / "fixture.py")
    if spec is None or spec.loader is None:
        raise ImportError("UNKNOWN fixture.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def csv_output(out, name, rows):
    with (out / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def json_output(out, name, value):
    (out / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def synthetic_summary(outcomes, paired, fixture):
    totals = {}
    for policy in POLICIES:
        rows = [row for row in outcomes if row["policy"] == policy]
        totals[policy] = {
            field: sum(row[field] for row in rows)
            for field in ("submissions", "fills", "limit_refusals", "adverse_fills", "commission_micro",
                          "filled_notional_micro")
        }
    different = {
        field: sum(row[field] for row in paired)
        for field in ("submissions", "different_decisions", "only_10bp_filled", "only_1cent_filled", "both_refused")
    }
    return {
        "steps": fixture.SIZE,
        "active_issues_per_step": 500,
        "totals_by_limit": totals,
        "matched_decisions": different,
    }


def digits(value):
    return f"{int(value):,}".replace(",", " ")


def decimal_text(value):
    return f"{float(value):.2f}".replace(".", ",")


def render_section(summary, execution, paired, decomposition, cases, first_case):
    test = summary["synthetic"]
    flows = summary["archive"]
    pair_totals = test["matched_decisions"]
    absolute = test["totals_by_limit"]["ONE_CENT"]
    relative = test["totals_by_limit"]["10_BP"]
    relative_miss_rate = decimal_text(100 * relative["limit_refusals"] / relative["submissions"])
    absolute_miss_rate = decimal_text(100 * absolute["limit_refusals"] / absolute["submissions"])
    short = flows["windows"][0]
    long = flows["windows"][-1]
    groups = {"LT_10_USD": "до 10", "10_TO_LT_20_USD": "10-<20", "20_TO_LT_50_USD": "20-<50",
              "GE_50_USD": "от 50"}
    match_table = "\n".join(
        f"| {groups[r['price_group']]} | {r['side']} | {digits(r['submissions'])} | "
        f"{digits(r['only_10bp_filled'])} | {digits(r['only_1cent_filled'])} | {digits(r['both_refused'])} |"
        for r in paired
    )
    stat_by_key = {(row["price_group"], row["side"], row["policy"]): row for row in execution}
    move_rows = "\n".join(
        f"| {groups[row['price_group']]} | {row['side']} | "
        f"{decimal_text(stat_by_key[row['price_group'], row['side'], '10_BP']['mean_signed_slippage_bp'])} | "
        f"{decimal_text(stat_by_key[row['price_group'], row['side'], 'ONE_CENT']['mean_signed_slippage_bp'])} |"
        for row in paired
    )
    lost_table = []
    for window in flows["windows"]:
        years = window["years"]
        entries = [row for row in decomposition if row["years"] == years]
        cell = " | ".join(
            f"{digits(row['known_end_mark'])} / {digits(row['missing_end_mark'])}" for row in entries
        )
        lost_table.append(f"| {years} | {digits(window['known_pairs'])} | {cell} | {digits(window['incoming'])} |")
    archive_table = "\n".join(lost_table)
    threshold_rows = "\n".join(
        f"| {row['years']} | {row['known_pairs']} | {row['months_gaps_cover_old_losses']} | "
        f"{row['months_gaps_recover_whole_next_set']} | {row['first_loss_with_end_mark']} |"
        for row in flows["windows"]
    )
    first = next(case for case in cases if case["years"] == 25 and case["criterion"] == "ALL_OLD_LOSSES_FLAGGED")
    first_long = next(case for case in cases if case["years"] == 50 and case["criterion"] == "ALL_OLD_LOSSES_FLAGGED")
    return f"""# Исполнение на TEST и изменение архивного набора H60

## Пакет по остаткам и новым целям

Для выпуска из объединения прежних остатков и целей вычисляется целевое количество за вычетом остатка. Если у старой позиции нет новой цели, целевое количество равно нулю и в пакет идет продажа. Заявки формируются по постоянному ключу. Покупки последовательно занимают свободную кассу, их резерв на акцию равен 10 003 умножить на лимит в центах. Выручка за текущие продажи поступает в кассу при подтверждении на следующем шаге

При отметке m в центах предел 10 б.п. пропускает целую часть m/1000 неблагоприятных тиков. Один цент задает один тик на всех ценах. Пакет фиксируется до получения следующей цены. На касании следующий этап исполняет все поданное количество, комиссия равна 3c миллионных USD на акцию по цене c центов. У отсутствующей обязательной цены статус UNKNOWN. При известном отказе уже поданные количества и резерв сохраняются

На шаге 0 в учебной пробе есть старый остаток двух акций T599 вне активного набора. Восьми выделенным именам заданы независимые цели по одной акции. В пакет входит {len(first_case['package']['orders'])} заявок, резерв покупок равен {digits(first_case['package']['reserve'])} миллионных USD. Продажа T599 входит независимо от допуска к новым покупкам. На последующем вызове исполнено {len(first_case['result']['filled'])} строк. В отдельной пробе при нехватке одной миллионной USD заявка T001 не подается. Последующий отказ T000 ее не восстанавливает

## Относительный и абсолютный предел

На каждой из 600 дат TEST для каждого из 500 активных выпусков сформированы две независимые пробы по одной акции, покупка и продажа. На каждый лимит приходится {digits(pair_totals['submissions'])} подач. Оба лимита видят одну цену внутри каждой пары. Число различий равно {digits(pair_totals['different_decisions'])}, у относительного лимита {digits(relative['limit_refusals'])} отказов ({relative_miss_rate}%), у одного цента {digits(absolute['limit_refusals'])} ({absolute_miss_rate}%)

| Отметка, USD | Сторона | Подано | Только 10 б.п. исполняет | Только 1 цент исполняет | Оба отказывают |
| --- | --- | ---: | ---: | ---: | ---: |
{match_table}

До 10 USD относительный допуск округляется до отметки, при 10-<20 USD пределы совпадают, а от 20 USD относительный предел допускает два тика или больше. Разница числа отказов определяется ценовыми диапазонами даже для одного и того же относительного ценового сдвига в генераторе

Знак отклонения задается как изменение цены для покупки и его противоположность для продажи. Деление на отметку и умножение на 100 или 10 000 дает процент или б.п. В таблице приведено среднее по условно исполненным пробам, поэтому знаменатель меняется при смене лимита. Для каждого диапазона расчеты также дают точное число отказов, крайние наблюдения и комиссию отдельно

| Отметка, USD | Сторона | Среднее при 10 б.п., б.п. | Среднее при одном центе, б.п. |
| --- | --- | ---: | ---: |
{move_rows}

Комиссия по всем исполненным пробам составляет {digits(relative['commission_micro'])} миллионных USD при 10 б.п. и {digits(absolute['commission_micro'])} при одном центе. Это арифметика заданной модели исполнения, по которой отсутствуют данные о фактической глубине или заявках рынка

## Архивный состав на соседних сигналах

Старый H60 распадается на окончание периода членства, сохранение членства с потерей P, сохранение P с потерей H60 и сохранение H60. Новый H60 равен сохранившимся плюс новым кандидатам. Поэтому изменение размера равно числу новых за вычетом трех групп потерь. Цена конца месяца проверяется отдельно для каждой группы

| Горизонт, лет | Известные пары сигналов | Выход из членства, цена есть / нет | Потеря P, цена есть / нет | Потеря H60 при P, цена есть / нет | Сохранение H60, цена есть / нет | Новые |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{archive_table}

За 25 лет сравнимы {short['known_pairs']} переходов и {digits(short['h60_pair_denominator'])} исходных ключа. Из {short['lost_with_end_mark'] + short['lost_without_end_mark']} исчезнувших ключей у {short['lost_with_end_mark']} есть конечная отметка. Эти потери пропускает проверка только отсутствующих цен. С учетом заключительной даты наблюдаются {digits(short['h60_include_terminal'])} ключей и {short['end_mark_missing_include_terminal']} пропуска. Заключительная дата учитывается в покрытии цен, переход по ней неизвестен

| Горизонт, лет | Известные пары | Пропуски отмечают все потери прежнего H60 | Пропуски восстанавливают весь следующий H60 | Первый пропущенный выход из H60 при известной цене |
| ---: | ---: | ---: | ---: | --- |
{threshold_rows}

Для первого столбца с проверкой достаточно, чтобы у всех потерянных ключей отсутствовала цена. В этой проекции у сохранившихся ценовых пропусков нет, поэтому на тех же переходах можно восстановить сохраненную часть. Для полного следующего набора дополнительно требуется отсутствие новых кандидатов. В окне 25 лет первый контрпример приходится на {first['signal']}. Из прежних {first['h60']} по членству выходят {first['exit_with_close'] + first['exit_no_close']} ключа. Без отметки {first['exit_no_close']}, с отметкой {first['exit_with_close']}. Новый H60 содержит {first['next_h60']} ключей. В 50-летнем окне первый известный переход от {first_long['signal']} теряет один ключ с известной ценой из-за P и получает один новый, прежний и следующий размеры оба равны {first_long['h60']}

На 50-летнем окне остаются {long['unknown_pairs']} переходов без известного исходного H60. История описывает кандидатов одного архивного состава. Цена оценки не устанавливает фактическое исполнение или размер выручки при исчезновении бумаги. Широкий рыночный расчет STOP, исполнение UNKNOWN. В R105 пройдено 0 лет широкого счета
"""


def run(root, out):
    fixture = fixture_module(root)
    execution, paired, examples = evaluate(fixture)
    case_outputs = contract_examples(fixture)
    archive = comparison_axis(read_flows(read_rows(root / R105 / "shared/flows.csv")))
    windows, decomposition, counterexamples = window_outputs(archive)
    terminal = archive[-1]
    manifest = R105 / "sol_4.sha256"
    summary = {
        "base_sha": BASE, "source_manifest": manifest.as_posix(),
        "source_manifest_sha256": hashlib.sha256((root / manifest).read_bytes()).hexdigest(),
        "python": "CPython 3.13", "wide_market_run": "STOP", "market_execution_status": "UNKNOWN",
        "wide_market_account_years": 0,
        "synthetic": synthetic_summary(execution, paired, fixture),
        "archive": {
            "windows": windows, "terminal": {field: terminal[field] for field in (
                "signal", "h60", "no_close", "exits", "incoming", "next_h60", "status"
            )},
        },
    }
    out.mkdir(parents=True, exist_ok=False)
    for name, result in (
        ("execution_by_price.csv", execution), ("limit_differences.csv", paired), ("execution_examples.csv", examples),
        ("archive_months.csv", archive), ("flow_windows.csv", windows), ("flow_breakdown.csv", decomposition),
        ("price_only_counterexamples.csv", counterexamples),
    ):
        csv_output(out, name, result)
    json_output(out, "contract_examples.json", case_outputs)
    json_output(out, "summary.json", summary)
    (out / "section.md").write_text(
        render_section(summary, execution, paired, decomposition, counterexamples, case_outputs[0]), encoding="utf-8"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
