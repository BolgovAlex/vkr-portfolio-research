"""Детерминированная выдача Sol 2 из проекций R89"""

from collections import Counter
import csv
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from replay import AFTER_CLOSE, Evaluator, Refusal
from study import OUTCOME_PATH, SOURCE, YEARS, load_forecast_plan, run_full


AUTHOR_TESTS = 14


def decimal_text(value):
    return format(value, ".12f")


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: decimal_text(value) if isinstance(value, Fraction) else value
                             for key, value in row.items()})


def probes(plans, forecasts):
    records = []

    def forbidden(*key):
        raise AssertionError(f"Исход запрошен раньше срока {key}")

    for year, plan in plans.items():
        initial = plan.trading[0]
        rows = forecasts[year, initial]
        other = next(y for y in YEARS if y != year)
        foreign = forecasts[other, plans[other].trading[0]]
        for name, day, phase, batch in (
            ("EARLY_PHASE", initial, "BEFORE_CLOSE", rows),
            ("SKIPPED_DATE", plan.trading[1], AFTER_CLOSE, rows),
            ("MISSING_PAIR", initial, AFTER_CLOSE, rows[:-1]),
            ("DUPLICATE_PAIR", initial, AFTER_CLOSE, [rows[0], rows[0], *rows[2:]]),
            ("FOREIGN_YEAR", initial, AFTER_CLOSE, foreign),
        ):
            evaluator = Evaluator(plan)
            try:
                evaluator.advance(day, phase, lambda *_: batch, forbidden)
            except Refusal as error:
                records.append(dict(year=year, signal=initial, probe=name, attempted_date=day,
                                    status=error.status, key=error.issue["key"], reason=error.issue["reason"],
                                    closed_after=evaluator.closed))
            else:
                raise AssertionError(f"Проба {name} принята")
        evaluator = Evaluator(plan)
        due = plan.periods[0].exit
        for day in plan.trading[:plan.trading.index(due)]:
            evaluator.advance(day, AFTER_CLOSE, lambda *key: forecasts[key], forbidden)
        try:
            evaluator.advance(due, "BEFORE_CLOSE", forbidden, forbidden)
        except Refusal as error:
            records.append(dict(year=year, signal=initial, probe="BEFORE_DUE_CLOSE", attempted_date=due,
                                status=error.status, key=error.issue["key"], reason=error.issue["reason"],
                                closed_after=evaluator.closed))
        else:
            raise AssertionError("Исход раскрыт до закрытия")
    return sorted(records, key=lambda row: (row["year"], row["signal"], row["probe"]))


def summarize(result):
    counts = dict(sorted(Counter(row["status"] for row in result["timing"]).items()))
    signs = [row for row in result["timing"] if row["status"] in ("STRICT_FLIP", "ZERO_BOUNDARY")]
    unknown_rows = [row for row in result["gaps"] if row["status"] == "UNKNOWN"]
    return dict(
        signals=len(result["timeline"]),
        daily_closes=len(result["daily"]),
        forecasts=sum(row["forecast_pairs"] for row in result["timeline"]),
        complete_horizon_dates=len(result["date_scores"]),
        known=sum(row["known"] for row in result["timeline"]),
        unknown=len(unknown_rows),
        no_horizon=sum(row["no_horizon"] for row in result["timeline"]),
        status_counts=counts,
        strict_sign_changes=signs,
        premature_first_scores=[row for row in result["timing"] if row["status"] == "FIRST_EVALUATION_EARLY"],
        affected_signals=len(signs) + counts.get("FIRST_EVALUATION_EARLY", 0),
        metrics=result["metrics"],
        exact_all_delta=str(result["metrics"]["ALL"]["delta"]),
        evaluated_policy_return="UNKNOWN", market_run="NOT_GRANTED", market_calls=0, optimizer_calls=0,
    )


