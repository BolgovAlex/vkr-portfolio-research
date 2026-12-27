"""R81. Статические множители, отдельные учебные вызовы и воспроизводимый выпуск"""

import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapter as ad

BASE = "d887d4f0f6c96e9dda334298c8bf450bb206435c"
MODES = ("separate", "once")
MODELS = ("H", "B")


def verify_inputs(root):
    pins = ad.inventory()
    for path, sha in pins.items():
        ad.checked(root, path, sha)
    group = root/ad.R81
    names = {line.removeprefix("/") for line in (group/"astra-paths.txt").read_text().splitlines()}
    ad.check(set(pins) == names, "astra-paths.txt", "inventory keys")
    for line in (group/"astra.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        ad.check(pins[name] == sha, name, "group SHA-256")


def multiplier(row):
    ad.check(len(row) == 16, "matrix", "width")
    return 1+sum(map(Q, row))/20


def snapshot(key, model, item, kernel):
    """Получает один метод одного сигнала без счета и записей других дат"""
    year, signal = key
    kernel.common.same_keys(key, item, ("forecast", "matrix_sha256"), "snapshot field")
    source = item["forecast"]
    matrices = kernel.task.forecast((model, signal), source, item["matrix_sha256"])
    arrays, rows = {}, []
    for mode in MODES:
        mat = matrices[mode]["rows"]
        sha = ad.digest(struct.pack("<960d", *(x for r in mat for x in r)))
        pin = item["matrix_sha256"][mode]
        ad.check(sha == pin, "/".join((*key, model, mode)), "matrix SHA-256")
        values = [multiplier(row) for row in mat]
        low, high = min(values), max(values)
        ad.check(low >= Q(1, 5), "/".join((*key, model, mode)), "log domain")
        arrays[mode] = values
        rows.append(dict(year=year, signal=signal, model=model, method=kernel.common.MODELS[model],
                         mode=mode, last_train_exit=source["last_train_exit"],
                         expected=pin, sha256=sha, matched=True, minimum=low, maximum=high,
                         argmin=values.index(low)+1, argmax=values.index(high)+1,
                         minimum_exact=str(low), maximum_exact=str(high), width=high-low))
    meta = dict(year=year, signal=signal, model=model)
    seq = []
    for k, (a, b) in enumerate(zip(arrays["separate"], arrays["once"], strict=True), 1):
        gap = b-a
        seq.append(dict(**meta, scenario=k, separate=a, once=b, separate_exact=str(a),
                        once_exact=str(b), once_minus_separate=gap, difference_exact=str(gap),
                        abs_diff_bp=abs(gap)*10000, log_bound_bp=abs(gap)*10000/min(a, b)))
    peak = max(seq, key=lambda x: x["abs_diff_bp"])
    log_peak = max(seq, key=lambda x: x["log_bound_bp"])
    left, right = rows
    stats = dict(**meta, scenarios=60, exact_agreements=sum(r["once"] == r["separate"] for r in seq),
                 abs_diff_bp=peak["abs_diff_bp"], scenario=peak["scenario"],
                 log_bound_bp=log_peak["log_bound_bp"], log_scenario=log_peak["scenario"],
                 minimum_shift_bp=(right["minimum"]-left["minimum"])*10000,
                 maximum_shift_bp=(right["maximum"]-left["maximum"])*10000,
                 argmin_change=left["argmin"] != right["argmin"],
                 argmax_change=left["argmax"] != right["argmax"])
    return rows, seq, stats


def limits(rows, period, model, mode):
    group = [r for r in rows if period in (r["year"], "ALL") and r["model"] == model and r["mode"] == mode]
    ad.check(len(group) == (36 if period == "ALL" else 12), period, "matrix count")
    result = dict(period=period, model=model, mode=mode, signals=len(group))
    for label, fn, field in (("minimum", min, "minimum"), ("maximum", max, "maximum"),
                             ("highest_min", max, "minimum"), ("lowest_max", min, "maximum"),
                             ("tightest", min, "width"), ("widest", max, "width")):
        r = fn(group, key=lambda x: x[field])
        result[label] = r[field]
        result[label+"_signal"] = r["signal"]
        if field in ("minimum", "maximum"):
            result[label+"_scenario"] = r["argmin" if field == "minimum" else "argmax"]
    return result


def frozen_call(data, key, model, kernel):
    return snapshot(key, model, data[key[1]][kernel.common.MODELS[model]], kernel)


def static(root) -> tuple[dict, dict]:
    kernel = ad.program(root).kernel
    windows = ad.schedule(root)
    matrices, scenarios, differences = [], [], []
    for year in ad.YEARS:
        data = kernel.common.read_json(root/ad.R81/"shared"/f"signals_{year}.json")
        dates = [s for y, s in windows if y == year]
        ad.check(sorted(data) == dates, year, "dated inputs")
        for t, signal in enumerate(dates):
            key = year, signal
            record = data[signal]
            ad.check(set(record) == set(kernel.common.MODELS.values()), signal, "methods")
            h, b = [record[k]["forecast"] for k in ("history", "boosted_market")]
            for field in ("ids", "ranks", "intervals", "training_dates", "last_train_exit"):
                ad.check(h[field] == b[field], signal, field)
            earlier = {d: data[d] for d in dates[:t+1]}
            masked = {d: data[d] if d <= signal else None for d in dates}
            for model in MODELS:
                method = kernel.common.MODELS[model]
                only = {signal: {method: record[method]}}
                one = frozen_call(only, key, model, kernel)
                ad.check(one == frozen_call(earlier, key, model, kernel)
                         and one == frozen_call(masked, key, model, kernel), signal, "future dependency")
                block, pairs, stats = one
                tag = dict(replaced=int(windows[key]["replaced"]))
                matrices.extend(dict(**r, **tag) for r in block)
                scenarios.extend(pairs)
                differences.append(dict(**stats, **tag, later_dates=11-t, isolated=True))
    envelope = [limits(matrices, year, model, mode) for year in (*ad.YEARS, "ALL")
                for model in MODELS for mode in MODES]
    closest = min(matrices, key=lambda r: r["minimum"])
    largest = max(matrices, key=lambda r: r["maximum"])
    peak = max(differences, key=lambda r: r["abs_diff_bp"])
    log_peak = max(differences, key=lambda r: r["log_bound_bp"])
    summary = dict(signals=len(windows), matrices=len(matrices), matched=sum(r["matched"] for r in matrices),
                   scenarios_per_matrix=60, paired_scenarios=len(scenarios),
                   exact_agreements=sum(r["exact_agreements"] for r in differences),
                   isolated=len(differences), with_later_signals=sum(r["later_dates"] > 0 for r in differences),
                   smallest=closest, largest=largest, largest_difference=peak, largest_log_bound=log_peak,
                   argmin_changes=sum(r["argmin_change"] for r in differences),
                   argmax_changes=sum(r["argmax_change"] for r in differences),
                   max_abs_min_shift_bp=max(abs(r["minimum_shift_bp"]) for r in differences),
                   max_abs_max_shift_bp=max(abs(r["maximum_shift_bp"]) for r in differences),
                   nonpositive=sum(r[m] <= 0 for r in scenarios for m in MODES),
                   limits=envelope)
    return dict(matrices=matrices, multipliers=scenarios, differences=differences, limits=envelope), summary


def display(value):
    return format(value, ".25f") if isinstance(value, Q) else value


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: display(v) for k, v in row.items()})


