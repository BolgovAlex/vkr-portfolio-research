"""Авторский выпуск сводок счета R133"""

import csv
import json
import math
import sys
from hashlib import sha256
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r133 import feed
from r133.results.sol_2.analytics import collect
from r133.results.sol_2.api import walk


BASE = "74fb54e6d988e543b390e061de7fc48b30609eb8"
R132_ACCEPTANCE = "591b5ee07cdf38541e6d7013c1f225281926d2a1"
TASK = Path("research/hq_reviews/r133")
R131 = Path("research/hq_reviews/r131/acceptance/output")
R132 = Path("research/hq_reviews/r132/acceptance/output")
SIGNALS = ("day", "book", "ready", "eligible", "positive", "prior")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows, fields=None):
    if fields is None:
        fields = tuple(rows[0])
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: "UNKNOWN" if value is None else value for key, value in row.items()} for row in rows)


def _annual_matches(row, old):
    return (
        row["status"] == old["status"] and row["cash_rule_months"] == int(old["cash_rule"])
        and row["substitutions"] == int(old["missing"])
        and math.isclose(row["nav_usd"], float(old["nav_usd"]), rel_tol=1e-9)
        and abs(row["annual_return"] - float(old["annual_return"])) <= 1e-10
        and abs(row["fees_usd"] - float(old["fees_usd"])) <= 1e-6
    )


def compare(repo, summary, phases):
    """Сверить приложение функции к входам с принятыми сводками"""
    try:
        archive = json.loads((repo / R131 / "summary.json").read_text(encoding="utf-8"))
        calendar = read_csv(repo / R131 / "calendar.csv")
        years = read_csv(repo / R131 / "years.csv")
        leaders = read_csv(repo / R132 / "leaders.csv")
    except (OSError, ValueError):
        return dict(status="UNKNOWN", reason="REFERENCE_UNAVAILABLE")
    official = {(row["day"], row["book"]): row for row in calendar}
    annual = {(row["year"], row["book"]): row for row in years}
    fixed = {(row["end"], row["case"]): row for row in leaders
             if row["fee_bp"] == "3" and row["slip_bp"] == "0" and row["case"] == "FIXED"}

    calendar_matches = sum(
        all(str(value) == official.get((row["day"], row["book"]), {}).get(field) for field, value in row.items())
        for row in phases
    )
    annual_matches = sum(
        row["nav_usd"] is not None and (str(row["year"]), row["book"]) in annual
        and _annual_matches(row, annual[str(row["year"]), row["book"]])
        for row in summary["years"]
    )
    max_errors = dict(R131=0.0, R132=0.0)
    n_h131 = n_h132 = 0
    for phase, end in (("strict", "2019-06-28"), ("flat", "2021-12-31")):
        for book, row in summary[phase]["books"].items():
            old = archive[phase]["books"][book]
            nav = row["nav_usd"]
            if nav is None or row["end"] != end:
                continue
            d1 = abs(nav / old["nav"] - 1)
            max_errors["R131"] = max(max_errors["R131"], d1)
            n_h131 += int(
                d1 <= 1e-9 and row["months"] == old["months"] and row["substitutions"] == old["substitutions"]
                and row["cash_rule_months"] == old["cash_rule"] and row["full_calendar_years"] == old["years"]
                and abs(row["turnover"] - old["turnover"]) <= 1e-10
                and math.isclose(row["fees_usd"], old["fees"], rel_tol=1e-9, abs_tol=1e-8)
                and abs(row["max_drawdown"] - old["drawdown"]) <= 1e-10
            )
            if (end, "FIXED") in fixed:
                d2 = abs(nav / float(fixed[end, "FIXED"][book]) - 1)
                max_errors["R132"] = max(max_errors["R132"], d2)
                n_h132 += int(d2 <= 1e-9)
    grid = len(feed.DAYS) * len(feed.BOOKS)
    ok = (
        calendar_matches == len(calendar) == grid and annual_matches == len(years) == 100
        and n_h131 == n_h132 == 8
    )
    return dict(status="OK" if ok else "STOP", calendar_matches=calendar_matches, year_matches=annual_matches,
                r131_horizons_matched=n_h131, r132_horizons_matched=n_h132, max_nav_relative_error=max_errors,
                reason=None if ok else "REFERENCE_MISMATCH")


def horizon_rows(summary):
    return [
        {"scope": label.upper(), "book": book, **summary[label]["books"][book]}
        for label in ("strict", "flat") for book in feed.BOOKS
    ]


def _fmt(number):
    if number is None:
        return "UNKNOWN"
    return f"{number:,.2f}".replace(",", " ").replace(".", ",")


def _pct(number):
    return "UNKNOWN" if number is None else _fmt(100 * number) + "%"