def chapter(result, summary, test_count):
    metrics = result["metrics"]
    totals = metrics["ALL"]
    flip = next(row for row in result["timing"] if row["signal"] == "2021-06-30")
    flip_back = next(row for row in result["timing"] if row["signal"] == "2021-07-30")
    first = next(row for row in summary["premature_first_scores"] if row["year"] == "2019")

    def pct(value):
        return format(100 * value, ".3f").replace(".", ",") + "%"

    def dec(value):
        return format(value, ".9f").replace(".", ",")

    forecast_count = f"{summary['forecasts']:,}".replace(",", " ")
    evaluated_count = f"{summary['known']:,}".replace(",", " ")
    text = [
        "## Срок оценки прогноза выбора акции из пары",
        "",
        f"На {summary['signals']} сигналах трех отдельных календарей разработки США выпущено "
        f"{forecast_count} парных прогнозов. У {summary['complete_horizon_dates']} интервалов "
        "входом служит первое закрытие после сигнала, выходом - первое закрытие после следующего "
        f"сигнала того же старта. На этих интервалах получена оценка для {evaluated_count} пар. "
        f"Еще {summary['unknown']} пар остались неизвестными. У {summary['no_horizon']} прогнозов на трех "
        "последних сигналах нет полного горизонта. Граница календаря 2020 года - 30.12.2020",
        "",
        "На сигнале известны вероятность $p$ и дата выхода. Исход открывается после этого закрытия. "
        "Для выигрыша первого выпуска ошибка Брайера равна $(1-p)^2$, для выигрыша второго - $p^2$. "
        "При ничьей берется полусумма, правильность направления при любой ничьей равна 0,5. "
        "Основная разность ошибок - $B-H$. Сначала усредняются известные пары каждого интервала, "
        "затем равновесно усредняются закрытые интервалы с наблюдениями",
        "",
        "| Год | Известные пары | Неизвестные пары | Брайер H | Брайер B | B-H | Верные H | Верные B |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key in (*YEARS, "ALL"):
        row = metrics[key]
        text.append(
            f"| {'Все годы' if key == 'ALL' else key} | {row['known']} | {row['unknown']} | "
            f"{dec(row['h_brier'])} | {dec(row['b_brier'])} | {dec(row['delta'])} | "
            f"{pct(row['h_direction'])} | {pct(row['b_direction'])} |"
        )
    text.extend([
        "",
        f"На доступных исходах у H меньше ошибка Брайера, у B выше доля верных направлений. "
        f"При равном весе пар разность B-H составляет {dec(totals['delta_pair'])}, "
        f"на полных датах ({totals['full_dates']}) {dec(totals['delta_full'])}. "
        "При исключении смены состава 31.08.2021 разность при равных датах составляет "
        f"{dec(metrics['ALL_WITHOUT_2021_08_31']['delta'])}",
        "",
        "### Что меняет ранний зачет",
        "",
        f"В ретроспективной проверке результат предыдущего интервала зачтен уже на следующем сигнале, "
        f"до наступления даты выхода. Такой зачет меняет вывод на {summary['affected_signals']} из "
        f"{summary['signals']} сигналов. В трех случаях первая оценка возникает преждевременно. "
        "В двух меняется строгий знак. Все расчеты раннего зачета используют уже раскрытые интервалы",
        "",
        "| Сигнал | Разрешено после закрытия | Досрочный зачет | Ближайшее раскрытие |",
        "| --- | ---: | ---: | --- |",
        f"| {first['signal']} | UNKNOWN | {dec(first['early_delta'])} | {first['earliest_after']} |",
        f"| {flip['signal']} | {dec(flip['actual_delta'])} | {dec(flip['early_delta'])} | {flip['earliest_after']} |",
        f"| {flip_back['signal']} | {dec(flip_back['actual_delta'])} | {dec(flip_back['early_delta'])} | {flip_back['earliest_after']} |",
        "",
        "На сигнале 30.06.2021 известные к тому закрытию даты дают положительную разность в пользу H. "
        "Ранний зачет интервала с выходом 01.07.2021 дал бы отрицательную разность в пользу B. "
        "На сигнале 30.07.2021 направление ошибки обратное. Поэтому оценку преимущества, "
        "доступную к решению, следует строить по закрытиям выходов",
        "",
        f"Воспроизведение сохраняет промежуточный снимок каждого года и продолжает с него. "
        f"Проверки охватывают преждевременный вызов, пропуск, повтор, чужой год и неизменность "
        f"состояния при недоступном будущем. Пройдено {test_count} авторских тестов",
        "",
        "Результат относится к доступным исходам на данных разработки. Пары одной даты зависимы, "
        "а преимущество по доходности стратегии остается UNKNOWN. "
        "[Прогнозы](../../../shared/forecasts.csv), [исходы](../../../shared/outcomes.csv), "
        "[план и формулы](../../../PLAN.md)",
    ])
    return "\n".join(text) + "\n"


def reproduce(root, output):
    result = run_full(root)
    plans, forecasts = load_forecast_plan(root)
    checks = probes(plans, forecasts)
    summary = summarize(result)
    output.mkdir(parents=True, exist_ok=False)
    for name in ("timeline", "daily", "date_scores", "last_signals", "timing", "gaps"):
        write_csv(output / f"{name}.csv", result[name])
    write_csv(output / "checks.csv", checks)
    summary_file = dict(source_sha=SOURCE, inputs_sha256=result["hashes"], author_tests=AUTHOR_TESTS, **summary,
                        refusal_probes=dict(sorted(Counter(row["status"] for row in checks).items())))
    checkpoints = dict(source_sha=SOURCE, outcome_sha256=result["hashes"][OUTCOME_PATH.as_posix()],
                       years=result["checkpoints"])
    for name, payload in (("summary", summary_file), ("checkpoints", checkpoints)):
        (output / f"{name}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False,
                                                        default=decimal_text) + "\n", encoding="utf-8")
    (output / "section.md").write_text(chapter(result, summary, AUTHOR_TESTS), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python3.13 -I -B run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    try:
        reproduce(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    except Refusal as error:
        print(json.dumps(dict(status=error.status, issues=[error.issue]), ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1) from error
