import hashlib
import io
import unittest

import extract as e
import numpy as np


class Inputs(unittest.TestCase):
    def setUp(self):
        self.k = np.array([2, 4, 8])
        self.full = np.array([True, False, True])
        self.r = np.array([9, 0, 60])
        self.state = np.array([1, 0, 1])
        self.strict = self.full.copy()

    def test_future_only(self):
        a = e.pre(self.k, self.full, self.r, 60)
        b = e.pre(
            np.array([2, 8, 11]),
            np.array([True, True, False]),
            np.array([9, 60, 0]),
            60,
        )
        for name in a:
            np.testing.assert_equal(a[name], b[name])
        for x in (self.strict, ~self.strict):
            c = e.post(self.k, x, x, np.ones(3, int), np.ones(3, int))
            self.assertListEqual(
                e.align(a, c)["strict"].tolist(), [bool(x[0]), bool(x[2])]
            )
            self.assertListEqual(a["run"].tolist(), [9, 60])

    def test_hash_before_decode(self):
        with self.assertRaisesRegex(ValueError, "hash"):
            e.unpack(b"invalid", "0" * 64)

    def test_manifest(self):
        data = "".join(
            "0" * 64 + "  monthly/" + m + ".npz\n" for m in e.MONTHS
        ).encode()
        self.assertEqual(len(e.manifest(data)), 600)
        for bad in [data + data, data[100:], b""]:
            with self.assertRaises(ValueError):
                e.manifest(bad)

    def test_minimal_fields(self):
        buf = io.BytesIO()
        np.savez(
            buf,
            key=self.k,
            full=self.full,
            p_run=self.r,
            strict=self.strict,
            quoted=self.strict,
            end_price=self.state,
            end_ret=self.state,
            start=252,
            end=273,
            n_sessions=21,
            other=np.array([None]),
        )
        data = buf.getvalue()
        cols, a, b, n = e.unpack(data, hashlib.sha256(data).hexdigest())
        self.assertNotIn("other", cols)
        self.assertEqual(a + n, b)

    def test_ambiguous(self):
        for k, r in [(np.array([2, 2, 8]), self.r), (self.k, np.array([9, 0, 61]))]:
            with self.assertRaises(ValueError):
                e.pre(k, self.full, r, 60)
        with self.assertRaises(ValueError):
            e.align(e.pre(self.k, self.full, self.r, 60), {"key": self.k[:2]})

    def test_missing_ret(self):
        with self.assertRaises(ValueError):
            e.post(self.k, self.strict, self.strict, self.state, np.array([1, 0, 2]))
        with self.assertRaises(ValueError):
            e.post(self.k, self.strict, self.strict, np.array([1, 0, 2]), self.state)

    def test_quoted_not_strict(self):
        v = e.post(
            self.k, np.zeros(3, bool), self.strict, np.array([2, 0, 1]), self.state
        )
        self.assertEqual(int(v["strict"].sum()), 0)
        self.assertEqual(int(v["quoted"].sum()), 2)

    def test_continuity(self):
        old = (self.k[self.full], np.array([9, 60]))
        e.sequence(old, self.k, self.r)
        for r in [self.r + 1, self.r * 0]:
            with self.assertRaises(ValueError):
                e.sequence(old, self.k, r)
        with self.assertRaises(ValueError):
            e.sequence(None, self.k, self.r)
