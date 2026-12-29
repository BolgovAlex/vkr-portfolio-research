"""Границы разностей роста при оценке конечных требований."""

from collections import Counter
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from capital import KEY, MODELS, MONEY, PAIRS, WINDOWS, YEARS, InputError, grid, require, scope
from diagram import draw
from geometry import ONE, SIGNS, ZERO, axis_threshold, corners, dimension, joint_region, leader_set, sign_region, sign_set


BASE = "06b0e4cfadb88bb7b57d702f38baad4527b248ab"
R94 = Path("research/hq_reviews/r94")
INPUT = R94 / "shared/windows.csv"
PANEL = (*KEY, "pair", "status", "low_diff_q", "high_diff_q", "full_diff_q", "sign_set", "reason",
         "shared_low_diff_q", "shared_high_diff_q", "shared_sign_set", "base_diff_q", "sales_diff_q",
         "rights_diff_q", "sales_only_diff_q", "rights_only_diff_q", "low_is_equal", "high_is_equal",
         "shared_low_is_equal", "shared_high_is_equal", "independent_sales_width_q", "independent_rights_width_q",
         "shared_sales_width_q", "shared_rights_width_q", "width_removed_by_common_q")
REGIONS = (*KEY, "pair", "sign", "status", "reason", "dimension", "closed_vertices",
           "sales_witness_q", "rights_witness_q", "left_g_q", "right_g_q", "diff_q")
RAYS = ("sales_at_rights_0", "sales_at_rights_1", "rights_at_sales_0", "rights_at_sales_1")
THRESHOLDS = (*KEY, "pair", "status", "reason", "base_diff_q", "sales_diff_q", "rights_diff_q",
              "equality_dimension", "equality_vertices", *(v for ray in RAYS for v in (f"{ray}_status", f"{ray}_q")))
LEADERS = (*KEY, "leader_set", "strictly_above", "status", "reason", "dimension", "closed_vertices",
           "sales_witness_q", "rights_witness_q", *(f"{m}_g_q" for m in MODELS))


def versions(root):
    manifest = R94 / "sol_3.sha256"
    files = {}
    require((root / manifest).is_file(), manifest, "MISSING_MANIFEST")
    for line in (root / manifest).read_text(encoding="utf-8").splitlines():
        terms = line.split(maxsplit=1)
        require(len(terms) == 2, manifest, "INVALID_MANIFEST_LINE")
        digest, name = terms
        path = root / name
        require(name not in files and path.is_file() and sha256(path.read_bytes()).hexdigest() == digest,
                name, "INPUT_HASH_MISMATCH")
        files[name] = digest
    require(INPUT.as_posix() in files, manifest, "DATA_OUTSIDE_MANIFEST")
    return {"base_commit": BASE, "manifest": manifest.as_posix(), "sha256": files}


def read(root):
    with (root / INPUT).open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        rows = list(reader)
        header = reader.fieldnames or ()
        require(len(header) == len(set(header)) and {"year", "window", "model"} <= set(header),
                INPUT, "REQUIRED_CSV_COLUMNS_MISSING")
        require(all(None not in row and None not in row.values() for row in rows), INPUT, "CSV_ROW_SHAPE_MISMATCH")
        return rows


def _key(year, window, start, end):
    return dict(zip(KEY, (year, window, start, end), strict=True))


def _points(vertices):
    return json.dumps([[str(x), str(y)] for x, y in vertices], separators=(",", ":"))


def _usd(value):
    with localcontext() as ctx:
        ctx.prec = max(50, len(str(abs(value.numerator))) + value.denominator.bit_length() + 2)
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
    return format(decimal, "f") if Fraction(decimal) == value else str(value)


def _decimal(value, places):
    with localcontext() as ctx:
        ctx.prec = max(60, len(str(abs(value.numerator))) + places + 2)
        return f"{Decimal(value.numerator) / Decimal(value.denominator):.{places}f}"


def _money(value):
    return _usd(value).replace(".", ",")


def _bp(value, places=6):
    return _decimal(value * 10000, places).replace(".", ",")


def _capital_row(book):
    fn = book.affine
    return {
        **_key(book.year, book.window, book.start, book.end), "model": book.model,
        "status": book.status, "reason": book.reason, **{name: book.amounts.get(name) for name in MONEY},
        "base_end_usd": book.amounts["cash_usd"] + book.amounts["equity_usd"]
        if all(book.amounts.get(k) is not None for k in ("cash_usd", "equity_usd")) else None,
        "low_g_q": None if fn is None else fn.base, "full_g_q": book.nominal,
        "sales_g_q": None if fn is None else fn.sales, "rights_g_q": None if fn is None else fn.rights,
    }


