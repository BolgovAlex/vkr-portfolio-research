"""Internal A6 audit probes against the frozen A5 source; does not edit A5.

Run with PYTHONDONTWRITEBYTECODE=1. Deliberate invalid factories below illustrate
documented precondition failures, not defects of run_demo's actual factories.
"""
from dataclasses import asdict
import json
from pathlib import Path
import sys

import numpy as np

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "annual_var_prototype"))

from annual_risk.contracts import TargetWeights
from annual_risk.engine import SimulationConfig, simulate_path, simulate_losses
from annual_risk.policies import BuyAndHold, ToyRidgePolicy


def run(path, factory, warmup=None, every=2, fee=0.002):
    return simulate_path(np.asarray(path, dtype=float),
                         config=SimulationConfig(1000., .75, fee, every),
                         strategy_factory=factory, warmup_gross=warmup)


out = {}

# 1. Integrated counterfactual-prefix check exercises the real ToyRidge rule,
# including all fitting state. The cutoff is itself a decision boundary.
warmup = np.exp(np.array([
    [.01, -.01], [.02, -.03], [-.005, .02], [.03, .01],
    [.015, -.02], [-.02, .03], [.007, -.005], [.014, .01],
]))
path_a = np.exp(np.array([
    [.04, -.01], [-.01, .04], [.02, -.02], [-.03, .03],
    [.015, -.05], [.01, -.02], [.03, -.01], [.01, -.04],
]))
path_b = path_a.copy()
cutoff = 4
path_b[cutoff:] = np.exp(np.array([[-.6, .6], [.7, -.7], [-.4, .5], [.5, -.4]]))

for refit in [False, True]:
    runs, models = [], []
    for path in (path_a, path_b):
        class CapturingRidge(ToyRidgePolicy):
            def __init__(self):
                super().__init__(2, 2, .001, refit)
                self.internal_snapshots = []

            def decide(self, observation):
                target = super().decide(observation)
                self.internal_snapshots.append({
                    "step": observation.step,
                    "coef": self.coef_.tolist() if self.coef_ is not None else None,
                    "intercept": self.intercept_.tolist() if self.intercept_ is not None else None,
                    "prediction": self.last_prediction_.tolist() if self.last_prediction_ is not None else None,
                })
                return target

        def factory():
            model = CapturingRidge()
            models.append(model)
            return model

        runs.append(run(path, factory, warmup))

    for field in ["decisions", "trades", "snapshots"]:
        lhs = [x for x in getattr(runs[0], field) if x.step <= cutoff]
        rhs = [x for x in getattr(runs[1], field) if x.step <= cutoff]
        assert lhs == rhs, field
    prefix_audit = [[x for x in r.policy_audit if x["step"] <= cutoff] for r in runs]
    assert prefix_audit[0] == prefix_audit[1]
    internal = [[x for x in m.internal_snapshots if x["step"] <= cutoff] for m in models]
    assert internal[0] == internal[1]
    assert all(end <= x["available_rows"] for r in runs for x in r.policy_audit for end in x["label_ends"])
    out[f"suffix_invariance_refit_{refit}"] = {
        "passed": True,
        "cutoff": cutoff,
        "fit_attempts": [len(r.policy_audit) for r in runs],
        "terminal_wealth": [r.terminal_wealth for r in runs],
    }

# 2. The actual demo trace has the intended schedule, original C/T, and labels.
trace = json.loads((BASE / "annual_var_prototype/results/example_trace.json").read_text())
steps = [d["step"] for d in trace["decisions"]]
assert steps == list(range(0, 252, 21))
assert [x["available_rows"] for x in trace["policy_audit"]] == [504 + x for x in steps]
assert all(max(x["label_ends"]) == x["available_rows"] for x in trace["policy_audit"])
assert trace["trades"][-1]["kind"] == "liquidation"
assert trace["trades"][-1]["step"] == 252
assert trace["loss"] == trace["initial_capital"] - trace["terminal_wealth"]
out["shipped_trace"] = {
    "decision_steps": steps,
    "fit_attempts": len(trace["policy_audit"]),
    "n_examples": [x["n_examples"] for x in trace["policy_audit"]],
    "last_label_ends": [max(x["label_ends"]) for x in trace["policy_audit"]],
    "terminal_step": trace["trades"][-1]["step"],
    "initial_capital": trace["initial_capital"],
}

