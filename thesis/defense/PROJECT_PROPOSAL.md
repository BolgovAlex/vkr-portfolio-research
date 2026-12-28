# Application of Kelly criterion to Portfolio Management

Project Proposal · Bachelor's Programme in Applied Mathematics and Informatics

Aleksandr Bolgov · Faculty of Computer Science · HSE University

Academic year 2026/2027 · Version for author review

## Abstract

This study examines whether scenario-based Kelly allocation improves net compound growth relative to a calendar-rebalanced Markowitz portfolio when both policies face the same dated US equity universe, trading rules, and annual risk restrictions. The empirical design pairs outcomes by month and models the transition from target weights to executable integer share orders, cash settlement, and the value of the resulting positions. A methodological contribution is a sharp upper probability of exceeding a loss threshold for a fixed order batch under a specified price scenario law. The bound depends on which observations an execution rule can use and is attained by choosing a feasible fill pattern in each group of indistinguishable paths. In a controlled example, the sharp upper probability rises from 0.9% to 1.2% when the rule can use the full future path. Across 24 matched development months, the Kelly advantage remains unestablished. A separate scenario replay on the 2021 calendar shows sensitivity to restricted execution. The reserved history has yet to meet the data admission criteria. The resulting evidence supports a reproducible study of execution risk and conditional policy comparisons.

**Key words** Kelly criterion, portfolio selection, partial execution, value at risk, historical replay

## Introduction

An allocation model prescribes how much capital to assign to individual assets. A portfolio manager must then turn those weights into orders, handle failures to execute, and finance the next trades from the proceeds that have actually settled. The difference becomes material in a falling market. A strategy may plan to reduce exposure precisely when a sale is unavailable. A retrospective calculation that ignores this transition can exaggerate the protection implied by the target weights. The thesis therefore studies allocation and execution within the same accounting model for individual US equities.

The primary research question is whether scenario-based Kelly allocation produces a practically meaningful increase in annualized net compound growth over a monthly Markowitz control under common conditions. The comparison fixes the available assets, cash accounting, commission schedule, signal dates, and rules for orders. A separate question concerns the risk of an individual order batch. Given a price scenario law and a set of feasible fill patterns, how large can the probability of a loss above a specified threshold become when the execution rule observes only limited information? The portfolio comparison assesses an empirical hypothesis. The batch question has an exact mathematical answer under stated assumptions.

The work has three outputs. The first is a transparent comparison of allocation policies with uncertainty estimates and a record of failed data admission. The second is a method that quantifies the effect of information on the upper probability of a large loss and identifies a fill rule that attains the bound. The third is a reproducible implementation that exposes portfolio targets, orders, balances, risk estimates, and reasons for refusal. The main empirical sample covers the development period. The proposal identifies the evidence needed before the reserved period can support a confirmatory conclusion.

## Literature Review

Markowitz (1952) formulated portfolio selection as a tradeoff between expected return and variability. Kelly (1956) established an expected logarithmic growth criterion. These principles motivate different objectives on a common set of return scenarios. Peterson (2018) formulates a joint logarithmic objective and examines a decoupled numerical approximation. Carta and Conversano (2020) compare implementations across rebalancing schedules and report the importance of turnover. Hsieh and Yu (2024) integrate trading costs and distributional uncertainty into log optimal allocation. These studies make clear that a comparison of abstract objectives alone cannot establish net portfolio performance. The thesis evaluates the objectives on the same dated universe and tracks the cash and positions reached after whole share orders under common transaction rules.

The risk measure also determines what the comparison can establish. Busseti et al. (2016) study the chance that wealth crosses a floor along a trajectory. Here an annual terminal loss is the difference between starting capital and the net value after 252 subsequent sessions. Maximum drawdown measures decline from a previous peak. The two measures respond to different features of a price path and appear separately in the results. Expected shortfall is defined by averaging the upper loss quantiles, including the relevant fraction of an atom in a discrete law (Rockafellar & Uryasev, 2002). This distinction matters for the finite scenario law used in the year replay.

Execution uncertainty has its own literature. Zhu et al. (2024) study uncertain fills through a model of conditional orders in a dark pool. Pflug and Pichler (2012) distinguish the values of stochastic outcomes from the information available for decisions. The proposed batch model uses that separation to define admissible execution rules and construct a sharp bound on threshold exceedance. The transformation from a fractional loss inequality to a sign test follows a standard idea in fractional programming (Dinkelbach, 1967). For a fixed information group, the resulting objective is a weighted version of a maximum feasible subsystem problem, whose general computational difficulty is studied by Amaldi and Kann (1995). The contribution is the combination of these ingredients for a cash financed portfolio batch, an attainable witness for the bound, and a measured gap between progressively richer information classes on the same order packages.

