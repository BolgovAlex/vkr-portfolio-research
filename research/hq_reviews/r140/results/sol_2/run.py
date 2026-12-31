"""Публикация счетчиков трех этапов допуска"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r140 import feed
from r140.results.sol_2 import study


REV = "d602940ff736dc60b9d81b56e0f807dc8e615219"
TASK = Path("research/hq_reviews/r140")
TABLES = ("packages", "phases", "transitions")


def package_counts(window, rows):
    kinds = {kind.lower(): sum(row.kind == kind for row in rows) for kind in study.KINDS}
    return dict(window=window, signals=len(rows), active=kinds["sell"] + kinds["buy"] + kinds["mixed"], **kinds)


def phase_counts(window, rows):
    for mode in feed.MODES:
        counts = {phase.lower(): sum(row.classes[mode]["phase"] == phase for row in rows)
                  for phase in study.PHASES}
        yield dict(window=window, mode=mode, mixed=len(rows), **counts,
                   one_can_remain=counts["now"] + counts["partial"],
                   exactly_one_capacity=sum(row.classes[mode]["max_count"] == 1 for row in rows),
                   cannot_leave_one=counts["full"])


def transitions(window, rows):
    for strict in study.PHASES:
        for risk in study.PHASES:
            cell = [r for r in rows if r.classes["strict"]["phase"] == strict and r.classes["risk"]["phase"] == risk]
            yield dict(window=window, strict=strict, risk=risk, dates=len(cell),
                       larger_capacity=sum(r.classes["risk"]["max_count"] > r.classes["strict"]["max_count"]
                                           for r in cell))


def build(rows, issue):
    parts = {
        "STRICT": [r for r in rows if r.end <= feed.STRICT_END],
        "LATE": [r for r in rows if r.end > feed.STRICT_END],
    }
    packages, phases, changes = [], [], []
    for window, part in parts.items():
        mixed = [r for r in part if r.kind == "MIXED"]
        packages.append(package_counts(window, part))
        phases.extend(phase_counts(window, mixed))
        changes.extend(transitions(window, mixed))
    strict = next(r for r in phases if (r["window"], r["mode"]) == ("STRICT", "strict"))
    risk = next(r for r in phases if (r["window"], r["mode"]) == ("STRICT", "risk"))
    verdict = "STOP" if issue else "UNKNOWN" if not strict["mixed"] else (
        "SUPPORTED" if strict["partial"] else "NO_PARTIAL"
    )
    goal = dict(
        window="STRICT",
        changes_phase=sum(r["dates"] for r in changes if r["window"] == "STRICT" and r["strict"] != r["risk"]),
        opens_without_confirmations=risk["now"] - strict["now"],
        new_partial_from_full=next(r["dates"] for r in changes
                                   if (r["window"], r["strict"], r["risk"]) == ("STRICT", "FULL", "PARTIAL")),
        opens_some_remainder=strict["cannot_leave_one"] - risk["cannot_leave_one"],
        larger_capacity=sum(r["larger_capacity"] for r in changes if r["window"] == "STRICT"),
    )
    return dict(
        scope=dict(signals=len(rows), strict_signals=packages[0]["signals"],
                   strict_mixed=packages[0]["mixed"], late_mixed=packages[1]["mixed"]),
        status="STOP" if issue else "OK_CONDITIONAL", stop=issue,
        execution="STOP", realized_wait="UNKNOWN",
        experiment=dict(feed_passes=1, new_trading_paths=0, strict_end=feed.STRICT_END),
        primary=dict(status=verdict, mixed=strict["mixed"], now=strict["now"], partial=strict["partial"],
                     full=strict["full"]),
        goal_boundary=goal, packages=packages, phases=phases, transitions=changes,
    )


def section(data):
    main = data["primary"]
    goal = data["goal_boundary"]
    judgment = dict(SUPPORTED="промежуточный допуск установлен",
                    NO_PARTIAL="промежуточный допуск по основному критерию не найден",
                    UNKNOWN="UNKNOWN", STOP="STOP")
    stop_note = f'Расчет остановлен с причиной {data["stop"]}\n\n' if data["stop"] else ""
    packages = [
        f'| {r["window"]} | {r["signals"]} | {r["stop"]} | {r["empty"]} | {r["buy"]} | {r["sell"]} | '
        f'{r["mixed"]} | {r["active"]} |' for r in data["packages"]
    ]
    phases = [
        f'| {r["window"]} | {r["mode"]} | {r["mixed"]} | {r["now"]} | {r["partial"]} | '
        f'{r["full"]} | {r["one_can_remain"]} |' for r in data["phases"]
    ]
    transitions = {(r["strict"], r["risk"]): r["dates"] for r in data["transitions"] if r["window"] == "STRICT"}
    cross = [f'| {a} | ' + " | ".join(str(transitions[a, b]) for b in study.PHASES) + ' |' for a in study.PHASES]
    return f"""# Выпуск покупок по подтвержденным продажам

