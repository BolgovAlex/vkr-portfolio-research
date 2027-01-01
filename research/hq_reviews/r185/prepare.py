"""Материализация девяти известных вариантов для объяснения учебного портфеля"""

import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r185 import feed
from r184.acceptance import app


def step(state, mode):
    req = app.template(state)
    req["data"] = (
        app.simulate(app.requested(state), mode) if mode else feed.source.closing()
    )
    return app.advance(state, req)


def build():
    with (HERE.parent / feed.INPUTS[-1]).open(newline="", encoding="utf-8") as file:
        reference = {(r["model"], r["sales_mode"]): r for r in csv.DictReader(file)}
    base = app.analyze(feed.source.initial())
    packets = {name: {m: {} for m in feed.MODELS} for name in app.STAGES}
    packets["plan"] = {k: v for k, v in base.items() if k != "book"}
    for m in feed.MODELS:
        first = app.begin(base, m)
        for mode in feed.MODES:
            sales = step(first, mode)
            buys = step(sales, "full")
            closed = step(buys, None)
            end = closed["close"]["result"]
            ref = reference.pop((m, mode))
            feed.require(
                (end["nav"], end["book"]["cash"], end["residual"])
                == (int(ref["nav"]), int(ref["cash"]), 0),
                "счет R184",
            )
            for key in app.STAGES:
                packets[key][m][mode] = closed[key]
            del end["book"]["history"]
    feed.require(not reference, "лишние решения")
    return packets


if __name__ == "__main__":
    feed.require(sys.argv[1:] in ([], ["--write"]), "режим")
    for key, packet in build().items():
        target = HERE / "shared" / (key + ".json")
        content = (
            json.dumps(packet, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        ).encode()
        if sys.argv[1:]:
            with target.open("xb") as file:
                file.write(content)
        else:
            feed.require(content == target.read_bytes(), "версия TEST")
    print("coverage 3 policies, 9 precomputed outcomes")
