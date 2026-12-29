"""Сверка периодов и влияние покрытия на средние архивные разности"""

from collections import defaultdict
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
from math import prod
from pathlib import Path

from ledger import (
    KEY, MODELS, PAIRS, Balance, Book, Holding, Refusal, compare_pair, fraction, iso,
    movement, natural, need, project, reconcile,
)


SOURCE = "7a2a2e0c25919eb5c8f829b69de497cb01bde48e"
HQ = Path("research/hq_reviews")
R90 = HQ / "r90"
ARCHIVE = HQ / "r70/archive/daily.csv"
ACCOUNTS = R90 / "shared/accounts.csv"
POSITIONS = R90 / "shared/positions.csv"
OUTSIDE = R90 / "shared/outside.csv"
DATA = {path.as_posix() for path in (ARCHIVE, ACCOUNTS, POSITIONS, OUTSIDE)}
GRID = Path(__file__).with_name("period_grid.csv")
YEARS = ("2019", "2020", "2021")
ACCOUNT_FIELDS = (*KEY, "model", "change_usd", "observed_return", "fee_usd", "projected_usd", "residual_usd")
PAIR_FIELDS = (*KEY, "pair", "observed_diff", "fee_diff", "projected_diff", "residual")


def verify_inputs(root, prefix):
    hashes = {}
    manifest = root / R90 / "sol_2.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, file = line.split(maxsplit=1)
        path = root / file
        need(path.is_file(), file, "Закрепленная таблица отсутствует", "UNKNOWN")
        if not prefix or file not in DATA:
            need(sha256(path.read_bytes()).hexdigest() == expected,
                 file, "Таблица расходится с SHA-256 описи")
        hashes[file] = expected
    return hashes


def rows_for(path, limits, date_field):
    """Отобрать по известным годам и датам до интерпретации денежных полей"""
    with path.open(newline="", encoding="utf-8") as file:
        fields = next(csv.reader([file.readline()]))
        need(fields and len(set(fields)) == len(fields) and "year" in fields and date_field in fields,
             path.name, "Неверный заголовок")
        date_index = fields.index(date_field)
        need(fields[0] == "year", path.name, "Неверная позиция года")
        for line in file:
            prefix = line.split(",", date_index + 1)
            need(len(prefix) > date_index, path.name, "Строка без ключа даты")
            year, when = prefix[0], prefix[date_index].strip()
            need(year in YEARS, path.name, "Чужой год")
            iso(when, path.name)
            if year in limits and when > limits[year]:
                continue
            values = next(csv.reader([line]))
            need(len(values) == len(fields), path.name, "Структура CSV нарушена")
            yield dict(zip(fields, values, strict=True))


def period_key(row):
    return tuple(row[name] for name in KEY)


def public_key(key):
    return dict(zip(KEY, (key[0], int(key[1]), *key[2:]), strict=True))


def load_grid(limits):
    planned = {}
    last = {}
    for row in rows_for(GRID, limits, "end"):
        year, period, signal, start, end = key = period_key(row)
        before = last.get(year)
        need(signal < start < end and start[:4] == end[:4] == year and
             int(period) == (int(before[1]) + 1 if before else 1) and
             (before is None or before[-1] == start),
             "/".join(key), "Окна не образуют непрерывный префикс годовой сетки")
        planned[key] = natural(row["transitions"], "/".join(key))
        last[year] = key
    return planned


def groups(rows, grid, scope):
    selected = defaultdict(list)
    for row in rows:
        key = period_key(row)
        need(key in grid, "/".join(key), f"Чужой период в {scope}")
        selected[key].append(row)
    return selected


def make_books(rows, key, transitions):
    label = "/".join(key)
    need(len(rows) == 3 and {row["model"] for row in rows} == set(MODELS),
         label, "Отсутствует книга или повторен ее ключ")
    books = {}
    for row in rows:
        model = row["model"]
        subkey = f"{label}/{model}"
        need(natural(row["transitions"], subkey) == transitions, subkey, "Неверное число переходов")
        books[model] = Book(fraction(row["nav_start_usd"], subkey, positive=True),
                            fraction(row["nav_end_usd"], subkey, positive=True),
                            fraction(row["exit_fee_usd"], subkey, nonnegative=True),
                            natural(row["positions"], subkey), transitions)
    return books


