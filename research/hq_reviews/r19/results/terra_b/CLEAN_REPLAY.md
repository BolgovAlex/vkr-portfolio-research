# Повтор кандидата из GitHub

Кандидат `59cbe682f8983b46fd0835ee5132fc33367bc93b` получен новым `git clone` из `https://github.com/BolgovAlex/vkr-portfolio-research.git`, ветка `research/terra-b-r19`. Материализованы общие правила R19, три разрешенных CSV и каталог Terra B, личные файлы и другие выборки не использовались

`git rev-parse HEAD` вернул указанный SHA, Python 3.9.6, после проверки `git status --short` пустой

```text
GIT_NO_LAZY_FETCH=1 python3 -B research/hq_reviews/r19/results/terra_b/run_cash.py --check
PASS: cash_keys=36, grid_cells=96, grid_budget_rows=2976
variant_rows_checked=8928, lower_bounds_verified=8928, upper_bounds_verified=8928
witnesses_reconstructed=17856, no_deficit_through_30=94, deficit_possible_cells=2
2020-11-30 delay=20 ALL first_budget=2, CONSISTENT first_budget=3
reserved_purchase_requirement_usd=UNKNOWN, spendable_account_funds_usd=UNKNOWN
actual_account_credit_usd=UNKNOWN

GIT_NO_LAZY_FETCH=1 python3 -B research/hq_reviews/r19/results/terra_b/test_cash.py
PASS: zero_unknown_and_first_budget, one_shift_per_event_and_empty_witness_tables
PASS: partial_maximum_preserves_known_lower, partial_earlier_budget_remains_unknown
PASS: shared_vector_distinct_minima_and_B_budget_zero
REJECTED_AS_EXPECTED: first_reference_difference_stops_dependent_grid
REJECTED_AS_EXPECTED: STOP_archives_prior_outputs_and_preserves_known_cash
```

[Команды создания чистой копии](README.md#повтор). Окончательный опубликованный SHA и проверка его чистой копии передаются в карточке сдачи
