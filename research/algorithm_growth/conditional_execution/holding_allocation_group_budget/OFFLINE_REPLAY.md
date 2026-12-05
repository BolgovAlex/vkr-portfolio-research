# Офлайн-повтор трех условных состояний

P10, P11 и P13 повторены в пустой временной папке, с запрещенной сетью во время расчетов. Входы и зависимости взяты из принятого R33 с SHA-256 `a5aadfa59ae50ec34d43b52c8ab591cd140e50bb7869f3ed14b1cdab89b49534`. Код, настройки отбора и независимые квитанции получены из ревизии `db8c5c0265f089c7498d6c0657e7958a3bf3a18c`

Понадобятся доступные локально объекты Git этой ревизии и научный Python из требований R33. Задайте абсолютный путь к ZIP в `R33_ARCHIVE` и путь к Python в `SCIENTIFIC_PYTHON`. Выполните из корня репозитория

```sh
set -eu
tmp=$(mktemp -d)
mkdir "$tmp/replay"
unzip -qq "$R33_ARCHIVE" 'checks/post_r32/*' 'checks/post_r33/*' -d "$tmp"
cp -R "$tmp/checks/post_r32/." "$tmp/replay/"
cp -R "$tmp/checks/post_r33/." "$tmp/replay/"
base=research/algorithm_growth/conditional_execution
git archive db8c5c0265f089c7498d6c0657e7958a3bf3a18c \
  "$base/holding_allocation_group_budget" \
  "$base/holding_allocation_group_budget_transfer" \
  "$base/holding_allocation_group_budget_jun2020" > "$tmp/stages.tar"
tar -xf "$tmp/stages.tar" -C "$tmp/replay"
cd "$tmp/replay"
prefix=research.algorithm_growth.conditional_execution
for stage in holding_allocation_group_budget holding_allocation_group_budget_transfer holding_allocation_group_budget_jun2020; do
  selection=$(shasum -a 256 "$base/$stage/selection.json" | cut -d ' ' -f 1)
  PYTHONPATH= PYTHONNOUSERSITE=1 "$SCIENTIFIC_PYTHON" -B -m "$prefix.$stage.run" --check --selection-sha256 "$selection"
  PYTHONPATH= PYTHONNOUSERSITE=1 "$SCIENTIFIC_PYTHON" -B -m "$prefix.$stage.verify_independent" --check
done
```

Все шесть команд совпали с опубликованными SHA-256. Полный совместный критерий условного роста и риска выполнен в декабре 2019 и июне 2020. Для мартовского состояния 2017 большая группа сохранила неопределенность роста [Март](independent_result.json), [декабрь](../holding_allocation_group_budget_transfer/independent_result.json), [июнь](../holding_allocation_group_budget_jun2020/independent_result.json)
