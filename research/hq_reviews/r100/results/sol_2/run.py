"""Воспроизводимые таблицы просадок, строгих границ и допуска"""

import csv
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from study import BPS, FEES, MODELS, PAIRS, YEARS, Point, comparison, limit_test, once_curve, pair_range, read_archive, threshold


BASE = "93a6f6c1580c28f9d4975d51d68599bed40b473f"
METHODS = ("original", "once", "series")


def method_fields(name, value):
    fields = dict.fromkeys((name, f"{name}_peak", f"{name}_trough"))
    if value is not None:
        fields.update({name: value.depth, f"{name}_peak": value.peak.date, f"{name}_trough": value.trough.date})
    fields[f"{name}_status"] = "UNKNOWN" if value is None else "OK"
    return fields


def drawdown_row(year, model, b, f, closes, points, reference):
    original, once, series, final_only, terminal, check = comparison(points, closes, b, f, reference)
    last = closes[-1]
    row = dict(year=year, model=model, b=b, f=f, status="OK" if None not in (original, once, series) else "UNKNOWN")
    for name, value in zip(METHODS, (original, once, series), strict=True):
        row.update(method_fields(name, value))
    row.update(
        once_trough_phase=once.trough.phase if once is not None else None,
        once_trough_is_exit=int(once.trough.phase == "EXIT") if once is not None else None,
        terminal_drawdown=final_only,
        exit_date=last.date, exit_mark_nav_micro=last.nav, exit_stocks_micro=last.stocks,
        calculation_cash_micro=last.cash, sales_pending_micro=last.sales, rights_micro=last.rights,
        exit_gross_micro=terminal.gross, exit_fee_micro=terminal.fee, exit_net_micro=terminal.net,
        cash_if_sales_settled_micro=terminal.sales_settled, exit_value_micro=terminal.value,
        spendable_cash_status="UNKNOWN", end_check=check,
        once_minus_original=difference(row["once"], row["original"]),
        series_minus_original=difference(row["series"], row["original"]),
        series_minus_once=difference(row["series"], row["once"]),
    )
    return row


def difference(left, right):
    return left - right if left is not None and right is not None else None


def pair_row(year, pair, b, f, left, right):
    original = difference(left["original"], right["original"])
    once = difference(left["once"], right["once"])
    return dict(year=year, pair=pair, b=b, f=f, original_gap=original, once_gap=once,
                original_test=limit_test(original), once_test=limit_test(once))


def boundary_row(year, model, f, curve, points, closes):
    limit = threshold(curve)
    high = max(points, key=lambda p: p.value) if curve is not None else None
    return dict(year=year, model=model, f=f, **limit,
                terminal_drawdown_at_zero=curve.at_zero if curve else None,
                derivative_per_bp=curve.slope if curve else None, original=curve.original if curve else None,
                high=high.date if high else None, high_nav_micro=high.value if high else None,
                end_nav_micro=closes[-1].nav, end_stocks_micro=closes[-1].stocks)


def max_error(rows, left, right):
    eligible = [r for r in rows if r[left] is not None and r[right] is not None]
    row = max(eligible, key=lambda r: abs(r[left] - r[right]), default=None)
    if row is None:
        return dict(status="UNKNOWN", compared=0)
    return dict(status="OK", compared=len(eligible), year=row["year"], model=row["model"], b=row["b"], f=row["f"],
                absolute_error=abs(row[left] - row[right]), signed_error=row[left]-row[right],
                **{name: row[name] for name in (left, f"{left}_peak", f"{left}_trough", right, f"{right}_peak",
                                               f"{right}_trough", "once_trough_phase")})


def pct(value):
    if value is None:
        return "н/д"
    amount = Decimal(value.numerator) / Decimal(value.denominator) * 100
    return f"{amount:.6f}".replace(".", ",")


def usd(value):
    if value is None:
        return "н/д"
    amount = Decimal(value.numerator) / Decimal(value.denominator) / 1_000_000
    return f"{amount:,.2f}".replace(",", " ").replace(".", ",")


def bp_decimal(value):
    if value is None:
        return "н/д"
    return f"{Decimal(value.numerator) / Decimal(value.denominator):.6f}".replace(".", ",")


def describe_peak(peak, trough):
    return f"пик {peak}, дно {trough}"