def emit(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False,
                               default=display)+"\n", encoding="utf-8", newline="\n")


def main(root, dest):
    from report import figure, section
    from synthetic import demonstrate

    ad.check(not dest.exists() or (dest.is_dir() and not any(dest.iterdir())), "output", "not empty")
    verify_inputs(root)
    data, stats = static(root)
    examples, starts, probes = demonstrate(root)
    loaded = [name for name in sys.modules if name.startswith("_r66_astra_") and name.endswith(".search")]
    ad.check(not loaded, "program", "search imported")
    summary = dict(analysis="US_PORTABLE_ADAPTERS_36", role="astra", input_commit=BASE,
                   inputs_sha256=ad.INVENTORY, program_sha256=ad.digest((HERE/"program.sha256").read_bytes()),
                   static=stats, starts=starts, examples=len(examples), isolated_examples=len(examples),
                   refusals={k: sum(p["status"] == k for p in probes) for k in ("STOP", "UNKNOWN")},
                   units=dict(G="gross multiplier, one forecast interval", difference="once minus separate",
                              bp="10000 per unit", weights="16 x 1/20 + cash 1/5"),
                   static_forecast="GRANTED", synthetic_stage="OK", no_evidence_verify="STOP",
                   historical_availability="UNKNOWN", decision="NOT_GRANTED", realized_result="UNKNOWN",
                   search_imports=len(loaded), commands_executed=0, market_stage=0, orders=0)
    prose, svg = section(data, summary), figure(data["matrices"])
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("matrices", "limits", "differences"):
        table(dest/f"{name}.csv", data[name])
    for year in ad.YEARS:
        table(dest/f"multipliers_{year}.csv", [r for r in data["multipliers"] if r["year"] == year])
    for name, value in (("summary", summary), ("examples", examples), ("refusals", probes)):
        emit(dest/f"{name}.json", value)
    for name, text in (("section.md", prose), ("figure.svg", svg)):
        (dest/name).write_text(text.rstrip()+"\n", encoding="utf-8", newline="\n")
    lines = [f"{ad.digest(p.read_bytes())}  {p.name}\n" for p in sorted(dest.iterdir())]
    (dest/"sha256.txt").write_text("".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    try:
        main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
    except ad.Invalid as err:
        raise SystemExit(f"STOP {err.key} {err}") from err
    except (ValueError, KeyError, TypeError, ArithmeticError, OSError, ImportError) as err:
        raise SystemExit(f"STOP {err}") from err
