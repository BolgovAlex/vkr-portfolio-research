"""Авторские выходы денежного сравнения R135"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r135 import feed
from r135.results.sol_2.metrics import BLOCKS, COUNTS, by_next, decision, intervals, movement, summaries, windows
from r135.results.sol_2.stream import read


BASE = "83f1a38d6a2699c9b5ccf9ce848569110f6f32f2"
R134_ACCEPTANCE = "9735995e20e0768fb6256a6a3c4cc88d6c8d3a82"
TASK = Path("research/hq_reviews/r135")


def write_csv(name, rows):
    with name.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: "UNKNOWN" if value is None else value for key, value in row.items()} for row in rows)


def fmt(value, places=3):
    return "UNKNOWN" if value is None else f"{value:,.{places}f}".replace(",", " ").replace(".", ",")


def code_sign(value):
    return {"NEGATIVE": "минус", "POSITIVE": "плюс", "ZERO": "ноль"}.get(value, "UNKNOWN")


def interval_text(row):
    return f'от {fmt(row["lower_bps"])} до {fmt(row["upper_bps"])}' if row["lower_bps"] is not None else "UNKNOWN"


def section(result):
    h = result["scope"]
    stats = {(s["period"], s["pair"], s["metric"]): s for s in result["contrasts"]}
    ci = {(s["period"], s["pair"], s["metric"], s["block_months"]): s for s in result["intervals"]}
    groups = {(s["period"], s["pair"], s["metric"], s["group"]): s for s in result["next_state"]}
    pairs = ("logit/low_vol", "logit/tenure", "logit/keep", "low_vol/keep")
    main = pairs[0]
    table = [
        "| Пара | Непереносимая масса | Непереносимая стоимость | Лог-рост |",
        "| --- | ---: | ---: | ---: |",
    ]
    ci_table = [
        "| Пара | Масса | Стоимость | Лог-рост |",
        "| --- | ---: | ---: | ---: |",
    ]
    for pair in pairs:
        metrics = ("lost_mass", "lost_value", "growth")
        cells = [stats["STRICT", pair, m] for m in metrics]
        table.append(f"| {pair} | " + " | ".join(f'{fmt(s["mean_bps"])} ({s["pairs"]})' for s in cells) + " |")
        if pair != "low_vol/keep":
            ci_table.append(f"| {pair} | " + " | ".join(
                interval_text(ci["STRICT", pair, metric, BLOCKS[0]]) for metric in metrics
            ) + " |")
    cov = [
        "| Окно | Календарь переноса / роста | Масса | Стоимость | Лог-рост |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for period in COUNTS:
        m, v, g = (stats[period, main, k] for k in ("lost_mass", "lost_value", "growth"))
        coverage = " | ".join(f'{fmt(s["mean_bps"])} ({s["pairs"]})' for s in (m, v, g))
        cov.append(f'| {period} | {m["calendar_months"]} / {g["calendar_months"]} | {coverage} |')

    strict_mass, strict_value, strict_growth, strict_simple, fees = (
        stats["STRICT", main, k] for k in ("lost_mass", "lost_value", "growth", "simple", "sale_fee")
    )
    refusal, other, next_eligible = (
        groups["STRICT", main, "lost_value", k] for k in ("COMMON_REFUSAL", "OTHER", "NEXT_READY_SIGN")
    )
    admitted_growth = groups["STRICT", main, "growth", "NEXT_READY_SIGN"]
    refusal_mass = groups["STRICT", main, "lost_mass", "COMMON_REFUSAL"]
    verdict = result["decision"]
    mechanism = {
        "SUPPORTED": "Критерий сокращения переноса выполнен",
        "NOT_CONFIRMED": "Критерий сокращения переноса не выполнен",
        "UNKNOWN": "Подтверждение сокращения переноса остается UNKNOWN",
    }[verdict["mechanism"]]
    economics = {
        "REJECT": "Экономическая рекомендация отклонена по знаку чистого лог-роста",
        "CANDIDATE": "Сопоставление дает кандидата для следующей проверки",
        "NOT_CONFIRMED": "Оснований для перехода к экономической проверке этого правила пока нет",
        "UNKNOWN": "Экономическая рекомендация остается UNKNOWN",
    }[verdict["economics"]]
    alternative = (
        f'Чистый рост logit/low_vol {fmt(strict_growth["mean_bps"])} б.п., '
        f'logit/keep {fmt(verdict["growth_bps"]["keep"])} б.п. на пригодный месяц'
    )
    coverage_note = (
        f'Сумма вклада общих отказов {fmt(refusal["sum_bps"])} б.п., прочих дат {fmt(other["sum_bps"])} б.п.'
        if refusal["release"] == other["release"] == "NUMERIC" else
        "Для малого разбиения оставлены счетчики и знаки, чтобы суммы не раскрывали единичный вклад"
    )
    savings = None if fees["sum_usd"] is None else -fees["sum_usd"]
    move = next(r for r in result["moves"] if (r["period"], r["pair"]) == ("STRICT", main))
    err = result["audit"]["max_usd_error"]
    usd_check = "UNKNOWN" if err is None else format(err, ".2e").replace(".", ",")
    strict_value_cis = ", ".join(
        f'{length} мес. {interval_text(ci["STRICT", main, "lost_value", length])}' for length in BLOCKS
    )
    return f"""# Разовая замена покупки на сохраненном состоянии H

