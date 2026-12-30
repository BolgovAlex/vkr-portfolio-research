"""R119, подсчет доступных включений на датах сигнала"""

import csv
import hashlib
import importlib.util
import json
import sys
from datetime import date
from fractions import Fraction as F
from itertools import groupby
from pathlib import Path

BASE = "45590d3fb4777c0f23d5be214fbb85172a18133d"
MANIFEST = "2f75bb1820f85405014764fb6ea2330863254cd10248f2946de75c3dc4c56b44"
ROOT = Path("research/hq_reviews/r119")
FIELDS = ("total", "missing_p", "missing_q", "absent", "recovered", "recovered_positive")
HORIZONS = (25, 35, 40, 50)


def local(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name+".py"))
    if not spec or not spec.loader:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = local("api")


def read_inputs(root):
    directory = root / ROOT
    manifest = (directory/"astra.sha256").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != MANIFEST:
        raise ValueError("Неверная опись Astra")
    hashes = {path: h for h, path in (line.split() for line in manifest.decode().splitlines())}
    result = []
    for name in ("months.csv", "gaps.csv"):
        key = ROOT/"shared"/name
        data = (root/key).read_bytes()
        if hashlib.sha256(data).hexdigest() != hashes[key.as_posix()]:
            raise ValueError(f"Другая версия {name}")
        result.append(list(csv.DictReader(data.decode("utf-8").splitlines())))
    return result


def group_gaps(rows):
    groups = [[] for _ in range(600)]
    seen = set()
    for row in rows:
        try:
            k = tuple(row[key] for key in ("month", "band", "end_price", "end_ret", "q"))
        except KeyError as exc:
            raise ValueError("Неполный ключ gaps") from exc
        month, band, price, ret, q = k
        s = api.index(month)
        n = api.count(row, "n")
        if (k in seen or not n or band not in ("short", "9", "60")
                or (band != "short" and s < int(band)) or q not in ("0", "1")
                or price not in ("positive", "quote", "zero", "blank", "absent")
                or ret not in ("numeric", "blank", "letter", "special", "absent")
                or (price == "absent") != (ret == "absent")
                or (q == "1" and (price not in ("positive", "quote") or ret != "numeric"))):
            raise ValueError(f"Конфликт gaps {k}")
        seen.add(k)
        groups[s].append((band, price, q, n))
    return groups


def reconcile(months, gaps):
    """Отдельная сверка до суммирования отсутствующих ячеек как нулей"""
    if len(months) != 600:
        raise ValueError("Ожидается календарь из 600 месяцев")
    groups = group_gaps(gaps)
    history = []
    for s, row in enumerate(months):
        if (api.index(row["month"]) != s or row["end"][:7] != row["month"]
                or date.fromisoformat(row["signal"]) >= date.fromisoformat(row["end"])
                or (s and row["signal"] != months[s-1]["end"])):
            raise ValueError("Разрыв календаря")
        entries = groups[s]
        sizes = []
        for start, key, suffix in ((0, "full", ""), (9, "p9", "9"), (60, "p60", "60")):
            size, p, q = (api.count(row, x) for x in (key, "strict"+suffix, "quoted"+suffix))
            if s < start:
                if (size, p, q) != (None, None, None):
                    raise ValueError("Преждевременная доступность состава")
                continue
            if (size is None or p is None or q is None or not p <= q <= size
                    or (sizes and size > sizes[-1])):
                raise ValueError(f"Конфликт знаменателя {key}")
            sizes.append(size)
            if start:
                entries = [e for e in entries if e[0] != ("short" if start == 9 else "9")]
            missing = sum(n for _, _, _, n in entries)
            recovered = sum(n for _, _, flag, n in entries if flag == "1")
            if missing != size-p or recovered != q-p:
                raise ValueError(f"Разрыв сверки {key} {row['month']}")
            if start == 9:
                history.append(dict(
                    total=size, missing_p=missing, missing_q=size-q,
                    absent=sum(n for _, price, _, n in entries if price == "absent"),
                    recovered=recovered,
                    recovered_positive=sum(n for _, price, flag, n in entries
                                           if flag == "1" and price == "positive")))
        if s < 9:
            history.append(None)
    return history


