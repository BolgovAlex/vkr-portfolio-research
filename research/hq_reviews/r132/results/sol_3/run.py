"""Контроль денежных месяцев и отдельных условных количеств R132"""

import argparse
import csv
import json
import sys
from pathlib import Path


REVISION = "a04954ea33760c355d9052e21ffa094844bcd534"
R131 = "f2266043dcfbf99beb201f0e2f02cfe438b004a5"
UNKNOWN = "UNKNOWN"


def _csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _control(path):
    with path.open(newline="", encoding="utf-8") as file:
        expected = {}
        for line in csv.DictReader(file):
            key = line["day"], line["book"]
            if key in expected:
                raise ValueError("R131_DUPLICATE_CONTROL")
            expected[key] = line
    return expected


def _cash(feed, root, audit):
    fixed, block = [], set()
    try:
        fixed, block = audit.freeze_cash(feed, root)
        return audit.read_cash(feed, root, fixed, block)
    except (ValueError, OSError) as exc:
        why = audit.reason(exc)
        return ([
            dict.fromkeys(audit.CASH_FIELDS, UNKNOWN) | dict(
                day=day, end=end, long_block=day in block, status="STOP", reason=why,
            ) for _, day, end, _ in fixed
        ], [], [dict(day=None, stage="CASH_FEED", reason=why)])


def _rights(feed, root, audit, sessions, control):
    rows, errors, seen = [], [], set()
    try:
        for row in audit.late_rows(feed, root, sessions, control):
            key = row["day"], row["book"], row["bp"]
            if key in seen:
                raise ValueError("DUPLICATE_SIZE_CASE")
            seen.add(key)
            rows.append(row)
            if row["reason"]:
                errors.append({k: row[k] for k in ("day", "book", "bp", "reason")})
    except (ValueError, OSError) as exc:
        errors.append(dict(day=None, stage="SIZE_OR_ACCOUNT_FEED", reason=audit.reason(exc)))
    begin = feed.DAYS.index(feed.LATE)
    by_key = {(r["day"], r["book"], r["bp"]): r for r in rows}
    complete = []
    for day, end in zip(feed.DAYS[begin:], feed.CALENDAR[begin + 1:], strict=True):
        for book in feed.BOOKS:
            for bp in feed.BPS:
                if (case := by_key.get((day, book, bp))) is None:
                    case = dict.fromkeys(audit.SLICE_FIELDS, UNKNOWN) | dict(
                        day=day, end=end, book=book, bp=bp, status="STOP", reason="MISSING_PREPARED_CASE",
                    )
                complete.append(case)
    return complete, errors


def _fmt(value):
    return str(value).replace(".", ",") if value is not None else UNKNOWN


def _rates(rights, bps):
    fields = (
        "compared", "positive", "missing", "positive_to_zero", "reduced_positive",
        "pending", "unresolved", "shared", "common_evaluated", "retained_pending_amount_changed",
        "slices_with_retained_disagreement",
    )
    return {
        str(bp): {k: sum(books["all"][str(bp)][k] for books in rights.values()) for k in fields}
        for bp in bps
    }