## Methods

### Dated data and paired portfolio comparison

The unit of asset admission is a security issue on a signal date. The research ledger links ticker changes, cash entitlements, splits, and other corporate events to the security identifier. Each signal uses only inputs admitted by its availability rule. Historical prices that enter the return scenarios, dated membership, and cash entitlements play different roles. A missing nominal price or an unresolved entitlement can stop a path even when the issue is otherwise eligible for a signal. The records distinguish the permission to include an issue, availability of an outcome for evaluation, and evidence supporting an execution assumption. This separation reduces leakage from knowing the fate of a position before the trade.

Both policies use the same scenarios and start with USD 100,000. The main test uses long positions without leverage and a 10 basis point commission per side. Markowitz balances mean portfolio return against a variance penalty. Kelly maximizes the mean logarithm of the portfolio wealth multiplier computed jointly across securities. The ledger converts target weights into whole share orders subject to the same available cash and position constraints. It records transaction charges, unsettled proceeds, and payments. The closing price and evidence of daily activity enter a conditional fill rule. A verified target auction record would add evidence on the price, volume, and timing of the market event. The actual priority of a hypothetical order would still depend on the execution model.

The 24 completed development intervals run from 3 April 2017 to 1 April 2019, measured between execution dates. The paired outcome for a month is the difference in log growth between the two completed accounts. The main effect is the exponential of twelve times the mean monthly difference, minus one. A 0.5% annual point estimate is the prespecified threshold of practical interest. The positive decision also requires a lower bound above zero in the paired 95% interval, annual risk admission, and compliance with the drawdown and turnover tolerances. This rule supports a positive practically relevant point estimate when all conditions hold. A confidence claim that the effect itself exceeds 0.5% would require a lower bound at that threshold. The interval uses 10,000 circular block bootstrap resamples of 24 monthly differences with four blocks of six months in each resample (Politis & Romano, 1991). The number of replicates reduces Monte Carlo noise in the interval calculation. The underlying information remains limited to the observed months.

An additional paired comparison replaces the historical mean return input inside the same Kelly policy with a ridge forecast (Hoerl & Kennard, 1970). The forecasts use common dated outcomes. Forecast error and realized portfolio growth are reported separately because a small change in average prediction error can change portfolio weights, commissions, and the subsequent account path. For this development experiment, the return label is treated as available after the final archived mark. Certification of the first publication time of every historical price and corporate event remains outside the available evidence.

### Annual terminal risk and partial execution

The annual simulation uses a commission of three basis points per side, starts from a dated account, and records its entire 252-session path. At each signal the strategy recomputes orders, permitted executions, and balances. The models of prices, trading conditions, and corporate entitlements provide joint inputs. One illustrative profile uses a 95% quantile and a 25% terminal loss budget. A stricter profile uses a 99% quantile and a 10% budget. Risky asset share limits are selected on development calendars. A second set of draws from the fixed scenario model checks the numerical estimates. The replay on a separate 2021 calendar keeps those limits fixed. This provides a check of transfer outside the fitting calendars under the same modeling protocol.

The theoretical analysis considers the positions reached after one batch. Each order is fully executed or rejected, and existing positions and settled cash cover the orders in advance. This makes all allowed patterns feasible by construction. For a fixed batch and price path, the terminal loss from holding the reached positions is a ratio. The numerator is affine in the binary fill indicators. The denominator is the positive value of the portfolio after the transition measured at the signal marks. Multiplying a strict loss threshold inequality by this denominator produces a linear expression in the indicators. Each pattern can therefore be evaluated through a sign test for every path.

The execution observation partitions the paths into cells. Each cell uses the same feasible family, and the rules can choose a pattern independently in each cell. The maximum exceedance probability is the sum, across cells, of the largest probability mass that a single pattern can assign to exceedances within that cell. To prove sharpness, each rule is bounded above by the sum of the separate cell maxima. Combining a maximizing pattern from every cell gives a feasible rule that attains this sum. Refining the observation cannot decrease the bound because all coarser rules remain feasible. The increase is strict exactly when at least one original cell has no pattern that maximizes the mass in all its refined cells. This condition identifies where additional information changes the risk estimate. The full future path gives an upper envelope relative to any rule restricted to information observed at execution.

