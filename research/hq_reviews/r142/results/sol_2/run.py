"""Публичные счетчики для исключений календарных блоков"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r142 import feed
from r142.results.sol_2 import study


REV = "e0c90e357f48a72459fc7474a3a63dd1a856c3e3"
TASK = Path("research/hq_reviews/r142")
TABLES = ("deletions", "remaining", "overlap")
SCOPE_FIELDS = {"months", "excluded", "windows", "calendar", "ready"}
MARK = dict(negative="−", zero="0", positive="+")


def build(panel):
    scope = panel["scope"]
    study.require(scope["months"] == feed.N and scope["windows"] == feed.N - feed.YEAR + 1, "PANEL_SCOPE")
    pairs = tuple(a + "-" + b for a, b in feed.PAIRS)
    study.require(tuple(panel["cases"]) == pairs, "PAIR_ORDER")
    result = {name: [] for name in TABLES}
    issue = None
    expected_sizes = None
    for pair in pairs:
        try:
            row, coverage, sizes = study.analyze_case(pair, panel["cases"][pair], scope["months"])
            if expected_sizes is None:
                expected_sizes = sizes
                result["remaining"] = [dict(remaining_windows=n, deletions=count) for n, count in sorted(sizes.items())]
            study.require(expected_sizes == sizes, "REMAINING_DISTRIBUTION")
        except study.Invalid as error:
            issue = error.args[0]
            break
        except (ValueError, KeyError, TypeError, ArithmeticError, RuntimeError) as error:
            issue = "CASE_" + type(error).__name__.upper()
            break
        result["deletions"].append(row)
        result["overlap"].append(coverage)
    return dict(
        scope=scope, status="STOP" if issue else "OK_CONDITIONAL", stop=issue,
        execution="STOP", decomposition_stability="UNKNOWN", independent_validation="UNKNOWN",
        experiment=dict(panel_reads=1, deletion_months=feed.YEAR, new_trading_paths=0),
        verified_window_sides=2 * scope["windows"] * len(result["deletions"]),
        verified_integrated_pairs=len(result["deletions"]),
        primary=result["deletions"][0] if result["deletions"] else {"status": "UNKNOWN"},
        **result,
    )


def stopped(reason, scope):
    return dict(
        scope=scope, status="STOP", stop=reason, execution="STOP", decomposition_stability="UNKNOWN",
        independent_validation="UNKNOWN", primary={"status": "UNKNOWN"},
        **{name: [] for name in TABLES},
    )


def section(data):
    if not data["deletions"]:
        return (
            "# Чувствительность разности ES к календарному отрезку\n\n"
            f'Расчет остановлен с причиной {data["stop"]}. Зависимые результаты UNKNOWN\n'
        )
    labels = dict(SIGN_CHANGES="направление меняется", SAME_SIGN="направление сохраняется",
                  EQUALITY_AFTER_REMOVAL="возникает равенство",
                  NO_BASELINE_DIRECTION="исходная разность нулевая", UNKNOWN="UNKNOWN")
    scope, main = data["scope"], data["primary"]
    signs = [
        f'| {r["pair"]} | {MARK[r["baseline_sign"]]} | {r["deletions"]} | {r["negative"]} | {r["zero"]} | '
        f'{r["positive"]} | {r["strict_flips"]} |' for r in data["deletions"]
    ]
    volumes = [
        f'| {r["remaining_windows"]} | {r["deletions"]} |' for r in data["remaining"]
    ]
    cover = [
        f'| {r["pair"]} | {r["positive_windows"]} | {r["covered"]} | {r["reused_months"]} | '
        f'{r["max_multiplicity"]} | {r["disjoint"]} |' for r in data["overlap"]
    ]
    stop_note = f'Расчет остановлен с причиной {data["stop"]}. Ниже доступные сравнения\n\n' if data["stop"] else ""
    return f"""# Чувствительность разности ES к календарному отрезку

{stop_note}Для B − H строгая смена знака разности ES95 возникает в {main["strict_flips"]} из {main["deletions"]} вариантов удаления. Равенств {main["zero"]}. В этом опыте {labels[main["status"]]}. Сравниваются собственные хвосты кандидата и контроля. Положительный знак означает большую потерю кандидата

На {scope["months"]} месячных переходах использованы {scope["windows"]} исходных годовых окон. При каждом удалении 12 соседних месяцев исключаются все исходные окна, которые имеют с ними хотя бы один общий месяц. Хвосты заново определяются на оставшихся годовых потерях. Границы исходных окон сохраняются, состояния счета и сделки остаются закрепленными

| Пара | Исходный знак | Удалений | Минус | Ноль | Плюс | Строгих смен |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(signs)}

Строгая смена означает переход к противоположному знаку относительно исходной выборки. Равенства посчитаны отдельно. В начале и конце истории удаление затрагивает меньше исходных окон. Внутри истории исключаются также окна, которые начинаются раньше удаляемого блока и заканчиваются в нем

| Осталось годовых окон | Вариантов удаления |
| ---: | ---: |
{chr(10).join(volumes)}

## Повторное использование месяцев

Охват считается по исходным годовым окнам с положительным интегральным весом. Окно охватывает 12 месяцев, а два окна считаются непересекающимися, если у них нет общего месяца

| Пара | Окон с положительным весом | Разных месяцев | Месяцев в нескольких окнах | Максимум окон на месяц | Максимум непересекающихся окон |
| --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(cover)}

Сверены {data["verified_window_sides"]} оконных потерь на обеих сторонах пар с исходными границами. Для {data["verified_integrated_pairs"]} пар проверено, что взвешенная разность годовых потерь и сумма месячных разностей с подготовленными коэффициентами k воспроизводят исходную разность ES. Положительная поддержка k совпадает с объединением покрытых месяцев

Удаления проверяют чувствительность итогового знака на одной истории разработки. Варианты удаления и использованные окна перекрываются. Число непересекающихся окон описывает охват и само по себе не устанавливает число независимых наблюдений. Устойчивость вклада экспозиции, состава и комиссии по отдельности остается UNKNOWN. Независимое подтверждение UNKNOWN, фактическое исполнение STOP
"""


def write_report(output, data):
    output.mkdir(parents=True, exist_ok=False)
    for name in TABLES:
        rows = data[name]
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=tuple(rows[0]) if rows else ("status",), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows if rows else [{"status": "UNKNOWN"}])
    (output / "summary.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                        encoding="utf-8")
    (output / "section.md").write_text(section(data), encoding="utf-8")


def main(repo, output, root):
    scope = None
    try:
        panel = feed.panel(root)
        raw_scope = panel["scope"]
        if set(raw_scope) != SCOPE_FIELDS or any(type(v) is not int or v < 0 for v in raw_scope.values()):
            raise study.Invalid("SCOPE_SCHEMA")
        scope = raw_scope
        data = build(panel)
    except (ValueError, KeyError, TypeError, ArithmeticError, RuntimeError, OSError) as error:
        reason = error.args[0] if isinstance(error, study.Invalid) else "INPUT_" + type(error).__name__.upper()
        data = dict(scope=scope, status="STOP", stop=reason, execution="STOP",
                    independent_validation="UNKNOWN", decomposition_stability="UNKNOWN",
                    primary={"status": "UNKNOWN"}, **{name: [] for name in TABLES})
    data["base"] = REV
    data["input_manifest_sha256"] = sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    write_report(output, data)
    print(data["status"], len(data["deletions"]))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python -I -B run.py REPO OUT R142_DATA")
    main(*map(Path, sys.argv[1:]))
