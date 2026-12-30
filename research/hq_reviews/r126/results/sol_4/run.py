"""Сравнить отдельные архивные ответы R126 с публичными рядами R125."""

import argparse
import csv
import json
import sys
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
from itertools import combinations, pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import HISTORY, SOURCES, changes

CYCLE = Path("research/hq_reviews/r126")
BASE = "84f2bd60af58c9714feb08429d73924b8d221dc5"
FIRST_START, LAST_END = "1991-11-29", "1995-01-31"
JANUARY_END = "1992-01-31"
PRIOR = ("s03", "yahoo_long", "fnspid")
VERSIONS = (*PRIOR, *SOURCES)
COMPARISONS = tuple((a, b) for a, b in combinations(VERSIONS, 2) if b in SOURCES)
CONTROLS = ("AAPL", "IBM", "JPM")
CASE_DATES = ("1991-12-31", JANUARY_END, "1992-02-28", "1992-03-31", "1994-03-31", "1994-12-30", LAST_END)
UNKNOWN = "UNKNOWN"


def _known(row, versions):
    return any(row[name]["value"] is not None for name in versions)


def _sign(a, b):
    if a is None or b is None:
        return None
    if (a == 0) != (b == 0):
        return "one_zero"
    if min(a, b) < 0 < max(a, b):
        return "opposite_sign"
    return "same_sign"


def _compare_month(prior, incoming, signs, reasons):
    if prior.keys() != incoming.keys():
        raise ValueError("Разошлись исходные составы двух расчетов")
    recap = Counter(rows=len(prior))
    for ticker, old in prior.items():
        new = incoming[ticker]
        old_known = _known(old, PRIOR)
        new_known = _known(new, SOURCES)
        residual = not (old_known or new_known)
        recap["r125_any"] += old_known
        recap["r126_any"] += new_known
        recap["r126_both"] += all(new[name]["value"] is not None for name in SOURCES)
        recap["already_known"] += old_known and new_known
        recap["unique_new"] += new_known and not old_known
        recap["after_any"] += not residual
        recap["still_unknown"] += residual
        for name, result in new.items():
            reasons["ALL_KEYS", name, result["reason"]] += 1
            if residual:
                reasons["WITHOUT_ANY_ANSWER", name, result["reason"]] += 1
        combined = old | new
        for name in VERSIONS:
            recap[name] += combined[name]["value"] is not None
        for first, second in COMPARISONS:
            label = _sign(combined[first]["value"], combined[second]["value"])
            if label is not None:
                signs[first, second, label] += 1
    keys = ("rows", *VERSIONS, "r125_any", "r126_any", "r126_both", "already_known",
            "unique_new", "after_any", "still_unknown")
    return {key: recap[key] for key in keys}


def _cohort(members, periods, prior, incoming):
    gaps = [key for key, days in periods.items() if len(days) - 1 != 21]
    relevant = {
        ticker for ticker in members
        if all(
            ticker in prior[key]
            and prior[key][ticker]["s03"]["reason"] == "NOT_21_SESSIONS"
            and not _known(prior[key][ticker], PRIOR)
            for key in gaps
        )
    }
    results = []
    for s, e in gaps:
        recovered = incoming[s, e]
        available = sum(_known(recovered[ticker], SOURCES) for ticker in relevant)
        results.append({
            "start": s, "end": e, "calendar_gaps": len(relevant), "recovered": available,
            "remaining": len(relevant) - available,
            **{name: sum(recovered[ticker][name]["value"] is not None for ticker in relevant) for name in SOURCES},
        })
    summary = {
        "members": len(relevant), "months": len(gaps), "ibm_in_group": "IBM" in relevant,
        **{key: sum(row[key] for row in results) for key in ("calendar_gaps", "recovered", "remaining", *SOURCES)},
    }
    return summary, results


def _control_rows(prior, incoming):
    rows = []
    for (s, e), by_ticker in incoming.items():
        if e not in CASE_DATES:
            continue
        for ticker in CONTROLS:
            statuses: dict[str, str]
            if ticker not in by_ticker:
                statuses = {name: "OUTSIDE_START" for name in VERSIONS}
                prior_signs = UNKNOWN
            else:
                old = prior[s, e][ticker]
                all_versions = old | by_ticker[ticker]
                statuses = {name: all_versions[name]["reason"] for name in VERSIONS}
                prior_signs = old["daily_comparison"]["sign"]
            rows.append({"start": s, "end": e, "ticker": ticker, **statuses, "r125_daily_signs": prior_signs})
    totals = []
    for ticker in CONTROLS:
        present = [(prior[key][ticker], table[ticker]) for key, table in incoming.items() if ticker in table]
        totals.append({
            "ticker": ticker, "months_present_at_start": len(present),
            **{name: sum((old | new)[name]["value"] is not None for old, new in present) for name in VERSIONS},
            "unique_new": sum(not _known(old, PRIOR) and _known(new, SOURCES) for old, new in present),
            "still_unknown": sum(not _known(old, PRIOR) and not _known(new, SOURCES) for old, new in present),
        })
    return rows, totals


