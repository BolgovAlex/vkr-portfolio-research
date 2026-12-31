"""Воспроизводимые агрегаты R130 Sol 3 на разрешенных сигналах и кадрах"""

import argparse
import csv
import json
import sys
from pathlib import Path


REVISION = "ae882462a7a5e5ad1d3265aaddb505b2a3477b06"
UNKNOWN = "UNKNOWN"


def _choices(feed, data, modes):
    for day, signal in zip(feed.DAYS, feed.signals(data), strict=True):
        if signal["day"] != day:
            raise ValueError(f"{day}: SIGNAL_OUT_OF_ORDER")
        yield signal, {mode: feed.shares(signal, feed.select(signal, mode)) for mode in modes}


def _check_r129(path, rows):
    """Сверяет самостоятельно полученные подмножества с опубликованным R129"""
    with path.open(encoding="utf-8", newline="") as stream:
        controls = {r["signal"]: r for r in csv.DictReader(stream) if r["delay_sessions"] == "0"}
    for row in rows:
        ref = controls[row["signal"]]
        if row["end"] != ref["next_decision"] or row["shared_session"] != ref["shared_session"]:
            raise ValueError(f"{row['end']}: R129_DIFFERENT_BOUNDARY")
        for field, reference in (
            ("positive", "old_entries"), ("pending", "pending_at_decision"),
            ("elapsed", "plan_elapsed_at_decision"), ("unknown", "unknown_schedule_at_decision"),
            ("shared", "new_on_shared_session"),
        ):
            cap = ref[reference]
            if row[field] > (0 if cap == UNKNOWN else int(cap)):
                raise ValueError(f"{row['end']}: R129_SUBSET_MISMATCH/{field}")
    return dict(
        signals=len(controls), checks=len(rows),
        pending_all_paths=sum(int(row["pending_at_decision"]) for row in controls.values()
                              if row["pending_at_decision"] != UNKNOWN),
        shared_all_paths=sum(int(row["new_on_shared_session"]) for row in controls.values()
                             if row["new_on_shared_session"] != UNKNOWN),
    )


def _day(boundary):
    return boundary["end"] if boundary else UNKNOWN


