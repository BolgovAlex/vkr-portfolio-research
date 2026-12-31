"""Потоковый отчет о совместной предыстории на 300 сигналах"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3])]

from api import LINK_REASONS, MAX_NAMES, MIN_NAMES, WINDOW, prepare, select_panel
from r130 import feed

REV = "ae882462a7a5e5ad1d3265aaddb505b2a3477b06"
R129_CONTROL = Path("research/hq_reviews/r129/acceptance/output/summary.json")
THRESHOLDS = (36, 48, 60)
METHODS = ("V16", "J16")
DECISIONS = 300

MONTH_FIELDS = (
    "signal", "end", "sample", "threshold", "candidates",
    "v16_count", "v16_common", "v16_status", "v16_cash",
    "j16_count", "j16_common", "j16_status", "j16_cash",
    "v16_only", "j16_only", "replacements", "j16_base_only", "j16_sample_only",
    "v16_common_delta_vs_base", "j16_common_delta_vs_base",
)
IDENTITY_FIELDS = (
    "signal", "end", "members", "core", "full", "candidates", "candidate_months",
    *(sample.lower() for sample in feed.SAMPLES), "early_added", "early_removed", "any_added",
    *(reason.lower() for reason in LINK_REASONS),
)
REORDER_FIELDS = (
    "signal", "end", "sample", "threshold", "j16_count", "j16_common",
    "alternative_count", "alternative_common", "alternative_status", "original_only", "alternative_only",
)
COVERAGE_FIELDS = (
    "sample", "threshold", "method", "dates", "ready", "small", "history_short",
    "first_ready_signal", "first_unready_signal", "first_gap_after_ready",
    "longest_months", "longest_start", "longest_end", "years_12", "years", "mean_cash",
)


def _identity_row(signal, end, order, masks, reasons):
    members = signal["members"]
    return {
        "signal": signal["day"],
        "end": end,
        "members": len(members),
        "core": sum(feed.eligible(row, 8) for row in members.values()),
        "full": sum(feed.eligible(row, 11) for row in members.values()),
        "candidates": len(order),
        "candidate_months": len(order) * WINDOW,
        **{sample.lower(): sum(mask.bit_count() for mask in masks[sample].values()) for sample in feed.SAMPLES},
        "early_added": sum((masks["EARLY"][key] & ~masks["BASE"][key]).bit_count() for key in order),
        "early_removed": sum((masks["BASE"][key] & ~masks["EARLY"][key]).bit_count() for key in order),
        "any_added": sum((masks["ANY"][key] & ~masks["BASE"][key]).bit_count() for key in order),
        **{reason.lower(): reasons[reason] for reason in LINK_REASONS},
    }


def _cash(signal, selected, by_size):
    size = len(selected)
    if size not in by_size:
        by_size[size] = 1 - sum(feed.shares(signal, selected).values(), Fraction())
    return by_size[size]


def _v16_status(size, periods, threshold):
    if size < MIN_NAMES:
        return "THIN" if size else "EMPTY"
    return "OK" if periods >= threshold else "HISTORY_SHORT"


def _month(signal, end, sample, threshold, order, result, base, by_size):
    v16 = order[:MAX_NAMES]
    j16 = result["selected"]
    left, right, base_selected = set(v16), set(j16), set(base["selected"])
    removed, added = len(left - right), len(right - left)
    return {
        "signal": signal["day"], "end": end, "sample": sample, "threshold": threshold, "candidates": len(order),
        "v16_count": len(v16), "v16_common": len(result["baseline"]),
        "v16_status": _v16_status(len(v16), len(result["baseline"]), threshold),
        "v16_cash": _cash(signal, v16, by_size),
        "j16_count": len(j16), "j16_common": len(result["common"]), "j16_status": result["status"],
        "j16_cash": _cash(signal, j16, by_size),
        "v16_only": removed, "j16_only": added, "replacements": min(removed, added),
        "j16_base_only": len(base_selected - right), "j16_sample_only": len(right - base_selected),
        "v16_common_delta_vs_base": len(result["baseline"]) - len(base["baseline"]),
        "j16_common_delta_vs_base": len(result["common"]) - len(base["common"]),
    }


def _reordered(signal, end, sample, original, alternative):
    first, second = set(original["selected"]), set(alternative["selected"])
    return {
        "signal": signal, "end": end, "sample": sample, "threshold": THRESHOLDS[0],
        "j16_count": len(first), "j16_common": len(original["common"]),
        "alternative_count": len(second), "alternative_common": len(alternative["common"]),
        "alternative_status": alternative["status"],
        "original_only": len(first - second), "alternative_only": len(second - first),
    }


def analyze(root):
    if len(feed.DAYS) != DECISIONS or feed.CALENDAR != (*feed.DAYS, feed.END):
        raise ValueError("Нужны 300 сигналов и заключительная дата R130")
    cache = {}
    monthly = []
    identities = []
    reordered = []
    for expected, end, (signal, history) in zip(
        feed.DAYS, feed.CALENDAR[1:], feed.windows(root), strict=True,
    ):
        if signal["day"] != expected:
            raise ValueError(f"{expected}: сигнал расходится с календарем")
        days, order, masks, reasons = prepare(signal, history, cache)
        identities.append(_identity_row(signal, end, order, masks, reasons))
        by_size = {}
        for threshold in THRESHOLDS:
            base = select_panel(days, order, masks["BASE"], threshold)
            for sample in feed.SAMPLES:
                result = base if sample == "BASE" else select_panel(days, order, masks[sample], threshold)
                monthly.append(_month(signal, end, sample, threshold, order, result, base, by_size))
                if threshold == THRESHOLDS[0] and result["status"] != "OK":
                    other = select_panel(days, order, masks[sample], threshold, by_coverage=True)
                    reordered.append(_reordered(signal["day"], end, sample, result, other))
    return monthly, identities, reordered


def _coverage(rows, method):
    group = method.lower()
    status = f"{group}_status"
    ready = Counter()
    years = {row["end"][:4] for row in rows}
    first_ready = first_unready = first_after = None
    longest_start = longest_end = None
    run = maximum = 0
    run_start = None
    for row in rows:
        day = row["signal"]
        if row[status] == "OK":
            first_ready = first_ready or day
            ready[row["end"][:4]] += 1
            if run == 0:
                run_start = day
            run += 1
            if run > maximum:
                maximum, longest_start, longest_end = run, run_start, row["end"]
        else:
            first_unready = first_unready or day
            if first_ready is not None:
                first_after = first_after or day
            run = 0
    return {
        "sample": rows[0]["sample"], "threshold": rows[0]["threshold"], "method": method,
        "dates": len(rows), "ready": sum(ready.values()),
        "small": sum(row[f"{group}_count"] < MIN_NAMES for row in rows),
        "history_short": sum(row[status] == "HISTORY_SHORT" for row in rows),
        "first_ready_signal": first_ready,
        "first_unready_signal": first_unready,
        "first_gap_after_ready": first_after,
        "longest_months": maximum, "longest_start": longest_start, "longest_end": longest_end,
        "years_12": sum(months == 12 for months in ready.values()), "years": len(years),
        "mean_cash": sum(row[f"{group}_cash"] for row in rows) / len(rows),
    }


def _r129_control(path, counts):
    earlier = json.loads(path.read_text(encoding="utf-8"))["modes"]
    result = {}
    for mode, field in (("ALL", "members"), ("CORE", "core"), ("FULL", "full")):
        published = earlier[mode]["selected"]
        actual = sum(row[field] for row in counts)
        if published != actual:
            raise ValueError(f"Исходный счетчик {mode} расходится с R129")
        result[mode] = actual
    return result


def summarize(monthly, identity, reordered, r129):
    coverage = [
        _coverage([row for row in monthly if row["sample"] == sample and row["threshold"] == minimum], method)
        for sample in feed.SAMPLES
        for minimum in THRESHOLDS
        for method in METHODS
    ]
    alternative = {}
    for sample in feed.SAMPLES:
        attempts = [row for row in reordered if row["sample"] == sample]
        successes = [row for row in attempts if row["alternative_status"] == "OK"]
        alternative[sample] = {
            "tested": len(attempts),
            "more_names": sum(row["alternative_count"] > row["j16_count"] for row in attempts),
            "fewer_names": sum(row["alternative_count"] < row["j16_count"] for row in attempts),
            "reached_eight": len(successes),
            "first_success": successes[0] if successes else None,
        }
    restored = {row["signal"] for row in reordered if row["alternative_status"] == "OK"}
    sources = {
        field: sum(row[field] for row in identity)
        for field in ("candidate_months", "base", "early", "any", "early_added", "early_removed", "any_added")
    }
    sources["dates_with_early_addition"] = sum(row["early_added"] > 0 for row in identity)
    first = identity[0]["signal"]
    first_rows = [row for row in monthly if row["signal"] == first]
    size_rows = [row for row in monthly if row["sample"] == "BASE" and row["threshold"] == THRESHOLDS[0]]
    return {
        "source_sha": REV,
        "scope": "DATED_S03_INDEX_HISTORY_MASKS",
        "status": "OK",
        "historical_availability": "UNKNOWN",
        "actual_execution": "UNKNOWN",
        "wide_universe": "STOP",
        "submission": "STOP",
        "decisions": len(identity),
        "history_months": WINDOW,
        "minimum_names": MIN_NAMES,
        "maximum_names": MAX_NAMES,
        "r129_control": r129,
        "source_slots": sources,
        "identity_reasons": {reason: sum(row[reason.lower()] for row in identity) for reason in LINK_REASONS},
        "v16": {
            "selected_rows": sum(row["v16_count"] for row in size_rows),
            "at_least_eight": sum(row["v16_count"] >= MIN_NAMES for row in size_rows),
            "sixteen": sum(row["v16_count"] == MAX_NAMES for row in size_rows),
        },
        "coverage": coverage,
        "alternative_36": alternative,
        "alternative_success_signals": sorted(restored),
        "first_signal": first,
        "first_signal_comparisons": first_rows,
        "last_signal": identity[-1]["signal"],
    }


def _n(value):
    return f"{value:,}".replace(",", " ")


def _section(result):
    coverage = {(row["sample"], row["threshold"], row["method"]): row for row in result["coverage"]}
    table = "\n".join(
        f"| {sample} | {threshold} | {coverage[sample, threshold, 'V16']['ready']} | "
        f"{coverage[sample, threshold, 'J16']['ready']} | "
        f"{coverage[sample, threshold, 'J16']['years_12']} |"
        for sample in feed.SAMPLES for threshold in THRESHOLDS
    )
    early = coverage["EARLY", 36, "J16"]
    base = coverage["BASE", 36, "J16"]
    first_rows = {(row["sample"], row["threshold"]): row for row in result["first_signal_comparisons"]}
    first_early = first_rows["EARLY", 36]
    first_base = first_rows["BASE", 36]
    alternative = result["alternative_36"]["BASE"]
    example = alternative["first_success"]
    example_text = ""
    if example is not None:
        example_text = (
            f" На {example['signal']} стандартный набор включает {example['j16_count']} бумаги, "
            f"диагностический {example['alternative_count']} при {example['alternative_common']} общих месяцах"
        )
    sources = result["source_slots"]
    dates = result["decisions"]
    return f"""# Совместная прошлая история выпусков для H и M

