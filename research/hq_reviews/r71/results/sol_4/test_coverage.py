"""Искусственные ключи для авторской проверки ценовой карты."""

from unittest import TestCase

from price_coverage import coverage


def _window(signal, dates, securities, active_count):
    return {
        "signal": signal, "execution": dates[0], "end": dates[-1],
        "sessions": str(len(dates)), "active": str(active_count), "known": str(len(securities)),
        "daily_keys": str(len(dates) * len(securities)),
    }


def _layout():
    """Два вымышленных окна с одним общим пропуском и одним денежным ключом."""
    layout = {name: [] for name in ("windows", "sessions", "marks", "closes", "execution", "conditional", "events")}
    fixtures = [
        ("2020-01-02", ("2020-01-03", "2020-01-06", "2020-01-08"), ("SYN.A", "SYN.B")),
        ("2020-01-08", ("2020-01-09", "2020-01-10"), ("SYN.A",)),
    ]
    for signal, dates, securities in fixtures:
        layout["windows"].append(_window(signal, dates, securities, 1))
        layout["sessions"].extend({"signal": signal, "date": day} for day in dates)
        for sid in securities:
            inactive = sid == "SYN.B"
            layout["marks"].append({
                "signal": signal, "security_id": sid, "active": "0" if inactive else "1",
                "next_session": dates[0], "nominal_mark_admitted": "0" if inactive else "1",
                "strict_status": "UNKNOWN", "mark_status": "missing" if inactive else "model",
            })
            for day in dates:
                missing = inactive and day == dates[0]
                dividend = sid == "SYN.A" and day == "2020-01-06"
                row = {
                    "signal": signal, "date": day, "security_id": sid,
                    "admissible": "UNKNOWN" if missing or dividend else "OK",
                    "cash_failure": "" if missing else ("true" if dividend else "false"),
                    "basis_failure": "" if missing else "false",
                }
                layout["closes"].append(row)
                if day == dates[0]:
                    layout["execution"].append(row.copy())

    key = {"signal": "2020-01-02", "date": "2020-01-06", "security_id": "SYN.A"}
    layout["events"].append({
        **key, "event_type": "dividends", "source_status": "unresolved_cash_amount_or_payment",
        "cash_failure": "True", "basis_failure": "False", "usability": "STOP", "scheduled_date": "",
    })
    layout["conditional"].append({**key, "scenario": "PLAN_CLOSE_3", "scheduled": "2020-01-13"})
    return layout


class TestCoverage(TestCase):
    def test_marks_closes_and_execution_report_their_own_statuses(self):
        result = coverage(_layout())
        first, second = result["rows"]["coverage.csv"]
        self.assertEqual((first["marks_keys"], first["marks_unknown"]), (2, 1))
        self.assertEqual((first["closes_keys"], first["closes_unknown"]), (6, 2))
        self.assertEqual((first["execution_keys"], first["execution_unknown"]), (2, 1))
        self.assertEqual(first["first_close_availability_matches"], 2)
        self.assertEqual(second["conditional_keys"], 0)
        self.assertEqual(result["summary"]["market_execution"], "UNKNOWN")
        self.assertEqual(result["summary"]["closes_unknown_by_reason"], {"cash_failure": 1, "flags_missing": 1})
        gaps = result["rows"]["coverage_gaps.csv"]
        shared = [row for row in gaps if row["first_close_shared"]]
        self.assertEqual([row["source"] for row in shared], ["closes", "execution"])
        self.assertTrue(all(row["status"] == "UNKNOWN" and row["active_on_signal"] == "0" for row in shared))

    def test_missing_first_execution_is_a_key_conflict(self):
        layout = _layout()
        layout["execution"].pop(0)
        with self.assertRaisesRegex(ValueError, "execution: расхождение ключей"):
            coverage(layout)

    def test_price_flags_must_match_across_the_same_first_close(self):
        layout = _layout()
        layout["execution"][0]["admissible"] = "UNKNOWN"
        with self.assertRaisesRegex(ValueError, "разные признаки"):
            coverage(layout)

    def test_conditional_sched_is_separate_from_original_and_can_be_outside(self):
        link, = coverage(_layout())["rows"]["conditional_links.csv"]
        self.assertEqual(link["original_scheduled_date"], "")
        self.assertEqual(link["conditional_scheduled_date"], "2020-01-13")
        self.assertEqual(link["conditional_scheduled_calendar"], "AFTER_HORIZON")
        self.assertEqual(link["event_usability"], "STOP")
        self.assertEqual(link["close_admissible"], "UNKNOWN")
        self.assertEqual(link["conditional_close_admission"], "STOP")
        self.assertTrue(link["joint_price_and_right_required"])

    def test_conditional_wrong_event_or_earlier_scheduled_is_a_conflict(self):
        with self.subTest("event_type"):
            layout = _layout()
            layout["events"][0]["event_type"] = "splits"
            with self.assertRaisesRegex(ValueError, "conditional"):
                coverage(layout)
        with self.subTest("scheduled_precedes_event"):
            layout = _layout()
            layout["conditional"][0]["scheduled"] = "2020-01-03"
            with self.assertRaisesRegex(ValueError, "conditional"):
                coverage(layout)

    def test_cash_failure_requires_an_event_with_same_key(self):
        layout = _layout()
        layout["events"][0]["security_id"] = "SYN.B"
        with self.assertRaisesRegex(ValueError, "closes/events/cash_failure"):
            coverage(layout)

    def test_equal_counts_cannot_hide_a_wrong_close_key(self):
        layout = _layout()
        layout["closes"][-1]["security_id"] = "SYN.EXTRA"
        with self.assertRaisesRegex(ValueError, "closes: расхождение ключей"):
            coverage(layout)
