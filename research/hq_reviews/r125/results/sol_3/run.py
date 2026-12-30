"""Ретроспективный регистр выбытий на месячных парах R125"""

import argparse
import csv
import json
import sys
from collections import Counter, deque
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))

import pairs

from api import UNKNOWN, resolve
from register import advance, final_rows


FOCUS = {"AGC-200108", "CBE-201211", "HET-200801", "MIR-201012", "TWX-200101"}
TEN_TICKERS = ("TEN-199612", "TEN-202211")
TEN_STARTS = {"1996-11-29", "1996-12-31"}
COUNTS = (
    "start_keys", "queue_keys", "exits", "crossing_keys", "exit_with_event",
    "exit_without_event", "crossing_without_exit", "event_observations",
    "new_events", "new_states", "shared_edge_repeats",
)


def pair_counts(start, end, rows, resolved, observations):
    exits = sum(row["left_index"] for row in resolved.values())
    crossing = sum(row["event"] is not None for row in resolved.values())
    linked = sum(row["left_index"] and row["event"] is not None for row in resolved.values())
    receipts = Counter(row["observation"] for row in observations)
    return dict(
        start=start, end=end, start_keys=len(rows), queue_keys=len(resolved),
        exits=exits, crossing_keys=crossing, exit_with_event=linked, exit_without_event=exits - linked,
        crossing_without_exit=crossing - linked, event_observations=len(observations),
        new_events=receipts["NEW_EVENT"], new_states=receipts["NEW_STATE"],
        shared_edge_repeats=receipts["SHARED_EDGE_REPEAT"],
    )


def public_cases(start, end, rows, resolved):
    by_key = {row["ticker"]: row for row in rows}
    keys = FOCUS.intersection(resolved)
    if start in TEN_STARTS:
        keys.update(TEN_TICKERS)
    output = []
    for ticker in sorted(keys):
        base, result = by_key.get(ticker), resolved.get(ticker)
        event = result["event"] if result is not None else None
        output.append(dict(
            start=start, end=end, ticker=ticker, in_start=base is not None,
            end_status=base["end_status"] if base is not None else "OUTSIDE_AT_START",
            # Если метки не было на старте, переход для нее в паре не определен
            left_index=(base["end_status"] == "OUTSIDE") if base is not None else None,
            crossing=base["crossing"] if base is not None else None,
            state=result["state"] if result is not None else UNKNOWN,
            event_day=event["day"] if event is not None else None,
        ))
    return output


def window_counts(asof, rolling, registry_size):
    counts = [totals for totals, _ in rolling]
    if [row["start"] for row in counts] != pairs.span(asof)[-60:]:
        raise ValueError(f"{asof}: WINDOW_STARTS_MISMATCH")
    last_end = pairs.tape.dates(asof)[-2]
    if counts[-1]["end"] != last_end or any(row["end"] > last_end for row in counts):
        raise ValueError(f"{asof}: WINDOW_END_MISMATCH")
    unique_ids = set().union(*(ids for _, ids in rolling))
    return dict(
        asof=asof, first_start=counts[0]["start"], last_start=counts[-1]["start"],
        last_end=last_end, intervals=len(counts),
        queue_keys=sum(row["queue_keys"] for row in counts),
        exits=sum(row["exits"] for row in counts),
        exits_without_event=sum(row["exit_without_event"] for row in counts),
        crossing_keys=sum(row["crossing_keys"] for row in counts),
        unique_event_ids_in_window=len(unique_ids), registered_by_last_end=registry_size,
    )


def audit(root, asof=pairs.LAST):
    """За один проход применяет resolve и сдвигает окно без будущих пар"""
    expected_starts = pairs.span(asof)
    signals = [signal for signal in pairs.signals() if signal <= asof]
    months, windows, history, cases = [], [], [], []
    rolling = deque(maxlen=60)
    registry = {}
    file_blocks = pairs.blocks(asof, root)
    for expected, (start, end, rows, events) in zip(expected_starts, file_blocks, strict=True):
        if (start != expected or not rows or (rows[0]["start"], rows[0]["end"]) != (start, end)
                or (months and start != months[-1]["end"])):
            raise ValueError(f"{start}: MONTH_BLOCK_MISMATCH")
        resolved = resolve(rows, events)
        registry, observed = advance(registry, start, end, events)
        totals = pair_counts(start, end, rows, resolved, observed)
        months.append(totals)
        history.extend(observed)
        cases.extend(public_cases(start, end, rows, resolved))
        rolling.append((totals, {event["event_id"] for event in events}))
        if len(rolling) == 60:
            position = len(windows)
            if position >= len(signals):
                raise ValueError(f"{start}: UNEXPECTED_SIGNAL_WINDOW")
            windows.append(window_counts(signals[position], rolling, len(registry)))
    if len(windows) != len(signals):
        raise ValueError(f"{asof}: INCOMPLETE_SIGNAL_WINDOWS")
    return dict(months=months, windows=windows, history=history, register=final_rows(registry), cases=cases)


