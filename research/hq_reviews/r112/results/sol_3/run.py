"""Сверка S03 и S04 и ретроспективная проверка знаменателей пар R112."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, time, timezone
from decimal import Decimal
from fractions import Fraction
import gzip
from hashlib import file_digest
from itertools import groupby
import json
from math import isfinite
from pathlib import Path
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from coverage import EVENT_FIELDS, OUTCOME_STATES, PATH_FIELDS, PATH_STATUSES, combine

INPUT_REVISION = "a0c04a8bc9978f63d00a3e11e673275a54c4836a"
PREFIX = Path("research/hq_reviews/r112")
R111 = Path("research/hq_reviews/r111")
MANIFEST_HASH = "2de3a330e0f217503654d13cc507e2ccd6111fb7af85e769d9b4d8724ee998fd"
THRESHOLD_FIELDS = ("t", "group", "slot", "key", "signal", "cutoff", "k", "threshold", "hits")
OUTCOME_FIELDS = ("t", "key", "end_expected", "end", "available", "source", "state", "value")
COVERAGE_FIELDS = ("t", "key", "known", "path", "events", "cash_failure", "basis_failure")
GROUPS = ("FIRST", "LAST")
SCOPES = (*GROUPS, "UNION")
SIGNALS = range(425, 600)
LEVELS = (3, 6, 12)
K = 6
S03_ADMITTED = ("observed_archive_proxy", "observed_saved_snapshot_proxy")
AVAILABILITY_END = datetime(2022, 1, 1, tzinfo=timezone.utc)
SCOPE = {
    "data": "US_DEVELOPMENT",
    "pair_selection": "FIXED_R111_COMPOSITION",
    "holder_condition": "RETROSPECTIVE_ONLY",
    "actual_entitlement_and_spendable_cash": "UNKNOWN",
    "market_execution": "STOP",
    "market_years_added": 0,
}


class InputMissing(ValueError):
    """Нет строки обязательной сетки или файла из описи."""


def sha256(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def verify_inputs(repo):
    manifest = repo / PREFIX / "sol_3.sha256"
    if sha256(manifest) != MANIFEST_HASH:
        raise ValueError("изменился хеш sol_3.sha256")
    declared = {name: digest for digest, name in (
        line.split() for line in manifest.read_text(encoding="utf-8").splitlines()
    )}
    inputs = {}
    files = (
        PREFIX / "sol_3-paths.txt", PREFIX / "frame/thresholds.csv.gz", PREFIX / "shared/outcomes.csv",
        R111 / "shared/paths.csv", R111 / "shared/events.csv", R111 / "results/sol_3/holder.py",
    )
    for relative in files:
        digest = sha256(repo / relative)
        if digest != declared[str(relative)]:
            raise ValueError(f"изменился хеш входа {relative}")
        inputs[str(relative)] = digest
    return {"revision": INPUT_REVISION, "manifest_sha256": MANIFEST_HASH, "sha256": inputs}


def read_rows(path, fields):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != list(fields):
            raise ValueError(f"{path.name} - нарушена схема полей")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"{path.name} - неверное число полей в строке {reader.line_num}")
            yield row


def add_unique(index, key, value, source):
    if key in index:
        raise ValueError(f"{source} - повтор {key}")
    index[key] = value


def identity(row):
    t, key = int(row["t"]), row["key"]
    if t not in SIGNALS or not key or key.strip() != key:
        raise ValueError(f"неверная пара t и key {(t, key)}")
    return t, key


def iso_date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"ожидалась дата ISO - {value}")
    return parsed


def aware_datetime(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("время должно иметь смещение UTC")
    return parsed


def load_thresholds(path):
    matrix_rows, slot_keys, signals, key_limits = {}, {}, {}, {}
    for row in read_rows(path, THRESHOLD_FIELDS):
        t, key = identity(row)
        group, slot, k = row["group"], int(row["slot"]), int(row["k"])
        if group not in GROUPS or not 0 <= slot < 16 or k not in LEVELS:
            raise ValueError(f"thresholds.csv.gz - место вне сетки {(t, group, slot, k)}")
        slot_key = (t, group, slot)
        if slot_keys.setdefault(slot_key, key) != key:
            raise ValueError(f"thresholds.csv.gz - подмена выпуска между k {slot_key}")
        signal, cutoff = iso_date(row["signal"]), aware_datetime(row["cutoff"])
        if signals.setdefault(t, (signal, cutoff)) != (signal, cutoff):
            raise ValueError(f"thresholds.csv.gz - разные даты одного сигнала {t}")
        value = float(row["threshold"])
        hits = int(row["hits"])
        if not isfinite(value) or not k <= hits <= 60:
            raise ValueError(f"thresholds.csv.gz - неверный порог или число попаданий {(t, group, slot, k)}")
        add_unique(matrix_rows, (*slot_key, k), value, "thresholds.csv.gz")
        if key_limits.setdefault((t, key, k), (value, hits)) != (value, hits):
            raise ValueError(f"thresholds.csv.gz - разные пороги одного выпуска {(t, key, k)}")
    packets, memberships = {}, defaultdict(list)
    for t in SIGNALS:
        if t not in signals:
            raise InputMissing(f"thresholds.csv.gz - нет сигнала {t}")
        for group in GROUPS:
            packet = []
            for slot in range(16):
                address = (t, group, slot)
                if any((*address, level) not in matrix_rows for level in LEVELS):
                    raise InputMissing(f"thresholds.csv.gz - неполный набор порогов {address}")
                key = slot_keys[address]
                packet.append((key, matrix_rows[(*address, K)]))
                memberships[t, key].append(group)
            if len({key for key, _ in packet}) != 16:
                raise ValueError(f"thresholds.csv.gz - повтор выпуска в срезе {(t, group)}")
            packets[t, group] = packet
    return packets, memberships, {t: item[0] for t, item in signals.items()}


def known_value(row, expected, market_zone):
    state = row["state"]
    if state not in OUTCOME_STATES:
        raise ValueError(f"неизвестное состояние исхода {state!r}")
    if state != "KNOWN":
        if row["value"] != "":
            raise ValueError("у неизвестного исхода заполнено значение")
        return None
    if row["source"] not in S03_ADMITTED or iso_date(row["end"]) != expected:
        raise ValueError("известный исход имеет другой конец или статус источника")
    value = float(row["value"])
    available = aware_datetime(row["available"])
    close = datetime.combine(expected, time(16), tzinfo=market_zone)
    if not isfinite(value) or not close < available < AVAILABILITY_END:
        raise ValueError("известный исход имеет неконечное значение или недопустимое время")
    return value


def load_outcomes(path, memberships, signals):
    outcomes, values = {}, {}
    market_zone = ZoneInfo("America/New_York")
    for row in read_rows(path, OUTCOME_FIELDS):
        key = identity(row)
        if key not in memberships:
            raise ValueError(f"outcomes.csv - исход вне закрепленного состава {key}")
        t = key[0]
        expected = signals[t + 1] if t < SIGNALS.stop - 1 else date(2021, 12, 31)
        if iso_date(row["end_expected"]) != expected:
            raise ValueError(f"outcomes.csv - календарный конфликт {key}")
        try:
            value = known_value(row, expected, market_zone)
        except ValueError as error:
            raise ValueError(f"outcomes.csv - {key} - {error}") from error
        add_unique(outcomes, key, row, "outcomes.csv")
        values[key] = value
    missing = memberships.keys() - outcomes.keys()
    if missing:
        raise InputMissing(f"outcomes.csv - нет строки {min(missing)}")
    return outcomes, values


def load_holder_layer(base, memberships):
    paths, events, seen_events = {}, defaultdict(list), set()
    for row in read_rows(base / "shared/paths.csv", PATH_FIELDS):
        key = identity(row)
        if key not in memberships:
            raise ValueError(f"paths.csv - чужой ключ {key}")
        add_unique(paths, key, row, "paths.csv")
    for row in read_rows(base / "shared/events.csv", EVENT_FIELDS):
        key = identity(row)
        signature = tuple(row[field] for field in EVENT_FIELDS)
        if key not in memberships or signature in seen_events:
            raise ValueError(f"events.csv - чужой ключ или повтор строки {key}")
        events[key].append(row)
        seen_events.add(signature)
    return paths, events


def describe_keys(memberships, outcomes, paths, events):
    result = {}
    for t, key in sorted(memberships):
        index = t, key
        try:
            known, status, event_count, cash_failure, basis_failure = combine(
                outcomes[index]["state"], paths.get(index), events.get(index, []),
            )
        except ValueError as error:
            raise ValueError(f"слои S03 и S04 - {index} - {error}") from error
        result[index] = {
            "t": t, "key": key, "known": int(known), "path": status,
            "events": event_count, "cash_failure": cash_failure, "basis_failure": basis_failure,
        }
    return result


def group_cross(results, memberships):
    for group in SCOPES:
        scope = [row for key, row in results.items() if group == "UNION" or group in memberships[key]]
        counts = defaultdict(Counter)
        for row in scope:
            cell = counts[row["known"], row["path"]]
            cell["keys"] += 1
            for field in COVERAGE_FIELDS[4:]:
                cell[field] += row[field]
        for known in (1, 0):
            for status in PATH_STATUSES:
                cell = counts[known, status]
                yield {
                    "scope": group, "denominator": len(scope), "known": known, "path": status,
                    **{field: cell[field] for field in ("keys", *COVERAGE_FIELDS[4:])},
                }


def boundary_diagnostics(results, memberships, paths, outcomes, signals):
    summary = {}
    for group in SCOPES:
        entry_shift, end_shift, known_end_shift = Counter(), Counter(), Counter()
        for index, path in paths.items():
            if group != "UNION" and group not in memberships[index]:
                continue
            outcome = outcomes[index]
            entry_shift[(iso_date(path["entry"]) - signals[index[0]]).days] += 1
            if path["end"]:
                end = iso_date(path["end"])
                end_shift[(end - iso_date(outcome["end_expected"])).days] += 1
                if results[index]["known"]:
                    known_end_shift[(end - iso_date(outcome["end"])).days] += 1
        summary[group] = {
            name: {"comparable": sum(hist.values()), "displacement_days": dict(sorted(hist.items()))}
            for name, hist in (
                ("entry_minus_signal", entry_shift),
                ("holder_end_minus_expected", end_shift),
                ("holder_end_minus_known_end", known_end_shift),
            )
        }
    return summary


def unknown_rows(results, memberships, outcomes, paths):
    for index, row in results.items():
        if row["known"]:
            continue
        outcome, path = outcomes[index], paths.get(index)
        yield {
            **row, "groups": "|".join(memberships[index]), "state": outcome["state"],
            "source": outcome["source"], "end_expected": outcome["end_expected"],
            "recorded_end": outcome["end"], "available": outcome["available"],
            "path_entry": path["entry"] if path else None, "path_end": path["end"] if path else None,
            "path_source_status": path["path_status"] if path else None,
        }


def choose_pairs(count):
    return count * (count - 1) // 2


def ratio(num, den):
    return Fraction(num, den) if den else None


def pair_date(t, group, packet, results, values, signal, end):
    counted = Counter()
    for key, threshold in packet:
        index = t, key
        result, value = results[index], values[index]
        counted[result["path"]] += 1
        if value is not None:
            hit = value <= threshold
            counted["known"] += 1
            counted["hits"] += hit
            if result["path"] == "COMPLETE":
                counted["known_complete"] += 1
                counted["complete_hits"] += hit
    baseline_pairs = choose_pairs(counted["known"])
    baseline_events = choose_pairs(counted["hits"])
    strict_pairs = choose_pairs(counted["known_complete"])
    strict_events = choose_pairs(counted["complete_hits"])
    unavailable = None
    if strict_pairs == 0:
        if counted["NO_LAYER"] == len(packet):
            unavailable = "NO_LAYER"
        elif not counted["COMPLETE"] and counted["CENSORED"]:
            unavailable = "RIGHT_BOUNDARY"
        else:
            unavailable = "FEWER_THAN_TWO_KNOWN_COMPLETE"
    return {
        "t": t, "group": group, "signal": signal, "end_expected": end, "outcome_year": int(end[:4]),
        "keys": len(packet), "known_keys": counted["known"], "hits": counted["hits"],
        "complete_keys": counted["COMPLETE"], "known_complete_keys": counted["known_complete"],
        "complete_hits": counted["complete_hits"], "all_pairs": choose_pairs(len(packet)),
        "known_pairs": baseline_pairs, "known_joint_events": baseline_events,
        "complete_pairs": strict_pairs, "complete_joint_events": strict_events,
        "strict_unavailable_reason": unavailable,
        "known_rate": ratio(baseline_events, baseline_pairs), "complete_rate": ratio(strict_events, strict_pairs),
    }


def pool(rows):
    observed = [row for row in rows if row["known_pairs"]]
    matched = [row for row in rows if row["complete_pairs"]]
    matched_den = sum(row["known_pairs"] for row in matched)
    return {
        "signals": len(rows),
        "known_dates": len(observed), "matched_dates": len(matched), "strict_missing_dates": len(rows) - len(matched),
        "known_num": sum(row["known_joint_events"] for row in observed),
        "known_den": sum(row["known_pairs"] for row in observed),
        "matched_num": sum(row["known_joint_events"] for row in matched),
        "matched_den": matched_den,
        "complete_num": sum(row["complete_joint_events"] for row in matched),
        "complete_den": sum(row["complete_pairs"] for row in matched),
        "known_date_mean": ratio(sum(row["known_rate"] for row in observed), len(observed)),
        "matched_date_mean": ratio(sum(row["known_rate"] for row in matched), len(matched)),
        "complete_date_mean": ratio(sum(row["complete_rate"] for row in matched), len(matched)),
        "complete_at_known_pair_weights": ratio(
            sum(row["complete_rate"] * row["known_pairs"] for row in matched), matched_den,
        ),
    }


def subtract(left, right):
    if left is None or right is None:
        return None
    return left - right


def contrasts(counts):
    baseline, matched, strict = (ratio(counts[f"{name}_num"], counts[f"{name}_den"])
                                 for name in ("known", "matched", "complete"))
    return {
        **counts,
        "known_rate": baseline, "matched_rate": matched, "complete_rate": strict,
        "date_delta": subtract(matched, baseline), "pair_delta": subtract(strict, matched),
        "total_delta": subtract(strict, baseline),
        "within_date_pair_delta": subtract(counts["complete_at_known_pair_weights"], matched),
        "date_reweight_delta": subtract(strict, counts["complete_at_known_pair_weights"]),
        "equal_date_mix_delta": subtract(counts["matched_date_mean"], counts["known_date_mean"]),
        "equal_date_pair_delta": subtract(counts["complete_date_mean"], counts["matched_date_mean"]),
    }


def unavailable_spans(rows):
    missing = [row for row in rows if not row["complete_pairs"]]
    for _, span in groupby(enumerate(missing), key=lambda x: (x[1]["t"] - x[0], x[1]["strict_unavailable_reason"])):
        members = [row for _, row in span]
        first, last = members[0], members[-1]
        yield {
            "first_signal": first["signal"], "last_signal": last["signal"],
            "first_outcome_end": first["end_expected"], "last_outcome_end": last["end_expected"],
            "dates": len(members), "reason": first["strict_unavailable_reason"],
        }


def year_rows(rows, group, totals):
    for year, part in groupby(rows, key=lambda row: row["outcome_year"]):
        annual = contrasts(pool(list(part)))
        baseline, matched, strict = (
            ratio(annual[f"{name}_num"], totals[f"{name}_den"]) for name in ("known", "matched", "complete")
        )
        yield {
            "group": group, "outcome_year": year, **annual,
            "pooled_date_delta_contribution": subtract(matched, baseline),
            "pooled_pair_delta_contribution": subtract(strict, matched),
            "pooled_total_delta_contribution": subtract(strict, baseline),
        }


def cross_summary(rows):
    known = sum(row["keys"] for row in rows if row["known"])
    unknown = sum(row["keys"] for row in rows if not row["known"])
    paths = {
        status: {name: next(
            row["keys"] for row in rows if (row["known"], row["path"]) == (flag, status)
        ) for name, flag in (("known", 1), ("unknown", 0))}
        for status in PATH_STATUSES
    }
    return {
        "denominator": known + unknown, "known": known, "unknown": unknown,
        "known_without_complete": known - paths["COMPLETE"]["known"],
        "complete_without_known": paths["COMPLETE"]["unknown"], "paths": paths,
        **{field: sum(row[field] for row in rows) for field in COVERAGE_FIELDS[4:]},
    }


def analyze(packets, memberships, signals, outcomes, values, paths, events):
    results = describe_keys(memberships, outcomes, paths, events)
    cross = list(group_cross(results, memberships))
    unknown = list(unknown_rows(results, memberships, outcomes, paths))
    daily = [
        pair_date(t, group, packet, results, values, signals[t].isoformat(), outcomes[t, packet[0][0]]["end_expected"])
        for (t, group), packet in packets.items()
    ]
    annual, pair_totals = [], {}
    for group in GROUPS:
        group_rows = [row for row in daily if row["group"] == group]
        totals = contrasts(pool(group_rows))
        years = list(year_rows(group_rows, group, totals))
        for component in ("date_delta", "pair_delta", "total_delta"):
            contribution = f"pooled_{component}_contribution"
            if totals[component] != sum(row[contribution] for row in years):
                raise ValueError(f"не сходится вклад годов исхода - {group} {component}")
        if totals["total_delta"] != totals["date_delta"] + totals["within_date_pair_delta"] + totals["date_reweight_delta"]:
            raise ValueError(f"не сходится разложение разности - {group}")
        annual.extend(years)
        pair_totals[group] = {
            **totals, "unavailable_spans": list(unavailable_spans(group_rows)),
            "all_planned_pairs": sum(row["all_pairs"] for row in group_rows),
        }
    boundary_index = 463, "A4ea026aaeeeb9da6"
    unknown_with_path = next(row for row in unknown if row["path"] != "NO_LAYER")
    unknown_key = unknown_with_path["t"], unknown_with_path["key"]
    example = max(
        (row for row in daily if row["group"] == "LAST" and row["complete_pairs"]),
        key=lambda row: abs(row["complete_rate"] - row["known_rate"]),
    )
    summary = {
        "status": "OK", "scope": SCOPE, "runtime": "CPython 3.13", "k": K, "signals": len(signals),
        "membership_rows": sum(len(packet) for packet in packets.values()),
        "unique_key_dates": len(results),
        "cross": {group: cross_summary([row for row in cross if row["scope"] == group]) for group in SCOPES},
        "unknown_by_state": dict(sorted(Counter(row["state"] for row in unknown).items())),
        "unknown_by_source": dict(sorted(Counter(row["source"] for row in unknown).items())),
        "boundaries": boundary_diagnostics(results, memberships, paths, outcomes, signals),
        "pairs": pair_totals,
        "examples": {
            "different_intervals": {
                **results[boundary_index], "signal": signals[boundary_index[0]].isoformat(),
                "price_end": outcomes[boundary_index]["end"], "holder_entry": paths[boundary_index]["entry"],
                "holder_end": paths[boundary_index]["end"],
            },
            "unknown_with_path": {**unknown_with_path, "reported_events": events[unknown_key]},
            "pair_denominator": example,
            "right_boundary": [row for row in daily if row["t"] == SIGNALS.stop - 1],
        },
    }
    return {
        "coverage": list(results.values()), "cross": cross, "unknown": unknown,
        "pair_dates": daily, "pair_years": annual,
    }, summary


def count_label(number):
    return f"{number:,}".replace(",", " ")


def rate_label(value, *, signed=False):
    if value is None:
        return "UNKNOWN"
    percent = Decimal(value.numerator) * 100 / Decimal(value.denominator)
    return f"{percent:+.3f}".replace(".", ",") if signed else f"{percent:.3f}".replace(".", ",")


def cross_line(group, data):
    status = data["paths"]
    cells = " | ".join(f"{count_label(status[s]['known'])} / {count_label(status[s]['unknown'])}"
                       for s in PATH_STATUSES)
    return f"| {group} | {count_label(data['denominator'])} | {cells} |"


def pairs_line(group, row):
    fractions = " | ".join(
        f"{count_label(row[f'{key}_num'])} / {count_label(row[f'{key}_den'])} ({rate_label(row[f'{key}_rate'])}%)"
        for key in ("known", "matched", "complete")
    )
    return f"| {group} | {fractions} | {rate_label(row['date_delta'], signed=True)} | {rate_label(row['pair_delta'], signed=True)} |"


def build_section(summary, tables):
    cross = summary["cross"]
    union = cross["UNION"]
    boundaries = summary["boundaries"]["UNION"]
    unknown_price = summary["unknown_by_source"]["missing_endpoint_quote"]
    unknown_other = summary["unknown_by_source"]["invalid_quote_or_source"]
    first, last = (summary["pairs"][group] for group in GROUPS)
    cash_example = summary["examples"]["unknown_with_path"]
    dates_example = summary["examples"]["different_intervals"]
    date_example = summary["examples"]["pair_denominator"]
    first2008, last2008 = (
        next(row for row in tables["pair_years"] if row["group"] == group and row["outcome_year"] == 2008)
        for group in GROUPS
    )
    first2020, last2020 = (
        next(row for row in tables["pair_years"] if row["group"] == group and row["outcome_year"] == 2020)
        for group in GROUPS
    )
    normal_span, edge = first["unavailable_spans"]
    cross_grid = "\n".join(cross_line(group, cross[group]) for group in SCOPES)
    pair_grid = "\n".join(pairs_line(group, summary["pairs"][group]) for group in GROUPS)

    return rf"""## Наблюдаемый ценовой исход и условный путь владельца

