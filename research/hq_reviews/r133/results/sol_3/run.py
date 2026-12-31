"""Публичные агрегаты и три примера прав старого держателя"""

import argparse
import csv
import json
import re
import sys
from pathlib import Path


REVISION = "74fb54e6d988e543b390e061de7fc48b30609eb8"
R132 = "591b5ee07cdf38541e6d7013c1f225281926d2a1"
UNKNOWN = "UNKNOWN"


def _reason(error):
    detail = str(error).rsplit(":", 1)[-1].strip()
    return detail if re.fullmatch(r"[A-Z][A-Z_]{4,60}", detail) else "INVALID_CONTRACT_INPUT"


def _control(path):
    result = {}
    with path.open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            key = row["day"], row["book"]
            if key in result:
                raise ValueError("R131_DUPLICATE_CONTROL")
            result[key] = row
    return result


def _csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _collect(feed, root, audit, control):
    start = feed.DAYS.index(feed.LATE)
    expected = dict(zip(feed.DAYS[start:], feed.CALENDAR[start + 1:], strict=True))
    rows, errors = {}, []
    try:
        for job, orders, signal, frame, following, sizes in feed.cuts(root, first=feed.LATE, through=feed.LAST):
            day, end = job["day"], job["end"]
            if expected.get(day) != end:
                raise ValueError("CUT_OUTSIDE_EXPECTED_RANGE")
            for book in feed.BOOKS:
                if (day, book) in rows:
                    raise ValueError("DUPLICATE_BOOK_DAY")
                try:
                    row = audit.make_row(job, book, orders[book], signal, sizes[book], frame,
                                         following, control.get((day, book)))
                except ValueError as exc:
                    reason = _reason(exc)
                    row = audit.stopped(day, end, book, reason)
                    row["prior"] = orders[book]["prior"]
                    q = sizes[book]["quantities"]
                    if q.keys() == signal["members"].keys() and all(
                        v is None or type(v) is int and v >= 0 for v in q.values()
                    ):
                        row["positive"] = sum(v is not None and v > 0 for v in q.values())
                        row["missing"] = sum(v is None for v in q.values())
                    errors.append(dict(day=day, book=book, reason=reason))
                rows[day, book] = row
    except (ValueError, OSError) as exc:
        errors.append(dict(day=None, book=None, reason=f"FEED/{_reason(exc)}"))
    result = []
    for day, end in expected.items():
        for book in feed.BOOKS:
            row = rows.get((day, book))
            if row is None:
                row = audit.stopped(day, end, book, "MISSING_PREPARED_CUT")
                errors.append(dict(day=day, book=book, reason=row["reason"]))
            result.append(row)
    return result, errors