def _unavailable_pair(key, status, reason, nominal):
    row = {**key, "status": status, "reason": reason, "full_diff_q": nominal}
    regions = [{**key, "sign": s, "status": status, "reason": reason} for s in SIGNS]
    cutoff = {**key, "status": status, "reason": reason}
    return row, regions, cutoff


def compare(left, right):
    start, end, status, reason = scope((left, right))
    key = {**_key(left.year, left.window, start, end), "pair": f"{left.model}-{right.model}"}
    same_dates = start is not None and (left.start, left.end) == (right.start, right.end)
    full_l, full_r = left.nominal, right.nominal
    nominal = full_l - full_r if same_dates and full_l is not None and full_r is not None else None
    if status != "OK":
        return _unavailable_pair(key, status, reason, nominal)

    a, b = left.affine, right.affine
    gap = a.minus(b)
    low = a.base - full_r
    high = full_l - b.base
    common_low, common_high, _, _ = corners(gap)
    row = {
        **key, "status": "OK", "low_diff_q": low, "high_diff_q": high, "full_diff_q": nominal,
        "sign_set": sign_set(low, high), "reason": "", "shared_low_diff_q": common_low,
        "shared_high_diff_q": common_high, "shared_sign_set": sign_set(common_low, common_high),
        "base_diff_q": gap.base, "sales_diff_q": gap.sales, "rights_diff_q": gap.rights,
        "sales_only_diff_q": gap(ONE, ZERO), "rights_only_diff_q": gap(ZERO, ONE),
        "low_is_equal": low == 0, "high_is_equal": high == 0,
        "shared_low_is_equal": common_low == 0, "shared_high_is_equal": common_high == 0,
        "independent_sales_width_q": a.sales + b.sales, "independent_rights_width_q": a.rights + b.rights,
        "shared_sales_width_q": abs(gap.sales), "shared_rights_width_q": abs(gap.rights),
        "width_removed_by_common_q": (high - low) - (common_high - common_low),
    }
    regions = []
    tied_points = ()
    for wanted in SIGNS:
        closed, point = sign_region(gap, wanted)
        if wanted == "0":
            tied_points = closed
        region_status = "OK" if point is not None else "UNATTAINABLE"
        region_reason = "" if point is not None else "SIGN_EXCLUDED_IN_SQUARE"
        regions.append({
            **key, "sign": wanted, "status": region_status, "reason": region_reason,
            "dimension": dimension(closed) if point is not None else None, "closed_vertices": _points(closed),
            "sales_witness_q": point[0] if point is not None else None,
            "rights_witness_q": point[1] if point is not None else None,
            "left_g_q": a(*point) if point is not None else None, "right_g_q": b(*point) if point is not None else None,
            "diff_q": gap(*point) if point is not None else None,
        })
    cutoff = {
        **key, "status": "OK", "reason": "", "base_diff_q": gap.base, "sales_diff_q": gap.sales,
        "rights_diff_q": gap.rights, "equality_dimension": dimension(tied_points),
        "equality_vertices": _points(tied_points),
    }
    sections = ((gap.base, gap.sales), (gap.base + gap.rights, gap.sales),
                (gap.base, gap.rights), (gap.base + gap.sales, gap.rights))
    for label, (intercept, slope) in zip(RAYS, sections, strict=True):
        cutoff[f"{label}_status"], cutoff[f"{label}_q"] = axis_threshold(intercept, slope)
    return row, regions, cutoff


def joint(scoped, year, window):
    start, end, status, reason = scope(tuple(scoped[m] for m in MODELS))
    key = _key(year, window, start, end)
    functions = {m: book.affine for m, book in scoped.items()} if status == "OK" else None
    rows = []
    for size in range(1, len(MODELS) + 1):
        for leaders in combinations(MODELS, size):
            outside = tuple(m for m in MODELS if m not in leaders)
            code = "=".join(leaders)
            common = {**key, "leader_set": code, "strictly_above": "|".join(outside)}
            if functions is None:
                rows.append({**common, "status": status, "reason": reason})
                continue
            closed, point = joint_region(functions, leaders)
            candidate_status = "OK" if point is not None else "UNATTAINABLE"
            candidate_reason = "" if point is not None else (
                "NO_WEAK_REGION" if not closed else "OTHER_LEADER_ON_ENTIRE_WEAK_REGION"
            )
            if point is not None:
                require(leader_set(functions, *point) == leaders, code, "INTERNAL_LEADER_WITNESS_MISMATCH")
            rows.append({
                **common, "status": candidate_status, "reason": candidate_reason,
                "dimension": dimension(closed) if point is not None else None, "closed_vertices": _points(closed),
                "sales_witness_q": point[0] if point is not None else None,
                "rights_witness_q": point[1] if point is not None else None,
                **{f"{m}_g_q": functions[m](*point) if point is not None else None for m in MODELS},
            })
    if functions is None:
        report = {**key, "status": status, "reason": reason}
    else:
        report = {**key, "status": "OK", "nominal_leaders": list(leader_set(functions, ONE, ONE)),
                  "leaders_without_end_claims": list(leader_set(functions, ZERO, ZERO)),
                  "possible_leader_sets": [r["leader_set"] for r in rows if r["status"] == "OK"]}
    return rows, report


