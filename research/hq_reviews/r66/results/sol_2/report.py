from fractions import Fraction

from adapter import SCENARIOS, UNKNOWN, require


def mean(values):
    rows = tuple(values)
    if not rows:
        raise ValueError("Нет полных корзин для среднего")
    return Fraction(sum(rows), len(rows))


def sign(value):
    return (value > 0) - (value < 0)


def summarize(rows, witnesses):
    complete = [r for r in rows if r["status"] == "CONDITIONAL"]
    closed = [r for r in rows if r["status"] != "INCOMPLETE"]
    partial = len(closed) - len(complete)
    fields = ("z", "h_bp", "b_bp", "delta_bp", "h_mean", "b_mean",
              "delta_distance_bp", "delta_spread_credit_bp")
    all_complete = {k: mean(r[k] for r in complete) for k in fields}
    require(all_complete["delta_bp"] == all_complete["b_bp"] - all_complete["h_bp"] ==
            all_complete["delta_distance_bp"] + all_complete["delta_spread_credit_bp"],
            "mean/crps", "Средняя разность не замкнулась по компонентам")
    omitted = [
        {"omitted_signal": excluded["signal"], "retained": len(complete) - 1,
         **{k: mean(r[k] for r in complete if r["signal"] != excluded["signal"]) for k in ("h_bp", "b_bp", "delta_bp")}}
        for excluded in complete
    ]
    for row in omitted:
        row["delta_bp_exact"] = str(row["delta_bp"])
        row["sign"] = sign(row["delta_bp"])
        row["changes_sign"] = row["sign"] != sign(all_complete["delta_bp"])
    net = sum(r["delta_bp"] for r in complete)
    index = {(w["signal"], w["domain"], w["side"]): w for w in witnesses}
    aggregates = []
    for domain, lo_key, hi_key in (("conservative", "lo_bp", "hi_bp"), ("tight", "tight_lo_bp", "tight_hi_bp")):
        lo, hi = mean(r[lo_key] for r in closed), mean(r[hi_key] for r in closed)
        joint = {}
        for side, endpoint in (("lo", lo), ("hi", hi)):
            chosen = [index[r["signal"], domain, side] for r in closed if r["status"] == UNKNOWN]
            require(Fraction(net + sum(w["delta_bp"] for w in chosen), len(closed)) == endpoint,
                    f"bounds/mean/{domain}/{side}", "Свидетели двух пропусков не дают общую границу")
            joint[side] = [{"signal": r["signal"], "z": r["z_witness_exact"], "missing_y": r["missing_y_witness_exact"],
                            "delta_bp": r["delta_bp_exact"]} for r in chosen]
        aggregates.append({"domain": domain, "dates": len(closed), "complete_dates": len(complete), "unknown_dates": partial,
                           "weight_per_date": str(Fraction(1, len(closed))), "lo_bp": lo, "hi_bp": hi,
                           "lo_bp_exact": str(lo), "hi_bp_exact": str(hi), "witnesses": joint,
                           "sign": "NEGATIVE" if hi < 0 else "POSITIVE" if lo > 0 else "CONTAINS_ZERO"})
    examples = []
    for r in complete:
        closer = sign(abs(r["b_mean_error_bp"]) - abs(r["h_mean_error_bp"]))
        worse = sign(r["delta_bp"])
        if closer * worse < 0:
            examples.append({"signal": r["signal"], "entry": r["entry"], "exit": r["exit"],
                             "closer_mean": "B" if closer < 0 else "H",
                             "lower_crps": "B" if worse < 0 else "H",
                             **{k: r[k] for k in fields if k not in ("h_bp", "b_bp")},
                             "h_abs_mean_error_bp": abs(r["h_mean_error_bp"]),
                             "b_abs_mean_error_bp": abs(r["b_mean_error_bp"]),
                             "h_below": r["h_below"], "b_below": r["b_below"],
                             "h_equal": r["h_equal"], "b_equal": r["b_equal"]})
    return {
        "complete": {"dates": len(complete), "weight_per_date": str(Fraction(1, len(complete))),
                     "b_lower": sum(r["delta_bp"] < 0 for r in complete),
                     "h_lower": sum(r["delta_bp"] > 0 for r in complete),
                     "ties": sum(r["delta_bp"] == 0 for r in complete),
                     "h_seen_below_min": sum(r["h_below"] + r["h_equal"] == 0 for r in complete),
                     "h_seen_above_max": sum(r["h_below"] == SCENARIOS for r in complete),
                     "b_seen_below_min": sum(r["b_below"] + r["b_equal"] == 0 for r in complete),
                     "b_seen_above_max": sum(r["b_below"] == SCENARIOS for r in complete),
                     **all_complete, "delta_bp_exact": str(all_complete["delta_bp"])},
        "omitted": omitted, "aggregate_bounds": aggregates, "examples": examples,
    }