def totals(rows):
    return {f: sum(r[f] for r in rows) for f in FIELDS}


def build_windows(months, history):
    windows = []
    for t, row in enumerate(months):
        # Месяц t-1 завершается на самом сигнале, в переданный список не входит
        result = api.window(months[:max(0, t-1)], row["month"])
        if t < 70:
            if result is not None:
                raise ValueError("Недостаточно предыстории")
            continue
        if result is None or not result["total"] or months[t-2]["end"] >= row["signal"]:
            raise ValueError("Нет проверяемого окна")
        mass = totals(history[t-61:t-1])
        if any(mass[k] != v for k, v in result.items()):
            raise ValueError("Сверка с разрывами не прошла")
        record: dict = dict(month=row["month"], signal=row["signal"], first_s=months[t-61]["month"],
                      last_s=months[t-2]["month"], last_end=months[t-2]["end"], **mass)
        n = mass["total"]
        for rule in ("p", "q"):
            m = mass["missing_"+rule]
            record["rate_"+rule] = F(m, n)
            record["threshold_"+rule] = api.threshold(n, m)
        record["absent_rate"] = F(mass["absent"], n)
        record["recovered_rate"] = F(mass["recovered"], n)
        record["other_q"] = mass["missing_q"] - mass["absent"]
        windows.append(record)
    return windows


def union(history, start, stop):
    """s включен при s+2 <= t <= s+61, границы start и stop включительны"""
    subset = history[start-61:stop-1]
    uses = {f: 0 for f in FIELDS}
    for s, item in enumerate(subset, start-61):
        weight = min(stop, s+61) - max(start, s+2) + 1
        for key in FIELDS:
            uses[key] += weight*item[key]
    return totals(subset), uses


def worst(rows, length, rule):
    """Все максимумы отношения сумм на соседних сигналах заданной длины"""
    if not 1 <= length <= len(rows):
        raise ValueError("Недопустимая длина серии")
    best = None
    peaks = []
    for i in range(len(rows)-length+1):
        block = rows[i:i+length]
        m = sum(r["missing_"+rule] for r in block)
        n = sum(r["total"] for r in block)
        rate = F(m, n)
        if best is None or rate > best:
            peaks = []
            best = rate
        if rate == best:
            peaks.append(dict(start=block[0]["month"], end=block[-1]["month"],
                              signals=length, missing=m, total=n, rate=rate))
    return peaks


def annual_peaks(windows):
    for year, group in groupby(windows, lambda row: row["month"][:4]):
        rows = list(group)
        for rule in ("p", "q"):
            for length in range(1, len(rows)+1):
                for block in worst(rows, length, rule):
                    yield dict(year=year, rule=rule.upper(), **block)


