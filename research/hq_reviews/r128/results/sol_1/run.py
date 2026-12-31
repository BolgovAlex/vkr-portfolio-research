"""Переходы состава и ретроспективная длина непрерывности"""

import csv
import json
import sys
from collections import Counter
from itertools import pairwise
from pathlib import Path

if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3])]

from api import NAMESPACES, bridge

REV = "09dc1f7150f4aedb99e1b3256d7b332ac2754411"
INCLUDE = ("nominal", "funds")
DECISIONS = 300
MIN_ISSUES = 8
R127_CONTROL = Path("research/hq_reviews/r127/acceptance/output/paths.csv")
STATES = ("SAME", "RENAMED", "OUTSIDE", "CONFLICT", "UNKNOWN")
MODES = {
    "ticker": "ticker_retained",
    "permno": "permno_continuous",
    "cusip": "cusip_continuous",
    "cusip_nominal": "cusip_priced_continuous",
}
COUNTS = (
    "members", "start_permno", "start_cusip", "start_any_key", "ticker_retained", "ticker_exits",
    "retained_ticker_unknown", "retained_ticker_conflict",
    *(state.lower() for state in STATES),
    "confirmed", "unconfirmed_exits", "permno_continuous", "cusip_continuous",
    "scheduled", "priced", "cusip_priced_continuous", "priced_without_cusip_continuity",
    "priced_outside", "priced_conflict", "priced_unknown", "priced_other_key_only",
)
MONTH_FIELDS = (
    "signal", "end", "first_session", "year_boundary", *COUNTS, *(f"fixed8_{mode}" for mode in MODES),
)
POINT_FIELDS = (
    "signal", "end", "ticker", "in_index_at_end", "state", "reason",
    "start_permno_known", "start_cusip_known", "matched_on", "scheduled", "price_known", "price_reason",
)
POINTS = {
    "1996-12-31": ("IBM", "TEN-202211"),
    "2011-03-31": ("IBM",),
    "2021-11-30": ("IBM",),
}


def _observe(result, end_members):
    names_retained = set(result).intersection(end_members)
    tracked = {mode: set() for mode in MODES}
    tracked["ticker"] = names_retained
    states = Counter(row["state"] for row in result.values())
    counts = dict.fromkeys(COUNTS, 0)
    counts.update({
        "members": len(result),
        "ticker_exits": len(result) - len(names_retained),
        "confirmed": states["SAME"] + states["RENAMED"],
        **{state.lower(): states[state] for state in STATES},
    })
    for ticker, row in result.items():
        counts["start_any_key"] += any(row[namespace] is not None for namespace in NAMESPACES)
        counts["scheduled"] += row["scheduled"]
        counts["unconfirmed_exits"] += ticker not in end_members and row["next_ticker"] is None
        for namespace in NAMESPACES:
            counts[f"start_{namespace}"] += row[namespace] is not None
        for namespace in row["matched_on"]:
            tracked[namespace].add(row[namespace])
        if ticker in names_retained and row["state"] in ("UNKNOWN", "CONFLICT"):
            counts[f"retained_ticker_{row['state'].lower()}"] += 1
        if row["price"] is not None:
            counts["priced"] += 1
            if "cusip" in row["matched_on"]:
                tracked["cusip_nominal"].add(row["cusip"])
            elif row["state"] in ("OUTSIDE", "CONFLICT", "UNKNOWN"):
                counts[f"priced_{row['state'].lower()}"] += 1
            else:
                counts["priced_other_key_only"] += 1

    counts.update({column: len(tracked[mode]) for mode, column in MODES.items()})
    counts["priced_without_cusip_continuity"] = counts["priced"] - counts["cusip_priced_continuous"]
    return counts, tracked


def _extend(previous, keys):
    """Длина серии для каждого ключа и длина общего окна не менее восьми ключей"""
    current = {key: previous.get(key, 0) + 1 for key in keys}
    lengths = sorted(current.values(), reverse=True)
    return current, lengths[MIN_ISSUES - 1] if len(lengths) >= MIN_ISSUES else 0


def _points(signal, end, result, end_members):
    for ticker in POINTS.get(signal, ()):
        row = result.get(ticker)
        if row is None:
            continue
        yield {
            "signal": signal,
            "end": end,
            "ticker": ticker,
            "in_index_at_end": ticker in end_members,
            "state": row["state"],
            "reason": row["reason"],
            "start_permno_known": row["permno"] is not None,
            "start_cusip_known": row["cusip"] is not None,
            "matched_on": "|".join(row["matched_on"]) or None,
            "scheduled": row["scheduled"],
            "price_known": row["price"] is not None,
            "price_reason": row["price_reason"],
        }


