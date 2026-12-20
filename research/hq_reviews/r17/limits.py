"""Проверка лимитов при независимом частичном исполнении по данным N2 и N3"""
import argparse
import csv
import hashlib
import io
import itertools
import json
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction as F
from math import ceil, floor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
POLICY = "research/mop_dynamic_policy/"
N2 = POLICY + "lot_boundary_n2/package/"
PINS = json.loads((HERE / "inputs.json").read_bytes())
FEE, BAND = F(3, 10000), F(5, 100)
TOTAL, NAME = F(4, 5), F(1, 10)


def check(test, why):
    if not test:
        raise ValueError(why)


def read(path):
    data = (ROOT / path).read_bytes()
    check(hashlib.sha256(data).hexdigest() == PINS[path], path)
    return list(csv.DictReader(io.StringIO(data.decode("utf8"))))


def integer(s):
    v = F(s)
    check(v.denominator == 1, "дробное количество")
    return int(v)


def usd(x):
    v = Decimal(x.numerator) / Decimal(x.denominator)
    check(F(v) == x, "непредставимая сумма")
    return format(v, "f")


def save(rows, file, write):
    stream = io.StringIO()
    table = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
    table.writeheader()
    table.writerows(rows)
    data = stream.getvalue().encode()
    if write:
        (HERE / file).write_bytes(data)
    check((HERE / file).read_bytes() == data, file)
    print(file, len(rows), hashlib.sha256(data).hexdigest())


def limit(p, d):
    return F(floor(100 * p * (1 + BAND)) if d > 0 else ceil(100 * p * (1 - BAND)), 100)


def reserve(qty, prices):
    return (1 + FEE) * sum(max(0, d) * limit(p, d) for p, d in zip(prices, qty))


def submit(raw, prices, cash):
    cost = reserve(raw, prices)
    scale = min(1, cash / cost) if cost else 1
    sent = [floor(d * scale) if d > 0 else d for d in raw]
    check(reserve(sent, prices) <= cash, "не хватает кассы")
    return sent


def losses(qty, p, trade):
    # Уменьшение NAV при переоценке полученных бумаг по цене сигнала
    return [d * (a - b) + abs(d) * a * FEE for d, a, b in zip(qty, trade, p)]


def full(nav, held, p, qty, trade):
    value = nav - sum(losses(qty, p, trade))
    stocks = [(h + d) * b for h, d, b in zip(held, qty, p)]
    check(min(stocks) >= 0 and value > 0, "короткая позиция или исчерпанный NAV")
    return TOTAL * value - sum(stocks), [NAME * value - x for x in stocks]


def worst(nav, held, p, qty, trade):
    loss = losses(qty, p, trade)
    check(min(loss) >= 0 and sum(loss) < nav, "цена вне проверки")
    value = [h * b for h, b in zip(held, p)]
    change = [d * b for d, b in zip(qty, p)]
    risky = TOTAL * nav - sum(value) - sum(max(0, dx + TOTAL * c) for dx, c in zip(change, loss))
    name = [NAME * (nav - sum(loss) + c) - v - max(0, dx + NAME * c)
            for v, dx, c in zip(value, change, loss)]
    # Свидетели минимумов отдельны для каждого ограничения
    all_buys = [max(d, 0) for d in qty]
    check(full(nav, held, p, all_buys, trade)[0] == risky, "граница портфеля")
    for i, slack in enumerate(name):
        scenario = qty.copy()
        scenario[i] = max(qty[i], 0)
        check(full(nav, held, p, scenario, trade)[1][i] == slack, "граница выпуска")
    return risky, name


def controls():
    nav, held, p, q = F(120), [2, 1, 0], [F(6), F(9), F(7)], [-2, 0, 3]
    for prices in (p, [limit(b, d) for b, d in zip(p, q)]):
        values = [full(nav, held, p, list(d), prices)
                  for d in itertools.product(range(-2, 1), [0], range(4))]
        check(worst(nav, held, p, q, prices) ==
              (min(v[0] for v in values), list(map(min, zip(*(v[1] for v in values))))),
              "перебор всех частичных количеств")
    p = [F("0.09999997"), F(".01")]
    check(full(F(1), [1, 5], p, [0, F("-0.1")], p)[1][0] == 0, "активная граница")
    check(full(F(1), [1, 5], p, [0, -1], p)[1][0] == F("-0.00000027"), "потеря запаса")


def choice(group, h, p, nav):
    check(len(group) == 4 and {(r["interpolation"], r["current_representation"]) for r in group} ==
          set(itertools.product(("once", "separate"), ("exact", "binary64"))), "нет четырех вариантов")
    lots, holds = set(), []
    for r in group:
        check(r["status"] == "CERTIFIED" and integer(r["held"]) == h and
              F(r["effective_lot_mark_usd"]) == p, "не подтвержден вход")
        w = F(r["exact_target_fraction"])
        lot = floor(w * nav / p)
        check(lot == integer(r["exact_target_lots"]), "лот N3")
        lots.add(lot)
        current = h * p / nav
        if r["current_representation"] == "binary64":
            current = F(float(current))
        holds.append(r["classification"] == "hold_interior" and w == current and F(r["hold_slack"]) > 0)
    if all(holds):
        return h, True, len(lots) > 1
    check(len(lots) == 1, "UNKNOWN - неоднозначный пакет")
    return lots.pop(), False, False


