"""Публичные агрегаты разового сравнения пяти пакетов"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r136 import feed
from r136.results.sol_2 import study


REV = "09c5d678ead7da2c20912a6fadd9a5942f9cd3cb"
TASK = Path("research/hq_reviews/r136")
TABLES = ("rules", "contrasts", "intervals", "late")


def build(rows, issue):
    strict = [r for r in rows if r.end <= feed.STRICT_END]
    late = [r for r in rows if r.end > feed.STRICT_END]
    common = [r for r in strict if r.comparable()]
    scope = dict(signals=len(rows), ready=sum(r.ready for r in rows),
                 strict_signals=len(strict), strict_ready=sum(r.ready for r in strict))
    rules = list(study.rule_totals(common))
    contrasts = list(study.contrasts(strict, common))
    study.repeat_known_totals(contrasts)
    public = {(r["control"], r["metric"]) for r in contrasts if r["group"] == "ALL" and r["status"] == "OK"}
    cis = list(study.intervals(strict, public))
    complete = not issue and len(common) == study.COUNTS["STRICT"]
    gate = study.verdict(strict, cis, complete)
    for row in cis:
        del row["_lower"]
    return dict(
        base=REV, scope=scope, status="STOP" if issue else "OK_CONDITIONAL", stop=issue,
        execution="STOP", independent_validation="UNKNOWN", annual_risk="UNKNOWN",
        strict=dict(common_pairs=len(common), unknown_on_common=len(strict) - len(common),
                    common_refusals=sum(not r.ready for r in strict), active=sum(r.active for r in strict),
                    disagreement=sum(r.disagreement for r in strict), near_boundary=sum(r.near_boundary for r in strict)),
        audit=dict(cash_equity_checks=sum(v["multiplier"] is not None for r in strict for v in r.outcomes.values()),
                   pair_identity_checks=sum(v["growth"] is not None for r in strict for v in r.contrasts.values())),
        experiment=dict(feed_passes=1, new_optimizer_calls=0, new_sequential_policies=0,
                        fee_bps_per_side=study.BP * feed.BASE, seed=study.SEED, repeats=study.REPEATS,
                        blocks=list(study.BLOCKS), strict_end=feed.STRICT_END),
        threshold_bps=study.BP * study.DELTA, decision=gate, rules=rules, contrasts=contrasts, intervals=cis,
        late=list(study.late_counts(late)),
    )


def fmt(value, digits=3):
    return f"{value:.{digits}f}".replace(".", ",") if value is not None else "UNKNOWN"


def ci_text(row):
    if row["lower_bps"] is None:
        return row["status"]
    return f'от {fmt(row["lower_bps"])} до {fmt(row["upper_bps"])}'


def section(report):
    c = {(r["control"], r["group"], r["metric"]): r for r in report["contrasts"]}
    ci = {(r["control"], r["block_months"], r["metric"]): r for r in report["intervals"]}
    late = {r["control"]: r for r in report["late"] if r["metric"] == "growth"}
    scope, coverage, gate = (report[key] for key in ("scope", "strict", "decision"))

    def effect(control, metric, group="ALL", key="mean_bps"):
        row = c[control, group, metric]
        return fmt(row[key]) if row[key] is not None else row["status"]

    comparisons = []
    secondaries = []
    for name in study.CONTROLS:
        comps = " | ".join(effect(name, metric) for metric in study.METRICS)
        comparisons.append(f'| {name} | {comps} | {ci_text(ci[name, 6, "growth"])} | {ci_text(ci[name, 6, "turnover"])} |')
        secondaries.append(
            f'| {name} | {effect(name, "growth", "ACTIVE")} | {effect(name, "turnover", "ACTIVE")} | '
            f'{effect(name, "growth", "DISAGREE", "contribution_bps")} | {late[name]["unavailable_pairs"]} |'
        )
    rules = []
    for r in report["rules"]:
        largest = None if r["largest_bps"] is None else r["largest_bps"] / 100
        tail = fmt(r["tail_bps"]) if r["tail_bps"] is not None else "WITHHELD" if r["comparable"] else "UNKNOWN"
        rules.append(
            f'| {r["rule"]} | {fmt(r["growth_bps"])} | {tail} | '
            f'{r["nonpositive"]} / {r["comparable"]} | {fmt(largest)} |'
        )
    sensitivity = ", ".join(f'{size} мес. {ci_text(ci["full", size, "growth"])}' for size in study.BLOCKS)
    delta = fmt(report["threshold_bps"])
    verdicts = dict(PASS="критерий выполнен", REJECT="критерий отклонен", UNKNOWN="UNKNOWN")
    stop = f'Расчет остановлен с кодом {report["stop"]}\n\n' if report["stop"] else ""
    return f"""# Чистый результат сокращения оборота

