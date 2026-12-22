"""Поставщик отдельных тестовых пакетов по формату make_packet штаба"""
import json

from . import kelly
from .kelly import METHOD, R28, ROLE, PinnedPacket, digest, intake, pinned, records, require


def check_inputs(root):
    raw = pinned(root, R28 / "inputs.json")
    spec = json.loads((root / ROLE / "inputs.json").read_bytes())
    for name, role in spec["roles"].items():
        require(json.loads(raw)["roles"][name] == role, name, "source", "R27 tree")
    pins = spec["sha256"]
    handoff = pinned(root, R28 / "inputs/handoff.sha256")
    authority = {name: sha for sha, name in (line.split() for line in handoff.decode().splitlines())}
    for r in records(pinned(root, R28 / "inputs/kit.csv")):
        name, sha = r["path"], r["sha256"]
        require(authority.setdefault(name, sha) == sha, name, "source", "inconsistent kit")
    for name, sha in pins.items():
        require(sha == authority.get(name, sha), name, "source", "conflicting hash")
        pinned(root, name)
    return spec


def fixtures(source):
    raw = pinned(source.root, R28 / "inputs/fixtures.csv")
    inputs = {}
    for r in records(raw):
        if r["model"] not in METHOD:
            continue
        key = r["model"], r["signal"]
        require(key not in inputs and r["scope"] == "SYNTHETIC_ISOLATED", key, "fixture", "scope or duplicate")
        inputs[key] = dict(state={k: r[k] for k in intake.STATE},
                           positions=[{k: r[k] for k in intake.HELD[:-1]}],
                           complete=r["complete"] == "1", inventory_sha256=r["inventory_sha256"])
    require(set(inputs) == {(m, t) for m in METHOD for t in source.catalog.calendar if t not in intake.SHORT},
            "fixtures", "source", "H/B coverage")
    return inputs


def issue(source, case):
    state = case["state"]
    key = state["model"], state["signal"]
    obj = kelly.account(source, state, case["positions"], case["complete"])
    files = {"state.csv": intake.table([obj.state], intake.STATE),
             "holdings.csv": intake.table(obj.holdings, intake.HELD),
             "marks.csv": intake.table(obj.marks, intake.MARKS)}
    forecast = source.catalog.forecast(*key)
    inv = dict(model=key[0], signal=key[1], complete=case["complete"],
               hashes={k: digest(v) for k, v in {**forecast.files, **files}.items()})
    return PinnedPacket(source.catalog.bind(forecast, files, inv), intake.encode(inv), case["inventory_sha256"])
