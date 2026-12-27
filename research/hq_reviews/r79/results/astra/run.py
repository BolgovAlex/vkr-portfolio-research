"""R79 Astra. Два прогноза при неизменных долях корзины, до решений и сделок"""

from collections import Counter
import csv
from datetime import date
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as Q
import hashlib
from itertools import product
import json
from math import isfinite, prod
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
BASE = "667befc6b4d16ecb31bdf8b2c286aa98ed4b2824"
INVENTORY = "e1ac057d93112ce9ae8f288187213361e18795deba15dda90244031452a802c6"
YEARS = ("2019", "2020", "2021")
MODES = ("once", "separate")
METHODS = ("history", "boosted_market")
FIELDS = tuple(f"r{i:02}" for i in range(1, 17))
SPECIAL = ("2021", "2021-08-31")
PRECISION = 90


def require(test, detail, status="STOP"):
    if not test:
        raise ValueError(f"{status} {detail}")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path, fields):
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.reader(file)
        require(tuple(next(reader)) == fields, f"порядок столбцов {path.name}")
        return list(reader)


def manifest(root):
    folder = root/"research/hq_reviews/r79"
    inventory = HERE/"inputs.sha256"
    require(digest(inventory) == INVENTORY, "опись входов роли")
    for path in (inventory, folder/"forecast.sha256"):
        for line in path.read_text(encoding="utf-8").splitlines():
            sha, name = line.split("  ", 1)
            require(digest(root/name) == sha, name)
    return folder


def matrix(rows, signal, method, mode, checksum):
    key = f"{signal}/{method}/{mode}"
    require(len(rows) == 60, key+" число сценариев", "UNKNOWN")
    result, binary = [], hashlib.sha256()
    for k, row in enumerate(rows, 1):
        require(row[:4] == [signal, method, mode, str(k)] and len(row) == 20,
                f"{key}/{k} порядок или размер")
        try:
            values = tuple(map(float, row[4:]))
        except ValueError as exc:
            raise ValueError(f"STOP {key}/{k} нечисло") from exc
        for field, v in zip(FIELDS, values):
            require(isfinite(v) and v >= -1, f"{key}/{k}/{field} доходность")
        binary.update(struct.pack("<16d", *values))
        result.append(tuple(map(Q.from_float, values)))
    require(binary.hexdigest() == checksum, key+" binary64")
    return tuple(result)


def partition(root):
    folder = manifest(root)
    shared = folder/"shared"
    keys = [tuple(r) for r in read(folder/"decision_dates.csv", ("year", "signal"))]
    require(len(keys) == 36 and len(set(keys)) == 36 and keys == sorted(keys), "сетка дат")
    require(Counter(y for y, _ in keys) == {y: 12 for y in YEARS}, "сетка стартов")
    require(SPECIAL in keys, "нет даты проверки", "UNKNOWN")
    assets = read(shared/"active.csv", ("year", "signal", "ordinal", "security_id", "replaced"))
    checks = read(shared/"matrices.csv", ("year", "signal", "method", "mode", "sha256"))
    require(len(assets) == 36*16 and len(checks) == 36*4, "число столбцов или матриц")
    result = {}
    for year in YEARS:
        raw = read(shared/f"returns_{year}.csv", ("signal", "method", "mode", "scenario", *FIELDS))
        require(len(raw) == 12*240, f"{year} число строк")
        for t, key in enumerate(k for k in keys if k[0] == year):
            _, signal = key
            require(date.fromisoformat(signal).isoformat() == signal, signal)
            offset = len(result)
            names = []
            for j, row in enumerate(assets[16*offset:16*(offset+1)], 1):
                require(len(row) == 5 and row[:3] == [year, signal, str(j)] and
                        row[3] and row[3] not in names and row[4] == str(int(key == SPECIAL)),
                        f"{year}/{signal}/{j} состав или порядок")
                names.append(row[3])
            matrices = {}
            for pos, (method, mode) in enumerate(product(METHODS, MODES)):
                ident = checks[4*offset+pos]
                require(len(ident) == 5 and ident[:4] == [year, signal, method, mode],
                        f"{year}/{signal}/{method}/{mode} опись")
                start = t*240+pos*60
                matrices[method, mode] = matrix(raw[start:start+60], signal, method, mode, ident[4])
            result[key] = (tuple(names), matrices)
    return result


def decimal(value):
    return Decimal(value.numerator)/value.denominator


