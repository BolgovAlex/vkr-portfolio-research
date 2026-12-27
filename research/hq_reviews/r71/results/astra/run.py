"""Воспроизводимые таблицы М04 по разрешенной шкале и вымышленным суммам"""

import csv
import hashlib
import json
import sys
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from itertools import product
from math import prod
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from adapter import MASS, MODELS, PAIRS, START, TAIL, process, tail
import report

BASE = "bd144384d1506ffce6287478e3f6e1db682e765a"
PREFIX = Path("research/hq_reviews/r71")
INPUT_SHA = "76f943dcdf193d59710571cb37f10896454d3f67907bf898a883aa4aed4acfdb"
SYNTHETIC = "SYNTHETIC_ONLY"
MICRO = 10**6
EXAMPLE = {"H": (100_000, 75_000, 75_000),
           "B": (75_000, 90_000, 110_000),
           "M": (70_000, 100_000, 120_000)}
CAPITAL = {m: tuple(c * MICRO for c in seq) for m, seq in EXAMPLE.items()}
MASKS = tuple("".join(bits) for bits in product("01", repeat=3))


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def inputs(root):
    manifest = HERE / "inputs.sha256"
    require(digest(manifest) == INPUT_SHA, "изменена опись входов Astra")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, path = line.split("  ")
        require(digest(root / path) == expected, "отличается SHA-256 " + path)
    return root / PREFIX


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def calendar(windows, sessions):
    dates, flags = ["2019-12-31"], {}
    require(len(windows) == 12, "число сигналов")
    for w in windows:
        start = w["signal"]
        require(dates[-1] == start, "стык календаря")
        days = [r["date"] for r in sessions if r["signal"] == start]
        require(days and len(days) == int(w["sessions"]) and
                days[0] == w["execution"] and days[-1] == w["end"], "границы окна")
        flags[start] = (1, 0)
        flags[days[0]] = (0, 1)
        dates.extend(days)
    require(len(sessions) == 252 and len(dates) == 253 and dates[-1] == "2020-12-30",
            "длина или конец календаря")
    require(all(date.fromisoformat(x) < date.fromisoformat(y)
                for x, y in zip(dates, dates[1:])), "порядок дат")
    return dates, flags


def levels(rows, dates, flags):
    """Единственный ряд для измерения просадки - donor_level"""
    require(len(rows) == 3 * len(dates), "неполная шкала")
    paths = []
    for j in range(3):
        part = [r for r in rows if r["regime"] == str(j)]
        require(len(part) == len(dates), "масштаб режима")
        path = []
        for t, (d, row) in enumerate(zip(dates, part)):
            require(row["t"] == str(t) and row["date"] == d and Q(row["mass"]) == MASS[j],
                    "ключ или масса режима")
            require((int(row["signal"]), int(row["next_close"])) == flags.get(d, (0, 0)),
                    "дата сигнала или исполнения")
            level = Q(row["donor_level"])
            require(level > 0 and (t or level == 1), "уровень индекса")
            path.append(level)
        paths.append(path)
    return paths


def drawdowns(path):
    """Ранний максимум при равенстве, первая максимальная просадка"""
    require(path and min(path) > 0, "неположительный уровень")
    peak, peaks, dd = 0, [], []
    for i, current in enumerate(path):
        if current > path[peak]:
            peak = i
        peaks.append(peak)
        dd.append(1 - current / path[peak])
    low = dd.index(max(dd))
    high = peaks[low]
    recovery = next((t for t in range(low, len(path)) if path[t] >= path[high]), None)
    return dd, high, low, recovery


def indices(paths, dates):
    stats, curves = [], []
    for j, path in enumerate(paths):
        dd, high, low, back = drawdowns(path)
        floor = max(Q(0), 1 - path[-1])
        stats.append(dict(source="M04_INDEX_ONLY", regime=j, mass=MASS[j],
                          terminal_return=path[-1] - 1, max_loss_from_start=1-min(path),
                          peak_t=high, peak=dates[high], peak_level=path[high],
                          trough_t=low, trough=dates[low], trough_level=path[low],
                          decline_sessions=low-high,
                          first_recovery=dates[back] if back is not None else "NOT_IN_WINDOW",
                          mdd=dd[low], last_drawdown=dd[-1], endpoint_floor=floor,
                          hidden=dd[low] - floor))
        curves.append(dd)
    return stats, curves


