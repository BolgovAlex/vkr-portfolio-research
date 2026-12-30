"""Внешняя сверка дневного счета и сохраненной подачи после расчета"""

import csv
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import portfolio as app


def check(ok, where):
    if not ok:
        raise ValueError(f"STOP {where}")


def put(folder, name, rows):
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: "UNKNOWN" if v is None else v for k, v in r.items()} for r in rows)


def mapped(rows, *keys):
    result = {}
    for row in rows:
        k = tuple(row[f] for f in keys)
        check(k not in result, k)
        result[k] = row
    return result


def compare(state, ref, control, lots, batches):
    m, t = state["model"], state["date"]
    key = m, t
    full = state["mode"] == "recorded"
    for attr in (
        "positions",
        "prior_positions",
        "stock_micro",
        "pending_micro",
        "pending_by_date",
        "orders",
    ):
        check(state[attr] == ref[attr], (key, attr))
    for k in ("stock_micro", "pending_micro", "price_micro", "cost_micro", "turnover_micro", "nav_micro"):
        if control[k] and state[k] is not None:
            check(state[k] == int(control[k]), (key, k))
    for k, flag in [("cash", "cash_unknown"), ("rights", "rights_unknown")]:
        if not state[flag]:
            check(state["known_" + k + "_micro"] == int(control[k + "_micro"]), (key, k))
    for name in ("earned_micro", "paid_micro"):
        if full and control[name]:
            check(state["known_" + name] == int(control[name]), (key, name))
    check(state["buy_debit_micro"] <= state["opening_known_cash_micro"], (key, "финансирование"))
    check(state["basis"] is not None, (key, "стоимость акции"))
    check((state["basis"]["status"] == "READY") == (state["nav_micro"] is not None), key)
    if full:
        check(state["nav_micro"] is not None, key)
        for qty, field in (("current", "positions"), ("prior", "prior_positions")):
            check({i: int(v[qty]) for i, v in lots.items() if int(v[qty])} == state[field], (key, qty))
    p = state["packet"]
    check((p is not None) == (key in batches), key)
    if p:
        check(
            p["reserve_micro"] == int(batches[key]["reserve_micro"])
            and p["lines"] == int(batches[key]["lines"]),
            key,
        )
    return {
        "model": m,
        "date": t,
        "mode": state["mode"],
        "positions": len(state["positions"]),
        "known_cash_micro": state["known_cash_micro"],
        "cash_unknown": state["cash_unknown"],
        "pending_micro": state["pending_micro"],
        "known_rights_micro": state["known_rights_micro"],
        "rights_unknown": state["rights_unknown"],
        "stock_micro": state["stock_micro"],
        "nav_micro": state["nav_micro"],
        "basis": state["basis"]["status"],
        "known_opening_after_buys_micro": state["opening_known_cash_micro"] - state["buy_debit_micro"],
        "reserve_micro": p["reserve_micro"] if p else "",
        "known_margin_micro": p["known_margin_micro"] if p else "",
        "coverage": p["coverage"] if p else "",
    }


def run(folder):
    with tempfile.TemporaryDirectory() as folder_tmp:
        result = Path(folder_tmp) / "offsets.csv"
        app.byte_index(app.SHARED, (*app.CLOCK, "patches"), result)
        check(result.read_bytes() == (Path(__file__).parent / "offsets.csv").read_bytes(), "индекс")

    end = "2020-12-30"
    paths = {(m, v): app.history(m, end, v) for m in "HBM" for v in ("recorded", "documented")}
    # В расчет состояния контрольные таблицы не подаются
    controls = mapped(app.read(app.SHARED / "controls.csv"), "model", "date")
    batches = mapped(app.read(app.SHARED / "batches.csv"), "model", "signal")
    lots = {}
    for r in app.read(app.SHARED / "lot_controls.csv"):
        key = r["model"], r["date"]
        book = lots.setdefault(key, {})
        check(r["issue"] not in book, key)
        book[r["issue"]] = r
    rows = []
    for (m, mode), path in paths.items():
        check(len(path) == 253, (m, mode))
        for s, ref in zip(path, paths[m, "recorded"], strict=True):
            key = m, s["date"]
            check(s["date"] == ref["date"], key)
            rows.append(compare(s, ref, controls[key], lots.get(key, {}), batches))
    packets = [r for r in rows if r["coverage"]]
    check(len(controls) == 759 and len(batches) == 36 and len(packets) == 72, "календарь")
    folder.mkdir(parents=True, exist_ok=False)
    put(folder, "daily", rows)
    put(folder, "signals", packets)
    for mode in ("documented", "recorded"):
        state = next(x for x in paths["B", mode] if x["date"] == "2020-11-30")
        (folder / f"B-2020-11-30-{mode}.json").write_text(
            json.dumps(state, default=str, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        check(state == app.history("B", "2020-11-30", mode)[-1], mode)
    for v in ("documented", "recorded"):
        scoped = [r for r in rows if r["mode"] == v]
        print(
            v,
            len(scoped),
            sum(r["nav_micro"] is not None for r in scoped),
            sum(r["coverage"] == "COVERED" for r in scoped),
        )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