Каждая проба пересчитывает одно закрытие от того же входящего капитала H. Сумма целевых вложений, оборот и текущая комиссия 3 б.п. на сторону сохраняются. Взяты {h["signals"]} календарных сигналов, из них {h["ready"]} допущены к акциям. На строгом участке {h["strict_signals"]} сигналов, {h["strict_ready"]} допусков к акциям, {h["strict_link_ok"]} сигналов с прогнозом переноса и {h["strict_rank_ok"]} с допуском рангов

В строках ниже средние разности в б.п. от входящего счета и число пар в скобках. Для лог-роста б.п. измеряют логарифм отношения полных множителей. Для массы и стоимости отрицательный знак означает сокращение непереносимой доли

{chr(10).join(table)}

У logit и low_vol разные конечные доли на {move["distinct"]} из {move["forecast_months"]} строгих сигналов сравнения. Переводов размером до 1e-10 включительно у logit было {move["left_small"]}, у low_vol {move["right_small"]}. Среди изменений простого множителя {strict_simple["positive_months"]} положительных, {strict_simple["negative_months"]} отрицательных и {strict_simple["zero_months"]} нулевых на {strict_simple["pairs"]} пригодных месяцах. Средняя величина отрицательной части с учетом нулей {fmt(strict_simple["mean_negative_part_bps"])} б.п. Худшее ухудшение {fmt(strict_simple["worst_drop_bps"])} б.п.

Сумма разовых изменений непереносимой массы на капиталах H равна {fmt(strict_mass["sum_usd"], 2)} USD, стоимости в закрытии {fmt(strict_value["sum_usd"], 2)} USD. Сумма входящих капиталов для стоимости {fmt(strict_value["nav_h_sum_usd"], 2)} USD. Сумма изменения конечных денежных оценок месяца равна {fmt(strict_simple["sum_usd"], 2)} USD, наибольшая невязка независимой сверки кассы и оценок акций {usd_check} USD. Эти суммы относятся к сохраненным счетам. Условная экономия следующей комиссии {fmt(savings, 2)} USD остается отдельной строкой

По стоимости число пар на общих отказах следующего состава - {refusal["pairs"]}, знак «{code_sign(refusal["effect_sign"])}». На прочих датах {other["pairs"]} пар, знак «{code_sign(other["effect_sign"])}». {coverage_note}. При общем отказе все доли считаются непереносимыми, средняя разность массы {fmt(refusal_mass["mean_bps"])} б.п. При следующем допущенном составе знак разности стоимости «{code_sign(next_eligible["effect_sign"])}» на {next_eligible["pairs"]} парах. Знак чистого лог-роста «{code_sign(admitted_growth["effect_sign"])}» на {admitted_growth["pairs"]} парах

## Календарь и парные интервалы

{chr(10).join(cov)}

Последняя дата цензурирована по переносу. Ее месячный исход участвует в росте при полном ответе. По поздним маскам часть сумм low_vol/keep сохраняется только как счетчики и знаки, поскольку разность трех итогов выделяет малую группу. Поздние месяцы используют в том числе условный входящий капитал H. Нулевое действие участвует при известном результате соответствующей метрики. Общий неизвестный исход положительной позиции оставляет лог-рост неизвестным. Каждый бутстрэп сохраняет календарные места без пары и делит повтор на число пригодных значений

95%-е интервалы в б.п. для строгого участка, основной блок 6 месяцев, 10 000 парных выборок

{chr(10).join(ci_table)}

Чувствительность главной разности стоимости по длинам блока - {strict_value_cis}. Остальные горизонты и все парные маски приведены в intervals.csv

## Решение по критериям

{mechanism}. Верхняя граница основного 95%-го интервала {fmt(verdict["upper_value_bps"])} б.п., средняя масса {fmt(verdict["mass_bps"])} б.п. {alternative}. {economics}

Вывод относится к однократной замене покупок на данных разработки. Фактическое исполнение имеет статус STOP, доступность денег и независимое подтверждение остаются UNKNOWN
"""


def main(repo, output, root):
    rows, scope, issue = read(root)
    periods = windows(rows, feed.STRICT_END)
    stats, ci = list(summaries(periods)), list(intervals(periods))
    groups, moves = list(by_next(periods)), list(movement(periods))
    all_effects = [e for row in rows for e in row.effects.values() if e.error_log is not None]
    audit = dict(
        dollar_identities=len(all_effects), max_log_error=max((e.error_log for e in all_effects), default=None),
        max_usd_error=max((e.error_usd for e in all_effects), default=None),
        right_censored=sum(row.next_ready is None for row in rows),
    )
    report = dict(
        base=BASE, archive=R134_ACCEPTANCE, status="STOP" if issue else "OK_CONDITIONAL", stop=issue, scope=scope,
        input_manifest_sha256=sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest(),
        contrasts=stats, intervals=ci, next_state=groups, moves=moves, decision=decision(stats, ci), audit=audit,
        historical_availability="UNKNOWN", execution="STOP",
    )
    output.mkdir(parents=True, exist_ok=False)
    for name in ("contrasts", "intervals", "next_state", "moves"):
        write_csv(output / (name + ".csv"), report[name])
    (output / "summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True,
                                                     allow_nan=False) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(report), encoding="utf-8")
    print(report["status"], f'{scope["signals"]}/{COUNTS["FULL"]}')
    return report


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python -I -B run.py REPO OUTPUT R135_DATA")
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
