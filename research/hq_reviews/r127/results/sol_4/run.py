"""Потоковый расчет покрытия и расхождений месячной версии S02."""

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import pairwise
from math import isfinite
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import changes
from r127 import feed

CYCLE = Path("research/hq_reviews/r127")
BASE = "0ae60260b9727747c706cb16691db4ab6fca12e6"
BEGIN = "1991-11-29"
HISTORY_END = "2021-10-29"
INCLUDE = ("adjusted", "history", "funds")
UNKNOWN = "UNKNOWN"
PUBLIC_KEYS = frozenset(("AAPL", "IBM", "JPM", "MSFT", "KO", "WBA", "ATVI"))
TOTALS = (
    "rows", "s02_windows", "s02_known", "s02_lost_at_21", "baseline_rows", "prior_known",
    "prior_gaps", "s02_common", "unique_gain", "remaining_gaps", "gain_lost_at_21",
)
BOUNDARY = ("same_value", "different_value", "different_source", "no_comparable_edge")
TRANSITIONS = ("END_OUTSIDE", "CUSIP_DISAPPEARED", "CUSIP_CHANGED", "PROVIDER_TICKER_CHANGED",
               "SOURCE_CHANGED", "EVENT_CROSSING", "SHARED_PROVIDER_TICKER")
SINGLE_GATES = ("EVENT_CROSSING", "SOURCE_CHANGED", "OUTSIDE_CONDITIONAL_TIME", "UNKNOWN_CONDITIONAL_TIME")


def _era(end):
    if end < "2000-01-01":
        return "BEFORE_2000"
    return "2000_2009" if end < "2010-01-01" else "FROM_2010"


def _history(current, answers):
    seen = {}
    for row in current["history"]:
        ticker = row["ticker"]
        if row["start"] != current["start"] or row["end"] != current["day"] or ticker in seen:
            raise ValueError("history: неверная дата или дубль")
        versions = row["estimates"]
        if set(versions) != set(feed.NAMES):
            raise ValueError("history: набор прежних версий нарушен")
        seen[ticker] = versions
    expected = current["day"] <= HISTORY_END
    if (expected and seen.keys() != answers.keys()) or (not expected and seen):
        raise ValueError("history: изменился исторический знаменатель")
    return seen


def _sign(a, b):
    if (a == 0) != (b == 0):
        return "one_zero"
    if min(a, b) < 0 < max(a, b):
        return "opposite_sign"
    return "same_sign"


def _window_key(row):
    return row["ticker"], row["security_id"], row["provider_ticker"]


def _edge_echo(previous, current, answers):
    older = {_window_key(row): row["bars"][-1] for row in previous["adjusted"] if row["bars"]}
    counts = Counter()
    for row in current["adjusted"]:
        ticker = row["ticker"]
        if ticker not in answers or answers[ticker]["value"] is None:
            continue
        left_old = older.get(_window_key(row))
        left = row["bars"][0]
        if left_old is None or left_old[2] is not True:
            counts["no_comparable_edge"] += 1
        elif left_old[1] != left[1]:
            counts["different_source"] += 1
        elif left_old[0] != left[0]:
            counts["different_value"] += 1
        else:
            counts["same_value"] += 1
    return counts


def _example(s, e, n, ticker, result, old):
    return {
        "start": s, "end": e, "sessions_after_start": n, "ticker": ticker, "s02_status": result["reason"],
        **{name: old[name]["reason"] for name in feed.NAMES},
    }


