# A6 internal audit: statistics and generators

This is an internal technical audit of the frozen A5 prototype, not an independent external review or a market validation. The source directory `/workspace/scratch/187c6f5dfcf2/annual_var_prototype` was read only. No full demo, simulator benchmark, `run_checks.py`, or write to the frozen directory was performed. Imports used `PYTHONDONTWRITEBYTECODE=1`.

Audit runtime: Python 3.12.14, NumPy 2.3.5, SciPy 1.17.0, matching the saved report. The reproducible small probes are in `probe_statistics.py`, and their outputs are in `probe_results.json` in this directory. Source references below are to frozen A5.

## Overall conclusion

The statistical workflow is correctly scoped as conditional Monte Carlo for a fixed synthetic generator and a fixed selected policy. The default saved VaR, interval, exceedance count, exact probability upper bound, selection rule, and stream fingerprints reproduce. The order-statistic confidence interval handles atoms and insufficient sample sizes correctly in the tested domain. No mistaken use of simulated paths as new real observations was found.

One substantive input-validation defect was confirmed: invalid small covariance matrices are accepted because tolerances have absolute floors. There is also a lower-priority, one-ULP quantile-boundary precision limitation inherited from NumPy's `inverted_cdf` implementation. Neither affects the published default demo values.

## Confirmed defect S1: covariance validity depends on its scale

Location: `annual_risk/generation.py`, lines 52–59.

The symmetry test uses absolute `atol=1e-15`; the PSD test permits eigenvalues down to `-1e-12 * max(1, max(abs(covariance)))`; the downstream NumPy sampler uses absolute `tol=1e-12`. The floor at 1 means a tiny negative variance is accepted even when it is 100% of the matrix's scale. NumPy's default SVD sampling then produces real nonzero randomness from the invalid input.

| Input | Expected | Observed |
| --- | --- | --- |
| `[[-1.0]]` | Reject negative variance | Rejected |
| `[[-1e-13]]` | Reject negative variance | Accepted; `max(abs(G-1)) = 6.169716895154664e-7` for 20 draws, seed 42 |
| `[[1,2],[2,1]]` | Reject eigenvalue −1 | Rejected |
| `1e-13 * [[1,2],[2,1]]` | Reject eigenvalue −1e-13, one third of the positive eigenvalue magnitude | Accepted; `max(abs(G-1)) = 1.0468094169269193e-6` |
| `[[1e-16,0],[1e-15,1e-16]]` | Reject large relative asymmetry, and reject indefinite symmetric part | Accepted; symmetric-part eigenvalues −4e-16 and 6e-16 |
| Zero covariance | Accept; deterministic exponential of the means | Accepted, correctly deterministic |
| Rank-one PSD covariance `1e-4 * [[1,1],[1,1]]` | Accept singular PSD | Accepted |

Minimal reproduction:

```python
synthetic_joint_paths(1, 20, [0], [[-1e-13]], 42)
```

Impact: the public generator accepts a mathematically invalid covariance matrix and silently simulates another distribution. This is a correctness defect in the input contract, not merely an unnecessarily loose statistical estimator. The demonstration covariance is strictly positive definite at an ordinary scale and is unaffected.

Recommended correction: validate symmetry and PSD relative to matrix scale, with explicit handling of the all-zero matrix. Distinguish tolerable eigensolver roundoff from a materially negative eigenvalue; if tiny negative eigenvalues are accepted, make their projection to zero explicit rather than relying on the SVD sampler's handling of invalid covariance. Preserve the established valid-input sampling path where possible so the unchanged default run retains its reproducibility.

Meaningful regression: the validity decision for `s*C` should be invariant over reasonable positive scales `s`. Reject the same invalid matrix at scales 1, 1e-6, and 1e-13; retain zero and singular PSD acceptance. Include a relatively asymmetric tiny matrix separately, since a PSD-only change does not address symmetry tolerance.

## Lower-priority limitation S2: one-ULP inverse-CDF rank boundary

Location: `annual_risk/risk.py`, line 33; behavior originates in NumPy 2.3.5's `quantile(method="inverted_cdf")`.

```python
alpha = np.nextafter(1/3, 1.)       # 0.33333333333333337
empirical_var([1,2,3], alpha)       # observed 1.0
1/3 < alpha                        # True
```

The mathematical generalized inverse at this alpha is 2 because `F_n(1)=1/3 < alpha`. The intermediate floating-point multiplication `3*alpha` rounds to exactly 1.0. Similar examples occur at `nextafter(3/7,1)`, `nextafter(1/9,1)`, and `nextafter(.35,1)` for 100 observations. This can put a grid candidate on the wrong side of an atom when the requested alpha is within one ULP of an empirical CDF step.

