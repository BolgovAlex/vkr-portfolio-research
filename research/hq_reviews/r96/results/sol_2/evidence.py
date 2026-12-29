"""Два сравнения 2020 года и принятые ряды для демонстрации"""

import csv
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from hashlib import sha256
from math import prod
from pathlib import Path
import re


BASE = "7e69b4bca9210f83af78c988bae65ef8da7e8334"
HQ = "research/hq_reviews"
R96 = f"{HQ}/r96"
ROLE = f"{R96}/results/sol_2"
ANNUAL = f"{HQ}/r91/acceptance/output/annual.csv"
BOOKS = f"{HQ}/r94/acceptance/output/annual.csv"
BRIDGE = f"{HQ}/r71/inputs/bridge.csv"
COMMON = f"{HQ}/r67/year3/ANNUAL_RESULT.md"
ACCEPTANCE = f"{HQ}/r95/acceptance"
COMPARISON = f"{ACCEPTANCE}/output/comparison.csv"
ARCHIVE_TEXT = f"{ACCEPTANCE}/CHAPTER.md"
MONTHS = f"{HQ}/r95/results/sol_2/output/months.csv"
DRAWDOWNS = f"{HQ}/r95/results/sol_2/output/drawdowns.csv"
PANEL = f"{HQ}/r95/results/sol_2/output/panel.csv"
MODELS = ("B", "H", "M")
YEARS = ("2019", "2020", "2021")
PAIRS = ("B-M", "B-H", "H-M")
DEC30 = "2020-12-30"
DEC31 = "2020-12-31"
MONEY_TOL = Decimal("0.01")
BP_TOL = Decimal("0.000000001")


class Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Issue(status, key, reason)


