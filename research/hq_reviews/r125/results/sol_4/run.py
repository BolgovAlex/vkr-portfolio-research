"""Потоковый расчет причин и разброса месячных изменений R125."""

import argparse
import csv
import json
import sys
from collections import Counter, deque
from importlib.util import module_from_spec, spec_from_file_location
from math import isfinite
from pathlib import Path
from statistics import pstdev

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import GENERAL_REASONS, SOURCES, UNAVAILABLE, _common_reason, change

CYCLE = Path("research/hq_reviews/r125")
BASE = "08b65564c930d092ecaf4208ed66d5c1c1986124"
UNKNOWN = "UNKNOWN"
WINDOW = 60
AAPL_CASES = {"1991-11-29": "AAPL_FIRST_INTERVAL", "1995-01-31": "AAPL_1995_01"}
COUNT_FIELDS = (
    "rows", "known_changes", "general_pass", "general_blocked", "start_no_close", "end_outside",
    "end_no_close", "event_crossing", "raw_crossing", "price_unavailable", "provider_mismatch",
    "raw_provider_mismatch", "missing_after_general", "excluded_after_general", "invalid_after_general",
    "raw_missing_any", "raw_missing_left", "raw_missing_right", "raw_excluded_any", "raw_invalid_any",
)


def _load_pairs(root):
    spec = spec_from_file_location("_r125_approved_reader", root / CYCLE / "pairs.py")
    if spec is None or spec.loader is None:
        raise ValueError("Не найден reader R125")
    pairs = module_from_spec(spec)
    spec.loader.exec_module(pairs)
    if frozenset(pairs.SOURCES) != SOURCES:
        raise ValueError("Список поставщиков отличается от контракта")
    return pairs


def _public_example(row):
    common = _common_reason(row)
    if common:
        return common, None
    if row["sessions"] != 21:
        return "CALENDAR_NOT_21", None
    endpoint = row["endpoint"]
    if endpoint is None:
        return "MISSING_S03_ENDPOINT", None
    if type(endpoint) not in (int, float) or not isfinite(endpoint):
        raise ValueError("Некорректное публичное значение R124")
    return "OK", endpoint


def _example(case, row, reason):
    s03_reason, s03_value = _public_example(row)
    return {
        "case": case, **{key: row[key] for key in ("start", "end", "ticker", "start_seen", "end_status",
                                                   "crossing", "left", "right", "sessions")},
        "new_series_status": reason, "s03_status": s03_reason, "s03_public_value": s03_value,
    }


def _absent_example():
    return {
        "case": "FIRST_DIFFERENT_ALLOWED_PROVIDERS", "start": None, "end": None, "ticker": None,
        "start_seen": None, "end_status": None, "crossing": None, "left": None, "right": None,
        "sessions": None, "new_series_status": "ABSENT_IN_TAPE", "s03_status": None, "s03_public_value": None,
    }


def _interval(start, end, rows, examples):
    reasons = Counter()
    counts = Counter()
    values = []
    seen = set()
    for row in sorted(rows, key=lambda item: item["ticker"]):
        ticker = row["ticker"]
        if row["start"] != start or row["end"] != end or ticker in seen:
            raise ValueError("Строки месяца содержат чужую дату или повтор ключа")
        seen.add(ticker)
        verdict = change(row)
        reason = verdict["reason"]
        reasons[reason] += 1
        left, right = row["left"], row["right"]
        states = {left, right}
        mixed = states <= SOURCES and len(states) == 2
        counts["raw_crossing"] += row["crossing"]
        counts["raw_provider_mismatch"] += mixed
        counts["raw_missing_any"] += "MISSING" in states
        counts["raw_missing_left"] += left == "MISSING"
        counts["raw_missing_right"] += right == "MISSING"
        counts["raw_excluded_any"] += "EXCLUDED" in states
        counts["raw_invalid_any"] += "INVALID" in states
        if reason not in GENERAL_REASONS and states & UNAVAILABLE:
            counts["price_unavailable"] += 1
            counts["missing_after_general"] += "MISSING" in states
            counts["excluded_after_general"] += "EXCLUDED" in states
            counts["invalid_after_general"] += "INVALID" in states
        if reason == "OK":
            values.append(verdict["value"])
        if ticker == "AAPL" and start in AAPL_CASES:
            case = AAPL_CASES[start]
            examples[case] = _example(case, row, reason)
        mismatch_case = "FIRST_DIFFERENT_ALLOWED_PROVIDERS"
        if mixed and mismatch_case not in examples:
            examples[mismatch_case] = _example(mismatch_case, row, reason)

    counts["general_blocked"] = sum(reasons[name] for name in GENERAL_REASONS)
    counts["rows"] = len(rows)
    counts["general_pass"] = counts["rows"] - counts["general_blocked"]
    counts["known_changes"] = len(values)
    counts["provider_mismatch"] = reasons["PROVIDER_MISMATCH"]
    for name in GENERAL_REASONS:
        counts[name.lower()] = reasons[name]
    if counts["general_pass"] != counts["known_changes"] + counts["price_unavailable"] + counts["provider_mismatch"]:
        raise ValueError("Причины месячного блока не покрывают знаменатель")
    monthly = {
        "start": start, "end": end, **{key: counts[key] for key in COUNT_FIELDS},
        "std_population_pp": round(100 * pstdev(values), 6) if len(values) > 1 else None,
    }
    return monthly, reasons


