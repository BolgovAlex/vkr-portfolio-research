"""Единая сборка трех счетов TEST, один прогноз на шаг."""

import csv
import gzip
import hashlib
import io
import json
import sys
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path

P = Path(__file__).resolve().parent
sys.path.insert(0, str(P))
import engine as e

MODELS = ("H", "B", "M")


@contextmanager
def output(path):
    with (
        path.open("wb") as file,
        gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as stream,
        io.TextIOWrapper(stream, encoding="utf-8", newline="") as text,
    ):
        writer = None

        def add(row):
            nonlocal writer
            if writer is None:
                writer = csv.DictWriter(text, fieldnames=list(row), lineterminator="\n")
                writer.writeheader()
            writer.writerow(row)

        yield add


def validate():
    for line in (P / "inputs.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        e.learn.need(
            hashlib.sha256((P.parents[2] / name).read_bytes()).hexdigest() == sha, name
        )


def records(estimate, actual, write):
    signal, _model, x, h, b = estimate
    t = signal["step"]
    for k in sorted(signal["active"]):
        label = e.learn.change(actual["close"][k], signal["marks"][k])
        write(
            {
                "step": t,
                "key": k,
                "mark": signal["marks"][k],
                "close": actual["close"][k],
                **{f"x{lag}": x[k][lag] for lag in e.learn.LAGS},
                "h_sum": h[k],
                "b": str(b[k]),
                "in_h": int(k in signal["h"]),
                "in_b": int(k in signal["b"]),
                "y": label,
            }
        )


def build(dest):
    validate()
    dest.mkdir()
    history = e.learn.Rolling()
    for t in range(72):
        e.add_signal(history, t)
    states = {
        m: {"step": 71, "cash": 100000000000, "old": {}, "marks": {}, "claims": {}}
        for m in MODELS
    }
    stopped = []
    gates = {m: Counter() for m in MODELS}
    with ExitStack() as stack:
        predict, fit, ledger, orders = (
            stack.enter_context(output(dest / (name + ".csv.gz")))
            for name in ("predict", "fit", "ledger", "orders")
        )
        for t in range(72, 600):
            e.add_signal(history, t)
            estimate = history.forecast()
            signal, (start, trees), _, _, _ = estimate
            for number, (lag, cut, left, a, b) in enumerate(trees, 1):
                fit(
                    {
                        "step": t,
                        "start": str(start),
                        "round": number,
                        "lag": lag,
                        "cut": cut,
                        "left": left,
                        "a": str(a),
                        "b": str(b),
                    }
                )
            plans = {}
            for m, state in states.items():
                try:
                    plans[m] = e.plan(state, signal, m)
                except (ValueError, TypeError, KeyError, ArithmeticError) as err:
                    stopped.append(
                        {"model": m, "step": t, "stage": "plan", "reason": str(err)}
                    )
            later = e.tape.outcome(t)
            records(estimate, later, predict)
            following = {}
            for m, decision in plans.items():
                try:
                    after, row, items = e.apply(states[m], signal, decision, later)
                except (ValueError, TypeError, KeyError, ArithmeticError) as err:
                    stopped.append(
                        {"model": m, "step": t, "stage": "apply", "reason": str(err)}
                    )
                    continue
                following[m] = after
                ledger(row)
                gates[m][row["gate"]] += 1
                for item in items:
                    orders(item)
            states = following
    result = {"gates": gates, "stopped": stopped}
    (dest / "status.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print("TEST", result)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