class Sources:
    def __init__(self, root):
        self.root = root
        self.hashes = {}
        self.errors = {}
        self.manifest_error = None
        manifest = root / R96 / "sol_2.sha256"
        if not manifest.is_file():
            self.manifest_error = Issue("UNKNOWN", f"{R96}/sol_2.sha256", "Не найдена опись")
            return
        for line in manifest.read_text(encoding="utf-8").splitlines():
            checksum, name = line.split(maxsplit=1)
            path = root / name
            if not path.is_file():
                self.errors[name] = Issue("UNKNOWN", name, "Нет закрепленного входа")
            elif sha256(path.read_bytes()).hexdigest() != checksum:
                self.errors[name] = Issue("STOP", name, "Хеш входа расходится")
            else:
                self.hashes[name] = checksum

    def path(self, name):
        if self.manifest_error is not None:
            raise self.manifest_error
        if name in self.errors:
            raise self.errors[name]
        need(name in self.hashes, name, "Источник отсутствует в проверенной описи", "UNKNOWN")
        return self.root / name

    def table(self, name, fields):
        index = {}
        with self.path(name).open(newline="", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            need(reader.fieldnames is not None and set(fields) <= set(reader.fieldnames),
                 name, "Отсутствуют ключевые колонки", "UNKNOWN")
            for row in reader:
                key = tuple(row[field] for field in fields)
                need(key not in index, f"{name}/{key}", "Дублируется ключ")
                index[key] = row
        return index

    def prose(self, name):
        return self.path(name).read_text(encoding="utf-8")


def entry(index, key, location):
    need(key in index, f"{location}/{key}", "Нет обязательной строки", "UNKNOWN")
    return index[key]


def decimal(value, key):
    need(value not in (None, "", "UNKNOWN"), key, "Нет обязательного числа", "UNKNOWN")
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise Issue("STOP", key, "Неверная запись числа") from error
    need(result.is_finite(), key, "Неконечное число")
    return result


def num(row, name, key):
    return decimal(row.get(name), f"{key}/{name}")


def ratio(text, key):
    need(text not in (None, "", "UNKNOWN"), key, "Нет точного отношения", "UNKNOWN")
    try:
        return Fraction(text)
    except (ValueError, ZeroDivisionError) as error:
        raise Issue("STOP", key, "Некорректная дробь") from error


def log_bp(first, second):
    with localcontext(prec=75):
        return Decimal(10_000) * (first / second).ln()


def sum_precision(values):
    with localcontext(prec=75):
        return sum(values)


def archive_annual(sources):
    pairs = sources.table(ANNUAL, ("year", "pair"))
    books = sources.table(BOOKS, ("year", "model"))
    result = {}
    for year in YEARS:
        for pair in PAIRS:
            key = year, pair
            row = entry(pairs, key, ANNUAL)
            a, b = pair.split("-")
            nav_left, nav_right = (num(entry(books, (year, model), BOOKS), "last_usd", BOOKS) for model in (a, b))
            annual_usd, annual_bp = (num(row, field, ANNUAL) for field in ("annual_gap_usd", "annual_bp"))
            need(nav_left > 0 and nav_right > 0, f"{year}/{pair}", "Конечный NAV должен быть положительным")
            need(nav_left - nav_right == annual_usd and abs(log_bp(nav_left, nav_right) - annual_bp) < BP_TOL,
                 f"{year}/{pair}", "Денежный или логарифмический разрыв расходится с конечными NAV")
            result[key] = dict(year=year, pair=pair, start=f"{int(year)-1}-12-31", end=f"{year}-12-31",
                               left_model=a, right_model=b, left_nav_usd=nav_left, right_nav_usd=nav_right,
                               annual_usd=annual_usd, annual_bp=annual_bp)
    return result


def matched(source, pattern, key):
    result = re.search(pattern, source, re.MULTILINE)
    need(result is not None, key, "Нет опубликованной строки", "UNKNOWN")
    return result.groups()


def common_reference(sources):
    text = sources.prose(COMMON)
    matched(text, r"С 31 декабря 2019 года по 30 декабря 2020 года", COMMON)
    nav = matched(text, r"^\| Конечная стоимость, USD \| ([\d ,]+) \| ([\d ,]+) \| ([\d ,]+) \|", COMMON)
    logs = matched(text, r"^\| Логарифмический рост, б\.п\. \| ([\d ,]+) \| ([\d ,]+) \| ([\d ,]+) \|", COMMON)
    (rate,) = matched(text, r"Комиссия составляет (\d+) базисных пункта", COMMON)
    (exact,) = matched(text, r"Сумма до округления равна \*\*\+([\d ,]+) USD\*\*", COMMON)
    (transitions,) = matched(text, r"(\d+) переходами между оценками", COMMON)
    (start_usd,) = matched(text, r"На одинаковые начальные ([\d ]+) USD", COMMON)

    def cleaned(token):
        return decimal(token.replace(" ", "").replace(",", "."), COMMON)

    return dict(date=DEC30, fee_bp=int(rate), transitions=int(transitions), start_usd=cleaned(start_usd),
                nav=dict(zip(("H", "B", "M"), map(cleaned, nav), strict=True)),
                log=dict(zip(("H", "B", "M"), map(cleaned, logs), strict=True)),
                exact_bm_usd=cleaned(exact))


def archive_fee(sources):
    (rate,) = matched(sources.prose(ARCHIVE_TEXT), r"комиссией (\d+) б\.п\. на сторону", ARCHIVE_TEXT)
    return int(rate)


def decompose(row, anchor):
    pair = row["pair"]
    key = f"{pair}/{DEC30}"
    need(pair in PAIRS and row["date"] == DEC30, key, "Сопоставление на чужой дате")
    need(anchor["end"] == DEC31 and anchor["pair"] == pair, key, "Неверная граница архивного года")
    arc30, new30, reported_usd = (num(row, name, key) for name in ("archive_usd", "current_usd", "version_change_usd"))
    arc30_bp, new30_bp, reported_bp, published_day_bp = (
        num(row, name, key) for name in ("archive_bp", "current_bp", "version_change_bp", "archive_extra_day_bp")
    )
    arc31, arc31_bp = anchor["annual_usd"], anchor["annual_bp"]
    version_usd, version_bp = new30 - arc30, new30_bp - arc30_bp
    day_usd, day_bp = arc31 - arc30, arc31_bp - arc30_bp
    need(version_usd == reported_usd and abs(version_bp - reported_bp) <= BP_TOL,
         key, "Мост версий расходится с опубликованной разностью")
    need(abs(day_bp - published_day_bp) <= BP_TOL, key, "Вклад последнего дня расходится с публикацией")
    return dict(pair=pair, common_date=DEC30, archive_final_date=DEC31,
                archive_30_usd=arc30, common_30_usd=new30, archive_31_usd=arc31,
                archive_30_bp=arc30_bp, common_30_bp=new30_bp, archive_31_bp=arc31_bp,
                version_change_usd=version_usd, version_change_bp=version_bp,
                last_day_usd=day_usd, last_day_bp=day_bp,
                published_last_day_bp=published_day_bp,
                common30_minus_archive31_usd=new30-arc31,
                common30_minus_archive31_bp=new30_bp-arc31_bp,
                status="OK", reason="")


def check_common(common, bridge_rows):
    indexed = {row["pair"]: row for row in bridge_rows}
    for pair, row in indexed.items():
        a, b = pair.split("-")
        need(abs(common["nav"][a] - common["nav"][b] - row["common_30_usd"]) <= MONEY_TOL,
             f"{COMMON}/{pair}", "Разрыв общей программы расходится с капиталом на 30.12")
        need(abs(common["log"][a] - common["log"][b] - row["common_30_bp"]) <= MONEY_TOL,
             f"{COMMON}/{pair}", "Логарифмический разрыв расходится с округленной таблицей")
    if "B-M" in indexed:
        need(common["exact_bm_usd"] == indexed["B-M"]["common_30_usd"],
             COMMON, "Точный разрыв B-M в отчете общей программы расходится")
    return True


def joint_additivity(bridge_rows):
    indexed = {r["pair"]: r for r in bridge_rows}
    if set(indexed) != set(PAIRS):
        return
    for field in ("archive_30", "archive_31", "common_30", "version_change", "last_day"):
        for unit, bound in (("usd", Decimal(0)), ("bp", 3*BP_TOL)):
            a, b, all_pair = (indexed[pair][f"{field}_{unit}"] for pair in ("B-H", "H-M", "B-M"))
            need(abs(a + b - all_pair) <= bound, f"{BRIDGE}/{field}_{unit}", "Парные разности не складываются")


def monthly_day(row, key):
    when = row.get(key)
    try:
        parsed = date.fromisoformat(when)
    except (ValueError, TypeError) as error:
        raise Issue("STOP", MONTHS, "Дата месяца вне ISO") from error
    need(parsed.isoformat() == when, MONTHS, "Дата месяца вне ISO")
    return when


def month_rows(sources):
    return sources.table(MONTHS, ("year", "pair", "month"))


def month_view(year, pair, table, panela, comparisons, anchor):
    key = year, pair
    panel = entry(panela, key, PANEL)
    compare = entry(comparisons, key, COMPARISON)
    need(panel["status"] == "OK" and panel["telescope_status"] == "OK",
         f"{PANEL}/{key}", "Месячный ряд не подтвержден", "UNKNOWN" if panel["status"] != "STOP" else "STOP")
    rows = []
    end = f"{int(year)-1}-12-31"
    for m in range(1,13):
        row = entry(table, (year, pair, str(m)), MONTHS)
        need(row["status"] == "OK", f"{MONTHS}/{key}/{m}", "Месячный вклад отсутствует", "UNKNOWN")
        start, tail = monthly_day(row, "start"), monthly_day(row, "end")
        need(start == end and tail.startswith(f"{year}-{m:02d}-") and start < tail,
             f"{MONTHS}/{key}/{m}", "Нарушена календарная стыковка")
        end = tail
        q = ratio(row["ratio_q"], f"{MONTHS}/{key}/{m}")
        need(q > 0, MONTHS, "Месячное отношение не положительно")
        rows.append(dict(month=m, start=start, end=tail, ratio_q=q, diff_bp=num(row, "diff_bp", MONTHS),
                         leave_out_mean_bp=num(row, "retained_mean_bp", MONTHS)))
    need(end == f"{year}-12-31", f"{MONTHS}/{key}", "Отсутствует годовое закрытие")
    need(prod(r["ratio_q"] for r in rows) == ratio(panel["annual_ratio_q"], PANEL),
         f"{MONTHS}/{key}", "Месячные отношения не дают годовой множитель")
    annual_bp = num(panel, "annual_log_diff_bp", PANEL)
    mean_bp = num(panel, "mean_bp", PANEL)
    need(abs(sum_precision(r["diff_bp"] for r in rows) - annual_bp) < Decimal("1e-10")
         and abs(mean_bp * 12 - annual_bp) < Decimal("1e-10")
         and mean_bp == num(compare, "mean_bp", COMPARISON),
         f"{MONTHS}/{key}", "Месячные и годовые вклады расходятся")
    if anchor is not None:
        need(abs(annual_bp - anchor["annual_bp"]) < Decimal("1e-10"),
             f"{MONTHS}/{key}", "Годовой логарифм расходится с отдельным архивным итогом")
    return dict(year=year, pair=pair, status="OK", reason="", months=rows, mean_bp=mean_bp,
                threshold_bp=num(compare, "threshold_bp", COMPARISON),
                static_10bp_mean=num(compare, "charge_10_bp", COMPARISON), s01=compare["s01"])


def drawdowns(sources):
    rows = sources.table(DRAWDOWNS, ("year", "model"))
    books = sources.table(BOOKS, ("year", "model"))
    result = {}
    for year in YEARS:
        for model in MODELS:
            row = entry(rows, (year, model), DRAWDOWNS)
            need(row["status"] == "OK", f"{DRAWDOWNS}/{year}/{model}", "Просадка не подтверждена", "UNKNOWN")
            daily, monthly = (ratio(row[field], DRAWDOWNS) for field in ("daily_dd_q", "monthly_dd_q"))
            underestimate = ratio(row["underestimate_q"], DRAWDOWNS)
            need(0 <= monthly <= daily < 1 and daily-monthly == underestimate,
                 f"{DRAWDOWNS}/{year}/{model}", "Нарушено равенство разности просадок")
            previous = num(entry(books, (year, model), BOOKS), "dd_pct", BOOKS)
            need(abs(Fraction(previous) - 100*daily) < Fraction(BP_TOL),
                 f"{DRAWDOWNS}/{year}/{model}", "Просадка расходится с принятой годовой таблицей")
            result[year, model] = dict(year=year, model=model, daily_pct=100*daily, monthly_pct=100*monthly,
                                      understatement_pp=100*underestimate, daily_trough=row["daily_trough"],
                                      monthly_trough=row["monthly_trough"], daily_trough_sampled=row["daily_trough_sampled"])
    return result


def calculate(root):
    sources = Sources(root)
    issues = [error for error in sources.errors.values()]
    if sources.manifest_error is not None:
        issues.append(sources.manifest_error)

    def attempt(action, fallback):
        try:
            return action()
        except Issue as error:
            if error not in issues:
                issues.append(error)
            return fallback

    annual = attempt(lambda: archive_annual(sources), {})
    common = attempt(lambda: common_reference(sources), None)
    old_fee = attempt(lambda: archive_fee(sources), None)
    bridge_source = attempt(lambda: sources.table(BRIDGE, ("pair",)), {})
    bridge_rows = []
    if bridge_source and annual:
        for pair in PAIRS:
            failure = dict(pair=pair, status="UNKNOWN", reason="Сопоставление не подтверждено")
            try:
                bridge_rows.append(decompose(entry(bridge_source, (pair,), BRIDGE), annual["2020", pair]))
            except Issue as error:
                issues.append(error)
                bridge_rows.append(dict(failure, status=error.status, reason=str(error)))
    clean_bridge = [row for row in bridge_rows if row["status"] == "OK"]
    try:
        if common is not None and clean_bridge:
            check_common(common, clean_bridge)
        joint_additivity(clean_bridge)
    except Issue as error:
        issues.append(error)
        for row in clean_bridge:
            row.update(status=error.status, reason=str(error))
    if common is not None and old_fee is not None:
        attempt(lambda: need(common["fee_bp"] == old_fee, "fee", "Ставки опубликованных сравнений расходятся"), None)

    monthly = attempt(lambda: month_rows(sources), {})
    panel = attempt(lambda: sources.table(PANEL, ("year","pair")), {})
    comparison = attempt(lambda: sources.table(COMPARISON, ("year","pair")), {})
    views = {}
    if monthly and panel and comparison:
        for year in YEARS:
            for pair in PAIRS:
                fallback = dict(year=year, pair=pair, status="UNKNOWN", reason="Месячный ряд не подтвержден", months=[])
                try:
                    views[year,pair] = month_view(year, pair, monthly, panel, comparison, annual.get((year,pair)))
                except Issue as error:
                    issues.append(error)
                    views[year,pair] = dict(fallback, status=error.status, reason=str(error))
    depths = attempt(lambda: drawdowns(sources), {})
    status = "STOP" if any(e.status == "STOP" for e in issues) else "PARTIAL" if issues else "OK"
    return dict(annual=annual, common=common, archive_fee_bp=old_fee, bridge=bridge_rows,
                views=views, drawdowns=depths, hashes=sources.hashes, status=status,
                issues=[dict(status=e.status, key=e.key, reason=str(e)) for e in issues])
