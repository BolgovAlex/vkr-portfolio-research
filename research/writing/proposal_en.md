# Research Proposal

## Title

Application of the Kelly Criterion to Portfolio Management under Trading,
Accounting, and Annual Risk Constraints

## Research question

The thesis studies whether a long-only portfolio policy based on the Kelly
criterion can improve net portfolio growth relative to a calendar-based
Markowitz control when both methods use the same information set, investable
universe, execution convention, transaction costs, and risk rule. A separate
ablation asks whether a fixed machine-learning return input adds economic
value inside the same Kelly policy.

## Data and information timing

The empirical unit is an identified US equity issue rather than a ticker.
The research pipeline joins point-in-time admission, nominal prices,
fundamental variables, corporate actions, trading states, and cash-accounting
events. Features and completed labels must be available before each decision.
Orders, fills, settlement, dividends, stock rights, fractional entitlements,
and positions carried after an issue leaves the admission roster are recorded
separately.

The development evidence covers a common monthly cash-account interval from
March 2017 to April 2019 and a technical full-year replay for 2020. The
2022-2025 history had previously been accessible and cannot be described as
an unseen test set. It was reserved for a frozen comparison, but no strict
common cash path was released for its 48 signals. Consequently, the main
2022-2025 hypothesis is currently not evaluated.

## Methods

Kelly weights maximize expected log wealth over a joint scenario law subject
to long-only, cash, concentration, and risk constraints. The principal
control is a calendar Markowitz portfolio estimated on the same dated inputs.
Trades are converted to feasible whole-share positions, charged transaction
costs, and passed through a common nominal ledger. The study distinguishes
terminal loss from initial capital, maximum drawdown, and a floor touch.
Annual VaR and expected shortfall belong to the realized adaptive policy,
including its later decisions and execution outcomes.

The ML ablation changes one forecast input while holding the Kelly optimizer,
calendar, accounting, and execution logic fixed. Sensitivity checks vary
transaction costs and execution availability. Any policy selection and its
annual risk evaluation must use separate path samples.

## Current empirical evidence

The common development account contains 503 valuations, 25 signals, and 24
completed monthly intervals. In the accepted limited comparison, the
annualized relative result of Kelly versus monthly Markowitz is -5.86%, and
the paired 95% interval includes zero. The ML ablation produces mixed evidence:
its technical-2020 cash result improves while its forecast metrics disagree
across the two fixed baselines. ML is therefore retained as a sensitivity
analysis and is not promoted to the principal input.

Execution stress on the technical 2020 calendar changes later decisions,
terminal wealth, and drawdown, showing why static terminal comparisons are
insufficient. The available broad historical layer does not identify the
annual tail of the adaptive policy. None of 46 candidate annual windows has a
complete daily layer of nominal marks, trading-state evidence, and economic
rights, and only two realized policy windows are non-overlapping. Their
zero-breach one-sided 95% upper bound is 77.64%. A hypothetical best case with
four independent source windows gives 52.71%, although none of those windows
is a complete broad cash path. Neither figure estimates VaR. At least 59
independent zero-breach paths are required to certify a 5% breach probability
and 299 for 1%.

## Expected contribution

The intended contribution is a reproducible comparison that connects
portfolio optimization to information timing, feasible orders, settlement,
corporate rights, and annual risk. The thesis also reports negative and
unidentified results explicitly. It does not infer market-wide superiority
from a technical year, overlapping windows, or synthetic stress.

## Remaining work

The annual-risk result requires a versioned joint dated release with daily
marks, trading states, roster changes, and cash and stock rights for positions
that may remain after roster exit. The selected risky share must then be
chosen and evaluated on separate path samples. The manuscript still requires
a primary-source literature review, final figures and tables, Russian and
English abstracts, practice materials, and a clean reproduction package.
