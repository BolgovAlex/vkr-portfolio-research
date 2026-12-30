"""План и отдельное применение исхода. Только вымышленная модель TEST."""

import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent


def module(name, file):
    spec = importlib.util.spec_from_file_location(name, file)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


learn = module("learn113", HERE / "learn.py")
stage = module("stage109", HERE.parent / "r109/stage.py")
tape = stage.base.tape


def add_signal(history, t):
    sig = tape.signal(t)
    history.add(sig["step"], sig["active"], sig["marks"])


def forecast(t):
    learn.need(type(t) is int and 72 <= t <= 599, "step")
    history = learn.Rolling()
    for s in range(t + 1):
        add_signal(history, s)
    return history.forecast()


def plan(state, signal, model):
    """Готовит билет и условие подтверждения без получения исхода."""
    learn.need(
        isinstance(state, dict)
        and set(state) == {"step", "cash", "old", "marks", "claims"},
        "state",
    )
    learn.need(
        isinstance(state["claims"], dict)
        and all(
            isinstance(k, str) and k.startswith(f"{signal['step'] - 1:03d}/")
            for k in state["claims"]
        ),
        "claim origin",
    )
    ticket = stage.base.plan(state, signal, model, "NEXT")
    return ticket, stage.conditions(ticket, "1")


def apply(state, signal, decision, later):
    ticket, condition = decision
    learn.need(
        ticket["step"] == later["step"] == signal["step"] == state["step"] + 1, "step"
    )
    learn.need(
        ticket["old"] == state["old"]
        and ticket["opening"] == state["cash"] + sum(state["claims"].values()),
        "state changed",
    )
    result = stage.execute(ticket, condition, later, {})
    row, orders = stage.gather(state, signal, ticket, condition, later, result, "1")
    return result[0], row, orders