{stop_note}Из {main["mixed"]} смешанных пакетов строгого окна покупки можно разрешить сразу в {main["now"]}, после частичного подтверждения связанных продаж в {main["partial"]}, после их полного подтверждения в {main["full"]}. По основному критерию {judgment[main["status"]]}

Знаменатель включает только допущенные R139 пакеты с покупкой и продажей по известным ценам. Обязательный выход e предполагается полностью исполненным до этой проверки и в знаменатель связанных продаж не входит

| Окно | Дат | Исходный STOP | Пустые | Покупки | Продажи | Смешанные | Активные |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(packages)}

| Окно | Критерий | Смешанные | Сразу | Частично | Только полностью | Можно оставить хотя бы одну акцию |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(phases)}

Последний столбец включает немедленный и промежуточный допуск. Если нулевое число подтверждений недостаточно, а хотя бы одну акцию можно оставить непроданной, пакет относится к промежуточному классу. Для класса полного подтверждения даже одна непроданная акция уже мешает выпуску покупок

## Роль запрошенной цели

Основной критерий strict сохраняет целевую верхнюю границу w на каждой бумаге. Диагностика risk сохраняет кассу и процентные лимиты и снимает w на непроданной части связанных продаж. Число смен класса в строгом окне - {goal["changes_phase"]}. Новых немедленных допусков - {goal["opens_without_confirmations"]}. Переходов из полного класса в промежуточный - {goal["new_partial_from_full"]}. На {goal["larger_capacity"]} датах возрастает допустимое число оставляемых акций. Покупки обеспечиваются прежней свободной кассой

| Основной класс | Диагностика NOW | Диагностика PARTIAL | Диагностика FULL |
| --- | ---: | ---: | ---: |
{chr(10).join(cross)}

Для совокупного потолка проверено исполнение всех покупок при сохранении всего неподтвержденного остатка продаж. Для каждой бумаги с продажей проверен также случай, когда остальные продажи уже исполнены. Полное подтверждение остается допустимым на рассмотренных смешанных пакетах. Максимальное число оставляемых акций получено заполнением лимита от минимальной цены с учетом предела каждой строки

Условие проверено на фиксированных отметках и расходах, с выручкой, недоступной для покупки. Диагностический критерий не дает выпуска. Фактическое исполнение STOP, сокращение времени ожидания UNKNOWN
"""


def write_report(output, data):
    output.mkdir(parents=True, exist_ok=False)
    for name in TABLES:
        rows = data[name]
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (output / "summary.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                        encoding="utf-8")
    (output / "section.md").write_text(section(data), encoding="utf-8")


def main(repo, output, root):
    rows, issue = study.read(root)
    data = build(rows, issue)
    data["base"] = REV
    data["input_manifest_sha256"] = sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    write_report(output, data)
    print(data["status"], f'{data["scope"]["signals"]}/{sum(study.COUNTS.values())}')


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python -I -B run.py REPO OUTPUT R140_DATA")
    main(*map(Path, sys.argv[1:]))
