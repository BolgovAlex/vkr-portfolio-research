"""Статическая оценка на опубликованных сценариях, CPython 3.13"""

import csv
from fractions import Fraction as Q
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

from adapter import METHODS, MODES, ENTRY, Issue, decode, levels, log_bp, process, total
from attribution import check_sum, example, extremes, leading, paired

BASE = "2e694e492278696b17703e91caca26b151fa272e"
INVENTORY = "c78d3b75037cd6344f9b278ecc5efd1fab7ce69c2a1149f093177132bee714b2"
ROOT = Path("research/hq_reviews")
SOURCE = ROOT / "r58/results/astra/output"
RANKS = ROOT / "r25/results/astra/intervals.csv"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(root):
    inventory = HERE / "inputs.sha256"
    if sha(inventory) != INVENTORY:
        raise Issue("inputs.sha256", "MANIFEST_DIGEST")
    for line in inventory.read_text().splitlines():
        digest, key = line.split("  ")
        if not (root / key).is_file():
            raise Issue(key, "MISSING", "UNKNOWN")
        if sha(root / key) != digest:
            raise Issue(key, "SHA256")
    with (root / ROOT / "r58/inputs/manifest.csv").open() as f:
        matches = [r["sha256"] for r in csv.DictReader(f) if r["path"] == str(RANKS)]
    if matches != [sha(root / RANKS)]:
        raise Issue(str(RANKS), "SCENARIO_BINDING")


def groups(path):
    result = {}
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            result.setdefault(row["signal"], []).append(row)
    return result


def confirm(ranks, matrix, key):
    """Каждый столбец обязан строго возрастать в порядке опубликованных рангов"""
    for j, column in enumerate(zip(*matrix), 1):
        seq = [int(r[f"rank_{j:02}"]) for r in ranks]
        if sorted(seq) != list(range(1, 61)):
            raise Issue(f"{key}/{j}", "BAD_RANKS")
        values = sorted(zip(seq, column))
        for (rank, a), (_, b) in zip(values, values[1:]):
            if a >= b:
                raise Issue(f"{key}/{j}/rank{rank}", "TIED" if a == b else "RANK_ORDER",
                            "UNKNOWN" if a == b else "STOP")


def inputs(root):
    verify(root)
    params = groups(root / SOURCE / "summary.csv")
    panel = groups(root / ROOT / "r64/panel/signals.csv")
    calendar = groups(root / RANKS)
    if len(params) != 12 or not params.keys() == panel.keys() == calendar.keys():
        raise Issue("signals", "DATE_SET")
    for signal, rows in params.items():
        ids = [r["security_id"] for r in panel[signal]]
        if [int(r["ordinal"]) for r in panel[signal]] != list(range(1, 17)):
            raise Issue(signal, "ORDINAL")
        ranks = calendar[signal]
        if len(ranks) != 60 or len({r["origin"] for r in ranks}) != 60:
            raise Issue(signal, "SCENARIOS")
        for i, row in enumerate(ranks, 1):
            if not (row["scenario"] == str(i) and row["weight"] == "1/60"
                    and row["origin"] < row["entry"] < row["exit"] <= signal
                    and row["ordered"] == row["complete"] == "1" and row["status"] == "PASS"):
                raise Issue(f"{signal}/{i}", "INTERVAL")
        cases = {}
        for r in rows:
            mode, method = r["interp"], r["method"]
            name = f"matrices/{signal}_{method}_{mode}.csv"
            if (r["file"] != name or r["rows"] != "60" or r["columns"] != "16"
                    or r["weight"] != "1/60" or sha(root / SOURCE / name) != r["file_sha256"]
                    or (r["training_start"], r["training_end"], r["last_train_exit"]) !=
                    (ranks[0]["origin"], ranks[-1]["origin"], ranks[-1]["exit"])):
                raise Issue(name, "SUMMARY")
            with (root / SOURCE / name).open(newline="") as f:
                columns, *data = csv.reader(f)
            if columns != ids:
                raise Issue(name, "COLUMN_ORDER")
            req = dict(signal=signal, method=method, interp=mode, ids=ids, matrix=data)
            data_pair = decode(req)
            confirm(ranks, data_pair[0], name)
            cases[method, mode] = (req, data_pair)
        if len(rows) != 4 or set(cases) != {(k, v) for k in METHODS for v in MODES}:
            raise Issue(signal, "CASE_SET")
        yield signal, ids, ranks, cases


def fields(effects, prefix=""):
    result = {}
    for k, v in effects.items():
        result[prefix + k + "_bp"] = v.show()
        result[prefix + k + "_sign"] = v.sign()
    return result


def reversal(effects):
    signs = {effects[k].sign() for k in ("mean", "growth")}
    if "UNKNOWN" in signs or "0" in signs:
        return "UNKNOWN"
    return "YES" if signs == {"+", "-"} else "NO"


def stable(v, others):
    if v.sign() == "UNKNOWN" or any(o.sign() == "UNKNOWN" for o in others):
        return "UNKNOWN"
    return "YES" if all(o.sign() == v.sign() for o in others) else "NO"


def key_of(ids, j):
    return ids[j] if j is not None else "UNKNOWN"