def analyze(books, anomalies):
    capital, panel, regions, thresholds, leaders, jointly = [], [], [], [], [], []
    for window in WINDOWS:
        for year in YEARS:
            scoped = books[year, window]
            capital.extend(_capital_row(scoped[m]) for m in MODELS)
            for a, b in PAIRS:
                row, pieces, cutoff = compare(scoped[a], scoped[b])
                panel.append(row)
                regions.extend(pieces)
                thresholds.append(cutoff)
            if window in ("YEAR", "CORE"):
                answers, report = joint(scoped, year, window)
                leaders.extend(answers)
                jointly.append(report)
    states = Counter(r["status"] for r in panel)
    overall = "STOP" if anomalies or states["STOP"] else "UNKNOWN" if states["UNKNOWN"] else "OK"
    summaries = []
    groups = (("YEAR", ("YEAR",)), ("CORE", ("CORE",)), ("0", ("0",)), ("1-11", WINDOWS[3:-1]),
              ("12", ("12",)), ("ALL", WINDOWS))
    for window, included in groups:
        ref = [r for r in panel if r["status"] == "OK" and r["window"] in included]
        summaries.append({
            "window": window, "pairs": len(ref),
            "independent_reversals": sum("-" in r["sign_set"] and "+" in r["sign_set"] for r in ref),
            "shared_reversals": sum("-" in r["shared_sign_set"] and "+" in r["shared_sign_set"] for r in ref),
            "independent_endpoints_equal": sum(r["low_is_equal"] or r["high_is_equal"] for r in ref),
            "shared_endpoints_equal": sum(r["shared_low_is_equal"] or r["shared_high_is_equal"] for r in ref),
            "independent_sign_counts": dict(Counter(r["sign_set"] for r in ref)),
            "shared_sign_counts": dict(Counter(r["shared_sign_set"] for r in ref)),
        })
    example = max((r for r in jointly if r["status"] == "OK"),
                  key=lambda r: len(r["possible_leader_sets"]), default=None)
    detail = None
    if example is not None:
        key = example["year"], example["window"]
        def subset(row):
            return (row["year"], row["window"]) == key

        detail = {
            **example, "selection": "MAXIMUM_NUMBER_OF_ATTAINABLE_LEADER_SETS_YEAR_THEN_CORE",
            "capital": [r for r in capital if subset(r)], "pair_intervals": [r for r in panel if subset(r)],
            "thresholds": [r for r in thresholds if subset(r)],
            "leader_witnesses": [r for r in leaders if subset(r) and r["status"] == "OK"],
        }
    report = {
        "status": overall, "base_commit": BASE, "scope": "STATIC_US_OLD_ACCOUNTS_YEAR_FIRST",
        "panel_rows": len(panel), "panel_statuses": dict(states), "input_anomalies": anomalies,
        "window_counts": summaries, "main_pair_B_M": [r for r in panel if r["window"] in ("YEAR", "CORE")
                                                      and r["pair"] == "B-M"],
        "leaders_year_core": jointly, "largest_loss_of_certainty": detail,
        "actual_payment": "UNKNOWN", "actual_spendability": "UNKNOWN", "reinvestment": "UNKNOWN",
    }
    return capital, panel, regions, thresholds, leaders, report


def _readable(value):
    return "UNKNOWN" if value is None else _bp(value)