def analyze(feed, root):
    calendar = [day for day in feed.dates(feed.END) if day >= feed.FIRST]
    if len(calendar) != DECISIONS + 1 or calendar[-2:] != [feed.LAST, feed.END]:
        raise ValueError("Нужны 300 последовательных переходов R128")

    months = []
    points = []
    streaks = {mode: {} for mode in MODES}
    frames = feed.frames(feed.END, root, include=INCLUDE, first=feed.FIRST)
    for (signal, end), (previous, current) in zip(pairwise(calendar), pairwise(frames), strict=True):
        if (previous["day"], current["day"]) != (signal, end):
            raise ValueError(f"{signal}: кадры расходятся с календарем")
        result = bridge(previous, current)
        end_members = {row["ticker"] for row in current["base"]}
        counts, tracked = _observe(result, end_members)
        lengths = {}
        for mode, keys in tracked.items():
            streaks[mode], lengths[f"fixed8_{mode}"] = _extend(streaks[mode], keys)
        months.append({
            "signal": signal,
            "end": end,
            "first_session": current["span"][1],
            "year_boundary": signal[:4] != end[:4],
            **counts,
            **lengths,
        })
        points.extend(_points(signal, end, result, end_members))

    return months, points


def _baseline(path, months):
    fields = {"members": "members", "scheduled": "matched", "priced": "priced"}
    with path.open(encoding="utf-8", newline="") as stream:
        controls = csv.DictReader(stream)
        for previous, current in zip(controls, months, strict=True):
            if (previous["signal"], previous["first"]) != (current["signal"], current["first_session"]):
                raise ValueError("Календарь контрольной таблицы R127 расходится")
            for fresh, old in fields.items():
                if current[fresh] != int(previous[old]):
                    raise ValueError(f"{current['signal']}: {fresh} расходится с контролем R127")
    return {"dates_verified": len(months), "members_delta": 0, "matched_delta": 0, "priced_delta": 0}


def _threshold(months, columns):
    eligible = [row for row in months if any(row[column] >= MIN_ISSUES for column in columns)]
    return {
        "months": len(eligible),
        "year_boundaries": sum(row["year_boundary"] for row in eligible),
        "first_signal": eligible[0]["signal"] if eligible else None,
        "last_end": eligible[-1]["end"] if eligible else None,
    }


def _longest(months, mode):
    column = f"fixed8_{mode}"
    end_index, best = max(enumerate(months), key=lambda item: item[1][column])
    length = best[column]
    return {
        "transitions": length,
        "start": months[end_index - length + 1]["signal"] if length else None,
        "end": best["end"] if length else None,
    }


def _totals(months):
    return {field: sum(row[field] for row in months) for field in COUNTS}


def _period(months):
    return {
        "dates": len(months),
        "first_signal": months[0]["signal"] if months else None,
        "last_signal": months[-1]["signal"] if months else None,
        "totals": _totals(months),
        "eight_one_namespace": _threshold(months, ("permno_continuous", "cusip_continuous")),
    }


def summary(months, baseline):
    quoted = [row for row in months if row["scheduled"]]
    no_quote = [row for row in months if not row["scheduled"]]
    below_eight = [
        row for row in months if max(row["permno_continuous"], row["cusip_continuous"]) < MIN_ISSUES
    ]
    return {
        "source_sha": REV,
        "status": "OK",
        "scope": "DATED_S03_INDEX",
        "decision_dates": len(months),
        "year_boundaries": sum(row["year_boundary"] for row in months),
        "minimum_issues": MIN_ISSUES,
        "trading_status": "UNKNOWN",
        "strict_availability": "UNKNOWN",
        "position_unit": "UNKNOWN",
        "wide_universe": "STOP",
        "submission": "STOP",
        "first_decision": months[0],
        "last_decision": months[-1],
        "totals": _totals(months),
        "without_s04": _period(no_quote),
        "with_s04": _period(quoted),
        "r127_control": baseline,
        "eight_one_namespace": _threshold(months, ("permno_continuous", "cusip_continuous")),
        "below_eight_in_both": {
            "dates": len(below_eight),
            "first_signal": below_eight[0]["signal"] if below_eight else None,
            "last_signal": below_eight[-1]["signal"] if below_eight else None,
        },
        "continuity": {
            mode: {
                **_threshold(months, (column,)),
                "longest_fixed_eight": _longest(months, mode),
            }
            for mode, column in MODES.items()
        },
    }


def _n(value):
    return f"{value:,}".replace(",", " ")