def one_mode(signal, mode, ids, ranks, cases, tables):
    key = dict(signal=signal, interp=mode)
    estimates, data = [], []
    for method in METHODS:
        req, parsed = cases[method, mode]
        reply = process(req)
        metrics = levels(parsed[1])
        if reply["status"] != "OK" or any(reply[k + "_bp"] != v.show() for k, v in metrics.items()):
            raise Issue(signal, "PROCESS")
        estimates.append(metrics)
        tables["levels"].append(dict(**key, method=method, **fields(metrics)))
        data.append(parsed)
    full, *drops = paired(*data)
    effects, parts, mean_parts = full
    if mean_parts is None:
        raise Issue(signal, "MISSING_MEAN_ATTRIBUTION")
    for metric, delta in effects.items():
        check_sum(estimates[1][metric], [estimates[0][metric], delta])
    drag_parts = [m.minus(g) for m, g in zip(mean_parts, parts)]
    check_sum(effects["drag"], drag_parts)
    winner = leading(parts)
    winners = [leading(d[1]) for d in drops]
    for r, (result, sub, _), j in zip(ranks, drops, winners, strict=True):
        i = int(r["scenario"]) - 1
        row_gap = log_bp(data[1][1][i] / data[0][1][i])
        check_sum(effects["growth"].scale(60), [row_gap, result["growth"].scale(59)])
        tables["omit"].append(dict(**key, scenario=r["scenario"], origin=r["origin"],
                                   entry=r["entry"], exit=r["exit"], row_growth_gap_bp=row_gap.show(),
                                   **fields(result),
                                   reversal=reversal(result), top=key_of(ids, j),
                                   top_bp=sub[j].show() if j is not None else "UNKNOWN"))
    summary = dict(**key, **fields(effects), reversal=reversal(effects),
                   top=key_of(ids, winner), top_bp=parts[winner].show() if winner is not None else "UNKNOWN",
                   top_kept=sum(w == winner and w is not None for w in winners))
    for k, v in effects.items():
        subset = [d[0][k] for d in drops]
        lo, hi = extremes(subset)
        summary.update({f"{k}_min_bp": lo.show(), f"{k}_max_bp": hi.show(),
                        f"{k}_stable": stable(v, subset)})
    tables["pairs"].append(summary)
    for j, sid in enumerate(ids):
        values = [d[1][j] for d in drops]
        lo, hi = extremes(values)
        c = dict(mean=mean_parts[j], drag=drag_parts[j], growth=parts[j])
        tables["assets"].append(dict(**key, security_id=sid, **fields(c),
                                     min_bp=lo.show(), max_bp=hi.show(),
                                     sign_stable=stable(parts[j], values), times_top=winners.count(j)))
    return full, drops


def analyze(root):
    tables = {k: [] for k in ("levels", "pairs", "omit", "assets", "interpolation")}
    tables["counterexample"] = example()
    magnitudes = {}
    for signal, ids, ranks, cases in inputs(root):
        (first, left), (second, right) = [one_mode(signal, mode, ids, ranks, cases, tables) for mode in MODES]
        change = {k: v.minus(first[0][k]) for k, v in second[0].items()}
        changes = [v.minus(u).absolute() for u, v in zip(first[1], second[1])]
        omissions = [b[0]["growth"].minus(a[0]["growth"]).absolute() for a, b in zip(left, right)]
        tables["interpolation"].append(dict(
            signal=signal, **fields(change, "once_minus_separate_"),
            max_asset_change_bp=extremes(changes)[1].show(),
            max_omit_change_bp=extremes(omissions)[1].show(),
            asset_signs_same=sum(stable(x, [y]) == "YES" for x, y in zip(first[1], second[1])),
            omit_top_same=sum(leading(a[1]) == leading(b[1]) is not None for a, b in zip(left, right))))
        for mode, result in zip(MODES, (first, second)):
            for sid, v in zip(ids, result[1]):
                magnitudes.setdefault((mode, sid), []).append(v.absolute())
    tables["influence"] = [
        dict(interp=mode, security_id=sid, dates=len(values),
             mean_abs_active_bp=total(values).scale(Q(1, len(values))).show(),
             mean_abs_12_bp=total(values).scale(Q(1, 12)).show(),
             peak_abs_bp=extremes(values)[1].show())
        for (mode, sid), values in sorted(magnitudes.items())]
    return tables


def save(out, summary):
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    files = sorted(f for f in out.iterdir() if f.is_file())
    (out / "sha256.txt").write_text("".join(f"{sha(f)}  {f.name}\n" for f in files))


def main(root, out):
    from report import figure, overview, section

    out.mkdir(parents=True, exist_ok=False)
    summary = dict(base=BASE, inventory_sha256=INVENTORY, version="1.0", scope="US_STATIC_FORECAST_ONLY",
                   annual_path="STOP", release_at_utc="UNKNOWN", actual_return="UNKNOWN",
                   execution="NOT_RUN", annual_comparison="UNKNOWN",
                   fee_bp=ENTRY.show(), cash_bp=dict(mean="0", growth="0", drag="0"))
    try:
        tables = analyze(root)
        stats = overview(tables)
        chapter = section(tables, stats)
        chart = figure([r for r in tables["pairs"] if r["interp"] == "separate"])
    except Issue as e:
        save(out, summary | e.reply)
        return 1
    except ArithmeticError as e:
        code = str(e)
        save(out, dict(summary, status="UNKNOWN" if code == "PRECISION_UNKNOWN" else "STOP",
                       issues=[dict(key="decomposition", reason=code)]))
        return 1
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "figure.svg").write_text(chart)
    (out / "section.md").write_text(chapter)
    save(out, dict(summary, **stats, status="OK", issues=[]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
