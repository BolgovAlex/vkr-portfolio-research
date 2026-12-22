"""Подмены среза, описи и свидетельства без вызова поиска"""

from dataclasses import replace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapter import (
    STATE_FILES, PinnedPacket, Refusal, Sources, bound, encode, invoke, prepare, verify,
)
from fixtures import FE, PFE, make_fixture, pin_fixture, rows


ROOT = Path.cwd()
FIRST = "2019-12-31"
LATER = "2020-02-28"
LAST = "2020-11-30"
ARCHIVE = f"research/hq_reviews/r25/pilot/nominal/decisions/M_{FIRST}/certificates.json"


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.sources = Sources(ROOT)
        self.catalog = self.sources.catalog()

    def fixture(self, signal=LATER, **position):
        return make_fixture(self.sources, self.catalog, self.catalog.forecast("M", signal), **position)

    def test_external_inventory_cannot_be_substituted(self):
        old = self.fixture()
        names = {name:old.packet.files[name] for name in STATE_FILES}
        new_cash = names["state.csv"].replace(b",100000,100000,", b",100000.01,100000.01,")
        self.assertNotEqual(new_cash, names["state.csv"])
        other = pin_fixture(self.catalog, self.catalog.forecast("M", LATER), {**names, "state.csv": new_cash})
        with self.assertRaisesRegex(Refusal, "опись пакета отличается"):
            bound(self.sources, PinnedPacket(other.packet, old.inventory, old.inventory_sha256))
        with self.assertRaisesRegex(Refusal, "SHA-256 независимой описи изменен"):
            bound(self.sources, PinnedPacket(other.packet, other.inventory, old.inventory_sha256))

    def test_bound_packet_without_external_pin_is_unknown(self):
        fixture = self.fixture()
        with self.assertRaises(Refusal) as raised:
            bound(self.sources, fixture.packet)
        self.assertEqual((raised.exception.status, raised.exception.key), ("UNKNOWN", ("M", LATER)))

    def test_permutation_with_fresh_hashes_stops_at_problem(self):
        fixture = self.fixture()
        files = {name:fixture.packet.files[name] for name in STATE_FILES}
        head, *body = files["marks.csv"].splitlines()
        body[0], body[1] = body[1], body[0]
        permuted = pin_fixture(self.catalog, self.catalog.forecast("M", LATER),
                               {**files, "marks.csv": b"\n".join((head, *body)) + b"\n"})
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(Refusal, "порядок") as raised:
                prepare(ROOT, permuted, Path(directory) / "in")
        self.assertEqual(raised.exception.status, "STOP")

    def test_positive_exit_is_kept_in_problem(self):
        fixture = self.fixture(security_id=FE, quantity=7)
        with TemporaryDirectory() as directory:
            launch = prepare(ROOT, fixture, Path(directory) / "in")
            holdings = rows((launch.cwd / "input/holdings.csv").read_bytes())
            marks = rows((launch.cwd / "input/marks.csv").read_bytes())
        self.assertEqual(launch.positions, 17)
        self.assertEqual((holdings[-1]["security_id"], holdings[-1]["held_shares"]), (FE, "7"))
        self.assertEqual((marks[-1]["security_id"], marks[-1]["active"]), (FE, "0"))

    def test_inactive_pfe_requires_price_only_with_shares(self):
        fixture = self.fixture(LAST)
        self.assertNotIn(PFE, {row["security_id"] for row in rows(fixture.packet.files["marks.csv"])})
        with TemporaryDirectory() as directory:
            launch = prepare(ROOT, fixture, Path(directory) / "in")
        self.assertEqual(launch.positions, 16)
        with self.assertRaises(Refusal) as raised:
            self.fixture(LAST, security_id=PFE, quantity=1)
        self.assertEqual((raised.exception.status, raised.exception.key), ("UNKNOWN", ("M", LAST, PFE)))

    def test_legacy_m_calendar_is_independently_fixed(self):
        packet = self.catalog.nominal(self.catalog.forecast("M", FIRST))
        self.assertNotIn("next_session", rows(packet.files["marks.csv"])[0])
        self.assertEqual(json.loads(bound(self.sources, packet).lock)["execution"], "2020-01-02")
        lock = json.loads(packet.lock)
        lock["execution"] = "2020-01-03"
        with self.assertRaisesRegex(Refusal, "опись пакета отличается"):
            bound(self.sources, replace(packet, lock=encode(lock)))

    def test_prepared_seal_stops_mutated_workspace_before_search(self):
        with TemporaryDirectory() as directory:
            launch = prepare(ROOT, self.fixture(), Path(directory) / "in")
            self.assertEqual(launch.command[-2], "search")
            self.assertEqual(launch.python, "CPython 3.13.2")
            self.assertEqual(launch.dependencies, ("numpy==2.3.5", "scipy==1.17.0"))
            self.assertEqual(len(launch.cases), 4)
            self.assertFalse(launch.output.exists())
            f = launch.cwd / "input/state.csv"
            f.write_bytes(f.read_bytes().replace(b",100000,100000,", b",100001,100001,"))
            with self.assertRaisesRegex(Refusal, "изменен файл изолированного пакета"):
                invoke(launch.cwd, launch.command[-1], "check", ("M", LATER))
            self.assertFalse(launch.output.exists())

    def test_without_evidence_no_targets(self):
        with TemporaryDirectory() as directory:
            work = Path(directory)
            packet = self.fixture()
            for evidence in (None, work / "absent"):
                with self.subTest(evidence=evidence), self.assertRaises(Refusal) as raised:
                    verify(ROOT, packet, evidence, work / "out")
                self.assertEqual((raised.exception.status, str(raised.exception)), ("UNKNOWN", "нет certificates.json"))
                self.assertFalse((work / "out").exists())

    def test_wrong_matrix_and_missing_case_do_not_create_targets(self):
        packet = self.catalog.nominal(self.catalog.forecast("M", FIRST))
        for mutation, status in (("hash", "STOP"), ("missing", "UNKNOWN")):
            evidence = json.loads(self.sources.read(ARCHIVE))
            name = "separate/exact"
            if mutation == "hash":
                evidence["cases"][name]["matrix_sha256"] = "0" * 64
            else:
                del evidence["cases"][name]
            with self.subTest(mutation=mutation), TemporaryDirectory() as directory:
                work = Path(directory)
                file = work / "certificates.json"
                file.write_bytes(encode(evidence))
                with self.assertRaises(Refusal) as raised:
                    verify(ROOT, packet, file, work / "out")
                self.assertEqual(raised.exception.status, status)
                self.assertFalse((work / "out").exists())


if __name__ == "__main__":
    unittest.main()
