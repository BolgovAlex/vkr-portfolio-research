# P37 B8-C3 | Устойчивость выбора 30.07.2021

| Порог e, USD | Точный максимальный интервал с решением J | Левая граница, приближенно |
|---|---|---:|
| 1/10⁹ | [6345679065057466759836/9299583826569033203125, 1] | 0,6823616178315182534440196627 |
| Точное значение binary64 для 1e-9 | [436071744885338817505643/639062534424392535900160, 1] | 0,6823616178315182534440191914 |

Левая граница включена в обоих случаях. В ней разность $D_F-D_J$ ровно равна $e$, обе строки допущены, J выигрывает по ключу. Слева от границы решение F, справа J. Ранги J и F в порядке приоритета 121 424 и 310 082. Активные маски J и F имеют номера 21 и 7, где 0 сохраняет все имена. На [0,1] возврата к S нет. [Проверка всех масок и свидетелей](evidence/witness.json)

## Расчет и независимая проверка

Для каждой строки $q$ и ее собственного контроля $m$ рассчитывались все 28 аффинных сумм вкладов $(q_i-m_i)(H_i+t(J_i-H_i))$. Худшая маска выбирается по минимуму этих сумм для каждого $t$. Порог допуска строгий, полоса максимума включенная. Точные дроби восстановлены из сохраненных двоичных вкладов H и J, резерв включает комиссию без округления. В выводе фиксированы перечень, собственные M, фильтр, резерв и ключи июля 2021

Штатный B8 подтвердил победителя J при 1 и положительный запас $D_F(17/25)-D_J(17/25)-e$ около 0,000312100 USD. В обоих прогонах начало отсева 17/25, остаток 2 строки и 242 байта. Оба `verify_receipt` прошли у исполнителя и у ревьюера. [Десятичная квитанция](evidence/decimal.json), [binary64-квитанция](evidence/binary64.json)

Ревьюер независимо восстановил денежный допуск, собственные M, побитные коэффициенты и внешний SHA каждого нового контракта до штатного запуска. Оба контракта и все 53 899 656 байт потока совпали по `cmp`. По каждому рангу сверены исходные q и M, номинал, резерв и порядок. При первом сохранении метаквитанции исправлен тип счетчика NumPy для JSON, после повтора байты трех входов совпали с первым расчетом. В проверенном diff конвертера блокирующих замечаний нет. [Внешние SHA и квитанция входов](evidence/trusted-hashes.json), [итог ревью](evidence/release-review.json)

На полном [0,1] нижняя огибающая J состоит из одной прямой. Для каждой из 472 804 строк ревьюер проверил, может ли ее минимум достичь $D_J-e_{max}$, где $e_{max}$ большее из двух представлений порога. 472 802 строки строго ниже этого уровня во всем отрезке. Такие строки не достигают общего максимума и не попадают в полосу. Остались J и F, разность их минимумов аффинна. На граничной точке порядок ключей дает J, а точные свидетельства слева дают F. Для отсутствия возврата достаточно ранга 5 160: его минимум выше порога в 0 и 1, значит выше порога между ними по вогнутости. Такой же признак есть у 306 строк. [Доказательная проверка полного списка](evidence/boundary.json)

Три теста конвертера прошли. На полном потоке B8 вернул UNKNOWN при равностоимостной подмене собственного M, усечении целой строки и перестановке, причины соответственно `full stream mismatch`, `full stream mismatch`, `unordered or duplicate`. Вариант подмены сохранял q, T, R и длину строки. [Журнал отказов](evidence/refusals.log)

Окно вывода - июльская заморозка и точная интерполяция сохраненных коэффициентов на заданном списке. Обращений к хранителю 0

## Ревизии и SHA-256

База отчета C3 7a6e1c5ded2d37e1f98d1b4fd7dcd1352c9cca23, ядро 3dccc0e80b4bf016c3c5bc487a6864156e1df8bc. Код конвертера принят на 0bd005628e32171d14ffab216e0327bb32644363. B8 закреплен на 414e35df2c6b7f7cd6e12e669e6555794dbd9d4e, сверена 21 контрольная сумма. Из C4 на 61bb578290e324c74a4fb951ba0569edd0b8dd5b использован C3-X. [Версии, среда и хеши модулей](evidence/inputs.json)

| Артефакт | SHA-256 |
|---|---|
| Внешняя квитанция C3-X | a05207a1ba3d30c18954b80eb5893b5cfaea9ae709e57c48cf01635a6f49d95a |
| Прежний контракт C3-X | b89a9dfe4f52c61d4dd71d32d225e3e7ed9e014fd5ab0871fccae77815312778 |
| Родительская квитанция C3-X, source_sha256 нового контракта | b3fdca19974a14f597045a782983e9195e5336a74b42f8614586e73d85b71de0 |
| Канон C3 | e030937c0917296990d9518c9caddd21e4fcd914f0cc5064d508e72111397ec8 |
| Новый контракт, десятичный порог | bf2ceb88344bb2cb85d3642089356d2e1209894d8ce89228aaf7f12df5f4ec86 |
| Новый контракт, binary64 | 83192cc059f3471a4689ead5230f64100ff168e989c6a236f0900db1d834d7a2 |
| Полный поток, 472 804 строки | f82782a3191dc35b201bccaf7e7362bb9bd91927503a237bdf70dca43d7133e5 |
| Остаток, оба порога | 71eaf795e7817602a3e97afa7cc23e9a8f1d4f25c6ce95b7af773722f985a82f |
| Итог независимого ревью | 6ba48c932958088d599f9deda52aa46a75840209277c659523aa5d469e2064e5 |

