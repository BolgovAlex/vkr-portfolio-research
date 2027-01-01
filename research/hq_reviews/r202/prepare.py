"""Подготовка панелей по единственной сессии из R201"""

import argparse, csv, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r201 import feed as old
from r202 import feed as f


def blocks(rows):
    parts = []
    last_n = last_ticks = 0
    for row in rows:
        n, total = row["n"], row["ticks"]
        if n > last_n:
            parts.append((n - last_n, total - last_ticks))
        else:
            f.require((n, total) == (last_n, last_ticks), "вложенность")
        last_n, last_ticks = n, total
    lower = 1
    out = []
    for i, (m, total) in enumerate(parts):
        if i + 1 < len(parts):
            size, s = parts[i + 1]
            upper = s // size
        else:
            upper = rows[-1]["width"] - int(rows[-1]["tail"])
        f.require(lower * m <= total <= upper * m, "цены")
        out.append([m, total, lower, upper])
        lower = (total + m - 1) // m
    return out


def execution():
    with (f.HERE.parents[2] / f.INPUTS[-1]).open(newline="", encoding="utf-8") as file:
        csv_rows = list(csv.DictReader(file))
    index = {r["id"]: r for r in csv_rows}
    f.require(len(csv_rows) == len(index) == 864, "результаты R201")
    panel = []
    for _, rows in old.groups():
        parts = blocks(rows)
        for c in rows:
            r = index.pop(c["id"])
            f.require(
                all(
                    str(c[k]) == r[k]
                    for k in (
                        "side",
                        "signal_id",
                        "shares",
                        "delay_ms",
                        "q0",
                        "q10",
                        "p0",
                        "p10",
                    )
                )
                and c["safe"] == int(r["safe_cents"]),
                "связь R201",
            )
            for key in (
                "lo",
                "visible_hi",
                "hi",
                "amount_lo_micros",
                "amount_hi_micros",
            ):
                c[key] = int(r[key])
            f.require(r["tail_possible"] in ("True", "False"), "доступность хвоста")
            c["edge"] = int(r["edge"]) if r["edge"] else None
            c["tail_possible"] = r["tail_possible"] == "True"
            f.require(
                c["q0"] <= c["lo"] <= c["visible_hi"] <= c["q10"] <= c["shares"]
                and c["hi"] == (c["q_hi"] if c["tail_possible"] else c["visible_hi"]),
                "границы",
            )
            c["blocks"] = []
            count = 0
            for part in parts:
                if count == c["n"]:
                    break
                c["blocks"].append(part)
                count += part[0]
            f.require(
                count == c["n"] and sum(t[1] for t in c["blocks"]) == c["ticks"],
                "префикс",
            )
            panel.append(c)
    f.require(not index, "неиспользованные строки")
    return panel


def next_marks():
    signals = old.signals()
    index = {(s["symbol"], s["side"], s["signal_ns"]): s["mid2"] for s in signals}
    f.require(len(index) == len(signals) == 72, "повтор сигнала")
    result = {}
    for s in signals:
        t = s["signal_ns"]
        key = s["symbol"], s["side"]
        f.require(
            t in range(36000 * 10**9, 55801 * 10**9, f.HALF_HOUR_NS), "время сигнала"
        )
        f.require(
            index[s["symbol"], "BUY", t] == index[s["symbol"], "SELL", t], "середина"
        )
        result[s["signal_id"]] = index.get((*key, t + f.HALF_HOUR_NS))
        f.require(
            (result[s["signal_id"]] is None) == (t == 55800 * 10**9), "порядок времени"
        )
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    for name, value in (("execution", execution()), ("marks", next_marks())):
        blob = (
            json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            + "\n"
        ).encode()
        out = f.HERE / "shared" / (name + ".json")
        if args.write:
            with out.open("xb") as file:
                file.write(blob)
        else:
            f.require(blob == out.read_bytes(), "повтор " + name)
    print("MATCH R202 panels")