Сопоставление выполнено после фиксации составов и порогов. Два среза содержат {count_label(summary['membership_rows'])} мест. На {summary['signals']} сигналах это {count_label(summary['unique_key_dates'])} уникальная пара «сигнал и выпуск». Цена считается известной при допустимом статусе S03, точном календарном конце и доступности строго после 16:00 по Нью-Йорку и до 00:00 UTC 2022-01-01. Полнота пути взята из отдельного слоя S04. В таблице каждая ячейка показывает число известных и неизвестных ценовых исходов

| Срез | Знаменатель по ключам | COMPLETE | INCOMPLETE | CENSORED | NO_LAYER |
| --- | ---: | ---: | ---: | ---: | ---: |
{cross_grid}

У {count_label(union['known_without_complete'])} из {count_label(union['known'])} известных ценовых исходов нет полного пути S04 ({rate_label(Fraction(union['known_without_complete'], union['known']))}%). Все {count_label(union['paths']['COMPLETE']['known'])} полных путей имеют наблюдаемый ценовой исход. Среди {union['unknown']} неизвестных исходов {unknown_price} относятся к отсутствующей конечной котировке и {unknown_other} к непригодной котировке или источнику. У {union['paths']['NO_LAYER']['unknown']} из этих строк слой S04 отсутствует, у оставшейся есть неполный путь. Для {cash_example['key']} в нем отмечен дивиденд с плановым сроком {cash_example['reported_events'][0]['payable_on']}. Сам путь оканчивается {cash_example['path_end']}. Для закрытия S03 на {cash_example['end_expected']} пригодная котировка отсутствует. Метка S03 и попадание в порог остаются UNKNOWN [Перекрестная таблица](cross.csv), [неизвестные строки](unknown.csv)

