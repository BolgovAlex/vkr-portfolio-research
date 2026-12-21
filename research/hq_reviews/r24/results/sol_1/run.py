"""Локальные края R24 и запись восстанавливаемых свидетелей"""

import argparse
from collections import defaultdict
import csv
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bounds import MODES, PAIRS, RADII, contribution, control_step, extrema, replay_prices, step_prices, width
from market import ContractError, DATES, MODELS, ZERO_FIELDS, load_tables, session


KEY_FIELDS = ("execution", "security_id", "side")
FILL_FIELDS = ("qty", "filled", "walk_usd", "gross_usd", "fee_usd")
CONTROL_FIELDS = (*KEY_FIELDS, "model", "radius", "mode", "qty", "capacity", *FILL_FIELDS[1:])
LOCAL_FIELDS = (
    *KEY_FIELDS, "pair", "radius", "mode", "qty_h", "qty_b", "qty_m", "max_qty",
    "close_usd", "limit_usd", "u_usd", "lower_bp", "upper_bp",
    "lower_k", "lower_at_close", "lower_tail_usd", "upper_k", "upper_at_close", "upper_tail_usd",
)
WITNESS_FIELDS = (*KEY_FIELDS, "pair", "radius", "mode", "edge", "model", *FILL_FIELDS, "signal_nav_usd")
STOP_FIELDS = ("signal", "key", "status", "reason")


def pool_fields(pool):
    return dict(zip(KEY_FIELDS, pool.key, strict=True))


def fill_fields(fill):
    return {name: getattr(fill, name) for name in FILL_FIELDS}


def controls_for(pool):
    rows = []
    for radius in RADII:
        for mode in MODES:
            step = control_step(pool, radius, mode)
            fills = replay_prices(pool, radius, step_prices(pool, step))
            for model, fill in fills.items():
                if fill.qty:
                    rows.append({
                        **pool_fields(pool), "model": model, "radius": radius, "mode": mode,
                        **fill_fields(fill), "capacity": step.capacity,
                    })
    return rows


def bounds_for(pool, nav):
    local, witnesses = [], []
    for pair in PAIRS:
        for radius in RADII:
            for mode in MODES:
                context = {**pool_fields(pool), "pair": "-".join(pair), "radius": radius, "mode": mode}
                lower, upper = extrema(pool, nav, pair, radius, mode)
                result = {
                    **context, **{f"qty_{m.lower()}": pool.qty[m] for m in MODELS},
                    "max_qty": pool.capacity, "close_usd": pool.close, "limit_usd": pool.limit,
                    "u_usd": width(pool, radius),
                }
                for name, edge in (("lower", lower), ("upper", upper)):
                    step = edge.step
                    fills = replay_prices(pool, radius, step_prices(pool, step))
                    value = contribution(fills, nav, pair)
                    if value != edge.value:
                        raise ContractError((*pool.key, context["pair"], radius, mode, name),
                                            "общий ряд не воспроизвел край")
                    result.update({
                        f"{name}_bp": value, f"{name}_k": step.capacity, f"{name}_at_close": step.at_close,
                        f"{name}_tail_usd": pool.close + pool.direction * step.departure,
                    })
                    witnesses.extend({**context, "edge": name, "model": m, **fill_fields(fills[m]),
                                      "signal_nav_usd": nav[m]} for m in MODELS)
                if result["lower_bp"] > result["upper_bp"]:
                    raise ContractError((*pool.key, context["pair"], radius, mode), "переставлены края")
                local.append(result)
    return local, witnesses


def check_zero_controls(controls, zero_rows):
    fees, spent, counts = defaultdict(F), defaultdict(F), defaultdict(int)
    for row in controls:
        if (row["radius"], row["mode"]) != ("0", "FULL_CAP"):
            continue
        key = row["model"], row["execution"]
        counts[key] += 1
        if row["filled"] != row["qty"] or row["walk_usd"]:
            raise ContractError((key, row["security_id"]), "полный нулевой контроль")
        fees[key] += row["fee_usd"]
        if row["side"] == "BUY":
            spent[key] += row["gross_usd"] + row["fee_usd"]
    for row in zero_rows:
        key = row["model"], row["execution"]
        if (fees[key], spent[key], counts[key]) != (row["computed_fee_usd"], row["spent_usd"], row["orders"]):
            raise ContractError(key, "нулевые строки не сошлись с денежной сверкой")


def calculate(source):
    control, local, witnesses, zero, stops = [], [], [], [], []
    sessions = {}
    try:
        tables = load_tables(source)
    except ContractError as err:
        stops.append({"signal": "", "key": str(err.key), "status": "STOP", "reason": err.reason})
        return control, local, witnesses, zero, stops, sessions
    for signal in DATES:
        try:
            market = session(tables, signal)
            own_control = [row for pool in market.pools for row in controls_for(pool)]
            check_zero_controls(own_control, market.zero_rows)
            own_local, own_witnesses = [], []
            for pool in market.pools:
                bounds, fills = bounds_for(pool, market.nav)
                own_local.extend(bounds)
                own_witnesses.extend(fills)
        except ContractError as err:
            stops.append({"signal": signal, "key": str(err.key), "status": "STOP", "reason": err.reason})
            sessions[signal] = {"status": "STOP"}
            continue
        control.extend(own_control)
        local.extend(own_local)
        witnesses.extend(own_witnesses)
        zero.extend(market.zero_rows)
        sessions[signal] = {"status": "PASS", "keys": len(market.pools), "controls": len(own_control),
                            "local_bounds": len(own_local), "witness_fills": len(own_witnesses)}
    if not stops and (len(control), len(local), len(witnesses), len(zero)) != (670, 960, 5760, 6):
        stops.append({"signal": "", "key": "coverage", "status": "STOP", "reason": "неполные общие размеры"})
    control.sort(key=lambda row: tuple(str(row[field]) for field in CONTROL_FIELDS[:6]))
    return control, local, witnesses, zero, stops, sessions


def write_result(directory, controls, local, witnesses, zero, stops, sessions):
    tables = (
        ("controls.csv", CONTROL_FIELDS, controls), ("local.csv", LOCAL_FIELDS, local),
        ("witness_fills.csv", WITNESS_FIELDS, witnesses), ("zero_control.csv", ZERO_FIELDS, zero),
        ("stops.csv", STOP_FIELDS, stops),
    )
    hashes = {}
    for name, fields, rows in tables:
        file = directory / name
        with file.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        hashes[name] = sha256(file.read_bytes()).hexdigest()
    report = {
        "status": "STOP" if stops else "PASS", "sessions": sessions, "controls": len(controls),
        "local_bounds": len(local), "witness_fills": len(witnesses), "zero_accounts": len(zero),
        "zero_pair_rows": sum(all(row[f"qty_{model.lower()}"] == 0 for model in row["pair"].split("-"))
                              for row in local),
        "scope_unknown": "историческая встречная ликвидность на этих датах не установлена",
        "optimizer_calls": 0, "trading_engine_calls": 0, "output_sha256": hashes,
    }
    (directory / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
                                           encoding="utf-8")
    for row in stops:
        print(f"STOP {row['signal']} {row['key']}: {row['reason']}", file=sys.stderr)
    print(f"{report['status']} Sol 1 {len(controls)} controls, {len(local)} local, {len(witnesses)} witness fills, "
          f"{len(zero)} zero accounts")
    return 1 if stops else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        args.output.mkdir()
        return write_result(args.output, *calculate(args.input))
    except (OSError, ValueError) as err:
        print(f"STOP: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