def section(data):
    cash, rights = data["cash"], data["rights"]
    table = [
        "| Период | Подстановка | Месяцев | Средняя разность с деньгами, б.п. | Плюс / минус / ноль | Доли плюса / минуса, % |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for key, name in (("all", "Все денежные"), ("long_block", "Непрерывный блок")):
        for scenario, label in (("flat", "Пропуски 0"), ("exit_loss", "Пропущенные уходы -100%"),
                                ("exact", "Только полные месяцы")):
            row = cash[key]["scenarios"][scenario]
            table.append(f"| {name} | {label} | {row['n']} | {_fmt(row['mean_bp'])} | "
                         f"{row['positive']} / {row['negative']} / {row['zero']} | "
                         f"{_fmt(row['positive_share_pct'])} / {_fmt(row['negative_share_pct'])} |")
    all_cash, long = cash["all"], cash["long_block"]
    membership = [
        "| Период | Неизвестная доля капитала, % | Остались | Ушли | Связь неизвестна |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for label, scope in (("Все денежные", all_cash), ("Непрерывный блок", long)):
        per = [_fmt(scope["membership"][k]["unknown_mean_capital_pct"])
               for k in ("stayed", "left", "unknown_link")]
        membership.append(f"| {label} | {_fmt(scope['unknown_mean_capital_pct'])} | "
                          f"{per[0]} | {per[1]} | {per[2]} |")
    sizing = [
        "| Книга | Положительных при 0 / 100 б.п. | Меньше, но положительные при 100 б.п. | Права в ожидании при 0 / 100 | Неразрешенных путей при 0 / 100 | Прав общей сессии при 0 / 100 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book in ("H", "B", "M", "E"):
        zero, top = (rights[book]["all"][b] for b in ("0", "100"))
        sizing.append(f"| {book} | {zero['positive']} / {top['positive']} | {top['reduced_positive']} | "
                      f"{zero['pending']} / {top['pending']} | {zero['unresolved']} / {top['unresolved']} | "
                      f"{zero['shared']} / {top['shared']} |")
    flat = sum(rights[book]["FLAT"]["0"]["slices"] for book in rights)
    strict = sum(rights[book]["STRICT"]["0"]["slices"] for book in rights)
    rates = [
        "| Ставка, б.п. | Меньше, но положительные | Переходы к нулю | В ожидании | Изменился известный размер ожидаемого права |",
        "| ---: | ---: | ---: | ---: | ---: |",
    ]
    for bp in sorted(data["rates"], key=int):
        r = data["rates"][bp]
        rates.append(f"| {bp} | {r['reduced_positive']} | {r['positive_to_zero']} | {r['pending']} | "
                     f"{r['retained_pending_amount_changed']} |")
    top = data["rates"]["100"]
    top_strict = sum(rights[book]["STRICT"]["100"]["retained_pending_amount_changed"] for book in rights)
    top_flat = sum(rights[book]["FLAT"]["100"]["retained_pending_amount_changed"] for book in rights)
    return "\n".join([
        "## Денежные месяцы и календарь старых прав",
        "",
        f"Из 300 сигналов {all_cash['signals']} остались в деньгах по правилу допуска. "
        f"Непрерывный блок из {long['signals']} месяцев начинается с сигнала {long['first']} "
        f"и заканчивается оценкой {long['end']}. Контроль использует все метки состава на сигнале "
        "и равные доли до 80% капитала с пределом 10% на метку. Сопоставление проводится с "
        "нулевым изменением денег в каждом отдельном месяце",
        "",
        f"Наблюдаемые исходы покрывают {_fmt(all_cash['coverage_pct'])}% назначенных акционных "
        f"долей во всей группе и {_fmt(long['coverage_pct'])}% в непрерывном блоке. "
        f"Полных месяцев {all_cash['statuses'].get('FULL', 0)}, частичных "
        f"{all_cash['statuses'].get('PARTIAL', 0)}, без результата {all_cash['statuses'].get('NO_OUTCOME', 0)}. "
        "Таблица показывает доли всего исходного капитала в среднем на месяц. Столбцы округлены отдельно. "
        "Изменение состава определяется по метке. Оно не подтверждает прекращение торгов выпуском",
        "",
        *membership,
        "",
        *table,
        "",
        f"Полная потеря по пропущенным ушедшим меткам сдвигает среднюю разность на "
        f"{_fmt(all_cash['scenario_difference_bp'])} б.п. и меняет знак в "
        f"{all_cash['scenario_sign_changed']} месяцах во всей группе. "
        f"В непрерывном блоке сдвиг {_fmt(long['scenario_difference_bp'])} б.п., смен знака "
        f"{long['scenario_sign_changed']}. Строгое сравнение с деньгами на всех этих датах остается "
        "UNKNOWN из-за неполных исходов. Частоты относятся к числу месяцев в каждой строке таблицы",
        "",
        f"На {data['late_signals']} поздних датах отдельно рассчитаны целые количества "
        "из сохраненных целей и входящего капитала четырех политик. Ставки 0, 1, 5, 10, 25, 50 и "
        "100 б.п. относятся к цене покупки на сторону. Для каждой ставки в таблицах разделены "
        f"{strict} срезов политики на состоянии STRICT и {flat} срезов на состоянии FLAT. "
        "Последние зависят от предыдущих подстановок R131. Права проверены при положительном "
        "количестве и на первой общей сессии. Правый край 31.12.2021 не дает общей сессии",
        "",
        *sizing,
        "",
        f"На каждой ставке проверяется {data['rates']['0']['compared']} срезов четырех политик. "
        f"У общей сессии знаменатель {top['common_evaluated']} среза. "
        "В следующей таблице число сокращенных положительных количеств сопоставляется с "
        f"{data['rates']['0']['positive']} положительными позициями при нулевой ставке. "
        f"У сохранившихся позиций смен статуса срока {data['grid']['retained_status_changed']} по всей сетке",
        "",
        *rates,
        "",
        f"При 100 б.п. изменился известный размер {top['retained_pending_amount_changed']} "
        f"из {top['pending']} ожидаемых прав. Изменения относятся к {top_strict} записям STRICT и "
        f"{top_flat} записям FLAT. "
        "Фактические выплаты, расходуемость и рыночное исполнение UNKNOWN. Подача STOP",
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
    from r129.results.sol_3.api import SessionCalendar
    from r132 import feed
    from r132.results.sol_3 import audit

    cash, values, cash_errors = _cash(feed, args.data, audit)
    sessions = SessionCalendar(feed.sessions(feed.END))
    control = _control(hq / "r131/acceptance/output/positions.csv")
    rights, errors = _rights(feed, args.data, audit, sessions, control)
    summarized_rights = audit.rights_summary(rights, feed.BOOKS, feed.BPS)
    summary = dict(
        revision=REVISION, accepted_R131=R131, late_signals=len(feed.DAYS) - feed.DAYS.index(feed.LATE),
        cash=audit.cash_summary(cash, values), rights=summarized_rights, rates=_rates(summarized_rights, feed.BPS),
        grid=dict(
            rows=len(rights),
            zero_control_matches=sum(r["control"] == "MATCH" for r in rights),
            stopped=sum(r["status"] == "STOP" or r["comparison"] == "STOP" for r in rights),
            compared=sum(r["comparison"] == "OK" for r in rights),
            lost_accrued=sum(r["lost_accrued"] for r in rights if isinstance(r["lost_accrued"], int)),
            retained_status_changed=sum(r["retained_status_changed"] for r in rights
                                        if isinstance(r["retained_status_changed"], int)),
        ),
        actual_receipt=UNKNOWN, spendable=UNKNOWN, execution="STOP", errors=[*cash_errors, *errors],
    )
    args.output.mkdir(parents=True)
    _csv(args.output / "cash_months.csv", audit.CASH_FIELDS, cash)
    _csv(args.output / "orders.csv", audit.ORDER_FIELDS, rights)
    _csv(args.output / "rights.csv", audit.SLICE_FIELDS, rights)
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (args.output / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
