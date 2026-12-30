"""Датированная очередь выходов и фаз без переноса в счет"""

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2]))

from r126 import feed

from api import UNKNOWN, advance, rights_status


PREFIX = "2012-11-30"
FOCUS = {"AGC-200108", "CBE-201211", "HET-200801", "MIR-201012", "TWX-200101"}
COUNTS = (
    "exits", "exit_with_event", "exit_without_event", "new_phases", "lost_if_last_only",
    "previous_fund_candidate", "current_fund_candidate", "fund_candidate_retained",
    "fund_candidate_absent_in_frame",
)


def _members(frame):
    return {row["ticker"] for row in frame["base"]}


def public_exit(start, end, ticker, result):
    return dict(
        start=start, end=end, ticker=ticker, dated_event=result["event_id"] is not None,
        **{key: value for key, value in result.items() if key != "event_id"},
    )


def public_phases(frame, phases):
    last_day = {row["event_id"]: row["day"] for row in phases}
    members = _members(frame)
    return [
        dict(
            close=frame["day"], phase_day=row["day"], ticker=row["ticker"], kind=row["kind"],
            phase_state=row["state"], rights_status=rights_status(row),
            in_index_at_close=row["ticker"] in members,
            kept_if_last_only=row["day"] == last_day[row["event_id"]],
            availability_status=UNKNOWN,
        )
        for row in phases
    ]


def _month(previous, current, exits, phases):
    previous_count, current_count = len(previous["base"]), len(current["base"])
    linked = sum(row["dated_event"] for row in exits)
    return dict(
        start=previous["day"], end=current["day"], previous_members=previous_count,
        current_members=current_count, entries=current_count - previous_count + len(exits),
        exits=len(exits), exit_with_event=linked, exit_without_event=len(exits) - linked,
        new_phases=len(phases), lost_if_last_only=sum(not row["kept_if_last_only"] for row in phases),
        previous_fund_candidate=sum(row["fund_previous_match"] == "EXACT" for row in exits),
        current_fund_candidate=sum(row["fund_current_match"] == "EXACT" for row in exits),
        fund_candidate_retained=sum(
            row["fund_status"] in ("SAME_CUSIP_SAME_TICKER", "SAME_CUSIP_OTHER_TICKER") for row in exits
        ),
        fund_candidate_absent_in_frame=sum(row["fund_status"] == "ABSENT_FROM_FUND_FRAME" for row in exits),
    )


def audit(root, asof=feed.END):
    iterator = iter(feed.frames(asof, root, include=("funds",)))
    previous = next(iterator)
    if previous["events"]:
        raise ValueError(f"{previous['day']}: FIRST_FRAME_EVENT_NEEDS_PRIOR_STATE")
    state, months, exits, phases = {}, [], [], []
    for current in iterator:
        result = advance(previous, current, state)
        state = result["state"]
        new_exits = [
            public_exit(previous["day"], current["day"], ticker, result_row)
            for ticker, result_row in result["exits"].items()
        ]
        new_phases = public_phases(current, result["phases"])
        months.append(_month(previous, current, new_exits, new_phases))
        exits.extend(new_exits)
        phases.extend(new_phases)
        previous = current
    return dict(months=months, exits=exits, phases=phases)


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _pair(row):
    return row["start"], row["end"]


def _by_pair(rows):
    by_key = {_pair(row): row for row in rows}
    if len(by_key) != len(rows):
        raise ValueError("monthly control: DUPLICATE_PAIR")
    return by_key


def _subtotals(rows):
    return dict(intervals=len(rows), **{field: sum(row[field] for row in rows) for field in COUNTS})