## Anticipated and Achieved Results

### Development evidence

The three settings of the Markowitz variance penalty give different comparisons on the 24 common development months. With gamma equal to 1, the annualized Kelly effect is -0.0217%, with a 95% interval from -0.1257% to +0.0851%. The interval is inside the specified practical equivalence region for this conditional branch. With gamma equal to 3 the estimate is +0.4859%, with a wide interval crossing zero. With gamma equal to 10 the additional turnover is 114.24 percentage points, above the allowed difference of 25 percentage points. The revised account for two of those settings uses a conditional sale of ISRG supported by the daily price and activity evidence. The risk checks on these development accounts concerned fixed positions. The full annual risk gate for the adaptive S01 policies remains open. The reserved 2022-2025 history has zero admitted months out of 48 under the joint data contract, so the confirmatory comparison remains unevaluated.

Ridge decreases the point estimate of mean squared prediction error by 0.049% on 4,484 evaluated outcomes grouped in 24 months. Its after-cost annual effect relative to the historical mean is -7.63%, with a six-month block interval from -16.27% to +0.016%. The sample therefore supplies no evidence of additional economic value for the tested forecast. The result also illustrates why forecast accuracy and the value of a trading policy require separate comparisons.

### Execution and risk evidence

The constructed order batch gives maximum probabilities of 0%, 0.6%, 0.9%, and 1.2% for four grouped fill patterns, one arbitrary fixed pattern, patterns conditioned on the first simulated close, and patterns allowed to use the full price path. At a probability budget of 1% the last two information classes produce different admissibility decisions. In 36 admitted development batches, the successive expansions raise the empirical maximum in six, one, and two batches. The admission status remains the same in every batch. The example establishes the possibility of a status reversal. The replay measures how frequently the estimate changed on the tested packages under the specified law.

In the six weighted scenarios on the 2021 calendar, the least scenario weight exceeds the tail mass for both the 95% and 99% profiles. As a consequence, both value at risk and expected shortfall equal the maximum terminal loss. Markowitz breaches both budgets with losses of 26.04% and 14.56%. With prices held fixed in one crisis scenario, restricting execution increases the moderate Markowitz loss from 11.32% to 26.04%. Kelly passes both budgets in this scenario set, while strict Kelly loses 11.78% in a separate persistent stress test and breaches its 10% budget. The 2021 calendar was excluded from calibration for this exercise and had been examined previously in the project. These outcomes establish dependence on the combined price and execution law. They share a calendar and represent six branches of a scenario model, so their weights describe the model rather than real market frequencies.

### Completion and evaluation

The primary empirical result can be extended once common dated payments, prices, and execution inputs satisfy the admission rules. The candidate and control settings would then be frozen before outcomes on an eligible new block are examined. Pending that evidence, the contribution can be evaluated by checking the assumptions and proof, reproducing the batch counters, and testing the sensitivity of the annual comparisons to execution. A separate five-year SPY exercise compares dynamic and calendar policies for a contribution goal under a fixed exposure profile. Across seven partly overlapping windows, the median difference in inflation-adjusted marked terminal wealth before conditional liquidation is +0.447% of starting capital for the dynamic policy relative to the calendar policy. That exercise describes a different portfolio and objective.

## Conclusion

The proposed thesis combines a paired comparison after costs with an exact result about the information used in a stylized execution process. Development estimates remain insufficient to establish Kelly superiority. The demonstrated risk differences, exact bound, and explicit data admission rules support the research contribution independently of that empirical outcome. The reproducible package makes the calculations and their conditions available for examination. The final defense will explain the proof, show the application on a fixed example, and state the limits of inference from historical and model based evidence.

## References

Amaldi, E., & Kann, V. (1995). The complexity and approximability of finding maximum feasible subsystems of linear relations. *Theoretical Computer Science, 147*(1-2), 181-210. https://doi.org/10.1016/0304-3975%2894%2900254-G

Busseti, E., Ryu, E. K., & Boyd, S. (2016). Risk-constrained Kelly gambling. *The Journal of Investing, 25*(3), 118-134. https://doi.org/10.3905/joi.2016.25.3.118

Carta, A., & Conversano, C. (2020). Practical implementation of the Kelly criterion: Optimal growth rate, number of trades, and rebalancing frequency for equity portfolios. *Frontiers in Applied Mathematics and Statistics, 6*, 577050. https://doi.org/10.3389/fams.2020.577050