def distribution(rows, rule):
    ordered = sorted(row["rate_"+rule] for row in rows)
    for percentile in (0, 10, 25, 50, 75, 90, 95, 99, 100):
        rank = max(1, (percentile*len(rows)+99)//100)
        rate = ordered[rank-1]
        yield dict(percentile=percentile, rank=rank, rate=rate, percent=f"{100*rate:.8f}")


def analyze(windows, history):
    plans, levels, quantiles, peaks = {}, [], [], []
    for years in HORIZONS:
        start = max(70, 600-12*years)
        rows = windows[start-70:]
        distinct, mass = union(history, start, 599)
        if mass != totals(rows) or len(rows) != 600-start:
            raise ValueError("Разошлись суммы по датам и по кратностям")
        plan: dict = dict(first_t=rows[0]["month"], last_t=rows[-1]["month"],
                    first_s=rows[0]["first_s"], last_s=rows[-1]["last_s"],
                    dates=len(rows), full_years=len(rows)//12, distinct=distinct, uses=mass)
        for rule in ("p", "q"):
            key = dict(years=years, rule=rule.upper())
            n = mass["total"]
            m = mass["missing_"+rule]
            rates = [r["rate_"+rule] for r in rows]
            mean = sum(rates, F(0))/len(rows)
            q = list(distribution(rows, rule))
            quantiles.extend(dict(**key, **entry) for entry in q)
            series = worst(rows, 12, rule)
            peaks.extend(dict(**key, **entry) for entry in series)
            peak = worst(rows, 1, rule)
            data = dict(missing=m, known=n-m, pooled=F(m, n), threshold=api.threshold(n, m),
                        equal_date_rate=f"{mean:.12f}", complete=rates.count(0),
                        median=q[3]["rate"], p95=q[6]["rate"], peak_rate=peak[0]["rate"],
                        peak_threshold=api.threshold(peak[0]["total"], peak[0]["missing"]),
                        peak_dates="|".join(z["start"] for z in peak),
                        peak_12="|".join(z["start"]+"/"+z["end"] for z in series),
                        peak_12_rate=series[0]["rate"])
            plan[rule] = data
            levels.append(dict(**key, dates=len(rows), first_t=plan["first_t"], first_s=plan["first_s"],
                               distinct_total=distinct["total"], distinct_missing=distinct["missing_"+rule],
                               total=n, absent=mass["absent"], recovered=mass["recovered"], **data))
        plans[str(years)] = plan
    return plans, levels, quantiles, peaks


def example(windows, plan):
    """Проверка формулы при заданной константе на известной части, без оценивания"""
    x = F(1, 100)
    sample = windows[-plan["dates"]:]
    result: dict = {"hypothetical_known_mean": x}
    for rule in ("p", "q"):
        low, high = api.interval(plan["uses"]["total"], plan[rule]["missing"], x)
        runs = []
        for failed, block in groupby(sample, lambda r: x*(r["total"]-r["missing_"+rule])
                                     <= r["missing_"+rule]):
            if failed:
                group = list(block)
                runs.append(dict(start=group[0]["month"], end=group[-1]["month"], dates=len(group)))
        result[rule] = dict(lower=low, upper=high, inconclusive=sum(r["dates"] for r in runs),
                            runs=runs)
    extra = plan["uses"]["recovered"]
    result["required_extra_mean"] = ((plan["q"]["missing"]-plan["p"]["known"]*x)/extra
                                     if extra else None)
    return result


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "UNKNOWN" if v is None else v for k, v in row.items()})


def main(root, dest):
    months, gaps = read_inputs(root)
    history = reconcile(months, gaps)
    windows = build_windows(months, history)
    plans, levels, quantiles, peaks = analyze(windows, history)
    annual = list(annual_peaks(windows))
    summary = dict(
        role="astra", revision=BASE, manifest_sha256=MANIFEST, scope="US_R119_TRAIN_P9",
        calendar_months=len(months), signal_windows=len(windows), first_t=windows[0]["month"],
        last_t=windows[-1]["month"], last_s=windows[-1]["last_s"], history_months=60,
        plans=plans, illustration_25=example(windows, plans["25"]),
        availability_check="PASS", primary="P", alternative="Q_CONDITIONAL_ONLY",
        complete_history="STOP", historical_vintage="UNKNOWN", actual_advantage="UNKNOWN",
        portfolio_effect="UNKNOWN", market_runs=0, training_runs=0)
    section = local("chapter").render(summary, windows, annual)
    dest.mkdir(parents=True, exist_ok=True)
    for name, records in (("windows", windows), ("levels", levels), ("distribution", quantiles),
                          ("annual_peaks", annual), ("rolling_12", peaks)):
        write_csv(dest/(name+".csv"), records)
    (dest/"summary.json").write_text(json.dumps(summary, default=str, ensure_ascii=False,
                                               sort_keys=True, indent=2)+"\n", encoding="utf-8")
    (dest/"section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