На каждом из {dates} сигналов использованы 60 завершенных пар с окончанием строго до сигнала. Каждая текущая метка получает маску прошлых месяцев только по прямому однозначному совпадению PERMNO или CUSIP со стартовой строкой исторической пары. При конфликте ключей, двух связанных метках или спорном статусе месяц для этой метки пропускается. Для H и M требуется пересечение месяцев всех принятых бумаг

V16 включает до 16 кандидатов по исходному рангу, J16 проходит тот же список и принимает кандидата при сохранении заданного минимума общих месяцев. Готовность означает не менее восьми разных кандидатов и достижение минимума общей истории. Общие месяцы в окне могут быть разделены пропусками. У V16 подходящий размер на {result['v16']['at_least_eight']} из {dates} сигналов. Случаи малого размера и короткой общей истории учтены раздельно

| Версия | Минимум общих месяцев из 60 | V16, дат из {dates} | J16, дат из {dates} | J16, лет с 12 пригодными месяцами из {early['years']} |
| --- | ---: | ---: | ---: | ---: |
{table}

BASE использует snapshot, EARLY берет s03 на заранее определенных месяцах до февраля 1995 и snapshot на остальных. При этом добавлено {_n(sources['early_added'])} доступных ячеек «кандидат на сигнале и прошлый месяц» из {_n(sources['candidate_months'])}. Кандидаты учитываются заново в каждом скользящем окне. При пороге 36 первое пригодное J16 сдвигается с {base['first_ready_signal']} в BASE на {early['first_ready_signal']} в EARLY. На первом сигнале {result['first_signal']} у BASE выбрано {first_base['j16_count']} бумаг, у EARLY {first_early['j16_count']} при {first_early['j16_common']} общих месяцах. V16 на этой дате имеет {first_base['v16_common']} общих месяцев в BASE и {first_early['v16_common']} в EARLY. Сдвиг состава J16 и прирост истории при фиксированном V16 показаны раздельно