def _group(months):
    return {
        "months": len(months), "first_start": months[0]["start"], "last_start": months[-1]["start"],
        "last_end": months[-1]["end"],
        **{key: sum(row[key] for row in months) for key in COUNT_FIELDS},
    }


def _window(months, signal, calendar, indexes):
    idx = indexes[signal]
    if len(months) != WINDOW or [r["start"] for r in months] != calendar[idx - 61:idx - 1]:
        raise ValueError("Календарь стартов окна отличается от 60 месяцев R124")
    if [r["end"] for r in months] != calendar[idx - 60:idx]:
        raise ValueError("В окно попало закрытие за разрешенной границей")
    sizes = _group(months)
    return {"asof": signal, **sizes}


def _calculate(pairs, data_root):
    signals = pairs.signals()
    expected = pairs.span(pairs.LAST)
    calendar = pairs.tape.dates(pairs.LAST)
    indexes = {day: idx for idx, day in enumerate(calendar)}
    if len(signals) != 300 or len(expected) != 359:
        raise ValueError("Ожидаются 359 пар и 300 дат решений")
    months, reasons, windows = [], [], []
    examples = {}
    rolling = deque(maxlen=WINDOW)
    for ordinal, (start, end, rows, _) in enumerate(pairs.blocks(pairs.LAST, data_root)):
        if ordinal >= len(expected) or expected[ordinal] != start or calendar[indexes[start] + 1] != end:
            raise ValueError("Нарушена последовательность точных закрытий")
        recap, counts = _interval(start, end, rows, examples)
        months.append(recap)
        reasons.extend({"start": start, "end": end, "reason": name, "rows": count}
                       for name, count in sorted(counts.items()) if count)
        rolling.append(recap)
        if len(rolling) == WINDOW:
            windows.append(_window(rolling, signals[len(windows)], calendar, indexes))
    if len(months) != 359 or len(windows) != 300 or not set(AAPL_CASES.values()) <= examples.keys():
        raise ValueError("Не хватает пар, окон или контрольных меток")
    examples.setdefault("FIRST_DIFFERENT_ALLOWED_PROVIDERS", _absent_example())
    return months, reasons, windows, list(examples.values())


def _encode(obj):
    if obj is None:
        return UNKNOWN
    if isinstance(obj, dict):
        return {key: _encode(value) for key, value in obj.items()}
    if isinstance(obj, list):
        return [_encode(value) for value in obj]
    return obj


def _csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(_encode(rows))


def _n(number):
    return f"{number:,}".replace(",", " ")


def _pct(number, total):
    return f"{100 * number / total:.3f}".replace(".", ",") + "%"


