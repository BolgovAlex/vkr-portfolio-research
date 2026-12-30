"""Авторские проверки перехода, изоляции плана и ввода счета TEST."""

import builtins
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
import inspect
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]


def load(name):
    spec = spec_from_file_location(name, ROLE / f"{name}.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


app = load("app")
run = load("run")


def cli(*args, module=ROLE / "app.py", root=REPO):
    command = [sys.executable, "-I", "-B", str(module), *args]
    return subprocess.run(command, cwd=root, capture_output=True, check=False, text=True)


class PlanTests(unittest.TestCase):
    def test_api_and_shape(self):
        params = inspect.signature(app.decide).parameters
        self.assertEqual(tuple(params), ("t", "model", "state", "execute"))
        self.assertEqual(params["execute"].kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertIs(params["execute"].default, False)
        result = app.decide(72, "H", run.empty_state())
        expected = ("t", "model", "selected", "target", "opening", "nav_before", "initial",
                    "allowed", "sell", "required", "action", "reserve", "explanation")
        self.assertEqual(tuple(result), expected)
        self.assertEqual(len(result["selected"]), 8)
        self.assertTrue(all(isinstance(order, list) and len(order) == 2 for order in result["initial"].values()))
        self.assertNotIn("next_state", result)

    def test_causal_prefix_with_no_outcome_and_replaced_suffix(self):
        eng = app._engine()
        initial = run.empty_state()
        original = app.decide(72, "H", initial)
        source = eng.tape.signal
        keep = {t: source(t) for t in range(73)}
        changed = dict(keep)
        changed[73] = {"step": 73, "active": (), "marks": {}}
        before = deepcopy(initial)

        real_open = builtins.open
        real_path_open = Path.open

        def without_shared(file, *args, **kwargs):
            if "shared" in Path(file).parts:
                raise AssertionError("План обратился к shared")
            return real_open(file, *args, **kwargs)

        def without_shared_path(file, *args, **kwargs):
            if "shared" in file.parts:
                raise AssertionError("План обратился к shared")
            return real_path_open(file, *args, **kwargs)

        with (patch.object(eng.tape, "outcome", side_effect=AssertionError("Исход недоступен")) as blocked,
              patch("builtins.open", side_effect=without_shared),
              patch.object(Path, "open", without_shared_path)):
            for signals in (keep, changed):
                with patch.object(eng.tape, "signal", side_effect=signals.__getitem__) as calls:
                    self.assertEqual(app.decide(72, "H", initial), original)
                    self.assertEqual([call.args[0] for call in calls.call_args_list], list(range(73)))
            blocked.assert_not_called()
        self.assertEqual(initial, before)

    def test_all_supported_models_use_passed_account(self):
        engine = app._engine()
        initial = run.empty_state()
        with patch.object(engine.tape, "outcome", side_effect=AssertionError("Исход недоступен")):
            h, b, m = [app.decide(72, model, initial) for model in app.MODELS]
            smaller = app.decide(72, "H", dict(initial, cash=25_000_000_000))
        self.assertEqual(h["selected"], m["selected"])
        self.assertNotEqual(h["selected"], b["selected"])
        self.assertEqual(b["explanation"]["ranking"], "B")
        self.assertEqual(m["explanation"]["ranking"], "H")
        self.assertEqual(smaller["selected"], h["selected"])
        self.assertNotEqual(smaller["initial"], h["initial"])
        self.assertEqual(smaller["nav_before"], 25_000_000_000)

    def test_outcome_released_only_after_plan_and_exact_ticket_passed(self):
        engine = app._engine()
        saved = run.empty_state()
        original_state = deepcopy(saved)
        actual_plan, actual_outcome, actual_apply = engine.plan, engine.tape.outcome, engine.apply
        events = []
        captured = {}

        def plan(state, signal, model):
            events.append("plan")
            captured["decision"] = actual_plan(state, signal, model)
            return captured["decision"]

        def outcome(step):
            self.assertEqual(events, ["plan"])
            events.append("outcome")
            return actual_outcome(step)

        def apply(state, signal, decision, later):
            events.append("apply")
            self.assertIs(decision[0], captured["decision"][0])
            self.assertIs(decision[1], captured["decision"][1])
            return actual_apply(state, signal, decision, later)

        with (patch.object(engine, "plan", plan), patch.object(engine.tape, "outcome", outcome),
              patch.object(engine, "apply", apply)):
            answer = app.decide(72, "H", saved, execute=True)
        self.assertEqual(events, ["plan", "outcome", "apply"])
        self.assertEqual(answer["next_state"]["step"], 72)
        self.assertEqual(saved, original_state)


class StateTests(unittest.TestCase):
    def test_bad_state_and_date_stop_before_forecast(self):
        start = run.empty_state()
        cases = (
            (dict(start, step=72), "STOP конфликт шага"),
            (dict(start, cash=-1), "STOP для cash"),
            (dict(start, cash=True), "STOP для cash"),
            (dict(start, old={"T002": -4}, marks={"T002": 962}), "STOP для old"),
            (dict(start, old={"T600": 4}, marks={"T600": 962}), "STOP неизвестный ключ"),
            (dict(start, old={"T002": 4}), "UNKNOWN отсутствует marks"),
            (dict(start, marks={"T002": 962}), "STOP в marks"),
            (dict(start, claims={"070/D/T002": 800}), "STOP срок требования"),
            (dict(start, claims={"072/S/T002": 800}), "STOP срок требования"),
            (dict(start, claims={"071/S/T600": 800}), "STOP неверный ключ требования"),
            (dict(start, claims={"071/D/T002": 0}), "STOP для claims"),
            ({k: v for k, v in start.items() if k != "claims"}, "UNKNOWN неполное состояние"),
        )
        with patch.object(app, "_engine", side_effect=AssertionError("ранний вызов прогноза")):
            for saved, reason in cases:
                with self.subTest(state=saved), self.assertRaisesRegex(ValueError, reason):
                    app.decide(72, "H", saved, execute=True)
            with self.assertRaisesRegex(ValueError, "STOP шаг TEST"):
                app.decide(600, "H", start)
            with self.assertRaisesRegex(ValueError, "STOP модель"):
                app.decide(72, "E", start)
            with self.assertRaisesRegex(ValueError, "STOP execute"):
                app.decide(72, "H", start, execute=1)

    def test_mark_conflict_does_not_revalue_or_execute(self):
        engine = app._engine()
        mark = engine.tape.signal(72)["marks"]["T002"]
        saved = dict(run.empty_state(), old={"T002": 4}, marks={"T002": mark + 1})
        with (patch.object(engine, "plan", side_effect=AssertionError("ранний план")),
              patch.object(engine.tape, "outcome", side_effect=AssertionError("ранний исход"))):
            with self.assertRaisesRegex(ValueError, "STOP отметка T002"):
                app.decide(72, "H", saved, execute=True)
        self.assertEqual(saved["marks"]["T002"], mark + 1)

    def test_cli_rejects_repeat_negative_unknown_and_conflicting_inputs(self):
        trials = (
            (("--cash-usd", "10", "--position", "T002=1", "--position", "T002=2"), "повтор позиции"),
            (("--cash-usd", "10", "--position", "T002=-1"), "положительное целое"),
            (("--cash-usd", "10", "--position", "A002=1"), "неизвестный ключ TEST"),
            (("--cash-usd", "10", "--state", "unused.json"), "используется отдельно"),
        )
        for options, message in trials:
            with self.subTest(options=options):
                refused = cli("--step", "72", "--model", "H", "--json", *options)
                self.assertEqual(refused.returncode, 2)
                reply = json.loads(refused.stdout)
                self.assertEqual(reply["status"], "STOP")
                self.assertIn(message, reply["reason"])
        self.assertEqual(app._cash("10.000001"), 10_000_001)

    def test_duplicate_json_keys_and_incomplete_state(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "account.json"
            path.write_text('{"old":{"T002":1,"T002":4}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "STOP повтор ключа JSON T002"):
                app.load_state(path)
            path.write_text('{"step":71,"cash":1000000000,"old":{},"marks":{}}', encoding="utf-8")
            refused = cli("--step", "72", "--model", "H", "--state", str(path), "--json", "--execute")
            self.assertEqual(refused.returncode, 2)
            self.assertEqual(json.loads(refused.stdout)["status"], "UNKNOWN")


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.summary, cls.views = run.calculate(REPO)

    def test_reference_and_state_chain(self):
        self.assertEqual(self.summary["checks"], {"ledger_rows": 2, "order_rows": 16})
        plan, after, next_step = (self.views[key] for key in ("plan", "after", "next"))
        self.assertEqual(plan, {key: after[key] for key in plan})
        self.assertEqual(after["next_state"]["cash"], 48_195_233_231)
        self.assertEqual(after["ledger"]["nav_after"], next_step["nav_before"])
        self.assertEqual(after["next_state"]["old"]["T322"], 130)
        self.assertEqual(next_step["action"], "STOP")
        self.assertEqual(next_step["ledger"]["gate"], "NO_GUARANTEE")
        self.assertEqual(next_step["next_state"]["claims"]["073/D/T161"], 86_280_000)
        self.assertEqual(next_step["ledger"]["claims"], 411_432_425)
        self.assertEqual(next_step["ledger"]["nav_after"], 86_751_735_656)
        self.assertEqual(self.summary["market_admission"], "STOP")
        self.assertEqual(self.summary["market_result"], "UNKNOWN")

    def test_alternate_state_cash_exit_and_refusal(self):
        alt = self.views["alternative_after"]
        self.assertEqual(alt["opening"], 25_012_500_000)
        self.assertEqual(alt["initial"]["T002"], [-4, 962])
        self.assertEqual(alt["next_state"]["claims"], {"302/S/T002": 38_468_456})
        self.assertNotIn("T002", alt["next_state"]["old"])
        self.assertEqual(alt["next_state"]["cash"], 12_609_920_342)
        self.assertEqual(self.summary["alternative"]["rejected_purchases"], ["T026", "T187"])
        rendered = app.render(alt)
        self.assertIn("отказ по цене", rendered)
        self.assertIn("12 609,920342", rendered)
        self.assertIn("38,468456", rendered)

    def test_cli_plan_from_copy_physically_without_shared(self):
        files = (REPO / run.TASK / "sol_2-paths.txt").read_text(encoding="utf-8").splitlines()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            to_copy = [Path(name.lstrip("/")) for name in files if name.endswith(".py")]
            app_path = (ROLE / "app.py").relative_to(REPO)
            to_copy.append(app_path)
            for path in to_copy:
                dest = root / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / path, dest)
            self.assertFalse((root / run.TASK / "shared").exists())
            response = cli("--step", "72", "--model", "H", "--cash-usd", "100000", "--json",
                           module=root / app_path, root=root)
            self.assertEqual(response.returncode, 0, response.stderr or response.stdout)
            self.assertEqual(json.loads(response.stdout), json.loads(json.dumps(self.views["plan"])))

    def test_cli_accepts_full_state_and_previous_result(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "account.json"
            for value in (self.views["after"]["next_state"], self.views["after"]):
                path.write_text(json.dumps(value), encoding="utf-8")
                response = cli("--step", "73", "--model", "H", "--state", str(path), "--json", "--execute")
                self.assertEqual(response.returncode, 0, response.stderr or response.stdout)
                self.assertEqual(json.loads(response.stdout), json.loads(json.dumps(self.views["next"])))
            different = dict(self.views["after"], t=71)
            path.write_text(json.dumps(different), encoding="utf-8")
            refused = cli("--step", "73", "--model", "H", "--state", str(path), "--json")
            self.assertEqual(refused.returncode, 2)
            self.assertIn("конфликт шага отчета", json.loads(refused.stdout)["reason"])


if __name__ == "__main__":
    unittest.main()
