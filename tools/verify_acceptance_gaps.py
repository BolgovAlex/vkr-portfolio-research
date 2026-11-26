"""Verify the completion-gap register without interpreting open gaps as failures."""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    path = ROOT / "research/submission/acceptance_gaps.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    markdown = (ROOT / "research/submission/ACCEPTANCE_GAPS.md").read_text(encoding="utf-8")
    assert data["package_status"] == "ready_for_external_review_not_final_submission"
    assert data["source_main_commit"] == "26944252cd79bb42235db5d534120e043d680428"
    gaps = data["gaps"]
    assert len(gaps) == 10
    ids = [row["id"] for row in gaps]
    assert len(ids) == len(set(ids))
    expected = {
        "M05-INDEPENDENT-YEAR",
        "M05-POWER",
        "M07-S01",
        "M08-U1",
        "M08-SECOND-READER",
        "M08-ADAPTIVE-RISK",
        "M10-REPRODUCTION",
        "M09-R3",
        "M09-CONTRIBUTION-ALIGNMENT",
        "M10-FORMAL",
    }
    assert set(ids) == expected
    allowed = {"blocked", "cannot_certify", "not_evaluated", "partial", "open"}
    assert all(row["status"] in allowed for row in gaps)
    assert all(row["fact"] and row["next"] for row in gaps)
    power = next(row for row in gaps if row["id"] == "M05-POWER")
    assert "0.776393202250" in power["fact"]
    assert "fixed annual terminal-loss limit" in power["fact"]
    assert "not adaptive-policy VaR" in power["fact"]
    for phrase in (
        "Это аудит мощности, а не VaR адаптивной политики",
        "M08, второй читатель",
        "M09, научный вклад",
    ):
        assert phrase in markdown
    assert "пакет готов для внешнего рецензирования" in markdown.casefold()
    assert not any(row["status"] == "closed" for row in gaps)
    print(
        json.dumps(
            {
                "status": "ok",
                "gaps": len(gaps),
                "participant_actions": sum(row["kind"].endswith("_action") for row in gaps),
                "autonomous_next": [row["id"] for row in gaps if row["kind"] == "autonomous"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
