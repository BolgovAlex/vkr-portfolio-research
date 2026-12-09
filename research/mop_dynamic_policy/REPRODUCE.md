# Повтор исследовательской редакции ВКР

[Рабочая рукопись](../submission/M09_MOP_MANUSCRIPT.md) собирает подтвержденные результаты. [Карта артефактов](ARTIFACT_MAP.md) связывает главы, входы, протоколы и проверки. Формальная приемка отражена в [карте статусов](../submission/ACCEPTANCE.md)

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

## График результатов

График собирается с Matplotlib 3.10.7 из трех сохраненных квитанций. Скрипт читает только принятые ряды и переводит капитал в проценты от 100 000 USD

```sh
python -B research/mop_dynamic_policy/annual_replay/plot.py
```
