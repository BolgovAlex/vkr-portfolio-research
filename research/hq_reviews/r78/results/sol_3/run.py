"""Двусторонняя поправка к логарифмическому сравнению по архиву R78."""

import argparse
import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import io
import json
from math import prod
from pathlib import Path


BASE_SHA = "a8f9e38b6b6ebd6d7553b0bf5209d1171d1f83b0"
R78 = Path("research/hq_reviews/r78")
DAILY = Path("research/hq_reviews/r70/archive/daily.csv")
PERIODS = R78 / "shared/periods.csv"
YEARS = ("2019", "2020", "2021")
MODELS = ("B", "H", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
OMISSIONS = {"original": (), "rights": ("rights",), "sales": ("sales",), "both": ("rights", "sales")}
N_PERIODS = 11
BP = 10_000
ANNUAL_FACTOR = Fraction(201, 200)


@dataclass(frozen=True)
class Balance:
    nav: Fraction | None
    cash: Fraction | None
    rights: Fraction | None
    sales: Fraction | None
    stock: Fraction | None


@dataclass(frozen=True)
class Period:
    year: str
    i: int
    start: str | None
    end: str | None
    sessions: int | None


class EvidenceIssue(ValueError):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


def log_bp(ratio, periods=1):
    with localcontext() as ctx:
        ctx.prec = 70
        value = Decimal(ratio.numerator) / Decimal(ratio.denominator)
        return value.ln() * BP / periods


def threshold_hit(ratio, periods=1):
    return ratio**12 >= ANNUAL_FACTOR**periods


def sign_of(ratio):
    return (ratio > 1) - (ratio < 1)


def fmt(value, digits=12):
    return None if value is None else format(value, f".{digits}f")


def iso_date(text):
    if date.fromisoformat(text).isoformat() != text:
        raise ValueError(f"STOP noncanonical date: {text}")
    return text


def load_inputs(root):
    manifest_path = R78 / "role.sha256"
    manifest = (root / manifest_path).read_bytes()
    pinned = {}
    for line in manifest.decode().splitlines():
        digest, name = line.split(maxsplit=1)
        pinned[name] = digest
    hashes = {manifest_path.as_posix(): sha256(manifest).hexdigest()}

    def rows(path):
        content = (root / path).read_bytes()
        key = path.as_posix()
        digest = sha256(content).hexdigest()
        if digest != pinned[key]:
            raise ValueError(f"STOP input hash mismatch: {key}")
        hashes[key] = digest
        return csv.DictReader(io.StringIO(content.decode("utf-8"), newline=""))

    periods = {}
    for row in rows(PERIODS):
        if row["kind"] != "complete":
            continue
        year, i = row["year"], int(row["i"])
        key = year, i
        if year not in YEARS or not 1 <= i <= N_PERIODS or key in periods:
            raise ValueError(f"STOP unexpected or duplicate complete period: {key}")
        periods[key] = Period(year, i, iso_date(row["start"]), iso_date(row["end"]), int(row["sessions"]))

    components = ("nav_usd", "settled_cash_usd", "dividend_receivables_usd", "unsettled_sales_usd", "marked_positions_usd")
    ledgers = {(year, model): {} for year in YEARS for model in MODELS}
    for row in rows(DAILY):
        book = ledgers[row["year"], row["model"]]
        day = iso_date(row["date"])
        if day in book:
            raise ValueError(f"STOP duplicate archive row: {row['year']}/{row['model']}/{day}")
        book[day] = Balance(*(Fraction(row[key]) if row[key] != "" else None for key in components))
    return periods, ledgers, {"base_commit": BASE_SHA, "sha256": hashes}


def require_window(period, ledgers):
    if period.start is None or period.end is None or period.sessions is None:
        raise EvidenceIssue("UNKNOWN", "complete_period_missing")
    if period.start >= period.end or period.sessions <= 0:
        raise EvidenceIssue("STOP", "invalid_period_bounds")
    reference = None
    for model in MODELS:
        book = ledgers[period.year, model]
        dates = sorted(day for day in book if period.start <= day <= period.end)
        if not dates or dates[0] != period.start or dates[-1] != period.end:
            raise EvidenceIssue("UNKNOWN", f"missing_boundary:{model}")
        if len(dates) < period.sessions + 1:
            raise EvidenceIssue("UNKNOWN", f"missing_daily_dates:{model}")
        if len(dates) > period.sessions + 1:
            raise EvidenceIssue("STOP", f"excess_daily_dates:{model}")
        if reference is not None and dates != reference:
            raise EvidenceIssue("UNKNOWN", f"nonaligned_daily_dates:{model}")
        reference = dates


def factor(balance, variant, location):
    nav = balance.nav
    if nav is None:
        raise EvidenceIssue("UNKNOWN", f"missing_nav:{location}")
    if nav <= 0:
        raise EvidenceIssue("STOP", f"nonpositive_nav:{location}")
    parts = balance.cash, balance.rights, balance.sales, balance.stock
    if None not in parts and sum(parts) != nav:
        raise EvidenceIssue("STOP", f"unreconciled_nav:{location}")
    amounts = tuple(getattr(balance, component) for component in OMISSIONS[variant])
    if None in amounts:
        raise EvidenceIssue("UNKNOWN", f"missing_omitted_component:{location}")
    if any(amount < 0 for amount in amounts):
        raise EvidenceIssue("STOP", f"negative_receivable:{location}")
    value = nav - sum(amounts)
    if value <= 0:
        raise EvidenceIssue("STOP", f"nonpositive_adjusted_nav:{location}")
    return value / nav


def direction(original, adjusted):
    if original == adjusted:
        return "SAME"
    return "UP" if adjusted > original else "DOWN"


def compare_period(period, x, y, variant, ledgers, issue=None):
    info = {
        "year": period.year, "i": period.i, "start": period.start, "end": period.end,
        "sessions": period.sessions, "pair": f"{x}-{y}", "variant": variant,
    }
    if issue is not None:
        return {**info, "status": issue.status, "reason": str(issue)}

    books = {model: ledgers[period.year, model] for model in (x, y)}
    try:
        by_model = {
            model: {
                edge: factor(book[day], variant, f"{period.year}/{model}/{day}")
                for edge, day in (("start", period.start), ("end", period.end))
            }
            for model, book in books.items()
        }
    except EvidenceIssue as exc:
        return {**info, "status": exc.status, "reason": str(exc)}

    left = by_model[y]["start"] / by_model[x]["start"]
    right = by_model[x]["end"] / by_model[y]["end"]
    bx, by = books[x], books[y]
    original = bx[period.end].nav * by[period.start].nav / (bx[period.start].nav * by[period.end].nav)
    ratio = original * left * right
    original_sign, adjusted_sign = sign_of(original), sign_of(ratio)
    sign_transition = direction(original_sign, adjusted_sign)
    return {
        **info, "status": "OK", "reason": None, "original_ratio": original, "ratio": ratio,
        "left_factor": left, "right_factor": right, "model_factors": by_model,
        "original_sign": original_sign, "sign": adjusted_sign,
        "reversal": original_sign * adjusted_sign < 0, "sign_transition": sign_transition,
        "hit_threshold": threshold_hit(ratio),
        "threshold_transition": direction(threshold_hit(original), threshold_hit(ratio)),
    }


def blocked_status(entries):
    if all(row["status"] == "OK" for row in entries):
        return "OK"
    return "STOP" if any(row["status"] == "STOP" for row in entries) else "UNKNOWN"


def summarize_group(entries):
    known = [row for row in entries if row["status"] == "OK"]
    status = blocked_status(entries)
    ratios = [row["ratio"] for row in known]
    result = {
        "status": status, "expected_intervals": len(entries), "known_intervals": len(known),
        "known_positive": sum(ratio > 1 for ratio in ratios), "known_zero": sum(ratio == 1 for ratio in ratios),
        "known_at_or_above_threshold": sum(row["hit_threshold"] for row in known),
        "strict_reversals": [key_label(row) for row in known if row["reversal"]],
        "to_zero": [key_label(row) for row in known if row["sign"] == 0 and row["original_sign"] != 0],
        "from_zero": [key_label(row) for row in known if row["original_sign"] == 0 and row["sign"] != 0],
        "threshold_up": [key_label(row) for row in known if row["threshold_transition"] == "UP"],
        "threshold_down": [key_label(row) for row in known if row["threshold_transition"] == "DOWN"],
        "left_correction_zero": sum(row["left_factor"] == 1 for row in known),
        "right_correction_zero": sum(row["right_factor"] == 1 for row in known),
        "total_correction_zero": sum(row["left_factor"] * row["right_factor"] == 1 for row in known),
        "mean_bp": None, "mean_sign": None, "mean_correction_bp": None, "mean_at_or_above_threshold": None,
        "product_ratio": None, "blocked": [key_label(row) for row in entries if row["status"] != "OK"],
    }
    if status == "OK":
        ratio = prod(ratios)
        correction = prod(row["left_factor"] * row["right_factor"] for row in known)
        result.update(
            mean_bp=fmt(log_bp(ratio, len(entries))), mean_sign=sign_of(ratio),
            mean_correction_bp=fmt(log_bp(correction, len(entries))),
            mean_at_or_above_threshold=threshold_hit(ratio, len(entries)),
            product_ratio=str(ratio),
        )
    return result


def key_label(row):
    return {field: row[field] for field in ("year", "i", "start", "end", "pair", "variant", "status", "reason")}


def cancellation(entries):
    if blocked_status(entries) != "OK":
        return {"status": blocked_status(entries), "mean_bp": None}
    if any(left["end"] != right["start"] for left, right in zip(entries, entries[1:])):
        return {"status": "STOP", "reason": "disconnected_intervals", "mean_bp": None}

    model_names = entries[0]["pair"].split("-")
    ends = {}
    for model in model_names:
        start = entries[0]["model_factors"][model]["start"]
        end = entries[-1]["model_factors"][model]["end"]
        ratio = end / start
        path_ratio = prod(
            row["model_factors"][model]["end"] / row["model_factors"][model]["start"] for row in entries
        )
        if path_ratio != ratio:
            raise ValueError(f"STOP internal endpoint cancellation differs: {entries[0]['year']}/{model}")
        ends[model] = {
            "first_factor": str(start), "last_factor": str(end), "factor_ratio": str(ratio),
            "whole_correction_bp": fmt(log_bp(ratio)),
        }
    x, y = model_names
    left, right = entries[0]["left_factor"], entries[-1]["right_factor"]
    correction = Fraction(ends[x]["factor_ratio"]) / Fraction(ends[y]["factor_ratio"])
    if correction != left * right or correction != prod(row["left_factor"] * row["right_factor"] for row in entries):
        raise ValueError("STOP pair endpoint cancellation differs")
    return {
        "status": "OK", "first": entries[0]["start"], "last": entries[-1]["end"],
        "interior_boundaries_cancelled": len(entries) - 1, "by_model": ends,
        "left_whole_bp": fmt(log_bp(left)), "right_whole_bp": fmt(log_bp(right)),
        "correction_factor": str(correction), "mean_bp": fmt(log_bp(correction, len(entries))),
    }


def summarize_year(entries):
    result = summarize_group(entries)
    result["cancellation"] = cancellation(entries)
    if result["status"] == "OK" and result["cancellation"]["status"] == "STOP":
        result.update(
            status="STOP", reason=result["cancellation"]["reason"], product_ratio=None, mean_bp=None, mean_sign=None,
            mean_correction_bp=None, mean_at_or_above_threshold=None,
        )
    return result


def summarize_starts(year_groups):
    status = blocked_status(year_groups)
    if status != "OK":
        return {"status": status, "reason": "incomplete_start_set", "mean_bp": None, "mean_sign": None, "mean_correction_bp": None}
    ratio = prod(Fraction(group["product_ratio"]) for group in year_groups)
    correction = prod(Fraction(group["cancellation"]["correction_factor"]) for group in year_groups)
    n = len(year_groups) * N_PERIODS
    return {
        "status": "OK", "start_weights": ["1/3"] * len(year_groups), "intervals": n,
        "mean_bp": fmt(log_bp(ratio, n)), "mean_sign": sign_of(ratio), "mean_correction_bp": fmt(log_bp(correction, n)),
        "mean_at_or_above_threshold": threshold_hit(ratio, n),
        **{field: sum(group[field] for group in year_groups) for field in (
            "known_positive", "known_zero", "known_at_or_above_threshold",
        )},
    }


def interaction(variants):
    rights, sales, both = (variants[key] for key in ("rights", "sales", "both"))
    left = both["left_factor"] / (rights["left_factor"] * sales["left_factor"])
    right = both["right_factor"] / (rights["right_factor"] * sales["right_factor"])
    by_model = {
        name: {
            edge: both["model_factors"][name][edge] / (
                rights["model_factors"][name][edge] * sales["model_factors"][name][edge]
            )
            for edge in ("start", "end")
        }
        for name in both["model_factors"]
    }
    x, y = both["pair"].split("-")
    if left != by_model[y]["start"] / by_model[x]["start"] or right != by_model[x]["end"] / by_model[y]["end"]:
        raise ValueError("STOP interaction signs disagree")
    return {
        "bp": fmt(log_bp(left * right)), "factor": str(left * right),
        "left_bp": fmt(log_bp(left)), "right_bp": fmt(log_bp(right)),
        "by_model": {model: {edge: str(value) for edge, value in ends.items()} for model, ends in by_model.items()},
    }


def interval_size(row):
    factor = row["left_factor"] * row["right_factor"]
    return max(factor, 1 / factor)


def describe(row):
    return {
        key: row.get(key) for key in (
            "year", "i", "start", "end", "sessions", "pair", "variant", "status", "reason",
            "sign", "original_sign", "sign_transition", "reversal", "hit_threshold", "threshold_transition",
        )
    } | ({
        "original_ratio": str(row["original_ratio"]), "adjusted_ratio": str(row["ratio"]),
        "d_original_bp": fmt(log_bp(row["original_ratio"])), "d_adjusted_bp": fmt(log_bp(row["ratio"])),
        "left_bp": fmt(log_bp(row["left_factor"])), "right_bp": fmt(log_bp(row["right_factor"])),
        "correction_bp": fmt(log_bp(row["left_factor"] * row["right_factor"])),
        "left_factor": str(row["left_factor"]), "right_factor": str(row["right_factor"]),
    } if row["status"] == "OK" else {})


def most_sensitive(entries):
    candidates = entries["both"]
    status = blocked_status(candidates)
    if status != "OK":
        return {"status": status, "reason": "joint_omission_incomplete"}
    top = max(candidates, key=interval_size)
    i = top["i"]
    at_i = {variant: rows[i - 1] for variant, rows in entries.items()}
    status = blocked_status(list(at_i.values()))
    if status != "OK":
        return {"status": status, "reason": "missing_relevant_variant", "interval": i, "start": top["start"], "end": top["end"]}
    product_separate = prod(at_i[variant][edge] for variant in ("rights", "sales") for edge in ("left_factor", "right_factor"))
    return {
        "status": "OK", "year": top["year"], "i": i, "start": top["start"], "end": top["end"],
        "tie_intervals": [row["i"] for row in candidates if interval_size(row) == interval_size(top)],
        "variants": {variant: describe(row) for variant, row in at_i.items()},
        "sum_of_separate_corrections_bp": fmt(log_bp(product_separate)),
        "interaction": interaction(at_i),
    }


def analyze(periods, ledgers):
    all_rows = []
    yearly = {}
    sensitive = []
    for year in YEARS:
        entries = {f"{x}-{y}": {variant: [] for variant in OMISSIONS} for x, y in PAIRS}
        for i in range(1, N_PERIODS + 1):
            period = periods.get((year, i), Period(year, i, None, None, None))
            try:
                require_window(period, ledgers)
            except EvidenceIssue as exc:
                issue = exc
            else:
                issue = None
            for x, y in PAIRS:
                for variant in OMISSIONS:
                    row = compare_period(period, x, y, variant, ledgers, issue)
                    entries[f"{x}-{y}"][variant].append(row)
                    all_rows.append(row)
        yearly[year] = {
            pair: {variant: summarize_year(rows) for variant, rows in variants.items()}
            for pair, variants in entries.items()
        }
        sensitive.append(most_sensitive(entries["B-M"]))
    pooled = {
        f"{x}-{y}": {
            variant: summarize_starts([yearly[year][f"{x}-{y}"][variant] for year in YEARS])
            for variant in OMISSIONS
        }
        for x, y in PAIRS
    }
    return {
        "scope": "THREE_SEPARATE_ARCHIVED_US_DEVELOPMENT_STARTS",
        "intervals_per_start": N_PERIODS, "complete_periods_total": len(periods), "commission_bp_archived": 3,
        "comparison_threshold": {"annual_factor": str(ANNUAL_FACTOR), "months": 12, "bp": fmt(log_bp(ANNUAL_FACTOR, 12))},
        "yearly": yearly, "equal_weight_starts": pooled, "most_sensitive_B-M": sensitive,
        "blocked_intervals": [key_label(row) for row in all_rows if row["status"] != "OK"],
        "actual_spendability": "UNKNOWN", "performance_at_10bp": "UNKNOWN",
    }, all_rows


def endpoint_rows(periods, ledgers):
    endpoints = sorted({
        (period.year, day) for period in periods.values() for day in (period.start, period.end) if day is not None
    })
    for year, day in endpoints:
        for model in MODELS:
            balance = ledgers[year, model].get(day, Balance(None, None, None, None, None))
            try:
                factor(balance, "original", f"{year}/{model}/{day}")
            except EvidenceIssue as exc:
                status, reason = exc.status, str(exc)
            else:
                status, reason = "OK", None
            yield {
                "year": year, "model": model, "date": day, "status": status, "reason": reason,
                "nav_usd": balance.nav, "rights_usd": balance.rights, "unsettled_sales_usd": balance.sales,
                "rights_share_bp": balance.rights * BP / balance.nav
                if status == "OK" and balance.rights is not None else None,
                "unsettled_sales_share_bp": balance.sales * BP / balance.nav
                if status == "OK" and balance.sales is not None else None,
            }


def md_number(value, digits=4):
    return "UNKNOWN" if value is None else format(Fraction(value), f".{digits}f").replace(".", ",")


def md_row(fields):
    return "| " + " | ".join(map(str, fields)) + " |"


def counts(group):
    number = group.get("known_at_or_above_threshold")
    if group["status"] != "OK":
        return group["status"]
    return f"{group['known_positive']}/{number}"


def numeric_witnesses(summary, rows):
    pairs = [row for row in rows if row["pair"] == "B-M" and row["variant"] == "rights" and row["status"] == "OK"]
    counts_changed = sum(row["left_factor"] * row["right_factor"] != 1 for row in pairs)
    if pairs:
        strongest = max(pairs, key=interval_size)
        change = describe(strongest)["correction_bp"]
        yield (
            f"Для B-M исключение только прав изменило численное значение {counts_changed} из {len(pairs)} "
            f"доступных периодов. Максимальная поправка {md_number(change)} б.п. приходится на "
            f"{strongest['start']} - {strongest['end']}"
        )
    for row in rows:
        if row["variant"] != "rights" or row["status"] != "OK":
            continue
        changes = ["меняет знак"] if row["reversal"] else []
        if row["threshold_transition"] == "UP":
            changes.append("достигает порога")
        if row["threshold_transition"] == "DOWN":
            changes.append("опускается ниже порога")
        if not changes:
            continue
        labeled = describe(row)
        yield (
            f"Для {row['pair']} интервал {row['start']} - {row['end']} {' и '.join(changes)} "
            f"при исключении прав, с {md_number(labeled['d_original_bp'])} до {md_number(labeled['d_adjusted_bp'])} б.п."
        )
    zero = next((
        row for row in rows if row["variant"] == "rights" and row["status"] == "OK" and row["left_factor"] * row["right_factor"] == 1
    ), None)
    if zero is not None:
        yield (
            f"Нулевая полная поправка при исключении прав наблюдается у {zero['pair']} на интервале "
            f"{zero['start']} - {zero['end']}. Оба вклада границ равны "
            f"{md_number(fmt(log_bp(zero['left_factor'])))} и {md_number(fmt(log_bp(zero['right_factor'])))} б.п."
        )
    pooled = summary["equal_weight_starts"]["B-M"]
    if all(pooled[key]["status"] == "OK" for key in ("original", "rights")):
        yield (
            f"При равном весе стартов исходное среднее B-M составляет {md_number(pooled['original']['mean_bp'])} б.п., "
            f"после исключения прав {md_number(pooled['rights']['mean_bp'])} б.п. "
            f"В обоих вариантах положительны {pooled['original']['known_positive']} из {pooled['original']['intervals']} интервалов. "
            f"Оба средних ниже порога {md_number(summary['comparison_threshold']['bp'], 6)} б.п."
        )


def section(summary, rows, ledgers):
    averages, shifts, proof, largest, shares = [], [], [], [], []
    for year in YEARS:
        variants = summary["yearly"][year]["B-M"]
        averages.append(md_row([
            year, *(md_number(variants[variant]["mean_bp"]) for variant in OMISSIONS),
            *(counts(variants[variant]) for variant in OMISSIONS),
        ]))
        for variant in ("rights", "sales", "both"):
            group = variants[variant]
            shifts.append(md_row([
                year, {"rights": "Права", "sales": "Выручка", "both": "Оба"}[variant], group["status"],
                len(group["strict_reversals"]), len(group["to_zero"]), len(group["threshold_up"]), len(group["threshold_down"]),
            ]))
        rights = variants["rights"]["cancellation"]
        proof.append(md_row([
            year, rights.get("first", ""), rights.get("last", ""),
            *(md_number(rights.get(field)) for field in ("left_whole_bp", "right_whole_bp", "mean_bp")),
        ]))
    pooled = summary["equal_weight_starts"]["B-M"]
    averages.append(md_row([
        "Равные веса", *(md_number(pooled[variant]["mean_bp"]) for variant in OMISSIONS),
        *(counts(pooled[variant]) for variant in OMISSIONS),
    ]))

    for case in summary["most_sensitive_B-M"]:
        if case["status"] != "OK":
            continue
        label = f"{case['start']} - {case['end']}"
        variants = case["variants"]
        largest.append(md_row([
            label, md_number(variants["original"]["d_original_bp"]),
            md_number(variants["both"]["d_adjusted_bp"]),
            md_number(variants["rights"]["correction_bp"]), md_number(variants["sales"]["correction_bp"]),
            md_number(case["sum_of_separate_corrections_bp"]), md_number(variants["both"]["correction_bp"]),
            md_number(case["interaction"]["bp"]),
        ]))
        for position, field in (("start", "left_bp"), ("end", "right_bp")):
            day = case[position]
            b, m = (ledgers[case["year"], model][day] for model in ("B", "M"))
            shares.append(md_row([
                label, day, *(md_number(value * 100, 4) for value in (b.rights / b.nav, b.sales / b.nav, m.rights / m.nav, m.sales / m.nav)),
                md_number(variants["both"][field]),
            ]))

    return "\n".join([
        "## Что меняется при исключении прав и выручки к расчету",
        "",
        "На трех отдельных американских стартах прежней программы берем по 11 интервалов между закрытиями с исполнениями "
        "в 2019, 2020 и 2021 годах. Оцениваем B-M, B-H и H-M на одинаковых датах, "
        "от первого закрытия с исполнениями до последнего внутри каждого старта. Крайние неполные интервалы исключены",
        "",
        "### Поправка к сравнению на двух границах",
        "",
        "Пусть $V_{m,t}$ - архивная стоимость книги $m$ на закрытии $t$, а $Z_{m,t}$ - открытые права, "
        "выручка к расчету либо их сумма. Доля исключаемой суммы равна $Z_{m,t}/V_{m,t}$, "
        "а сохраняемая доля $f_{m,t}=1-Z_{m,t}/V_{m,t}$. Сравнение определено при положительных $V$ и $V-Z$",
        "",
        r"$$d=10\,000\ln G,\quad G=\frac{V_{X,1}V_{Y,0}}{V_{X,0}V_{Y,1}},\quad"
        r" A_t=\frac{f_{X,t}}{f_{Y,t}},\quad G'=G\frac{A_1}{A_0},\quad"
        r" d'-d=-10\,000\ln A_0+10\,000\ln A_1.$$",
        "",
        "Левый вклад равен нулю при $A_0=1$, правый при $A_1=1$, а полная поправка при $A_0=A_1$. "
        "Строгий знак разности определяется сравнением $G'$ с единицей. "
        "Достижение порога S01 проверяется точно по $(G')^{12}\\ge201/200$, поэтому округление порога в б.п. не влияет на отбор",
        "",
        "Средние B-M в б.п. Числа через дробную черту означают количество строго положительных интервалов "
        "и отдельно количество интервалов, достигших порога. Обе величины считаются из 11 интервалов на старт "
        "и из 33 для равных весов",
        "",
        "| Старт | Архив | Без прав | Без выручки | Без обоих | Архив, числа | Без прав, числа | Без выручки, числа | Без обоих, числа |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        *averages,
        "",
        "| Старт | Исключено | Статус | Строгих смен знака | Переходов в ноль | Порог достигнут после исключения | Порог потерян после исключения |",
        "|---|---|---|---:|---:|---:|---:|",
        *shifts,
        "",
        *[line for paragraph in numeric_witnesses(summary, rows) for line in (paragraph, "")],
        "### Почему средняя поправка зависит от концов",
        "",
        "В каждой книге множитель поправки за интервал равен $f_{m,i}/f_{m,i-1}$. "
        "В произведении за 11 интервалов каждый из десяти внутренних множителей входит один раз в числитель и один раз в знаменатель. "
        "После сокращения на пару остаются только $-10\\,000\\ln A_{\\mathrm{first}}/11$ "
        "и $10\\,000\\ln A_{\\mathrm{last}}/11$. "
        "Локальные сдвиги могут быть велики и компенсироваться на соседних интервалах",
        "",
        "Для B-M при исключении только прав показаны вклад первой границы, вклад последней и их сумма, деленная на 11, в б.п.",
        "",
        "| Старт | Первое закрытие | Последнее закрытие | Левая граница | Правая граница | Поправка к среднему |",
        "|---|---|---|---:|---:|---:|",
        *proof,
        "",
        "### Наиболее чувствительные интервалы B-M",
        "",
        "Отбор ведется по модулю совместного сдвига, при равенстве берется более ранний интервал. Все изменения ниже в б.п.",
        "",
        "| Интервал | Исходное d | d без обоих | Поправка без прав | Поправка без выручки | Сумма раздельных | Совместная | Взаимодействие |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
        *largest,
        "",
        "Доли на каждой границе выражены в процентах исходного NAV этой книги. Последний столбец показывает "
        "знак и величину вклада границы в совместную поправку к B-M",
        "",
        "| Интервал | Закрытие | Права B, % | Выручка B, % | Права M, % | Выручка M, % | Вклад границы, б.п. |",
        "|---|---|---:|---:|---:|---:|---:|",
        *shares,
        "",
        "На этих интервалах основной сдвиг дает исключение выручки к расчету. "
        "Например, в 2020 году левая граница частично компенсирует падение на правой, "
        "где выручка занимает большую долю NAV B, чем NAV M",
        "",
        "Для долей прав $r$ и выручки $s$ взаимодействие на границе книги задается множителем "
        "$J=(1-r-s)/[(1-r)(1-s)]$. Если хотя бы одна доля нулевая, $J=1$. "
        "Остаток сверх суммы отдельных поправок равен правому вкладу $10\\,000\\ln(J_{X,1}/J_{Y,1})$ "
        "плюс левому $-10\\,000\\ln(J_{X,0}/J_{Y,0})$. "
        "Отрицательные остатки в таблице относятся к разности двух книг и двух границ",
        "",
        "Открытое право и выручка к расчету измерены как остатки на конкретном закрытии. "
        "По ним нельзя определить сумму начислений за интервал, дату фактического зачисления или возможность финансировать покупку. "
        "Исключение остатков меняет оценку при тех же сохраненных операциях. Расчет относится к разработке "
        "и архивной комиссии 3 б.п. с каждой стороны. Результат при 10 б.п. и фактическая расходуемость остаются UNKNOWN",
        "",
    ])


def write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    periods, ledgers, versions = load_inputs(args.root)
    summary, rows = analyze(periods, ledgers)
    args.output.mkdir(parents=True, exist_ok=False)
    write_json(args.output / "input_versions.json", versions)
    write_json(args.output / "summary.json", summary)
    write_csv(args.output / "intervals.csv", (describe(row) for row in rows), (
        "year", "i", "start", "end", "sessions", "pair", "variant", "status", "reason",
        "original_sign", "sign", "sign_transition", "reversal", "hit_threshold", "threshold_transition",
        "original_ratio", "adjusted_ratio", "d_original_bp", "d_adjusted_bp", "left_bp", "right_bp",
        "correction_bp", "left_factor", "right_factor",
    ))
    write_csv(args.output / "endpoints.csv", endpoint_rows(periods, ledgers), (
        "year", "model", "date", "status", "reason", "nav_usd", "rights_usd", "unsettled_sales_usd",
        "rights_share_bp", "unsettled_sales_share_bp",
    ))
    (args.output / "section.md").write_text(section(summary, rows, ledgers), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
