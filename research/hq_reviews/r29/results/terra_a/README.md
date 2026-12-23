# R29 Terra A - подготовка цен для календарного опыта

Исходная ревизия - `f0e581bc16ef5397973c573795cfd979b8608d1e`, предварительный протокол и фиксации короткого примера опубликованы в `0be5e190a62d0fee9aa978956115ee2fbfa4082c`

`access.prices.build` независимо перечитывает закрепленные исходные отметки и закрытия R25 для каждого из путей nominal и zero, проверяет их внешние SHA и применяет точный множитель `1 + 0/10000` ко всем имеющимся ценам. Статусы и исходные строки с пропусками не меняются, содержимое двух выходов совпадает, но commitment учитывает путь и отличается

## Вызов одной даты

1. Загрузить `access.py` и создать для каждого пути отдельный `Dataset` через `access.prices.build(root, path, trusted_marks_sha256=..., trusted_closes_sha256=...)`
2. Создать `access.Access(root, dataset, trusted_dataset_commitment, slots_bytes, trusted_slots_sha, sessions_bytes, trusted_sessions_sha, conditions_bytes, trusted_conditions_sha)` с независимо закрепленными SHA
3. До подачи при необходимости вызвать `reader.mark(slot, security_id)` для сигнальной отметки
4. Независимо закрепить SHA заявок, описи и commitment пары для конкретных path, model, signal и execution через `access.packet_commitment(path, model, signal, execution, orders_sha, packets_sha)`. Вызвать `reader.prepare(slot, orders_bytes, orders_sha, packets_bytes, packets_sha, packet_commitment)`, затем `reader.open_day(prepared, date)` и `day.quote(security_id)`. Внутри prepare используется R27 с `legacy=False`, проверяются полные подачи для одной книги и сигнала, в чтение передается только выбранная дата
5. Для условного сравнения сохраненного пакета на первой сессии доступен `day.fills(holdings_bytes, holdings_sha, holdings_commitment)`. CSV остатков имеет точный заголовок `model,signal,security_id,held_shares`, пустой остаток сохраняется неизвестным. Commitment вычисляется функцией `access.holdings_commitment(path, model, signal, '1', holdings_sha)` и должен быть закреплен вызывающей стороной независимо до использования

Вызывающая сторона отвечает за полноту, привязку и независимое происхождение состава, заявок и остальных внешне закрепленных входов. Разные commitment не доказывают историю байтов, если их содержимое совпадает. Доступ через API проверяет порядок, но сами закрепленные исходные файлы и байты набора данных не являются защищенным хранилищем. В короткой проверке оба прохода заново читают исходный архив R25, без передачи рассчитанного состояния или результатов nominal в zero

Для внешнего координатора при изолированном Python достаточно загрузить `access.py` по абсолютному пути, например через `importlib.util.spec_from_file_location` и `spec.loader.exec_module`. Дальше нужно использовать именно `access.prices.build`, независимый импорт того же файла `prices.py` под другим именем создает другой тип Dataset и не поддерживается. Загрузка не использует общее имя модуля `prices`

```python
import importlib.util
from pathlib import Path

root = Path.cwd()
source = root / "research/hq_reviews/r29/results/terra_a/access.py"
spec = importlib.util.spec_from_file_location("r29_terra_a_access", source)
access = importlib.util.module_from_spec(spec)
spec.loader.exec_module(access)
```

## Выходы

- `output/prices.csv` - покрытие и хеши отметок и закрытий по 12 окнам каждого пути
- `output/dataset_receipts.csv` и `output/input_hashes.csv` - фиксации двух наборов и хеши использованных файлов
- `sample_pins.csv` и `packet_pins.csv` - заранее закрепленные срезы шести сохраненных пакетов, их остатков и раздельные commitment пакетов для каждого пути
- `output/replay_checks.csv` - сравнение сохраненных 30 исходов первого сигнала и всех 64 исходов двух сигналов для каждого пути с закрепленным R27
- `output/issues.csv` - 43 UNKNOWN закрытия и одна UNKNOWN отметка PFE для каждого пути, это повторное представление одних и тех же исходных пробелов, а не новые независимые наблюдения. Среди 43 ключей сохраняются 14 STOP событий и 29 NO_SOURCE_ROW
- `output/disputed.csv` - три исходные цены MRK и T отдельно от сумм дивиденда, альтернативные и плановые даты без допуска
- `output/cases.csv` - 12 искусственных случаев потребности в цене для сигнала, исполнения и оценки с сохранением исходного UNKNOWN
- `output/synthetic_adjustments.csv` - только искусственный пример +1 базисный пункт с точным дробным результатом без округления
- `output/summary.json`, `tests.log` и `REVIEW.md` - итог сборки, авторские тесты и независимое ревью

## Повтор из корня репозитория

Использован CPython 3.13.16, внешние библиотеки не требуются. Файлы результата создаются в новой папке без записи машинного пути и времени запуска

```sh
role_dir=research/hq_reviews/r29/results/terra_a
work=$(mktemp -d)
python3.13 -I -B "$role_dir/run.py" "$PWD" "$work/out"
diff -ru "$role_dir/output" "$work/out"
python3.13 -I -B "$role_dir/test_prices.py"
python3.13 -I -B "$role_dir/test_access.py"
python3.13 -I -B "$role_dir/test_needs.py"
python3.13 -I -B "$role_dir/test_run.py"
```

Это подготовка данных и сравнение сохраненных условных исходов, а не запуск календарного портфеля. Все 72 строки расписания остаются NOT_GRANTED, новых сделок, оптимизации и годового риска нет. Модельное исполнение не подтверждает реальную заявку или биржевую сделку. Фактическое проскальзывание, денежные поступления и исторические разрешения по этим данным не установлены
