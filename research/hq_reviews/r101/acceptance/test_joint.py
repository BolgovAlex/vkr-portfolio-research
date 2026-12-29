import unittest

from joint import validate_sources


class SourceTest(unittest.TestCase):
    def setUp(self):
        signal = dict(signal_date="2020-01-31", security_id="CUSIP.00206R102")
        self.base = [
            [dict(signal, signal_at_utc="2020-01-31T23:00:00+00:00")],
            [signal],
            [signal],
            [signal],
            [dict(signal, date="2020-02-04", event_type="dividends")],
        ]

    def test_exact(self):
        validate_sources(*self.base)

    def test_same_month(self):
        for i in range(len(self.base)):
            data = list(self.base)
            data[i] = [dict(data[i][0], signal_date="2020-01-30")]
            with self.subTest(i=i), self.assertRaises(ValueError):
                validate_sources(*data)

    def test_orphan_or_duplicate(self):
        for i in (1, 2, 3, 4):
            for bad in ([dict(self.base[i][0], security_id="UNKNOWN")], self.base[i] * 2):
                data = list(self.base)
                data[i] = bad
                with self.subTest(i=i), self.assertRaises(ValueError):
                    validate_sources(*data)
