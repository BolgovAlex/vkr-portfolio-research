"""Средние контрасты, пороги и смена знака на фиксированной сетке ставок"""

import csv
from math import fsum, log, log1p
import json
from pathlib import Path
import sys

import numpy as np


TRADE_FIELDS = ("buys", "sales", "turnover", "commission", "slippage", "cost")
PUBLIC_TRADE = ("buys_pp", "sales_pp", "exit_pp", "turnover_pp", "commission_bp", "slippage_bp")
PUBLIC_GROWTH = ("gross_bp", "cost_bp", "net_bp", "break_even_bp", "target_bp")
SIGN_COUNTS = ("positive", "zero", "negative")
TURN_COUNTS = ("turnover_higher", "turnover_lower")
DIGITS = 6


def _flows(turnover, fee_bp, slip_bp):
    # Обе структуры имеют одинаковые 80% в акциях после затрат
    f, s = fee_bp / 10000, slip_bp / 10000
    balance = 0.8 * (f + s) / (1 + 0.8 * f * s)
    buys = turnover * (1 - balance) / 2
    sales = turnover * (1 + balance) / 2
    return dict(
        buys=buys,
        sales=sales,
        turnover=turnover,
        commission=f * ((1 + s) * buys + (1 - s) * sales),
        slippage=s * turnover,
    )


def _panel(rows, api, feed):
    dates = tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
    feed.require(tuple((r["day"], r["end"]) for r in rows) == dates, "Календарь")
    feed.require(sum(r["ready"] for r in rows) == 205, "Активные месяцы")
    results = {rate: {name: [] for name in TRADE_FIELDS} for rate in api.GRID}
    gross, references, protected = [], [], []
    for row in rows:
        points = {rate: api._points(feed, row, *rate) for rate in api.GRID}
        feed.require(points[api.BASE] == row["points"], "Основная ставка")
        # Все переоценки перехода завершены до обращения к исходу
        v, e = (row["y"][label] for label in ("V", "E"))
        v_log, e_log = log1p(v), log1p(e)
        gross.append(v_log - e_log)
        v_base, e_base = (points[api.BASE][label]["A"] for label in ("V", "E"))
        references.append((e, feed.loss(e), row["e"]))
        protected.append((
            v, feed.loss(v), log(v_base), log(e_base),
            max(0.0, 1 - v_base * (1 + v)), max(0.0, 1 - e_base * (1 + e)),
        ))
        for rate, pair in points.items():
            trade = api._components(pair)
            for name in TRADE_FIELDS:
                results[rate][name].append(trade[name])
            reconstructed = _flows(trade["turnover"], *rate)
            feed.require(
                all(abs(val - trade[key]) <= 5e-12 for key, val in reconstructed.items()),
                "Разложение оборота",
            )
            if not row["ready"]:
                feed.require(gross[-1] == 0 and not any(trade.values()), "Общий выход")
    return (
        np.asarray(gross),
        {rate: {k: np.asarray(v) for k, v in data.items()} for rate, data in results.items()},
        np.asarray(references).T,
        np.asarray(protected).T,
    )


def _entry(value=None, reason=""):
    return dict(value=value, status="OK" if value is not None else "UNKNOWN", reason=reason)


def _identity():
    return dict(value=0.0, status="IDENTITY", reason="")


def _admit(series, guard, publication, multiplier):
    if publication.support(series) < 5:
        return _entry(reason="LOW_SUPPORT")
    if not guard.admit(series):
        return _entry(reason="DISCLOSURE")
    value = multiplier * fsum(series) / len(series)
    return _entry(round(value, DIGITS) or 0.0)


def _derive(value):
    return _entry(round(value, DIGITS) or 0.0)


def _sign(number):
    return "positive" if number > 0 else "negative" if number < 0 else "zero"


def _stable_sign(series, publication):
    if publication.support(series) < 5:
        return None
    value = fsum(series)
    oriented = series if value > 0 else -series
    largest = sorted((x for x in oriented if x > 0), reverse=True)[:4]
    if abs(value) - fsum(largest) <= publication.EPS:
        return None
    return _sign(value)


def _turnover(data, rate, guard, publication):
    fee, slip = rate
    relevant = ["buys", "sales", "turnover"]
    if fee:
        relevant.append("commission")
    if slip:
        relevant.append("slippage")
    if any(publication.support(data[name]) < 5 for name in relevant):
        trade = _entry(reason="LOW_SUPPORT_COMPONENT")
    else:
        trade = _admit(data["turnover"], guard, publication, 100)
    output = {"turnover_pp": trade, "exit_pp": _identity()}
    if trade["value"] is None:
        for key in ("buys_pp", "sales_pp", "commission_bp", "slippage_bp"):
            output[key] = _entry(reason=trade["reason"])
    else:
        # Использовать опубликованный оборот и его единицы во всех производных ячейках
        flows = _flows(trade["value"], *rate)
        for key in ("buys", "sales"):
            output[key + "_pp"] = _derive(flows[key])
        for key in ("commission", "slippage"):
            output[key + "_bp"] = _derive(100 * flows[key])
    if not fee:
        output["commission_bp"] = _identity()
    if not slip:
        output["slippage_bp"] = _identity()
    return output