def _apply(feed, series, data_root):
    periods = series.sessions()
    calendar = feed.sessions(LAST_END)
    if len(periods) != 38 or next(iter(periods))[0] != FIRST_START or next(reversed(periods))[1] != LAST_END:
        raise ValueError("Публичная шкала первых 38 интервалов не совпала")
    prior = {(s, e): rows for s, e, rows in series.monthly(periods)}
    incoming = {}
    months, monthly_reasons = [], []
    signs = Counter()
    frames = feed.frames(LAST_END, data_root, include=("prices",), first=FIRST_START)
    for previous, current in pairwise(frames):
        s, e = previous["day"], current["day"]
        end = bisect_right(calendar, e)
        start = bisect_right(calendar, s) - 1
        key = s, e
        if key not in periods or calendar[start:end] != periods[key]:
            raise ValueError("Лаг R126 не совпал с отдельным календарем R125")
        previous_answers = prior[key]
        new_answers = changes(previous, current, calendar[:end])
        incoming[key] = new_answers
        reasons = Counter()
        recap = _compare_month(previous_answers, new_answers, signs, reasons)
        months.append({
            "start": s, "end": e, "sessions_after_start": end - start - 1,
            "candidate_windows": len(current["prices"]),
            "qualified_windows": sum(p["count"] == HISTORY and p["agrees"] is True for p in current["prices"]),
            **recap,
        })
        monthly_reasons.extend({
            "start": s, "end": e, "scope": scope, "source": source, "reason": reason, "rows": count,
        } for (scope, source, reason), count in sorted(reasons.items()))
    if list(incoming) != list(periods) or list(prior) != list(periods):
        raise ValueError("Не получены все 38 пар в согласованном порядке")

    # Срез первого решения используется только после оценки всех ранних ключей
    signal, = feed.frames(feed.FIRST, data_root, first=feed.FIRST)
    members = {row["ticker"] for row in signal["base"]}
    cohort, cohort_rows = _cohort(members, periods, prior, incoming)
    if (len(members), cohort["members"], cohort["calendar_gaps"]) != (500, 409, 8998):
        raise ValueError("Не воспроизвелась группа календарных пропусков R125")

    first_s, first_e = next(iter(periods))
    a, b = feed.frames(first_e, data_root, include=("prices",), first=first_s)
    if changes(a, b, calendar[:bisect_right(calendar, first_e)]) != incoming[first_s, first_e]:
        raise ValueError("Ответ первого интервала изменился при физическом отсечении")

    comparisons = []
    for first, second in COMPARISONS:
        by_sign = {key: signs[first, second, key] for key in ("same_sign", "opposite_sign", "one_zero")}
        comparisons.append({"first": first, "second": second, "common": sum(by_sign.values()), **by_sign})
    control_rows, controls = _control_rows(prior, incoming)
    return {
        "months": months, "reasons": monthly_reasons, "signs": comparisons,
        "cohort": cohort, "cohort_months": cohort_rows, "control_statuses": control_rows, "controls": controls,
    }


def _summarize(root, evaluation):
    months = evaluation["months"]
    totals = {key: sum(row[key] for row in months) for key in months[0] if key not in ("start", "end", "sessions_after_start")}
    leftovers = Counter()
    for row in evaluation["reasons"]:
        if row["scope"] == "WITHOUT_ANY_ANSWER":
            leftovers[row["source"], row["reason"]] += row["rows"]
    return {
        "base_sha": BASE,
        "role_manifest_sha256": sha256((root / CYCLE / "sol_4.sha256").read_bytes()).hexdigest(),
        "local_manifest_sha256": sha256((root / CYCLE / "local.sha256").read_bytes()).hexdigest(),
        "intervals": len(months), "totals": totals,
        "first_interval": months[0], "january_1992": next(row for row in months if row["end"] == JANUARY_END),
        "group_409": evaluation["cohort"], "sign_comparisons": evaluation["signs"], "public_controls": evaluation["controls"],
        "residual_by_source": {name: {reason: count for (source, reason), count in sorted(leftovers.items()) if source == name}
                               for name in SOURCES},
        "physical_first_prefix": "PASS", "historical_availability": UNKNOWN, "historical_units": UNKNOWN,
        "wide_market": "STOP", "market_run": "STOP",
    }


def _n(number):
    return f"{number:,}".replace(",", " ")