def section(report):
    year_core = report["leaders_year_core"]
    example = report["largest_loss_of_certainty"]
    lines = [
        "## При какой оценке конечных требований сохраняется лидер по росту",
        "",
        f"Три отдельных опыта США 2019-2021 годов, прежняя условная версия, опись "
        f"`{report['base_commit']}`. Для каждой книги фиксируем ее NAV на начальном закрытии окна. "
        "На конечном закрытии G(s,r) равно сумме кассы, отмеченных акций, доли s выручки к расчету "
        "и доли r открытых прав, деленной на этот начальный NAV. Доли лежат от 0 до 1. "
        "При s = r = 1 получаем архивное отношение NAV на выходе к NAV на входе. Комиссии уже учтены. "
        "[Статьи, знаменатели и отношения](capital.csv)",
        "",
        "При независимой оценке книг минимум B минус M достигается, когда у B обе статьи исключены, "
        "а у M включены полностью. Максимум достигается при обратных настройках. "
        "При общих долях разрыв складывается из базовой разности, долевого вклада выручки и долевого вклада прав. "
        "Каждую раскрываемую статью сначала делим на начальный NAV ее книги, затем вычитаем книги "
        "и умножаем разность на общую долю этой статьи. Крайние разности достигаются в углах квадрата. "
        "Линия нулевого разрыва делит его на области строгих знаков. "
        "[Все парные границы](panel.csv), [пороги](thresholds.csv) и [области знака](shared_regions.csv)",
        "",
        "Ниже сначала полные годы с начальным капиталом 100 000 USD в каждой книге, затем CORE "
        "между первым и последним закрытием с операциями. Диапазоны показаны в шкале "
        "10 000 × (G B минус G M), в б.п. Сравнение знаков сделано по точным дробям",
        "",
        "| Окно | Старт | B минус M по NAV, б.п. | Независимые доли, б.п. | Общие доли, б.п. | Возможные наборы лидеров |",
        "|---|---|---:|---:|---:|---|",
    ]
    for row in report["main_pair_B_M"]:
        j = next(q for q in year_core if (q["year"], q["window"]) == (row["year"], row["window"]))
        group = ", ".join(j["possible_leader_sets"]) if j["status"] == "OK" else j["status"]
        lines.append(
            f"| {row['window']} | {row['year']} | {_readable(row.get('full_diff_q'))} | "
            f"{_readable(row.get('low_diff_q'))} … {_readable(row.get('high_diff_q'))} | "
            f"{_readable(row.get('shared_low_diff_q'))} … {_readable(row.get('shared_high_diff_q'))} | {group} |"
        )
    all_counts = next(r for r in report["window_counts"] if r["window"] == "ALL")
    inside_counts = next(r for r in report["window_counts"] if r["window"] == "1-11")
    if report["status"] == "OK":
        lines += [
            "",
            "У каждой из девяти полных годовых пар оба конца интервала имеют один строгий знак даже при независимых оценках. "
            "B уступает M в 2019 и 2021 годах и опережает M в 2020 году. Во всех трех YEAR и в CORE 2019 и "
            "2021 годов набор лидеров единственный. На CORE 2020 года общие доли допускают смену знака у B-H "
            "и B-M, при этом H строго выше M во всем квадрате. H использует исторический прогноз в той же "
            "постановке Келли, поэтому показывает, сохраняется ли преимущество B при сравнении двух прогнозов",
            "",
            f"На всей сетке из {all_counts['pairs']} парных строк смена строгого знака возможна "
            f"в {all_counts['independent_reversals']} случаях при независимых долях и в "
            f"{all_counts['shared_reversals']} при общих. Крайние оценки разности на этой сетке строго "
            "отличаются от нуля и при независимых, и при общих долях. В частях 1-11 смена знака возможна "
            f"в {inside_counts['independent_reversals']} из {inside_counts['pairs']} парных строк независимо "
            f"и в {inside_counts['shared_reversals']} при общих долях. На первом и последнем отрезках "
            "общие доли знака не меняют. Эти числа характеризуют покрытие вложенных окон",
        ]
    else:
        lines += ["", f"Общий статус {report['status']}. Доступная часть сохранена вместе с причинами остановок "
                        "и пропусков. [Панель](panel.csv) и [сводка](summary.json)"]
    if example is not None and (example["year"], example["window"]) == ("2020", "CORE"):
        by_model = {r["model"]: r for r in example["capital"]}
        p = {r["pair"]: r for r in example["pair_intervals"]}
        cut = {r["pair"]: r for r in example["thresholds"]}
        sales_bm = cut["B-M"]["sales_at_rights_1_q"]
        sales_bh = cut["B-H"]["sales_at_rights_1_q"]
        exact_tie = next(r for r in example["leader_witnesses"] if r["leader_set"] == "H=B")
        middle = Fraction(943, 1000)
        require(sales_bm < middle < sales_bh, "CORE/2020", "SECTION_WITNESS_OUTSIDE_REQUIRED_REGION")
        lines += [
            "",
            f"Наибольшая потеря определенности среди YEAR и CORE приходится на окно "
            f"{example['start']} - {example['end']}. Здесь достижимы три набора лидеров, H, B и ничья H и B. "
            "Критерий выбора примера - число достижимых наборов лидеров",
            "",
            "| Книга | Начальный NAV, USD | Касса и акции на выходе, USD | Выручка к расчету, USD | Права, USD | Конечный NAV, USD |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for model in MODELS:
            r = by_model[model]
            lines.append(f"| {model} | {_money(r['start_usd'])} | {_money(r['base_end_usd'])} | "
                         f"{_money(r['sales_usd'])} | {_money(r['rights_usd'])} | {_money(r['end_usd'])} |")
        lines += [
            "",
            f"При полной оценке конечный NAV у B выше H на "
            f"{_money(by_model['B']['end_usd'] - by_model['H']['end_usd'])} USD, "
            f"а разрыв роста B минус M равен +{_bp(p['B-M']['full_diff_q'])} б.п. "
            f"У B выручка к расчету на {_money(by_model['B']['sales_usd'] - by_model['H']['sales_usd'])} USD "
            f"больше, чем у H, а разница прав равна {_money(by_model['B']['rights_usd'] - by_model['H']['rights_usd'])} USD. "
            "Именно выручка несет основную чувствительность разрыва. Исключение одних прав при полной "
            "оценке выручки оставляет B первым",
            "",
            f"При полной оценке прав, r = 1, порог для B минус M равен "
            f"{_decimal(sales_bm, 12).replace('.', ',')}, а для B минус H "
            f"{_decimal(sales_bh, 12).replace('.', ',')}. При s = 943/1000 B уже выше M, "
            "и H остается лидером. На линии равенства B-H достижима совместная ничья первых двух, "
            f"например s = {exact_tie['sales_witness_q']} при r = {exact_tie['rights_witness_q']}. "
            "Одна точка сравнивает сразу все три книги. "
            "[Точные совместные области и свидетели](leaders.csv) и [график областей](leaders.svg)",
        ]
    lines += [
        "",
        "Чувствительность относится к стоимости конечных статей при неизменном начале окна и "
        "неизменных сохраненных операциях. Зачисление, расходуемость и возможность реинвестировать "
        "суммы остаются UNKNOWN. Эти годы разработки не дают независимой рыночной проверки",
        "",
    ]
    return "\n".join(lines)


def _jsonable(value):
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(v) for v in value]
    return value


