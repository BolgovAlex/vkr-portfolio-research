"""Вымышленные сигналы для проверки публичного интерфейса"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r134.results.sol_4.model import TrainingDate
from r135.results.sol_4 import api


def sample():
    history = (
        TrainingDate("2010-01-29", np.array([[1., 0.1, 0.2, 0.1]]), (1,), np.array([1.])),
        TrainingDate(
            "2010-02-26",
            np.array([[2., 0.3, 0.1, 0.6], [3., 0.5, 0.3, 1.5], [4., 0.9, 0.7, 3.6]]),
            (2, 3, 4), np.zeros(3),
        ),
    )
    return {
        "day": "2010-03-31", "link_ok": True, "link_train": history,
        "link_features": np.array([[1., 0.1, 0.2, 0.1], [4., 0.9, 0.7, 3.6]]),
    }


class InterfaceTest(unittest.TestCase):
    def test_closed_gate_needs_no_arrays(self):
        self.assertEqual(api.predict({"link_ok": False}), {})

    def test_columns_weights_and_initial_frequency(self):
        s = sample()
        with patch.object(api, "logistic", return_value=np.array([0.6, 0.4])) as run:
            predictions = api.predict(s)
        self.assertEqual(tuple(predictions), ("vol_only", "age_vol"))
        for model, cols in (("vol_only", [1]), ("age_vol", [0, 1])):
            arguments = run.call_args_list[("vol_only", "age_vol").index(model)].args
            x, y, w, current, rate = arguments
            np.testing.assert_array_equal(x, np.vstack([v.features for v in s["link_train"]])[:, cols])
            np.testing.assert_array_equal(y, [1, 0, 0, 0])
            np.testing.assert_allclose(w, [1, 1 / 3, 1 / 3, 1 / 3])
            self.assertAlmostEqual(rate, 0.5)
            np.testing.assert_array_equal(current, s["link_features"][:, cols])

    def test_forecast_does_not_change_with_forbidden_fields(self):
        s = sample()
        before = s["link_features"].copy()
        first = api.predict(s)
        second = api.predict(s | {"actual": [1., -1.], "lost": [1, 0], "next_ready": False, "order": None})
        for name in first:
            self.assertGreater(first[name][0], first[name][1])
            np.testing.assert_array_equal(first[name], second[name])
        np.testing.assert_array_equal(before, s["link_features"])

    def test_equal_or_later_training_end_is_rejected(self):
        s = sample()
        for day in ("2010-02-26", "2010-02-25"):
            with self.subTest(day=day), self.assertRaisesRegex(ValueError, "LINK_TRAIN_CUTOFF"):
                api.predict(s | {"day": day})

    def test_one_class_cannot_be_a_live_link_signal(self):
        s = sample()
        with self.assertRaisesRegex(ValueError, "LINK_TRAIN_ONE_CLASS"):
            api.predict(s | {"link_train": s["link_train"][:1]})


if __name__ == "__main__":
    unittest.main()
