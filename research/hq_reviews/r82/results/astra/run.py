"""R82 Astra. Перенос одного процентного пункта в фиксированной корзине США"""

import csv
from fractions import Fraction as Q
import json
from math import lcm
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapter as ad
import bindings

BASE = "5f48def0e203157db950e670252e2c42d7cca26e"
MODES = ("separate", "once")
PAIR_FIELDS = ("year", "signal", "method", "mode", "source", "destination", "peak_bp", "row")


def pair_grid(meta, ids, matrix) -> list[dict]:
    """Точное сравнение на общей целочисленной шкале. Порядок обхода задает выбор при равенстве"""
    ad.check(len(ids) == len(set(ids)) == 16 and len(matrix) == 60 and all(len(r) == 16 for r in matrix),
             "matrix", "60 by 16")
    numbers = [[Q(x) for x in row] for row in matrix]
    scale = lcm(*(x.denominator for row in numbers for x in row))
    columns = [tuple(x.numerator*(scale//x.denominator) for x in col) for col in zip(*numbers)]
    pairs = []
    for i, a in enumerate(columns):
        for j, b in enumerate(columns):
            if i == j:
                continue
            d = [z-x for x, z in zip(a, b)]
            k = max(range(60), key=lambda t: abs(d[t]))
            signed = Q(100*d[k], scale)
            # Размах по раздельным границам может быть больше совместного максимума
            high, low = (b, a) if max(b)-min(a) >= max(a)-min(b) else (a, b)
            span = Q(100*(max(high)-min(low)), scale)
            pairs.append(dict(**meta, source=ids[i], destination=ids[j], peak_bp=abs(signed),
                              row=k+1, signed_bp=signed, i=i+1, j=j+1, source_r=numbers[k][i],
                              destination_r=numbers[k][j], marginal_bound_bp=span,
                              gap_bp=span-abs(signed), tied_rows=sum(abs(v) == abs(d[k]) for v in d),
                              low_code=ids[i] if low is a else ids[j], low_row=low.index(min(low))+1,
                              low_r=Q(min(low), scale), high_code=ids[i] if high is a else ids[j],
                              high_row=high.index(max(high))+1, high_r=Q(max(high), scale)))
    return pairs


def peak(rows):
    winner = max(rows, key=lambda r: r["peak_bp"])
    return dict(**winner, ties=sum(r["peak_bp"] == winner["peak_bp"] for r in rows),
                peak_exact=str(winner["peak_bp"]))


def compare(year, signal, method, by_mode) -> dict:
    a, b = [by_mode[mode] for mode in MODES]
    return dict(year=year, signal=signal, method=method, separate_source=a["source"],
                separate_destination=a["destination"], separate_row=a["row"], separate_bp=a["peak_bp"],
                once_source=b["source"], once_destination=b["destination"], once_row=b["row"],
                once_bp=b["peak_bp"], once_minus_separate_bp=b["peak_bp"]-a["peak_bp"],
                changed_pair=int((a["i"], a["j"]) != (b["i"], b["j"])),
                changed_row=int(a["row"] != b["row"]))


def scan_year(root, year, windows, kernel, out):
    src = root/ad.R81/f"shared/signals_{year}.json"
    records = kernel.common.read_json(src)
    dates = [s for y, s in windows if y == year]
    ad.check(sorted(records) == dates, year, "dated inputs")
    for pos, signal in enumerate(dates):
        window = windows[year, signal]
        ad.check(set(records[signal]) == set(ad.METHODS.values()), signal, "methods")
        for model, method in ad.METHODS.items():
            # Урезанные копии существуют только в памяти, исходные описи не меняются
            only = {signal: {method: records[signal][method]}}
            prefix = {s: records[s] for s in dates[:pos+1]}
            item = ad.forecast_at(year, signal, model, only, root)
            ad.check(item == ad.forecast_at(year, signal, model, prefix, root)
                     == ad.forecast_at(year, signal, model, records, root), signal, "isolation")
            doc = item["forecast"]
            matrices = kernel.task.forecast((model, signal), doc, item["matrix_sha256"])
            meta = dict(year=year, signal=signal, method=method)
            by_mode = {}
            for mode in MODES:
                data = matrices[mode]["rows"]
                actual = ad.digest(struct.pack("<960d", *(x for row in data for x in row)))
                ref = item["matrix_sha256"][mode]
                ad.check(actual == ref, signal, "binary64 SHA-256")
                key = dict(**meta, mode=mode)
                out["matrices"].append(dict(**key, model=model, slot=window["slot"],
                                            next_session=window["next_session"], replaced=window["replaced"],
                                            last_train_exit=doc["last_train_exit"], expected=ref, sha256=actual,
                                            matched=True, isolated=True, later_signals=11-pos))
                grid = pair_grid(key, doc["ids"], data)
                best = peak(grid)
                by_mode[mode] = best
                out["leaders"].append(best)
                out["pairs"].extend({k: r[k] for k in PAIR_FIELDS} for r in grid)
                gap = max(grid, key=lambda r: r["gap_bp"])
                out["ranges"].append(dict(**gap, peak_exact=str(gap["peak_bp"])))
            out["changes"].append(compare(year, signal, method, by_mode))


def static(root) -> dict:
    windows = ad.schedule(root)
    kernel = ad.program(root).kernel
    out = {k: [] for k in ("pairs", "leaders", "changes", "matrices", "ranges", "groups")}
    for year in ad.YEARS:
        scan_year(root, year, windows, kernel, out)
        for method in ad.METHODS.values():
            dates = [r for r in out["changes"] if r["year"] == year and r["method"] == method]
            ad.check(len(dates) == 12, year, "denominator")
            changes = sum(r["changed_pair"] for r in dates)
            for mode in MODES:
                leaders = [r for r in out["leaders"] if (r["year"], r["method"], r["mode"]) ==
                           (year, method, mode)]
                best = max(leaders, key=lambda r: r["peak_bp"])
                out["groups"].append(dict(**best, signals=len(dates), changed_pair=changes,
                                          changed_share=Q(changes, len(dates)),
                                          changed_row=sum(r["changed_row"] for r in dates)))
    ad.check(len(out["pairs"]) == 24*2*2*240, "pairs", "count")
    return out


def display(value):
    return format(value, ".20f") if isinstance(value, Q) else value


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: display(v) for k, v in row.items()})


def emit(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False,
                               default=display)+"\n", encoding="utf-8", newline="\n")


