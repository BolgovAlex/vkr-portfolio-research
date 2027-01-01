"""Из исходных сводок сохраняются только две цены, количества и суммы"""

from pathlib import Path
import json, sys, argparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r187 import feed as previous
from r201 import feed as f


def cents(x):
    f.require(x is not None, "неизвестная сумма", f.UNKNOWN)
    exact = x * 100
    f.require(exact.denominator == 1, "центовая сетка")
    return int(exact)


def build():
    index = {}
    for s in previous.signals():
        mid2 = cents(2 * s["mid_usd"])
        d, cut = f.terms(s["side"], mid2)
        p0, p10 = (cents(s["limits"][o]) for o in (0, 10))
        row = {k: s[k] for k in ("symbol", "signal_id", "side", "signal_ns")}
        row.update(
            d=d,
            mid2=mid2,
            safe=cut,
            p0=p0,
            p10=p10,
            width=d * (p10 - p0),
            cap=d * (cut - p0),
        )
        f.validate_signal(row)
        f.require(row["signal_id"] not in index, "сигнал")
        index[row["signal_id"]] = row
    pairs = []
    for t in previous.tasks():
        key = t["signal"]["signal_id"]
        s = index[key]
        for ms, a, b in zip(f.DELAYS, t["orders"][0], t["orders"][10], strict=True):
            f.require(
                a["delay_ms"] == b["delay_ms"] == ms
                and a["arrival_ns"] == b["arrival_ns"],
                "приход",
            )
            f.require(
                a["shares"] == b["shares"] == t["shares"]
                and a["q_lo"] == a["q_hi"]
                and a["scope"] == "COMPLETE",
                "пара",
            )
            n = b["q_lo"] - a["q_lo"]
            g0, g10 = cents(a["gross_usd"]), cents(b["gross_usd"])
            r = dict(
                id=f"{key}-{t['shares']}-{ms}",
                signal_id=key,
                delay_ms=ms,
                arrival_ns=a["arrival_ns"],
                shares=t["shares"],
                q0=a["q_lo"],
                g0=g0,
                q10=b["q_lo"],
                g10=g10,
                q_hi=b["q_hi"],
                tail=b["scope"] == "VISIBLE_ONLY",
                n=n,
                ticks=s["d"] * (g10 - g0 - n * s["p0"]),
            )
            f.validate(dict(s, **r))
            pairs.append(r)
    f.require(len(index) == 72 and len(pairs) == 864, "число пар")
    return {"signals": list(index.values()), "pairs": pairs}


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    for name, value in build().items():
        payload = (
            json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        ).encode()
        out = f.HERE / "shared" / (name + ".json")
        if args.write:
            with out.open("xb") as file:
                file.write(payload)
        else:
            f.require(out.read_bytes() == payload, "повтор")
    print("MATCH R201 72 signals 864 pairs")