На {count_label(boundaries['entry_minus_signal']['comparable'])} парах с доступным входом S04 он позже сигнала на 1-4 календарных дня. Из {count_label(boundaries['holder_end_minus_expected']['comparable'])} пар с концом пути и ожидаемым концом S03 у {count_label(boundaries['holder_end_minus_known_end']['comparable'])} известен сам ценовой исход. На каждой из них конец S04 позже конца S03 на 1-4 дня. Например, у {dates_example['key']} ценовой интервал идет от сигнала {dates_example['signal']} до {dates_example['price_end']}, а условный путь от {dates_example['holder_entry']} до {dates_example['holder_end']}. На последнем сигнале {edge['first_signal']} все 32 ценовых исхода известны на {edge['first_outcome_end']}, при этом 29 путей S04 цензурированы и три отсутствуют

## Что меняется при ограничении наблюдаемой части

Для каждого выпуска попадание определено как следующее изменение цены не выше шестого по величине снизу из 60 предыдущих изменений. Если из $m$ допустимых выпусков попаданий $h$, числитель совместного события на дате равен $h(h-1)/2$, знаменатель $m(m-1)/2$. Доли в таблице вычислены по суммам числителей и знаменателей отдельно для каждого среза. Средний столбец использует исходные пары на тех же датах, где есть хотя бы одна пара с двумя известными исходами и двумя COMPLETE