Severity is low for this prototype: alpha=0.90 and the default sample sizes are unaffected, and the behavior follows the selected NumPy API. It should not be presented as a broad statistical-formula error. Options are to document finite-precision boundary semantics, or calculate/check the rank with an explicitly chosen probability representation if exact generalized-inverse semantics are required. A regression should distinguish alpha exactly at a rational CDF boundary from the next representable value above it; careless `ceil(n*alpha)` alone has the same issue. The desired semantics for decimal inputs such as 0.9 must be specified before choosing an exact-rational remedy.

## Definitions and inference verified

### Terminal loss, signs, atoms, and the strict limit

`engine.py` returns `initial_capital - terminal_wealth`. `risk.py` keeps the sign and uses a loss quantile, so profitable deterministic paths correctly have negative VaR. It does not interpolate between observed losses.

For a distribution function F and `q_alpha = inf{x: F(x) >= alpha}`, the exact relation is

`q_alpha <= L <=> F(L) >= alpha <=> P(loss > L) <= 1-alpha`.

Thus counting strictly `loss > L` is correct; `loss == L` is admissible. Atoms do not invalidate this equivalence. Example: losses `[-5,10,10,11]` at alpha=.75 give VaR=10 and an exceedance rate of .25 for L=10. At alpha just above .75 the VaR becomes 11 for this exactly representable boundary. The code follows this convention.

### Quantile confidence intervals, including atoms

For sorted losses `X_(1),...,X_(n)`, the implementation uses artificial endpoints `X_(0)=-inf`, `X_(n+1)=+inf`, lower rank `l = Binom(n,alpha).ppf(tail)`, and upper rank `u = Binom(n,alpha).ppf(1-tail)+1`, with `tail=(1-confidence)/2`.

The coverage statement is correct. At a generalized quantile q, `F(q-) <= alpha <= F(q)`. The lower-bound failure probability `P(X_(l)>q)` is bounded by the corresponding lower binomial tail at alpha, while the upper-bound failure probability `P(X_(u)<q)` is bounded by the upper binomial tail at alpha. Their sum is at most `1-confidence`. Equality need not hold: atoms can increase coverage. Retaining infinite endpoints when no finite order statistic can support the bound is essential and implemented.

Independent test evidence: enumerate every sample histogram from support `[-5,10,25]` with probabilities `[.25,.5,.25]`, compute histogram probabilities directly with multinomial coefficients, and accumulate whether the public function's interval contains the exact population quantile. All 45 combinations of n in `{1,5,12}`, alpha in `{.1,.25,.5,.75,.9}`, and confidence in `{.8,.95,.999}` meet coverage. This test does not reproduce the implementation's binomial rank formula. The closest case to the target in this grid has coverage 0.9996083378791809 at n=12, alpha=.75, confidence=.999.

Additional extreme inputs, including alpha `nextafter(0,1)`, 1e-300, 1e-16, and `nextafter(1,0)`, and confidence near both representable endpoints, produce ordered intervals without NaN in a 100-case grid. Rounding `1-tail` to 1 at the most extreme confidence can produce a more conservative infinite endpoint; it does not make the tested bounds anti-conservative. A 1-observation 95% quantile interval at alpha=.95 remains `[-inf,+inf]`, as it should.

Recommended additional regression: retain a compact exact finite-support enumeration test at a CDF boundary and an atom. The existing `test_exact_order_statistic_coverage` is useful but reproduces the same rank formula, so it cannot alone detect a shared off-by-one error or an incorrect claim about atoms.

### One-sided Clopper–Pearson and confirmation semantics

`Beta.ppf(confidence, k+1, n-k)` for k<n and 1 for k=n is the correct one-sided upper Clopper–Pearson bound. `model_limit_confirmed` checks that this bound is at most `1-alpha`; alpha and confidence remain separate parameters. This confirms the model probability limit at the stated procedure confidence, not a probability-one guarantee of market safety.

All 63 exact coverage checks passed for n in `{1,10,100}`, confidence in `{.8,.95,.999}`, and true exceedance probability in `{.001,.01,.05,.1,.5,.9,.999}`. Each test sums binomial PMF mass over counts whose public-function upper bound covers the true probability. The minimum excess over target in that grid is the n=10, confidence=.999, p=.5 case, whose coverage is 0.9990234374999998.

The analytic zero-count threshold also checks sample-size logic. With confidence=.95 and alpha=.95, 58 zero-exceedance paths give upper p=0.050339338330420105 (not confirmed), while 59 give p=0.04950760988822693 (confirmed). There is no automatic confirmation simply because the observed count is zero.

## Conditional independence and adaptive selection

`run_demo.py` spawns separate SeedSequence children for the synthetic history, selection, validation, and benchmarks. The grid uses common selection paths, every grid point is checked, and `choose_candidate` is called before validation paths are generated. Validation does not choose another candidate after a failure. Each path receives a fresh policy instance.