def section(drawdowns, boundaries, errors, counts, worst_pair):
    report_rows = [r for r in drawdowns if (r["b"], r["f"]) == (10, 3)]
    report = "\n".join(f"| {r['year']} | {r['model']} | {pct(r['original'])} | "
                       f"{pct(r['once'])} | {pct(r['series'])} |" for r in report_rows)
    example = next(r for r in drawdowns if (r["year"], r["model"], r["b"], r["f"]) == ("2021", "H", 500, 3))
    boundary = next(r for r in boundaries if (r["year"], r["model"], r["f"]) == ("2021", "H", 3))
    if example["once_trough_is_exit"] and boundary["infimum_b"] is not None:
        case = (f"У H в 2021 году при комиссии 3 б.п. инфимум скидки после округления составляет {bp_decimal(boundary['infimum_b'])} б.п. "
                f"На точной границе просадка сохраняется, первый целый шаг с углублением равен "
                f"{boundary['first_integer_b']} б.п. При 500 б.п. предыдущий максимум {usd(boundary['high_nav_micro'])} USD "
                f"достигнут на исходной отметке {example['once_peak']}. Добавленная точка той же даты "
                f"имеет стоимость {usd(example['exit_value_micro'])} USD и увеличивает просадку "
                f"с {pct(example['original'])}% до {pct(example['once'])}%. "
                f"Расчетная касса до выхода равна {usd(example['calculation_cash_micro'])} USD, "
                f"при условном погашении всех продаж она составила бы {usd(example['cash_if_sales_settled_micro'])} USD. "
                "Доступность денег к расходованию остается UNKNOWN")
    else:
        case = "Для H в 2021 году численный пример углубления на конечной точке остается UNKNOWN"
    maximum = errors["series_vs_once"]
    if maximum["status"] == "OK":
        error_text = (
            f"На сетке ставок максимальная абсолютная ошибка от замены однократного выхода рядом альтернативных "
            f"оценок равна {pct(maximum['absolute_error'])} п.п. Это {maximum['model']} в {maximum['year']} году "
            f"при скидке {maximum['b']} и комиссии {maximum['f']} б.п. При одной продаже просадка "
            f"{pct(maximum['once'])}% ({describe_peak(maximum['once_peak'], maximum['once_trough'])}), "
            f"в ряду альтернативных оценок она составляет {pct(maximum['series'])}% "
            f"({describe_peak(maximum['series_peak'], maximum['series_trough'])})"
        )
    else:
        error_text = "Ошибка подстановки альтернативного ряда остается UNKNOWN"
    pair_text = (
        f"На сетке проходят {counts['original_pass']} исходных и {counts['once_pass']} скорректированных "
        f"проверок из {counts['pair_rows']} в каждом варианте. На непрерывном диапазоне 0-500 б.п. "
        f"проходят {counts['continuous_pass']} из {counts['pair_bounds']} сочетаний года, пары и комиссии"
    )
    if worst_pair is not None:
        pair_text += (
            f". Наибольшая разность после однократного выхода равна {pct(worst_pair['max_gap'])} п.п. для "
            f"{worst_pair['pair']} в {worst_pair['year']} году. Запас до +5 п.п. составляет "
            f"{pct(worst_pair['headroom'])} процентного пункта"
        )
    return f"""### Просадка по отметкам и при отдельной оценке выхода

Архив содержит три годовых старта США с начальным капиталом по 100 000 USD на каждую политику. Обозначим исходную стоимость $V_t=C_t+A_t+R_t+S_t$, где $C$ - расчетная касса, $A$ - продажи к расчету, $R$ - права, $S$ - стоимость акций по отметкам. Модельная выручка после скидки $b$ и комиссии $f$ равна $P_t=S_t(1-b/10000)(1-f/10000)$, оценка выхода $W_t=C_t+A_t+R_t+P_t$. Комиссия применяется к уменьшенному номиналу. Архивные комиссии уже учтены в исходных суммах

Исходная просадка $D_0$ рассчитана на закрытиях по $V_t$ с начальной оценкой. Для однократного выхода к исходным отметкам добавляется $W_T$ после последнего закрытия той же даты. Если $M=\\max_{{t\\le T}}V_t$, новая просадка равна $\\max(D_0,1-W_T/M)$. Исходная отметка $V_T$ участвует в максимуме. Глубина меняется строго при $W_T<M(1-D_0)$. При равенстве сохраняется раннее дно, затем ранний пик. Третья просадка считается по отдельным альтернативным оценкам $W_t$ при общих ставках. Каждая дата задает свою оценку выхода, издержки этих дат не суммируются

При скидке 10 б.п. и комиссии 3 б.п. получены следующие значения в процентах

| Год | Книга | По отметкам | Один конечный выход | Ряд альтернативных выходов |
| --- | --- | ---: | ---: | ---: |
{report}

{case}

Конечная точка углубляет просадку в {counts['deepened']} из {counts['scenarios']} сочетаний книги, года и ставок

{error_text}

Допуск для пары проверяется по разности просадок слева минус справа, равенство +5 п.п. проходит. При фиксированной комиссии разность после однократного выхода кусочно-линейна по скидке. Ее экстремумы достигаются на концах диапазона или там, где конечная точка сравнивается с исходной просадкой одной из книг. {pair_text}

Проверка относится к условному архиву разработки и заданной модели издержек. Доступная касса, фактическое исполнение, строгий допуск S01 и годовой сценарный риск остаются UNKNOWN

[Три определения и даты](drawdown.csv), [аналитические границы](thresholds.csv), [допуск по сетке](pairs.csv), [допуск на непрерывном диапазоне](pair_limits.csv)
"""


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def fraction_json(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def run(root, output):
    books, end = read_archive(root / "research/hq_reviews/r100/shared")
    points = {k: [Point(c.date, c.nav, "MARK") for c in value] for k, value in books.items()}
    drawdowns, by_key, boundaries, curves = [], {}, [], {}
    for year in YEARS:
        for model in MODELS:
            key = year, model
            for f in FEES:
                curve = once_curve(points[key], books[key][-1], f)
                curves[(*key, f)] = curve
                boundaries.append(boundary_row(*key, f, curve, points[key], books[key]))
            for b in BPS:
                for f in FEES:
                    index = (*key, b, f)
                    row = drawdown_row(*index, books[key], points[key], end[index])
                    drawdowns.append(row)
                    by_key[index] = row
    pairs, bounds = [], []
    for year in YEARS:
        for left, right in PAIRS:
            name = f"{left}-{right}"
            for b in BPS:
                for f in FEES:
                    pairs.append(pair_row(year, name, b, f, by_key[(year, left, b, f)], by_key[(year, right, b, f)]))
            for f in FEES:
                bounds.append(dict(year=year, pair=name, f=f,
                                   **pair_range(curves[(year, left, f)], curves[(year, right, f)])))
    changes = [r for r in drawdowns if r["once_trough_is_exit"] == 1]
    counts = dict(scenarios=len(drawdowns), deepened=len(changes), pair_rows=len(pairs), pair_bounds=len(bounds),
                  original_pass=sum(r["original_test"] == "PASS" for r in pairs),
                  once_pass=sum(r["once_test"] == "PASS" for r in pairs),
                  continuous_pass=sum(r["continuous_test"] == "PASS" for r in bounds))
    errors = dict(series_vs_once=max_error(drawdowns, "series", "once"),
                  once_vs_original=max_error(drawdowns, "once", "original"),
                  series_vs_original=max_error(drawdowns, "series", "original"))
    worst_pair = max((r for r in bounds if r["max_gap"] is not None), key=lambda r: r["max_gap"], default=None)
    controls = [r for r in drawdowns if (r["b"], r["f"]) == (10, 3)]
    summary = dict(base_sha=BASE, role="sol_2", counts=counts, errors=errors, worst_continuous_pair=worst_pair,
                   low_cost_control=controls, thresholds=boundaries,
                   source_end_checks={status: sum(r["end_check"] == status for r in drawdowns)
                                      for status in ("OK", "UNKNOWN")},
                   market={"status": "STOP", "reason": "Допущена статическая оценка архивных закрытий"},
                   actual_exit={"status": "UNKNOWN"}, spendable_cash={"status": "UNKNOWN"},
                   annual_scenario_risk={"status": "UNKNOWN"}, strict_s01={"status": "UNKNOWN"})
    output.mkdir(parents=True)
    write_csv(output / "drawdown.csv", drawdowns)
    write_csv(output / "pairs.csv", pairs)
    write_csv(output / "thresholds.csv", boundaries)
    write_csv(output / "pair_limits.csv", bounds)
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=fraction_json,
                                                    allow_nan=False) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(drawdowns, boundaries, errors, counts, worst_pair), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование - run.py КОРЕНЬ НОВЫЙ_ВЫХОД")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