def _write_json(target, name, report):
    (target / name).write_text(json.dumps(_jsonable(report), ensure_ascii=False, sort_keys=True,
                                         allow_nan=False, indent=2) + "\n", encoding="utf-8")


def _write_csv(target, name, rows, header):
    with (target / name).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=header, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: _usd(value) if name.endswith("_usd") and isinstance(value, Fraction)
                             else value for name, value in row.items()})


def run(root, target):
    inputs = versions(root)
    books, anomalies = grid(read(root))
    capitals, pairs, regions, thresholds, leaders, report = analyze(books, anomalies)
    require(len(pairs) == 135, "panel", "PANEL_CARDINALITY_MISMATCH")
    text = section(report)
    target.mkdir()
    capital_columns = (*KEY, "model", "status", "reason", *MONEY, "base_end_usd", "low_g_q", "full_g_q",
                       "sales_g_q", "rights_g_q")
    for name, rows, columns in (
        ("panel.csv", pairs, PANEL), ("capital.csv", capitals, capital_columns),
        ("shared_regions.csv", regions, REGIONS), ("thresholds.csv", thresholds, THRESHOLDS),
        ("leaders.csv", leaders, LEADERS),
    ):
        _write_csv(target, name, rows, columns)
    _write_json(target, "input_versions.json", inputs)
    _write_json(target, "summary.json", report)
    (target / "section.md").write_text(text, encoding="utf-8")
    example = report["largest_loss_of_certainty"]
    if example is not None and (example["year"], example["window"]) == ("2020", "CORE"):
        (target / "leaders.svg").write_text(draw(example), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    root, target = map(Path, sys.argv[1:])
    try:
        run(root, target)
    except InputError as error:
        target.mkdir()
        _write_json(target, "summary.json", {"status": error.status, "base_commit": BASE, "issues": [error.issue]})
        raise SystemExit(str(error)) from None
