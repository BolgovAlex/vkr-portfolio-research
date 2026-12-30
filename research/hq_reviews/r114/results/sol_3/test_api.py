import csv
import importlib.util
from io import StringIO
from pathlib import Path
import unittest

from api import evidence
from run import GAP_FIELDS, check_totals, gap_groups, projected_rows


def gap(**overrides):
    fields = {
        "month": "2000-01", "signal": "1999-12-31", "end": "2000-01-31", "sessions": "4",
        "price": "zero", "membership": "unknown", "last_ret": "numeric",
        "p_lag": "1", "q_lag": "1", "ret_offset": "0", "positive_days": "3",
        "p60": "1", "q60": "1", "p72": "0", "q72": "0", "n": "1",
    }
    return {**fields, **overrides}


class EvidenceTests(unittest.TestCase):
    def test_numeric_ret_at_zero_price_still_needs_identity_and_cash_evidence(self):
        self.assertEqual(evidence(gap()), {"chain": "RET_FRAGMENT", "cash": "UNKNOWN", "action": "VERIFY_ID"})

    def test_special_terminal_ret_does_not_remove_earlier_numeric_fragment(self):
        row = gap(last_ret="special", p_lag="3", q_lag="3", ret_offset="1")
        self.assertEqual(evidence(row), {"chain": "RET_FRAGMENT", "cash": "UNKNOWN", "action": "VERIFY_ID"})
        row["ret_offset"] = "none"
        self.assertEqual(evidence(row), {"chain": "NO_RET_AFTER_BREAK", "cash": "UNKNOWN", "action": "VERIFY_ID"})

    def test_terminal_blank_price_contradicts_full_quoted_chain(self):
        row = gap(price="blank", q_lag="0")
        with self.assertRaisesRegex(ValueError, "полной расширенной цепочки"):
            evidence(row)

    def test_missing_end_row_cannot_carry_numeric_terminal_ret(self):
        with self.assertRaisesRegex(ValueError, "отсутствующей конечной строки"):
            evidence(gap(price="absent", membership="absent", last_ret="numeric"))

    def test_fragment_dated_after_end_is_structural_error(self):
        with self.assertRaisesRegex(ValueError, "вне отрезка"):
            evidence(gap(ret_offset="1"))

    def test_terminal_numeric_and_reported_absence_are_conflicting(self):
        with self.assertRaisesRegex(ValueError, "отсутствует в остатке"):
            evidence(gap(ret_offset="none"))
        with self.assertRaisesRegex(ValueError, "конечному статусу"):
            evidence(gap(last_ret="letter", ret_offset="0"))

    def test_q_progress_cannot_skip_ret_on_break(self):
        row = gap(price="quote", p_lag="3", q_lag="1", ret_offset="1")
        with self.assertRaisesRegex(ValueError, "проходит день разрыва"):
            evidence(row)

    def test_missing_field_invalid_type_and_impossible_lag_fail_closed(self):
        missing = gap()
        del missing["q_lag"]
        with self.assertRaisesRegex(ValueError, "q_lag"):
            evidence(missing)
        for override in ({"q_lag": True}, {"q_lag": "2"}, {"p_lag": "0"}, {"p_lag": "5"}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                evidence(gap(**override))

    def test_deleted_later_fields_and_fabricated_credit_do_not_create_cash(self):
        inaccessible = {"follow", "next_positive", "cash", "paid_micro"}

        class CutoffRow(dict):
            def get(self, field, default=None):
                if field in inaccessible:
                    raise AssertionError(f"прочли недопущенное поле {field}")
                return super().get(field, default)

        prefix = gap(price="absent", membership="absent", last_ret="absent", ret_offset="none")
        suffix = {"follow": "21", "next_positive": "1", "cash": "PAID", "paid_micro": "7000000"}
        for row in (CutoffRow({**prefix, **suffix}), CutoffRow(prefix)):
            self.assertEqual(evidence(row), {
                "chain": "NO_RET_AFTER_BREAK", "cash": "UNKNOWN", "action": "FIND_EVENT",
            })

    def test_import_by_path(self):
        source = Path(__file__).with_name("api.py").resolve()
        spec = importlib.util.spec_from_file_location("r114_sol3_test", source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.evidence(gap())["action"], "VERIFY_ID")


class ProjectionTests(unittest.TestCase):
    def test_projection_is_invariant_to_physically_deleted_late_columns(self):
        row = gap()
        projected = []
        for late in ({}, {"follow": "invalid", "next_positive": "invalid"}):
            stream = StringIO()
            fieldnames = ["month", *late, *(field for field in GAP_FIELDS if field != "month")]
            writer = csv.DictWriter(stream, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerow({**row, **late})
            stream.seek(0)
            projected.append(next(projected_rows(stream, GAP_FIELDS, "probe")))
        self.assertEqual(*projected)

    def test_bad_history_flag_cannot_make_a_group_available(self):
        row = gap()
        with self.assertRaisesRegex(ValueError, "доступности группы"):
            gap_groups(row, {("2000-01", "all"): {}})
        available = {("2000-01", group): {} for group in ("p60", "q60", "p72", "q72")}
        with self.assertRaisesRegex(ValueError, "вложение групп"):
            gap_groups({**row, "q60": "0"}, available)

    def test_inconsistent_outcome_counts_stop_aggregation(self):
        outcome = {"month": "2000-01", "group": "all", "absent": 1}
        with self.assertRaisesRegex(ValueError, "конечный статус absent"):
            check_totals(outcome, {"gap_absent": 0})


if __name__ == "__main__":
    unittest.main()