Штатные `build`, `check`, `cmp` C3-X повторены в среде CPython 3.13.2, NumPy 2.3.5, SciPy 1.17.0, pandas 2.2.3 и Accelerate на macOS arm64. Подтверждены 788 352 вектора, 472 804 после фильтра и 409/345/638 положительных машинных баллов F/H/J. [Квитанция конверсии](evidence/conversion.json)

## Команды

`CODE` - каталог этой квитанции в выпуске. `B8_REPO` - отдельная копия закрепленного B8. `CONTROL`, `C3_X_WORK`, `INDEPENDENT_ROOT` - свежие закрытые каталоги вне Git. `C3_X_DIR` указывает на `j2/c4/c3_x` в выданной ревизии C4. `ENGINE`, `OVERLAY`, `PYTHON`, `C21_REPO`, `C3_REPORT_REPO`, `C4_REPORT_REPO` и `C3_DIR` берутся из принятых копий C3/C4. Для C3-X используются [штатные команды build, check и cmp](https://github.com/BolgovAlex/vkr-portfolio-research/blob/61bb578290e324c74a4fb951ba0569edd0b8dd5b/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/j2/c4/c3_x/README.md#повтор)

Независимые контракты создаются до штатного расчета. Числа `DECIMAL_SHA` и `BINARY_SHA` берутся из отдельно проверенной квитанции

```bash
set -eu
umask 077
export OVERLAY
export PYTHONPATH="$OVERLAY:$ENGINE:$C21_REPO/research/algorithm_growth/annual_joint_caps:$C21_REPO"
cd "$ENGINE"
mkdir -p "$INDEPENDENT_ROOT/repeat"
"$PYTHON" -B "$CODE/review/expected.py" \
  "$C21_REPO" "$C3_REPORT_REPO" "$C4_REPORT_REPO" "$C3_DIR" "$INDEPENDENT_ROOT/repeat"
"$PYTHON" -B "$CODE/review/boundary.py" "$INDEPENDENT_ROOT/repeat" > "$INDEPENDENT_ROOT/boundary.json"
"$PYTHON" -B "$CODE/review/witness.py" "$INDEPENDENT_ROOT/repeat" > "$INDEPENDENT_ROOT/witness.json"
```

Исполнитель сверяет конверсию и запускает штатный B8. При каждом пороге `run` сохраняет остаток, `verify_receipt` повторяет расчет и сверяет остаток

```bash
set -eu
umask 077
DECIMAL_SHA=bf2ceb88344bb2cb85d3642089356d2e1209894d8ce89228aaf7f12df5f4ec86
BINARY_SHA=83192cc059f3471a4689ead5230f64100ff168e989c6a236f0900db1d834d7a2
(cd "$B8_REPO" && shasum -c P37_B8/SHA256SUMS)
"$PYTHON" -B "$CODE/convert.py" --c3-x-work "$C3_X_WORK" --out "$CONTROL/conversion"
for threshold in decimal binary64; do
  cmp "$CONTROL/conversion/$threshold.json" "$INDEPENDENT_ROOT/repeat/$threshold.independent.json"
done
cmp "$CONTROL/conversion/rows.jsonl" "$INDEPENDENT_ROOT/repeat/rows.independent.jsonl"
mkdir "$CONTROL/b8-run"
"$PYTHON" -B - "$B8_REPO/P37_B8" "$CONTROL" "$DECIMAL_SHA" "$BINARY_SHA" <<'PY'
import json
import sys
from pathlib import Path

b8 = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(b8))
import stream
assert Path(stream.__file__).resolve() == b8 / "stream.py"
assert Path(sys.modules["screen"].__file__).resolve() == b8 / "screen.py"
assert Path(sys.modules["P37_B6.component"].__file__).resolve() == b8.parent / "P37_B6/component.py"

control = Path(sys.argv[2])
rows = control / "conversion/rows.jsonl"
for mode, expected in zip(("decimal", "binary64"), sys.argv[3:], strict=True):
    manifest = control / "conversion" / (mode + ".json")
    keep = control / "b8-run" / (mode + ".retained")
    receipt = stream.run(manifest, rows, expected, keep)
    if receipt["status"] != "VERIFIED" or not stream.verify_receipt(manifest, rows, expected, keep, receipt):
        raise ValueError(receipt)
    with (control / "b8-run" / (mode + ".json")).open("x") as output:
        json.dump(receipt, output, indent=2, sort_keys=True)
        output.write("\n")
PY
```

При повторе итоговой сверки `INDEPENDENT_ROOT/refusals/run.log` берется из [сохраненного журнала](evidence/refusals.log), отдельно проверенного на полном потоке. Скрипт сверяет его внешний SHA

```bash
PYTHONPATH="$B8_REPO/P37_B8" "$PYTHON" -B "$CODE/review/review_release.py" "$INDEPENDENT_ROOT" "$CONTROL"
```
