"""Статическая шкала общего рыночного движения. Без позиций, заявок и счетов"""
from collections import Counter, defaultdict
from csv import DictReader, DictWriter
from datetime import date
from decimal import Decimal
from fractions import Fraction as F
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import sys


DIR = Path(__file__).resolve().parent
HQ = DIR.parent
ROOT = HQ.parents[1]
RULE = "US_2020_M04_PRICES_01"
BASE = "bd144384d1506ffce6287478e3f6e1db682e765a"
PROTOCOL = "099fa80c37146cad0fc43a174b8f6fef7a23d622"
PINS = {
    "r71/factors/scale.csv": "68fb185e0c7ef9382de001a959c59d4468b1dd1702e6ff987ebcc4519f669904",
    "r71/role.sha256": "dc67538233f8e9d00734f54afb4b8a243322b597de8550a2dfe74663605b20ae",
    "r71/layout/sources.json": "abe2c00d6008d323aa714c29981dfa953d75a0e15c6652f48e8add20b33ef6d6",
    "r58/inputs/manifest.csv": "ec22ba6bceea9f9174d11afbb9eb6addb9dae6d2272aaf5738a65ca1e0994862",
    "r61/scenario.json": "f83465176d77d9bf8e33be6bde4c9766f082fd3c3ce12a821cae1cb9d20481f5",
    "r59/results/sol_4/adapter.py": "85da3150f6c46f362118f9058db46327850c1807e70b2efc1a7cc953fc384415",
    "r60/bridge.py": "828eefa03dd7517b954de55256c0b0c362a3261345be5e201c9752d7ca85c165",
    "r62/scenario_day.py": "026f6b6436f3f331a4dde49d3c41f3fa7fbcc146f1de724f7c189ffc031c47de",
    "r67/year3/program.json": "6608f13a81ac0eeb934a5d3830ab92d1c2733e4e47729bfe275f28ee28d52a80",
    "r71/kit.sha256": "ccc7d502d3eba48a11e10a7a38c7c2d4d1606f1dab29775c30dba90ac227c9c4"
}
CALENDAR = HQ / "r71/layout"
SOURCE = HQ / "r71/factors/scale.csv"
TYPES = ("signal", "close", "execution", "conditional_close")
COLUMNS = ["phase", "signal", "date", "security_id", "status", "source_cents",
           "m0_cents", "m1_cents", "m2_cents"]


def check(ok, *message):
    if not ok:
        raise ValueError(*message)


def file_id(path):
    return sha256(path.read_bytes()).hexdigest()


def row_id(row):
    text = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(text.encode("utf-8")).hexdigest()


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        data = DictReader(stream, strict=True)
        fields = data.fieldnames
        check(fields and len(set(fields)) == len(fields), "header", path.name)
        rows = list(data)
        check(all(None not in x and None not in x.values() for x in rows), "cells", path.name)
        return fields, rows