def make_holdings(rows, key):
    label = "/".join(key)
    need(len(rows) == 16 and {row["ordinal"] for row in rows} == {str(i) for i in range(1, 17)}
         and len({row["security_id"] for row in rows}) == 16,
         label, "Пропуск, повтор или конфликт ключа одного из 16 выпусков")
    holdings = []
    for row in sorted(rows, key=lambda value: int(value["ordinal"])):
        code = row["security_id"]
        subkey = f"{label}/{code}"
        need(code and code == code.strip() and row["replaced"] in ("0", "1"), subkey, "Неверный код или признак состава")
        quantities = {model: natural(row[f"q_{model}"], subkey) for model in MODELS}
        rate = fraction(row["outcome"], subkey, optional=True)
        status = row["status"]
        if status == "CONDITIONAL":
            e = fraction(row["entry_cents"], subkey, positive=True)
            x = fraction(row["exit_cents"], subkey, positive=True)
            cash = fraction(row["accrued_usd"], subkey, nonnegative=True)
            usd_per_share = (x - e) / 100 + cash
            need(usd_per_share / (e / 100) == rate, subkey, "Доходность выпуска расходится с концами и начислением")
        else:
            need(status == "UNKNOWN" and rate is None, subkey, "Неверный статус условной доходности")
            usd_per_share = None
        holdings.append(Holding(code, quantities, usd_per_share, status, row["first_problem"]))
    return holdings


def outside_counts(rows, holdings, key):
    label = "/".join(key)
    seen = {holding.security for holding in holdings}
    counts = dict.fromkeys(MODELS, 0)
    for row in rows:
        code = row["security_id"]
        need(code and code not in seen, label, "Внесоставной выпуск повторен в описи")
        seen.add(code)
        for model in MODELS:
            counts[model] += int(natural(row[f"q_{model}"], f"{label}/{code}/{model}") > 0)
    return counts


def archive_balances(root, limits):
    history = defaultdict(dict)
    for row in rows_for(root / ARCHIVE, limits, "date"):
        year, model, when = row["year"], row["model"], row["date"]
        label = f"{year}/{model}/{when}"
        need(model in MODELS and (when[:4] == year or when == f"{int(year)-1}-12-31"),
             label, "Закрытие чужого старта")
        book = history[year, model]
        need(not book or next(reversed(book)) < when, label, "Повтор или перестановка даты")
        book[when] = Balance.from_row(row)
    audited = 0
    for year in YEARS:
        dates = [tuple(history[year, model]) for model in MODELS]
        need(dates[0] == dates[1] == dates[2], year, "Дневные сетки трех книг расходятся")
        for model in MODELS:
            daily = list(history[year, model].values())
            for before, after in zip(daily, daily[1:]):
                movement(before, after, f"{year}/{model}/{after.date}")
                audited += 1
    return history, dict(rows=sum(len(rows) for rows in history.values()), transitions=audited)


def log_bp(ratio):
    with localcontext() as context:
        context.prec = 78
        return 10_000 * (Decimal(ratio.numerator) / Decimal(ratio.denominator)).ln()


def log_mean(ratios):
    if not ratios:
        return None
    with localcontext() as context:
        context.prec = 75
        return log_bp(prod(ratios, start=Fraction(1))) / len(ratios)


def subtract(left, right):
    return left - right if left is not None and right is not None else None


def direction(value):
    return "UNKNOWN" if value is None else "POSITIVE" if value > 0 else "NEGATIVE" if value < 0 else "ZERO"


def subsets(pair_rows, ratios):
    """Вклад исключенных дат при равных весах полных интервалов"""
    stats, details = [], []
    with localcontext() as context:
        context.prec = 75
        for scope in (*YEARS, "ALL"):
            for left, right in PAIRS:
                pair = f"{left}-{right}"
                full = [row for row in pair_rows if row["pair"] == pair and (scope == "ALL" or scope == row["year"])]
                full_mean = log_mean([ratios[row["year"], row["period"], pair] for row in full])
                pair_n = sum(row["projection_status"] == "OK" for row in full)
                common_n = sum(row["common_usable"] for row in full)
                for sample in ("ALL", "PAIR", "COMMON"):
                    keep = [row for row in full if sample == "ALL" or
                            (row["projection_status"] == "OK" if sample == "PAIR" else row["common_usable"])]
                    kept_keys = {(r["year"], r["period"]) for r in keep}
                    omitted = [r for r in full if (r["year"], r["period"]) not in kept_keys]
                    group = log_mean([ratios[r["year"], r["period"], pair] for r in keep])
                    out = log_mean([ratios[r["year"], r["period"], pair] for r in omitted])
                    shift = subtract(full_mean, group)
                    stats.append(dict(scope=scope, pair=pair, sample=sample, periods=len(full), selected=len(keep),
                                      omitted=len(omitted), pair_resolved=pair_n, common_resolved=common_n,
                                      mean_log_bp=group, omitted_mean_log_bp=out, all_mean_log_bp=full_mean,
                                      all_minus_selected_bp=shift,
                                      omitted_share=Fraction(len(omitted), len(full)) if full else None,
                                      sign=direction(group), status="OK" if group is not None else "UNKNOWN"))
                    if not omitted:
                        continue
                    contributions = []
                    for row in omitted:
                        contribution = (row["observed_log_bp"] - group) / len(full) if group is not None else None
                        contributions.append(contribution)
                        details.append({key: row[key] for key in (*KEY, "pair")} | dict(
                            scope=scope, sample=sample, observed_log_bp=row["observed_log_bp"],
                            selected_mean_log_bp=group, contribution_to_all_minus_selected_bp=contribution,
                            reason="PAIR_UNKNOWN" if row["projection_status"] != "OK" else "OTHER_PAIR_UNKNOWN",
                        ))
                    if shift is not None:
                        need(abs(sum(contributions) - shift) < Decimal("1e-68"), f"{scope}/{pair}/{sample}",
                             "Вклад исключенных периодов не сходится")
    pair_order = {f"{left}-{right}": index for index, (left, right) in enumerate(PAIRS)}
    details.sort(key=lambda row: (row["year"], row["period"], pair_order[row["pair"]], row["scope"], row["sample"]))
    return stats, details


