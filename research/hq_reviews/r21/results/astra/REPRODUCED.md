# R21 / Astra. Повтор из GitHub

Проверен [коммит с кодом, результатами и обоими ревью](https://github.com/BolgovAlex/vkr-portfolio-research/commit/f11949d1f136bd5f58d0f6f7d373657a1603ade1), ветка research/r21-astra-us-kelly-state. Квитанция относится к версии перед добавлением описания, журнала и самой квитанции. Исходная ревизия штаба a4bf36e469be70b011ec177a6ce06bb5e0c2e7b1, [данные](https://github.com/BolgovAlex/vkr-portfolio-research/tree/85e8456fc84db118d913e2a033a4f4fecaab8162/research/hq_reviews/r21) 85e8456fc84db118d913e2a033a4f4fecaab8162.

20.12.2026 UTC, Windows x64, Git 2.48.1.windows.1. В 16:55:43 создан пустой репозиторий. Прямой fetch с GitHub по SHA, без локальных ссылок на объекты, завершен к 16:56:04. Получено дерево 7bb236216131649e733994c1bde5ce648faa9274, 35 файлов в каталоге Astra. До и после двух запусков git status --porcelain пуст. В 16:56:13 завершен повтор на CPython 3.10.11, в 16:56:23 на CPython 3.13.16. Код возврата 0. Импорты из стандартной библиотеки и локального кода. Зерно не применяется.

~~~text
PASS proof 5 mutations
PASS gate 31 mutations
PASS 3.10.11 4 snapshots, 8 matrices, 16 proofs, 70/70, 4 HOLD, 66 CELL
Files 21 outputs.json bf8ec57f2c3f94edd944d4fc255879f7c33114fd1cbb8bdddf9d474551387e79
PASS proof 5 mutations
PASS gate 31 mutations
PASS 3.13.16 4 snapshots, 8 matrices, 16 proofs, 70/70, 4 HOLD, 66 CELL
Files 21 outputs.json bf8ec57f2c3f94edd944d4fc255879f7c33114fd1cbb8bdddf9d474551387e79
~~~

[check.py](check.py) формирует заново и сравнивает с публикацией 20 файлов и саму [опись](outputs.json). Среди них [хеши 20 подготовленных файлов](prepared_sha256.json), четыре тройки выходов, три сводные таблицы, пакетная квитанция, граничные примеры и два независимых отчета. В [исходной описи](inputs.json) закреплен 21 файл, включая эталон, используемый только при сравнении. SHA-256 исходной описи равен 22922e5b2d5938b71899c0d3e9aee6e3dd5b40f84b58e1d9e67ae571b802a62f.

## Команда для отдельного пустого каталога

В PowerShell подставить нужный интерпретатор вместо python. Чтобы проверить более позднюю публикацию с документацией, достаточно использовать SHA из карточки сдачи. Исходные переводы строк LF существенны. Разреженное извлечение включает только разрешенные источники и эту поставку.

~~~powershell
$ErrorActionPreference = 'Stop'
$revision = 'f11949d1f136bd5f58d0f6f7d373657a1603ade1'
git init -q
git remote add origin https://github.com/BolgovAlex/vkr-portfolio-research.git
git config core.autocrlf false
git config core.longpaths true
git sparse-checkout init --no-cone
git sparse-checkout set --no-cone /AGENTS.md /ROADMAP.md /S09_M4/METHOD.md /research/hq_reviews/r21/HQ_REVIEW_R21.md /research/hq_reviews/r21/PLAN.md /research/hq_reviews/r21/market/manifest.csv /research/hq_reviews/r20/prefix_files.csv /research/hq_reviews/r20/prefix_inputs.json /research/hq_reviews/r20/prefix/balances.csv /research/hq_reviews/r20/prefix/instruments.csv /research/hq_reviews/r20/prefix/expected_daily.csv /research/hq_reviews/r20/prefix/calendar.csv /research/hq_reviews/r20/prefix/expected_targets.csv /S09_M4/certificates/B_2019-12-31.json /S09_M4/certificates/B_2020-01-31.json /S09_M4/certificates/H_2019-12-31.json /S09_M4/certificates/H_2020-01-31.json /research/hq_reviews/r21/market/2019-12-31/forecast.json /research/hq_reviews/r21/market/2019-12-31/marks.csv /research/hq_reviews/r21/market/2020-01-31/forecast.json /research/hq_reviews/r21/market/2020-01-31/marks.csv /research/hq_reviews/r21/results/astra/
git fetch --depth=1 --no-tags --filter=blob:none origin $revision
if ($LASTEXITCODE -or (git rev-parse FETCH_HEAD) -ne $revision) { throw 'fetch' }
git checkout --detach -q FETCH_HEAD
if ($LASTEXITCODE -or (git rev-parse HEAD) -ne $revision) { throw 'checkout' }
git rev-parse 'HEAD^{tree}'
if (git status --porcelain) { throw 'dirty before' }
python -I -S -B research/hq_reviews/r21/results/astra/check.py
if ($LASTEXITCODE) { throw 'check' }
if (git status --porcelain) { throw 'dirty after' }
git status -sb
~~~

Команды отдельной подготовки и контроля приведены в [описании интерфейса](README.md#воспроизведение). Флаг --write предназначен только для выпуска расчетных файлов, в чистом повторе он отсутствует.