def _section(summary):
    totals, jan, group = (summary[name] for name in ("totals", "january_1992", "group_409"))
    sign_tests = [row for row in summary["sign_comparisons"] if row["first"] in PRIOR and row["common"]]
    residual = summary["residual_by_source"]
    common_pairs = sum(row["common"] for row in sign_tests)
    opposite = sum(row["opposite_sign"] for row in sign_tests)
    zero = sum(row["one_zero"] for row in sign_tests)
    percentage = f"{100 * group['recovered'] / group['calendar_gaps']:.3f}".replace(".", ",")
    lines = [
        "# Что добавили 253-сессионные окна к первым месяцам истории США",
        "",
        f"Из {_n(totals['rows'])} ключей начала интервала на {summary['intervals']} месячных парах R125 давал "
        f"хотя бы один публичный ответ на {_n(totals['r125_any'])}. Окна R126 дали {_n(totals['kibot'])} "
        f"ответов Kibot и {_n(totals['yahoo'])} Yahoo. При проверке наличия хотя бы одной оценки это "
        f"{_n(totals['r126_any'])} ключей, из них {_n(totals['already_known'])} уже имели ответ R125. "
        f"Прирост составил {_n(totals['unique_new'])} ключей, без оценки осталось {_n(totals['still_unknown'])}",
        "",
        "| Конечная дата | Окна с 253 парами и agrees | Ключи с ответом R126 | Пересечение с R125 | Новые ключи |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in (summary["first_interval"], jan):
        lines.append(
            f"| {row['end']} | {row['qualified_windows']} | {row['r126_any']} | {row['already_known']} | {row['unique_new']} |"
        )
    lines.extend([
        "",
        "Из выровненного окна 253 сессий берутся точные сессии XNYS от s до e включительно. "
        "На каждой нужны положительные конечные close и adjusted, на e требуется однозначный PERMNO, "
        "на s проверяется отсутствие противоречия. Пропуск отметки края, выход из состава к e или событие "
        "на замкнутом интервале блокируют ответ. "
        "Месячное изменение каждой версии равно adjusted(e) / adjusted(s) за вычетом единицы",
        "",
        f"Сравнение с прежними рядами на общих ключах дало {common_pairs} сравнений версий, "
        f"{opposite} противоположных знаков и {zero} случаев с одним нулем. Одна метка может участвовать в нескольких "
        f"сравнениях. Пересечение двух новых версий составило {totals['r126_both']} ключей. "
        "Покрытие считается по ключам, значения версий остаются раздельными",
        "",
        f"На {group['months']} интервалах с числом сессий, отличным от 21, в ретроспективной группе "
        f"{group['members']} бумаг оценка появилась в {_n(group['recovered'])} из {_n(group['calendar_gaps'])} "
        f"прежних календарных пробелов ({percentage}%). Без оценки осталось {_n(group['remaining'])}. "
        "Для построения группы после расчета взят состав 31.12.1996 и оставлены метки, у которых S03 "
        "в каждом из этих месяцев отвергнут по календарю и ранее ни один другой ряд не давал оценки",
        "",
        f"В остатке по всем 38 парам на {_n(residual['kibot'].get('NO_END_PERMNO', 0))} ключах нет "
        f"однозначного идентификатора на конце. После общих проверок у {_n(residual['kibot'].get('NO_SOURCE_WINDOW', 0))} "
        f"ключей нет окна Kibot, у {_n(residual['yahoo'].get('NO_SOURCE_WINDOW', 0))} нет окна Yahoo. "
        "Остальные причины по каждой версии сохранены в таблице",
        "",
        "Для AAPL, IBM и JPM ни одна из двух версий R126 не дала оценки. На январском интервале "
        "у всех трех нет нужных окон, у AAPL и JPM сохраняются отдельные прежние дневные ответы. "
        "IBM входит в группу 409. В таблицах показаны только статусы контрольных ключей",
        "",
        "Первый ответ воспроизведен с физическим префиксом до 31.12.1991. Историческая доступность версии "
        "и единство корректировок на обоих краях остаются UNKNOWN. Применение для торговли и вывод о полном рынке STOP",
        "",
        "[Месячный прирост](months.csv), [причины](reasons.csv), [знаки](signs.csv), "
        "[группа 409](cohort_months.csv), [контрольные метки](control_statuses.csv)",
    ])
    return "\n".join(lines) + "\n"


def _write(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, out, data_root):
    sys.path.insert(0, str(root / "research/hq_reviews"))
    from r125.january import series
    from r126 import feed

    evaluation = _apply(feed, series, data_root)
    summary = _summarize(root, evaluation)
    out.mkdir(parents=True, exist_ok=False)
    for name in ("months", "reasons", "signs", "cohort_months", "control_statuses", "controls"):
        _write(out / f"{name}.csv", evaluation[name])
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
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
        # Сообщения файлового слоя могут раскрыть локальный путь
        raise SystemExit(f"STOP при чтении ленты или проверке контракта R126 ({type(exc).__name__})") from None
