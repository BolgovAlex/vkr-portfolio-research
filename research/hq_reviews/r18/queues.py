"""Срезы для Terra и проверка одиночных изменений EXPD и CAG"""
import argparse
import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PINS = json.loads((HERE / "inputs.json").read_bytes())
HQ = "research/hq_reviews/r17/"
D22 = "research/individual_d22/"
POLICY = "research/mop_dynamic_policy/"
SERIES = {"B": "B", "H": "C", "M": "D"}
EXPD = ("2020", "CUSIP.302130109", "2020-03-30")
CAG = ("CUSIP.205887102", "2020-08-03")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(path):
    data = (ROOT / path).read_bytes()
    require(hashlib.sha256(data).hexdigest() == PINS[path], path)
    return list(csv.DictReader(io.StringIO(data.decode("utf8"))))


def index(rows, *fields):
    result = {}
    for row in rows:
        key = tuple(row[k] for k in fields)
        require(key not in result, ("повтор", key))
        result[key] = row
    return result


def orders(volume):
    signals = index((r for r in volume if r["year"] == "2020" and r["series"] in "BCD"),
                    "series", "signal", "security_id")
    sent = index((r for r in read(HQ + "packets.csv") if r["rule"] == "archive" and int(r["sent"])),
                 "model", "signal", "security_id")
    require(len(signals) == len(sent) == 465, "размер очереди подач")
    reserved = defaultdict(D)
    rows = []
    for (model, day, issue), r in sorted(sent.items()):
        s = SERIES[model]
        observed = signals.pop((s, day, issue))
        qty, mark, limit = int(r["sent"]), D(r["mark"]), D(r["limit"])
        require(qty == int(observed["signed_order"]) and mark > 0, "заявка и цена сигнала")
        ratio, rounding = (D("1.05"), ROUND_FLOOR) if qty > 0 else (D(".95"), ROUND_CEILING)
        require(limit == (mark * ratio).quantize(D(".01"), rounding=rounding), "лимитная цена")
        reserved[s, day] += max(qty, 0) * limit * D("1.0003")
        rows.append(dict(series=s, security_id=issue, lag=observed["lag"], signal=day,
                         execution=observed["execution"], signed_order=qty, mark_usd=mark, limit_usd=limit))
    limits = index((r for r in read(HQ + "limits.csv") if r["rule"] == "archive" and r["scenario"] == "start"),
                   "model", "signal")
    require(not signals and len(reserved) == len(limits) == 36, "полнота пакетов")
    cash = []
    for (model, day), r in sorted(limits.items()):
        s = SERIES[model]
        cost = reserved.pop((s, day))
        free = D(r["cash_usd"]) - cost
        require(cost == D(r["sent_reserve_usd"]) and free >= 0, "касса после резерва")
        cash.append(dict(series=s, signal=day, cash_after_reserve_usd=format(free, "f")))
    return rows, cash


def change(series, issue, unit, reference, changed):
    return dict(series=series, security_id=issue, unit=unit,
                reference=reference, changed=changed, difference=changed - reference)


def signs(volume):
    pairs = [r for r in read(POLICY + "a24_r17/output_2019_2020_bounds.csv") if r["series_y"]]
    bounds = index(pairs, "year", "series_x", "series_y", "support", "b", "regime", "side", "metric")
    require(len(bounds) == 576, "сравнения A24")
    strict = []
    for row in pairs:
        low, high = int(row["shared_min"]), int(row["shared_max"])
        require(low <= high, "интервал A24")
        if low > 0 or high < 0:
            require(row["shared_sign"] == ("positive" if low > 0 else "negative"), "строгий знак")
            strict.append(row)
        else:
            require(row["shared_sign"] == "crosses_zero", "нестрогий знак")
    require(len(strict) == 12, "число строгих знаков")

    # Полная поддержка A и B, только покупки. Один потолок количества на ключ
    sizes, volumes = defaultdict(dict), {}
    for r in volume:
        if r["year"] != "2020" or r["series"] not in ("A", "B"):
            continue
        key = r["year"], r["security_id"], r["lag"]
        require(r["series"] not in sizes[key], "повтор подачи A24")
        require(volumes.setdefault(key, r["lag_volume"]) == r["lag_volume"], "разный объем на ключе")
        sizes[key][r["series"]] = max(0, int(r["signed_order"]))
    target = bounds["2020", "A", "B", "full", "1", "conditional_Q", "buy", "volume"]
    require(len(sizes) == int(target["keys"]) and volumes[EXPD], "поддержка A и B")

    def interval(revoke):
        low = high = 0
        for key, q in sizes.items():
            a, b = q.get("A", 0), q.get("B", 0)
            if volumes[key] and not (revoke and key == EXPD):
                cap = int(volumes[key]) // 10000
                delta = max(0, a - cap) - max(0, b - cap)
                low, high = low + delta, high + delta
            else:
                low, high = low + min(0, a-b), high + max(0, a-b)
        return low, high

    old, new = interval(False), interval(True)
    require(old == (int(target["shared_min"]), int(target["shared_max"])), "исходные границы EXPD")
    return strict, [change("A-B", EXPD[1], unit, x, y)
                    for unit, x, y in zip(("shares_min", "shares_max"), old, new)]


