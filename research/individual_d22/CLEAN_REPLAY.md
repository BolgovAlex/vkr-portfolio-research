# Повтор кандидата из GitHub

Кандидат `6472c133317d818cfadcba71ed838d45f5ac77db` получен новым `git clone` из `https://github.com/BolgovAlex/vkr-portfolio-research.git`, ветка `research/terra-b-d22-r17`. Материализованы только текст R17, три CSV R17 и папка `research/individual_d22`. Личные файлы и другие выборки не использовались

В чистой копии `git rev-parse HEAD` вернул указанный SHA, `git status --short` - пустой вывод

```text
GIT_NO_LAZY_FETCH=1 python3 -B research/individual_d22/run_d22.py --check
PASS: events=30, windows=120, scenarios=840, pairs=6, pair_witnesses=180
standard_ex_matches=30, simple_ex_matches=28, other_venue_known=26, other_venue_matches=26
zero_units_scenarios=283, unknown_scenarios=0, one_day_changed_windows=8
constant_all_seven_windows=79, on_or_before_events=3
issuer_reported_paid_dates=4, account_credit_known=0

GIT_NO_LAZY_FETCH=1 python3 -B research/individual_d22/test_d22.py
PASS: strict_ex_and_both_shift_directions, zero_unknown_and_p3_boundary
PASS: zero_vs_unknown_window, calendar_gap_and_history_boundaries
PASS: sunday_deadline_and_cash_unknown, coverage_and_direct_comparison
REJECTED_AS_EXPECTED: unconfirmed_cash_zero, unconfirmed_cash_planned_amount, unconfirmed_credit_planned_date
```

[Команды создания чистой копии и повтора](README.md#повтор). Окончательный опубликованный SHA и проверка его чистой копии передаются в карточке сдачи
