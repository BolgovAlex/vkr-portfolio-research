# P37-A2

[Протокол P37-J1](PROTOCOL.md), [задание A2](https://github.com/BolgovAlex/vkr-portfolio-research/blob/0ce5ede74a9998b358b314dfecd60bed0b21dad5/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/HQ_REVIEW_R1.md#a2), [манифест входов](manifest.json), [исходная квитанция P23](P23_RECEIPT.md), [повтор P23 через Pipe](P23_PIPE_RECEIPT.md)

## Повтор P23

Абсолютные пути `REPO`, `OVERLAY`, `ENGINE` и `PYTHON` указывают на эту рабочую копию, три архивных модуля, снимок движка и восстановленную среду

```sh
cd "$ENGINE"
export OVERLAY
export PYTHONPATH="$OVERLAY:$PWD:$REPO/research/algorithm_growth/annual_joint_caps:$REPO"
stage=research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution
"$PYTHON" -B -m "$stage.reproduce"
"$PYTHON" -B -m unittest -v "$stage.test_joint" "$stage.test_review_a2" "$stage.test_p23_pipe"
```

Команда повтора сначала проверяет версии, пути импортов и SHA-256. Затем запускает принятые префлайт, полный расчет и независимый денежный повтор P23. Обе исходные квитанции используются в режиме проверки

### Сборка окружения

Для локальной сборки указать `REPO` и `ROUND10`. Внешний файл `m05_2026-11-25/round10_m05/year_end_2021/run.py` взят из сохраненной исследовательской среды. На Mac источник и копия в OVERLAY совпали побайтно. Обе архивные ревизии должны быть доступны в репозитории

```sh
scratch=$(mktemp -d)
ENGINE="$scratch/vkr-portfolio-research-a9fb83d17089554d701ec3c3ab2f560dc4c4a904"
OVERLAY="$scratch/overlay"
mkdir -p "$ENGINE" "$OVERLAY/research/algorithm_growth/round10/m05/year_end_2021"

git -C "$REPO" archive a9fb83d17089554d701ec3c3ab2f560dc4c4a904 | tar -xf - -C "$ENGINE"
git -C "$REPO" archive 0c7c2c52aa9abc3d62fdd56d566e9d5654e2126d \
  research/algorithm_growth/round8/m05/replay.py \
  research/algorithm_growth/round9/m05/replay.py | tar -xf - -C "$OVERLAY"
test "$(shasum -a 256 "$ROUND10" | cut -d ' ' -f 1)" = \
  42168fed5f17d6be8e9ebe7a3e408c478ce13e09d4bd09ad8b53f7d4686ee9ab || exit 1
cp "$ROUND10" "$OVERLAY/research/algorithm_growth/round10/m05/year_end_2021/run.py"

stage=research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution
manifest="$REPO/$(printf '%s' "$stage" | tr '.' '/')/manifest.json"
uv venv --python 3.13.2 "$scratch/python"
PYTHON="$scratch/python/bin/python"
"$PYTHON" -c 'import json, sys; packages=json.load(open(sys.argv[1]))["runtime"]["packages"]; print("\n".join(f"{p}=={v}" for p,v in packages.items()))' "$manifest" > "$scratch/requirements.txt"
uv pip install --python "$PYTHON" -r "$scratch/requirements.txt"

cd "$ENGINE"
export OVERLAY
export PYTHONPATH="$OVERLAY:$PWD:$REPO/research/algorithm_growth/annual_joint_caps:$REPO"
"$PYTHON" -B -m "$stage.reproduce" --restore-engine-layers
"$PYTHON" -B -m "$stage.reproduce"
```

Восстановление добавляет 21 недостающий слой М05 с проверенными хешами из ревизии исследования. Путь движка должен иметь имя точного снимка, поскольку это проверяет принятый P19

В `inputs_sha256` 162 уникальных входа, 101 из ENGINE, 58 из REPO и 3 из OVERLAY. Из закрепленных Git-ревизий восстановим 161 вход, внешний Round10 проверяется по указанному SHA-256. В исходной квитанции число 163 получилось при повторном учете `result_dvn.json`. Манифест содержит 86 записей об импортах, из них `verify_imports` проверяет 8 путей загрузки напрямую

## Две фазы P37-J1

Команды для утвержденного окна выполняются только после приемки реализации штабом. Для сдачи A2 эти фазы проверены на искусственной ленте

1. Заморозка запрашивает ленту до 30.06 и затем до 30.07. После допуска второй заявки сохраняет `first-decision.json`, `common-book.json`, `second-decision.json`, `second-admission.json`, параметры сигнала и окно сценариев. `result.json` фиксирует статус `awaiting_independent_review` и SHA-256 материалов
2. Ревьюер из той же ревизии проверяет код, среду, общую книгу и пересчитывает заявки и допуск по замороженному окну. После совпадения пишет отдельную квитанцию без запросов к хранителю ленты
3. Возобновление проверяет квитанцию до подключения к хранителю. Оно повторяет первую фазу в новом каталоге и сверяет шесть файлов побайтно. Перед запросом поздней ленты повторно проверяются код, исходная заморозка и квитанция ревьюера. Привязка включает идентификатор попытки и SHA-256 всех пакетов J, M, S и F. Получатель принимает файл от независимого ревьюера

Хранитель готовит условную ленту P19 в отдельном процессе. До второй фазы передаются только два разрешенных среза. Окно сценариев и временные файлы реального опыта хранятся вне репозитория

```sh
"$PYTHON" -B -m "$stage.run" --run-archive --out "$scratch/frozen"
"$PYTHON" -B -m "$stage.review" --frozen "$scratch/frozen" --out "$scratch/review.json"
"$PYTHON" -B -m "$stage.run" --run-archive --resume "$scratch/frozen" \
  --review-receipt "$scratch/review.json" --out "$scratch/replay"
```

Формулы J1, ограничения и пары зерен 81179/21769 и 81180/21869 сохранены. Независимый синтетический тест запускает оба CLI и проверяет отсутствие позднего запроса при каждом отказе

```sh
"$PYTHON" -B -m unittest -v "$stage.test_review_a2"
```
