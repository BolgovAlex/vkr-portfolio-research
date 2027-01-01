"""Фиксация доступного префикса, проверка времени и исходной сетки R201"""

import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r207 import feed as f
from r207.feed import require


def before():
    raw = json.loads((f.HERE.parents[2] / f.INPUTS[0]).read_text(encoding="utf-8"))
    signals = {
        s["signal_id"]: {
            k: s[k]
            for k in (
                "signal_id",
                "symbol",
                "side",
                "signal_ns",
                "d",
                "mid2",
                "p0",
                "safe",
            )
        }
        for s in raw
    }
    require(len(signals) == len(raw) == 72, "сигналы")
    require(
        all(
            sum(s["symbol"] == m and s["side"] == d for s in signals.values()) == 12
            for m in f.SYMBOLS
            for d in ("BUY", "SELL")
        ),
        "бумаги и стороны",
    )
    for s in signals.values():
        d = s["d"]
        require(
            d == (1 if s["side"] == "BUY" else -1) and d * (s["safe"] - s["p0"]) >= 0,
            "сторона",
        )
        for price in (s["safe"], s["p0"]):
            require(
                10000 * d * (2 * price - s["mid2"]) + 2 * f.FEE * price
                <= f.BUDGET * s["mid2"],
                "предел цены",
            )
        for mode in f.MODES:
            f.plan(s, mode)
    return signals


def build():
    signals = before()
    groups = {k: {delay: {} for delay in f.DELAYS} for k in signals}
    for row in f.old.cases():
        groups[row["signal_id"]][row["delay_ms"]][row["shares"]] = row
    index = {}
    for k, s in signals.items():
        rows = []
        for delay, subset in groups[k].items():
            require(sorted(subset) == list(f.old.SIZES), "сетка")
            cap = subset[f.LIMIT]
            for n, x in subset.items():
                bounds = f.quantity(n, cap)
                require(
                    all(x[field] == v for field, v in bounds.items()),
                    "префикс исходной сетки",
                )
            rows.append(cap)
        f.combine(f.plan(s, "Q2000"), rows)
        index[k] = [x["id"] for x in rows]
    marks = f.marks()
    require(marks.keys() == signals.keys(), "оценки")
    times = {
        (s["symbol"], s["side"], s["signal_ns"]): s["mid2"] for s in signals.values()
    }
    require(sum(v is None for v in marks.values()) == 6, "последний момент")
    for k, s in signals.items():
        require(
            marks[k]
            == times.get((s["symbol"], s["side"], s["signal_ns"] + f.old.HALF_HOUR_NS)),
            "порядок оценок",
        )
    return dict(signals=signals, index=index)


if __name__ == "__main__":
    opt = argparse.ArgumentParser(description=__doc__)
    opt.add_argument("--write", action="store_true")
    write = opt.parse_args().write
    for name, obj in build().items():
        raw = (
            json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        ).encode()
        target = f.HERE / "shared" / (name + ".json")
        if write:
            target.write_bytes(raw)
        else:
            require(target.read_bytes() == raw, "версия " + name)
    print("MATCH R207 signal / arrival / next mark")
