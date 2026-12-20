# R20 Astra. Что воспроизведено и как проверить интерфейс

**Выполнено.** В новой выборке из GitHub по [25233e2](https://github.com/BolgovAlex/vkr-portfolio-research/commit/25233e2b64933c96a31a63cb5227c446542b3308) независимо от локальной рабочей папки заново загружены файлы модуля и разрешенные входы. Изоляция выполнена по перечню файлов. Проверены Git blob и SHA-256 входов и контрольного CSV. Вычислительные функции JavaScript выполнены в V8 с передачей этих файлов в памяти, без запуска оболочки Node. Получены 106/106 и совпадение байтов трех квитанций независимого ревью. [Результат](replay.json) · [Журнал ошибок и исправлений](journal.jsonl).

**Осталось проверить.** Во время начальной сверки рабочая среда Windows отключилась. После этого исполнитель команд возвращал `No execution environment is selected for this turn`. Нет подтверждения запуска CPython в чистой рабочей копии. Внешняя арифметическая сверка не подтверждает работу argparse, импорта модулей, ввода и вывода Python. Это блокирует приемку интерфейса до исполнения следующих команд. Артефакты GitHub не зависят от локальных путей.

## Команда приемки

Нужны Git, Python 3.10+ и стандартная библиотека. В пустом каталоге доступна выборочная копия. Для проверки итогового выпуска можно подставить итоговый SHA из карточки вместо имени ветки в git fetch.

~~~sh
git init -q
git remote add origin https://github.com/BolgovAlex/vkr-portfolio-research.git
git config core.autocrlf false
git config core.longpaths true
git sparse-checkout init --no-cone
git sparse-checkout set --no-cone /AGENTS.md /ROADMAP.md /research/hq_reviews/r19/results/sol_1/PROTOCOL.md /research/hq_reviews/r20/HQ_REVIEW_R20.md /research/hq_reviews/r20/PREFIX.md /research/hq_reviews/r20/prefix_files.csv /research/hq_reviews/r20/prefix_inputs.json /research/hq_reviews/r20/role.py /research/hq_reviews/r20/prefix/instruments.csv /research/hq_reviews/r20/prefix/balances.csv /research/hq_reviews/r20/prefix/kelly_evidence.csv /research/hq_reviews/r20/prefix/markowitz_evidence.csv /research/hq_reviews/r20/prefix/m_certificates.json /research/hq_reviews/r20/prefix/expected_targets.csv /S09_M4/certificates/B_2019-12-31.json /S09_M4/certificates/B_2020-01-31.json /S09_M4/certificates/H_2019-12-31.json /S09_M4/certificates/H_2020-01-31.json /research/hq_reviews/r20/results/astra/
git fetch --depth=1 --no-tags --filter=blob:none origin refs/heads/research/r20-astra-us-certified-targets
git checkout --detach FETCH_HEAD
git rev-parse HEAD
git status --porcelain
python3 -I -S -B research/hq_reviews/r20/results/astra/check.py
git status --porcelain
~~~

[check.py](check.py) отдельно проверяет опись и вызывает все три команды штаба во временной папке. Сравнение с эталоном идет по ключу, затем дополнительно проверяется совпадение байтов с независимым CSV Astra в хронологическом порядке. В тесте предусмотрены синтетические границы, искажения копий девяти входов и защита существующего выхода. Критерий снятия STOP - нулевой код при полном совпадении и все ожидаемые отказы на подменах, затем публикация журнала этого запуска.

## Контракт для сборки

Из корня той же копии в POSIX-оболочке

~~~sh
Z=research/hq_reviews/r20
WORK=$(mktemp -d)
python3 -I -S -B "$Z/role.py" prepare astra "$WORK/input"
python3 -I -B "$Z/results/astra/run.py" "$WORK/input" "$WORK/out"
python3 -I -S -B "$Z/role.py" check astra "$WORK/out"
~~~

В каталоге выхода требуется expected_targets.csv. Вход Sol 1 принимает эту таблицу под тем же именем. Для дополнительного повтора проверок с установленным Node.js 18+ используются команды

~~~sh
node "$Z/results/astra/reconcile.mjs"
node "$Z/results/astra/review_kelly.mjs" "$WORK/out/expected_targets.csv"
node "$Z/results/astra/review_kkt.mjs"
node "$Z/results/astra/review_m.cjs" "$WORK/input" "$WORK/out"
~~~
