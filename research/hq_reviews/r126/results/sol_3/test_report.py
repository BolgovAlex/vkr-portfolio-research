"""Авторские проверки префикса и публикации на вымышленных фазах"""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from run import audit, check_prefix, feed
from test_api import event, frame, fund


class ReportTests(unittest.TestCase):
    def test_altered_future_does_not_change_prefix_or_export_individual_values(self):
        synthetic = Path("unused-synthetic")
        marker = "2468013579/17"
        ticker = "CBE-201211"
        p = event("2012-11-30", ticker=ticker)
        r = event("2012-12-03", ticker=ticker, state="REPLACED", cash_claim=marker)
        candidate = fund(ticker, "CUSIP.ZZ0000001")
        frames = [
            frame("2012-10-31", [ticker], funds=[candidate]),
            frame("2012-11-30", [ticker], [p], [candidate]),
            frame("2012-12-31", events=[r], funds=[candidate]),
        ]

        def stream(asof, root, *, include):
            self.assertEqual(root, synthetic)
            self.assertEqual(include, ("funds",))
            return (item for item in frames if item["day"] <= asof)

        with patch.object(feed, "frames", side_effect=stream):
            prefix = audit(synthetic, "2012-11-30")
            full = audit(synthetic, "2012-12-31")
        proof = check_prefix(full, prefix, "2012-11-30")
        self.assertEqual((proof["status"], proof["cbe_last_state"]), ("MATCH", "PENDING"))
        self.assertEqual([row["phase_state"] for row in full["phases"]], ["PENDING", "REPLACED"])
        self.assertEqual(full["months"][-1]["fund_candidate_retained"], 1)
        self.assertNotIn(marker, json.dumps(full))
        self.assertNotIn("CUSIP.ZZ0000001", json.dumps(full))
        self.assertNotIn("synthetic/event", json.dumps(full))