def section(summary):
    strict, flat = summary["strict"], summary["flat"]
    audit = summary["audit"]
    last_strict = strict["books"]["H"]
    last_flat = flat["books"]["H"]
    rows = [
        "| Книга | Строгий NAV, USD | CAGR | Просадка | NAV FLAT, USD | CAGR | Просадка |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book in feed.BOOKS:
        a, b = strict["books"][book], flat["books"][book]
        rows.append(f'| {book} | {_fmt(a["nav_usd"])} | {_pct(a["cagr"])} | {_pct(a["max_drawdown"])} | '
                    f'{_fmt(b["nav_usd"])} | {_pct(b["cagr"])} | {_pct(b["max_drawdown"])} |')
    first = min((value for value in summary["first_missing"].values() if value is not None),
                key=lambda value: value["end"], default=None)
    first_end = first["end"] if first else "UNKNOWN"
    strict_gap = (None if last_strict["nav_usd"] is None else
                  last_strict["nav_usd"] - strict["books"]["M"]["nav_usd"])
    flat_gap = (None if last_flat["nav_usd"] is None else
                last_flat["nav_usd"] - flat["books"]["M"]["nav_usd"])
    public = summary.get("comparison", {})
    residual = audit["max_money_error_usd"]
    max_error = "UNKNOWN" if residual is None else format(residual, ".2e").replace(".", ",")
    subcounts = " / ".join(str(flat["books"][book]["substitutions"]) for book in feed.BOOKS)
    sample = {row["book"]: row for row in summary["years"] if row["year"] == 2020}
    h2020 = sample.get("H", {})
    e2020 = sample.get("E", {})
    return f"""# Повтор четырех счетов с одного старта

Все четыре книги начинали с 100 000 USD на сигнале 31.12.1996. Воспроизведены {audit["reproduced_signals"]} из {audit["calendar_signals"]} переходов. У H из них {last_flat["ready_months"]} сигналов с допуском и {last_flat["cash_rule_months"]} денежных месяцев по правилу недопуска. На {audit["year_handoffs"]} сменах года остатки переходят из декабря в январь, всего {audit["book_year_handoffs"]} сверок по книгам. Максимальный модуль невязки кассы и стоимости акций - {max_error} USD

{chr(10).join(rows)}

Строгий горизонт охватывает {strict["months"]} закрытий до {strict["end"] or "UNKNOWN"} и {last_strict["full_calendar_years"]} полных календарных лет по правому краю. Первый отсутствующий исход при положительной цели приходится на закрытие {first_end}. FLAT продолжает тот же счет на {flat["months"]} месяцев. Число месяцев с подстановкой для H, B, M и E соответственно - {subcounts}. Преимущество H над M составляет {_fmt(strict_gap)} USD на строгой границе и {_fmt(flat_gap)} USD в сценарии FLAT. Комиссии H накопились до {_fmt(last_strict["fees_usd"])} USD на строгой границе и до {_fmt(last_flat["fees_usd"])} USD к концу FLAT

CAGR равен отношению конечной стоимости ко входной, возведенному в степень 12/n, минус единица. Здесь n - число закрытий. Просадка измеряет наибольшее снижение от предшествующего максимума месячного NAV с учетом стартовой отметки. Годовая таблица использует декабрьскую отметку предыдущего года, отдельно сохраняет даты пика и минимума, комиссию года и комиссию с начала счета. Например, в 2020 году у H доходность {_pct(h2020.get("annual_return"))} и просадка {_pct(h2020.get("max_drawdown"))}, у E - {_pct(e2020.get("annual_return"))} и {_pct(e2020.get("max_drawdown"))}. Этот год относится к FLAT

Сверка с R131 и R132 - {public.get("status", "UNKNOWN")}. Решение и выходы проверяются до чтения ответа. Запрос до выбранного сигнала ограничивает чтение исходов этой датой. Это дает входящий капитал и состав для решения. Последующую оценку пользователь запрашивает явно

## Вопрос комиссии

**Можно ли считать 25 лет в сценарной таблице подтвержденным счетом на широком рынке США?**

На сменном составе индекса строгий префикс составляет {strict["months"]} месяцев. FLAT включает замену неизвестного изменения нулем, а на {last_flat["cash_rule_months"]} месяцах новые позиции запрещены по условию входа. Модель оперирует долями на месячных закрытиях. По критерию непрерывного рыночного счета в целых акциях подтверждено 0 из 25 лет. Доступность архивных версий остается UNKNOWN, исполнение - STOP
"""


def main(repo, output, root):
    summary, signals, phases = collect(walk(root, feed.LAST, True))
    try:
        summary["comparison"] = compare(repo, summary, phases)
    except (ValueError, KeyError, TypeError, ArithmeticError):
        summary["comparison"] = dict(status="STOP", reason="REFERENCE_STRUCTURE")
    if summary["status"] != "STOP" and summary["comparison"]["status"] != "OK":
        summary["status"] = summary["comparison"]["status"]
    summary.update(base=BASE, archive=R132_ACCEPTANCE,
                   input_manifest_sha256=sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest())
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / "signals.csv", signals, SIGNALS)
    write_csv(output / "years.csv", summary["years"])
    write_csv(output / "horizons.csv", horizon_rows(summary))
    (output / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True,
                                                     allow_nan=False) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")
    print(summary["status"], f'{summary["audit"]["reproduced_signals"]}/{len(feed.DAYS)}')
    return summary


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python -I -B run.py REPO OUTPUT R133_DATA")
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
