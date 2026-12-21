"""Локальные тесты допуска, состава, отбора источника и архивного HOLD"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from archive import CASES, check_case_roster, compare_mark, hold_quantity
from marks import MARK_SOURCE, Failure, Window, check_order, mark_rows, parquet_rows, track_membership, validated_price
from run import verify_inputs


DAY = "2020-01-31"
NEXT = "2020-02-03"
WHEN = datetime(2020, 1, 31, 23, tzinfo=timezone.utc)


def quote(sid="SYNTHETIC"):
    return dict(
        security_id=sid, signal_date=datetime(2020, 1, 31), signal_at_utc=WHEN,
        next_scheduled_session=datetime(2020, 2, 3), close_nominal_candidate_usd=54.72,
        mark_status="conditional_nominal_close", nominal_mark_admitted=True,
        execution_status="unconfirmed_outcomes", source_symbol="ONE_TICKER", v1_security_id=None,
        membership_accession="membership", ticker_accession="ticker", anchor_count=2,
        anchor_accessions="first|second", latest_anchor_session=datetime(2019, 12, 31),
        latest_anchor_published_at_utc=WHEN, last_provider_basis_event=datetime(2019, 12, 31),
        provider_to_nominal_scale=1.0, max_relative_anchor_error=0.0005,
    )


def key(sid, active="1"):
    return dict(signal=DAY, security_id=sid, active=active, last_active_signal="2019-12-31",
                possible_prior_holding=1, exit_from_prior_active=int(active == "0"), reentered=0, ordinal="")


class MarkTests(unittest.TestCase):
    def test_exact_cutoff_and_execution_status(self):
        source = quote()
        window = Window(DAY, NEXT, ())
        self.assertEqual(validated_price(source, window), "54.72")
        source["execution_status"] = "future_outcome_unknown"
        self.assertEqual(validated_price(source, window), "54.72")

    def test_date_basis_and_anchor_conflicts(self):
        mutations = (
            ("signal_at_utc", WHEN + timedelta(minutes=1), "время решения"),
            ("latest_anchor_published_at_utc", WHEN + timedelta(microseconds=1), "недоступны"),
            ("last_provider_basis_event", datetime(2020, 1, 2), "смене базы"),
            ("next_scheduled_session", datetime(2020, 2, 4), "следующая сессия"),
            ("anchor_accessions", "same|same", "число якорей"),
            ("max_relative_anchor_error", 0.00050000001, "отклонение"),
        )
        for field, value, reason in mutations:
            with self.subTest(field=field):
                with self.assertRaisesRegex(Failure, reason):
                    validated_price({**quote(), field: value}, Window(DAY, NEXT, ()))

    def test_unadmitted_mark_retains_unknown_and_zero_is_invalid(self):
        window = Window(DAY, NEXT, ())
        with self.assertRaises(Failure) as raised:
            validated_price({**quote(), "nominal_mark_admitted": False}, window)
        self.assertEqual(raised.exception.status, "UNKNOWN")
        for price in (0, -0.5, float("nan"), float("inf"), "not decimal"):
            with self.subTest(price=price), self.assertRaises(Failure) as raised:
                validated_price({**quote(), "close_nominal_candidate_usd": price}, window)
            self.assertEqual(raised.exception.status, "STOP")

    def test_missing_and_duplicate_leave_independent_mark(self):
        keys = (key("duplicate"), key("missing", "0"), key("valid"))
        raw = [quote("duplicate"), quote("duplicate"), quote("valid")]
        marks, exits, issues = mark_rows(Window(DAY, NEXT, keys), keys, raw, "PASS")
        self.assertEqual([(r["security_id"], r["admission"], r["mark_usd"]) for r in marks],
                         [("duplicate", "STOP", ""), ("missing", "UNKNOWN", ""), ("valid", "CONDITIONAL", "54.72")])
        self.assertEqual([(r["security_id"], r["status"]) for r in issues],
                         [("duplicate", "STOP"), ("missing", "UNKNOWN")])
        self.assertEqual(exits[0]["last_active_signal"], "2019-12-31")
        self.assertEqual(marks[2]["strict_status"], "UNKNOWN")

    def test_parquet_filters_signal_and_id_with_shared_ticker(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        wanted = quote("valid")
        future = {**wanted, "signal_date": datetime(2021, 1, 29)}
        other = quote("same_ticker")
        with TemporaryDirectory() as directory:
            base = Path(directory)
            file = base / MARK_SOURCE
            file.parent.mkdir(parents=True)
            pq.write_table(pa.Table.from_pylist([wanted, future, other]), file)
            observed = parquet_rows(base, Window(DAY, NEXT, (key("valid"),)))
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0]["security_id"], "valid")
        self.assertEqual(observed[0]["signal_date"], wanted["signal_date"])


def membership_window(signal, active, known):
    ordinals = {sid: str(i) for i, sid in enumerate(active, 1)}
    return Window(signal, NEXT, tuple(
        dict(signal=signal, security_id=sid, active=str(int(sid in active)), ordinal=ordinals.get(sid, ""))
        for sid in sorted(known)
    ))


class MembershipTests(unittest.TestCase):
    def test_exit_then_reentry_and_no_future_list(self):
        common = [f"stock{i}" for i in range(15)]
        active = [["before", *common], ["new", *common], ["before", *common]]
        first = membership_window("2019-12-31", active[0], active[0])
        second = membership_window(DAY, active[1], set(active[0] + active[1]))
        third = membership_window("2020-02-28", active[2], set(active[0] + active[1]))
        observed = list(track_membership([first, second, third]))
        early = list(track_membership([first, second]))
        self.assertEqual(early, observed[:2])
        self.assertNotIn("new", {row["security_id"] for row in observed[0][1]})
        missing = next(row for row in observed[1][1] if row["security_id"] == "before")
        self.assertEqual((missing["active"], missing["last_active_signal"], missing["exit_from_prior_active"]),
                         ("0", "2019-12-31", 1))
        returned = next(row for row in observed[2][1] if row["security_id"] == "before")
        self.assertEqual((returned["active"], returned["last_active_signal"], returned["reentered"]),
                         ("1", "2020-02-28", 1))

    def test_rank_permutation_and_missing_cut(self):
        names = [f"stock{i}" for i in range(16)]
        window = membership_window(DAY, names, names)
        check_order(window, window.keys, {DAY: {"ids": names}})
        with self.assertRaisesRegex(Failure, "порядок"):
            check_order(window, window.keys, {DAY: {"ids": names[::-1]}})
        with self.assertRaises(Failure) as raised:
            check_order(window, window.keys, {})
        self.assertEqual(raised.exception.status, "UNKNOWN")


class ArchiveTests(unittest.TestCase):
    def test_decimal_comparison_ignores_only_representation(self):
        reference = {"admission": "CONDITIONAL", "mark_usd": "54.72"}
        compare_mark({"mark_usd": "54.7200"}, reference)
        with self.assertRaisesRegex(Failure, "цена отличается"):
            compare_mark({"mark_usd": "54.720000000000001"}, reference)

    def test_hold_requires_exact_four_case_proof_and_zero_order(self):
        rows = dict(security_id="SYNTHETIC", held_shares="17", target="17",
                    raw="0", sent="0", limit_usd="", mark_usd="54.72")
        nav = Fraction("102345.67")
        weight = Fraction("54.72") * 17 / nav
        panel = {}
        for case in CASES:
            value = Fraction(float(weight)) if case.endswith("/binary64") else weight
            record = dict(weight=str(value), current=str(value), classification="hold_interior", face_label="hold",
                          hold_slack_left="1/100", hold_slack_right="19/100", hold_slack="1/100", residual="9/100")
            panel[case] = {"proof": {"half_width": "1/10", "positions": {"SYNTHETIC": record}}}
        self.assertEqual(hold_quantity(rows, panel, nav), 17)
        with self.assertRaisesRegex(Failure, "остаток или создал подачу"):
            hold_quantity({**rows, "sent": "1"}, panel, nav)
        forged = deepcopy(panel)
        forged["once/exact"]["proof"]["positions"]["SYNTHETIC"]["hold_slack_left"] = "0"
        with self.assertRaisesRegex(Failure, "запас"):
            hold_quantity(rows, forged, nav)
        with self.assertRaisesRegex(Failure, "исходной доли"):
            hold_quantity({**rows, "mark_usd": "54.73"}, panel, nav)

    def test_certificate_labels_cover_active_and_positions_also_cover_exits(self):
        labels = {f"active{i}": "zero" for i in range(16)}
        active = set(labels)
        exits = {f"old{i}" for i in range(4)}
        positions = {sid: {"face_label": "zero"} for sid in active}
        positions.update({sid: {"classification": "exit", "weight": "0"} for sid in exits})
        case = {"labels": labels, "proof": {"positions": positions}}
        check_case_roster(case, active | exits, active)
        with self.assertRaisesRegex(Failure, "активных меток"):
            check_case_roster(case, active | exits, set(sorted(active)[1:]) | {"old0"})
        positions["old0"]["weight"] = "1/100"
        with self.assertRaisesRegex(Failure, "выйти в ноль"):
            check_case_roster(case, active | exits, active)

    def test_input_hash_failure_preserves_other_sources(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "authentic").write_bytes(b"same")
            (root / "altered").write_bytes(b"changed")
            expected = sha256(b"same").hexdigest()
            issues = []
            observed = verify_inputs(root, {"sha256": dict.fromkeys(("authentic", "altered", "missing"), expected)},
                                     issues)
        self.assertEqual(observed, {"authentic": "PASS", "altered": "STOP", "missing": "UNKNOWN"})
        self.assertEqual([(r["source"], r["status"]) for r in issues], [("altered", "STOP"), ("missing", "UNKNOWN")])


if __name__ == "__main__":
    unittest.main()
