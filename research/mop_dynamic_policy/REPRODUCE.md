# Повтор исследовательской редакции ВКР

[Рабочая рукопись](../submission/M09_MOP_MANUSCRIPT.md) собирает подтвержденные результаты. [Карта артефактов](ARTIFACT_MAP.md) связывает главы, входы, протоколы и проверки. Формальная приемка отражена в [карте статусов](../submission/ACCEPTANCE.md)

[Чистый повтор 10 декабря](reproduce_main_20261210/README.md) объединяет 21 проверку с точными внешними входами.

## Входы и модель

Точная среда записана в [отчете ML](quantile_ml/README.md#повтор-и-выгрузка), Python 3.12.16. Запуск из корня зафиксированного клона

```sh
python -B research/mop_dynamic_policy/panel_preflight/verify.py --check
python -B research/mop_dynamic_policy/forecast_benchmark/verify.py --check
python -B -m research.mop_dynamic_policy.quantile_ml.verify --check
python -B research/mop_dynamic_policy/holder_bridge/verify.py --check
python -B -m research.mop_dynamic_policy.joint_rank_pilot.verify --check
python -B -m research.mop_dynamic_policy.nominal_forecast_tape.verify --check
```

[Калибровка q05](quantile_calibration/README.md) использует опубликованные исторические прогнозы S05. Выгрузка воспроизводится без доступа к резерву

```sh
python -B -m research.mop_dynamic_policy.quantile_ml.verify --check --predictions forecasts_m.csv
python -B -m research.mop_dynamic_policy.quantile_calibration.verify --predictions forecasts_m.csv --check
```

[Ранги для счета 2020](monthly_rank_tape/README.md) и модели сохранены в Git. Чтобы пересобрать ранги из сырых цен, нужен исходный ZIP с указанными SHA-256. Воспроизведение запускается тем же Python с сохраненным ZIP

```sh
python -B -m research.mop_dynamic_policy.monthly_rank_tape.verify --snapshot "$S09_ARCHIVE" --check
```

[Покрытие данных 2021](transfer_inputs_2021/README.md) пересчитывается из выпуска в Git на Python 3.13.16. Проверка включает дни оценки, на которые может переноситься позиция, и контроль декабрьского счета с январскими выплатами

```sh
python -B -m research.mop_dynamic_policy.transfer_inputs_2021.run --check
```

[Совместные ранги 2021](transfer_ranks_2021/README.md) используют тот же архив. Одно августовское окно сохраняет флаг неполной ценовой поддержки из-за короткой истории OTIS

```sh
python -B -m research.mop_dynamic_policy.transfer_ranks_2021.run --snapshot "$S09_ARCHIVE" --check
```

## Деньги и риск

Среда [номинального счета](nominal_backtest/README.md#повтор), Python 3.13.16. Для годового повтора старый расчет М04 дополнительно сверяет 11 внешних файлов дивидендов. Способ восстановления из точного ZIP и список условий - в [годовом расчете](annual_replay/README.md)

```sh
python -B -m research.mop_dynamic_policy.order_policy.verify
python -B -m research.mop_dynamic_policy.order_policy.verify_objective_price
python -B -m research.mop_dynamic_policy.ledger_smoke.run --check
python -B -m research.mop_dynamic_policy.nominal_backtest.run --check
python -B -m research.mop_dynamic_policy.nominal_backtest.slippage_sensitivity.run --check
python -B -m research.mop_dynamic_policy.nominal_backtest.cost_sensitivity.run --check
python -B -m research.mop_dynamic_policy.annual_replay.run --check
python -B -m research.mop_dynamic_policy.annual_replay.execution_stress.run --check
python -B -m research.mop_dynamic_policy.annual_replay.mixture_sensitivity.verify --check
python -B -m research.mop_dynamic_policy.annual_replay.dependence_bounds.verify --check
python -B -m research.mop_dynamic_policy.annual_replay.dependence_bounds.verify_paired --check
```

Квитанции подтверждают датированные входы, результаты внутри модели и независимый пересчет счетов. Рыночные S01 и М05 сохраняют предметные требования к цене, объему, исполнению, расчетам и правам. Частоты трех условных годовых сценариев задаются моделью, поэтому рыночная частота из них не оценивается

Для диагностики пропускной способности на покрытых аукционах используется [точный ZIP Nasdaq CrossStats](nominal_backtest/cross_capacity/README.md). Эта проверка использует сохраненные заявки и не меняет состояния счетов

```sh
python -B -m research.mop_dynamic_policy.nominal_backtest.cross_capacity.run --snapshot "$NASDAQ_ARCHIVE" --check
```

[Сквозной расчет пропускной способности](nominal_backtest/partial_replay/README.md) пересчитывает позиции и следующие заявки после изменения исполненного объема. Независимый повтор проверяет кассу, цены и порядок нескольких заявок на один выпуск

```sh
python -B -m research.mop_dynamic_policy.nominal_backtest.cross_capacity.execution_inputs.run --snapshot "$NASDAQ_ARCHIVE" --check
python -B -m research.mop_dynamic_policy.nominal_backtest.partial_replay.run --check
```

[Первые два решения 2021](transfer_replay_2021/README.md) связывают прогноз и денежный учет. Для обучения используется Python 3.12.16, для счета Python 3.13.16

```sh
python -B -m research.mop_dynamic_policy.transfer_replay_2021.forecast --check
python -B -m research.mop_dynamic_policy.transfer_replay_2021.run --check
```

[Полная история для 31.08.2021](transfer_rank_eligibility_2021/README.md) проходит через `preflight` в среде счета и через `run` в ML-среде. Затем пересчитываются [годовые прогнозы и пять счетов 2021](transfer_annual_2021/README.md), включая парный контроль прежнего выпуска выплат

```sh
python -B -m research.mop_dynamic_policy.transfer_rank_eligibility_2021.preflight --check
python -B -m research.mop_dynamic_policy.transfer_rank_eligibility_2021.run --snapshot "$S09_ARCHIVE" --check
python -B -m research.mop_dynamic_policy.transfer_annual_2021.forecast --check
python -B -m research.mop_dynamic_policy.transfer_annual_2021.run --check
```

[Парная устойчивость 2020 и 2021](paired_calendar_robustness/README.md) повторяется на обеих сохраненных книгах в среде Python 3.13.16

```sh
python -B -m research.mop_dynamic_policy.paired_calendar_robustness.run --check
```

[Исторические ключи MDLZ](historical_identity_supplement_2021/README.md), [CTA для DTE и IP](transfer_event_market_2021/README.md) и [стресс исполнения 2021](transfer_execution_stress_2021/README.md) повторяются на Python 3.13.16

```sh
python -B -m research.mop_dynamic_policy.historical_identity_supplement_2021.run --check
python -B -m research.mop_dynamic_policy.transfer_event_market_2021.run --check
python -B -m research.mop_dynamic_policy.transfer_execution_stress_2021.run --check
```

[Приемка ценовой базы DTE/IP](transfer_event_order_basis_2021/README.md) использует архивы CTA на сигналах. [Сверка весов по точным ключам](identity_sensitivity_2021/README.md) использует сохраненные совместные ранги и прогнозы

```sh
python -B -m research.mop_dynamic_policy.transfer_event_order_basis_2021.run --check
python -B -m research.mop_dynamic_policy.identity_sensitivity_2021.run --check
```

[Таблица объемов Nasdaq 2021](transfer_auction_inputs_2021/README.md) использует тот же точный архив CrossStats, [денежный повтор](transfer_partial_2021/README.md) проверяет состояние и causal-префикс на Python 3.13.16. [Смесь прогнозов S04](holder_mixing_2021/README.md) использует Python 3.12.16

```sh
python -B -m research.mop_dynamic_policy.transfer_auction_inputs_2021.run --snapshot "$NASDAQ_ARCHIVE" --check
python -B -m research.mop_dynamic_policy.transfer_partial_2021.run --check
python -B -m research.mop_dynamic_policy.holder_mixing_2021.run --check
```

[Локальные замены пакета](order_path_ablation/README.md) и [проверка входов 2019](transfer_inputs_2019/README.md) повторяются на Python 3.13.16. Для [рангов 2019](transfer_ranks_2019/README.md) нужен тот же архив и Python 3.12.16

```sh
python -B -m research.mop_dynamic_policy.order_path_ablation.run --check
python -B -m research.mop_dynamic_policy.transfer_inputs_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_ranks_2019.run --snapshot "$S09_ARCHIVE" --check
```

[Исторические переходы 2019](transfer_identity_events_2019/README.md) и [годовые прогнозы](transfer_annual_2019/README.md) проверяются на Python 3.12.16. [Годовой счет](transfer_annual_2019/README.md), [36 месяцев](three_calendar_comparison/README.md), [новая сетка](refined_order_grid/README.md) и [риск новой сетки](refined_order_annual_risk/README.md) используют Python 3.13.16

```sh
python -B -m research.mop_dynamic_policy.transfer_identity_events_2019.run --snapshot "$S09_ARCHIVE" --check
python -B -m research.mop_dynamic_policy.transfer_annual_2019.forecast --check
python -B -m research.mop_dynamic_policy.transfer_annual_2019.run --check
python -B -m research.mop_dynamic_policy.three_calendar_comparison.run --check
python -B -m research.mop_dynamic_policy.refined_order_grid.run --check
python -B -m research.mop_dynamic_policy.refined_order_annual_risk.run --check
```

[Короткие ленты 2019-2021](causal_prefix_suite/README.md), [условная граница](conditional_moment_risk/README.md) и [влияние информации](moment_execution_information/README.md) используют Python 3.13.16. Для [проверки стратегии с ограничением момента](moment_guard_replay/README.md) нужны те же 11 внешних файлов дивидендов, что для предыдущего повтора М04

```sh
python -B -m research.mop_dynamic_policy.causal_prefix_suite.run --check
python -B -m research.mop_dynamic_policy.conditional_moment_risk.run --check
python -B -m research.mop_dynamic_policy.moment_execution_information.run --check
python -B -m research.mop_dynamic_policy.moment_guard_replay.run --check
python -B -m research.mop_dynamic_policy.zero_fill_obstruction.run --check
python -B -m research.mop_dynamic_policy.reachable_guard_replay.run --check
python -B -m research.mop_dynamic_policy.reachable_guard_forecast_pair.run --check
python -B -m research.mop_dynamic_policy.reachable_guard_forecast_blend.run --check
python -B -m research.mop_dynamic_policy.reachable_guard_forecast_2019.run --check
python -B -m research.mop_dynamic_policy.reachable_guard_blend_equal_control_2019.run --check
python -B -m research.mop_dynamic_policy.reachable_guard_blend_equal_control_2019.run --check-stops
python -B -m research.mop_dynamic_policy.reachable_guard_forecast_weight_interaction.run --check
python -B -m research.mop_dynamic_policy.reachable_guard_forecast_weight_interaction.run --check-stops
python -B -m research.mop_dynamic_policy.reachable_guard_forecast_weight_interaction_2019.run --check
python -B -m research.mop_dynamic_policy.reachable_guard_forecast_weight_interaction_2019.run --check-stop
python -B -m research.mop_dynamic_policy.forecast_weight_month_sensitivity.run --check
python -B -m research.mop_dynamic_policy.joint_policy_regret_ordinary.run --check
python -B -m research.mop_dynamic_policy.reachable_guard_blend_sell_failure.run --check
python -B -m research.mop_dynamic_policy.market_weight_sensitivity.run --check
python -B -m research.mop_dynamic_policy.organon_fraction_stress_2021.run --check
python -B -m research.mop_dynamic_policy.reachable_guard_allocation_control.run --check
python -B -m research.mop_dynamic_policy.reachable_guard_sell_failure.run --check
```

[Отдельный слой оценок и дивидендов 2019](transfer_data_repairs_2019/README.md), [остаток после выделений](transfer_residual_2019/README.md) и [преемники AVGO и TPR](transfer_successor_2019/README.md) используют среду Python 3.13.16 и зафиксированные выпуски S04

```sh
python -B -m research.mop_dynamic_policy.transfer_data_repairs_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_residual_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_successor_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_wide_admission_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_successor_cash_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_successor_exact_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_sep27_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_child_marks_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_event_book_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_exit_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_exit_evidence_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_exit_quote_sensitivity_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_locked_child_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_locked_child_2019.cash_completeness --check
python -B -m research.mop_dynamic_policy.transfer_feature_identity_2019.run --check
python -B -m research.mop_dynamic_policy.transfer_joint_inputs_2019.run --check
```

## График результатов

График собирается с Matplotlib 3.10.7 из трех сохраненных квитанций. Скрипт читает только принятые ряды и переводит капитал в проценты от 100 000 USD

```sh
python -B research/mop_dynamic_policy/annual_replay/plot.py
```

[Лимит по предсигнальному Closing Cross](auction_lag_capacity_2021/README.md) повторяется по ZIP с 52 принятыми отчетами Nasdaq и сохраненному пакету 12 предсигнальных отчетов

```sh
python -B -m research.mop_dynamic_policy.auction_lag_capacity_2021.run --snapshot "$CROSSSTATS_SNAPSHOT" --check
python -B -m research.mop_dynamic_policy.auction_lag_policy_2021.run --check
python -B -m research.mop_dynamic_policy.auction_cap_order_2021.run --check
python -B -m research.mop_dynamic_policy.auction_capacity_scale_2021.run --check
python -B -m research.mop_dynamic_policy.close_fill_price_sensitivity_2021.run --check
python -B -m research.mop_dynamic_policy.annual_fill_cost_projection_2021.run --check
```
