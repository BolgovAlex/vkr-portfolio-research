# C1 - размер полного перебора на 30.07.2021

**788 352 допустимых целочисленных вектора до проверки кассы**. Лимит 200 000 превышен на 588 352. Смена порядка обхода сама по себе полный перебор под этим лимитом не завершит

| Номинал, центы | Разреженный счетчик | Счетчик штаба | Независимый повтор |
| --- | ---: | ---: | ---: |
| 73 633–73 667 | 18 182 | 18 182 | 18 182 |
| 73 668 | 546 | 546 | 546 |
| 73 669–75 135 | 769 624 | 769 624 | 769 624 |
| Всего | 788 352 | 788 352 | 788 352 |

A3 исчерпал 2 000 000 узлов при 18 219 завершенных векторах. `18 182 ≤ 18 219 ≤ 18 728`, значит до остановки перечислено 37 из 546 векторов на номинале 73 668. Номинал S 75 135 центов оставался выше точки остановки

## Зафиксированные входы

- [R3, C1](https://github.com/BolgovAlex/vkr-portfolio-research/blob/dc4bc0093792c1fd99ee5bc4001c4eb69699687f/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/HQ_REVIEW_R3.md#c1). База ветки `9cba8e0493dca226a97755ce2b16b0d9333d214f`, ревизия расчета C1 `8b1a4a5d651943dc32394df2d1b2cfba1c83eecf`, исходный HEAD A2 `5b81cbbc4220a63685f2fdf659204b7782dbafa3`, попытка `7fbcc770201440928cfe00177004f913`
- P19 режим 1 base, исследование `f434111fe22c259a61ba0f2f3e01042a452af96c`, движок `a9fb83d17089554d701ec3c3ab2f560dc4c4a904`, слои Round8/Round9 `0c7c2c52aa9abc3d62fdd56d566e9d5654e2126d`, протокол J1 `9bda7d55504f181a97d6d96eae8bc4f0271d530f`
- CPython 3.13.2 на macOS arm64, NumPy 2.3.5 и SciPy 1.17.0 с Accelerate, pandas 2.2.3. Совпали 162 SHA-256 входов и 8 путей загрузки из [манифеста A2](../manifest.json)
- Пять квитанций сверены до разбора по [таблице SHA-256 A3](../A3_RECEIPT.md#локальный-пакет). Из двух выданных срезов P19 сверены сигнальные цены, состав окна, сценарии и 22 оценки общей книги. Переданы только срезы на 30.06 и 30.07
- Восстановлены все 27 исходных покупок до 75%. Из них 5 имен с нулем в S. Сошлись 22 положительные строки S, 61 единица `support_shifts` и `232 × 27 = 6 264` пар P34

| Вход или контрольный отпечаток | SHA-256 |
| --- | --- |
| Манифест A2 | `98264fb57a71657d000af4a720d9b8dd8751ad44d496afe312f72cbb6bb5407f` |
| Календарь | `fedae96ed7ad0e65e964cc0e29630865a55d000732085b11d0a7f694a056a1cd` |
| Внешний Round10 | `42168fed5f17d6be8e9ebe7a3e408c478ce13e09d4bd09ad8b53f7d4686ee9ab` |
| Протокол J1 | `943b67a85fb0bd6b9dc0b6d33a59ba9362f1eafb25ca05c4cfb6a1bb4aef5d74` |
| Локальный native.json | `ae6cf656d90b2990c8a684206b9348a5613bb39e574a0a32b2f49429c0f57014` |
| Поименные цены, группы, потолки и лоты S | `843f927c583b2f64d2af342bcc2b9dde26484419dc9169e6ef5f8de961c411c1` |
| Копия счетчика штаба | `df1aa80bb1d8fb80a42bedac0907684d3b10eb5fb5d03060be1e38876e55ffa5` |

## Два подсчета и независимое ревью

Группы из 13 и 14 имен построены по номиналам исходных покупок с разрешением равенства по ID. Потолок количества равен минимуму исходного количества и целой части отношения наибольшего поименного номинала в S к сигнальной цене. Бюджеты групп 29 062 и 46 073 цента, общий бюджет 75 135, допуск 1 502. Групповые интервалы [27 560, 30 564] и [44 571, 47 575], общий [73 633, 75 135]

- [Собственный счетчик](count_c1.py) начинает с одной пустой комбинации. При добавлении цены `p` и потолка `c` складывает `C(s - q*p)` по целым `q` от 0 до `c`, считая отсутствующие суммы нулем. С положительными ценами промежуточную сумму выше максимума группы можно отбросить. Каждому полному вектору соответствует единственная пара групповых векторов. Поэтому кратности групп перемножаются и суммируются по допустимым парам номиналов. Для правой группы используются накопленные кратности и двоичный поиск включенных границ
- [Счетчик штаба](https://github.com/BolgovAlex/vkr-portfolio-research/blob/4cf3e081c4fd885ad968a796028a31eb4a3fd2f9/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/hq_c1_count.py) считает коэффициенты в плотном массиве скользящей суммой по остаткам от деления на цену. Скрипт запущен отдельно со сверкой SHA-256
- Независимый повтор восстановил native из P19, сверил все байты и отдельно пересчитал число векторов через прямой перебор половин каждой группы и произведение пар групповых номиналов. [Квитанция ревью](C1_INDEPENDENT_REVIEW.md)

Оба счетчика используют целые числа. В каждой из двух групп осталось 860 и 1 265 допустимых номиналов. Денежный резерв, касса, дисперсия и прогнозы к этому счету не применялись

## Повтор на Mac

Переменные `REPO`, `ENGINE`, `OVERLAY`, `PYTHON` берутся из [сборки A2](../README.md#сборка-окружения) до `--restore-engine-layers` включительно. `REPO` должен указывать на чистую копию на HEAD A2. `C1_REPO` указывает на эту ветку. `P37_STORE` указывает на закрытый локальный каталог вне Git, `FROZEN` на исходный подкаталог `A3.Y258mqWM/frozen` из [квитанции A3](../A3_RECEIPT.md#локальный-пакет)

```sh
set -eu
umask 077
cd "$ENGINE"
export OVERLAY
export PYTHONPATH="$OVERLAY:$PWD:$REPO/research/algorithm_growth/annual_joint_caps:$REPO:$C1_REPO"
stage=research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution
p37=$(printf '%s' "$stage" | tr '.' '/')
C1="$C1_REPO/$p37/c1"
C1_OUT=$(mktemp -d "$P37_STORE/C1.XXXXXXXX")
HQ_COUNT="$C1_OUT/hq_c1_count.py"
hq=4cf3e081c4fd885ad968a796028a31eb4a3fd2f9
test "$(git -C "$REPO" rev-parse HEAD)" = 5b81cbbc4220a63685f2fdf659204b7782dbafa3
git -C "$C1_REPO" cat-file -e "$hq:$p37/hq_c1_count.py" || git -C "$C1_REPO" fetch origin "$hq"
git -C "$C1_REPO" show "$hq:$p37/hq_c1_count.py" > "$HQ_COUNT"
test "$(shasum -a 256 "$HQ_COUNT" | cut -d ' ' -f 1)" = \
  df1aa80bb1d8fb80a42bedac0907684d3b10eb5fb5d03060be1e38876e55ffa5

"$PYTHON" -B -m "$stage.reproduce" --check-inputs
"$PYTHON" -B "$C1/extract_native.py" --frozen "$FROZEN" --out "$C1_OUT"
"$PYTHON" -B "$C1/count_c1.py" --frozen "$FROZEN" --native "$C1_OUT/native.json" > "$C1_OUT/count.json"
"$PYTHON" -B "$HQ_COUNT" --self-test
"$PYTHON" -B "$HQ_COUNT" --frozen "$FROZEN" --native "$C1_OUT/native.json" > "$C1_OUT/hq-count.json"
(cd "$C1" && "$PYTHON" -B -m unittest -v test_count_c1)
"$PYTHON" -B "$C1/review_c1.py" --self-test
"$PYTHON" -B "$C1/review_c1.py" --frozen "$FROZEN" \
  --native-out "$C1_OUT/native-review.json" --expected-native "$C1_OUT/native.json"
cmp "$C1_OUT/native.json" "$C1_OUT/native-review.json"
cat "$C1_OUT/count.json" "$C1_OUT/hq-count.json"
"$PYTHON" -B "$C1/benchmark_stream.py"
```

Прошли 6 тестов собственного счетчика, включая 500 прямых переборов, повторяющиеся номиналы, включенные границы, счет `2^140` и порядок сверки пяти SHA-256. Самопроверка штаба прошла 500 задач и 2 849 векторов со счетом `19 001 665 507 723 090 592 400` на отдельной большой задаче

На синтетике по десять имен в группе с ценой 100 центов и потолком один лот обход через `itertools.combinations` последовательно выдал 63 504 вектора за 3,1 мс. Пиковое выделение памяти Python по `tracemalloc` в отдельном проходе 856 байт. Измерение относится к простому генератору без хранения списка

SHA-256 локальных журналов `native-extraction.json` `a444f7313c0bdbfc96ab8b4da49ec18daa7260cd46030a87362173abbe78b0e7`, `count.json` `aff31b8f8667a880c83e5f1af87b56879b8daa04dd157fb29868df0b0eea787f`, `hq-count.json` `6853a0658f50a52c0704b4e9aa642485b8dea1c12cde6fb90068844e7838cf6e`

**Стоп C1**. Исходная попытка остается остановленной. Лимиты 2 000 000 узлов и 200 000 векторов сохранены. Повторный поиск J1, ранжирование, допуск и выдача ленты после 30.07.2021 отсутствовали. Поименные исходные и восстановленные данные сохранены локально вне Git
