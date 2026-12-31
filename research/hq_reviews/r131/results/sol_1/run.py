"""Одна проверка H и M от пустого счета, без исходов за следующий месяц"""

import csv
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from math import fsum, isfinite
from pathlib import Path
from statistics import median

from threadpoolctl import threadpool_limits

if __package__:
    from . import api
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from r131.results.sol_1 import api

MAX_READY = 235
MAX_SOLVES = 470
MIN_PUBLIC_COUNT = 12
SUPPORT_THRESHOLD = 2
HHI_THRESHOLD = 0.05
CONTROL_ALLOWANCE = 1e-10
CRITERIA = {"H": "LOG", "M": "MV"}
PERIODS = (("1997–2005", 1997, 2005), ("2006–2013", 2006, 2013), ("2014–2021", 2014, 2021))


@dataclass
class Decision:
    status: str
    reason: str = ""
    attempted: bool = False
    weights: tuple = ()
    stats: dict = field(default_factory=dict)
    diagnostics: dict = field(default_factory=dict)


@dataclass
class Month:
    day: str
    end: str
    ready: bool | None
    h: Decision
    m: Decision
    control: dict = field(default_factory=dict)


def stock_stats(weights, fee):
    stock = fsum(weights)
    capital = 1 - fee
    return {
        "stock": stock,
        "cash": capital - stock,
        "support": sum(x > 0 for x in weights),
        "hhi": fsum((x / stock) ** 2 for x in weights) if stock else None,
        "name_caps": sum(abs(x - api.NAME_CAP * capital) <= api.FEAS_TOL for x in weights),
        "stock_cap": abs(stock - api.STOCK_CAP * capital) <= api.FEAS_TOL,
    }


def across_criteria(matrix, c):
    x = api.equal_target(c, 0.0)
    fee = api.FEE * fsum(x)
    return {
        **stock_stats(x, fee),
        "turnover": fsum(x),
        "fee": fee,
        **{policy: api.objective_at(matrix, x, c, 0.0, criterion) for policy, criterion in CRITERIA.items()},
    }


def fit(matrix, c, criterion, control):
    try:
        answer = api.solve(matrix, c, 0.0, criterion)
        if control > answer["objective"] + answer["gap"] + CONTROL_ALLOWANCE:
            raise api.SolveError("CONTROL_ABOVE_CERTIFIED_CEILING", gap=answer["gap"])
    except api.SolveError as exc:
        diagnostics = {
            key: value
            for key, value in (("gap", exc.gap), ("feasibility", exc.violation), ("iterations", exc.iterations))
            if value is not None and isfinite(value)
        }
        return Decision("STOP", exc.reason, attempted=True, diagnostics=diagnostics)
    except ValueError:
        return Decision("STOP", "INVALID_SOLVER_INPUT", attempted=True)

    weights = answer["x"]
    return Decision(
        "OK", attempted=True, weights=weights,
        stats={
            **stock_stats(weights, answer["fee"]),
            "turnover": answer["turnover"],
            "fee": answer["fee"],
            "objective": answer["objective"],
            "control_objective": control,
            "gain": answer["objective"] - control,
        },
        diagnostics={
            "gap": answer["gap"],
            "feasibility": api.budget_violation(weights, answer["fee"]),
            "iterations": answer["iterations"],
        },
    )


def blocked(day, end, ready, status, reason):
    return Month(day, end, ready, Decision(status, reason), Decision(status, reason))


def study(root, feed):
    stream = iter(feed.jobs(root))
    count_ready = 0
    calls = 0
    feed_block = ""
    months = []
    for day, end in zip(feed.DAYS, feed.CALENDAR[1:], strict=True):
        if feed_block:
            months.append(blocked(day, end, None, "UNKNOWN", feed_block))
            continue
        try:
            job = next(stream)
        except (OSError, EOFError):
            feed_block = "JOBS_UNAVAILABLE"
            months.append(blocked(day, end, None, "UNKNOWN", feed_block))
            continue
        except (ValueError, StopIteration):
            feed_block = "AFTER_JOBS_STOP"
            months.append(blocked(day, end, None, "STOP", "JOBS_INVALID_OR_TRUNCATED"))
            continue

        if job["day"] != day or job["end"] != end:
            feed_block = "AFTER_JOBS_STOP"
            months.append(blocked(day, end, None, "STOP", "CALENDAR_CONFLICT"))
            continue
        if not job["ready"]:
            months.append(blocked(day, end, False, "UNKNOWN", "NOT_READY"))
            continue

        count_ready += 1
        if count_ready > MAX_READY or calls + len(CRITERIA) > MAX_SOLVES:
            months.append(blocked(day, end, True, "STOP", "SOLVE_BUDGET"))
            continue
        try:
            matrix = feed.scenarios(job, feed.historical(job))
            c = (0.0,) * len(job["keys"])
            control = across_criteria(matrix, c)
        except (ValueError, ArithmeticError):
            months.append(blocked(day, end, True, "STOP", "SCENARIOS_OR_CONTROL_INVALID"))
            continue

        calls += 1
        h = fit(matrix, c, CRITERIA["H"], control["H"])
        calls += 1
        m = fit(matrix, c, CRITERIA["M"], control["M"])
        months.append(Month(day, end, True, h, m, control))
    return months


