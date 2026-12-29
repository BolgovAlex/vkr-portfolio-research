"""Три единицы наблюдения на принятых сводках США"""

from fractions import Fraction as Q
from math import comb

YEARS = ("2019", "2020", "2021")
PAIRS = ("B-H", "B-M")
EXAMPLE = ("2021", "2021-01-29")
ISSUES = 16
POSSIBLE = comb(ISSUES, 2)


def mean(values):
    return sum(values, Q(0)) / len(values)


def indexed(rows, *columns):
    result = {tuple(r[k] for k in columns): r for r in rows}
    if len(result) != len(rows):
        raise ValueError("Повтор ключа " + ",".join(columns))
    return result


def agree(a, b, places):
    # Две независимо округленные публикации могут отличаться на единицу разряда
    if abs(Q(a) - Q(b)) > Q(1, 10**places):
        raise ValueError(f"Расхождение на уровне {places} знаков")


def points(row, model):
    # Балл кратен половине, в источнике доля округлена до 12 знаков
    n = int(row["known"])
    credit = Q(row[model + "_credit"])
    half_units = round(2*n*credit)
    agree(Q(half_units, 2*n), credit, 12)
    return Q(half_units, 2)


def forecast(rows, group):
    def average(key):
        return mean([Q(r[key]) for r in rows])

    def rate(model):
        return 100*mean([points(r, model) / int(r["known"]) for r in rows])

    missing = sum(int(r["missing"]) for r in rows)
    known = sum(int(r["known"]) for r in rows)
    if any(int(r["known"]) + int(r["missing"]) != POSSIBLE for r in rows):
        raise ValueError("Покрытие пар на дату")
    missing_issues = {comb(n, 2): ISSUES-n for n in range(2, ISSUES+1)}
    h, b = rate("h"), rate("b")
    more = [r for r in rows if points(r, "b") > points(r, "h")]
    return dict(group=group, dates=len(rows), known=known, missing=missing,
                possible=known+missing, missing_dates=sum(int(r["missing"]) > 0 for r in rows),
                missing_issues=sum(missing_issues[int(r["known"])] for r in rows),
                h_pct=h, b_pct=b, gap_pp=b-h, h_score=average("h_score"),
                b_score=average("b_score"), brier_gap=average("b_minus_h"),
                lo=average("delta_lo"), hi=average("delta_hi"),
                h_half_lo=average("h_vs_half_lo"), h_half_hi=average("h_vs_half_hi"),
                b_half_lo=average("b_vs_half_lo"), b_half_hi=average("b_vs_half_hi"),
                better_rank=len(more), worse_score=sum(Q(r["b_minus_h"]) > 0 for r in more))


def forecast_panel(dates, comparison):
    keys = indexed(dates, "year", "signal")
    control = indexed(comparison, "year")
    panel = []
    for year in (*YEARS, "ALL"):
        rows = [r for r in dates if year == "ALL" or r["year"] == year]
        f = forecast(rows, year)
        ref = control[year,]
        for field in ("known", "missing", "dates", "h_score", "b_score"):
            agree(f[field], ref[field], 12)
        for field, column in (("lo", "delta_lo"), ("hi", "delta_hi"),
                              ("brier_gap", "b_minus_h"), ("h_half_lo", "h_vs_half_lo"),
                              ("b_half_lo", "b_vs_half_lo"), ("h_half_hi", "h_vs_half_hi"),
                              ("b_half_hi", "b_vs_half_hi")):
            agree(f[field], ref[column], 12)
        for model in ("b", "h"):
            agree(f[model+"_pct"]/100, ref[model+"_credit"], 12)
        panel.append(f)
    if len(keys) != 33:
        raise ValueError("Число сигналов")
    panel.append(forecast([r for r in dates if r["missing"] == "0"], "FULL_16"))
    return panel


def split(rows, year, pair):
    selected = [Q(p["log_bp"]) for p in rows if p["complete_three"] == "1"]
    omitted = [Q(p["log_bp"]) for p in rows if p["complete_three"] == "0"]
    n = len(rows)
    if not selected or not omitted or len(selected)+len(omitted) != n:
        raise ValueError("Невозможно разделить даты по трем счетам")
    all_bp = mean(selected + omitted)
    return dict(year=year, pair=pair, n=n, selected=len(selected), omitted=len(omitted),
                selected_mean_bp=mean(selected), omitted_mean_bp=mean(omitted),
                selected_sum_bp=sum(selected), omitted_sum_bp=sum(omitted),
                selected_contrib_bp=sum(selected)/n, omitted_contrib_bp=sum(omitted)/n,
                mean_bp=all_bp, selection_shift_bp=mean(selected)-all_bp)