def compare_r125(report, root):
    area = root / "research/hq_reviews/r125"
    role = _by_pair(read_csv(area / "results/sol_3/output/months.csv"))
    hq = _by_pair(read_csv(area / "acceptance/output/months.csv"))
    current = _by_pair(report["months"])
    if role.keys() != hq.keys() or not role.keys() <= current.keys():
        raise ValueError("R125/R126: INCOMPATIBLE_MONTH_KEYS")
    first = min(role)[0]
    last = max(role)[1]
    marked = []
    for row in report["months"]:
        key = _pair(row)
        before = role.get(key)
        if before is None:
            if key[0] < first:
                part = "BEFORE_R125"
            elif key[0] >= last:
                part = "AFTER_R125"
            else:
                raise ValueError(f"R125/R126 {key}: GAP_IN_OVERLAP")
        else:
            part = "R125_OVERLAP"
            fields = (
                ("previous_members", "start_keys", "members"),
                ("exits", "exits", "exits"),
            )
            for new_field, role_field, hq_field in fields:
                if row[new_field] != int(before[role_field]) or row[new_field] != int(hq[key][hq_field]):
                    raise ValueError(f"R125/R126 {key}: {new_field}_MISMATCH")
            for field in ("exit_with_event", "exit_without_event"):
                if row[field] != int(before[field]):
                    raise ValueError(f"R125/R126 {key}: {field}_MISMATCH")
        marked.append(dict(row, comparison=part, r125_exits=int(before["exits"]) if before else None))

    old_history = read_csv(area / "results/sol_3/output/history.csv")
    old_phases = {(row["ticker"], row["event_day"], row["kind"], row["state"]) for row in old_history}
    current_phases = {
        (row["ticker"], row["phase_day"], row["kind"], row["phase_state"])
        for row in report["phases"] if first < row["close"] <= last
    }
    if current_phases != old_phases:
        raise ValueError("R125/R126: DISTINCT_PHASES_MISMATCH")
    comparison = {
        part: _subtotals([row for row in marked if row["comparison"] == part])
        for part in ("BEFORE_R125", "R125_OVERLAP", "AFTER_R125")
    }
    comparison.update(
        phase_observations_r125=len(old_history),
        unique_phases_on_overlap=len(old_phases),
        duplicated_boundary_observations_r125=len(old_history) - len(old_phases),
        overlap_status="MATCH",
    )
    return marked, comparison


def check_prefix(report, prefix, cutoff):
    for name in ("months", "exits", "phases"):
        right = "close" if name == "phases" else "end"
        if prefix[name] != [row for row in report[name] if row[right] <= cutoff]:
            raise ValueError(f"{cutoff}: PHYSICAL_PREFIX_MISMATCH {name}")
    cbe = [row for row in prefix["phases"] if row["ticker"] == "CBE-201211"]
    return dict(through=cutoff, status="MATCH", intervals=len(prefix["months"]),
                cbe_last_state=cbe[-1]["phase_state"])


def summarize(report, comparison, prefix_check):
    months, exits, phases = (report[key] for key in ("months", "exits", "phases"))
    return dict(
        scope="R126_US_S03_INDEX_AND_DATED_FUND_CANDIDATES",
        first_close=months[0]["start"], last_close=months[-1]["end"],
        closes=len(months) + 1, **_subtotals(months),
        r125=comparison, physical_prefix=prefix_check,
        fund_status=dict(sorted(Counter(row["fund_status"] for row in exits).items())),
        exit_phase_status=dict(sorted(Counter(row["status"] for row in exits).items())),
        lost_phases=[row for row in phases if not row["kept_if_last_only"]],
        focus_phases=[row for row in phases if row["ticker"] in FOCUS],
        focus_exits=[row for row in exits if row["ticker"] in FOCUS],
        final_month_exits=[row for row in exits if row["end"] == feed.END],
        historical_availability=UNKNOWN, actual_position_or_settlement=UNKNOWN,
        end_of_trading=UNKNOWN, accounting_movements="STOP", broad_market="STOP",
    )


def ru_day(value):
    year, month, day = value.split("-")
    return f"{day}.{month}.{year}"


