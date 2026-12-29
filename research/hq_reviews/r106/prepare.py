"""Опубликовать ширину ценовой истории и только известные при подаче поля TEST"""

import csv
import gzip
import hashlib
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
PREV = HERE.parent / "r105"
KEYS = ["model", "step", "key", "old", "mark", "sent", "limit", "active"]
META = ["model", "step", "nav", "opening", "reserve", "old80", "old10"]


def need(condition, message):
    if not condition:
        raise ValueError("STOP " + message)


def read(path):
    with (gzip.open if path.suffix == ".gz" else open)(
        path, "rt", encoding="utf-8", newline=""
    ) as f:
        return list(csv.DictReader(f))


def emit(path, rows):
    with path.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def coverage(base, counts):
    rows = []
    for i, (before, after) in enumerate(zip(base, counts, strict=True)):
        stamp = before["signal"]
        need(
            stamp == after["signal"]
            and before["return_month"] == f"{1972 + i // 12:04}-{1 + i % 12:02}",
            stamp,
        )
        r = before | after
        n = {
            k: int(v)
            for k, v in r.items()
            if k not in ("signal", "return_month") and v != ""
        }
        p, x = n["p"], n["x60"]
        need(
            min(n.values()) >= 0 and n["single"] <= x <= p <= n["members"], stamp + " P"
        )
        need(
            x + n["one_gap"] + n["many_gaps"] == p
            and n["gap_sessions"] >= n["one_gap"] + 2 * n["many_gaps"],
            stamp + " gaps",
        )
        need(
            253 <= n["tail_min"]
            and n["tail_min"] * p <= n["tail_sum"] <= n["days"] * p,
            stamp + " days",
        )
        need(
            all(
                (k in n) == (i >= 38)
                for k in (
                    "h60",
                    "continuous",
                    "extra",
                    "extra_prior_spell",
                    "extra_one_source",
                    "extra_both",
                )
            ),
            stamp + " missing",
        )
        if i >= 38:
            e = n["extra"]
            repeated, single, both = (
                n["extra_prior_spell"],
                n["extra_one_source"],
                n["extra_both"],
            )
            need(
                x == n["h60"] + e and n["h60"] <= n["continuous"] <= p - e,
                stamp + " H60",
            )
            need(
                both <= min(repeated, single)
                and repeated + single - both <= e
                and single <= n["single"] <= single + n["h60"],
                stamp + " extra",
            )
        rows.append(r)
    return rows


def transitions(rows, flows):
    result = []
    for a, b, r in zip(rows[:-1], rows[1:], flows, strict=True):
        stamp = a["signal"]
        parts = [
            int(r[k]) for k in ("retained", "exits", "lost_p", "lost_x", "arrivals")
        ]
        need(
            r["signal"] == stamp
            and min(parts) >= 0
            and sum(parts[:4]) == int(a["x60"])
            and parts[0] + parts[-1] == int(b["x60"]),
            stamp + " change",
        )
        result.append({"signal": stamp, "next_signal": b["signal"], **r})
    return result


def packages(ledger, details):
    def group(r):
        return r["model"], int(r["step"])

    lines = defaultdict(list)
    for r in details:
        if r["mode"] == "NEXT":
            lines[group(r)].append({k: r[k] for k in KEYS})
    meta, output = [], []
    seen = set()
    for r in ledger:
        if r["mode"] != "NEXT":
            continue
        model, t = group(r)
        label = f"{model}/{t}"
        need((model, t) not in seen, label + " repeat")
        seen.add((model, t))
        rows = lines.pop((model, t), [])
        need(rows and len({s["key"] for s in rows}) == len(rows), label + " keys")
        stock = []
        reserve = 0
        for line in rows:
            old, mark, sent = map(int, (line["old"], line["mark"], line["sent"]))
            need(
                old >= 0
                and mark > 0
                and sent >= -old
                and line["active"] in ("0", "1")
                and (sent <= 0 or line["active"] == "1"),
                label + " order",
            )
            stock.append(old * mark * 10000)
            expected = mark + (1 if sent > 0 else -1) * (mark // 1000)
            need(line["limit"] == (str(expected) if sent else ""), label + " limit")
            reserve += max(0, sent) * expected * 10003
        nav, opening = int(r["nav"]), int(r["opening"])
        need(
            reserve == int(r["reserve"]) <= opening and nav == opening + sum(stock),
            label + " balance",
        )
        need(
            8 * nav - 10 * sum(stock) == int(r["old80"])
            and nav - 10 * max(stock) == int(r["old10"]),
            label + " exposure",
        )
        meta.append({k: r[k] for k in META})
        output.extend(rows)
    need(not lines, "unknown decision")
    return meta, output


def main(dest):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        sha, path = line.split("  ")
        need(
            hashlib.sha256((HERE.parents[2] / path).read_bytes()).hexdigest() == sha,
            path,
        )
    history = coverage(
        read(PREV / "shared/funnel.csv"), read(HERE / "reference/counts.csv")
    )
    flow = transitions(history, read(HERE / "reference/changes.csv"))
    folder = PREV / "acceptance/output"
    meta, orders = packages(read(folder / "ledger.csv"), read(folder / "orders.csv.gz"))
    need(
        len(history) == 600
        and {(r["model"], int(r["step"])) for r in meta}
        == {(m, t) for m in "HBM" for t in range(600)},
        "coverage",
    )
    dest.mkdir()
    for name, data in [
        ("coverage", history),
        ("transitions", flow),
        ("packages", meta),
        ("signals", orders),
    ]:
        emit(dest / (name + ".csv"), data)
        print(name, len(data))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