def study(root, limits=None):
    limits = limits or {}
    hashes = verify_inputs(root, bool(limits))
    grid = load_grid(limits)
    account_groups = groups(rows_for(root / ACCOUNTS, limits, "end"), grid, "accounts")
    position_groups = groups(rows_for(root / POSITIONS, limits, "end"), grid, "positions")
    out_groups = groups(rows_for(root / OUTSIDE, limits, "end"), grid, "outside")
    history, audit = archive_balances(root, limits)
    accounts, pairs, changes, unknowns = [], [], [], []
    ratios = {}
    for key, transitions in grid.items():
        year, period, _, start, end = key
        label = "/".join(key)
        common = public_key(key)
        books = make_books(account_groups[key], key, transitions)
        holdings = make_holdings(position_groups[key], key)
        extras = outside_counts(out_groups[key], holdings, key)
        projections, residuals = {}, {}
        roster = sum(row.status == "CONDITIONAL" for row in holdings)
        unknowns.extend(dict(common, security_id=row.security, status=row.status, first_problem=row.first_problem,
                             **{f"q_{model}": row.quantities[model] for model in MODELS})
                        for row in holdings if row.status == "UNKNOWN")
        for model in MODELS:
            book = books[model]
            need(sum(row.quantities[model] > 0 for row in holdings) + extras[model] == book.positions,
                 f"{label}/{model}", "Неполный перечень входящих позиций")
            series = [row for when, row in history[year, model].items() if start <= when <= end]
            balance, steps = reconcile(book, series, start, end, f"{label}/{model}")
            changes.extend(dict(common, model=model, **row) for row in steps)
            result = project(holdings, {model: 1})
            value = result["value"]
            residual = book.change + book.fee - value if value is not None else None
            projections[model], residuals[model] = value, residual
            accounts.append(dict(
                common, model=model, change_usd=book.change, observed_return=book.performance,
                fee_usd=book.fee, projected_usd=value, residual_usd=residual,
                **balance, fee_contribution_usd=-book.fee, nav_start_usd=book.nav_start,
                nav_end_usd=book.nav_end, known_projected_usd=result["known_part"],
                projected_status="OK" if value is not None else "UNKNOWN",
                unknown_security_ids="|".join(result["missing"]), canceled_security_ids="|".join(result["canceled"]),
                positions=book.positions, outside_positions=extras[model], available_outcomes=roster,
                transitions=book.transitions, nav_status="OK",
            ))
        current_pairs = []
        all_accounts_known = all(value is not None for value in projections.values())
        for left, right in PAIRS:
            a, b = books[left], books[right]
            values = compare_pair(left, right, a, b, holdings)
            pair = f"{left}-{right}"
            ratio = a.growth / b.growth
            ratios[(year, int(period), pair)] = ratio
            if residuals[left] is not None and residuals[right] is not None:
                need(values["residual"] == residuals[left] / a.nav_start - residuals[right] / b.nav_start,
                     f"{label}/{pair}", "Парный остаток расходится с денежными остатками книг")
            current_pairs.append(dict(
                common, pair=pair, **{name: values[name] for name in
                                     ("observed_diff", "fee_diff", "projected_diff", "residual")},
                known_projected_diff=values["known_projected_diff"], observed_log_bp=log_bp(ratio),
                projection_status="OK" if values["projected_diff"] is not None else "UNKNOWN",
                unknown_security_ids="|".join(values["unknown"]), canceled_security_ids="|".join(values["canceled"]),
                all_accounts_known=int(all_accounts_known), observed_status="OK",
            ))
        joint = int(all(row["projection_status"] == "OK" for row in current_pairs))
        pairs.extend(dict(row, common_usable=joint) for row in current_pairs)
    coverage, omitted = subsets(pairs, ratios)
    return dict(accounts=accounts, pairs=pairs, daily_movements=changes, selection=coverage,
                omitted=omitted, unknowns=unknowns, input_hashes=hashes, audit=audit)
