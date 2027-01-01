from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HQ = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(HQ))

from r176 import feed
from r176.results.sol_2.api import decode, encode, load, save, study


class SnapshotTests(unittest.TestCase):
    def test_all_closings_roundtrip_and_budget(self):
        for k in range(81):
            with self.subTest(k=k):
                original = feed.first(k)
                state = original["state"]
                self.assertEqual(state["cash"], 35_900_000_000 - k * 100_100_000)
                self.assertEqual(state["fees"], 24_000_000 + k * 100_000)
                encoded = encode(original)
                self.assertEqual(decode(encoded), original)
                self.assertEqual(encode(decode(encoded)), encoded)
                reversed_state = dict(reversed(tuple(state.items())))
                reordered = dict(reversed(tuple((original | {"state": reversed_state}).items())))
                self.assertEqual(encode(reordered), encoded)
                self.assertEqual(original, feed.first(k))
        self.assertEqual(study(), {
            "snapshots": 81,
            "cash_min": 27_892_000_000,
            "cash_max": 35_900_000_000,
            "excess_micro": 24_076_000_000,
            "extra_qty_min": 241,
            "extra_qty_max": 241,
        })
        self.assertEqual(24_076_000_000 // 100_100_000, 240)

    def test_reject_duplicate_keys_even_with_original_value_last(self):
        encoded = encode(feed.first(40))
        for item, replacement in (
            ('"format":"R176/1"', '"format":"R176/1","format":"R176/1"'),
            ('"sale_A":7992000000', '"sale_A":0,"sale_A":7992000000'),
        ):
            with self.subTest(item=item):
                self.assertIn(item, encoded)
                damaged = encoded.replace(item, replacement, 1)
                self.assertEqual(json.loads(damaged), json.loads(encoded))
                with self.assertRaises(ValueError):
                    decode(damaged)

    def test_reject_economic_damage_even_with_same_nav(self):
        original = feed.first(80)
        damaged = deepcopy(original)
        state = damaged["state"]
        state["cash"] += state["due"].pop("sale_A")
        state["paid"].append("sale_A")
        self.assertEqual(feed.nav(state, damaged["prices"]), feed.nav(original["state"], original["prices"]))
        with self.assertRaises(ValueError):
            encode(damaged)
        with self.assertRaises(ValueError):
            decode(json.dumps(damaged))

    def test_reject_wrong_units_missing_zero_and_future_fields(self):
        original = feed.first(40)
        state = original["state"]
        cases = {
            "cash in nano": original | {"state": state | {"cash": state["cash"] * 1000}},
            "price in dollars": original | {"prices": original["prices"] | {"I": 100}},
            "fee off by one": original | {"state": state | {"fees": state["fees"] + 1}},
            "missing zero": original | {"state": state | {"qty": {k: v for k, v in state["qty"].items() if k != "M"}}},
            "float cash": original | {"state": state | {"cash": float(state["cash"])}},
            "boolean zero": original | {"state": state | {"qty": state["qty"] | {"M": False}}},
            "bool month": original | {"month": True},
            "future payment": original | {"early": False},
            "future price": original | {"state": state | {"bp": 0}},
            "wrong schema": original | {"format": "R160"},
        }
        for reason, damaged in cases.items():
            with self.subTest(reason=reason):
                with self.assertRaises(ValueError):
                    encode(damaged)
                with self.assertRaises(ValueError):
                    decode(json.dumps(damaged))

    def test_file_roundtrip_in_another_process_and_no_overwrite(self):
        snapshot = feed.first(80)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "first.json"
            save(path, snapshot)
            expected = encode(snapshot).encode("utf-8")
            self.assertEqual(path.read_bytes(), expected)
            self.assertEqual(load(path), snapshot)
            with self.assertRaises(FileExistsError):
                save(path, feed.first(0))
            self.assertEqual(path.read_bytes(), expected)
            self.assertEqual(list(Path(work).iterdir()), [path])

            worker = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from r176.results.sol_2.api import encode, load
sys.stdout.buffer.write(encode(load(Path(sys.argv[2]))).encode("utf-8"))
"""
            reply = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-c", worker, str(HQ), str(path)],
                capture_output=True, check=True,
            )
            self.assertEqual(reply.stdout, expected)

    def test_invalid_utf8_and_truncated_json(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "damaged.json"
            for data in (b'{"format":"\xff"}', encode(feed.first(0)).encode("utf-8")[:-1]):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    load(path)
            missing = path.with_name("missing.json")
            with self.assertRaises(ValueError):
                save(missing, {})
            self.assertFalse(missing.exists())
