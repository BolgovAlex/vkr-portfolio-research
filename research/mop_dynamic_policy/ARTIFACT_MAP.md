# Карта артефактов ВКР

[Текущая рукопись](../submission/M09_MOP_MANUSCRIPT.md) использует артефакты по тому, какой вопрос они проверяют. Снимок обзора - `4210c531bbc3e59aa4ee898397bb083f8879a8aa`, 9 декабря 2026 года. Для переноса числа в рукопись проверяем версию входов, горизонт, знаменатель и условия эксперимента. Метрики с разными комиссиями, датами, законами исполнения и метками сохраняются вместе со своими условиями

| Глава и компонент | Готовое подтверждение | Применение в новой работе |
| --- | --- | --- |
| 3. Состав и признаки | [Контракты S02-S04](../data_foundation/README.md), [выпуск S03](../s03_feature_release/README.md), [сверка панели](panel_preflight/README.md) | 64 386 ключей, 264 даты, 835 выпусков, статусы меток и общая поддержка. Основа паспорта данных и сравнения вклада источников |
| 3. Метка и касса | [Месячный прокси S02](../data_foundation/s02/README.md), [номинальный счет S04](../data_foundation/s04/README.md) | Горизонты и покрытие проверены для переноса [Метки держателя](holder_bridge/README.md). Права, цены и отсечки сохраняет денежный слой |
| 3. Прогноз распределения | [Протокол базовых прогнозов](forecast_benchmark/PROTOCOL.md), [результаты и повтор](forecast_benchmark/README.md) | Контроли на 47 датах, 16 330 метках. Точка отсчета для ML, первичная метрика - ошибка квантиля 5%. [Новый опыт ML и вклад CFO/Assets](quantile_ml/README.md), [проверка калибровки нижнего квантиля](quantile_calibration/README.md) |
| 3. Прежние ML-пробы | [Точечный прогноз](../s05_final/README.md), [ранжирование и прогноз падения](../s05_expanded/README.md) | Обоснование сильных простых контролей. Точечные, ранговые и вероятностные результаты относятся к разным целям и сохраняют собственные критерии передачи |
| 2-3. Совместное движение акций | [Блоки S06](../s06_scenarios/README.md), [покрытие и интервалы](../s06_scenarios/score_coverage.md) | Равновероятные блоки на 21 сессию как контроль зависимости. Воспроизведены [один сигнал на общих метках](joint_rank_pilot/README.md) и [12 сигналов на ценовом прокси](monthly_rank_tape/README.md). Совместное движение оценивается по общей матрице рангов |
| 2 и 5. Веса и исходный денежный счет | [Контроль S07](../s07/README.md), [денежный счет М03](../completion/m03_long_common/README.md), [редакция S01 с проверкой продаж ISRG](https://github.com/BolgovAlex/vkr-portfolio-research/blob/0c7c2c52aa9abc3d62fdd56d566e9d5654e2126d/research/completion/m03_s01_isrg_sale/README.md) | Тест ограничений, целых акций и переносимого счета. М03 и S01 имеют свои комиссии, исполнение и контроли. Годовой эффект S01 использовать вместе с парным интервалом |
| 5. Вклад прежнего прогноза | [Ridge против истории](https://github.com/BolgovAlex/vkr-portfolio-research/blob/0c7c2c52aa9abc3d62fdd56d566e9d5654e2126d/research/completion/m04_s01_ridge/README.md), [замена смеси на ML в 2020](../completion/m04_kelly_pair/README.md), [неопределенность денег](../completion/m04_kelly_pair/net_growth_uncertainty.md) | Один и тот же управляющий алгоритм с двумя прогнозами. Направление денежного эффекта зависит от постановки. В 2020 положительная точечная оценка совместима с нулем при блоке три месяца, а при блоке шесть интервал положителен. Это шаблон сравнения нового прогноза |
| 4. Теорема одного пакета | [Доказательство и 16 масок](../algorithm_growth/conditional_execution/METHOD.md), [частичное исполнение одной заявки](../algorithm_growth/conditional_execution/fractional_cell/README.md) | Математическая глава и тесты 0,9%/1,2% по классам информации и 0,6%/1,2% по допустимым количествам. Каждый тест имеет свой закон цен и ограничение класса исполнений |
| 4 и 5. Выбор целых заявок | [Два горизонта подбора](../algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/exact_replay/README.md), [перенос](../algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/exact_transfer/README.md), [P34](../algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/limit_conditioned_execution/README.md), [P36](../algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/short_horizon_replay/README.md), [P37](../algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/realized_purchase_attribution/README.md) | Стартовый пример для пары сигналов. Замены прогноза и правила пакета отдельно повторены в [денежном счете 2020](nominal_backtest/README.md), [ценовая чувствительность](nominal_backtest/slippage_sensitivity/README.md), [издержки](nominal_backtest/cost_sensitivity/README.md) и [ограничение объема Nasdaq](nominal_backtest/cross_capacity/README.md). Ценовое условие проверяет совместимость с лимитом. P37 раскладывает результат уже исполненных в модели корзин |
| 4. Многошаговый риск | [Прямой и двойственный расчет](../algorithm_growth/dynamic_execution_risk/README.md), [условный контроль S08](../s08/README.md), [перенос на трех годах](../algorithm_growth/annual_joint_caps/transfer/README.md), [информация и серии М05](../algorithm_growth/annual_joint_caps/information_series/RESULTS.md) | Контроли для годового кода, терминальная потеря и проверка чувствительности к доступной информации. [Новый годовой расчет](annual_replay/README.md) пересчитывает собственные сделки и остатки 12 книг на трех общих путях при фиксированной ленте прогнозов. [Стресс масок](annual_replay/execution_stress/README.md) и [границы связи](annual_replay/dependence_bounds/README.md) проверяют отдельные допущения годового риска |
| 5-6. Денежная чувствительность и допуск | [Условный счет S09](../s09_conditional_path_2020/README.md), [S01 и 48 месяцев](../completion/m06_reserved_release_review/README.md), [рыночный протокол М05](../algorithm_growth/auction_execution_holdout/README.md) | S09 показывает перенос счета и зависимость результатов от условных законов. Резерв S01 и рыночное окно М05 сохраняют собственные критерии. Подтверждение сохраняется за исходом и допущениями конкретного опыта |
| Приложения и защита | [Демо М08](../completion/m08/app/README.md), [история комплектов](../submission/README.md), [квитанция R33](../submission/r33/VERIFICATION.md) | Приложение демонстрирует риск удержания после одного сигнала. Нужен отдельный прогон для показа риска новой годовой политики. R33, его PDF, проверки и файлы защиты хранятся как выпуск прежней темы |

[Проверка полноты данных 2021](transfer_inputs_2021/README.md) связывает датированные цены, признаки и права для 12 сигналов. Восстановленные цены предназначены для оценки портфеля. Сквозная проверка отдельной декабрьской книги подтверждает учет январских требований

[Матрицы 2021](transfer_ranks_2021/README.md) фиксируют границу доступной истории. [Короткий парный перенос](transfer_replay_2021/README.md) показывает другой знак денежного эффекта ML и сверяет повторную заявку на собственном состоянии счета каждой политики

[Фильтр полноты истории](transfer_rank_eligibility_2021/README.md) восстанавливает 60 общих месячных рангов августа без короткой истории OTIS. [Годовой счет 2021](transfer_annual_2021/README.md) измеряет отдельные замены прогноза и заявок и проверяет вклад восстановления декабрьских выплат по сравнению с прежней лентой

[Устойчивость на двух календарях](paired_calendar_robustness/README.md) повторяет парные разницы по 24 месяцам и сравнивает долю вклада отдельных месяцев

[Сверка MDLZ](historical_identity_supplement_2021/README.md) добавляет точные идентификаторы по отчетам SEC. [Закрытия DTE и IP](transfer_event_market_2021/README.md) фиксируют подтвержденную оценку и дневные объемы на двух сессиях выделения. [Отказы на календаре 2021](transfer_execution_stress_2021/README.md) измеряют вклад времени исполнения на неизменных ценах

[База заявок на отделениях DTE и IP](transfer_event_order_basis_2021/README.md) разделяет цены с правом и без права, исходы лимита, целые лоты и дробную компенсацию. [Чувствительность к точным идентификаторам](identity_sensitivity_2021/README.md) оценивает эффект сокращения исторических рангов и отдельно сравнивает окна той же длины

[Объемы закрытия Nasdaq 2021](transfer_auction_inputs_2021/README.md) и [девять книг частичного исполнения](transfer_partial_2021/README.md) проверяют вклад подтвержденного объема и обновления позиции после усечения. [Модельная смесь на метках S04](holder_mixing_2021/README.md) сравнивает историю, бустинг и веса прогноза, выбранные до текущего исхода

[Локальные замены пакета](order_path_ablation/README.md) отделяют вклад одного решения от будущей смены позиции. [Входы 2019](transfer_inputs_2019/README.md) и [месячная история](transfer_ranks_2019/README.md) расширяют проверенную основу на третий календарь разработки

[Переходы CUSIP](transfer_identity_events_2019/README.md) объясняют различия WEC, MDT и ICE. [Годовая книга 2019](transfer_annual_2019/README.md) и [36 парных месяцев](three_calendar_comparison/README.md) дают третью условную проверку. [Покупки с шагом 1/8](refined_order_grid/README.md) улучшают два номинальных счета, а [годовой сценарный повтор](refined_order_annual_risk/README.md) фиксирует рост потерь и просадки на тех же ценовых путях при этой замене

## Что требуется для новой редакции

- Выпуск с отчетом о влиянии данных на прогноз и отдельным расчетом покрытия. Допустимые цены и прокси фиксируются до прогона. Повторяем сверку источника, если ее итог может изменить вывод или приемку
- Парное сравнение ML и простых прогнозов на одном горизонте. Фиксируем метки, признаки, веса дат и настройки до расчета. Кандидат для портфельного опыта выбран до проверки его денежного результата
- Сквозной расчет по состояниям счета: сначала 1 сигнал для весов, затем 2 для передачи позиций и денег, затем общий многомесячный и годовой прогон. Квитанция должна показывать, изменение какого компонента приводит к различиям
- Отдельная приемка рыночного периода, если входы допущены. При блокировке указываем конкретную недостающую запись и сохраняем доказательность сценарной и разработочной частей

## Быстрый повтор

Из корня клона в среде Python 3.12 с версиями библиотек из [SETUP](../../SETUP.md)

```sh
python -B research/mop_dynamic_policy/panel_preflight/verify.py --check
python -B research/mop_dynamic_policy/forecast_benchmark/verify.py --check
python tools/sync_readme_roadmap.py --check
python -B -m unittest discover -s research/algorithm_growth/conditional_execution -p test_information.py
python -B research/algorithm_growth/conditional_execution/fractional_cell/run.py --check
python -B research/algorithm_growth/annual_joint_caps/information_series/study.py --check
python -B research/algorithm_growth/annual_joint_caps/information_series/verify_independent.py --check
```

Старые пакеты повторяются по манифестам своих редакций. В частности, команда сборки R33 указана в [квитанции R33](../submission/r33/VERIFICATION.md) и запускается из его распаковки. Для нового PDF потребуется отдельная сборка с названием из актуальной рукописи. Старый шаблон R25 печатает прежнее название из собственного кода