def _section(result, points):
    total = result["totals"]
    early = result["without_s04"]
    earlier = early["totals"]
    early_eight = early["eight_one_namespace"]
    one_namespace = result["eight_one_namespace"]
    below_eight = result["below_eight_in_both"]
    criteria = {
        "ticker": "Точная архивная метка",
        "permno": "PERMNO",
        "cusip": "CUSIP",
        "cusip_nominal": "CUSIP и номинал S04 на каждом старте",
    }
    rows = []
    for mode, values in result["continuity"].items():
        longest = values["longest_fixed_eight"]
        rows.append(
            f"| {criteria[mode]} | {values['months']} | {values['year_boundaries']} | {longest['transitions']} | "
            f"{longest['start'] or 'UNKNOWN'} | {longest['end'] or 'UNKNOWN'} |"
        )
    table = "\n".join(rows)
    cases = "\n".join(
        f"| {row['signal']} | {row['end']} | {row['ticker']} | {row['state']} | "
        f"{row['matched_on'] or 'UNKNOWN'} | {row['price_reason']} |"
        for row in points
    )
    return f"""# Непрерывность состава и выпусков между месячными закрытиями

По {result['decision_dates']} сигналам архивного индекса исходный состав содержит {_n(total['members'])} строк. Простое совпадение точной архивной метки сохраняет {_n(total['ticker_retained'])} строк. В {_n(total['retained_ticker_unknown'])} из них однозначный общий ключ отсутствует, у {total['retained_ticker_conflict']} меток ключи конфликтуют. По ключу подтверждаются {_n(total['confirmed'])} перехода, число смен метки при прежнем ключе равно {total['renamed']}. Число неподтвержденных выходов {total['unconfirmed_exits']} относится к меткам, отсутствующим на следующем закрытии. Операция с позицией по ним имеет статус UNKNOWN

На первых {early['dates']} сигналах, с {early['first_signal']} по {early['last_signal']}, назначений S04 для состава нет. Из {_n(earlier['members'])} строк по имени совпадают {_n(earlier['ticker_retained'])}, по ключу подтверждаются {_n(earlier['confirmed'])}. На {early_eight['months']} первых сигналах без S04 выполняется условие восьми общих ключей в одном пространстве. Счетчики состава рассчитаны без отбора по наличию цены

Контроль R127 совпал по числу строк и назначений на каждой дате. Из {_n(total['priced'])} оцененных назначений у {_n(total['cusip_priced_continuous'])} подтверждается тот же CUSIP на правом крае. У {total['priced_without_cusip_continuity']} есть условный номинал при отсутствии подтверждения того же CUSIP. По причинам это {total['priced_outside']} выходов метки, {total['priced_unknown']} переходов UNKNOWN, {total['priced_conflict']} конфликтов и {total['priced_other_key_only']} переходов с подтверждением только по другому ключу

Для каждого перехода посчитано, есть ли восемь различных общих меток или ключей. Переход между годами определяется сменой календарного года от сигнала к следующему закрытию. В проверке длинного окна каждому ключу начисляется счетчик его последовательных переходов, при пропуске счетчик сбрасывается. Восьмой по величине счетчик дает максимальную длину окна с одними и теми же восемью ключами или метками. Это ретроспективный расчет численности без выбора выпусков для решения

| Критерий | Месяцев из {result['decision_dates']} | Межгодовых стыков из {result['year_boundaries']} | Максимум переходов для одних и тех же 8 | Начало | Конец |
| --- | ---: | ---: | ---: | --- | --- |
{table}

Хотя бы по одному пространству идентификаторов порог выполняется в {one_namespace['months']} месяцах и на {one_namespace['year_boundaries']} межгодовых стыках. Восемь общих ключей считаются внутри одного пространства. Число сигналов ниже порога - {below_eight['dates']}, от {below_eight['first_signal']} до {below_eight['last_signal']}. Для строки с номиналом требуется цена назначения на каждом старте окна и совпадение CUSIP на обоих закрытиях этого перехода

| Сигнал | Следующее закрытие | Метка | Переход | Ключ | Статус номинала |
| --- | --- | --- | --- | --- | --- |
{cases}

Диагностика относится к архивному индексу. Историческая доступность версии, торговый статус и перенос единицы позиции имеют статус UNKNOWN. Для подачи и широкого рынка действует STOP
"""


def _write_rows(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(
            {key: value if value is not None else "UNKNOWN" for key, value in row.items()}
            for row in rows
        )


def main(repo, output, root):
    sys.path.insert(0, str(repo / "research/hq_reviews"))
    from r128 import feed

    try:
        months, points = analyze(feed, root)
        result = summary(months, _baseline(repo / R127_CONTROL, months))
    except OSError:
        raise SystemExit("Не удалось прочитать закрепленные входы R128") from None
    manuscript = _section(result, points)
    output.mkdir(parents=True, exist_ok=False)
    _write_rows(output / "months.csv", MONTH_FIELDS, months)
    boundary_fields = ("signal", "end", *MODES.values())
    _write_rows(
        output / "year_boundaries.csv", boundary_fields,
        ({field: row[field] for field in boundary_fields} for row in months if row["year_boundary"]),
    )
    _write_rows(output / "controls.csv", POINT_FIELDS, points)
    (output / "summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
    )
    (output / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py REPO OUTPUT R128_DATA")
    main(*(Path(argument).resolve() for argument in sys.argv[1:]))