def _neighbor_changes(raw, visible, api, publication):
    changes = {}
    for axis, grid in (("fee", api.FEE_GRID), ("slip", api.SLIP_GRID)):
        pairs = []
        for left, right in zip(grid[:-1], grid[1:], strict=True):
            left_sign, right_sign = (visible[rate]["net_sign"] for rate in (left, right))
            if left_sign == "UNKNOWN" or right_sign == "UNKNOWN":
                status = "UNKNOWN"
            elif publication.support(raw[right] - raw[left]) < 5:
                status = "UNKNOWN"
            elif left_sign == right_sign:
                status = "SAME"
            elif "zero" in (left_sign, right_sign):
                status = "TOUCH"
            else:
                status = "FLIP"
            pairs.append(dict(left=list(left), right=list(right), status=status))
        changes[axis] = pairs
    return changes


def _public_bound_sign(row):
    """Установить знак без численной оценки скрытой разности ln A"""
    g = row["gross_bp"]["value"]
    t = row["turnover_pp"]["value"]
    if g is None or t is None:
        return "UNKNOWN"
    f, s = row["fee_bp"] / 10000, row["slip_bp"] / 10000
    slope = (f + s) / (1 + 0.8 * f * s)
    max_turnover = 1.8 + 1e-9
    min_a = 1 - max_turnover * (f + s + f * s)
    center = g / 10000 - slope * t / 100
    # ln(A_V/A_E) отличается от A_V − A_E не больше чем на
    # |A_V − A_E| * (1 / min_a − 1). Добавлены округление и допуск арифметики
    rounding = 0.5 * 10**(-DIGITS) * (1 / 10000 + slope / 100) + 2e-11
    error = slope * max_turnover * (1 / min_a - 1) + rounding
    return _sign(center) if abs(center) > error else "UNKNOWN"


def complete_public_signs(summary):
    grid = {(row["fee_bp"], row["slip_bp"]): row for row in summary["grid"]}
    for row in grid.values():
        if row["net_sign"] == "UNKNOWN":
            row["net_sign"] = _public_bound_sign(row)
        row["net_sign_source"] = (
            "VALUE" if row["net_bp"]["value"] is not None and row["net_bp"]["value"] != 0
            else "PUBLIC_BOUND" if row["net_sign"] != "UNKNOWN" and row["net_sign"] == _public_bound_sign(row)
            else "STABLE_MONTHS" if row["net_sign"] != "UNKNOWN"
            else "UNKNOWN"
        )
    for pairs in summary["adjacent"].values():
        for pair in pairs:
            left, right = (grid[tuple(pair[k])] for k in ("left", "right"))
            sources = (left["net_sign_source"], right["net_sign_source"])
            if pair["status"] == "UNKNOWN" and (
                "PUBLIC_BOUND" in sources and set(sources) <= {"VALUE", "PUBLIC_BOUND"}
            ):
                if left["net_sign"] == right["net_sign"]:
                    pair["status"] = "SAME"
                elif "zero" in (left["net_sign"], right["net_sign"]):
                    pair["status"] = "TOUCH"
                else:
                    pair["status"] = "FLIP"
    return summary