| Срез | Все известные пары | Известные пары на общих датах | Известные пары с двумя COMPLETE | Смена дат, п.п. | Смена пар на общих датах, п.п. |
| --- | ---: | ---: | ---: | ---: | ---: |
{pair_grid}

Суммарное изменение против исходных известных пар составляет {rate_label(first['total_delta'], signed=True)} п.п. у FIRST и {rate_label(last['total_delta'], signed=True)} п.п. у LAST. При условии двух COMPLETE в каждом срезе доступны {first['matched_dates']} дат из {first['signals']}. Выбывают {normal_span['dates']} сигналов с {normal_span['first_signal']} по {normal_span['last_signal']} из-за отсутствия слоя и сигнал {edge['first_signal']} на правой границе. Для исходов 2008 года исключено {count_label(first2008['known_den'])} пар FIRST и {count_label(last2008['known_den'])} пар LAST. Совместных попаданий среди них было {first2008['known_num']} и {last2008['known_num']}. Их вклад в общую разность составляет {rate_label(first2008['pooled_total_delta_contribution'], signed=True)} и {rate_label(last2008['pooled_total_delta_contribution'], signed=True)} п.п. соответственно. В 2020 году у FIRST сохранены все {first2020['complete_num']} событий при сокращении знаменателя с {count_label(first2020['known_den'])} до {count_label(first2020['complete_den'])}. У LAST сохранены все {last2020['complete_num']} при сокращении с {count_label(last2020['known_den'])} до {count_label(last2020['complete_den'])} [Вклад по годам исхода](pair_years.csv)

