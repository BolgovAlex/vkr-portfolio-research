# Повтор S09-M5 из GitHub

20.12.2026, 14:11:14-14:12:16 UTC. Отдельная пустая папка, новый Git-репозиторий без локальных ссылок на объекты. Получена опубликованная [ревизия с расчетом и обоими ревью](https://github.com/BolgovAlex/vkr-portfolio-research/commit/48bd087ac4bfe6602578deb2ea1a916a493524ab), дерево cd795d71c4239abcc6ad9fa737dc33a5adc141a6. Из GitHub получена только нужная часть дерева, 69 файлов в S09_M5 до добавления этой квитанции, паспорта запуска и сводного описания. Данные и программы из рабочей копии не переносились. До и после команд git status --porcelain пуст.

| Показатель | CPython 3.10.11 | CPython 3.13.16 |
| --- | ---: | ---: |
| Входы SHA-256 | 43 | 43 |
| Контрольные строки FE и CHRW | 8 | 8 |
| Совпадения файлов расчета с описью | 55/55 | 55/55 |
| Ячейки, торговые стороны, удержания | 804, 1608, 176 | 804, 1608, 176 |
| Подмены, отклоненные независимыми проверками | 16 + 13 | 16 + 13 |
| Результат | PASS | PASS |

В обеих средах получены одинаковые значения SHA-256.

- [Контроль штаба](../../../research/hq_reviews/r18/kelly.csv) 3c5163eb0c438b70aaebd8b89dbc68a0769b67cdae67d4e71a4f32a9a05e4f1b
- [Опись результатов](outputs.json) fa83022fc110dd7c7e9e1f5317bc9f842a53ad4259f27fb8a63b2c6634f9e439
- [Сверка кода и проверок](checksums.json) b664b04df0d86cfceca2da5f8efc3031bb31e09ffa23c757c7f8063ed335c067

## Как повторить

Из корня чистого checkout нужного опубликованного SHA с core.autocrlf=false. Достаточно стандартной библиотеки. Команда не записывает новые результаты.

~~~sh
python -I -S -B S09_M5/check.py
~~~

Для отдельной копии достаточно следующих команд в новой папке с Git и Python. Список для разреженного checkout включает только правила, входы штабного контроля, M4 и M5. Для воспроизведения версии с описанием замените SHA в git fetch на SHA из карточки сдачи.

~~~sh
git init -q
git remote add origin https://github.com/BolgovAlex/vkr-portfolio-research.git
git config core.autocrlf false
git config core.longpaths true
git sparse-checkout init --no-cone
git sparse-checkout set --no-cone /AGENTS.md /ROADMAP.md /research/acceptance_criteria.md /research/experiment_template.json /research/hq_reviews/r18/HQ_REVIEW_R18.md /research/hq_reviews/r18/KELLY.md /research/hq_reviews/r18/kelly.csv /research/hq_reviews/r18/kelly.py /research/hq_reviews/r18/inputs.json /research/hq_reviews/r18/CHECKS.md /research/mop_dynamic_policy/lot_boundary_n2/package/decisions.csv /research/mop_dynamic_policy/lot_boundary_n2/package/intervals.csv /S09_M4/ /S09_M5/
git fetch --depth=1 --no-tags --filter=blob:none origin 48bd087ac4bfe6602578deb2ea1a916a493524ab
git checkout --detach FETCH_HEAD
git status --porcelain
python -I -S -B S09_M5/check.py
git status --porcelain
~~~

Первая проверка фактически получала ссылку ветки с явным сравнением SHA и тем же списком путей. Приведенный вариант с фиксированным SHA допускает последующие коммиты в ветке. Рабочий бюджет не расширен. Сверка пересоздает прежнюю очередь и отрицательные пробы без новых векторов.