def analyze(rows, api, feed, publication):
    gross, trades, refs, controls = _panel(rows, api, feed)
    n = len(rows)
    guard = publication.Disclosure(refs, n)
    gross_public = _admit(gross, guard, publication, 10000)
    net = {rate: gross + series["cost"] for rate, series in trades.items()}
    cost_public = {(0, 0): _identity()}
    priority = (api.BASE, (50, 0), (10, 100), (3, 0), (5, 0), (25, 0), (10, 1), (10, 10))
    for rate in priority:
        if publication.support(net[rate]) < 5:
            cost_public[rate] = _entry(reason="LOW_SUPPORT_NET")
        else:
            cost_public[rate] = _admit(trades[rate]["cost"], guard, publication, 10000)
        if rate == api.BASE:
            # Будущая общая публикация по доходности и потерям на исходной ставке
            guard.protect(*controls, trades[api.BASE]["cost"], gross)

    visible = {}
    delta = 10000 * feed.DELTA
    for rate in api.GRID:
        trade = _turnover(trades[rate], rate, guard, publication)
        cost = cost_public[rate]
        c = cost["value"]
        g = gross_public["value"]
        total = _entry(reason="DEPENDENCY_SUPPRESSED") if c is None or g is None else _derive(g + c)
        sign = _stable_sign(net[rate], publication) or "UNKNOWN"
        if total["value"] is not None:
            reported, full = _sign(total["value"]), _sign(fsum(net[rate]))
            if reported == full:
                sign = full
        counts = {key: sum(_sign(float(value)) == key for value in net[rate]) for key in SIGN_COUNTS}
        visible[rate] = dict(
            fee_bp=rate[0], slip_bp=rate[1],
            **trade,
            gross_bp=gross_public, cost_bp=cost, net_bp=total,
            break_even_bp=_entry(reason=cost["reason"]) if c is None else _derive(-c),
            target_bp=_entry(reason=cost["reason"]) if c is None else _derive(delta - c),
            net_sign=sign,
            turnover_higher=int(np.count_nonzero(trades[rate]["turnover"] > feed.EPS)),
            turnover_lower=int(np.count_nonzero(trades[rate]["turnover"] < -feed.EPS)),
            **counts,
        )

    summary = complete_public_signs(dict(
        status="OK", transitions=n, active_months=205, materiality_bp=delta,
        depth="UNKNOWN", actual_execution="UNKNOWN", annual_result="UNKNOWN",
        grid=[visible[rate] for rate in api.GRID],
        adjacent=_neighbor_changes(net, visible, api, publication),
    ))
    feed.require(
        all(row["net_sign_source"] != "PUBLIC_BOUND"
            or row["net_sign"] == _sign(fsum(net[tuple(rate)]))
            for rate, row in zip(api.GRID, summary["grid"], strict=True)),
        "Публичная граница знака",
    )
    return summary


def _display(metric):
    return "UNKNOWN" if metric["value"] is None else (
        f"{metric['value']:+.6f}".replace(".", ",").replace("-", "−")
    )


