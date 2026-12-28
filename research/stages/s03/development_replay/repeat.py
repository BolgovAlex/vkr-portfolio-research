"""Repeat the released S03 selection and audit an additional printed 10-K."""

from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from tools.data_foundation import s03_fundamental_expansion as s03
from tools.stage_close.s03 import file_info, load_json


FOLDER = Path(__file__).resolve().parent
RELEASES = ("s03_fundamental_expansion", "s03_fundamental_expansion_early")


def check_release(release, identity):
    root = FOLDER.parent / release.removeprefix("s03_")
    inputs = [
        root / name
        for name in (
            "annual_versions.parquet",
            "features_development.parquet",
            "provenance_development.parquet",
            "sources.json",
        )
    ]
    versions = pd.read_parquet(inputs[0])
    known_sources = {row["issuer_cik"] for row in load_json(inputs[3])}
    if release.endswith("_early"):
        early_sources = root / "early_sources.json"
        known_sources.update(row["issuer_cik"] for row in load_json(early_sources))
        inputs.append(early_sources)
    panel, lineage = s03.make_panel(identity, versions, known_sources)
    pd.testing.assert_frame_equal(panel, pd.read_parquet(inputs[1]))
    pd.testing.assert_frame_equal(lineage, pd.read_parquet(inputs[2]))
    dates = s03.verify(identity, versions, known_sources, panel, lineage)
    result = {
        "release": release,
        "signal_rows": len(identity),
        "monthly_dates": identity.signal_date.nunique(),
        "version_rows": len(versions),
        "lineage_rows": len(lineage),
        "observed_values": int(lineage.status.eq("observed").sum()),
        "future_data_control_dates": dates,
        "inputs": [file_info(path) for path in inputs],
    }
    return result, versions


def source_ratios(filing):
    assets = Decimal(filing["assets"])
    values = (
        filing["cash"],
        filing["liabilities"],
        filing["ppe_capex"],
        filing["cfo"] - filing["ppe_capex"],
    )
    return dict(
        zip(
            ("cash_to_assets", "liabilities_to_assets", "capex_to_assets", "free_cash_flow_to_assets"),
            (float(Decimal(value) / assets) for value in values),
            strict=True,
        )
    )


def verified_filing(versions, filing, expected):
    saved = versions.loc[versions.issuer_cik.eq(filing["cik"]) & versions.accession.eq(filing["accession"])]
    assert saved.source_filed.unique().tolist() == [filing["source_filed"]]
    assert saved.period_end.unique().tolist() == [filing["period_end"]]
    assert set(saved.feature) == set(expected)
    for row in saved.itertuples(index=False):
        np.testing.assert_allclose(row.value, expected[row.feature], rtol=0, atol=1e-15)
    return saved


def candidate_impact(identity, versions, filing, ratios):
    saved = verified_filing(versions, filing, {"cash_to_assets": ratios["cash_to_assets"]})
    candidate = pd.DataFrame(
        [
            {
                **saved.iloc[0].to_dict(),
                "feature": key,
                "value": ratios[key],
                "source_kind": "manual_primary_statement_diagnostic",
                "components_json": json.dumps(
                    {"diagnostic_filing": filing["accession"], "feature": key}, sort_keys=True
                ),
                "version_id": sha256(f"{filing['accession']}|{key}|manual audit".encode()).hexdigest(),
            }
            for key in ("liabilities_to_assets", "capex_to_assets", "free_cash_flow_to_assets")
        ]
    )
    cohort = identity.loc[identity.issuer_cik.eq(filing["cik"])]
    history = versions.loc[versions.issuer_cik.eq(filing["cik"])]
    known = {filing["cik"]}
    old, _ = s03.make_panel(cohort, history, known)
    augmented, lineage = s03.make_panel(cohort, pd.concat([history, candidate], ignore_index=True), known)
    added = lineage.loc[
        lineage.version_id.isin(candidate.version_id), ["signal_date", "security_id", "feature"]
    ]
    assert cohort.signal_date.min() >= filing["source_filed"]
    assert len(added) == int(
        (old[list(s03.DEFINITIONS)].isna() & augmented[list(s03.DEFINITIONS)].notna()).sum().sum()
    )
    return added.to_dict(orient="records")


def main():
    identity = pd.read_parquet(s03.BASE, columns=s03.IDENTITY)
    assert identity.signal_date.max() <= "2021-12-31"
    reports = []
    for release in RELEASES:
        report, versions = check_release(release, identity)
        reports.append(report)
    sources = load_json(FOLDER / "sources.json")
    apple, compuware = sources["apple"], sources["compuware"]
    verified_filing(versions, apple, source_ratios(apple))
    compuware_ratios = source_ratios(compuware)
    result = {
        "released_selection": reports,
        "inputs": [
            file_info(path)
            for path in (s03.BASE, Path(s03.__file__), FOLDER / "sources.json", Path(__file__))
        ],
        "apple_primary_control": source_ratios(apple),
        "compuware_primary_ratios": compuware_ratios,
        "compuware_additional_values_under_existing_join": candidate_impact(
            identity, versions, compuware, compuware_ratios
        ),
        "scope": "Observed early financial statements and prepared development snapshots through 2021. Experimental addition isolated from released rows; no model fit, outcomes or execution.",
    }
    (FOLDER / "result.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
