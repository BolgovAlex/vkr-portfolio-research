"""Авторские проверки публичного интерфейса статических срезов."""

from copy import deepcopy
import json
import unittest

from feed import select


def sample(phase="close"):
    active = [f"TEST.{number:02d}" for number in range(16, 0, -1)]
    signal = "2021-07-30"
    day = "2021-08-31" if phase == "close" else signal
    schedule = {
        "year": "2021", "signal": signal, "next_session": "2021-08-02",
        "end": "2021-08-31", "slot": "8", "replaced": "0",
    }
    rows = []
    for rank, code in enumerate(active, 1):
        row = {
            "year": "2021", "signal": signal, "security_id": code, "ordinal": str(rank),
            "rows": "1", "status": "CONDITIONAL", "reason": "OK", "cents": str(1_000 + rank),
        }
        if phase == "close":
            row.update(date=day, event_rows="0")
        rows.append(row)
    rows.append(rows[0] | {"security_id": "TEST.PREVIOUS", "ordinal": ""})
    return {
        "year": "2021", "signal": signal, "date": day, "active": active,
        "phase": phase, "schedule": schedule, "rows": rows,
    }


class PriceFeedTests(unittest.TestCase):
    def assert_stop(self, query, key, reason):
        self.assertEqual(select(query), {"status": "STOP", "issues": [{"key": key, "reason": reason}]})

    def test_exact_shape_order_and_quote_partition_for_both_phases(self):
        for phase in ("mark", "close"):
            with self.subTest(phase=phase):
                query = sample(phase)
                query["rows"][-1].update(status="UNKNOWN", reason="BASIS", cents="")
                response = select(query)
                self.assertEqual(response, {
                    "status": "OK", "year": "2021", "signal": query["signal"], "date": query["date"],
                    "active": query["active"],
                    "payload": {
                        "ids": sorted(query["active"] + ["TEST.PREVIOUS"]),
                        "cents": {code: 1_000 + rank for rank, code in enumerate(query["active"], 1)},
                        "missing": {"TEST.PREVIOUS": "BASIS"},
                    },
                })
                self.assertEqual(json.loads(json.dumps(response, allow_nan=False)), response)

    def test_explicit_active_gap_differs_from_absence_of_active_row(self):
        query = sample()
        first = query["rows"][0]
        code = first["security_id"]
        first.update(status="UNKNOWN", reason="UNKNOWN_CONDITION", cents="", rows="0", event_rows="")
        response = select(query)
        self.assertEqual(response["status"], "OK")
        self.assertIn(code, response["payload"]["ids"])
        self.assertNotIn(code, response["payload"]["cents"])
        self.assertEqual(response["payload"]["missing"], {code: "UNKNOWN_CONDITION"})
        query["rows"].pop(0)
        self.assert_stop(query, code, "MISSING_ACTIVE_ROW")

    def test_duplicate_and_wrong_identity_stop(self):
        for phase, field, value in (
            ("mark", "signal", "2021-08-31"),
            ("mark", "year", "2019"),
            ("close", "date", "2021-09-01"),
            ("close", "signal", "2021-08-31"),
        ):
            with self.subTest(phase=phase, field=field):
                query = sample(phase)
                query["rows"][0][field] = value
                self.assert_stop(query, query["active"][0], "ROW_KEY_MISMATCH")
        query = sample()
        query["rows"].append(dict(query["rows"][0]))
        self.assert_stop(query, query["active"][0], "DUPLICATE_SECURITY")

    def test_rank_substitutions_stop(self):
        query = sample()
        query["rows"][0]["ordinal"], query["rows"][1]["ordinal"] = "2", "1"
        self.assert_stop(query, query["active"][0], "ORDINAL_MISMATCH")
        query = sample()
        query["rows"][-1]["ordinal"] = "16"
        self.assert_stop(query, "TEST.PREVIOUS", "ORDINAL_MISMATCH")
        query = sample()
        query["active"][1] = query["active"][0]
        self.assert_stop(query, "active", "INVALID_ACTIVE_COMPOSITION")

    def test_scope_and_schedule_boundaries(self):
        query = sample()
        self.assertEqual(select(query)["status"], "OK")
        self.assert_stop(query | {"date": "2021-09-01"}, "date", "DATE_OUTSIDE_PHASE")
        self.assert_stop(query | {"date": "2021-07-31"}, "date", "DATE_OUTSIDE_PHASE")
        self.assert_stop(query | {"date": "20210831"}, "date", "INVALID_DATE")
        self.assert_stop(
            query | {"schedule": query["schedule"] | {"signal": "2021-08-31"}},
            "schedule", "SCHEDULE_KEY_MISMATCH",
        )
        self.assert_stop(
            query | {"schedule": query["schedule"] | {"end": "2021-08-01"}},
            "schedule", "INVALID_WINDOW_BOUNDS",
        )
        self.assert_stop(sample("mark") | {"date": "2021-08-31"}, "date", "DATE_OUTSIDE_PHASE")

    def test_corrected_signal_and_its_close_have_different_active_lists(self):
        incoming_mark = sample("mark")
        signal = "2021-08-31"
        incoming_mark.update(signal=signal, date=signal)
        incoming_mark["schedule"].update(
            signal=signal, next_session="2021-09-01", end="2021-09-30", slot="9", replaced="1",
        )
        outgoing_code = incoming_mark["active"][0]
        incoming_mark["active"][0] = "TEST.NEXT"
        incoming_mark["rows"][0] = incoming_mark["rows"][0] | {"security_id": "TEST.NEXT"}
        incoming_mark["rows"].append(incoming_mark["rows"][0] | {"security_id": outgoing_code, "ordinal": ""})
        for row in incoming_mark["rows"]:
            row["signal"] = signal
        outgoing_close = sample()
        previous = select(outgoing_close)
        revised = select(incoming_mark)
        self.assertEqual(previous["status"], "OK")
        self.assertEqual(revised["status"], "OK")
        self.assertEqual(previous["date"], revised["date"])
        self.assertEqual(previous["active"][0], outgoing_code)
        self.assertEqual(revised["active"][0], "TEST.NEXT")
        self.assert_stop(
            outgoing_close | {"active": incoming_mark["active"]}, outgoing_code, "ORDINAL_MISMATCH",
        )

    def test_price_status_and_count_validation(self):
        for patch, reason in (
            ({"cents": "0"}, "INVALID_CONDITIONAL_PRICE"),
            ({"cents": "12.5"}, "INVALID_CONDITIONAL_PRICE"),
            ({"rows": "2"}, "INVALID_CONDITIONAL_PRICE"),
            ({"rows": "-1"}, "INVALID_SOURCE_ROW_COUNT"),
            ({"event_rows": "-1"}, "INVALID_EVENT_ROW_COUNT"),
            ({"status": "UNKNOWN"}, "PRICE_WITH_UNCONFIRMED_STATUS"),
            ({"status": "UNEXPECTED"}, "INVALID_PRICE_STATUS"),
            ({"reason": ""}, "EMPTY_PRICE_REASON"),
        ):
            with self.subTest(patch=patch):
                query = sample()
                query["rows"][0].update(patch)
                self.assert_stop(query, query["active"][0], reason)
        query = sample()
        query["rows"][0].update(status="STOP", reason="ROW_UNSUPPORTED", cents="")
        self.assertEqual(select(query)["payload"]["missing"], {query["active"][0]: "ROW_UNSUPPORTED"})

    def test_permutation_and_repeated_calls_do_not_reuse_or_modify_state(self):
        original = sample()
        before = deepcopy(original)
        first = select(original)
        mark = sample("mark")
        mark["rows"][0].update(cents="2000")
        self.assertEqual(select(mark)["payload"]["cents"][mark["active"][0]], 2000)
        first["payload"]["cents"].clear()
        first["active"].pop()
        self.assertEqual(original, before)
        permuted = select(original | {"rows": list(reversed(original["rows"]))})
        self.assertEqual(select(original), permuted)
        self.assertEqual(permuted["payload"]["cents"][original["active"][0]], 1001)
        self.assertNotIn("issues", permuted)

    def test_corrupted_schema_has_no_partial_payload(self):
        self.assert_stop(sample() | {"unexpected": True}, "query", "INVALID_QUERY_SCHEMA")
        query = sample()
        query["rows"][0]["cents"] = 1001
        self.assert_stop(query, "rows", "INVALID_ROW_SCHEMA")
        query = sample()
        query["schedule"] = "2021-07-30"
        self.assert_stop(query, "schedule", "INVALID_SCHEDULE_SCHEMA")


if __name__ == "__main__":
    unittest.main()