# 3. Fresh-factory use is order invariant for these deterministic policies.
paths = np.stack([path_a, path_b, path_a])
cfg = SimulationConfig(1000., .75, .002, 2)
factory = lambda: ToyRidgePolicy(2, 2, .001, True)
forward = simulate_losses(paths, config=cfg, strategy_factory=factory, warmup_gross=warmup)
permutation = np.array([1, 2, 0])
permuted = simulate_losses(paths[permutation], config=cfg, strategy_factory=factory, warmup_gross=warmup)
assert np.array_equal(permuted, forward[permutation])
assert forward[0] == forward[2]
out["fresh_factory_path_order"] = {"passed": True, "losses": forward.tolist()}

# 4. A singleton factory silently breaches an explicitly documented contract.
shared = BuyAndHold((1.,))
identical_paths = np.full((2, 2, 1), 1.1)
cfg_one = SimulationConfig(1000., 1., 0., 1)
singleton_losses = simulate_losses(identical_paths, config=cfg_one, strategy_factory=lambda: shared)
fresh_losses = simulate_losses(identical_paths, config=cfg_one, strategy_factory=lambda: BuyAndHold((1.,)))
assert abs(singleton_losses[0] + 210.) < 1e-9 and singleton_losses[1] == 0.
np.testing.assert_allclose(fresh_losses, [-210., -210.], atol=1e-9)
out["deliberate_singleton_contract_violation"] = {
    "classification": "integration risk, not shipped demo bug",
    "fresh_losses": fresh_losses.tolist(), "singleton_losses": singleton_losses.tolist(),
}

# 5. Reusing a fitted model can even carry a previous path's learned state into
# a new path whose initial history is insufficient. Refit alone does not reset.
shared_ridge = ToyRidgePolicy(1, 1, .001, True)
short_warmup = np.exp([[.01], [.02]])
first = run(np.exp([[.05], [.05], [.05]]), lambda: shared_ridge, short_warmup, every=1, fee=0)
second_shared = run(np.ones((3, 1)), lambda: shared_ridge, short_warmup, every=1, fee=0)
second_fresh = run(np.ones((3, 1)), lambda: ToyRidgePolicy(1, 1, .001, True), short_warmup, every=1, fee=0)
assert second_shared.decisions[0].target_weights == (1.,)
assert second_fresh.decisions[0].target_weights == (0.,)
out["deliberate_reused_ridge_contract_violation"] = {
    "classification": "integration risk, not shipped demo bug",
    "shared_second_first_weights": list(second_shared.decisions[0].target_weights),
    "fresh_second_first_weights": list(second_fresh.decisions[0].target_weights),
    "shared_second_audit_starts_with_old_path": second_shared.policy_audit[0]["step"] == 0 and len(second_shared.policy_audit) == 6,
}

# 6. A short last holding period is accepted and liquidated at original T.
# The toy still predicts its configured horizon=2, rather than remaining=1.
seen = []
class PartialHorizonRidge(ToyRidgePolicy):
    def decide(self, observation):
        seen.append({"step": observation.step,
                     "C": observation.initial_capital,
                     "T": observation.horizon_steps,
                     "remaining": observation.horizon_steps - observation.step,
                     "prediction_horizon": self.horizon})
        return super().decide(observation)

partial = run(path_a[:3], lambda: PartialHorizonRidge(2, 2, .001, True), warmup)
assert [d.step for d in partial.decisions] == [0, 2]
assert partial.trades[-1].step == 3 and partial.trades[-1].kind == "liquidation"
assert all(x["C"] == 1000. and x["T"] == 3 for x in seen)
assert partial.snapshots[-1].units == (0., 0.)
assert partial.loss == 1000. - partial.terminal_wealth
out["partial_horizon"] = {
    "classification": "valid mechanics; unspecified forecast/holding convention outside 252/21 demo",
    "observations": seen,
    "terminal_step": partial.trades[-1].step,
}

# 7. Trade timing before the next interval is directly checkable by a one-step
# shock: no initial history means cash over the first return, even if huge.
from annual_risk.policies import PastSignPolicy
timed = run([[2.], [.5]], lambda: PastSignPolicy(1), every=1, fee=0)
assert timed.decisions[0].target_weights == (0.,)
assert timed.decisions[1].target_weights == (1.,)
assert abs(timed.terminal_wealth - 625.) < 1e-9  # 250 reserve + 750 * .5
out["execution_timing"] = {"passed": True, "terminal_wealth": timed.terminal_wealth,
                           "decisions": [asdict(x) for x in timed.decisions]}

destination = Path(__file__).with_name("causality_results.json")
destination.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
print(json.dumps(out, indent=2, ensure_ascii=False))