def money_panel(pairs, summary):
    data = indexed(pairs, "year", "signal", "pair")
    control = indexed(summary, "year", "pair", "sample")
    for year, signal, pair in data:
        if pair != "B-H":
            continue
        a, b, c = [data[year, signal, k] for k in ("B-H", "H-M", "B-M")]
        for col in ("start", "end", "period", "known_pairs", "complete_three"):
            if not a[col] == b[col] == c[col]:
                raise ValueError("Разные срезы счетов")
        agree(Q(a["log_bp"]) + Q(b["log_bp"]), c["log_bp"], 9)
    result = []
    for year in (*YEARS, "ALL"):
        for pair in PAIRS:
            rows = [r for r in pairs if r["pair"] == pair and (year == "ALL" or r["year"] == year)]
            x = split(rows, year, pair)
            for tag, count, field in (("ALL", "n", "mean_bp"), ("THREE", "selected", "selected_mean_bp")):
                ref = control[year, pair, tag]
                agree(x[count], ref["periods"], 9)
                agree(x[field], ref["mean_log_bp"], 9)
            result.append(x)
    return result


def align(dates, pairs):
    by_signal = indexed(dates, "year", "signal")
    money = indexed(pairs, "year", "signal", "pair")
    if set(money) != {(*key, p) for key in by_signal for p in (*PAIRS, "H-M")}:
        raise ValueError("Не совпадают год старта и сигнал")
    bridge, selected, omitted = [], [], []
    for key, d in sorted(by_signal.items()):
        h, m = money[*key, "B-H"], money[*key, "B-M"]
        if d["known"] != h["known_pairs"] or not d["signal"] < h["start"] < h["end"]:
            raise ValueError("Расхождение покрытия или границ")
        common = h["complete_three"] == "1"
        (selected if common else omitted).append(d)
        bridge.append(dict(year=key[0], signal=key[1], start=h["start"], end=h["end"],
                           known=int(d["known"]), missing=int(d["missing"]),
                           full_16=int(d["missing"] == "0"), complete_three=int(common),
                           gap_pp=100*(points(d, "b")-points(d, "h"))/int(d["known"]),
                           brier_gap=Q(d["b_minus_h"]), bh_log_bp=Q(h["log_bp"]),
                           bm_log_bp=Q(m["log_bp"])))
    return bridge, [forecast(selected, "THREE"), forecast(omitted, "OMITTED")]


def worked_example(dates, pairs):
    d = indexed(dates, "year", "signal")[EXAMPLE]
    p = indexed(pairs, "year", "signal", "pair")[*EXAMPLE, "B-H"]
    calc = Q(p["exposure_bp"]) + Q(p["selection_bp"]) - Q(p["fee_diff_bp"])
    agree(calc, p["observed_bp"], 9)
    return dict(year=d["year"], signal=d["signal"], start=p["start"], end=p["end"],
                known=int(d["known"]), b_points=points(d, "b"), h_points=points(d, "h"),
                b_pct=100*points(d, "b")/int(d["known"]), h_pct=100*points(d, "h")/int(d["known"]),
                b_score=Q(d["b_score"]), h_score=Q(d["h_score"]), brier_gap=Q(d["b_minus_h"]),
                exposure_bp=Q(p["exposure_bp"]), selection_bp=Q(p["selection_bp"]),
                fee_bp=Q(p["fee_diff_bp"]), simple_bp=calc, log_bp=Q(p["log_bp"]))


def calendar_panel(annual, years, pairs):
    full = indexed(annual, "year", "pair")
    controls = indexed(years, "pair")
    result = []
    for pair in PAIRS:
        monthly = []
        for year in YEARS:
            rows = sorted((p for p in pairs if p["year"] == year and p["pair"] == pair),
                          key=lambda p: p["start"])
            if len(rows) != 11 or any(x["end"] != y["start"] for x, y in zip(rows, rows[1:])):
                raise ValueError("Разрыв внутренних интервалов")
            ref = full[year, pair]
            inside = sum(Q(p["log_bp"]) for p in rows)
            monthly.append(Q(ref["mean_bp"]))
            total = 12*monthly[-1]
            result.append(dict(year=year, pair=pair, first=rows[0]["start"], last=rows[-1]["end"],
                               intervals=len(rows), internal_mean_bp=inside/len(rows),
                               internal_sum_bp=inside, months=12, monthly_bp=monthly[-1],
                               year_bp=total, edges_bp=total-inside, effect=ref["effect"], s01=ref["s01"]))
        agree(mean(monthly), controls[pair,]["mean_bp"], 12)
    return result
