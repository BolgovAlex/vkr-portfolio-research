# R19 / Astra. Повтор из GitHub

На новой копии [690700a](https://github.com/BolgovAlex/vkr-portfolio-research/commit/690700a957cda8ac6099acf35d2fd2f041d637a8) получено дерево 6d287828f8fbba2a4c00fbdb70048128d5e75229. Копия загружена из GitHub по SHA без локальных ссылок на объекты и без переноса рабочих файлов. Проверка 20.12.2026 с 15:15:39 по 15:15:58 UTC, Git 2.48.1.windows.1. В этой ревизии 24 файла Astra до добавления отчетов и данной квитанции. Рабочее дерево до и после повтора чистое.

| Контроль | CPython 3.10.11 | CPython 3.13.16 |
| --- | ---: | ---: |
| Пять входов по описи | PASS | PASS |
| 9 ячеек закона, 20 сравнений контролей, 36 сигналов, 2277 датированных ключей | PASS | PASS |
| Независимые пробы риска и допуска | 14 + 15 | 14 + 15 |
| Изменение кода, исходных или расчетных файлов после проверки | 0 | 0 |

Обе версии создали в памяти те же байты расчетов и квитанций. SHA-256 для [описи расчетов](outputs.json) равен aab57cad4eb3beaa9183750fe557e04042c863fdf3f1a9ac74657f77e29c9d9c. Для [описи кода и проверок](checksums.json) равен 04ac33c610fea8305a0e92ae9d7ec062413cca294fdfc327309066d63c451ead. Подтверждены STOP архивной identity M, UNKNOWN риска M и сравнений с M. Повтор R19 проверяет сводки и не воспроизводит сделки.

## Чистая копия для проверки

Достаточно Git и стандартной библиотеки Python. В пустом каталоге выполнить команды ниже. Для версии с итоговой документацией в строке git fetch можно указать SHA из карточки штабу. Нужна именно указанная ревизия, так как общие файлы входят в контроль версий. Выборочная выгрузка не требует чтения входов других исполнителей.

~~~sh
git init -q
git remote add origin https://github.com/BolgovAlex/vkr-portfolio-research.git
git config core.autocrlf false
git config core.longpaths true
git sparse-checkout init --no-cone
git sparse-checkout set --no-cone /AGENTS.md /ROADMAP.md /research/hq_reviews/r19/README.md /research/hq_reviews/r19/HQ_REVIEW_R19.md /research/hq_reviews/r19/sources.csv /research/mop_dynamic_policy/annual_replay/PROTOCOL.md /research/mop_dynamic_policy/annual_replay/result.json /S09_M2/inputs.json /S09_M2/result.json /S09_M2/PROTOCOL.md /research/hq_reviews/r19/results/astra/
git fetch --depth=1 --no-tags --filter=blob:none origin 690700a957cda8ac6099acf35d2fd2f041d637a8
git checkout --detach FETCH_HEAD
git rev-parse HEAD
git status --porcelain
python -I -S -B research/hq_reviews/r19/results/astra/check.py
git status --porcelain
~~~

[Родитель R19](https://github.com/BolgovAlex/vkr-portfolio-research/commit/3a10cbb6ce77641b5bd4973550cb4a222263ed6e) · [Протокол и опись до расчета](https://github.com/BolgovAlex/vkr-portfolio-research/commit/15ad73f81f3e173634786d8291b61e218002a113) · [Код и результаты](https://github.com/BolgovAlex/vkr-portfolio-research/commit/ece32608a49fe2a4b9dfaeb36a9f20e25e6d2522) · [Ревью](https://github.com/BolgovAlex/vkr-portfolio-research/commit/690700a957cda8ac6099acf35d2fd2f041d637a8)
