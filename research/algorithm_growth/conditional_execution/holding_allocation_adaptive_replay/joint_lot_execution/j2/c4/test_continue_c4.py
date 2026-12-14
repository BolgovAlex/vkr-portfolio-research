"""Сквозные проверки внешней команды C4 на вымышленной ленте"""

import json
import os
import unittest
from importlib import import_module
from importlib.util import find_spec
from itertools import product
from pathlib import Path
from shutil import copy2, copytree
from tempfile import TemporaryDirectory

from fixtures_c4 import (
    FIRST,
    FROZEN,
    J2,
    JOURNAL,
    REPLAYED,
    SECOND,
    TERMINAL,
    Case,
    access,
    book_through,
    checksum,
    command,
    prepare,
    read,
    require_success,
    write,
)

EARLY = [(event, day) for day in (FIRST, SECOND) for event in ("requested", "issued")]


class ContinuationCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        requested = os.environ.get("C4_TEST_ROOT")
        if requested:
            cls.root = Path(requested).resolve(strict=True)
        else:
            temp = TemporaryDirectory(prefix="p37-c4-tests-")
            cls.addClassCleanup(temp.cleanup)
            cls.root = Path(temp.name).resolve()
        cls.base = cls.root / "c3"
        cls.binding = prepare(cls.base)

    def setUp(self):
        self.scratch = self.root / self.id().rsplit(".", 1)[-1]
        self.scratch.mkdir()

    def checked_case(self, label, *opts, c3=None):
        case = Case(self.scratch / label, self.base if c3 is None else c3)
        require_success(case.make_plan(*opts))
        require_success(case.stop())
        self.assertEqual(access(case.rehearsal), EARLY)
        case.approve()
        return case

    def copied_attempt(self, name):
        path = self.scratch / name
        copytree(self.base, path)
        return path

    def no_late(self, out, *, early=None):
        calls = access(out)
        self.assertFalse(any(day == TERMINAL for _, day in calls), calls)
        if early is not None:
            self.assertEqual(calls, EARLY if early else [])
        error = out / "error.json"
        if error.is_file():
            details = read(error)
            for field in ("requested_tape", "received_tape"):
                self.assertNotIn(TERMINAL, details.get(field, []))
        self.assertFalse((out / "result.json").exists(), out)
        self.assertFalse((out / "terminal.pkl").exists(), out)

    def rejected(self, case, *, env=None, early=False, pattern=None):
        process = case.resume(env=env)
        output = process.stdout + process.stderr
        self.assertNotEqual(process.returncode, 0, output)
        self.no_late(case.out, early=early)
        error = read(case.out / "error.json")
        if pattern:
            self.assertRegex(error["detail"], pattern)

    def test_one_late_issue_and_repeat_rejected_with_new_output(self):
        c3 = self.copied_attempt("c3-repeat")
        first = self.checked_case("first", c3=c3)
        second = self.checked_case("new-output-same-freeze", c3=c3)
        self.assertNotEqual(first.out, second.out)
        self.assertEqual(first.c3, second.c3)

        require_success(first.resume())
        self.assertEqual(
            access(first.out), [*EARLY, ("requested", TERMINAL), ("issued", TERMINAL)]
        )
        result = read(first.out / "result.json")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["source"], "synthetic")
        self.assertEqual(result["requested_tape"], [FIRST, SECOND, TERMINAL])
        self.assertEqual(result["received_tape"], [FIRST, SECOND, TERMINAL])
        self.assertEqual(set(result["book_sha256_by_role"]), {"J", "M", "S", "F"})
        self.assertEqual(
            result["terminal_sha256"], checksum(first.out / "terminal.pkl")
        )
        manifest = read(first.out / "run-manifest.json")
        self.assertEqual(manifest["plan_sha256"], checksum(first.plan))
        self.assertNotEqual(manifest["id"], self.binding["attempt_id"])
        for name in REPLAYED:
            with self.subTest(replayed=name):
                self.assertEqual(
                    (first.out / name).read_bytes(),
                    (c3 / "frozen" / name).read_bytes(),
                )
        self.rejected(second, pattern="Однократная выдача уже зарезервирована")
        self.assertEqual(access(first.out).count(("requested", TERMINAL)), 1)
        self.assertEqual(access(first.out).count(("issued", TERMINAL)), 1)

    def test_all_nine_frozen_files_are_pinned(self):
        for number, name in enumerate(FROZEN):
            with self.subTest(file=name):
                c3 = self.copied_attempt(f"c3-file-{number}")
                case = self.checked_case(f"file-{number}", c3=c3)
                path = c3 / "frozen" / name
                before = checksum(path)
                path.write_bytes(path.read_bytes() + b"\n")
                self.assertNotEqual(before, checksum(path))
                self.rejected(case)

    def test_missing_truncated_and_replaced_canonical_journal(self):
        for mutation in ("missing", "truncated", "replaced"):
            with self.subTest(journal=mutation):
                c3 = self.copied_attempt(f"c3-{mutation}")
                case = self.checked_case(mutation, c3=c3)
                path = c3 / "frozen" / JOURNAL
                original = path.read_bytes()
                if mutation == "missing":
                    path.unlink()
                elif mutation == "truncated":
                    header, *_ = original.splitlines(keepends=True)
                    path.write_bytes(header)
                else:
                    header, row, *other_rows = original.splitlines()
                    candidate = json.loads(row)
                    candidate[2][0] = (candidate[2][0] + 1) % 10
                    replacement = json.dumps(candidate, separators=(",", ":")).encode()
                    body = b"\n".join((header, replacement, *other_rows, b""))
                    self.assertEqual(len(body), len(original))
                    self.assertNotEqual(body, original)
                    path.write_bytes(body)
                self.rejected(case)

    def test_foreign_attempt_id_with_externally_rehashed_plan(self):
        case = self.checked_case("foreign-id")
        plan = read(case.plan)
        original = plan["source_attempt"]
        plan["source_attempt"] = "0" * 32 if original != "0" * 32 else "1" * 32
        write(case.plan, plan)
        self.rejected(case, pattern="Чужой ID исходной попытки")

    def test_consistent_but_foreign_complete_bundle(self):
        c3 = self.copied_attempt("c3-in-scope")
        case = self.checked_case("in-scope", c3=c3)
        other = self.scratch / "other-attempt"
        foreign_binding = prepare(other)
        self.assertNotEqual(c3, other)
        self.assertNotEqual(self.binding["attempt_id"], foreign_binding["attempt_id"])
        self.assertEqual(
            self.binding["candidate_sha256"], foreign_binding["candidate_sha256"]
        )
        c3.rename(self.scratch / "in-scope-original")
        copytree(other, c3)
        self.rejected(case)

    def test_stale_and_synthetic_receipts(self):
        old = self.checked_case("stale-approval")
        for label, receipt in (
            ("other-plan", old.approval),
            ("c21-synthetic-review", self.base / "independent.json"),
        ):
            with self.subTest(receipt=label):
                case = self.checked_case(label)
                copy2(receipt, case.approval)
                self.rejected(case)

    def test_different_import_path(self):
        case = self.checked_case("alternate-import")
        shadow = self.scratch / "shadow"
        shadow.mkdir()
        original = Path(find_spec("threadpoolctl").origin)
        alternate = shadow / "threadpoolctl.py"
        copy2(original, alternate)
        env = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join((str(shadow), os.environ["PYTHONPATH"])),
        }
        probe = command(
            "-c", "import threadpoolctl; print(threadpoolctl.__file__)", env=env
        )
        require_success(probe)
        self.assertEqual(Path(probe.stdout.strip()).resolve(), alternate.resolve())
        self.assertNotEqual(original.resolve(), alternate.resolve())
        self.rejected(case, env=env, pattern="Разошелся код C4")

    def test_reviewer_sha_of_another_continuation_revision(self):
        case = self.checked_case("review-revision")
        receipt = read(case.approval)
        actual = read(case.plan)["code"]["commit"]
        self.assertEqual(receipt["code_sha"], actual)
        receipt["code_sha"] = "0" * 40 if actual != "0" * 40 else "1" * 40
        write(case.approval, receipt)
        self.rejected(case, pattern="Ревью относится к другому коду или команде")

    def test_change_between_early_and_late_checks(self):
        c3 = self.copied_attempt("c3-race")
        case = self.checked_case("race", "--fault", "swap-journal", c3=c3)
        journal = c3 / "frozen" / JOURNAL
        before = journal.read_bytes()
        self.rejected(case, early=True)
        self.assertEqual(journal.read_bytes(), before)
        self.assertNotEqual((case.out / JOURNAL).read_bytes(), before)

    def test_failure_after_synthetic_issue_still_consumes_request(self):
        c3 = self.scratch / "c3-extra-synthetic"
        prepare(c3)
        case = self.checked_case(
            "terminal-save-error", "--fault", "terminal-save", c3=c3
        )
        retry = self.checked_case("retry-with-different-output", c3=c3)
        process = case.resume()
        self.assertNotEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(
            access(case.out), [*EARLY, ("requested", TERMINAL), ("issued", TERMINAL)]
        )
        error = read(case.out / "error.json")
        self.assertEqual(error["requested_tape"], [FIRST, SECOND, TERMINAL])
        self.assertEqual(error["received_tape"], [FIRST, SECOND, TERMINAL])
        self.assertEqual(error["confirmed_through"], SECOND)
        self.assertFalse((case.out / "terminal.pkl").exists())
        self.rejected(retry, pattern="Однократная выдача уже зарезервирована")

    def test_six_later_tape_mutations_leave_prior_decision_and_book_intact(self):
        clean = self.checked_case("invariant-base")
        reference = clean.rehearsal
        stages = J2.rsplit(".", 1)[0]
        a2 = import_module(f"{stages}.run")
        artificial = import_module(f"{stages}.test_joint").artificial_archive
        base = artificial()
        for cutoff, mutation in product(
            ("first", "second"), ("prices", "statuses", "events")
        ):
            with self.subTest(cutoff=cutoff, mutation=mutation):
                day = a2.FIRST if cutoff == "first" else a2.SECOND
                changed = artificial(mutation, day)
                for field in (
                    "settings",
                    "config",
                    "rule",
                    "profile",
                    "grid",
                    "design_seeds",
                    "risk_seeds",
                ):
                    self.assertEqual(getattr(changed, field), getattr(base, field))
                for signal, (ids, closes) in base.windows.items():
                    changed_ids, changed_closes = changed.windows[signal]
                    self.assertEqual(changed_ids, ids)
                    self.assertTrue((changed_closes == closes).all())
                base_tape, changed_tape = base.tape, changed.tape
                if mutation == "prices":
                    diff = base_tape[0][a2.MARK] != changed_tape[0][a2.MARK]
                    self.assertGreater(diff.sum(), 0)
                    self.assertTrue(all(ts.date() > day for ts, _ in diff[diff].index))
                elif mutation == "statuses":
                    diff = base_tape[6] ^ changed_tape[6]
                    self.assertTrue(diff)
                    self.assertTrue(all(ts > day for ts, _ in diff))
                else:
                    diff = set(base_tape[1]) ^ set(changed_tape[1])
                    self.assertTrue(diff)
                    self.assertTrue(all(ts > day for ts in diff))

                case = Case(self.scratch / f"{cutoff}-{mutation}", self.base)
                require_success(
                    case.make_plan("--mutation", mutation, "--cutoff", cutoff)
                )
                stopped = case.stop()
                actual = case.rehearsal
                self.assertEqual(access(actual), EARLY, stopped.stdout + stopped.stderr)
                if cutoff == "first":
                    self.assertNotEqual(stopped.returncode, 0)
                    self.assertEqual(
                        (actual / "first-decision.json").read_bytes(),
                        (reference / "first-decision.json").read_bytes(),
                    )
                    prev = read(reference / "common-book.json")
                    new = read(actual / "common-book.json")
                    self.assertEqual(
                        book_through(new, FIRST), book_through(prev, FIRST)
                    )
                    self.assertNotEqual(new, prev)
                else:
                    require_success(stopped)
                    for name in REPLAYED:
                        self.assertEqual(
                            (actual / name).read_bytes(),
                            (reference / name).read_bytes(),
                            name,
                        )


if __name__ == "__main__":
    unittest.main()
