"""Rebuild the exact S02 features and issuer links without computing outcomes."""

import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/stage_close/s02"))
import build


def restore_exact(name, table, manifest):
    target = build.LOCAL / name
    expected = manifest["outputs"][target.relative_to(ROOT).as_posix()]
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        scratch = Path(directory) / name
        table.to_parquet(scratch, index=False, compression="zstd")
        actual = build.digest(scratch)
        if actual != expected:
            raise ValueError(f"{name}: expected {expected}, got {actual}")
        if target.exists() and build.digest(target) != expected:
            raise ValueError(f"Existing file differs: {target}")
        if not target.exists():
            scratch.rename(target)
    print(f"{name}: {len(table)} rows, {target.stat().st_size} bytes, {expected}")


def price_features(admitted, dates, quotes):
    positions = {date: i for i, date in enumerate(dates.index)}
    rows = []
    for row in admitted.itertuples(index=False):
        last = positions[row.signal_date]
        values = quotes[row.provider_ticker].iloc[last - 252:last + 1].to_numpy()
        assert len(values) == 253 and (values > 0).all() and np.isfinite(values).all()
        momentum = [float(values[-1] / values[-1 - lag] - 1) for lag in (21, 63, 126, 252)]
        volatility = [
            float(np.std(values[-lag:] / values[-lag - 1:-1] - 1, ddof=1) * np.sqrt(252))
            for lag in (21, 63)
        ]
        drawdown = float(values[-1] / np.max(values[-252:]) - 1)
        rows.append((row.signal_date, row.security_id, *momentum, *volatility, drawdown))
    return pd.DataFrame(rows, columns=["signal_date", "security_id", *build.FEATURES])


def main():
    manifest = build.load_json("build_manifest.json")
    panel_path = build.LOCAL / "eligibility.parquet"
    if build.digest(panel_path) != manifest["outputs"][panel_path.relative_to(ROOT).as_posix()]:
        raise ValueError("Unexpected S02 eligibility version")
    for path, expected in manifest["input_hashes"].items():
        if build.digest(ROOT / path) != expected:
            raise ValueError(f"Unexpected input version: {path}")
    panel = pd.read_parquet(panel_path)
    admitted = panel.loc[panel.analytical_eligible]
    protocol = build.load_json("protocol.json")
    assert protocol["warmup_sessions_including_signal"] == 253
    dates = build.load_calendar().loc[:admitted.signal_date.max()]
    aliases = admitted[["ticker"]].drop_duplicates()
    quotes, _ = build.load_quotes(dates, aliases, protocol)
    restore_exact("price_features.parquet", price_features(admitted, dates, quotes["adj_close"]), manifest)
    restore_exact("conditional_v1_cik_bridge.parquet", build.add_v1_candidate_cik(panel), manifest)


if __name__ == "__main__":
    main()