def ln(ratio):
    if ratio == 1:
        return Decimal(0)
    # Запас цифр при малом отклонении от единицы
    n, d = ratio.numerator, ratio.denominator
    with localcontext() as ctx:
        ctx.prec += max(0, d.bit_length()-abs(n-d).bit_length())//3+2
        value = decimal(ratio).ln()
    return +value


def sign(x):
    return int(x > 0)-int(x < 0)


def agreement(a, b):
    if a*b < 0:
        return "OPPOSITE"
    if a*b > 0:
        return "SAME"
    if a == b:
        return "BOTH_ZERO"
    return "SIMPLE_ZERO" if a == 0 else "LOG_ZERO"


def secant(h, b):
    require(h > 0 and b > 0, "неположительный множитель")
    if h == b:
        return Decimal(0), decimal(1/h)
    log = ln(b/h)
    return log, log/decimal(b-h)


def scenario(history, boosted):
    require(len(history) == len(boosted) == 16, "нужны 16 выпусков")
    h = 1+sum(history)/20
    b = 1+sum(boosted)/20
    log, slope = secant(h, b)
    parts = tuple(decimal((y-x)*500)*slope for x, y in zip(history, boosted))
    error = abs(sum(parts)-log*10000)
    require(error < Decimal("1e-75"), "разложение строки")
    return h, b, log*10000, slope, parts, error


def extreme(names, parts, positive):
    target = (max if positive else min)(parts)
    if (target <= 0 if positive else target >= 0):
        return "", None
    return " ".join(name for name, value in zip(names, parts) if value == target), target


def single_signal(key, names, history, boosted, mode) -> dict:
    """Единственный расчет оценки. Переданы только две матрицы одной даты"""
    require(len(history) == len(boosted) == 60, f"{key}/{mode} число сценариев")
    meta = dict(year=key[0], signal=key[1], mode=mode)
    mult_h, mult_b, log_rows, details = [], [], [], []
    contributions = [Decimal(0)]*16
    max_error = Decimal(0)
    for k, (x, y) in enumerate(zip(history, boosted), 1):
        h, b, log, slope, parts, error = scenario(x, y)
        mult_h.append(h)
        mult_b.append(b)
        log_rows.append(log)
        max_error = max(max_error, error)
        for j, value in enumerate(parts):
            contributions[j] += value
        details.append(dict(**meta, scenario=k, G_H=str(h), G_B=str(b),
                            simple_bp=decimal((b-h)*10000), log_bp=log,
                            equal_G=int(b == h), secant=slope,
                            **{f"c{j:02}_bp": v for j, v in enumerate(parts, 1)}))
    parts = [v/60 for v in contributions]
    h_product, b_product = prod(mult_h), prod(mult_b)
    ratio = b_product/h_product
    diff = (sum(mult_b)-sum(mult_h))*Q(10000, 60)
    # Сертификат знака логарифма по точному целому числителю и знаменателю
    simple_sign, log_sign = sign(diff), sign(ratio-1)
    log_mean = ln(ratio)*10000/60
    require(sign(log_mean) == log_sign, f"{key} точность логарифма", "UNKNOWN")
    residue = max(abs(log_mean-sum(parts)), abs(log_mean-sum(log_rows, Decimal(0))/60))
    require(residue < Decimal("1e-75"), f"{key} равенство вкладов")
    pos = sum((v for v in parts if v > 0), Decimal(0))
    neg = sum((v for v in parts if v < 0), Decimal(0))
    gross = pos-neg
    top, top_value = extreme(names, parts, True)
    low, low_value = extreme(names, parts, False)
    penalty_h = decimal((sum(mult_h)/60-1)*10000)-ln(h_product)*10000/60
    penalty_b = decimal((sum(mult_b)/60-1)*10000)-ln(b_product)*10000/60
    stats = dict(**meta, replaced=int(key == SPECIAL), mean_G_H=decimal(sum(mult_h)/60),
                 mean_G_B=decimal(sum(mult_b)/60), H_log_bp=ln(h_product)*10000/60,
                 B_log_bp=ln(b_product)*10000/60, simple_bp=decimal(diff), log_bp=log_mean,
                 H_simple_minus_log_bp=penalty_h, B_simple_minus_log_bp=penalty_b,
                 log_minus_simple_bp=log_mean-decimal(diff), simple_sign=simple_sign,
                 log_sign=log_sign, agreement=agreement(simple_sign, log_sign),
                 positive_bp=pos, negative_bp=neg, gross_bp=gross,
                 cancelled_bp=2*min(pos, -neg), cancel_share=2*min(pos, -neg)/gross if gross else None,
                 top_id=top, top_bp=top_value, bottom_id=low, bottom_bp=low_value,
                 equal_scenarios=sum(h == b for h, b in zip(mult_h, mult_b)))
    assets = [dict(**meta, ordinal=j, security_id=name, log_contribution_bp=value,
                   simple_contribution_bp=decimal(sum((b[j-1]-h[j-1])*500
                                                     for h, b in zip(history, boosted))/60))
              for j, (name, value) in enumerate(zip(names, parts), 1)]
    return dict(stats=stats, assets=assets, scenarios=details, exact_simple=diff,
                product_ratio=ratio, max_error=max(max_error, residue))


