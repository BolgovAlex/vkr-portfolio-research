from collections import defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction

from adapter import Amount, PARTS, REALIZED, USD, amount_from, total


PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
KEYS = (*PARTS, *REALIZED[:2])
BP = 10_000
TOL = Decimal("1e-58")


def decimal(value):
    if isinstance(value, Fraction):
        return Decimal(value.numerator) / Decimal(value.denominator)
    return Decimal(value)


def log_gap(left, right):
    return BP * decimal(left / right).ln()


def secant(left, right):
    """Коэффициент в б.п. для разности вкладов в простой рост"""
    if left <= 0 or right <= 0:
        raise ValueError("Множитель роста должен быть положительным")
    return decimal(BP / left) if left == right else log_gap(left, right) / decimal(left - right)


def compare_amount(left, right, cap_left, cap_right, factor):
    difference = left.scale(Fraction(1, cap_left)) - right.scale(Fraction(1, cap_right))
    return Amount(decimal(difference.known) * factor,
                  tuple((key, decimal(weight) * factor) for key, weight in difference.terms))


def log_parts(left, right, cap_left, cap_right, factor):
    return {part: compare_amount(amount_from(left, part) if left else Amount(),
                                 amount_from(right, part) if right else Amount(),
                                 cap_left, cap_right, factor) for part in KEYS}


def combine(rows):
    return {part: total(row["parts"][part] for row in rows) for part in KEYS}


def verify_identity(parts, net, key):
    primary = total(parts[k] for k in PARTS)
    alternate = total(parts[k] for k in REALIZED)
    if not primary.terms and abs(primary.known - net) > TOL:
        raise ArithmeticError(f"{key}: основное разложение не совпало с логарифмом")
    if not alternate.terms and abs(alternate.known - net) > TOL:
        raise ArithmeticError(f"{key}: разложение по сроку владения не совпало с логарифмом")
    return primary


def complete_pairs(data):
    monthly, cumulative, by_asset, combined_assets, omission = [], [], [], [], []
    model_rows = {(row["model"], row["signal"]): row for row in data["rows"]}
    signals = sorted({s for _, s in model_rows})
    held_rows = defaultdict(dict)
    for row in data["assets"]:
        held_rows[row["model"], row["signal"]][row["security_id"]] = row
    with localcontext(prec=75):
        for i, j in PAIRS:
            pair = f"{i}-{j}"
            history, per_sid = [], defaultdict(list)
            for signal in signals:
                a, b = model_rows.get((i, signal)), model_rows.get((j, signal))
                if a is None or b is None:
                    break
                assert a["end"] == b["end"]
                cap_i, cap_j = a["nav_initial_micro"], b["nav_initial_micro"]
                grow_i, grow_j = (Fraction(row["nav_end_micro"], row["nav_initial_micro"]) for row in (a, b))
                factor = secant(grow_i, grow_j)
                key = (pair, signal, a["end"])
                parts = log_parts(a, b, cap_i, cap_j, factor)
                true_log = log_gap(grow_i, grow_j)
                verify_identity(parts, true_log, key)
                assets_i, assets_j = held_rows[i, signal], held_rows[j, signal]
                split = []
                for sid in sorted(assets_i.keys() | assets_j.keys()):
                    amounts = log_parts(assets_i.get(sid), assets_j.get(sid), cap_i, cap_j, factor)
                    result = {"pair": pair, "signal": signal, "end": a["end"], "security_id": sid,
                              "parts": amounts, "net": total(amounts[x] for x in PARTS).value}
                    split.append(result)
                    per_sid[sid].append(result)
                assembled = combine(split)
                for part in KEYS:
                    check = assembled[part] - parts[part]
                    assert abs(check.known) <= TOL and all(abs(v) <= TOL for _, v in check.terms), (pair, signal, part)
                by_asset.extend(split)
                record = {"pair": pair, "signal": signal, "end": a["end"], "left_start_micro": cap_i,
                          "right_start_micro": cap_j, "left_factor": str(grow_i), "right_factor": str(grow_j),
                          "section_bp": factor, "equal_factors": grow_i == grow_j, "parts": parts, "net": true_log}
                history.append(record)
                monthly.append(record)
                t0 = history[0]["signal"]
                direct = log_gap(Fraction(a["nav_end_micro"], model_rows[i, t0]["nav_initial_micro"]),
                                 Fraction(b["nav_end_micro"], model_rows[j, t0]["nav_initial_micro"]))
                assert abs(direct - sum(row["net"] for row in history)) <= TOL
                accumulated = combine(history)
                verify_identity(accumulated, direct, (pair, t0, a["end"]))
                cumulative.append({"pair": pair, "signal": t0, "end": a["end"], "parts": accumulated, "net": direct})
            if not history:
                continue
            for sid, pieces in sorted(per_sid.items()):
                sums = combine(pieces)
                combined_assets.append({"pair": pair, "signal": history[0]["signal"], "end": history[-1]["end"],
                                        "security_id": sid, "parts": sums, "net": total(sums[x] for x in PARTS).value})
            if len(history) == len(signals):
                whole = cumulative[-1]["net"]
                for item in history:
                    rest = whole - item["net"]
                    omission.append({"pair": pair, "omitted_signal": item["signal"], "omitted_end": item["end"],
                                     "omitted_bp": item["net"], "remaining_bp": rest, "full_bp": whole,
                                     "sign": (rest > 0) - (rest < 0),
                                     "same_sign_as_full": (rest > 0) - (rest < 0) == (whole > 0) - (whole < 0)})
        for table in (monthly, cumulative):
            indexed = {(r["pair"], r["end"]): r["net"] for r in table}
            for end in sorted({r["end"] for r in table}):
                if all((f"{i}-{j}", end) in indexed for i, j in PAIRS):
                    assert abs(indexed["B-M", end] - indexed["B-H", end] - indexed["H-M", end]) <= TOL
    return {"monthly": monthly, "cumulative": cumulative, "by_asset": by_asset,
            "combined_assets": combined_assets, "omission": omission}


def bp(value):
    return "UNKNOWN" if value is None else format(value, ".12f")


def log_row(row):
    with localcontext(prec=75):
        parts = row["parts"]
        missing = [k for k in PARTS if parts[k].terms]
        linked = total(parts[k] for k in missing)
        main = total(parts[k] for k in PARTS)
        return {
            **{k: (bp(v) if isinstance(v, Decimal) else v) for k, v in row.items() if k not in ("parts", "net")},
            **{k + "_bp": bp(v.value) for k, v in parts.items()},
            **{k + "_known_bp": bp(v.known) for k, v in parts.items() if v.terms},
            "unknown_terms_bp_per_usd": {k: {key: bp(weight * USD) for key, weight in v.terms}
                                         for k, v in parts.items() if v.terms},
            "coupled_members": missing,
            "coupled_bp": bp(linked.value) if missing else "",
            "net_from_parts_bp": bp(main.value),
            "observed_net_bp": bp(row["net"]),
        }


def top_preserved(rows, pair):
    known = [r for r in rows if r["pair"] == pair and r["net"] is not None]
    return max(known, key=lambda row: abs(row["net"]), default=None)
