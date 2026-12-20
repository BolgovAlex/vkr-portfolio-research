"""Independent Sol 1 fixture check using integer cents and micro-USD."""

import csv
import hashlib
import io
import json
import sys
from collections import defaultdict
from fractions import Fraction
from math import ceil, floor
from pathlib import Path

MANIFEST = Path("research/hq_reviews/r20/results/sol_1/manifest.json")
MANIFEST_SHA = "a30d8c2be6b2936e90edcaba86c45723eb8d10a2e975f840ac668aa38976aea7"
KEY = ("model", "signal", "security_id")
FE = "CUSIP.337932107"
MICROS = 1_000_000
MICROS_PER_CENT_WITH_FEE = 10_003


def table(root, pin, key_fields):
    data = (root / pin["path"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == pin["sha256"], pin["path"]
    result = {}
    for row in csv.DictReader(io.StringIO(data.decode("utf-8"), newline="")):
        key = tuple(row[field] for field in key_fields)
        assert key not in result, key
        result[key] = row
    assert len(result) == pin["rows"], pin["path"]
    return result


def whole(value):
    quantity = Fraction(value)
    assert quantity.denominator == 1, value
    return quantity.numerator


def usd(micros):
    return f"{micros // MICROS}.{micros % MICROS:06d}"


def main(root):
    manifest_bytes = (root / MANIFEST).read_bytes()
    assert hashlib.sha256(manifest_bytes).hexdigest() == MANIFEST_SHA
    manifest = json.loads(manifest_bytes)
    pins = manifest["input_files"]
    instruments = table(root, pins["instruments.csv"], KEY)
    targets = table(root, pins["expected_targets.csv"], KEY)
    balances = table(root, pins["balances.csv"], KEY[:2])
    assert instruments.keys() == targets.keys()
    packets = defaultdict(list)
    for key, row in instruments.items():
        held = whole(row["held_shares"])
        target = whole(targets[key]["target_shares"])
        status = targets[key]["rule_status"]
        assert min(held, target) >= 0, key
        assert status == "CELL" or status == "HOLD" and held == target > 0, key
        mark = Fraction(row["mark_usd"])
        assert mark > 0, key
        raw = target - held
        cents = floor(mark * 105) if raw > 0 else ceil(mark * 95) if raw < 0 else 0
        assert raw == 0 or cents > 0, key
        packets[key[:2]].append((key, raw, cents))

    assert packets.keys() == balances.keys()
    calculated = {}
    for state in sorted(packets, key=lambda key: (key[1], key[0])):
        packet = packets[state]
        cash = whole(Fraction(balances[state]["settled_usd"]) * MICROS)
        assert cash >= 0, state
        raw_reserve = MICROS_PER_CENT_WITH_FEE * sum(
            quantity * cents for _, quantity, cents in packet if quantity > 0
        )
        scaled_cash = min(cash, raw_reserve)
        submitted_reserve = buy_count = sell_count = 0
        for key, raw, cents in packet:
            sent = raw if raw <= 0 else raw * scaled_cash // raw_reserve
            calculated[key] = (raw, sent, Fraction(cents, 100) if sent else None)
            submitted_reserve += max(sent, 0) * cents * MICROS_PER_CENT_WITH_FEE
            buy_count += sent > 0
            sell_count += sent < 0
        assert submitted_reserve <= cash, state
        multiplier = str(Fraction(scaled_cash, raw_reserve)) if raw_reserve else None
        print(json.dumps(dict(model=state[0], signal=state[1], keys=len(packet),
                              cash_usd=usd(cash), raw_reserve_usd=usd(raw_reserve),
                              submitted_reserve_usd=usd(submitted_reserve),
                              multiplier=multiplier, buys=buy_count, sells=sell_count,
                              nonzero=buy_count + sell_count), sort_keys=True))

    expected = table(root, manifest["expected_only"], KEY)
    assert calculated.keys() == expected.keys()
    for key, row in expected.items():
        limit = row["published_control_limit_usd"]
        reference = (whole(row["control_raw_signed"]), whole(row["published_control_sent_signed"]),
                     Fraction(limit) if limit else None)
        assert calculated[key] == reference, (key, calculated[key], reference)
    nonzero = sum(sent != 0 for _, sent, _ in calculated.values())
    assert (len(calculated), len(packets), nonzero) == (106, 6, 64)
    print(f"PASS keys={len(calculated)} packets={len(packets)} nonzero={nonzero}")
    for key in sorted(calculated):
        if (key[0], key[2]) == ("H", FE):
            raw, sent, limit = calculated[key]
            print(json.dumps(dict(model=key[0], signal=key[1], security_id=FE,
                                  held_shares=whole(instruments[key]["held_shares"]),
                                  target_shares=whole(targets[key]["target_shares"]),
                                  raw=raw, submitted=sent, limit_usd=str(limit),
                                  reserve_usd=usd(whole(limit * sent * MICROS_PER_CENT_WITH_FEE * 100))),
                             sort_keys=True))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd())