def section(summary):
    comparison = summary["r125"]
    phases = summary["focus_phases"]
    examples = "\n".join(
        f"| {row['ticker']} | {ru_day(row['phase_day'])} | {ru_day(row['close'])} | "
        f"{row['phase_state']} | {row['rights_status']} |"
        for row in phases if row["ticker"] in ("AGC-200108", "CBE-201211", "HET-200801")
    )
    dec = summary["final_month_exits"]
    december_retained = sum(row["fund_status"] == "SAME_CUSIP_SAME_TICKER" for row in dec)
    return f"""# Выход из индекса и состояние датированного события

На {summary['closes']} закрытиях от {ru_day(summary['first_close'])} до {ru_day(summary['last_close'])} зафиксировано {summary['exits']} записей о выходе точной архивной метки. На {comparison['R125_OVERLAP']['intervals']} общих интервалах помесячные числа совпали с R125, всего {comparison['R125_OVERLAP']['exits']} выходов, из них {comparison['R125_OVERLAP']['exit_without_event']} без события. До общего окна было еще {comparison['BEFORE_R125']['exits']} выхода, после него {comparison['AFTER_R125']['exits']}. Последние четыре пришлись на закрытие 31.12.2021, у каждого условия выхода UNKNOWN

Датированное событие связано с {summary['exit_with_event']} индексными выходами. Для {summary['exit_without_event']} выходов такой связи нет. Среди связанных десять относятся к конверсии, еще три имеют только сведения о площадке. У TWX состояние REPLACED содержит известные условия права, у MIR запись VENUE оставляет экономический исход UNKNOWN. Для всех {summary['exits']} выходов прекращение торгов и фактическое получение имущества остаются UNKNOWN

| Метка | Дата фазы | Месячное закрытие | Состояние | Условия права |
| --- | --- | --- | --- | --- |
{examples}

За весь календарь сохранено {summary['new_phases']} датированных фаз. Чтение только последней фазы месяца скрывает {summary['lost_if_last_only']} фазы ожидания, у AGC от 29.08.2001 и у HET от 28.01.2008. CBE на 30.11.2012 остается в составе с PENDING. В декабрьском интервале состояние на левом крае переносится один раз, REPLACED от 03.12 применяется как новая фаза, а выход фиксируется на 31.12. Физически укороченный прогон до 30.11.2012 сохранил PENDING и совпал с префиксом полного прогона

Перед {summary['previous_fund_candidate']} выходами найден однозначный кандидат CUSIP раскрытия фонда. На конце {summary['fund_candidate_retained']} из них сохраняют однозначную запись того же CUSIP, {summary['fund_candidate_absent_in_frame']} отсутствуют в доступном срезе фонда. Среди четырех декабрьских выходов у {december_retained} тот же кандидат виден под той же меткой. Сопоставление опирается на точный тикер на каждой дате и проверку конфликтов CUSIP. Запись фонда подтверждает наличие кандидата на дату среза. Непрерывность выпуска, наличие цены и прекращение торгов требуют отдельных свидетельств

Состояния фаз относятся к ретроспективному архиву индекса. Доступность той же версии на историческую дату UNKNOWN. Состояние прав остается отдельным от располагаемой кассы и количества акций. Проводки, запуск счета и вывод о широкой совокупности США имеют статус STOP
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
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    if args.repo.resolve() != HERE.parents[4]:
        raise ValueError("Нужен корень частичной копии R126")
    try:
        report = audit(args.data)
        prefix_check = check_prefix(report, audit(args.data, PREFIX), PREFIX)
    except OSError:
        raise SystemExit("STOP: не читается разрешенный срез фонда R126") from None
    months, comparison = compare_r125(report, args.repo)
    summary = summarize(report, comparison, prefix_check)
    prose = section(summary)

    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("months", months), ("exits", report["exits"]), ("phases", report["phases"])):
        write_csv(args.out / f"{name}.csv", rows)
    (args.out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    (args.out / "section.md").write_text(prose, encoding="utf-8")


if __name__ == "__main__":
    main()