У LAST на сигнале {date_example['signal']} числитель остается {date_example['complete_joint_events']}, знаменатель меняется с {date_example['known_pairs']} до {date_example['complete_pairs']}. В сумме по общим датам доля растет в обоих срезах. Если держать исходные веса дат по числу известных пар, замена пар меняет долю на {rate_label(first['within_date_pair_delta'], signed=True)} п.п. у FIRST и {rate_label(last['within_date_pair_delta'], signed=True)} п.п. у LAST. Остаток от перераспределения числа пар между теми же датами равен {rate_label(first['date_reweight_delta'], signed=True)} и {rate_label(last['date_reweight_delta'], signed=True)} п.п. При равном весе каждой из общих дат изменения составляют {rate_label(first['equal_date_pair_delta'], signed=True)} и {rate_label(last['equal_date_pair_delta'], signed=True)} п.п. [Числители и знаменатели по датам](pair_dates.csv)

Требование двух полных путей использует сведения, добавленные после фиксации срезов. Это диагностика отбора для перекрывающихся дат архива разработки. Для фактического исполнения, начисления и расходуемости денег сохраняется UNKNOWN
"""


def output_number(value):
    return float(value) if isinstance(value, Fraction) else value


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({field: output_number(value) for field, value in row.items()} for row in rows)


def write_json(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, default=float) + "\n", encoding="utf-8",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    try:
        inputs = verify_inputs(args.repo)
        packets, memberships, signals = load_thresholds(args.repo / PREFIX / "frame/thresholds.csv.gz")
        outcomes, values = load_outcomes(args.repo / PREFIX / "shared/outcomes.csv", memberships, signals)
        paths, events = load_holder_layer(args.repo / R111, memberships)
        tables, summary = analyze(packets, memberships, signals, outcomes, values, paths, events)
        summary["inputs"] = inputs
        section = build_section(summary, tables)
    except (OSError, EOFError, ValueError, csv.Error, ZoneInfoNotFoundError) as error:
        status = "UNKNOWN" if isinstance(error, (FileNotFoundError, InputMissing)) else "STOP"
        if isinstance(error, OSError):
            message = "вход недоступен" if status == "UNKNOWN" else "ошибка чтения входа"
        else:
            message = str(error)
        write_json(args.output / "summary.json", {
            "status": status, "reason": message, "scope": SCOPE, "input_revision": INPUT_REVISION,
        })
        (args.output / "section.md").write_text(f"{status} - {message}\n", encoding="utf-8")
        print(f"{status} - {message}", file=sys.stderr)
        return 2
    for name, rows in tables.items():
        write_csv(args.output / f"{name}.csv", rows)
    (args.output / "section.md").write_text(section, encoding="utf-8")
    write_json(args.output / "summary.json", summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
