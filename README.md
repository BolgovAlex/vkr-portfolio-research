# ВКР. Метод динамического управления портфелем акций по критерию Келли с применением машинного обучения и учетом риска исполнения заявок

## Исследование акций США

Сравниваем три способа ежемесячно выбирать портфель - Келли с историческим прогнозом (H), Келли с бустингом (B) и календарный Марковиц (M). Проверяем, сохраняется ли преимущество по чистому логарифмическому росту после издержек при сопоставимом риске и обороте

[Текущий цикл, результаты и ограничения](ROADMAP.md#ближайший-цикл)

[Задания и приемка по циклам](research/hq_reviews/README.md)

В [сравнении за 2019-2021 годы](research/hq_reviews/r79/README.md) каждый год начинали с нового счета. При комиссии 3 б.п. за сторону B опередила M по годовому росту только в 2020 году. Это результат прежней программы на данных разработки. [Годовой риск и перенос на соседние годы](ROADMAP.md#критический-путь) проверяем отдельно для общей реализации

## С чего начать

| Задача | Материалы |
| --- | --- |
| Прочитать ВКР | [Рукопись](research/submission/M09_MOP_MANUSCRIPT.md), [карта расчетов по главам](research/mop_dynamic_policy/ARTIFACT_MAP.md) |
| Проверить метод | [Исследовательские вопросы](research/algorithm_hypotheses/README.md), [главное сравнение S01](research/stage_close/s01/README.md), [план опытов](research/mop_dynamic_policy/EXPERIMENT_PLAN.md) |
| Проверить расчет | [Выбор версии и настройка среды](SETUP.md), [допуск данных](research/acceptance_criteria.md#research-data), [повтор ранних опытов](research/mop_dynamic_policy/REPRODUCE.md) |
| Подготовить показ | [Приложение М08](research/completion/m08/app/README.md), [комплекты для проверки](research/submission/README.md), [календарь выпуска](ROADMAP.md#календарь-выпуска) |

## Готовность работы

[Исследование Московской биржи](ROADMAP.md#moex) на паузе до приемки США и отдельного решения о старте

<!-- roadmap-summary:start -->
| Компонент | Что проверено | Что осталось |
| --- | --- | --- |
| М01-М04. Данные и прогноз | [Панель на 264 датах](research/mop_dynamic_policy/panel_preflight/README.md), [сравнение ML на 47 датах](research/mop_dynamic_policy/quantile_ml/README.md), [три календаря разработки](research/mop_dynamic_policy/three_calendar_comparison/README.md), [контроль четырех месяцев](research/hq_reviews/r63/HORIZON.md), [год H, B и M с нулевым контролем](research/hq_reviews/r67/year3/ANNUAL_RESULT.md) | Перенести единую реализацию на соседние годы. [Три архивных старта](research/hq_reviews/r71/README.md) не подтверждают устойчивый выигрыш ML |
| М05. Годовой риск | [Сценарные границы риска](research/submission/M09_POST_R30.md), [три годовые шкалы М04](research/hq_reviews/r71/RISK_DATA.md), [неполные годовые исходы М04](research/hq_reviews/r77/m04/RESULT.md) | Для годового сравнения не хватает исходов после обязательных продаж. Для рыночного окна нужен отдельный допуск |
| М06-М07. Итоговое сравнение | [Строгий допуск резерва - 0 из 48](research/completion/s01_nasdaq_cross_volume/README.md) | Выбрать кандидата, зафиксировать его и контроль до просмотра исходов, проверить допуск S10 |
| М08. Приложение | [Удержание фиксированных позиций](research/completion/m08/app/holding_control/README.md) | Сверить показ с принятой политикой. Риск повторных решений рассчитывается отдельно |
| М09-М10. Рукопись и защита | [Рабочая редакция](research/submission/M09_MOP_MANUSCRIPT.md) и [архив выпуска R33](research/submission/r33/VERIFICATION.md) | [Проверить итоговый комплект](research/submission/ACCEPTANCE.md), PDF, аннотации и материалы защиты |
<!-- roadmap-summary:end -->