def direction(a, b, threshold):
    if a is None or b is None:
        return "UNKNOWN"
    if a - b >= threshold:
        return "H"
    if b - a >= threshold:
        return "M"
    return "NO"


def detail_row(month):
    h = month.h
    m = month.m
    return {
        "day": month.day,
        "end": month.end,
        "ready": {None: "UNKNOWN", True: "YES", False: "NO"}[month.ready],
        "h_attempted": int(h.attempted),
        "m_attempted": int(m.attempted),
        "h_status": h.status,
        "m_status": m.status,
        "h_reason": h.reason,
        "m_reason": m.reason,
        "h_support": h.stats.get("support"),
        "m_support": m.stats.get("support"),
        "h_name_caps": h.stats.get("name_caps"),
        "m_name_caps": m.stats.get("name_caps"),
        "h_stock_cap": int(h.stats["stock_cap"]) if h.stats else None,
        "m_stock_cap": int(m.stats["stock_cap"]) if m.stats else None,
        "material_support": direction(h.stats.get("support"), m.stats.get("support"), SUPPORT_THRESHOLD),
        "material_hhi": direction(h.stats.get("hhi"), m.stats.get("hhi"), HHI_THRESHOLD),
    }


def average(values):
    return fsum(values) / len(values) if len(values) >= MIN_PUBLIC_COUNT else None


def aggregate(book, publish_numeric):
    accepted = [item for item in book if item.status == "OK"]
    stats = [item.stats for item in accepted]
    metrics = {}
    if publish_numeric:
        metrics = {
            f"mean_{key}": average([row[key] for row in stats if row[key] is not None])
            for key in ("stock", "cash", "turnover", "fee", "support", "name_caps", "hhi",
                        "objective", "control_objective", "gain")
        }
        # Эти показатели относятся к точности проверки, а не к отдельным бумагам
        for key in ("gap", "feasibility", "iterations"):
            metrics[f"max_{key}"] = max((item.diagnostics[key] for item in accepted), default=None)
            metrics[f"max_stop_{key}"] = max(
                (item.diagnostics[key] for item in book if item.status == "STOP" and key in item.diagnostics),
                default=None,
            )
    return {
        "attempts": sum(item.attempted for item in book),
        "ok": len(accepted),
        "stop": sum(item.status == "STOP" for item in book),
        "unknown": sum(item.status == "UNKNOWN" for item in book),
        "stop_reasons": dict(Counter(item.reason for item in book if item.status == "STOP")),
        "positive_gain": sum(row["gain"] > 0 for row in stats),
        "positive_gain_beyond_tolerance": sum(row["gain"] > api.GAP_TOL for row in stats),
        "name_cap_dates": sum(row["name_caps"] > 0 for row in stats),
        "stock_cap_dates": sum(row["stock_cap"] for row in stats),
        "hhi_defined": sum(row["hhi"] is not None for row in stats),
        **metrics,
    }


def report_group(months, publish_numeric=True):
    pairs = [row for row in months if row.h.status == row.m.status == "OK"]
    paired_hhi = [row for row in pairs if row.h.stats["hhi"] is not None and row.m.stats["hhi"] is not None]
    controls = [row.control for row in months if row.control]
    pair_stats = {
        "ok": len(pairs),
        "hhi_defined": len(paired_hhi),
        "h_more_support": sum(direction(row.h.stats["support"], row.m.stats["support"], SUPPORT_THRESHOLD) == "H" for row in pairs),
        "m_more_support": sum(direction(row.h.stats["support"], row.m.stats["support"], SUPPORT_THRESHOLD) == "M" for row in pairs),
        "h_more_concentrated": sum(direction(row.h.stats["hhi"], row.m.stats["hhi"], HHI_THRESHOLD) == "H" for row in pairs),
        "m_more_concentrated": sum(direction(row.h.stats["hhi"], row.m.stats["hhi"], HHI_THRESHOLD) == "M" for row in pairs),
    }
    if publish_numeric:
        differences = [
            fsum(abs(h - m) for h, m in zip(row.h.weights, row.m.weights, strict=True))
            for row in pairs
        ]
        pair_stats.update(
            mean_weight_l1=average(differences),
            median_weight_l1=median(differences) if len(differences) >= MIN_PUBLIC_COUNT else None,
            mean_hhi_h_minus_m=average([row.h.stats["hhi"] - row.m.stats["hhi"] for row in paired_hhi]),
            mean_stock_h_minus_m=average([row.h.stats["stock"] - row.m.stats["stock"] for row in pairs]),
        )

    control_stats = {"ok": len(controls)}
    if publish_numeric:
        control_stats.update({
            f"mean_{key}": average([row[key] for row in controls if row[key] is not None])
            for key in ("stock", "cash", "turnover", "fee", "support", "hhi")
        })

    return {
        "signals": len(months),
        "ready": sum(row.ready is True for row in months),
        "not_ready": sum(row.ready is False for row in months),
        "unresolved_job": sum(row.ready is None for row in months),
        "H": aggregate([row.h for row in months], publish_numeric),
        "M": aggregate([row.m for row in months], publish_numeric),
        "E": control_stats,
        "paired": pair_stats,
    }


