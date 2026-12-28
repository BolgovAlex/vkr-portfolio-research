"""Perturb released development rows later than each S09 signal."""

from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from tools import s06_paths
from tools.s09 import m03_long_common as common
from tools.s09 import m03_long_entry_probe as entry
from tools.s09 import released_2020_crosscheck as released
from tools.stage_close.s03 import file_info


DAYS = (date(2017, 3, 31), date(2018, 3, 29), date(2019, 2, 28))
CFO = "reported_operating_cashflow_total_to_assets_end"


def observed_signal(day, signal, mutate):
    timestamp = pd.Timestamp(day)
    read_parquet = pd.read_parquet
    counts = {}
    mutations = {
        released.BARS: (
            "future_adjusted_prices",
            "session_date",
            timestamp,
            "adjusted_close_archive",
            2,
            None,
        ),
        released.ADMISSIONS: (
            "future_admissions",
            "signal_date",
            timestamp,
            "membership_available_at_utc",
            None,
            pd.Timedelta(days=10),
        ),
        released.WINDOWS: (
            "future_windows",
            "signal_date",
            timestamp,
            "first_session",
            None,
            pd.Timedelta(days=7),
        ),
        entry.CFO_PROVENANCE: ("future_cfo_non_null", "signal_date", day.isoformat(), CFO, None, 100),
    }

    def read(path, *args, **kwargs):
        frame = read_parquet(path, *args, **kwargs)
        if not mutate or path not in mutations:
            return frame
        label, date_field, limit, value_field, scale, change = mutations[path]
        mask = frame[date_field].gt(limit) & frame[value_field].notna()
        if scale is not None:
            mask &= frame[value_field].ne(0)
            frame.loc[mask, value_field] *= scale
        else:
            frame.loc[mask, value_field] += change
        counts[label] = int(mask.sum())
        return frame

    with patch.object(pd, "read_parquet", read):
        one_signal = {day: signal}
        windows = common.scenario_windows(one_signal, {"historical_sessions": 253}, entry.START, entry.END)
        eligible, coverage = entry.nominations(one_signal)
        ids, history = windows[day]
        assert ids == eligible[day]
        features = s06_paths.market_features(history)
        cfo = pd.read_parquet(
            entry.CFO_PROVENANCE,
            filters=[
                ("signal_date", ">=", entry.START.isoformat()),
                ("signal_date", "<", entry.END.isoformat()),
            ],
        )
        cfo_features = s06_paths.available_cfo(cfo, day.isoformat(), list(ids), np.array([0, 1, 2]))
    assert history.shape == (253, len(ids))
    if mutate:
        assert len(counts) == len(mutations) and all(count > 0 for count in counts.values())
    values = {
        "ids": json.dumps(ids).encode(),
        "history": history.tobytes(),
        "features": features.tobytes(),
        "coverage": json.dumps(coverage[day.isoformat()], sort_keys=True).encode(),
        "cfo_features": cfo_features.tobytes(),
    }
    return values, counts, len(ids)


def main():
    _, tape = entry.stage_inputs()
    results = []
    for day in DAYS:
        baseline, _, size = observed_signal(day, tape[2][day], mutate=False)
        altered, counts, altered_size = observed_signal(day, tape[2][day], mutate=True)
        assert size == altered_size and baseline == altered, day
        results.append(
            {
                "signal": day.isoformat(),
                "eligible_names": size,
                "historic_sessions": 253,
                "changed_future_rows": counts,
                "unchanged_sha256": {k: sha256(v).hexdigest() for k, v in baseline.items()},
            }
        )
    inputs = (
        released.BARS,
        released.ADMISSIONS,
        released.WINDOWS,
        entry.CFO_PROVENANCE,
        Path(common.__file__),
        Path(entry.__file__),
        Path(s06_paths.__file__),
        Path(__file__),
    )
    print(json.dumps({"results": results, "inputs": [file_info(path) for path in inputs]}, indent=2))


if __name__ == "__main__":
    main()