def bpf(value):
    return format(value, "+.2f").replace("-", "−").replace(".", ",") if value else "0,00"


def number(value):
    return format(value, ".2f").replace("-", "−").replace(".", ",")


def percent(value):
    return bpf(100 * value) + "%"


def interval(lo, hi):
    return f"[{bpf(lo)} до {bpf(hi)}]"


def chapter(rows, summary, witness):
    data = summary["complete"]
    wide, tight = summary["aggregate_bounds"]
    example = next(r for r in summary["examples"] if r["closer_mean"] == "B")
    impact = max((r for r in rows if r["status"] == "CONDITIONAL"), key=lambda r: abs(r["delta_bp"]))
    remaining = next(r for r in summary["omitted"] if r["omitted_signal"] == impact["signal"])
    first_missing = next(r for r in rows if r["status"] == UNKNOWN)
    witness_min = next(r for r in witness if r["signal"] == first_missing["signal"] and
                       r["domain"] == "tight" and r["side"] == "lo")
    witness_max = next(r for r in witness if r["signal"] == first_missing["signal"] and
                       r["domain"] == "tight" and r["side"] == "hi")
    lines = [
        "## Сопоставление прогнозов на одной корзине",
        "",
        "Для каждого сигнала взята одна корзина из 16 активных выпусков с долями по 5% и 20% денег с нулевой доходностью. Период наблюдения начинается на первом закрытии после сигнала и заканчивается на первом закрытии следующего окна. Доходность включает валовые права, возникшие после входа и до выхода включительно, без комиссий и реинвестирования. Для H с историческим прогнозом и B с бустингом каждый из 60 сценариев корзины построен из одной сохраненной совместной строки",
        "",
        "CRPS измерена в базисных пунктах шкалы доходности. Из среднего абсолютного расстояния от сценариев до наблюдения вычитается половина среднего расстояния между сценариями. Второй член совпал при суммировании по всем упорядоченным парам строк, включая диагональ, и по взвешенной сумме упорядоченных значений корзины. Отрицательная разность B−H соответствует меньшему CRPS у B",
        "",
        "| Сигнал | Выход | Исход | Среднее H | Среднее B | B−H, б.п. |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        if r["status"] == "CONDITIONAL":
            delta = bpf(r["delta_bp"])
        elif r["status"] == UNKNOWN:
            delta = interval(r["tight_lo_bp"], r["tight_hi_bp"])
        else:
            delta = "нет горизонта"
        lines.append(f"| {r['signal']} | {r['exit']} | {percent(r['z']) if r['z'] != UNKNOWN else 'н.д.'} | "
                     f"{percent(r['h_mean']) if 'h_mean' in r else 'н.д.'} | "
                     f"{percent(r['b_mean']) if 'b_mean' in r else 'н.д.'} | {delta} |")
    lines += [
        "",
        f"На девяти полных корзинах средний CRPS равен {number(data['h_bp'])} б.п. у H и {number(data['b_bp'])} б.п. у B. Средняя разность {bpf(data['delta_bp'])} б.п. складывается из {bpf(data['delta_distance_bp'])} б.п. за близость сценариев к наблюдению и {bpf(data['delta_spread_credit_bp'])} б.п. за их разброс. На {data['b_lower']} датах CRPS ниже у B, на {data['h_lower']} у H. Наиболее влиятельный сигнал {impact['signal']} дает {bpf(impact['delta_bp'])} б.п. Без его слагаемого средняя разность по остальным восьми датам составляет {bpf(remaining['delta_bp'])} б.п.",
        "",
        f"На сигнале {example['signal']} наблюдаемая доходность составила {percent(example['z'])}. Среднее B было ближе к наблюдению, на {number(example['b_abs_mean_error_bp'])} б.п. против {number(example['h_abs_mean_error_bp'])} б.п. у H. Ниже наблюдения лежали {example['b_below']} сценариев B и {example['h_below']} сценариев H из 60. Первый член CRPS благоприятствовал B на {number(abs(example['delta_distance_bp']))} б.п., но его меньший разброс сократил вычитаемый член на {number(example['delta_spread_credit_bp'])} б.п. В результате CRPS B больше на {number(example['delta_bp'])} б.п.",
        "",
        f"Две неполные корзины эксперимента содержат по одному отсутствующему исходу. Для каждой даты одна и та же доходность корзины Z используется для обоих прогнозов. Разность CRPS линейна между сценарными узлами и постоянна правее последнего узла. Ее точные пределы получены на нижней границе и в этих узлах. При одном лишь ограничении Z ≥ −80% средняя разность с весом 1/11 по завершенным датам лежит в {interval(wide['lo_bp'], wide['hi_bp'])} б.п. Если зафиксировать 15 известных доходностей и потребовать неотрицательной конечной стоимости шестнадцатой акции, интервал сужается до {interval(tight['lo_bp'], tight['hi_bp'])} б.п. и лежит целиком ниже нуля",
        "",
        f"Для корзины от {first_missing['signal']} нижнюю границу {bpf(witness_min['delta_bp'])} б.п. дает гипотетическая доходность пропущенного выпуска {percent(witness_min['missing_y_witness'])}, верхнюю {bpf(witness_max['delta_bp'])} б.п. дает {percent(witness_max['missing_y_witness'])}. Эти аргументы показывают достижимость границ при заданном ограничении. Наблюдаемый исход по выпуску неизвестен",
        "",
        "![Разность CRPS на полных и неполных корзинах](figure.svg)",
        "",
        "Границы описывают арифметику пропусков на этой сетке разработки. Исключение самого влиятельного месяца отвечает на отдельный вопрос о чувствительности к составу дат. У сигнала 30 ноября нет следующего выхода, и он исключен из обоих сравнений. Одна фиксированная корзина, 11 завершенных интервалов и неизвестное время публикации прогноза ограничивают перенос вывода на другие веса, независимые данные и годовой риск",
        "",
    ]
    return "\n".join(lines)


def figure(rows):
    closed = [r for r in rows if r["status"] != "INCOMPLETE"]
    axis_min, axis_max = -400, 125
    x0, x1 = 168, 764

    def pos(v):
        return x0 + float((v - axis_min) * Fraction(x1 - x0, axis_max - axis_min))

    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1060 665" role="img" aria-labelledby="title description">',
        '<title id="title">Разность CRPS на фиксированной корзине</title>',
        '<desc id="description">Девять точек для известных исходов и два интервала для пропусков. Меньшая оценка соответствует лучшему прогнозу.</desc>',
        '<rect width="1060" height="665" fill="#ffffff"/>',
        '<g font-family="Arial, DejaVu Sans, sans-serif" fill="#1e293b">',
        '<text x="34" y="46" font-size="29" font-weight="700">Как менялась разность ошибок корзины</text>',
        '<text x="35" y="78" font-size="17">США, 11 завершенных интервалов разработки, CRPS B−H, б.п.</text>',
        '<text x="34" y="121" font-size="15" font-weight="700">Дата сигнала</text>',
        '<text x="1041" y="121" font-size="15" text-anchor="end" font-weight="700">Оценка или тесные границы</text>',
    ]
    for tick in (-400, -300, -200, -100, 0, 100):
        x = pos(tick)
        shade = "#405268" if tick == 0 else "#e1e6ec"
        lines += [f'<path d="M {x:.2f} 138 V 533" stroke="{shade}"/>',
                  f'<text x="{x:.2f}" y="557" text-anchor="middle" font-size="14">{str(tick).replace("-", "−")}</text>']
    for i, row in enumerate(closed):
        y = 154 + 36 * i
        lines.append(f'<text x="34" y="{y + 5}" font-size="15">{row["signal"]}</text>')
        if row["status"] == "CONDITIONAL":
            delta = row["delta_bp"]
            fill = "#08776e" if delta < 0 else "#a64830"
            lines.append(f'<circle cx="{pos(delta):.2f}" cy="{y}" r="5.5" fill="{fill}"/>')
            label = bpf(delta)
        else:
            lo, hi = pos(row["lo_bp"]), pos(row["hi_bp"])
            a, b = pos(row["tight_lo_bp"]), pos(row["tight_hi_bp"])
            lines += [f'<path d="M {lo:.2f} {y} H {hi:.2f}" stroke="#6b5794" stroke-dasharray="4 2" stroke-width="2"/>',
                      f'<path d="M {a:.2f} {y} H {b:.2f}" stroke="#6b5794" stroke-width="5"/>',
                      f'<path d="M {a:.2f} {y - 6} v 12 M {b:.2f} {y - 6} v 12" stroke="#6b5794" stroke-width="2"/>']
            label = interval(row["tight_lo_bp"], row["tight_hi_bp"])
        lines.append(f'<text x="1041" y="{y + 5}" text-anchor="end" font-size="15">{label}</text>')
    lines += [
        '<text x="34" y="595" font-size="15">Точка означает полный исход, линия показывает тесные границы, пунктир - границы только при Z ≥ −80%</text>',
        '<text x="34" y="626" font-size="15">Фиксированные доли, условные исходы, без комиссии. Сигнал 30.11 без выхода в расчете отсутствует</text>',
        '</g></svg>',
        '',
    ]
    return "\n".join(lines)