def summarize(out: dict[str, list[dict]]) -> dict:
    diffs = out["changes"]
    largest = max(diffs, key=lambda x: abs(x["once_minus_separate_bp"]))
    ranking = max((r for r in out["ranges"] if r["mode"] == "separate"), key=lambda r: r["gap_bp"])
    ties = {}
    for year in ad.YEARS:
        for method in ad.METHODS.values():
            group = [r for r in out["leaders"] if (r["year"], r["method"], r["mode"]) ==
                     (year, method, "separate")]
            ties[year+"/"+method] = sum(r["ties"] > 2 for r in group)
    return dict(analysis="US_TRANSFER_GATE_2", role="astra", input_commit=BASE, input_manifest_sha256=ad.INVENTORY,
                static_scope="US_DEVELOPMENT_FIXED_BASKET", starts=list(ad.YEARS),
                signals=24, signals_per_start=12, methods=ad.METHODS, arithmetic=list(MODES),
                original_weight="1/20", cash="1/5", transfer="1/100", scenarios=60,
                unit="bp per forecast interval", pairs_per_matrix=240, pair_peaks=len(out["pairs"]),
                matrices=len(out["matrices"]), matches=sum(r["matched"] for r in out["matrices"]),
                isolated_snapshots=len(diffs), largest=max(out["leaders"], key=lambda r: r["peak_bp"]),
                max_abs_peak_change_bp=abs(largest["once_minus_separate_bp"]),
                largest_arithmetic_change=largest, changed_pairs=sum(r["changed_pair"] for r in diffs),
                changed_rows=sum(r["changed_row"] for r in diffs), groups=out["groups"],
                multiple_unordered_maxima_separate=ties, ranking_example=ranking,
                correction="2021-08-31", historical_availability="UNKNOWN", actual_position="UNKNOWN",
                market_experiment="NOT_GRANTED", market_stage=0, optimizer_calls=0, orders=0)


def main(root, dest):
    import report
    import teaching

    ad.check(not dest.exists() or (dest.is_dir() and not any(dest.iterdir())), "output", "not empty")
    bindings.verify(root)
    out = static(root)
    summary = summarize(out)
    examples, stages, refusals = teaching.demonstrate(root)
    loaded = [n for n in sys.modules if n.startswith("_r66_astra_") and n.endswith(".search")]
    ad.check(not loaded, "program", "search imported")
    teaching_stats = dict(label="SYNTHETIC", examples=len(examples), isolated=sum(r["isolated"] for r in stages),
                          unique_plans=len({r["plan_sha256"] for r in stages}),
                          no_evidence=sum(r["verify"] == "STOP" for r in stages),
                          refusals={k: sum(p["status"] == k for p in refusals) for k in ("STOP", "UNKNOWN")},
                          search_imports=len(loaded), commands=0, evidence="UNKNOWN")
    text, svg = report.section(summary, teaching_stats), report.figure(out["leaders"])
    dest.mkdir(parents=True, exist_ok=True)
    for name, rows in out.items():
        table(dest/f"{name}.csv", rows)
    table(dest/"synthetic_stages.csv", stages)
    emit(dest/"summary.json", summary)
    emit(dest/"synthetic_summary.json", teaching_stats)
    emit(dest/"synthetic_refusals.json", refusals)
    (dest/"examples.json").write_text("[\n"+",\n".join(
        json.dumps(r, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
        for r in examples)+"\n]\n", encoding="utf-8", newline="\n")
    for name, doc in (("section.md", text), ("figure.svg", svg)):
        (dest/name).write_text(doc.rstrip()+"\n", encoding="utf-8", newline="\n")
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