def section(summary):
    rows = summary["modes"]
    table = [
        "| Набор | Записей к решению | Сумма известна | Срок неизвестен | Права общей сессии | Ожидается при 0 / 1 / 5 сессиях | За правым краем при 0 / 1 / 5 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    coverage = [
        "| Набор | Решений с суммой и планом | Первый пригодный конец | Первый разрыв после него | Самая длинная серия по концам месяцев | Лет с 12 месяцами |",
        "| --- | ---: | --- | --- | --- | ---: |",
    ]
    amounts = [
        "| Набор | Среднее с известным планом, USD | Среднее с неизвестным сроком, USD | Преждевременный учет, б.п. при 0 / 1 / 5 сессиях | Дат изменения суммы при 1 / 5 относительно 0 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for mode in ("V16", "C16"):
        info = rows[mode]
        counts = info["totals"]
        scenarios = info["delay"]
        pending = " / ".join(str(item["pending"]) for item in scenarios.values())
        right_censored = " / ".join(str(item["right_censored"]) for item in scenarios.values())
        total = counts["elapsed"] + counts["pending"] + counts["unknown"]
        table.append(f"| {mode} | {total} | {counts['amount_known']} | {counts['unknown']} | "
                     f"{counts['shared']} | {pending} | {right_censored} |")
        cohort = info["coverage"]["amount_and_plan"]
        span = cohort["longest"]
        longest = f"{span['months']}, {_day(span['first'])} - {_day(span['last'])}" if span else UNKNOWN
        coverage.append(f"| {mode} | {cohort['eligible']} из {cohort['months']} | {_day(cohort['first'])} | "
                        f"{_day(cohort['first_gap_after_first'])} | {longest} | {len(cohort['years_with_12'])} |")
        bp = " / ".join(str(item["paired_mean_premature_bp"] or UNKNOWN) for item in scenarios.values())
        changed = " / ".join(str(scenarios[d]["dates_amount_changed_vs_0"]) for d in ("1", "5"))
        with_plan = info["mean_known_plan_usd"]
        without_term = info["mean_known_amount_unknown_term_usd"]
        amounts.append(f"| {mode} | {with_plan if with_plan is not None else UNKNOWN} | "
                       f"{without_term if without_term is not None else UNKNOWN} | {bp} | {changed} |")
    v, c = rows["V16"], rows["C16"]
    empty_amount = (f"На {v['months_no_amount']} датах V16 и {c['months_no_amount']} датах C16 "
                    "ни одна сумма права к закрытию не установлена")
    return "\n".join([
        "## Плановый разрыв между денежным правом и доступной кассой",
        "",
        f"На {summary['signals']} сигналах США с декабря 1996 года по ноябрь 2021 года проверены "
        "два условных набора. V16 использует исходный ранг. C16 перед ранжированием требует "
        "однозначный CUSIP. Для каждого сигнала заново выделено 100 000 USD. Положительные "
        "целые количества вычислены по условной цене входа, а права рассчитаны на количество "
        "исходных акций после этого закрытия. Сумма права, подтвержденного до разрыва единиц или "
        "до выбытия, сохраняется. В день входа новый покупатель права не получает",
        "",
        f"Требование CUSIP изменило исходный набор на {summary['dates_selected_composition_changed']} "
        f"датах. V16 дал {v['totals']['selected']} выбранных строк и {v['totals']['missing']} "
        f"неизвестных количеств, C16 дал {c['totals']['selected']} и {c['totals']['missing']}. "
        f"После расчета лотов число дат с разным составом или количеством положительных позиций "
        f"равно {summary['dates_positive_positions_or_quantities_changed']} из {summary['signals']}",
        "",
        *table,
        "",
        "Плановая сессия - первая сессия XNYS не раньше даты срока. Ее сдвигают на 0, 1 или 5 "
        "торговых сессий. К закрытию следующего решения учитываются права, уже возникшие к этому "
        "закрытию. Достигнутый по плану срок исключается из расчета преждевременной суммы на конец "
        "дня. Права первой общей сессии учитываются отдельно у прежнего держателя",
        "",
        *coverage,
        "",
        "Пригодная дата в таблице содержит хотя бы одно право с известной суммой и определимым "
        "планом относительно конца месяца. Этот критерий допускает частичное покрытие. "
        "Календарные годы считаются по датам окончания и содержат по 12 пригодных месяцев. "
        f"Путей с неполной историей, единицей или условиями {v['totals']['unresolved']} у V16 "
        f"и {c['totals']['unresolved']} у C16. {empty_amount}. "
        f"Число записей с неизвестной суммой равно {v['totals']['amount_unknown']} у V16 "
        f"и {c['totals']['amount_unknown']} у C16. Отсутствие записи о праве или "
        "неизвестное количество оставляют соответствующую часть денег неопределенной",
        "",
        f"Денежное сравнение берет {summary['paired_monetary_signals']} общих дат с хотя бы одной "
        "суммой и определимым планом в обоих наборах. Для каждой даты известная сумма еще "
        "ожидаемых по графику прав делится на 100 000 USD. В таблице приведено среднее этих долей "
        "в базисных пунктах. Один базисный пункт соответствует 10 USD этой условной базы. "
        "Известные суммы с неустановленным сроком показаны отдельно и в эту долю не входят. "
        "Даты изменения известной суммы посчитаны на всей сетке из отдельных месячных проверок",
        "",
        *amounts,
        "",
        f"Для V16 сдвиг на одну сессию впервые меняет известную сумму для сигнала "
        f"{v['delay']['1']['first_signal_amount_changed_vs_0'] or UNKNOWN}, сдвиг на пять "
        f"сессий - для {v['delay']['5']['first_signal_amount_changed_vs_0'] or UNKNOWN}. "
        f"Сверка с прежним календарем дает {summary['baseline_r129']['pending_all_paths']} "
        "ожидаемых прав на всех путях S04 при нулевой задержке. Здесь учитываются только "
        "положительные количества из заранее заданных наборов. Каждое месячное значение "
        "относится к собственной условной позиции. Фактическое поступление и расходуемость "
        "денег остаются UNKNOWN, подача STOP",
        "",
    ])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args(argv)
    hq = args.repo.resolve() / "research/hq_reviews"
    if hq != Path(__file__).resolve().parents[3]:
        parser.error("Нужен корень той же рабочей копии")
    sys.path.insert(0, str(hq))
    from r130 import feed
    from r130.results.sol_3.api import SessionCalendar
    from r130.results.sol_3.audit import MODES, collect, summarize

    sessions = SessionCalendar(feed.sessions(feed.END))
    rows, values = collect(_choices(feed, args.data, MODES), feed.accounts(args.data), sessions)
    summary = summarize(rows, values)
    summary["baseline_r129"] = _check_r129(hq / "r129/results/sol_3/output/cohorts.csv", rows)
    summary["revision"] = REVISION
    summary["sources"] = ["r130.feed.signals", "r130.feed.accounts", "r130.feed.sessions"]
    args.output.mkdir(parents=True)
    with (args.output / "calendar.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (args.output / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
