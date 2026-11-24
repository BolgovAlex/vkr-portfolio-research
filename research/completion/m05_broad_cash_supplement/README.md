# M05 broad 268-issue cash source supplement

The frozen 2019-12-31 roster has 268 exact CUSIPs, 253 consecutive closes and 252 return sessions. The same-issue provider event census contains 905 common cash dividends and zero recorded in-window splits or other provider basis events. The nominal price basis comes from the existing pre-origin S04 scale for each exact issue. Later adjustments embedded in provider quotes are handled by that scale. Corporate rights, missing provider events and broker readiness require their own evidence.

The cash supplement reconciles all 135 V1 unmatched dividends to per-share nominal USD and a documented payable date. It keeps the original V1 flag in each row. The recovery uses exact-issue S04 records, prior issuer overlays and newly reviewed issuer filings. TPR issuer terms use the later Tapestry CUSIP documented in the OCC notice. PVH contributes four sensitivity rows of $0.0375 each. Its issuer filings confirm the four amounts and the archived Digrin and StockScan rows agree on ex and payable dates. The exact declaration dates are omitted because published market histories disagree.

| Return block | Candidate starts | Archival supported | Sensitivity supported |
|---|---:|---:|---:|
| 21 sessions | 232 | 145 | 232 |
| 63 sessions | 190 | 7 | 190 |
| 252 sessions | 1 | 0 | 1 |

The archival rule admits 845 cash events across grades that include issuer evidence, Nasdaq and reconciled two-source archives. It excludes the four PVH rows and 56 of the 60 payable dates beyond the origin. The four remaining January 2020 schedules were published in 2019 by DTE, RJF, RSG and ZBH. The sensitivity rule admits all 905 rows for synthetic calculations. It does not establish broker posting or settlement.

Each donor contains its base close followed by the stated number of return sessions. A return block is admitted when all exact-issue cash terms with an ex-date inside its return sessions qualify under the selected rule. The seven archival 63-session starts use base closes from May 21 through May 30, 2019. Their combined return span is May 22 through August 28. They overlap heavily and contain no events payable beyond the origin. Repeated sampling from these seven starts gives limited evidence about annual tail risk.

`cash_events.csv` records original dates, nominal amounts, evidence grades and source receipts. `pay_session` and `pay_lag_sessions` map the contractual payable date to the first session on or after it for synthetic cash scheduling. The exchange calendar extends across the origin for this mapping. All donor price moves remain at or before 2019-12-31. No reserved returns or execution labels enter the calculation.

`reviewed_terms.csv` records the newly reviewed terms and evidence URLs. `donor_starts.csv` enumerates both eligibility flags for every start. `verification.json` records the counts and file hashes.

Run the verifier from the root of the restored snapshot.

```sh
python -m tools.s09.m05_broad_cash_supplement --check
```