def denominators(group):
    return [group["H"]["ok"], group["H"]["hhi_defined"], group["M"]["ok"], group["M"]["hhi_defined"],
            group["E"]["ok"], group["paired"]["ok"], group["paired"]["hhi_defined"]]


def summarize(months):
    periods = {
        label: [row for row in months if first <= int(row.end[:4]) <= last]
        for label, first, last in PERIODS
    }
    counts = [report_group(rows, False) for rows in periods.values()]
    # Не оставляем общий итог и его крупные части, из которых восстанавливается малая часть
    public_periods = all(size == 0 or size >= MIN_PUBLIC_COUNT for group in counts for size in denominators(group))
    rows = [detail_row(month) for month in months]
    return {
        "role": "sol_1",
        "scope": "INDEPENDENT_ZERO_POSITION_HISTORICAL_SCENARIOS",
        "first_signal": months[0].day if months else None,
        "last_signal": months[-1].day if months else None,
        "last_calendar_end": months[-1].end if months else None,
        "budget": MAX_SOLVES,
        "feasibility_tolerance": api.FEAS_TOL,
        "gap_tolerance": api.GAP_TOL,
        "material_support_threshold": SUPPORT_THRESHOLD,
        "material_hhi_threshold": HHI_THRESHOLD,
        "status": "STOP" if any("STOP" in (row.h.status, row.m.status) for row in months) else
                  "UNKNOWN" if not any(row.h.status == row.m.status == "OK" for row in months) else "OK",
        "realized_performance": "UNKNOWN",
        "stats": report_group(months),
        "periods": {label: report_group(subset, public_periods) for label, subset in periods.items()},
        "material_dates": {
            field: [row["day"] for row in rows if row[field] in ("H", "M")]
            for field in ("material_support", "material_hhi")
        },
    }


def display(value, scale=1, digits=2):
    if value is None:
        return "UNKNOWN"
    return f"{scale * value:.{digits}f}".replace(".", ",")


def proof_number(value):
    return f"{value:.2e}" if value is not None else "UNKNOWN"