def evaluate_at(partitions, key, mode):
    names, matrices = partitions[key]
    with localcontext(Context(prec=PRECISION, rounding=ROUND_HALF_EVEN)):
        return single_signal(key, names, matrices["history", mode], matrices["boosted_market", mode], mode)


def isolated(partitions, key, mode, original):
    alone = evaluate_at({key: partitions[key]}, key, mode)
    require(alone == original, f"{key}/{mode} результат зависит от других дат")
    # После разбиения заменяем только будущие записи недоступным маркером
    markers = {k: (None if k > key else partitions[k]) for k in partitions}
    require(evaluate_at(markers, key, mode) == original, f"{key}/{mode} зависимость от будущего")
    return dict(year=key[0], signal=key[1], mode=mode, future_records=sum(k > key for k in markers),
                singleton_equal=True, future_mask_equal=True)


def aggregate(items, period, mode, excluded=False) -> dict:
    rows = [r for (y, t, m), r in items.items() if m == mode and period in (y, "ALL")
            and not (excluded and (y, t) == SPECIAL)]
    n = len(rows)
    require(n == (36 if period == "ALL" else 12)-int(excluded), f"{period}/{mode} полнота")
    counts = Counter(r["agreement"] for r in rows)

    def mean(field):
        return sum((r[field] for r in rows), Decimal(0))/n

    return dict(period=period, mode=mode, omitted=SPECIAL[1] if excluded else "",
                dates=n, H_log_bp=mean("H_log_bp"), B_log_bp=mean("B_log_bp"),
                simple_bp=mean("simple_bp"), log_bp=mean("log_bp"),
                log_minus_simple_bp=mean("log_minus_simple_bp"),
                simple_positive=sum(r["simple_sign"] > 0 for r in rows),
                log_positive=sum(r["log_sign"] > 0 for r in rows),
                log_negative=sum(r["log_sign"] < 0 for r in rows),
                same_nonzero=counts["SAME"], opposite=counts["OPPOSITE"],
                opposite_share=str(Q(counts["OPPOSITE"], n)), both_zero=counts["BOTH_ZERO"],
                only_simple_zero=counts["SIMPLE_ZERO"], only_log_zero=counts["LOG_ZERO"],
                positive_bp=mean("positive_bp"), negative_bp=mean("negative_bp"),
                gross_bp=mean("gross_bp"), cancelled_bp=mean("cancelled_bp"))


def compare_modes(results, key) -> dict:
    a, b = [results[*key, m] for m in MODES]
    x, y = a["stats"], b["stats"]
    simple = b["exact_simple"]-a["exact_simple"]
    log = ln(b["product_ratio"]/a["product_ratio"])*10000/60
    return dict(year=key[0], signal=key[1], separate_minus_once_simple_bp=decimal(simple),
                separate_minus_once_log_bp=log,
                max_abs_issue_diff_bp=max(abs(v["log_contribution_bp"]-u["log_contribution_bp"])
                                          for u, v in zip(a["assets"], b["assets"])),
                simple_sign_change=int(x["simple_sign"] != y["simple_sign"]),
                log_sign_change=int(x["log_sign"] != y["log_sign"]),
                agreement_change=int(x["agreement"] != y["agreement"]))


def extremes(dates, mode) -> dict:
    group = [r for r in dates if r["mode"] == mode]

    def pick(label, which, absolute=False):
        pool = [r for r in group if r[label] is not None]
        return which(pool, key=lambda r: abs(r[label]) if absolute else r[label])

    return dict(mode=mode, largest_gap=pick("log_minus_simple_bp", max, True),
                strongest_positive=pick("top_bp", max), strongest_negative=pick("bottom_bp", min),
                most_cancelled=pick("cancel_share", max),
                closest_simple=pick("simple_bp", min, True), closest_log=pick("log_bp", min, True))