def evidence():
    states = read(N2 + "decisions.csv")
    intervals = read(N2 + "intervals.csv")
    n3 = read(POLICY + "markowitz_kkt_n3/results/lots.csv")
    near = {(r["signal"], r["security_id"]) for r in read("research/hq_reviews/r15/lots.csv")
            if r["series"] == "markowitz_standard"}
    check(len(near) == 25 and len(n3) == 904 and len(intervals) == 1332 and len(states) == 36,
          "размер входов")
    proofs, base = defaultdict(list), defaultdict(dict)
    for r in n3:
        proofs[r["signal"], r["security_id"]].append(r)
    for r in intervals:
        key = r["model"], r["signal"]
        row = base[key].setdefault(r["security_id"], {})
        check(r["direction"] not in row, "повтор направления")
        row[r["direction"]] = r
    check(len(base) == len({(s["model"], s["signal"]) for s in states}) == 36, "дубли состояний")
    check(len(proofs) == 226 and sum(len(g) for g in base.values()) == 666, "размер ключей")
    result, holdings, packets = [], [], []
    for s in states:
        model, day = s["model"], s["signal"]
        block = base.pop((model, day))
        ids = sorted(block)
        nav, cash = F(s["nav_usd"]), F(s["cash_usd"])
        h, p, old, archive, candidate = [], [], [], [], []
        exact = {"once": [], "separate": []}
        for key in ids:
            r = block[key]["down"]
            fields = ("held", "mark_price_usd", "saved_weight", "raw_target_lots",
                      "raw_signed_before", "submitted_signed_before")
            check(all(r[k] == block[key]["up"][k] for k in fields), "разные исходные позиции")
            held, price = integer(r["held"]), F(r["mark_price_usd"])
            h.append(held)
            p.append(price)
            lot = floor(nav * F(r["saved_weight"]) / price)
            old.append(lot - held)
            archive.append(integer(r["submitted_signed_before"]))
            check(lot == integer(r["raw_target_lots"]) and old[-1] == integer(r["raw_signed_before"]),
                  "архивное количество")
            if model == "M":
                g = proofs.pop((day, key))
                check(all(integer(j["archive_submission"]) == archive[-1] and
                          integer(j["archive_target_lots"]) == lot for j in g), "сверка N2 и N3")
                target, hold, split = choice(g, held, price, nav)
                candidate.append(target - held)
                for j in g:
                    if j["current_representation"] == "exact":
                        exact[j["interpolation"]].append(j)
                if hold:
                    b = next(j for j in g if j["current_representation"] == "binary64"
                             and j["interpolation"] == "separate")
                    holdings.append(dict(signal=day, security_id=key, ticker=b["ticker"], held=held,
                                         in_near25=int((day, key) in near), input_dependent=int(split),
                                         archived_signed=archive[-1], proposed_signed=target-held,
                                         binary_fraction_signed=integer(b["exact_raw_signed"]),
                                         binary_string_signed=integer(b["nearest_raw_signed"])))
        eq = sum(x*y for x, y in zip(h, p))
        check(eq == F(s["marked_equity_usd"]) and
              eq + cash + F(s["unsettled_usd"]) + F(s["receivables_usd"]) == nav, "NAV")
        check(submit(old, p, cash) == archive and reserve(archive, p) == F(s["submitted_buy_reserve_usd"])
              and sum(d != 0 for d in archive) == int(s["baseline_submitted_rows"]), "пакет N2")
        start = full(nav, h, p, [0]*len(h), p)
        variants = [("archive", old)]
        if model == "M":
            variants.append(("hold", candidate))
        for mode, raw in variants:
            sent = submit(raw, p, cash)
            ask = [limit(b, d) for b, d in zip(p, sent)]
            if mode == "hold":
                for rows in exact.values():
                    check(sent == [integer(j["exact_submission"]) for j in rows], "подача N3")
                    real = [F(j["exact_target_fraction"]) * nav / b - a for j, a, b in zip(rows, h, p)]
                    check([floor(d) for d in real] == raw, "округление N3")
                    removed = sum((x-y)*b for x, y, b in zip(real, raw, p))
                    before = full(nav, h, p, real, p)[0]
                    after = full(nav, h, p, raw, p)[0]
                    check(before >= 0 and after-before >= (1-TOTAL*FEE)*removed, "общая граница")
            for i, key in enumerate(ids):
                packets.append(dict(model=model, signal=day, rule=mode, security_id=key, held=h[i],
                                    mark=usd(p[i]), raw=raw[i], sent=sent[i], limit=usd(ask[i]) if sent[i] else ""))
            scenarios = {"start": start, "target": full(nav, h, p, raw, p),
                         "full_mark": full(nav, h, p, sent, p), "box_mark": worst(nav, h, p, sent, p),
                         "full_limit": full(nav, h, p, sent, ask), "box_limit": worst(nav, h, p, sent, ask)}
            for scenario, (risk, slack) in scenarios.items():
                result.append(dict(model=model, signal=day, rule=mode, scenario=scenario,
                                   nav_usd=usd(nav), cash_usd=usd(cash),
                                   raw_reserve_usd=usd(reserve(raw, p)), sent_reserve_usd=usd(reserve(sent, p)),
                                   changed_vs_archive=sum(d != b for d, b in zip(sent, archive)),
                                   risky_slack_usd=usd(risk), name_slack_usd=usd(min(slack)),
                                   tightest=ids[slack.index(min(slack))], violating_names=sum(x < 0 for x in slack),
                                   new_name_violations=sum(x < 0 <= y for x, y in zip(slack, start[1])),
                                   new_total_violation=int(risk < 0 <= start[0])))
    check(not base and not proofs and near <= {(r["signal"], r["security_id"]) for r in holdings}, "полнота")
    return result, holdings, packets


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    controls()
    for data, name in zip(evidence(), ("limits.csv", "holds.csv", "packets.csv")):
        save(data, name, args.write)