{stop}На {scope["signals"]} месячных сигналах США каждое решение начинается с сохраненного состояния H. Текущая комиссия равна 10 б.п. на сторону, стоимость целевых акций до комиссии одинакова. Первичное окно включает {scope["strict_signals"]} переходов, {scope["strict_ready"]} с допуском к акциям. Общая поддержка всех пяти пакетов - {coverage["common_pairs"]} переходов, при общем отказе учтено {coverage["common_refusals"]} одинаковых выходов

Средние разности robust минус контроль приведены в б.п. Оборот измерен от входящего капитала. Экономия комиссии равна ставке, умноженной на разность оборота контроля и robust. Ценовой вклад - изменение долей, умноженное на месячные изменения цен. Сумма двух вкладов дает разность простых множителей. Для лог-роста берется логарифм отношения полных множителей

| Контроль | Лог-рост | Оборот | Экономия комиссии | Цена | Простой множитель | 95% ДИ роста, 6 мес. | 95% ДИ оборота, 6 мес. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(comparisons)}

Относительно full экономия комиссии составляет {effect("full", "fee_saved")} б.п., эффект изменения цен {effect("full", "price")} б.п., итог {effect("full", "multiplier")} б.п. Положительная экономия снижает плату за сделки, отрицательная означает доплату относительно контроля. Денежное тождество сверено с кассой и стоимостью акций на закрытии в {report["audit"]["cash_equity_checks"]} пакетах, разложение - в {report["audit"]["pair_identity_checks"]} парных сравнениях

95%-е интервалы роста robust минус full по длинам кругового блока составили {sensitivity}. В каждой из 10 000 выборок знаменатель равен числу пригодных пар. Длины 3 и 12 месяцев проверяют чувствительность

## Хвост и даты изменения решения

| Правило | Средний лог-рост, б.п. | Нижние 5%, б.п. | Неположительные месяцы | Средняя наибольшая доля после комиссии, % |
| --- | ---: | ---: | ---: | ---: |
{chr(10).join(rules)}

Нижний хвост - среднее худших ровно 5% месячных наблюдений. Граничное наблюдение включено дробно. Неположительные месяцы включают нулевой лог-рост. WITHHELD обозначает итог, по которому одна оценка или разность оценок выделяет малую группу

Активных сигналов с положительным необязательным оборотом {coverage["active"]}. На {coverage["disagreement"]} из них исторический прогноз и бустинг дают разные рекомендации по знаку прироста от полного перехода. Нулевой прирост означает выбор удержания. Близость к границе зарегистрирована на {coverage["near_boundary"]} активных сигналах, исходное правило применено без округления

| Контроль | Лог-рост на активных, б.п. | Оборот на активных, б.п. | Вклад разногласий в средний лог-разрыв, б.п. | Несравнимые поздние пары |
| --- | ---: | ---: | ---: | ---: |
{chr(10).join(secondaries)}

Вклад разногласий делится на общий строгий знаменатель. Если все ненулевые вклады лежат в одной подгруппе, ее числитель совпадает с общим итогом. Поздние наблюдения описаны счетчиками и знаками, часть капитала H в этом окне условна

## Критерии

Основной порог допустимой потери равен минус {delta} б.п. Нижняя граница интервала robust против full должна быть строго выше порога, а средний оборот ниже. Результат - {verdicts[gate["advance"]]}. Допуск проверяет размер возможной потери и сам по себе допускает снижение месячного роста

Добавочный вклад бустинга требует среднего преимущества не меньше {delta} б.п. и строго положительной нижней границы по обеим парам. Против history результат - {verdicts[gate["ml_vs_history"]]}, против half - {verdicts[gate["ml_vs_half"]]}. Совместный результат - {verdicts[gate["ml"]]}

Эффект относится к однократной пробе на данных разработки. Риск годовой политики и независимое подтверждение имеют статус UNKNOWN, фактическое исполнение STOP
"""


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: "UNKNOWN" if v is None else v for k, v in row.items()} for row in rows)


def write_report(output, report):
    output.mkdir(parents=True, exist_ok=False)
    for key in TABLES:
        write_csv(output / f"{key}.csv", report[key])
    (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                        encoding="utf-8")
    (output / "section.md").write_text(section(report), encoding="utf-8")


def main(repo, output, root):
    rows, issue = study.read(root)
    report = build(rows, issue)
    report["input_manifest_sha256"] = sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    write_report(output, report)
    print(report["status"], f'{report["scope"]["signals"]}/{sum(study.COUNTS.values())}')


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python -I -B run.py REPO OUTPUT R136_DATA")
    main(*map(Path, sys.argv[1:]))
