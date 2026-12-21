"""Расчет Astra по одному выпуску подготовленных файлов"""
from pathlib import Path
import argparse
import csv
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from model import FILLS, SYMBOLS, check, digest, read_book, simulate, verify_sources
from report import by_order, common_summary, paired, summarize, thresholds

PUBLIC = ("case_id order_id symbol signal_ns arrival_ns delay_ms side shares offset_bp "
          "signal_row arrival_row signal_age_ps arrival_age_ps status reason l1_status "
          "q_lo q_hi usd bp certain10 possible10").split()
PRIVATE = "case_id l1_lo l1_hi best_usd best_bp ten_usd ten_bp extra_usd extra_bp bp_hi liquidity".split()
GROUP = "side shares delay_ms offset_bp".split()


def save(path, data, columns=None):
    rows = list(data)
    if columns is None:
        columns = list(rows[0])
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(columns)
        for row in rows:
            writer.writerow([int(row[k]) if type(row[k]) is bool else row[k] for k in columns])


def write_json(path, obj):
    path.write_text(json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")


def compute(source, out, symbol=None):
    kit = verify_sources()
    scope = SYMBOLS if not symbol else (symbol,)
    check(source.is_dir() and sorted(p.name for p in source.iterdir()) == sorted(scope), "input", "folders")
    tasks = []
    for spec in kit:
        if spec["symbol"] in scope:
            folder = source/spec["symbol"]
            check(not folder.is_symlink() and sorted(p.name for p in folder.iterdir())
                  == ["orders.csv", "snapshots.jsonl"], spec["symbol"], "files")
            tasks.extend(read_book(folder, spec))
    count = len(scope)
    check(len({o["case_id"] for o, _, _ in tasks}) == len(tasks) == count*864, "input", "case grid")
    check(len({o["order_id"] for o, _, _ in tasks}) == count*288, "input", "order grid")
    rows = sorted([simulate(*task) for task in tasks], key=lambda r: r["case_id"])
    orders = by_order(rows)
    groups = summarize(rows, GROUP)
    per_symbol = summarize(rows, ["symbol"]+GROUP)
    check(len(groups) == 72 and all(g["n"] == count*12 for g in groups), "summary", "coverage")
    check(len(per_symbol) == count*72 and all(g["n"] == 12 for g in per_symbol), "symbols", "coverage")
    save(out/"fills.csv", rows, FILLS)
    save(out/"cases.csv", rows, PUBLIC)
    save(out/"summary.csv", groups)
    save(out/"symbol_summary.csv", per_symbol)
    save(out/"pairs.csv", paired(rows, orders))
    save(out/"common.csv", common_summary(rows, orders))
    save(out/"thresholds.csv", thresholds(rows, orders))
    liquid = [r for r in rows if r["liquidity"]]
    save(out/"liquidity.csv", summarize(liquid, ["symbol", "delay_ms", "liquidity"]))
    private = out/"private"
    private.mkdir()
    save(private/"prices.csv", rows, PRIVATE)
    write_json(out/"manifest.json", dict(
        status="STOP" if symbol else "PASS",
        scope=scope, cases=len(rows), orders=len(orders), groups=len(groups),
        missing_symbols=sorted(set(SYMBOLS)-set(scope)),
        sha256={p.relative_to(out).as_posix(): digest(p) for p in sorted(out.rglob("*.csv"))}))
    print("STOP incomplete" if symbol else "PASS", len(rows), "cases", len(orders), "orders")
    return 2 if symbol else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--symbol", choices=SYMBOLS)
    args = parser.parse_args()
    args.out.mkdir()
    try:
        return compute(args.source, args.out, args.symbol)
    except (OSError, ValueError, TypeError, KeyError, IndexError, csv.Error, ArithmeticError) as err:
        write_json(args.out/"stop.json", dict(status="STOP", reason=str(err)))
        print("STOP", err, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
