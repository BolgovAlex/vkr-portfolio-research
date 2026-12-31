"""Контроль старых прав на отдельных условных стартах E"""

import argparse
import csv
import json
import re
import sys
from itertools import chain
from pathlib import Path


REVISION = "a595a26b4b1df5003d403a112b1b73b924860bb2"
UNKNOWN = "UNKNOWN"


def _reason(error):
    detail = str(error).rsplit(":", 1)[-1].strip()
    return detail if re.fullmatch(r"[A-Z][A-Z_]{4,60}", detail) else "INVALID_CONTRACT_INPUT"


def _selections(feed, root, pairs, first, weights):
    jobs = feed.jobs(root, first=first, through=feed.LAST)
    signals = feed.signals(root, first=first, through=feed.LAST)
    for (day, end), job, signal in zip(pairs, jobs, signals, strict=True):
        if (job["day"], job["end"], signal["day"]) != (day, end, day):
            raise ValueError("FEED_DATE_MISMATCH")
        try:
            w, error = weights(job, signal, feed.equal), None
        except ValueError as exc:
            w, error = None, _reason(exc)
        yield job, signal, w, error


def _load_frame(it):
    frame = next(it, None)
    if frame is None:
        raise ValueError("MISSING_ACCOUNT_FRAME")
    return frame


def _collect(feed, root, pairs, sessions, weights, month, stopped):
    rows, amounts, errors = [], [], []
    first, first_end = pairs[0]
    choices = iter(_selections(feed, root, pairs, first, weights))
    frames = iter(feed.accounts(root, first=first_end, through=feed.END))
    try:
        current = next(choices, None)
        if current is None:
            raise ValueError("MISSING_SIGNAL")
        frame = _load_frame(frames)
        for nxt in chain(choices, (None,)):
            following = _load_frame(frames) if nxt is not None else None
            job, signal, w, error = current
            if error is not None:
                row = stopped(job, "E", error)
            else:
                try:
                    row, monthly = month(job, signal, w, frame, nxt[0] if nxt else None, following, sessions)
                    amounts.append(monthly)
                except ValueError as exc:
                    row = stopped(job, "ACCOUNT_OR_RIGHTS", _reason(exc))
            if row["status"] == "STOP":
                errors.append(dict(signal=row["signal"], reason=row["reason"]))
            rows.append(row)
            current, frame = nxt, following
        if next(frames, None) is not None:
            raise ValueError("EXCESS_ACCOUNT_FRAME")
    except (ValueError, OSError) as exc:
        errors.append(dict(signal=pairs[len(rows)][0] if len(rows) < len(pairs) else None,
                           reason=f"FEED/{_reason(exc)}"))
        for day, end in pairs[len(rows):]:
            rows.append(stopped(dict(day=day, end=end, keys=()), "FEED", "INCOMPLETE_SEQUENCE"))
    return rows, amounts, errors


def _money(value):
    return str(value).replace(".", ",") if value is not None else UNKNOWN