def section(summary):
    base = next(row for row in summary["grid"] if (row["fee_bp"], row["slip_bp"]) == (10, 0))
    high_slip = next(row for row in summary["grid"] if (row["fee_bp"], row["slip_bp"]) == (10, 100))
    target = f"{summary['materiality_bp']:.6f}".replace(".", ",")
    labels = {"positive": "плюс", "negative": "минус", "zero": "ноль", "UNKNOWN": "UNKNOWN"}
    lines = [
        "# Оборот, расходы и порог роста при одинаковой доле акций",
        "",
        f"При комиссии 10 б.п. разность чистого логарифмического прироста V минус E "
        f"равна {_display(base['net_bp'])} б.п. в среднем по {summary['transitions']} "
        f"переходам. Вклад расходов через ln A равен {_display(base['cost_bp'])} б.п. "
        f"При неблагоприятном сдвиге 1% и той же комиссии чистая разность равна "
        f"{_display(high_slip['net_bp'])} б.п. Ориентир среднего эффекта δ равен {target} б.п.",
        "",
        "На каждом сигнале V и E начинают с одного сохраненного состояния M "
        "с исторической комиссией 3 б.п. На активных датах обе структуры держат "
        "80% капитала в акциях после затрат. У V веса минимизируют разброс "
        "исторических сценариев, у E веса равные. Фиксированные веса переоценены "
        "при каждом тарифе до обращения к исходу месяца",
        "",
        "| Тариф, б.п. на сторону | Сдвиг, б.п. | Сдвиг цены, % | Δ покупок, п.п. | Δ продаж, п.п. | "
        "Δ выходов, п.п. | Δ оборота, п.п. | Δ комиссии, б.п. капитала | Δ потерь от сдвига, б.п. капитала |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in summary["grid"]:
        values = " | ".join(_display(row[key]) for key in PUBLIC_TRADE)
        pct = f"{row['slip_bp'] / 100:.2f}".replace(".", ",")
        lines.append(f"| {row['fee_bp']} | {row['slip_bp']} | {pct} | {values} |")

    lines += [
        "",
        "Все разности V минус E. Покупки, продажи, выходы, оборот и прямые "
        "расходы приведены к входящему капиталу. Оборот включает обе стороны "
        "и обязательные выходы, которые совпадают у V и E. Комиссия взимается "
        "с цены исполнения, потери от сдвига относятся к исходной отметке. "
        f"При основной ставке оборот V ниже в {base['turnover_lower']} из 205 "
        f"активных месяцев и выше в {base['turnover_higher']} по порогу 10⁻¹⁰ капитала",
        "",
        "| Комиссия, б.п. | Сдвиг, б.п. | Валовой лог-эффект, б.п. | Вклад ln A, б.п. | "
        "Чистый лог-эффект, б.п. | Знак | Валовой порог равенства, б.п. | "
        "Валовой порог для δ, б.п. |",
        "| ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |",
    ]
    for row in summary["grid"]:
        g, c, net, even, target = (_display(row[key]) for key in PUBLIC_GROWTH)
        sign = labels[row["net_sign"]]
        lines.append(
            f"| {row['fee_bp']} | {row['slip_bp']} | {g} | {c} | {net} | {sign} | {even} | {target} |"
        )

    lines += [
        "",
        "Чистая разность равна валовой разности ln(1 + y) плюс разность ln A. "
        "При закрытой величине ln A знак может следовать из открытого оборота T. "
        "Равная доля 80% дает ΔA = −(f + s)ΔT/(1 + 0,8fs). При обороте до "
        "1,8 входящего капитала A не ниже 1 − 1,8(f + s + fs). "
        "Эта граница ограничивает отклонение ln(A_V/A_E) от ΔA. "
        "Так установлен знак при комиссии 5 б.п. без сдвига и при сдвиге "
        "1 б.п. с комиссией 10 б.п. "
        "Валовой порог равенства равен минус разности ln A. Для достижения "
        "ориентира среднего δ = ln(1,005)/12 к порогу прибавляется δ. "
        "Это условие по среднему. Критерий преимущества по росту дополнительно "
        "требует положительной нижней границы парного интервала",
        "",
    ]
    for axis, title in (("fee", "Комиссия при нулевом сдвиге"), ("slip", "Сдвиг при комиссии 10 б.п.")):
        pairs = summary["adjacent"][axis]
        index = 0 if axis == "fee" else 1
        flips = [f"{p['left'][index]} и {p['right'][index]} б.п." for p in pairs if p["status"] == "FLIP"]
        ties = [f"{p['left'][index]} и {p['right'][index]} б.п." for p in pairs if p["status"] == "TOUCH"]
        unknown = sum(p["status"] == "UNKNOWN" for p in pairs)
        switch = ", ".join(flips) if flips else "0 смен знака среди соседних пар с подтвержденным знаком"
        line = f"{title} - {switch}"
        if ties:
            line += f". Касания нуля между точками {', '.join(ties)}"
        if unknown:
            line += f". Пар со статусом UNKNOWN - {unknown}"
        lines.extend((line, ""))

    lines += [
        "Проверены только соседние точки каждой заданной сетки. "
        "На 65 денежных месяцах обе структуры оплачивают один выход "
        "и разности равны нулю. Все средние делятся на 270. При недостаточной "
        "опоре или восстановимой малой разности численное значение имеет "
        "статус UNKNOWN. Счетчики знаков по месяцам приведены в [friction.csv](friction.csv)",
        "",
        "Вымышленный пример. При отметке 100 USD, сдвиге 1% и комиссии "
        "10 б.п. покупка проходит по 101 USD, комиссия равна 0,101 USD "
        "и отток составляет 101,101 USD. Продажа проходит по 99 USD, "
        "комиссия составляет 0,099 USD и чистая выручка 98,901 USD",
        "",
        "Расчет описывает разовую переоценку заданных дробных весов при "
        "условной немедленной доступности выручки. Глубина стакана, "
        "фактическое исполнение и годовой результат "
        "на собственной траектории имеют статус UNKNOWN",
        "",
    ]
    return "\n".join(lines)


def write(out, summary):
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    fields = (
        "fee_bp", "slip_bp", "net_sign", "net_sign_source", *SIGN_COUNTS, *TURN_COUNTS,
        *(f"{key}_{name}" for key in (*PUBLIC_TRADE, *PUBLIC_GROWTH) for name in ("value", "status", "reason")),
    )
    with (out / "friction.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in summary["grid"]:
            visible = {key: row[key] for key in ("fee_bp", "slip_bp", "net_sign", "net_sign_source", *SIGN_COUNTS, *TURN_COUNTS)}
            for key in (*PUBLIC_TRADE, *PUBLIC_GROWTH):
                visible.update({f"{key}_{name}": val for name, val in row[key].items()})
            writer.writerow(visible)
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(argv):
    repo, out, data = (Path(arg).resolve() for arg in argv)
    if out.exists() or out.is_relative_to(repo):
        raise ValueError("Нужен новый выход вне репозитория")
    sys.path.insert(0, str(repo / "research" / "hq_reviews"))
    from r153 import feed
    from r153.results.sol_4 import api, publication

    rows = tuple(feed.walk(data))
    write(out, analyze(rows, api, feed, publication))


if __name__ == "__main__":
    main(sys.argv[1:])
