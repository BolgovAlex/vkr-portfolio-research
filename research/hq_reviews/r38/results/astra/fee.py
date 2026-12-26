"""Полный множитель при сохранении активных долей и только обязательном выходе"""
import csv
from decimal import Decimal, localcontext
from fractions import Fraction as Q
import io
import json

from .inputs import batch, require
from .proof import binding
from research.hq_reviews.r22.results.astra.common import FEE, U, V


def number(value):
    with localcontext() as ctx:
        ctx.prec = 60
        return format(Decimal(value.numerator)/Decimal(value.denominator), ".24f")


def evaluate(ids, weights, exit_weight, matrix):
    fee = FEE*exit_weight
    capital = 1-fee
    total = sum(weights)
    require(len(ids) == len(weights) and len(weights) > 0 and len(matrix) == 60, "scenario dimensions")
    before = [1+sum(x*r for x,r in zip(weights,row,strict=True)) for row in matrix]
    gross = [g-fee for g in before]
    spread = max(gross)-min(gross)
    violated = [sid for sid,x in zip(ids,weights,strict=True) if x > U*capital]
    low = min(weights)
    valid = (exit_weight >= 0 and 0 < capital <= 1 and low >= 0 and not violated
             and total <= V*capital and min(gross) > 0)
    metrics = dict(exit_weight=number(exit_weight), fee=number(fee), fee_bp=number(fee*10000),
                   minimum=number(min(gross)), mean=number(sum(gross)/60), maximum=number(max(gross)),
                   below_one=sum(x < 1 for x in gross), below_one_before_fee=sum(x < 1 for x in before),
                   spread=number(spread), fee_pct_of_spread=number(100*fee/spread) if spread else "UNKNOWN")
    limits = dict(feasible=valid, capital=number(capital), min_weight=number(low),
                  max_weight=number(max(weights)), issue_limit=number(U*capital),
                  issue_margin=number(U*capital-max(weights)), issues_over_limit=len(violated),
                  violated_ids="|".join(violated), stock_weight=number(total), stock_limit=number(V*capital),
                  stock_margin=number(V*capital-total), positive_multipliers=min(gross)>0)
    return metrics, limits, before, gross


def analyze(call):
    ref = binding(call)
    require(ref["model"] in ("H", "B"), "Kelly only")
    packet = call.bound.packet
    ids = json.loads(packet.lock)["ids"]
    records = batch.evidence.coordinator.kelly.records
    state, = records(packet.files["state.csv"])
    nav = Q(state["nav_usd"])
    positions = records(packet.files["holdings.csv"])
    amounts = {p["security_id"]:int(p["held_shares"])*Q(p["mark_usd"]) for p in positions}
    exits = sorted(amounts.keys()-set(ids))
    require(len(amounts) == len(positions) and len(exits) == ref["exits"] and len(ids) == ref["active"]
            and all(amounts[s] > 0 for s in exits) and nav > 0, "holding coverage")
    original = [amounts[s]/nav for s in ids+exits]
    estimates, checks, scenarios = [], [], []
    for case in ref["cases"]:
        interpolation, current = case.split("/")
        key = dict(model=ref["model"], signal=ref["signal"], interpolation=interpolation, current=current)
        rows = csv.reader(io.StringIO(packet.matrices[interpolation].decode()), strict=True)
        require(next(rows) == ids, "matrix order")
        matrix = [[Q(float(value)) for value in row] for row in rows]
        # При binary64 округляем каждую долю до сложения выбывающих позиций
        values = original if current == "exact" else [Q(float(x)) for x in original]
        weights, e = values[:len(ids)], sum(values[len(ids):], Q(0))
        stats, limits, before, gross = evaluate(ids, weights, e, matrix)
        estimates.append(dict(**key, exits=len(exits), **stats, feasible=limits["feasible"],
                              matrix_sha256=ref["matrices"][interpolation]))
        checks.append(dict(**key, **limits))
        for i,(base, value) in enumerate(zip(before,gross,strict=True),1):
            scenarios.append(dict(**key, scenario=i, before_fee=number(base),
                                  exit_fee=stats["fee"], multiplier=number(value), below_one=value<1))
    return estimates, checks, scenarios