def section(summary):
    stats = summary["stats"]
    h, m, e, paired = (stats[key] for key in ("H", "M", "E", "paired"))
    attempts = h["attempts"] + m["attempts"]
    combined_reasons = Counter(h["stop_reasons"])
    combined_reasons.update(m["stop_reasons"])
    failures = ", ".join(f"{key} ({count})" for key, count in sorted(combined_reasons.items())) or "0 случаев STOP"
    table = [
        f"| {policy} | {group['ok']} | {display(group['mean_stock'], 100)} | {display(group['mean_cash'], 100)} | "
        f"{display(group['mean_turnover'], 100)} | {display(group['mean_fee'], 10000)} | "
        f"{display(group['mean_support'])} | {display(group['mean_hhi'], digits=4)} |"
        for policy, group in (("H", h), ("M", m), ("E", e))
    ]
    rows = []
    for period, group in summary["periods"].items():
        pair = group["paired"]
        rows.append(
            f"| {period.replace("–", "-")} | {group['ready']} | {pair['ok']} | {display(pair.get('mean_weight_l1'), 100)} | "
            f"{pair['h_more_support']} / {pair['m_more_support']} | "
            f"{pair['h_more_concentrated']} / {pair['m_more_concentrated']} |"
        )

    dates = summary["material_dates"]["material_hhi"]
    if len(dates) <= 5:
        concentration_dates = ", ".join(dates) if dates else "0 дат"
    else:
        concentration_dates = f"{len(dates)} дат, от {dates[0]} до {dates[-1]}"
    support_count = paired["h_more_support"] + paired["m_more_support"]
    feasibility = f"{proof_number(h['max_feasibility'])} у H и {proof_number(m['max_feasibility'])} у M"
    gap = f"{proof_number(h['max_gap'])} у H и {proof_number(m['max_gap'])} у M"

    return "\n".join([
        "# Изменение целей при смене критерия на одной исторической матрице",
        "",
        f"Для каждого из {stats['ready']} пригодных сигналов с {summary['first_signal']} по {summary['last_signal']} "
        f"Келли H и Марковиц M получали одну матрицу прошлых сценариев и начинали с денег. "
        f"Все {attempts} вызовов независимы. Еще {stats['not_ready']} сигналов получили UNKNOWN по данным "
        f"и предусматривали воздержание по плану. Для сравнения E на тех же матрицах распределял "
        "вложения поровну с учетом комиссии",
        "",
        "Цель H - средний натуральный логарифм множителя капитала. Цель M - среднее простое изменение "
        "минус 1,5 дисперсии с одинаковым весом сценариев. Доли и оборот в таблице выражены в процентах "
        "от капитала перед комиссией, свободные деньги учтены после ее списания. При пустом входящем "
        "составе оборот равен доле покупок. Комиссия в б.п. от начального капитала равна трем б.п., "
        "умноженным на долю оборота. Индекс концентрации рассчитан внутри вложенной части "
        "и определен на ненулевых портфелях",
        "",
        "| Политика | Оценок | Акции, % | Деньги, % | Оборот, % | Комиссия, б.п. | Выпусков со строго положительной долей | Средняя концентрация |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        *table,
        "",
        f"Выигрыш H над E по цели LOG составил в среднем {display(h['mean_gain'], 10000)} б.п. "
        f"на {h['ok']} датах, выигрыш M над E по цели MV - {display(m['mean_gain'], 10000)} б.п. "
        f"на {m['ok']} датах. Улучшение превосходит численный порог 10⁻⁷ на "
        f"{h['positive_gain_beyond_tolerance']} датах H и {m['positive_gain_beyond_tolerance']} датах M. "
        f"Лимит доли акций активен на {h['stock_cap_dates']} датах H и {m['stock_cap_dates']} датах M. "
        f"Среднее число выпусков на своем потолке составляет {display(h['mean_name_caps'])} у H и "
        f"{display(m['mean_name_caps'])} у M",
        "",
        f"На {paired['ok']} общих датах сумма абсолютных расхождений долей H и M в среднем "
        f"равна {display(paired['mean_weight_l1'], 100)} п.п. капитала, медиана "
        f"{display(paired['median_weight_l1'], 100)} п.п. Средняя разность общей доли акций H минус M "
        f"составляет {display(paired['mean_stock_h_minus_m'], 100)} п.п. "
        f"Концентрация сопоставима на {paired['hhi_defined']} датах. "
        "Разница числа выпусков существенна от двух, концентрации от 0,05. "
        "В таблице счетчики H / M показывают, в чью сторону направлена существенная разница",
        "",
        "| Годы окончания оценки | Допуск | Общие решения | Сумма расхождений, п.п. | Больше выпусков H / M | Выше концентрация H / M |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        *rows,
        "",
        f"Существенная разница числа положительных целей встречается на {support_count} сигналах. "
        "В этом счетчике учитываются и положительные машинные остатки. "
        f"Даты существенного расхождения концентрации - {concentration_dates}. "
        "Полный перечень и направление различий приведены в [months.csv](months.csv)",
        "",
        f"Максимальная принятая невязка лимитов составила {feasibility}. Верхняя оценка зазора - {gap}. "
        f"Остановки по обеим политикам - {failures}",
        "",
        "При одной матрице и одинаковом входящем состоянии смена критерия меняет и общую долю покупок, "
        "и распределение по выпускам. Среднее расхождение долей и медиана дают разные представления "
        "о масштабе эффекта. Выигрыш над E выражен в единицах собственной цели каждой политики. "
        "Доходность следующих месяцев, целые лоты, исполнение и итог непрерывного счета остаются UNKNOWN",
        "",
    ])


def write_results(months, destination):
    destination.mkdir(parents=True, exist_ok=False)
    summary = summarize(months)
    (destination / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (destination / "section.md").write_text(section(summary), encoding="utf-8")
    rows = [detail_row(month) for month in months]
    with (destination / "months.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(repo, destination, root):
    if destination.exists():
        raise FileExistsError("Каталог результатов уже существует")
    sys.path.insert(0, str(repo / "research" / "hq_reviews"))
    from r131 import feed

    with threadpool_limits(limits=1):
        months = study(root, feed)
    write_results(months, destination)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO NEW_OUTPUT R131_DATA")
    main(*(Path(argument).resolve() for argument in sys.argv[1:]))
