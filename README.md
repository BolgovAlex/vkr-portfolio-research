# ВКР. Метод динамического управления портфелем акций по критерию Келли с применением машинного обучения и учетом риска исполнения заявок

## Исследование акций США

Сравниваем три способа ежемесячно выбирать портфель - Келли с историческим прогнозом (H), Келли с бустингом (B) и календарный Марковиц (M). Проверяем, сохраняется ли преимущество по чистому логарифмическому росту после издержек при сопоставимом риске и обороте

[Текущий цикл, результаты и ограничения](ROADMAP.md#ближайший-цикл)

[Задания и приемка по циклам](research/hq_reviews/README.md)

Результаты разработки зависят от того, как моделировать исполнение. Например, при обычном условном исполнении смесь прогнозов 50/50 дала наименьшее худшее отставание среди пяти стратегий - 9,22 б.п. При отказе всех продаж и двух способах оценки права Organon смесь не прошла исходный стресс-критерий. Итоговый кандидат пока не выбран

[Сравнение при обычном исполнении](research/mop_dynamic_policy/joint_policy_regret_ordinary/README.md)

[Стресс с отказами продаж](research/mop_dynamic_policy/organon_fraction_stress_2021/README.md)

## С чего начать

| Задача | Материалы |
| --- | --- |
| Прочитать ВКР | [Рукопись](research/submission/M09_MOP_MANUSCRIPT.md), [карта расчетов по главам](research/mop_dynamic_policy/ARTIFACT_MAP.md) |
| Проверить метод | [Исследовательские вопросы](research/algorithm_hypotheses/README.md), [главное сравнение S01](research/stage_close/s01/README.md), [план опытов](research/mop_dynamic_policy/EXPERIMENT_PLAN.md) |
| Повторить расчеты | [Настройка среды](SETUP.md), [порядок повтора](research/mop_dynamic_policy/REPRODUCE.md), [допуск данных](research/acceptance_criteria.md#research-data) |
| Подготовить показ | [Приложение М08](research/completion/m08/app/README.md), [комплекты для проверки](research/submission/README.md), [календарь выпуска](ROADMAP.md#календарь-выпуска) |

## Готовность работы

Сначала завершаем [исследование США](ROADMAP.md#критический-путь). План [Московской биржи](ROADMAP.md#moex) отложен до его приемки и отдельного решения о старте

<!-- roadmap-summary:start -->
| Компонент | Что проверено | Что осталось |
| --- | --- | --- |
| М01-М04. Данные и прогноз | [Панель на 264 датах](research/mop_dynamic_policy/panel_preflight/README.md), [сравнение ML на 47 датах](research/mop_dynamic_policy/quantile_ml/README.md), [три календаря разработки](research/mop_dynamic_policy/three_calendar_comparison/README.md), [контроль четырех месяцев](research/hq_reviews/r63/HORIZON.md), [год H, B и M с нулевым контролем](research/hq_reviews/r67/year3/ANNUAL_RESULT.md) | Перенести единую реализацию на соседние годы. [Три архивных старта](research/hq_reviews/r71/README.md) не подтверждают устойчивый выигрыш ML |
| М05. Годовой риск | [Сценарные границы риска](research/submission/M09_POST_R30.md), [три годовые шкалы М04](research/hq_reviews/r71/RISK_DATA.md), [неполные годовые исходы М04](research/hq_reviews/r77/m04/RESULT.md) | Для годового сравнения не хватает исходов после обязательных продаж. Для рыночного окна нужен отдельный допуск |
| М06-М07. Итоговое сравнение | [Строгий допуск резерва - 0 из 48](research/completion/s01_nasdaq_cross_volume/README.md) | Выбрать кандидата, зафиксировать его и контроль до просмотра исходов, проверить допуск S10 |
| М08. Приложение | [Удержание фиксированных позиций](research/completion/m08/app/holding_control/README.md) | Сверить показ с принятой политикой. Риск повторных решений рассчитывается отдельно |
| М09-М10. Рукопись и защита | [Рабочая редакция](research/submission/M09_MOP_MANUSCRIPT.md) и [архив выпуска R33](research/submission/r33/VERIFICATION.md) | [Проверить итоговый комплект](research/submission/ACCEPTANCE.md), PDF, аннотации и материалы защиты |
<!-- roadmap-summary:end -->