def summarize(report):
    months, windows, history, register, cases = (
        report[name] for name in ("months", "windows", "history", "register", "cases")
    )
    totals = {field: sum(row[field] for row in months) for field in COUNTS}
    ten_membership = [
        dict(day=row["start"], ticker=row["ticker"], in_roster=row["in_start"])
        for row in cases if row["ticker"] in TEN_TICKERS
    ]
    return dict(
        scope="US_R124_REGISTER_ON_R125_PAIRS",
        pairs=len(months), first_start=months[0]["start"], last_start=months[-1]["start"],
        last_end=months[-1]["end"], decisions=len(windows), first_window=windows[0],
        last_window=windows[-1], **totals,
        distinct_events=len(register), distinct_states=len(history) - totals["shared_edge_repeats"],
        final_kind=dict(sorted(Counter(row["kind"] for row in register).items())),
        final_term_status=dict(sorted(Counter(row["terms_status"] for row in register).items())),
        cbe_pairs=[row for row in cases if row["ticker"] == "CBE-201211"],
        cbe_phases=[row for row in history if row["ticker"] == "CBE-201211"],
        ten_membership=ten_membership, actual_receipt=UNKNOWN, historical_access=UNKNOWN,
        price_additions="STOP", trading_and_selection="STOP", account_posting="STOP",
    )


def as_decimal(value):
    ratio = Fraction(value)
    return format(Decimal(ratio.numerator) / Decimal(ratio.denominator), "f").replace(".", ",")


def dated(value):
    y, m, d = value.split("-")
    return f"{d}.{m}.{y}"


def section(summary, report):
    reg = {row["ticker"]: row for row in report["register"]}
    picks = {}
    for ticker in ("AGC-200108", "HET-200801", "CBE-201211"):
        first = next(row for row in report["history"] if row["ticker"] == ticker)
        picks[ticker] = first, reg[ticker]
    cbe = reg["CBE-201211"]
    cbe_first = next(row for row in summary["cbe_pairs"] if row["state"] == "PENDING")
    cbe_second = next(row for row in summary["cbe_pairs"] if row["state"] == "REPLACED")
    earlier = [row for row in summary["cbe_pairs"]
               if row["left_index"] and not row["crossing"] and row["end"] < cbe_first["start"]]
    earlier_sentence = ""
    if earlier:
        earlier_dates = ", ".join(dated(row["end"]) for row in earlier)
        earlier_sentence = (f" Более раннее отсутствие CBE на {earlier_dates} остается "
                            "отдельной записью без установленных условий.")
    table = "\n".join(
        f"| {ticker} | {dated(initial['event_day'])} | {dated(final['event_day'])} | "
        f"{as_decimal(final['cash_claim'])} | {final['whole_claim']} | "
        f"{as_decimal(final['fraction_claim'])} | {final['successor'] or 'Без акций'} |"
        for ticker, (initial, final) in picks.items()
    )
    return f"""# Очередь выбытий на месячных парах

Модуль проверил {summary['pairs']} месячных стартов и {summary['decisions']} окон по 60 завершенных пар. Из {summary['exits']} записей о выходе точной архивной метки {summary['exit_with_event']} связаны с датированным событием и {summary['exit_without_event']} оставляют условия UNKNOWN. Еще {summary['crossing_without_exit']} пересечение события с парой приходится на метку, которая к концу пары сохраняется в составе. Всего в очереди {summary['queue_keys']} запись по паре и метке

Из {summary['event_observations']} появлений состояний получено {summary['distinct_states']} различных этапов по {summary['distinct_events']} событиям. Начальное состояние было заведено для {summary['new_events']} событий. В {summary['new_states']} случаях последующее состояние обновило условия. На общем краю повторилась {summary['shared_edge_repeats']} запись. На последнем срезе полные условия известны для {summary['final_term_status']['KNOWN']} конверсий. У CMX известна часть условий. Еще {summary['final_term_status'][UNKNOWN]} записи о площадке оставляют денежный исход UNKNOWN

| Старая метка | Дата PENDING | Дата REPLACED | Обычное денежное право на акцию, USD | Целые акции | Дробная часть акции | Преемник |
| --- | --- | --- | ---: | ---: | ---: | --- |
{table}

Для CBE первое ожидание попало в пару {dated(cbe_first['start'])} - {dated(cbe_first['end'])}. У метки статус NO_CLOSE на конце пары, выхода из состава еще нет. В паре {dated(cbe_second['start'])} - {dated(cbe_second['end'])} состояние от 30.11 снова видно на общем краю, но регистр сохраняет его один раз. Условия от {dated(cbe['event_day'])} заменяют ожидание. На конце второй пары CBE отсутствует в составе.{earlier_sentence} Право на {as_decimal(cbe['cash_claim'])} USD и дробную долю {as_decimal(cbe['fraction_claim'])} ETN относится к одной старой акции. Доступность денег и акций по строке не увеличилась

TWX-200101 имеет конверсию с правом на одну целую и половину акции TWX-201806. MIR-201012 дает только запись VENUE, суммы и способ погашения UNKNOWN. Для TEN-199612 зарегистрирован выход на 31.12.1996 без условий события. TEN-202211 появляется в составе на ту же дату отдельной точной меткой, связь замены отсутствует

Числа прав взяты из открытого справочника R124. Сопоставление выполнено на фиксированных архивных ключах с допуском только завершенных пар. Оно не подтверждает торговую доступность, реальные остатки владельца или погашение. Фактическое получение имущества UNKNOWN, запись в кассу и прибавление прав или дивидендов к скорректированной цене STOP
"""


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: UNKNOWN if value is None else value for key, value in row.items()}
                         for row in rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("pairs_root", type=Path)
    args = parser.parse_args()
    if args.repo.resolve() != HERE.parents[4]:
        raise ValueError("Нужен корень частичной копии R125")
    try:
        report = audit(args.pairs_root)
    except OSError:
        raise SystemExit("STOP: не читается подготовленная лента R125") from None
    summary = summarize(report)
    text = section(summary, report)
    args.out.mkdir(parents=True, exist_ok=True)
    for name in ("months", "windows", "history", "register", "cases"):
        write_csv(args.out / f"{name}.csv", report[name])
    (args.out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    (args.out / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