def index_weights(stats):
    rows = []
    for threshold in (Q(1, 10), Q(1, 4)):
        row = dict(source="M04_INDEX_ONLY", threshold=threshold)
        for field in ("endpoint_floor", "max_loss_from_start", "mdd"):
            row[field] = sum((x["mass"] for x in stats if x[field] > threshold), Q(0))
        rows.append(row)
    return rows


def request(capitals) -> dict:
    return dict(op="risk", outcomes=[
        dict(model=m, regime=j, terminal_micro=x)
        for m in MODELS for j, x in enumerate(capitals[m])])


def masked(values, mask):
    return tuple(None if bit == "1" else x for x, bit in zip(values, mask, strict=True))


def log_growth(values):
    """Возвращает точный аргумент логарифма и десятичную иллюстрацию"""
    if None in values:
        return "UNKNOWN", None, None
    if min(values) <= 0:
        return "STOP", None, None
    arg = prod(Q(x, START) ** int(9*w) for x, w in zip(values, MASS, strict=True))
    with localcontext() as ctx:
        ctx.prec = 48
        mean = (Decimal(arg.numerator).ln() - Decimal(arg.denominator).ln()) / 9
        return "OK", arg, format(mean, ".14f")


def vector(values):
    return "|".join("?" if x is None else str(x) for x in values)


def risks():
    cases = [("rank", m, CAPITAL[m]) for m in MODELS]
    cases.append(("strict", "B", tuple(x * MICRO for x in (70_000, 75_000, 90_000))))
    rows = []
    for name, model, capital in cases:
        for mask in MASKS:
            values = masked(capital, mask)
            result = process(request({**CAPITAL, model: values}))
            b = result["books"][model]
            status, arg, estimate = log_growth(values)
            rows.append(dict(source=SYNTHETIC, case=name, model=model, missing012=mask,
                             terminal_micro_012=vector(values), status=result["status"],
                             unknown_mass=b["unknown_mass"], var95_micro=b["var95_micro"],
                             es95_micro=b["es95_micro"], p10_low=b["p10"][0],
                             p10_high=b["p10"][1], p25_low=b["p25"][0],
                             p25_high=b["p25"][1], log_status=status,
                             exp_9_mean_log=arg, mean_log_approx=estimate))
    return rows


def lag_bounds(left, right, floor=None, ceiling=None):
    """Два достигающих пополнения целых капиталов с общей областью допустимости"""
    if floor is not None and ceiling is not None:
        require(floor <= ceiling, "пустая область капиталов")
    bounds, examples = [], []
    for maximize in (False, True):
        filled = []
        for x, y in zip(left, right, strict=True):
            for value in (x, y):
                if value is not None:
                    require((floor is None or value >= floor) and
                            (ceiling is None or value <= ceiling), "капитал вне области")
            if x is None and y is None:
                if floor is None:
                    y = 0 if ceiling is None else ceiling
                else:
                    x = floor
            if x is None:
                x = y - int(maximize and (floor is None or y > floor))
            elif y is None:
                y = x + int(maximize and (ceiling is None or x < ceiling))
            filled.append((x, y))
        bounds.append(sum((w for (x, y), w in zip(filled, MASS, strict=True) if x < y), Q(0)))
        examples.append("|".join(f"{x}/{y}" for x, y in filled))
    return bounds, examples


def pair_row(pair, capitals, masks, name="rank", floor=None, ceiling=None):
    answer = process(request(capitals))
    left, right = (capitals[m] for m in pair.split("-"))
    measures = answer["pairs"][pair]
    missing = sum((w for x, y, w in zip(left, right, MASS) if x is None or y is None), Q(0))
    limits, witnesses = lag_bounds(left, right, floor, ceiling)
    var = es = None
    if not missing:
        var, es = tail([y - x for x, y in zip(left, right)])
    return dict(source=SYNTHETIC, case=name, pair=pair, floor_micro=floor, ceiling_micro=ceiling,
                missing_left=masks[0], missing_right=masks[1],
                left_micro_012=vector(left), right_micro_012=vector(right),
                status=answer["status"], unknown_pair_mass=missing,
                delta_var95_micro=measures["delta_var95_micro"],
                delta_es95_micro=measures["delta_es95_micro"],
                var95_gap_micro=var, es95_gap_micro=es, p_lag_low=limits[0],
                p_lag_high=limits[1], witness_low_xy_micro=witnesses[0],
                witness_high_xy_micro=witnesses[1])