def _month(previous, current, counts_by_version, recurrence, cases):
    s, e = previous["day"], current["day"]
    n = len(current["span"]) - 1
    answers = changes(previous, current)
    history = _history(current, answers)
    scored = e <= HISTORY_END
    applies = feed.FIRST <= s <= feed.LAST
    era = _era(e)
    stock = Counter(rows=len(answers), s02_windows=len(current["adjusted"]), baseline_rows=len(history))
    reasons = Counter()
    for ticker, result in answers.items():
        value = result["value"]
        known = value is not None
        stock["s02_known"] += known
        stock["s02_lost_at_21"] += known and n != 21
        reasons["ALL_STARTS", "PRIMARY", result["reason"]] += 1
        for blocker in result["blockers"]:
            reasons["ALL_STARTS", "BLOCKER", blocker] += 1
        if len(result["blockers"]) == 1 and result["reason"] in SINGLE_GATES:
            reasons["ALL_STARTS", "SOLE_WINDOW_BLOCKER", result["reason"]] += 1
        if not scored:
            continue
        old = history[ticker]
        prior_known = any(item["value"] is not None for item in old.values())
        gain = known and not prior_known
        missing = not (known or prior_known)
        stock["prior_known"] += prior_known
        stock["prior_gaps"] += not prior_known
        stock["s02_common"] += known and prior_known
        stock["unique_gain"] += gain
        stock["remaining_gaps"] += missing
        stock["gain_lost_at_21"] += gain and n != 21
        if missing:
            reasons["REMAINING_HISTORY", "PRIMARY", result["reason"]] += 1
            for name in result["blockers"]:
                reasons["REMAINING_HISTORY", "BLOCKER", name] += 1
                recurrence[name][ticker].append(e)
            if len(result["blockers"]) == 1 and result["reason"] in SINGLE_GATES:
                reasons["REMAINING_HISTORY", "SOLE_WINDOW_BLOCKER", result["reason"]] += 1
        if ticker in PUBLIC_KEYS and (known or missing):
            label = "NEW" if gain else "ALREADY_COVERED" if known else "FIRST_RESIDUAL"
            example = _example(s, e, n, ticker, result, old)
            if label not in cases or (e, ticker) < (cases[label]["end"], cases[label]["ticker"]):
                cases[label] = example
        if not known:
            continue
        for version in feed.NAMES:
            comparator = old[version]["value"]
            if comparator is None:
                continue
            label = _sign(value, comparator)
            for group in ("ALL", era, f"SESSIONS_{n}"):
                comp = counts_by_version[group, version]
                comp["common"] += 1
                comp["exact_equal"] += value == comparator
                comp[label] += 1
                comp["sum_abs_difference"] += abs(value - comparator)
    boundary = _edge_echo(previous, current, answers)
    if sum(boundary.values()) != stock["s02_known"]:
        raise ValueError("Не все оценки сведены с диагностикой края")
    recap = {
        "start": s, "end": e, "era": era, "sessions_after_start": n, "history": scored, "after_signal": applies,
        **{key: stock[key] if scored or key in TOTALS[:5] else None for key in TOTALS},
        **{f"edge_{key}": boundary[key] for key in BOUNDARY},
    }
    return answers, recap, reasons


def _aggregate(months):
    return {
        "months": len(months),
        **{key: sum(row[key] for row in months if row[key] is not None) for key in TOTALS},
        **{f"edge_{key}": sum(row[f"edge_{key}"] for row in months) for key in BOUNDARY},
    }


def _scopes(months):
    return {
        "UNION": months,
        "HISTORY": [row for row in months if row["history"]],
        "AFTER_SIGNAL": [row for row in months if row["after_signal"]],
    }


def _coverage(scopes):
    rows = []
    for scope, months in scopes.items():
        rows.append({"scope": scope, "dimension": "TOTAL", "group": "ALL", **_aggregate(months)})
        for dimension in ("era", "sessions_after_start"):
            for group in sorted({r[dimension] for r in months}):
                picked = [r for r in months if r[dimension] == group]
                rows.append({"scope": scope, "dimension": dimension, "group": group, **_aggregate(picked)})
    return rows


def _comparisons(counters, historic_months):
    groups = ("ALL", "BEFORE_2000", "2000_2009", "FROM_2010",
              *(f"SESSIONS_{i}" for i in sorted({r["sessions_after_start"] for r in historic_months})))
    rows = []
    for group in groups:
        for name in feed.NAMES:
            c = counters[group, name]
            avg = 10_000 * c["sum_abs_difference"] / c["common"] if c["common"] >= 3 else None
            rows.append({
                "group": group, "prior_version": name,
                **{field: c[field] for field in ("common", "exact_equal", "same_sign", "opposite_sign", "one_zero")},
                "mean_absolute_difference_bp": round(avg, 6) if avg is not None and isfinite(avg) else None,
            })
    return rows


def _recurrence(recurrence):
    return [
        {
            "reason": name, "keys": sum(map(len, by_ticker.values())),
            "months_affected": len({month for dates in by_ticker.values() for month in dates}),
            "distinct_labels": len(by_ticker), "labels_affected_multiple_months": sum(len(dates) > 1 for dates in by_ticker.values()),
            "max_months_one_label": max(map(len, by_ticker.values())),
        }
        for name, by_ticker in sorted(recurrence.items())
    ]


