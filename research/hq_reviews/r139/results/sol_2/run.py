"""Подсчет допуска без публикации пакетов, цен и денежных сумм"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r139 import feed
from r139.results.sol_2 import study


REV = "026cb79698a8c354652051f6b75784eb9eee274b"
TASK = Path("research/hq_reviews/r139")
TABLES = ("flow", "coverage", "rejections", "increments", "safe_comparison")


def flow(window, group, rows):
    for mode in feed.MODES:
        eligible = sum(r.gates[mode]["eligible"] for r in rows)
        admitted = sum(r.gates[mode]["admitted"] for r in rows)
        active = [r for r in rows if r.gates[mode]["active"]]
        yield dict(window=window, group=group, mode=mode, dates=len(rows), ready=sum(r.ready for r in rows),
                   eligible=eligible, price_refused=len(rows) - eligible, limit_refused=eligible - admitted,
                   refused=len(rows) - admitted, admitted=admitted, empty=admitted - len(active),
                   active=len(active), priced_positions_active=sum(r.coverage["known"] for r in active),
                   frozen_positions_active=sum(r.coverage["frozen"] for r in active),
                   excluded_purchases_active=sum(r.coverage["skipped_new"] for r in active))


def coverage(window, group, rows):
    fields = ("needed", "known", "old", "old_known", "requested", "requested_known", "frozen", "skipped_new")
    return dict(window=window, group=group, dates=len(rows), **{k: sum(r.coverage[k] for r in rows) for k in fields})


def rejected(window, group, rows):
    return dict(window=window, group=group, preadmission_candidates=len(rows),
                candidates_with_violation=sum(bool(r.failures) for r in rows),
                **{k: sum(k in r.failures for r in rows) for k in study.RULES},
                only_frozen_target=sum(r.failures == ("frozen",) for r in rows),
                only_frozen_target_nonempty=sum(r.relaxed_active for r in rows))


def increments(window, rows):
    for group, left, right in (("new", "skip", "complete"), ("old", "lock", "skip"), ("all", "lock", "complete")):
        cohort = [r for r in rows if group == "all" or r.group == group]
        additional = [r for r in cohort if r.gates[left]["admitted"] and not r.gates[right]["admitted"]]
        active = sum(r.gates[left]["active"] for r in additional)
        yield dict(window=window, group=group, from_mode=right, to_mode=left, dates=len(cohort),
                   additional_admitted=len(additional), additional_active=active,
                   additional_empty=len(additional) - active)


def comparisons(rows):
    full = [r for r in rows if r.group == "complete"]
    stats = []
    for key in study.REFERENCE_FIELDS:
        values = [r.reference.get(key) for r in full]
        stats.append(dict(window="STRICT", field=key, dates=len(full),
                          compared=sum(v is not None for v in values), matched=sum(v is True for v in values),
                          different=sum(v is False for v in values), unknown=sum(v is None for v in values)))
    result = dict(dates=len(full), matched=0, different=0, unknown=0)
    for row in full:
        values = [row.reference.get(key) for key in study.REFERENCE_FIELDS]
        group = "different" if False in values else "unknown" if None in values else "matched"
        result[group] += 1
    return stats, result


def build(rows, issue):
    strict = [r for r in rows if r.end <= feed.STRICT_END]
    late = [r for r in rows if r.end > feed.STRICT_END]
    result = {key: [] for key in TABLES}
    for window, data in (("STRICT", strict), ("LATE", late)):
        for group in ("all", *study.GROUPS):
            part = [r for r in data if group == "all" or r.group == group]
            result["flow"].extend(flow(window, group, part))
            result["coverage"].append(coverage(window, group, part))
            result["rejections"].append(rejected(window, group, part))
        result["increments"].extend(increments(window, data))
    result["safe_comparison"], reference = comparisons(strict)
    key = next(r for r in result["increments"] if (r["window"], r["group"]) == ("STRICT", "old"))
    if not issue and reference["different"]:
        issue = "R138_SAFE_MISMATCH"
    if issue:
        answer = "STOP"
    elif reference["unknown"] or not reference["dates"]:
        answer = "UNKNOWN"
    else:
        answer = "SUPPORTED" if key["additional_active"] else "NO_ADDITIONAL_PACKAGES"
    return dict(
        scope=dict(signals=len(rows), ready=sum(r.ready for r in rows),
                   strict_signals=len(strict), strict_ready=sum(r.ready for r in strict)),
        status="STOP" if issue else "OK_CONDITIONAL", stop=issue,
        execution="STOP", historical_quantities="UNKNOWN", annual_risk="UNKNOWN",
        experiment=dict(feed_passes=1, new_trading_paths=0, strict_end=feed.STRICT_END),
        primary=dict(status=answer, old_dates=key["dates"], additional_active=key["additional_active"],
                     additional_empty=key["additional_empty"]),
        reference=reference, **result,
    )


def section(data):
    by_mode = {(r["window"], r["group"], r["mode"]): r for r in data["flow"]}
    counts = {(r["window"], r["group"]): r for r in data["coverage"]}
    extra = {(r["window"], r["group"]): r for r in data["increments"]}
    failures = {(r["window"], r["group"]): r for r in data["rejections"]}
    lines = []
    for w in ("STRICT", "LATE"):
        for mode in feed.MODES:
            row = by_mode[w, "all", mode]
            lines.append(f'| {w} | {mode} | {row["dates"]} | {row["eligible"]} | {row["price_refused"]} | '
                         f'{row["limit_refused"]} | {row["admitted"]} | {row["active"]} | {row["empty"]} |')
    cov = []
    for group, name in (("complete", "Все нужные цены"), ("new", "Без цен новых покупок"),
                        ("old", "Без цены старой позиции")):
        r = counts["STRICT", group]
        cov.append(f'| {name} | {r["dates"]} | {r["known"]} / {r["needed"]} | {r["old_known"]} / {r["old"]} | '
                   f'{r["frozen"]} | {r["skipped_new"]} |')
    main, bench = data["primary"], data["reference"]
    old = failures["STRICT", "old"]
    new = extra["STRICT", "new"]
    late_old = extra["LATE", "old"]
    strict_total = extra["STRICT", "all"]
    strict_lock_active = by_mode["STRICT", "all", "lock"]
    statuses = dict(SUPPORTED="условие выполнено",
                    NO_ADDITIONAL_PACKAGES="по этому правилу дополнительных непустых пакетов нет",
                    UNKNOWN="UNKNOWN", STOP="STOP")
    stop_note = f'Расчет остановлен с кодом {data["stop"]}\n\n' if data["stop"] else ""
    return f"""# Допуск заявок при неизвестной цене прежней позиции

