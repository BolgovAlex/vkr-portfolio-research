# Проверка остановки S09-M2

[Результат](result.json) · [Нулевое сравнение](boundary.json) · [Общий протокол](PROTOCOL.md) · [Входы](inputs.json) · [Журнал 26 записей](steps.jsonl)

## Повтор без движка

Из корня Git на ревизии сдачи, с файлами BASE без преобразования переводов строк, требуется только стандартная библиотека Python. Проверено на 3.12.16 и 3.13.16.

```bash
python -I -S -B S09_M2/check.py
```

Команда сверяет закрепленные суммы протокола и исходников, сопоставляет квитанции контроля, дату отсечения, журнал и статус, пересчитывает метрики H и B из М04, проверяет опубликованные денежные разности. Ожидается `UNKNOWN 12 1` и `PASS public evidence`. Для независимого восстановления всех строк нужен прилагаемый локальный архив. В нем есть каталог `work` с семью подготовленными входами, журналом и одной фактической книгой. Сырые страницы дивидендов берутся отдельно из [raw v1](https://github.com/BolgovAlex/vkr-portfolio-research/releases/download/data-release-v1-2026-11-17/data_release_v1_raw_20261117.zip). Ветку можно также получить из приложенного инкрементального bundle при наличии BASE. Применять bundle к main не требуется.

Полная проверка в чистой копии сдачи с доступными объектами M1 и контроля. В примере `WORK` указывает на извлеченный каталог, `RAW` на оригинальный ZIP. Файлы временной папки создаются заново. Полный режим извлекает только 11 сверенных страниц в отдельную временную папку, не меняет дерево и журнал.

```bash
set -eu
tmp=$(mktemp -d)
git show bbe7019b8b85d0a5bf98dbbb35c58b1c4f1957de:research/hq_reviews/r15/results.json > "$tmp/control.json"
git show 2b21a4c1bc3914da30624a8113583ad9ae208a6f:S09_M1/witness.json > "$tmp/witness.json"
python -I -S -B S09_M2/check.py --work "$WORK" --raw "$RAW" \
  --hq "$tmp/control.json" --witness "$tmp/witness.json"
```

Если эти объекты отсутствуют в локальном Git, подходят файлы по ссылкам [контроль](https://github.com/BolgovAlex/vkr-portfolio-research/blob/bbe7019b8b85d0a5bf98dbbb35c58b1c4f1957de/research/hq_reviews/r15/results.json) и [M1](https://github.com/BolgovAlex/vkr-portfolio-research/blob/2b21a4c1bc3914da30624a8113583ad9ae208a6f/S09_M1/witness.json) без изменений байтов. В отдельной раскладке можно передать `--base /путь/к/BASE`. Полная проверка запускает авторские report.py check, diagnose.py check и три независимых скрипта. В конце ожидается `PASS saved rows`. Проверки не импортируют оптимизатор. Повтор торгового опыта запрещен.

## Хронология и версии

Получение копий в Linux 20.12.2026 UTC. Различаем момент публикации версии, момент получения конкретных байтов и календарь экономических событий 2019-2020. SHA-256 исходных таблиц, протоколов, всех загруженных модулей проекта и бинарных библиотек BLAS находятся в [описи](inputs.json). Для файлов BASE URL строится по указанной ревизии и ключу словаря base, для 11 внешних файлов по URL архива и пути внутри него.

| Версия или источник | Получение UTC | Назначение |
| --- | --- | --- |
| [BASE f434111fe22c259a61ba0f2f3e01042a452af96c](https://github.com/BolgovAlex/vkr-portfolio-research/tree/f434111fe22c259a61ba0f2f3e01042a452af96c) от 12.12.2026 | 10:12:52-10:17:41 | Срез номинальной книги, фактические входы, код, М04, правила S09.1-3 и S01 |
| [HQ 78e5de4f44c82cf5c8ff9593cb0a8e5240b2eaf0](https://github.com/BolgovAlex/vkr-portfolio-research/tree/78e5de4f44c82cf5c8ff9593cb0a8e5240b2eaf0/research/hq_reviews/r15) от 19.12 | 10:12:01 | Раздел Astra, условия сдачи, inputs.json, verify.py и CHECKS.md |
| [Восемь контрольных файлов bbe7019b8b85d0a5bf98dbbb35c58b1c4f1957de](https://github.com/BolgovAlex/vkr-portfolio-research/tree/bbe7019b8b85d0a5bf98dbbb35c58b1c4f1957de/research/hq_reviews/r15) от 19.12 | 10:12:01-10:13:36 | Воспроизведены [8/8](hq-check.txt), для A20 взята закрепленная таблица limits.csv |
| [M1 2b21a4c1bc3914da30624a8113583ad9ae208a6f](https://github.com/BolgovAlex/vkr-portfolio-research/tree/2b21a4c1bc3914da30624a8113583ad9ae208a6f/S09_M1) от 19.12 | 10:12:01 | Решение M1-M04-HM и truncated_hashes |
| [raw v1](https://github.com/BolgovAlex/vkr-portfolio-research/releases/tag/data-release-v1-2026-11-17), объект 759978307, загружен 17.11.2026 в 17:28 UTC | 10:11:31-10:11:42 | SHA-256 fc7f65a7011d5187785ac60affe60972edda00bceffa1cf3a20f3d6abf788b3d. Только исходные 11 HTML |
| [Код и условия dc136544d44b88897f11751bcc845ebc3eb58c0f](https://github.com/BolgovAlex/vkr-portfolio-research/tree/dc136544d44b88897f11751bcc845ebc3eb58c0f/S09_M2) | публикация 10:20:42 | [Предварительная сверка](pre.json), [7 входов](gate.json), [допуск](approval.json) до первой оптимизации |
| [Проверенная ревизия f111c49340feb493f1f982a705eec43cc03f096c](https://github.com/BolgovAlex/vkr-portfolio-research/tree/f111c49340feb493f1f982a705eec43cc03f096c/S09_M2) | публикация 10:23:11 | Единственная попытка с 10:21:29 до 10:21:39. Стоп по четырем контрольным полям после 12 решений за 9,476368 с |

**Основные SHA-256**

| Объект | SHA-256 |
| --- | --- |
| inputs.json | 60d1fee6e02a8c4cc2ae22fca0f41eaf40337d1b52271b4d456b25a6cecea99c |
| annual_replay/result.json | 43e129dd158b6434f1796f1a1a195393579c6545c92d8cd4245d86061782a948 |
| nominal_backtest/result.json | 99873c97ceb3b88ba49b83c26ba9443a7ad805855af1d8bc84bc813a41ec0e9d |
| work/run/identity.json | 42eb1333f51d65ecb0bdf0ba5901581399f313a5ba20f0ff1390c334d7b7e049 |
| result.json | a0acb7e2bdf710bf808b55d1281eb8b0cb6fa2490db2880d958ad0715969e551 |
| post.json | 53f652f7f90ac857d9ae4b98d600829eebb16e0781889d4e1cdd563333a357fa |

## Фактически выполненные команды

Запись единственного опыта для аудита. Повтор разрешен только для чтения сохраненных записей. В исходной рабочей папке base содержит файлы BASE и 11 HTML по путям М04, hq содержит инструкцию, проверяющий код и восемь файлов контроля, ctrl и m1 содержат соответствующие опубликованные результаты. Код черновика лежит в src/S09_M2. Запускать run.py --execute снова нельзя.

```bash
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 BLIS_NUM_THREADS=1
export OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 PYTHONHASHSEED=41 PYTHONPATH='' PYTHONUTF8=1
export M2_BASE="$PWD/base" M2_WORK="$PWD/work"
.venv/bin/python -I -B hq/research/hq_reviews/r15/verify.py base --raw RAW.zip
taskset -c 0 .venv/bin/python -B -s -P src/S09_M2/prepare.py --raw RAW.zip --refs . --lock
taskset -c 0 .venv/bin/python -B -s -P src/S09_M2/run.py --preflight
# Затем публикация, отдельное ревью кода и описи, получение work/approval.json.
# Единственный состоявшийся вызов ниже завершился кодом 2 по протоколу.
# taskset -c 0 .venv/bin/python -B -s -P src/S09_M2/run.py --execute --approved-sha dc136544d44b88897f11751bcc845ebc3eb58c0f
taskset -c 0 .venv/bin/python -B -s -P src/S09_M2/report.py save
taskset -c 0 .venv/bin/python -B -s -P src/S09_M2/diagnose.py save
```

После подробной подготовки на Windows рабочая машина сменилась до старта опыта. Все входы и условия допуска заново проверены в Linux. Предупреждение SciPy при вызовах linprog о прямой передаче параметра threads в HiGHS сохранено в identity.stderr. Закреплены один CPU, лимит threads=1 и BLAS 1. В журнале 12 успешных возвратов, наибольшая зарегистрированная невязка оптимальности 5,65888770343 × 10⁻⁸. Это отдельная проверка от точной денежной сверки. Ошибка тождества установлена после построения книги.

## Независимое ревью

Ревьюер получил вопрос и условия R15, входы, сначала опубликованный код с протоколом, затем опубликованный результат. Сверил 132 Git-объекта и 11 страниц, использовал только стандартную библиотеку. Допуск проверен до первого решения. Отдельно проверены все семь подготовленных лент с восстановлением цен и прогнозов. В первой проверке опущены параметры run и result. Ниже итоговые команды для исходной раскладки.

```bash
.venv/bin/python -I -S -B linuxreview/review.py --base base --raw RAW.zip \
  --hq ctrl/research/hq_reviews/r15/results.json --witness m1/S09_M1/witness.json \
  --work work --lock src/S09_M2/inputs.json --run work/run \
  --result src/S09_M2/result.json --out linuxreview/post.json
.venv/bin/python -I -S -B linuxreview/boundary_review.py --base base --work work \
  --source src/S09_M2 --out linuxreview/boundary_review.json
.venv/bin/python -I -S -B linuxreview/challenges.py --base base --work work \
  --source src/S09_M2 --out linuxreview/challenges.json
```

[Ревью](post.json), [проверка границ и квитанций решателя](boundary_review.json) и [восемь дополнительных подмен](challenges.json) повторены на CPython 3.12.16 и 3.13.16 с одинаковыми выходами. Подмена досрочного зачисления выручки при прежнем NAV отклонена, как и удаление права. Никакую из этих проверок нельзя трактовать как торговый прогон на трех режимах.