def _walk(data_root):
    calendar = feed.sessions(feed.END)
    position = {day: index for index, day in enumerate(calendar)}
    months, reasons = [], []
    comparisons = defaultdict(Counter)
    recurring = defaultdict(lambda: defaultdict(list))
    cases = {}
    prefix_case = None
    for previous, current in pairwise(feed.frames(feed.END, data_root, include=INCLUDE, first=BEGIN)):
        s, e = previous["day"], current["day"]
        if current["span"] != calendar[position[s]:position[e] + 1]:
            raise ValueError("span: расхождение с префиксом XNYS")
        answers, recap, diagnostics = _month(previous, current, comparisons, recurring, cases)
        months.append(recap)
        reasons.extend({"start": s, "end": e, "scope": scope, "kind": kind, "reason": reason, "rows": count}
                       for (scope, kind, reason), count in sorted(diagnostics.items()))
        if prefix_case is None and recap["s02_known"]:
            prefix_case = (s, e, answers)
    scopes = _scopes(months)
    totals = {name: _aggregate(rows) for name, rows in scopes.items()}
    if [totals[scope]["months"] for scope in ("UNION", "HISTORY", "AFTER_SIGNAL")] != [361, 359, 300]:
        raise ValueError("Пройденная сетка отличается от контракта")
    if (totals["HISTORY"]["rows"], totals["HISTORY"]["prior_gaps"], totals["UNION"]["s02_windows"]) != (179891, 33624, 64566):
        raise ValueError("Разошлись исходные знаменатели R127")
    if prefix_case is not None:
        s, e, expected = prefix_case
        previous, current = feed.frames(e, data_root, include=INCLUDE, first=s)
        if changes(previous, current) != expected:
            raise ValueError("Изменился ответ физического префикса")
    return {
        "months": months, "reasons": reasons, "coverage": _coverage(scopes),
        "comparisons": _comparisons(comparisons, scopes["HISTORY"]), "recurring_losses": _recurrence(recurring),
        "controls": [{"case": case, **values} for case, values in sorted(cases.items())],
        "totals": totals, "prefix": {"start": prefix_case[0], "end": prefix_case[1], "status": "PASS"} if prefix_case else None,
    }


def _summary(root, result):
    causes = Counter()
    for row in result["reasons"]:
        causes[row["scope"], row["kind"], row["reason"]] += row["rows"]
    return {
        "base_sha": BASE,
        "role_manifest_sha256": sha256((root / CYCLE / "sol_4.sha256").read_bytes()).hexdigest(),
        "local_manifest_sha256": sha256((root / CYCLE / "local.sha256").read_bytes()).hexdigest(),
        "totals": result["totals"], "comparisons": [r for r in result["comparisons"] if r["group"] == "ALL"],
        "remaining_by_blocker": result["recurring_losses"], "controls": result["controls"],
        "transition_counts": {name: causes["ALL_STARTS", "BLOCKER", name] for name in TRANSITIONS},
        "sole_window_blockers_on_old_gaps": {name: causes["REMAINING_HISTORY", "SOLE_WINDOW_BLOCKER", name]
                                            for name in SINGLE_GATES},
        "after_history": [r for r in result["months"] if not r["history"]],
        "physical_prefix": result["prefix"], "historical_basis": UNKNOWN, "strict_availability": UNKNOWN,
        "wide_market": "STOP", "market_run": "STOP",
    }


def _n(value):
    return f"{value:,}".replace(",", " ")