def dividends():
    events = index(read(HQ + "events.csv"), "security_id", "ex_date_queue")
    source = index(read(HQ + "windows.csv"), "security_id", "ex_date", "series")
    windows = index(read(D22 + "windows_result.csv"), "security_id", "ex_date_queue", "series")
    grid = index(read(D22 + "scenarios.csv"), "security_id", "ex_date_queue", "series", "shift_sessions")
    require(len(events) == 30 and source.keys() == windows.keys() and len(windows) == 120
            and len(grid) == 840, "размер D22")
    claims = index((r for r in read(POLICY + "observed_revaluation_a25/output/cash_events.csv")
                    if r["type"] == "dividend_entitlement" and (r["security_id"], r["effective_date"]) == CAG),
                   "model")
    totals, changes = defaultdict(D), []
    for key, event in events.items():
        rate = D(event["gross_usd_per_historical_share"])
        for series in "ABCD":
            slot = (*key, series)
            raw, row = source[slot], windows[slot]
            require(row["record_status"] == event["record_status"] and row["symbol"] == event["symbol"],
                    "сопоставление события")
            units = int(raw["opening_units"])
            require(units == int(row["opening_units"]), "начальный остаток")
            for shift, tag in enumerate(("m3", "m2", "m1", "ex", "p1", "p2", "p3"), -3):
                scenario = grid[(*slot, str(shift))]
                cash = rate * units
                require(units == int(row[f"units_shift_{shift}"]) == int(scenario["units_before_assumed_ex"])
                        and cash == D(row[f"gross_shift_{shift}"]) == D(scenario["conditional_gross_usd"])
                        and rate == D(scenario["gross_usd_per_historical_share"])
                        and row[tag] == raw[tag], "окно D22")
                if shift == 0:
                    require(scenario["assumed_ex_date"] == key[1], "центральная дата")
                    totals[series] += cash
                    if key == CAG and series in ("C", "D"):
                        claim = claims.pop(("H" if series == "C" else "M",))
                        require(units == int(claim["units_before_ex"]) and cash == D(claim["amount_usd"])
                                and rate == D(claim["usd_per_share"]) and claim["execution"] == key[1],
                                "требование A25")
                        changes.append(change(series, CAG[0], "USD", cash, rate * (units + int(raw["ex"]))))
                units += int(raw[tag])
            require(units == int(row["units_after_p3"]), "конечный остаток")
    require(not claims and len(changes) == 2, "привязка CAG")
    central = totals["C"] - totals["D"]
    shifted = central + changes[0]["difference"] - changes[1]["difference"]
    changes.append(change("C-D", CAG[0], "USD", central, shifted))
    return changes


def save(name, rows, write):
    stream = io.StringIO()
    table = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
    table.writeheader()
    table.writerows(rows)
    data = stream.getvalue().encode()
    file = HERE / (name + ".csv")
    if write:
        file.write_bytes(data)
    require(file.read_bytes() == data, file.name)
    print(file.name, len(rows), hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    volume = read(HQ + "volume_2019_2020.csv")
    submissions, cash = orders(volume)
    strict, checks = signs(volume)
    checks.extend(dividends())
    for name, result in (("orders", submissions), ("cash", cash), ("signs", strict), ("checks", checks)):
        save(name, result, args.write)