{stop_note}На {main["old_dates"]} строгих датах с прежней позицией без цены lock добавил относительно skip {main["additional_active"]} непустых пакетов и {main["additional_empty"]} пустых допусков. Главный критерий - {statuses[main["status"]]}. В lock количество замороженной позиции остается неизвестным, а заявка по ней равна нулю. Известная часть проходит кассу, оба потолка и цели одновременно при верхних допустимых стоимостях неизвестной части

| Окно | Режим | Дат | Достаточно цен по режиму | Отказ по ценам | Отказ по проверкам | Допуск | Непустые | Пустые |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(lines)}

Complete требует все нужные цены. Skip исключает покупки новых бумаг без цены, lock дополнительно разрешает заморозить прежние позиции без цены. В строгом окне lock дает на {strict_total["additional_active"]} непустых пакетов больше complete. Продажа без прямой связи e остается модельным агрегатом. Непустой пакет требует хотя бы одной ненулевой целой заявки на бумагу с ценой

| Строгая группа | Дат | Позиции с ценой / нужны | Старые с ценой / все старые | Замороженные | Новые покупки без цены |
| --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(cov)}

Позиция в таблице - пара даты и бумаги, которая была в прежнем составе или запрошена в цели. На строгих датах с непустым пакетом lock учтено {strict_lock_active["priced_positions_active"]} таких позиций с ценой и {strict_lock_active["frozen_positions_active"]} замороженных без цены

В группе из {new["dates"]} дат без цен только новых покупок skip добавил {new["additional_active"]} непустых и {new["additional_empty"]} пустых допустимых пакетов относительно complete. Здесь skip и lock совпадают. В группе старых позиций на {old["only_frozen_target"]} датах кандидат проходил кассу, потолки и цели покрытых бумаг, но нарушал цель по замороженной позиции. Из них {old["only_frozen_target_nonempty"]} кандидатов содержали ненулевую заявку. Эти кандидаты получили отказ

На полном строгом подмножестве с порядком R138 safe сверены входящие и конечные количества, заявки, исходная касса, платеж, свободные деньги, требование от продажи, стоимость акций и итог счета. Точное совпадение всех полей получено на {bench["matched"]} из {bench["dates"]} дат, различий на {bench["different"]}, несравнимых дат {bench["unknown"]}. В открытой выдаче для каждой величины приведены счетчики совпадений

На поздних {late_old["dates"]} датах с прежней позицией без цены lock добавил {late_old["additional_active"]} непустых и {late_old["additional_empty"]} пустых допусков. Результат относится к условной подготовке заявки на наблюдаемой части счета. Фактическое исполнение STOP, исторические количества замороженных позиций и годовой риск UNKNOWN
"""


def write_report(output, data):
    output.mkdir(parents=True, exist_ok=False)
    for name in TABLES:
        rows = data[name]
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (output / "summary.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                        encoding="utf-8")
    (output / "section.md").write_text(section(data), encoding="utf-8")


def main(repo, output, root):
    rows, issue = study.read(root)
    data = build(rows, issue)
    data["base"] = REV
    data["input_manifest_sha256"] = sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    write_report(output, data)
    print(data["status"], f'{data["scope"]["signals"]}/{sum(study.WINDOW_COUNTS.values())}')


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python -I -B run.py REPO OUTPUT R139_DATA")
    main(*map(Path, sys.argv[1:]))