Conditional on the fixed library and the selection outcome, the selected policy is fixed and the validation paths are iid draws under that generator. They may have serial dependence within each annual path; the risk inference requires independence across annual path losses, not independence of all daily returns. Sharing the same fixed library and warmup does not invalidate this conditional Monte Carlo inference. It does mean that the two stages share library/model estimation uncertainty and are not independent new histories of the real market.

The report and README state that zero real market observations were used; the 504-row library is synthetic, and simulation counts are not real-year counts. No misrepresentation was found.

The existing stream test only demonstrates different draws; it cannot empirically prove independence. The stronger evidence is the explicit stream construction and absence of validation feedback in the workflow. A useful workflow regression would verify that validation generation and output cannot alter the already selected candidate. Mutating validation data should change only validation outcomes, not chosen_fraction.

## Joint stationary bootstrap: what is and is not preserved

Implementation lines 93–102 match the described stationary bootstrap: a uniform initial row, then a restart with probability `r=1/mean_block_length`, otherwise a circular advance by one. All assets use the same index, so simultaneous cross-asset relationships in a row are preserved exactly. The marginal row distribution is uniform, and independent paths are generated conditional on the library.

Temporal dependence is retained within continuation blocks but altered by restarts and circular seams. The implementation is not an exact model of the original process's conditional next-return distribution. Its first simulated row is uniform over the library, regardless of the last observed warmup state. It can transition from the last library row to the first, and restarts splice unrelated historical positions.

The transition matrix for H rows is `P=(1-r)C+rU`, where C is circular advancement and U has all entries 1/H. For centered scalar library values x and lag k, the generated covariance is `(1-r)^k` times the library's circular lag-k covariance. For x=`[-3,-1,1,3]` and mean block length 8, circular lag-1 covariance is −1 and generated lag-1 covariance is −0.875. Thus even the library's circular lag covariance is not preserved unchanged.

This is a modeling limitation, not an implementation bug. The README already describes the algorithm and says its use for future annual paths is a model assumption. A short explicit sentence about restart/circular seams and lack of conditioning on the last market state would make that limitation harder to miss. Tests should not claim that an observed contiguous index run directly measures a geometric block length: a restart can randomly land on the same next index, so `P(I_(t+1)=(I_t+1) mod H)=1-r+r/H`, not just `1-r`.

Recommended behavioral regressions: a controlled-randomness test of restart, continuation, and wraparound; and a small transition-law check against `P=(1-r)C+rU`. Keep exact asset synchrony and valid-index tests. The current near-infinite-block test verifies continuation and wraparound, but does not exercise realistic restarts.

## Saved results and reproducibility

Saved arrays have shapes: candidate_fractions `(5,)`, selection_losses `(5,256)`, validation_losses `(1024,)`. Selection VaRs were independently calculated as sorted element `ceil(9*n/10)` with integer arithmetic and match every reported value exactly:

| f | VaR |
| --- | ---: |
| 0 | 0 |
| .25 | 48.69083532254183 |
| .5 | 97.38167064508366 |
| .75 | 146.0725059676256 |
| 1 | 194.76334129016743 |

The selected grid fraction .25 is correct for the demonstrated limit 80. Loss scaling with f is present in these arrays and is explicitly described as a property of the toy policy, not a general Kelly property.

Every field of the recomputed validation summary equals the saved JSON, including VaR=51.73440734971973, 95% quantile interval `[49.46176889514413,54.18170134625086]`, 10/1024 strict exceedances, rate .009765625, upper CP bound .01650835830108534, and `model_limit_confirmed=True` for alpha=.9 and L=80.

The inexpensive path-generation-only repeat also matches both saved path hashes exactly:

- Selection: `1d4717f735011d15f0c25e3bfb8e95f94946acc1b015df393703d29de032a17f`.
- Validation: `849a877de9381e0b7f39665d326744599cf5e2355a1af67cef0e5aec2243b6d7`.

No new performance claim is made by this audit. Timing reproduction belongs to the root audit's separate full run; saved timings are one-run observations and documented as such. The statistical reproduction here takes under a second on this runtime and does not exercise the portfolio benchmarks.

## Evidence scope and next steps

Fix S1 and add scale-invariance regressions before calling the generator contract fully validated. Decide whether S2 merits a strict API correction or a documented floating-point boundary convention. Add one finite-support quantile coverage regression and one explicit stationary-bootstrap restart/transition regression. Preserve the positive findings: the main VaR/CP workflow, loss signs, strict equality convention, conditional scope, and saved default statistics did not require formula changes.

No external source was used for these findings. Their basis is source inspection, exact mathematical reasoning, and the executable internal probes supplied here.