def section(summary):
    total, early, late = (summary[name] for name in ("all_months", "first_60", "last_60"))
    aapl1, aapl2, mismatch = (summary["examples"][case] for case in (
        "AAPL_FIRST_INTERVAL", "AAPL_1995_01", "FIRST_DIFFERENT_ALLOWED_PROVIDERS",
    ))
    first_month = summary["first_nonempty_month"]
    first_spread = ""
    if first_month is not None and first_month["std_population_pp"] is not None:
        spread = f"{first_month['std_population_pp']:.3f}".replace(".", ",")
        first_spread = (
            f". Первый срез с изменениями {first_month['start']} дал {first_month['known_changes']} "
            f"известных значений со стандартным отклонением {spread} процентного пункта"
        )
    reports = [
        "# Месячное изменение между двумя архивными закрытиями",
        "",
        f"Исходная очередь содержит {_n(total['rows'])} строк на {total['months']} стартах. Получено "
        f"{_n(total['known_changes'])} изменений скорректированной цены. Значение равно проверенному отношению "
        "двух закрытий за вычетом единицы и выражено в долях. Месячный разброс в таблице измерен стандартным "
        "отклонением по всем известным значениям месяца в процентных пунктах. "
        f"В первых {summary['empty_intervals_at_start']} интервалах изменений нет{first_spread}",
        "",
        f"Общий допуск остановил {_n(total['general_blocked'])} строк. Из них {total['start_no_close']} "
        f"пришлось на пропуск начального закрытия, {total['end_outside']} на выход из состава и {total['end_no_close']} "
        f"на пропуск конечного закрытия. Все {total['raw_crossing']} событийных отметок пересеклись с этими остановками. "
        f"После общего допуска осталось {_n(total['price_unavailable'])} строк с недопущенной границей пары. "
        "Состояния левой и правой границ сохранены отдельно в таблице причин",
        "",
        "## От первых 60 интервалов к последним 60",
        "",
        "| Интервалы | Очередь | Общий допуск | EXCLUDED после общего допуска | MISSING на любой границе до общего допуска | Известные изменения |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, scope in (("Первые 60", early), ("Последние 60", late)):
        reports.append(
            f"| {label} | {_n(scope['rows'])} | {_n(scope['general_pass'])} "
            f"| {_n(scope['excluded_after_general'])} | {_n(scope['raw_missing_any'])} | {_n(scope['known_changes'])} |"
        )
    reports.extend([
        "",
        "Знаменатель для вклада исключенного источника включает строки, прошедшие общий допуск. "
        f"Доля EXCLUDED упала с {_pct(early['excluded_after_general'], early['general_pass'])} "
        f"до {_pct(late['excluded_after_general'], late['general_pass'])}. "
        f"До общего допуска число MISSING выросло с {early['raw_missing_any']} до {late['raw_missing_any']}, "
        f"после общей проверки осталось {early['missing_after_general']} и {late['missing_after_general']} соответственно",
        "",
        "## Контрольные случаи",
        "",
        f"У AAPL на {aapl1['start']} обе границы новой серии имеют статус {aapl1['left']}. "
        f"На этих {aapl1['sessions']} сессиях отдельная публичная серия S03 дает "
        f"{str(aapl1['s03_public_value']).replace('.', ',')} в долях. Она остается в отдельном поле",
        "",
        f"У AAPL на {aapl2['start']} обе границы новой серии имеют поставщика {aapl2['left']} и изменение допущено. "
        f"В интервале {aapl2['sessions']} сессий, поэтому месячная оценка S03 UNKNOWN по календарному правилу. "
        "Индивидуальное изменение новой серии остается в локальном расчете",
        "",
        "Два разных разрешенных поставщика на границах дают PROVIDER_MISMATCH при пройденном общем допуске. "
        + ("На ленте такого архивного ключа нет. Граница проверена на вымышленном примере"
           if mismatch["new_series_status"] == "ABSENT_IN_TAPE"
           else f"Первый архивный пример {mismatch['ticker']} {mismatch['start']}, "
                f"поставщики {mismatch['left']} и {mismatch['right']}"),
        "",
        f"Проверены {summary['windows']} последовательных окон по 60 завершенным интервалам. "
        "Дата фактической доступности версии, отсутствие скрытого переноса предыдущей цены и непрерывность "
        "наблюдений между закрытиями остаются UNKNOWN. Применение для торговли и годового прогона STOP",
        "",
        "[Месячные агрегаты](monthly.csv), [причины](reason_counts.csv), [окна](windows.csv), [контрольные случаи](examples.csv)",
    ])
    return "\n".join(reports) + "\n"


def run(root, out, data_root):
    months, reasons, windows, examples = _calculate(_load_pairs(root), data_root)
    first_open = next((index for index, row in enumerate(months) if row["known_changes"]), len(months))
    summary = {
        "base_sha": BASE, "all_months": _group(months), "first_60": _group(months[:WINDOW]),
        "last_60": _group(months[-WINDOW:]), "windows": len(windows),
        "first_window": windows[0], "last_window": windows[-1],
        "empty_intervals_at_start": first_open,
        "first_nonempty_month": months[first_open] if first_open < len(months) else None,
        "examples": {row["case"]: row for row in examples}, "hidden_carry": UNKNOWN,
        "historical_availability": UNKNOWN, "continuous_path": UNKNOWN, "market_run": "STOP",
    }
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in (("monthly", months), ("reason_counts", reasons), ("windows", windows), ("examples", examples)):
        _csv(out / f"{name}.csv", rows)
    (out / "summary.json").write_text(json.dumps(_encode(summary), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("pairs_root", type=Path)
    args = parser.parse_args()
    try:
        run(args.root, args.out, args.pairs_root)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        # Сообщение библиотеки чтения может раскрыть локальный путь
        raise SystemExit(f"STOP при чтении ленты или проверке контракта R125 ({type(exc).__name__})") from None
