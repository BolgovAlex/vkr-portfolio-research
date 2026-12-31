"""Вывод только агрегатов по разрешенным срезам счета S04"""

import argparse
import csv
import json
import sys
from pathlib import Path


REVISION = "be3b54e991d77e6876cff22e77fade0d3c7e0a49"


def _csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def section(summary, cohorts):
    totals = summary["totals"]
    cases = summary["scenarios"]
    base, one, five = (cases[k] for k in ("0", "1", "5"))
    latest = {r["delay_sessions"]: r for r in cohorts if r["next_decision"] == summary["right_edge"]}
    table = [
        "| Дополнительные сессии | Плановая сессия прошла | Еще ожидается | Срок неизвестен | Сумма сессий ожидания по правам |",
        "| ---: | ---: | ---: | ---: | ---: |",
    ]
    for delay, case in cases.items():
        table.append(
            f"| {delay} | {case['plan_elapsed_at_decision']} | {case['pending_at_decision']} | "
            f"{case['unknown_schedule_at_decision']} | {case['right_sessions']} |"
        )
    pending = {d: {} for d in (0, 5)}
    for row in cohorts:
        delay = row["delay_sessions"]
        if delay in pending and isinstance(row["pending_at_decision"], int):
            pending[delay][row["next_decision"]] = row["pending_at_decision"]
    example = max(pending[0], key=lambda d: pending[5][d] - pending[0][d], default=None)
    example_text = (
        f"На {example} дополнительная задержка в пять сессий увеличивает число ожидаемых требований "
        f"с {pending[0][example]} до {pending[5][example]}. "
        if example is not None else ""
    )
    medians = [cases[d]["median_known_pending_usd_per_initial_share"] or "UNKNOWN" for d in ("0", "1", "5")]
    return "\n".join([
        "## Плановые сроки прав и доступность денег на следующем решении",
        "",
        f"По условному номинальному пути S04 проверено {summary['signals']} месячных границ США от "
        f"{summary['first_signal']} до {summary['right_edge']}. Вход старого держателя установлен "
        f"на {summary['months_with_old_entry']} стартах, начиная с {summary['first_observed_signal']}. "
        f"Для {summary['months_without_old_entry']} стартов календарь прав остается UNKNOWN. "
        f"На {totals['paths']} отдельных путях разобрано {totals['claims']} записей о денежных "
        f"требованиях прежнего держателя, включая спорные. Сумма установлена для "
        f"{totals['known_amount']} записей, точная дата срока для {totals['known_payable_date']}. "
        f"Срок за границей окна у {totals['payable_outside_window']} записей, дата неизвестна "
        f"у {totals['unknown_payable_date']}",
        "",
        "Единица расчета - одна акция сразу после закрытия входа. На дату права количество "
        "подтверждается цепочкой прежнего выпуска с учетом дроблений. Пропущенная ожидаемая сессия "
        "разрывает цепочку количества. Подтвержденное до разрыва требование сохраняется. "
        "Если дата выплаты приходится на выходной, первая сессия не раньше срока и следующее "
        "открытие строго после срока совпадают. Если это торговая дата, открытие строго после "
        "срока наступает позднее. Для сценария задержки на 1 или 5 сессий сдвигается первая из "
        "этих двух дат. На сессии условного платежа требование снимается из планового остатка "
        "на конец дня",
        "",
        f"К следующему решению относятся {base['accrued_by_decision']} записей о правах текущего "
        "месяца. Таблица считает их статус на закрытии этой даты. Последний столбец суммирует "
        "число сессий ожидания по всем требованиям с определенным планом, включая права общей сессии "
        "и известные сроки за границей окна. Одна сессия может учитываться по нескольким требованиям",
        "",
        *table,
        "",
        f"Даже без задержки на {base['cohorts_with_pending_at_decision']} решениях ожидается хотя "
        "бы одно требование текущего месяца. Задержки на 1 и 5 сессий прибавляют "
        f"{one['pending_at_decision'] - base['pending_at_decision']} и "
        f"{five['pending_at_decision'] - base['pending_at_decision']} ожидаемых требований. "
        "Сессий ожидания строго после следующего "
        f"решения по уже возникшим к нему правам {base['right_sessions_after_decision']}, "
        f"{one['right_sessions_after_decision']} и {five['right_sessions_after_decision']}. "
        f"В первой общей сессии после решения возникло еще {base['new_on_shared_session']} "
        f"требований старого держателя. На закрытии этой сессии еще ожидаются "
        f"{base['new_on_shared_pending']}, {one['new_on_shared_pending']} и "
        f"{five['new_on_shared_pending']} из них. Новый покупатель на этом закрытии права "
        "не получает. По правам более ранних месяцев календарь насчитывает "
        f"{base['earlier_cohort_decision_overlaps']}, {one['earlier_cohort_decision_overlaps']} "
        f"и {five['earlier_cohort_decision_overlaps']} случаев, когда право еще ожидается "
        "на одном из следующих месячных решений. Одно право может пересечь несколько решений",
        "",
        example_text
        + "Если зачесть ожидаемое право как свободные деньги, избыточная доступная сумма на "
        "одну начальную акцию равна известной сумме этого права. Медиана такой ошибки среди "
        f"ожидаемых на решении прав с известной суммой составляет {medians[0]}, {medians[1]} и "
        f"{medians[2]} USD для трех сроков. В базовом варианте известна сумма "
        f"{base['pending_known_amount_at_decision']} из {base['pending_at_decision']} ожидаемых "
        "прав. Суммы разных условных позиций нельзя складывать как деньги одного счета",
        "",
        f"На закрытии {summary['right_edge']} остаются {base['right_censored']}, "
        f"{one['right_censored']} и {five['right_censored']} требований с плановой сессией за "
        f"правым краем. Общая сессия после этой даты имеет статус {latest[0]['shared_session']}. "
        "Фактическое поступление и доступность для новых покупок остаются UNKNOWN. "
        "Результат характеризует сроки условных требований на данных разработки S04",
        "",
    ])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args(argv)
    hq = args.repo.resolve() / "research/hq_reviews"
    if hq != Path(__file__).resolve().parents[3]:
        parser.error("Нужен корень той же рабочей копии")
    sys.path.insert(0, str(hq))
    from r129 import feed
    from r129.results.sol_3.audit import analyze

    result = analyze(feed.accounts(args.data), feed.CALENDAR, feed.sessions(feed.END))
    summary = result["summary"]
    summary["revision"] = REVISION
    summary["source"] = "r129.feed.accounts"
    args.out.mkdir(parents=True)
    _csv(args.out / "cohorts.csv", result["cohorts"])
    _csv(args.out / "calendar.csv", result["timeline"])
    (args.out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (args.out / "section.md").write_text(section(summary, result["cohorts"]), encoding="utf-8")


if __name__ == "__main__":
    main()