def section(data):
    t = data["total"]
    table = [
        "| Книга | Срезов с правами | В ожидании к закрытию | Неизвестный срок к закрытию | Новых прав на общей сессии | Полная цена и пробел в календаре |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book in ("H", "B", "M", "E"):
        r = data["books"][book]
        table.append(f"| {book} | {r['slices_with_records']} из {r['slices']} | {r['pending']} | "
                     f"{r['unknown']} | {r['shared']} | {r['price_complete_incomplete_visible']} |")
    cases = [
        "| Сигнал и политика | Первая сессия покупки | Целей / положительных / неизвестных | Закрытие месяца | Право в ожидании / срок неизвестен | Сумма неизвестна | Новых на общей сессии |",
        "| --- | --- | ---: | --- | ---: | ---: | --- |",
    ]
    for row in data["examples"]:
        cases.append(f"| {row['day']} {row['book']} | {row['entry_session']} | "
                     f"{row['targets']} / {row['positive']} / {row['missing']} | {row['end']} | "
                     f"{row['pending']} / {row['unknown']} | {row['close_amount_unknown']} | "
                     f"{row['shared']} на {row['shared_session']} |")
    m, first, h = data["examples"]
    return "\n".join([
        "## Цена входа, срок денежного требования и доступность кассы",
        "",
        f"На {t['slices']} отдельных срезах четырех политик сохранены {t['positive']} положительных "
        f"целых количеств и {t['missing']} неизвестных количеств. Срезы строятся из сохраненных целей "
        "и условной цены первой сессии после сигнала. Целое количество относится к условному "
        "входу на закрытии этой сессии. Права самого дня входа учитываются за прежним держателем",
        "",
        f"К закрытию месяца число денежных записей составляет {t['close_records']}. У {t['pending']} "
        f"ожидаемых прав на {t['slices_pending_to_close']} срезах плановая сессия еще впереди. "
        f"Срок неизвестен у {t['unknown']} записей. Сумма неизвестна у "
        f"{t['close_amount_unknown']} записей, в том числе у {t['close_amount_unknown_term_known']} "
        "с известной плановой сессией",
        "",
        f"На первых общих сессиях после закрытия возникло еще {t['shared']} прав. "
        f"Из них {t['shared_amount_known']} с известной суммой, у {t['shared_term_unknown']} "
        f"записей срок UNKNOWN. Общая сессия доступна в {t['shared_observed']} срезах. Последняя "
        f"наблюдаемая общая дата {data['last_observed_shared'] or UNKNOWN}, после 31.12.2021 "
        f"общая сессия остается UNKNOWN у {t['shared_censored']} заключительных срезов",
        "",
        *table,
        "",
        f"Полная входная цена есть у {t['price_complete']} срезов. На "
        f"{t['price_complete_incomplete_visible']} из них обнаружен пробел в видимом календаре "
        f"прав. С учетом правого края неопределенность календаря сохраняется у "
        f"{t['price_complete_uncertain_calendar']} из этих срезов. Всего у "
        f"{t['slices_unknown_amount_or_term']} срезов неизвестны сумма или срок хотя бы одной записи. "
        f"В наблюдаемой части у {t['without_records_visible']} срезов не найдено денежного требования. "
        f"У {t['without_records_and_gaps']} из них также есть пробел количества, пути, условий "
        "или общей сессии. Остальные срезы этой группы имеют статус отсутствия записи "
        "в наблюдаемом окне, полнота событий UNKNOWN",
        "",
        "### Три среза для защиты",
        "",
        *cases,
        "",
        f"У M на {m['day']} количество положительно по всем {m['positive']} целям, "
        f"к закрытию еще ожидаются {m['pending']} права. У H на {first['day']} "
        f"не установлена входная цена или единица для {first['missing']} целей. "
        f"У H на {h['day']} известна цена по всем {h['positive']} положительным количествам. "
        f"Число требований к закрытию с неизвестным сроком равно {h['unknown']}, с неизвестной "
        f"суммой - {h['close_amount_unknown']}. Это три заранее выбранных случая, "
        "покрытие всего набора отражают отдельные знаменатели выше",
        "",
        "**Вопрос комиссии**",
        "",
        "Если у M известны все количества и плановая дата выплаты уже наступила, можно ли использовать сумму для покупок?",
        "",
        f"У M на {m['day']} наблюдаются {m['positive']} арифметических количеств и "
        f"{m['pending']} ожидаемых прав к {m['end']}. Наступил плановый срок у {m['elapsed']} права. "
        "Плановая дата определяет очередь "
        "требований. Для доступных денег нужно подтверждение поступления на счет, а его "
        "статус UNKNOWN. Сравнение капитала по месячным долям и календарь старых лотов "
        "сохраняются раздельно. Подача STOP",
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
    from r133 import feed
    from r133.results.sol_3 import audit

    reference = _control(hq / "r131/acceptance/output/positions.csv")
    rows, errors = _collect(feed, args.data, audit, reference)
    summary = audit.summarize(rows, feed.BOOKS)
    summary.update(revision=REVISION, accepted_R132=R132, control_matches=sum(r["control"] == "MATCH" for r in rows),
                   errors=errors)
    args.output.mkdir(parents=True)
    _csv(args.output / "positions.csv", audit.POSITIONS, rows)
    _csv(args.output / "calendar.csv", audit.FIELDS, rows)
    _csv(args.output / "examples.csv", list(summary["examples"][0]), summary["examples"])
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
    )
    (args.output / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