def pairs():
    rows = []
    for pair in PAIRS:
        a, b = pair.split("-")
        for lm, rm in product(MASKS, repeat=2):
            c = {**CAPITAL, a: masked(CAPITAL[a], lm), b: masked(CAPITAL[b], rm)}
            rows.append(pair_row(pair, c, (lm, rm)))
    return rows


def boundary_examples():
    c = {**CAPITAL, "B": (None, START, None), "M": (0, None, None)}
    return [pair_row("B-M", c, ("101", "011"), name, floor, ceiling)
            for name, floor, ceiling in (("integer", None, None),
                                         ("nonnegative", 0, None), ("capped", 0, START))]


def tail_shares():
    rows = []
    for model in MODELS:
        losses = [START - v for v in CAPITAL[model]]
        var, es = tail(losses)
        tied = sum(w for w, x in zip(MASS, losses) if x == var)
        for j, x in enumerate(losses):
            used = MASS[j] * TAIL / tied if x == var else Q(0)
            rows.append(dict(source=SYNTHETIC, model=model, regime=j, mass=MASS[j],
                             loss_micro=x, var95_micro=var, mass_at_var=tied, used_mass=used,
                             es_contribution_micro=used*x/TAIL, es95_micro=es))
    return rows


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_text(path, text):
    path.write_text(text.rstrip() + "\n", encoding="utf-8", newline="\n")


def document(path, data):
    write_text(path, json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2))


def examples():
    complete = request(CAPITAL)
    incomplete = request({**CAPITAL, "B": (None, None, None)})
    invalid = {**complete, "regime": 0}
    return [dict(source=SYNTHETIC, request=q, response=process(q))
            for q in (complete, incomplete, invalid)]


def main(root, out):
    src = inputs(root)
    dates, flags = calendar(read(src / "layout/windows.csv"), read(src / "layout/sessions.csv"))
    paths = levels(read(src / "factors/scale.csv"), dates, flags)
    stats, curves = indices(paths, dates)
    weights = index_weights(stats)
    single, paired, edges = risks(), pairs(), boundary_examples()
    ok, unknown, stop = examples()
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in (("risk", single), ("pairs", paired), ("bounded_pairs", edges),
                       ("tail", tail_shares()), ("index", stats), ("index_mass", weights)):
        table(out / (name + ".csv"), rows)
    document(out / "example.json", ok)
    document(out / "exceptions.json", [unknown, stop])
    write_text(out / "figure.svg", report.figure(paths, curves, stats, dates))
    write_text(out / "section.md", report.section(stats, weights, single, paired, edges))
    document(out / "summary.json", {
        "base": BASE, "role": "astra", "task": "US_2020_M04_PREP_01",
        "inputs_sha256": INPUT_SHA, "index": {
            "status": "OK", "field": "donor_level", "from": dates[0], "through": dates[-1],
            "regimes": len(paths), "masses": list(map(str, MASS)), "levels_each": len(dates),
            "signals_each": len(flags)//2, "transitions_each": len(dates)-1},
        "examples": {"source": SYNTHETIC, "masks_each": len(MASKS), "books": len(single),
                     "pairs": len(paired), "boundary_cases": len(edges)},
        "real_accounts": {"status": "UNKNOWN", "reason": "нет разрешенных годовых исходов H, B и M"},
        "market_run": {"status": "STOP", "reason": "NOT_GRANTED, допуск ограничен подготовкой"},
        "as_of_availability": {"status": "UNKNOWN", "reason": "доступность индекса на дату не установлена"}
    })
    write_text(out / "sha256.txt", "\n".join(f"{digest(p)}  {p.name}" for p in sorted(out.iterdir())))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