Dinkelbach, W. (1967). On nonlinear fractional programming. *Management Science, 13*(7), 492-498. https://doi.org/10.1287/mnsc.13.7.492

Hoerl, A. E., & Kennard, R. W. (1970). Ridge regression: Biased estimation for nonorthogonal problems. *Technometrics, 12*(1), 55-67. https://doi.org/10.1080/00401706.1970.10488634

Hsieh, C.-H., & Yu, X.-R. (2024). *On cost-sensitive distributionally robust log-optimal portfolio* [Preprint]. arXiv. https://arxiv.org/abs/2410.23536

Kelly, J. L., Jr. (1956). A new interpretation of information rate. *Bell System Technical Journal, 35*(4), 917-926. https://doi.org/10.1002/j.1538-7305.1956.tb03809.x

Markowitz, H. (1952). Portfolio selection. *The Journal of Finance, 7*(1), 77-91. https://doi.org/10.1111/j.1540-6261.1952.tb01525.x

Peterson, Z. (2018). *Kelly's criterion in portfolio optimization: A decoupled problem* [Preprint]. arXiv. https://arxiv.org/abs/1710.00431v2

Pflug, G. C., & Pichler, A. (2012). A distance for multistage stochastic optimization models. *SIAM Journal on Optimization, 22*(1), 1-23. https://doi.org/10.1137/110825054

Politis, D. N., & Romano, J. P. (1991). *A circular block-resampling procedure for stationary data* (Technical Report No. 370). Stanford University. https://statistics.stanford.edu/technical-reports/circular-block-resampling-procedure-stationary-data

Rockafellar, R. T., & Uryasev, S. (2002). Conditional value-at-risk for general loss distributions. *Journal of Banking & Finance, 26*(7), 1443-1471. https://doi.org/10.1016/S0378-4266%2802%2900271-6

Zhu, J., Sun, X., & Li, T. (2024). Execution uncertainty of dark pools and portfolio balance. *Finance Research Letters, 63*, Article 105276. https://doi.org/10.1016/j.frl.2024.105276

## Appendix A Project Evidence

The repository links below require access to the private project. Its reviewer ZIP contains derived results and offline checks. Raw prices and the complete annual risk replay inputs are governed by the source and repository access rules. Primary records for the six target auctions have yet to be obtained.

- [S01 protocol and paired development comparison](https://github.com/BolgovAlex/vkr-portfolio-research/tree/0c7c2c52aa9abc3d62fdd56d566e9d5654e2126d/research/completion/m03_s01_isrg_sale)
- [Paired ridge experiment](https://github.com/BolgovAlex/vkr-portfolio-research/tree/0c7c2c52aa9abc3d62fdd56d566e9d5654e2126d/research/completion/m04_s01_ridge)
- [Conditional execution proof and reproducible batch evidence](https://github.com/BolgovAlex/vkr-portfolio-research/tree/64a0a99c0c291db1bf607e607f293d61f2e38413/research/algorithm_growth/conditional_execution)
- [Five year SPY replay](https://github.com/BolgovAlex/vkr-portfolio-research/tree/a0406046ecc1131caef1320d2c46511650b106a3/research/algorithm_growth/goal_yearly_replay)
- [Reviewer package with annual replay outputs and execution records](https://github.com/BolgovAlex/vkr-portfolio-research/tree/b4435db746389fe485f25f62b50a9d643146ebcc/research/submission)

## Description of the Use of Generative Models

OpenAI Codex (GPT-6 assistant, https://openai.com/codex/) was used to draft this English version from the research outline, manuscript, and validated calculation reports. The model produced the wording of the abstract and body, organized citations and evidence, and proposed edits. Its assistance made the structure and traceability easier to review. The figures and claims were checked against the cited reports. The version is marked for author review because authorship, the final accepted word count, and the permissibility of retaining generated text must be established for the submitted version. The exact deployed model variant was not exposed in this session. The production prompt is recorded in the footnote.[^1]

Word Count: 2195 (main prose)

[^1]: Actual user prompt for this draft, in Russian: «давай дальше, доведи Project Proposal на английском по требованиям Вышки и собери защиту ВКР: слайды, демо М08 и ответы на вопросы по новизне и результатам. готовое пушь в мейн» Model: OpenAI Codex, GPT-6 assistant, https://openai.com/codex/.
