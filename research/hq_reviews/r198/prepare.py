"""Одна подготовка из девяти закрытий TEST с сохраненными ответами"""

import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r185 import feed as previous
from r198 import feed as f


def build():
    cases = {}
    for m in f.MODELS:
        for mode in f.MODES:
            key = f"{m}/{mode}"
            state = previous.closed(m, mode)
            data = f.extract(state)
            closed = state["close"]["result"]
            f.require(
                closed["residual"] == 0
                and f.positions(data, "DONE") == closed["book"]["old"],
                "остаток",
            )
            for side, orders in (
                ("sales", previous.choice(state)["ticket"]["sells"]),
                ("buys", state["sales"]["guard"]["buys"]),
            ):
                f.exact(state[side][side], orders)
                f.require(
                    all(
                        line["qty"] != 0
                        or line == dict(qty=0, price=None, net=0, fee=0)
                        for line in state[side][side].values()
                    ),
                    "отказ",
                )
            cases[key] = data
    return (
        json.dumps(cases, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    output = build()
    if args.write:
        with f.FILE.open("xb") as file:
            file.write(output)
    f.require(f.FILE.read_bytes() == output, "общий вход")
    print("calendar TEST nine closed paths 72-73")
