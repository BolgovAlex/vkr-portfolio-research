"""Числа для рукописи, рисунка и устного ответа"""

from fractions import Fraction as Q

ROOT = "research/hq_reviews/r96/results/astra/output/"
SPAN = "2019-2021"
KNOWN = "Условные исходы, равный вес дат, половина балла за равенство"
RANGE = "Границы по связанным пропускам, без оценки переноса на новые даты"
ACCOUNT = "Прежние условные счета США, смена состава дат не является торговым правилом"
YEAR = "Отдельные годовые старты прежней версии, результат S01 неизвестен"
LOG = "лог. б.п. за интервал"
SIMPLE = "б.п. простого прироста"
SCORE = "ошибка Брайера"


def number(value):
    if isinstance(value, Q):
        return str(value.numerator) if value.denominator == 1 else format(value, ".12f")
    return str(value)


def claims(tables):
    out = []

    def record(scope, period, metric, value, unit, path, key, limit):
        out.append(dict(id=f"astra_{len(out)+1:03}", scope=scope, period=period,
                        metric=metric, value=number(value), unit=unit,
                        source_path=path, source_key=key, limit=limit))

    def cell(table, row, keys, field, scope, period, metric, unit, limit):
        key = ",".join(k+"="+str(row[k]) for k in keys)
        record(scope, period, metric, row[field], unit, ROOT+table+".csv",
               key+",field="+field, limit)

    for f in tables.get("forecast", []):
        group = f["group"]
        period = group if group.isdecimal() else SPAN
        fields = {"gap_pp": "п.п.", "brier_gap": SCORE}
        if group == "ALL":
            fields.update(dates="даты", known="пары", missing="пары", possible="пары",
                          missing_dates="даты", missing_issues="исходы бумаг",
                          h_pct="%", b_pct="%", h_score=SCORE, b_score=SCORE,
                          better_rank="даты", worse_score="даты", h_half_lo=SCORE,
                          b_half_lo=SCORE)
        if group in ("FULL_16", "THREE", "OMITTED"):
            fields["dates"] = "даты"
        if group != "FULL_16":
            fields.update(lo=SCORE, hi=SCORE)
        for k, unit in fields.items():
            limit = RANGE if k in ("lo", "hi", "h_half_lo", "b_half_lo") else KNOWN
            cell("forecast", f, ["group"], k, "FORECAST", period,
                 "forecast_"+group+"_"+k, unit, limit)

    if "forecast" in tables:
        for metric, value, unit, key in [
                ("issues", 16, "акции", "бумаг на сигнале"),
                ("pairs_per_date", 120, "пары", "неупорядоченных пар на сигнале"),
                ("scenarios", 60, "сценарии", "совместных сценариев"),
                ("half", "0.25", SCORE, "ошибка при постоянных 50%")]:
            record("FORECAST", SPAN, metric, value, unit,
                   "research/hq_reviews/r89/acceptance/CHAPTER.md",
                   "Как читался прогноз, "+key, KNOWN)

    for e in tables.get("example", []):
        for k, unit in (("known", "пары"), ("b_points", "баллы"), ("h_points", "баллы"),
                        ("b_pct", "%"), ("h_pct", "%"), ("b_score", SCORE),
                        ("h_score", SCORE), ("brier_gap", SCORE), ("exposure_bp", SIMPLE),
                        ("selection_bp", SIMPLE), ("fee_bp", SIMPLE),
                        ("simple_bp", SIMPLE), ("log_bp", LOG)):
            archive = k.endswith("_bp")
            cell("example", e, ["year", "signal"], k,
                 "ARCHIVE" if archive else "FORECAST", e["start"]+"/"+e["end"],
                 "example_B-H_"+k, unit, ACCOUNT if archive else KNOWN)

    for a in tables.get("alignment", []):
        if a["complete_three"] and not a["full_16"]:
            for k in ("known", "missing"):
                cell("alignment", a, ["year", "signal"], k, "FORECAST",
                     a["start"]+"/"+a["end"], "covered_accounts_"+k, "пары", KNOWN)

    for s in tables.get("selection", []):
        if s["year"] != "ALL":
            continue
        for k in ("n", "selected", "omitted", "selected_mean_bp", "omitted_mean_bp",
                  "selected_contrib_bp", "omitted_contrib_bp", "mean_bp", "selection_shift_bp"):
            cell("selection", s, ["year", "pair"], k, "ARCHIVE", SPAN, s["pair"]+"_"+k,
                 LOG if k.endswith("_bp") else "интервалы", ACCOUNT)

    for c in tables.get("calendar", []):
        for k, unit in (("internal_sum_bp", "лог. б.п. за 11 интервалов"),
                        ("year_bp", "лог. б.п. за год"), ("edges_bp", "лог. б.п. за оба края"),
                        ("monthly_bp", "лог. б.п. за месяц"), ("months", "месяцы"),
                        ("intervals", "интервалы")):
            cell("calendar", c, ["year", "pair"], k, "ARCHIVE", c["year"],
                 c["pair"]+"_"+k, unit, YEAR)
    for pair in ("B-H", "B-M"):
        values = [c["monthly_bp"] for c in tables.get("calendar", []) if c["pair"] == pair]
        if len(values) == 3:
            record("ARCHIVE", SPAN, pair+"_calendar_month", sum(values)/3,
                   "лог. б.п. за месяц", "research/hq_reviews/r95/acceptance/output/years.csv",
                   "pair="+pair+",field=mean_bp", YEAR)
    return out