def _section(summary):
    hist, after, whole = (summary["totals"][scope] for scope in ("HISTORY", "AFTER_SIGNAL", "UNION"))
    checks = {r["prior_version"]: r for r in summary["comparisons"]}
    snapshot, old_s03 = (checks[name] for name in ("snapshot", "s03"))
    remaining = {row["reason"]: row for row in summary["remaining_by_blocker"]}
    ids, exits = (remaining[k] for k in ("NO_CUSIP_BOTH", "END_OUTSIDE"))
    examples = {row["case"]: row for row in summary["controls"]}
    refusal = examples["FIRST_RESIDUAL"]
    accepted = examples["ALREADY_COVERED"]
    transition = summary["transition_counts"]
    single_gates = summary["sole_window_blockers_on_old_gaps"]
    last_two = ", ".join(f"{r['end']} - {r['s02_known']}" for r in summary["after_history"])
    return "\n".join([
        "# Что добавил дневной ряд S02 к месячной истории США",
        "",
        f"На {hist['months']} исторических интервалах S02 дал {_n(hist['s02_known'])} ответов. "
        f"Все эти ключи уже имели хотя бы одну из шести прежних оценок. Прирост составил {hist['unique_gain']} "
        f"из {_n(hist['prior_gaps'])} пропусков. Число старых ключей с оценкой остается {_n(hist['prior_known'])} "
        f"из {_n(hist['rows'])}",
        "",
        "| Сетка | Месяцы | Строки старта | Оценки S02 | Потеря оценок S02 при требовании 21 сессии |",
        "| --- | ---: | ---: | ---: | ---: |",
        *(f"| {label} | {r['months']} | {_n(r['rows'])} | {_n(r['s02_known'])} | {_n(r['s02_lost_at_21'])} |"
          for label, r in (("История", hist), ("После решений", after), ("Уникальные пары обеих сеток", whole))),
        "",
        f"На объединенной сетке проверено {_n(whole['s02_windows'])} окон S02. Сетка после решений доходит "
        f"до декабря 2021 года. Число ответов на двух последних закрытиях {last_two}. "
        "Прежних шести версий на этих двух парах в описи нет",
        "",
        f"На {_n(snapshot['common'])} пересечениях с snapshot точно совпали {_n(snapshot['exact_equal'])} значений, "
        f"противоположные знаки встретились {snapshot['opposite_sign']} раз. Для S03 это "
        f"{_n(old_s03['exact_equal'])} точных совпадений из {_n(old_s03['common'])} и {old_s03['opposite_sign']} "
        "противоположных знаков. Средние абсолютные разности даны в б.п. для общих ключей каждой пары версий. "
        "Разрезы по длине месяца и по году конечного закрытия приведены в таблицах",
        "",
        f"В остатке у {_n(ids['keys'])} ключей нет CUSIP на обоих краях, причина встречается в "
        f"{ids['months_affected']} месяцах. Из состава к правому краю вышли {exits['keys']} ключей с пропуском "
        f"за {exits['months_affected']} месяцев. Таблица повторений считает метки с тем же препятствием "
        "в нескольких месяцах. Один ключ может иметь несколько препятствий",
        "",
        f"На объединенной сетке число выходов {transition['END_OUTSIDE']}, "
        f"исчезновений CUSIP {transition['CUSIP_DISAPPEARED']}, смен CUSIP {transition['CUSIP_CHANGED']}. "
        f"Смен метки поставщика на сопоставимых краях {transition['PROVIDER_TICKER_CHANGED']}, "
        f"смен источника внутри проверяемого окна {transition['SOURCE_CHANGED']}. "
        f"Если по отдельности убрать проверку событий, смены источника или условного времени, верхняя граница "
        f"прироста на старых пропусках равна {sum(single_gates.values())}. Рабочий ряд рассчитан по полному допуску",
        "",
        f"По объединенной сетке у {_n(whole['edge_same_value'])} допущенных оценок повторенная левая отметка "
        "совпала на том же ключе и у того же источника в соседнем окне. Сопоставление проверяет записанные "
        "закрытия. История корректировки, доступность версии на сигнале и пригодность для исполнения остаются UNKNOWN",
        "",
        f"Контрольный отказ {refusal['ticker']} {refusal['start']}-{refusal['end']} имеет статус "
        f"{refusal['s02_status']} и остается без оценки. У {accepted['ticker']} "
        f"{accepted['start']}-{accepted['end']} окно на {accepted['sessions_after_start']} сессиях прошло "
        "архивный допуск, этот ключ уже входил в прежнее покрытие. Значения из двух рядов сохраняются раздельно",
        "",
        "Число лет торговли этим расчетом не изменяется. Широкая совокупность и торговый прогон STOP",
        "",
        "[Месяцы](months.csv), [агрегаты](coverage.csv), [сравнение версий](comparisons.csv), "
        "[причины и переходы](reasons.csv), [повторяющиеся потери](recurring_losses.csv), [контрольные случаи](controls.csv)",
    ]) + "\n"


def _encode(obj):
    if obj is None:
        return UNKNOWN
    if isinstance(obj, dict):
        return {key: _encode(value) for key, value in obj.items()}
    if isinstance(obj, list):
        return [_encode(value) for value in obj]
    return obj


def run(root, out, data_root):
    result = _walk(data_root)
    summary = _summary(root, result)
    out.mkdir(parents=True, exist_ok=False)
    for name in ("months", "coverage", "comparisons", "reasons", "recurring_losses", "controls"):
        rows = result[name]
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(_encode(rows))
    (out / "summary.json").write_text(json.dumps(_encode(summary), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(_section(summary), encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data_root", type=Path)
    args = parser.parse_args()
    try:
        run(args.root, args.out, args.data_root)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f"STOP при чтении ленты или проверке контракта R127 ({type(exc).__name__})") from None