def write(folder, name, rows, columns=None):
    with (folder / (name + ".csv")).open("x", encoding="utf-8", newline="") as stream:
        writer = DictWriter(stream, fieldnames=columns or list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def inputs():
    for name, value in PINS.items():
        check(file_id(HQ / name) == value, "lock", name)
    for line in (HQ / "r71/role.sha256").read_text().splitlines():
        exp, name = line.split("  ", 1)
        if name.startswith(("research/hq_reviews/r71/layout/", "research/hq_reviews/r71/factors/")):
            check(file_id(ROOT / name) == exp, "R71", name)
    sources = json.loads((CALENDAR / "sources.json").read_bytes())
    _, manifest = read(HQ / "r58/inputs/manifest.csv")
    locks = {row["path"]: row["sha256"] for row in manifest}
    out = {}
    check(len(sources) == 12, "sources")
    for name, spec in sources.items():
        src = ROOT / spec["input"]
        projection = CALENDAR / (name + ".csv")
        if name == "conditional":
            check(src == HQ / "r61/scenario.json", "conditional")
        else:
            check(HQ / "r25" in src.parents and locks[spec["input"]] == spec["sha256"], "manifest", name)
        check(file_id(src) == spec["sha256"] and file_id(projection) == spec["output"], "source", name)
        cols, expected = read(projection)
        rows = json.loads(src.read_bytes())["rows"] if name == "conditional" else read(src)[1]
        check([{k: r[k] for k in cols} for r in rows] == expected, "projection", name)
        if name in ("marks", "closes", "execution", "events", "conditional"):
            out[name] = rows
    out["scale"] = read(SOURCE)[1]
    for name in ("marks", "closes", "execution"):
        key = ("signal", "security_id") if name == "marks" else ("signal", "date", "security_id")
        check(len({tuple(r[col] for col in key) for r in out[name]}) == len(out[name]), "keys", name)
    return out


def cents(value):
    x = Decimal(value)
    check(x.is_finite() and x > 0, "positive")
    v = F(x) * 100
    check(v.denominator == 1, "cents")
    return int(v)


def signal_price(row):
    if row["nominal_mark_admitted"] == "0":
        check(row["admission"] == "UNKNOWN", "admission")
        return None
    check(row["nominal_mark_admitted"] == "1" and row["admission"] == "CONDITIONAL" and
          row["mark_status"] == "conditional_nominal_close", "signal")
    return cents(row["mark_usd"])


def close_price(row):
    if row["admissible"] == "UNKNOWN":
        return None
    check(row["admissible"] == "OK" and row["source_rows"] == "1" and
          row["source_status"] == "conditional_nominal_vendor_close" and
          row["unit"] == "USD" and F(row["share_factor_from_anchor"]) == 1 and
          row["cash_failure"].lower() == row["basis_failure"].lower() == "false", "close")
    price = cents(row["source_close_usd"])
    check(price == cents(row["admissible_close_usd"]), "quote")
    return price


def candidate(plan, quote, event):
    check(plan["scope"] == "SCENARIO_ONLY" and plan["scenario"] == "PLAN_CLOSE_3"
          and plan["currency"] == "USD" and plan["authorization"] == "NOT_GRANTED", "plan")
    for col in ("signal", "date", "security_id"):
        check(event[col] == plan[col] == quote[col], "pair", col)
    check(row_id(event) == plan["event_sha256"] and row_id(quote) == plan["close_sha256"], "pair source")
    check(event["event_type"] == "dividends" and event["source_status"] == "unresolved_cash_amount_or_payment"
          and event["cash_failure"] == "True" and event["source_symbol"] == plan["symbol"] and
          event["v1_security_id"] == plan["v1_security_id"] and F(plan["historical_share_usd"]) > 0
          and date.fromisoformat(plan["scheduled"]) >= date.fromisoformat(plan["date"]), "event")
    check(quote["admissible"] == "UNKNOWN" and quote["reason"] == "CASH_FAILURE"
          and quote["unit"] == "USD" and F(quote["share_factor_from_anchor"]) == 1
          and quote["basis_failure"].lower() == "false" and quote["source_rows"] == "1", "conditional")
    price = cents(plan["nominal_close_usd"])
    check(price == cents(quote["source_close_usd"]), "conditional basis")
    return price


def scales(rows):
    by_key, origins, levels = {}, {}, {}
    flags = defaultdict(dict)
    for r in rows:
        day, j, t = r["date"], int(r["regime"]), int(r["t"])
        check(j in (0, 1, 2) and r["mass"] == ("1/9", "4/9", "4/9")[j], "mass")
        check((day, j) not in by_key, "duplicate level")
        a, donor = F(r["adjusted_close"]), F(r["donor_level"])
        check(a > 0 and donor > 0 and a == levels.setdefault(day, a), "index")
        if t == 0:
            check(day == "2019-12-31" and donor == 1, "origin")
            origins[j] = a
        base = a / origins[j]
        scale = donor / base
        check(F(r["native_level"]) == base and scale == F(r["scale"]), "ratio")
        check((a / origins[j]) / F(r["native_level"]) == 1, "identity")
        s64 = float(donor) / (float(a) / float(origins[j]))
        check(isfinite(s64) and s64 > 0, "finite")
        by_key[day, j] = scale, s64
        flags[day][j] = t, r["signal"], r["next_close"]
    for t, day in enumerate(sorted(flags)):
        m = flags[day]
        check(len(m) == 3 and m[0] == m[1] == m[2] and m[0][0] == t, "calendar")
    return by_key, {d: m[0] for d, m in flags.items()}


def quote_rows(raw):
    records, events = {}, defaultdict(list)
    for r in raw["events"]:
        events[r["signal"], r["date"], r["security_id"]].append(r)
    for source, phase in zip(("marks", "closes", "execution", "conditional"), TYPES, strict=True):
        for r in raw[source]:
            signal = r["signal"]
            day = signal if phase == "signal" else r["date"]
            key = signal, day, r["security_id"]
            check((phase, *key) not in records, "duplicate", phase, *key)
            if phase == "signal":
                price = signal_price(r)
            elif phase == "conditional_close":
                event, = events[key]
                price = candidate(r, records["close", *key][1], event)
            else:
                price = close_price(r)
            if phase == "execution":
                check(records["close", *key][0] == price, "execution", *key)
            records[phase, *key] = price, r
    return records


def transform(c, scale, s64):
    check(type(c) is int and c > 0 and scale > 0 and isfinite(s64) and s64 > 0, "domain")
    exact = c * scale
    y = round(exact)
    z = c if s64 == 1 else round((c / 100.0) * s64 * 100.0)
    check(y > 0 and z > 0, "zero cent")
    residual = F(y) - exact
    check(abs(residual) <= F(1, 2) and (abs(residual) != F(1, 2) or not y % 2), "tie")
    return y, z, residual


def convert(raw, details=False):
    coeff, calendar = scales(raw["scale"])
    rows, differences, stats = [], [], {}
    visible, overlaps = {}, Counter()
    for (phase, signal, day, sid), (c, _) in quote_rows(raw).items():
        t, is_signal, is_next = calendar[day]
        check((phase != "signal" or is_signal == "1") and
              (phase != "execution" or (is_next == "1" and calendar[signal][0] == t - 1)), "phase")
        status = "UNKNOWN" if c is None else ("SCENARIO_ONLY" if phase == "conditional_close" else "OK")
        if phase == "conditional_close":
            check(is_signal == is_next == "0", "conditional phase")
        result = dict(phase=phase, signal=signal, date=day, security_id=sid, status=status,
                      source_cents=c if c is not None else "")
        for j in range(3):
            col = f"m{j}_cents"
            if c is None:
                result[col] = ""
                continue
            scale, s64 = coeff[day, j]
            price, binary, residual = transform(c, scale, s64)
            result[col] = price
            if details:
                check(transform(c, F(1), 1.0)[:2] == (c, c), "identity")
                stat = stats.setdefault((phase, j), dict(n=0, changed=0, disagreements=0, ties=0,
                                        min_shift=None, max_shift=None, worst_error=F(-1)))
                shift = F(10000 * (price - c), c)
                effect = abs(residual) * 10000 / c
                stat["n"] += 1
                stat["changed"] += int(price != c)
                stat["disagreements"] += int(binary != price)
                stat["ties"] += int(abs(residual) == F(1, 2))
                if stat["min_shift"] is None or shift < stat["min_shift"]:
                    stat["min_shift"] = shift
                if stat["max_shift"] is None or shift > stat["max_shift"]:
                    stat["max_shift"] = shift
                if effect > stat["worst_error"]:
                    stat.update(worst_error=effect, date=day, security_id=sid, source_cents=c, rounded=price)
                if price != binary:
                    differences.append(dict(phase=phase, date=day, security_id=sid, regime=j,
                                            source_cents=c, cents=price, binary_cents=binary))
        if phase != "conditional_close":
            key = day, sid
            point = (c, result["m0_cents"], result["m1_cents"], result["m2_cents"])
            if key in visible:
                typ = "signal" if phase == "close" else "execution"
                overlaps[typ + "_shared"] += 1
                if visible[key][0] is not None and c is not None:
                    check(visible[key] == point, "price mismatch", day, sid)
                    overlaps[typ + "_both_known"] += 1
                elif (visible[key][0] is None) != (c is None):
                    overlaps[typ + "_one_known"] += 1
                else:
                    overlaps[typ + "_neither_known"] += 1
            if c is not None or key not in visible:
                visible[key] = point
        rows.append(result)
    return rows, differences, stats, overlaps


def truncate(raw, through):
    return {name: [r for r in rows if r.get("date", r.get("signal")) <= through]
            for name, rows in raw.items()}


def prefix_checks(raw, rows):
    ends = sorted(r["date"] for r in raw["scale"] if r["regime"] == "0" and
                  (r["signal"] == "1" or r["next_close"] == "1"))
    check(len(set(ends)) == len(ends) == 24, "prefixes")
    audit = []
    for end in ends:
        short = truncate(raw, end)
        got = convert(short)[0]
        check(got == [r for r in rows if r["date"] <= end], "prefix", end)
        audit.append(dict(through=end, dates=len(short["scale"]) // 3,
                          rows=len(got), prefix_sha256=row_id(got)))
    return audit


def main(folder):
    check(file_id(DIR / "PRICE_PROTOCOL.md") == "9c4688b39b5f50295b66a3e6ebe5580bf5a4f4fb5c8dd946fdbd05bc48907b7c" and
          file_id(DIR / "PRICE_ADMISSION.md") == "297680af55eba725a04cb5aee5270c1fd07de61a43e8efb21ea24bf0dee46417", "scope")
    raw = inputs()
    rows, differences, stats, overlaps = convert(raw, True)
    check(overlaps["signal_shared"] == 435 and overlaps["signal_both_known"] == 434 and
          overlaps["signal_neither_known"] == 1 and overlaps["execution_shared"] == 490, "stitches")
    checks = prefix_checks(raw, rows)
    bounds = []
    for (phase, regime), s in sorted(stats.items()):
        bounds.append(dict(phase=phase, regime=regime, known=s["n"], changed=s["changed"],
                           binary_diff=s["disagreements"], ties=s["ties"], min_shift_bp=s["min_shift"],
                           max_shift_bp=s["max_shift"], max_abs_rounding_bp=s["worst_error"],
                           date=s["date"], security_id=s["security_id"],
                           source_cents=s["source_cents"], price_cents=s["rounded"]))
    by_status = Counter((r["phase"], r["status"]) for r in rows)
    check(Counter(r["phase"] for r in rows) ==
          dict(signal=490, close=10319, execution=490, conditional_close=3), "scope")
    folder.mkdir(exist_ok=False, parents=True)
    write(folder, "prices", rows, COLUMNS)
    write(folder, "sensitivity", bounds)
    write(folder, "prefixes", checks)
    write(folder, "binary", differences,
          ["phase", "date", "security_id", "regime", "source_cents", "cents", "binary_cents"])
    meta = dict(id=RULE, base=BASE, protocol=PROTOCOL, admission="9bd9889b0579d70125cbed64d9b310aea841e689",
                source_files=PINS, overlaps=overlaps,
                rows={k[0] + "/" + k[1]: v for k, v in by_status.items()},
                sha256={p.name: file_id(p) for p in folder.glob("*.csv")},
                account_runs=0, account_use="NOT_GRANTED")
    (folder / "manifest.json").write_text(json.dumps(meta, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print("MATCH", meta["rows"], dict(overlaps), "binary differences", len(differences))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