def summarize(results, comparisons, checks) -> dict:
    stats = {k: r["stats"] for k, r in results.items()}
    dates = list(stats.values())
    groups = [aggregate(stats, year, mode) for mode in MODES for year in (*YEARS, "ALL")]
    sensitivity = []
    for mode in MODES:
        for period in ("2021", "ALL"):
            full = next(r for r in groups if (r["mode"], r["period"]) == (mode, period))
            omit = aggregate(stats, period, mode, excluded=True)
            sensitivity.append(dict(**omit, change_simple_bp=omit["simple_bp"]-full["simple_bp"],
                                    change_log_bp=omit["log_bp"]-full["log_bp"]))
    differences = {}
    for kind in ("log", "simple"):
        field = f"separate_minus_once_{kind}_bp"
        largest = max(comparisons, key=lambda r: abs(r[field]))
        differences[kind] = dict(max_abs_bp=abs(largest[field]), signal=largest["signal"],
                                 mean_signed_bp=sum(r[field] for r in comparisons)/36,
                                 sign_changes=sum(r[kind+"_sign_change"] for r in comparisons))
    return dict(source_commit=BASE, input_manifest_sha256=INVENTORY, analysis="US_INPUT_BRIDGE_36",
                scope="US_DEVELOPMENT_FORECAST", mode_status="OK", market_outcome="UNKNOWN",
                replacement_effect="UNKNOWN", historical_availability="UNKNOWN",
                market_experiment="STOP", decisions="NOT_GRANTED",
                decision_calls=0, market_runs=0, issuance=0,
                units=dict(G="gross multiplier, exact fraction", bp="10000 per unit, one forecast interval",
                           effect="boosted_market minus history", fraction="share of all signal dates",
                           weight_per_security="1/20", cash="1/5", scenario_weight="1/60"),
                signals=len(comparisons), source_matrices=len(results)*2,
                matched_scenarios=len(results)*60,
                isolated_results=len(checks), future_masks_with_later_dates=sum(r["future_records"] > 0
                                                                              for r in checks),
                equal_multipliers=sum(r["equal_scenarios"] for r in dates),
                max_abs_identity_residual_bp=format(max(r["max_error"] for r in results.values()), ".6E"),
                groups=groups, exclusion=sensitivity, mode_comparison=differences,
                max_abs_issue_diff_bp=max(r["max_abs_issue_diff_bp"] for r in comparisons),
                extremes=[extremes(dates, m) for m in MODES])


def analyze(partitions) -> dict:
    results, checks = {}, []
    for key in partitions:
        for mode in MODES:
            item = evaluate_at(partitions, key, mode)
            results[*key, mode] = item
            checks.append(isolated(partitions, key, mode, item))
    with localcontext(Context(prec=PRECISION, rounding=ROUND_HALF_EVEN)):
        comparisons = [compare_modes(results, k) for k in partitions]
        summary = summarize(results, comparisons, checks)
    proof = [dict(year=y, signal=t, mode=m, simple_bp_exact=str(r["exact_simple"]),
                  product_G_B_over_G_H=str(r["product_ratio"])) for (y, t, m), r in results.items()]
    return dict(summary=summary, dates=[r["stats"] for r in results.values()], isolation=checks, signs=proof,
                modes=comparisons, assets=[v for r in results.values() for v in r["assets"]],
                scenarios=[v for r in results.values() for v in r["scenarios"]])


def display(x):
    return format(x, ".24f") if isinstance(x, Decimal) else x


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: display(v) for k, v in row.items()})


def main(root, dest):
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise FileExistsError("нужен пустой или новый каталог")
    sys.path.insert(0, str(HERE))
    from report import figure, section

    result = analyze(partition(root))
    summary = result["summary"]
    body, svg = section(result), figure(result)
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("dates", "assets", "modes", "isolation", "signs"):
        table(dest/f"{name}.csv", result[name])
    for name in ("groups", "exclusion"):
        table(dest/f"{name}.csv", summary[name])
    for year in YEARS:
        table(dest/f"scenarios_{year}.csv", [r for r in result["scenarios"] if r["year"] == year])
    text = json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False, default=display)
    for name, value in [("summary.json", text), ("section.md", body), ("figure.svg", svg)]:
        (dest/name).write_text(value.rstrip()+"\n", encoding="utf-8", newline="\n")
    lines = [f"{digest(p)}  {p.name}\n" for p in sorted(dest.iterdir())]
    (dest/"sha256.txt").write_text("".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    try:
        main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
    except (ValueError, OSError) as exc:
        message = str(exc)
        raise SystemExit(message if message.startswith(("STOP ", "UNKNOWN ")) else "STOP "+message) from exc