Для EARLY при пороге 36 первый разрыв после пригодной даты приходится на {early['first_gap_after_ready']}. Число пригодных решений подряд достигает {early['longest_months']} с сигнала {early['longest_start']} по окончание {early['longest_end']}. Годы из таблицы считаются по окончаниям месяцев. Число месяцев здесь характеризует доступность входов на отдельных датах

На сигналах с J16 меньше восьми проверен один другой порядок при 36 месяцах. Кандидаты идут по убыванию числа известных месяцев, при равенстве сохраняется исходный ранг. В BASE из {alternative['tested']} проверенных дат число бумаг выросло на {alternative['more_names']}, до восьми удалось дойти на {alternative['reached_eight']}.{example_text}

ANY отражает наличие хотя бы одной оценки и дает только проверку обеспеченности. Историческая доступность версии и исполнение имеют статус UNKNOWN. Для подачи и широкого рынка действует STOP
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
    try:
        monthly, identity, reordered = analyze(root)
        result = summarize(monthly, identity, reordered, _r129_control(repo / R129_CONTROL, identity))
    except OSError:
        raise SystemExit("Не удалось прочитать разрешенные входы R130") from None
    manuscript = _section(result)
    output.mkdir(parents=True, exist_ok=False)
    _write_rows(output / "months.csv", MONTH_FIELDS, monthly)
    _write_rows(output / "identity.csv", IDENTITY_FIELDS, identity)
    _write_rows(output / "reordered.csv", REORDER_FIELDS, reordered)
    _write_rows(output / "coverage.csv", COVERAGE_FIELDS, result["coverage"])
    (output / "summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8",
    )
    (output / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py REPO OUTPUT R130_DATA")
    main(*(Path(argument).resolve() for argument in sys.argv[1:]))
