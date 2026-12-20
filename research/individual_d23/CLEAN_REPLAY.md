# Повтор кандидата из GitHub

Кандидат `abd14033fd329634cea5724c2fe9e4f6e8ad9595` получен новым `git clone` из `https://github.com/BolgovAlex/vkr-portfolio-research.git`, ветка `research/terra-b-d23-r18`. Материализованы только текст R18, шесть разрешенных CSV и папка `research/individual_d23`. Личные файлы и другие выборки не использовались

`git rev-parse HEAD` вернул указанный SHA, Python 3.9.6, после проверки `git status --short` пустой

```text
GIT_NO_LAZY_FETCH=1 python3 -B research/individual_d23/run_d23.py --check
PASS: events=30, input_scenarios=840, cash_states=36
pair_budgets=186, pair_single_shifts=1080, single_sign_reversals=4
cash_ledger_rows=4320, cash_variant_rows=8928, cash_envelope_rows=2232, cash_summary_rows=72
central_dates_consistent=30, all_dates_consistent=151, dates_after_record=59
pair_full_bounds_equal_D22=6, unknown_pair_budgets=0, unknown_cash_variants=0
B 2020-11-30 ALL: first_budget=2, minimum=-50.409580 USD
B 2020-11-30 CONSISTENT: first_budget=3, minimum=-3.629580 USD
account_credit_and_spendability=UNKNOWN

GIT_NO_LAZY_FETCH=1 python3 -B research/individual_d23/test_d23.py
PASS: exhaustive_small_budget_and_witness, shared_date_touch_zero_and_empty_reversals
PASS: unknown_zero_and_three_value_chronology, calendar_gap_edge_and_opening_equality
PASS: same_day_ex_and_CAG_given_scenarios, common_delay_no_double_credit_and_threshold
REJECTED_AS_EXPECTED: DG_deadline_and_three_account_substitutions, tampered_cash_and_pair_outputs
```

[Команды создания чистой копии и повтора](README.md#проверки-и-границы). Окончательный опубликованный SHA и проверка его чистой копии передаются в карточке сдачи