def section(data):
    t = data["totals"]
    shifts = [
        "| Задержка, сессий | Записей с новым сроком после решения | Известная положительная сумма | Известный ноль | Сумма неизвестна | Дат изменения известной суммы | Средняя известная часть, USD |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for delay in ("1", "5"):
        d = data["timing"][delay]
        shifts.append(f"| {delay} | {d['changed_records']} | {d['known_positive']} | {d['known_zero']} | "
                      f"{d['unknown_amount']} | {d['dates_with_positive_change']} | "
                      f"{_money(d['mean_known_component_usd'])} |")
    removed = [
        "| Задержка | Связанные прежние права в ожидании | Прежние права в ожидании без links | Доля выпавших, % | Средняя известная сумма выпавших, USD |",
        "| ---: | ---: | ---: | ---: | ---: |",
    ]
    for delay in ("0", "1", "5"):
        d = data["drop"][delay]
        removed.append(f"| {delay} | {d['linked_previous_pending']} | {d['dropped_previous_pending']} | "
                       f"{_money(d['share_removed_pct'])} | {_money(d['mean_known_pending_removed_usd'])} |")
    accrued = t["elapsed"] + t["pending"] + t["unknown"]
    shared = t["linked_shared_new"] + t["unlinked_shared_new"]
    new_drop = data["share_shared_new_removed_pct"]
    new_drop_text = f"{_money(new_drop)}% новых записей" if new_drop is not None else "долю UNKNOWN"
    pending = [_money(data["mean_known_pending_e_usd"][d]) for d in ("0", "1", "5")]
    return "\n".join([
        "## Сроки денежных прав контроля равных долей",
        "",
        f"На {data['signals']} сигналах США с 30.07.2010 по 30.11.2021 контроль E начинался "
        "с 100 000 USD и пустой позиции. Целое количество рассчитывалось по условному номиналу "
        f"первой сессии из фиксированных равных долей после комиссии. Получено {t['positive']} "
        f"положительных количеств из {t['selected']} выбранных строк. У {t['missing']} строк "
        f"количество неизвестно. На {t['unresolved']} положительных путях неполны ожидаемые "
        f"сессии, единица или денежные условия. Структурных остановок среза {data['stopped_slices']}",
        "",
        f"К следующему закрытию относится {accrued} денежных записей, у {t['unknown']} из них "
        f"плановая сессия не определяется, у {t['amount_unknown']} неизвестна сумма. "
        f"На {data['months_without_known_amount']} сигналах к закрытию нет установленной суммы права. "
        f"На первой общей сессии возникает еще {shared} записей у прежнего держателя. "
        "Начисление опирается на количество после входа и последующие подтвержденные изменения "
        "единицы. Пропущенная ожидаемая сессия блокирует зависимую сумму с даты разрыва. "
        "Права, возникшие до разрыва или выбытия, сохраняются",
        "",
        "Отсчет задержки начинается на первой сессии не раньше даты из условий. На закрытии "
        "плановой сессии требование выходит из условного ожидания. Сдвиг срока с уже наступившего "
        "на будущий меняет денежную оценку только при известной сумме и подтвержденной единице. "
        f"Средняя известная часть эффекта рассчитана по {data['signals']} независимым срезам "
        "одного масштаба. При неотрицательных начислениях это нижняя часть планового эффекта. "
        "Конечная верхняя граница при неизвестных суммах и неполном наборе прав остается UNKNOWN. "
        f"Средний известный плановый остаток к решению составляет {pending[0]}, {pending[1]} и "
        f"{pending[2]} USD из 100 000 для задержек на 0, 1 и 5 сессий",
        "",
        *shifts,
        "",
        f"На {data['boundaries_with_following']} стыках следующий список проверен отдельно "
        "по прямой связи links с прежней позицией. На общей сессии у связанных выпусков "
        f"возникло {t['linked_shared_new']} прав, у выпусков без связи - {t['unlinked_shared_new']}. "
        f"Удаление старых выпусков без links убрало бы {new_drop_text} из учета. "
        "Следующая таблица отдельно считает уже возникшие к e права в известном плановом "
        "остатке на закрытии общей сессии. Доля выпавших делит записи без links на все "
        "такие ожидаемые записи. В денежной оценке остаются только подтвержденные суммы",
        "",
        *removed,
        "",
        f"В базовом варианте у {data['drop']['0']['dropped_previous_unknown']} прежних записей "
        "без links срок остается неизвестным на общем стыке. Правая граница 31.12.2021 "
        f"оставляет {t['censored_0']} требования с планом за шкалой при нулевой задержке. "
        "Следующая общая сессия UNKNOWN. Фактическое поступление и расходуемость UNKNOWN. "
        "Календарь относится к условным количествам с отдельных стартов, подача STOP",
        "",
    ])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args(argv)
    root = args.repo.resolve() / "research/hq_reviews"
    if root != Path(__file__).resolve().parents[3]:
        parser.error("Нужен корень той же рабочей копии")
    sys.path.insert(0, str(root))
    from r129.results.sol_3.api import SessionCalendar
    from r131 import feed
    from r131.results.sol_3.audit import FIRST, month, stopped, summarize, weights

    start = feed.DAYS.index(FIRST)
    pairs = tuple(zip(feed.DAYS[start:], feed.CALENDAR[start + 1:], strict=True))
    sessions = SessionCalendar(feed.sessions(feed.END))
    rows, amounts, errors = _collect(feed, args.data, pairs, sessions, weights, month, stopped)
    summary = summarize(rows, amounts)
    summary["revision"] = REVISION
    summary["sources"] = ["r131.feed.jobs", "r131.feed.equal", "r131.feed.signals",
                          "r131.feed.accounts", "r131.feed.sessions"]
    summary["errors"] = errors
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
