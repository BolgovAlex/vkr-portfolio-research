# S11 U4 - перенос EUR расчета

29 ноября 2026 проверен перенос сохраненного расчета между двумя отдельно собранными копиями М08 на одном Mac  Профиль moderate, сигнал 2019-12-31, 100000.01 EUR, AAPL, AMD, MSFT, 756 сессий  Курс 1.1234 USD за EUR на 2019-12-31, капитал после пересчета 112340.01 USD

Для сборки использован каталог `m08` из пакета R10 и проверенные входы ревизии, указанной в его `REPLAY.md` и `runtime.json`  В каждой копии проверены размер и SHA-256 107 файлов  В первой копии Chromium заполнил форму, рассчитал, сохранил и дважды экспортировал запись  Первый сервер остановлен, во второе пустое хранилище перенесен только сохраненный JSON  На втором сервере запись открыта из списка и JSON и ZIP скачаны дважды  Все соответствующие JSON и ZIP совпали побайтно  Три строки видимой таблицы проверены по тикерам, целевым весам, заявкам и достигнутым позициям обоих методов

Прямой расчет `tools.s09.m08` во второй копии с теми же параметрами совпал с `core` сохраненной записи  `verify_export.py` проверил четыре файла архива, манифест и связь с JSON, шесть позиций двух методов и отчет  Результаты и SHA-256 - в `receipt.json`, пример - `example.json` и `example.zip`, прямой расчет - `direct.json`

## Повтор

Нужны Python 3.12 с зависимостями R10, Node.js, Playwright и Chromium  Из каталога с этим README задайте пути к распакованному `m08` пакета R10 и к доступной копии его входов согласно `m08/REPLAY.md`  Playwright должен быть доступен Node.js, например через NODE_PATH каталога его установки

```sh
R10_M08="$(cd путь/к/R10/m08 && pwd)"
INPUTS="$(cd путь/к/копии/входов && pwd)"
CHECK="$(pwd)"
WORK="$(mktemp -d)"
python3.12 -B "$R10_M08/prepare_replay.py" --source "$INPUTS" --output "$WORK/env1"
python3.12 -B "$R10_M08/prepare_replay.py" --source "$INPUTS" --output "$WORK/env2"
mkdir "$WORK/runs1" "$WORK/runs2" "$WORK/results"
```

Установите зависимости согласно `m08/REPLAY.md`, если они еще не установлены  Запустите первый сервер, выполните расчет и остановите сервер до запуска второго

```sh
(cd "$WORK/env1" && exec python3.12 -B research/completion/m08/app/server.py --port 18771 --runs-dir "$WORK/runs1") &
server1=$!
until curl -fsS http://127.0.0.1:18771/ >/dev/null; do kill -0 "$server1" || exit 1; sleep 1; done
node "$CHECK/verify_browser.cjs" create http://127.0.0.1:18771 "$WORK/results"
kill "$server1"
wait "$server1" 2>/dev/null || true
```

Скопируйте только единственный сохраненный JSON, затем откройте его во второй копии

```sh
cp "$WORK"/runs1/*.json "$WORK/runs2/"
(cd "$WORK/env2" && exec python3.12 -B research/completion/m08/app/server.py --port 18772 --runs-dir "$WORK/runs2") &
server2=$!
until curl -fsS http://127.0.0.1:18772/ >/dev/null; do kill -0 "$server2" || exit 1; sleep 1; done
node "$CHECK/verify_browser.cjs" reopen http://127.0.0.1:18772 "$WORK/results"
kill "$server2"
wait "$server2" 2>/dev/null || true
cmp "$WORK/results/create.json" "$WORK/results/reopen.json"
cmp "$WORK/results/create.zip" "$WORK/results/reopen.zip"
cmp "$WORK/results/reopen.json" "$CHECK/example.json"
cmp "$WORK/results/reopen.zip" "$CHECK/example.zip"
python3.12 -B "$WORK/env2/research/completion/m08/app/verify_export.py" "$WORK/results/reopen.json" "$WORK/results/reopen.zip"
```

Для прямой сверки ядра выполните расчет из второй копии и сравните его с полем `core`

```sh
(cd "$WORK/env2" && python3.12 -B -m tools.s09.m08 --date 2019-12-31 --capital 100000.01 --currency EUR --profile moderate --horizon-sessions 756 --tickers AAPL,AMD,MSFT --json) > "$WORK/results/direct.json"
python3.12 -c 'import json,sys; assert json.load(open(sys.argv[1]))["core"] == json.load(open(sys.argv[2])); print("core совпал")' "$WORK/results/reopen.json" "$WORK/results/direct.json"
```

Проверка использовала общий Python 3.12.14, Node.js 24.22.3, Playwright 1.64.1 и Chromium 156.0.8078.4  Это две копии на одной машине, не две независимые установки  Расчет условный на данных разработки: риск удержания фиксированных позиций после одного сигнала, а не годовой риск адаптивной стратегии S10
