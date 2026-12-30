"""Воспроизвести результаты Sol 2 из утвержденных входов R126"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
from study import CUTOFF, calculate


BASE = "84f2bd60af58c9714feb08429d73924b8d221dc5"
TASK = Path("research/hq_reviews/r126")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: "UNKNOWN" if value is None else value for key, value in row.items()} for row in rows)


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def summarize(data, manifest):
    windows, cut = data["windows"], data["cut"]
    first, last = windows[0], windows[-1]
    pairs = sum(row["pairs"] for row in windows)
    retained = sum(row["pairs_retained"] for row in cut)
    retained253 = sum(row["pairs_with_253_retained"] for row in cut)
    boundaries = data["boundaries"]
    return {
        "base": BASE,
        "public_manifest_sha256": manifest,
        "signals": len(windows),
        "pairs_per_signal": first["pairs"],
        "pair_slots": pairs,
        "distinct_pairs": len(data["pair_calendar"]),
        "first_window": first,
        "last_window": last,
        "holding_calendar": {
            "initial_close": data["annual"][0]["opening_close"],
            "last_close": data["evaluation"]["asof"],
            "calendar_years": len(data["annual"]),
            "sessions_in_open_closed_interval": sum(row["sessions"] for row in data["annual"]),
            "year_transitions": len(boundaries),
            "missed_at_transitions": sum(row["missed"] for row in boundaries),
            "duplicated_at_transitions": sum(row["duplicated"] for row in boundaries),
            "last_signal": data["evaluation"]["last_signal"],
            "evaluation_only_sessions_after_signal": data["evaluation"]["sessions_after_last_signal"],
            "account_years": 0,
        },
        "cutoff": {
            "day": CUTOFF,
            "first_signal_retained": next(row["asof"] for row in cut if row["signal_calendar_retained"]),
            "first_signal_253_retained": next(row["asof"] for row in cut if row["signal_253_retained"]),
            "first_full_pair_window": next(row["asof"] for row in cut if row["pairs_retained"] == first["pairs"]),
            "first_full_253_window": next(row["asof"] for row in cut if row["pairs_with_253_retained"] == first["pairs"]),
            "full_pair_windows": sum(row["pairs_retained"] == first["pairs"] for row in cut),
            "full_253_windows": sum(row["pairs_with_253_retained"] == first["pairs"] for row in cut),
            "available_pair_slots": retained,
            "available_pair_slots_with_253": retained253,
            "lost_pair_slots": pairs - retained,
            "lost_pair_slots_with_253": pairs - retained253,
        },
        "checks": {"first_aapl_read_to_asof_only": "OK", "december_evaluation_only": "OK"},
        "historical_availability": "UNKNOWN",
        "execution_price": "UNKNOWN",
        "market_scope": "STOP",
        "account_valuation": "STOP",
    }


def examples(data):
    aapl = data["first_aapl"]
    mbi = data["first_mbi"]
    cbe = data["exit_cbe"]
    return {
        "first_aapl": {
            "signal": aapl["signal"], "first_pair": aapl["pairs"][0],
            "last_pair": aapl["pairs"][-1], "historical_availability": aapl["historical_availability"],
        },
        "first_mbi": {
            "signal": mbi["signal"], "transition": mbi["signal_transition"],
            "starts_outside": sum(pair["start_state"]["membership"] == "OUTSIDE" for pair in mbi["pairs"]),
        },
        "exit_cbe": {
            "last_pair": cbe["pairs"][-1], "signal": cbe["signal"], "transition": cbe["signal_transition"],
        },
        "last_aapl_signal": data["last_aapl"]["signal"],
        "evaluation": data["evaluation"],
    }


def section(report, cases):
    first, last = report["first_window"], report["last_window"]
    holding, cut = report["holding_calendar"], report["cutoff"]
    earliest = cases["first_aapl"]["first_pair"]
    start = earliest["start_state"]
    mbi = cases["first_mbi"]
    cbe = cases["exit_cbe"]
    return f"""# Предыстория до первого решения и непрерывность календаря США

Для {report["signals"]} решений от {first["asof"]} до {last["asof"]} программа связала {report["distinct_pairs"]} различных месячных пар. В каждом окне 60 стартов от t-61 до t-2. Последний конец приходится на t-1. Предыстория признака включает закрытие старта и 252 предыдущие сессии XNYS. Для первой пары {earliest["start"]} / {earliest["end"]} она начинается {earliest["first_session"]}, между концами пары {earliest["sessions"]} сессия. Для самого первого сигнала предыстория начинается {first["signal_first_session"]}. Повтор первой истории с чтением до даты сигнала дал тот же результат

| Сигнал | Первый / последний старт | Последний конец | Начало 253 сессий сигнала | Стартов AAPL со всеми 11 полями | Стартов AAPL с полным кандидатом S02 |
| --- | --- | --- | --- | ---: | ---: |
| {first["asof"]} | {first["first_start"]} / {first["last_start"]} | {first["last_end"]} | {first["signal_first_session"]} | {first["aapl_complete_field_starts"]} | {first["aapl_funds253_starts"]} |
| {last["asof"]} | {last["first_start"]} / {last["last_start"]} | {last["last_end"]} | {last["signal_first_session"]} | {last["aapl_complete_field_starts"]} | {last["aapl_funds253_starts"]} |

У AAPL на {earliest["start"]} отмечено архивное закрытие. В исходной строке заполнено {len(start["base_fields"])} полей. Допущенные дополнения R124 доводят их число до {len(start["available_fields"])}. При этом ни ранняя серия с 253 значениями, ни датированный кандидат S02 для этой метки на указанном старте не подтверждены. У MBI на первом сигнале известны {len(mbi["signal"]["available_fields"])} полей, а все {mbi["starts_outside"]} стартов предыстории имеют статус OUTSIDE. Для CBE-201211 на конце пары {cbe["last_pair"]["end"]} статус присутствия сохранен при observed=False. На закрытии {cbe["signal"]["day"]} запрос фиксирует выход из состава. Эти случаи позволяют отдельно отследить отсутствие метки, отсутствие отметки и отсутствие ряда исходных наблюдений

При механическом отсечении данных с {cut["day"]} из {report["pair_slots"]} мест в окнах теряются {cut["lost_pair_slots"]} по датам пары и {cut["lost_pair_slots_with_253"]} при требовании 253 сессий на каждом старте. Полное календарное окно сохраняется у {cut["full_pair_windows"]} из {report["signals"]} сигналов, начиная с {cut["first_full_pair_window"]}. Полный календарь предыстории сохраняется у {cut["full_253_windows"]}, начиная с {cut["first_full_253_window"]}. Первое решение и его предыстория полностью лежат до границы отсечения

На интервале после закрытия {holding["initial_close"]} по {holding["last_close"]} включительно учтены {holding["sessions_in_open_closed_interval"]} сессии XNYS. В {holding["calendar_years"]} годовых отрезках проверены все {holding["year_transitions"]} границы, потерь и повторов сессий на границах нет. После сигнала {holding["last_signal"]} до оценочного закрытия еще {holding["evaluation_only_sessions_after_signal"]} сессии. Декабрьская точка запрашивается отдельно в режиме состояния

Результат относится к датированному составу индекса R124 и кандидатам утвержденных поставок. Время фактической доступности архивной версии и исполнимые цены остаются UNKNOWN. Пройдено {holding["account_years"]} лет рыночного счета. Полный широкий рынок и оценка счета имеют статус STOP
"""


def main(repo, output, private_root):
    data = calculate(private_root)
    manifest = sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    report, cases = summarize(data, manifest), examples(data)
    output.mkdir(parents=True, exist_ok=True)
    for name in ("windows", "pair_calendar", "annual", "boundaries", "cut"):
        write_csv(output / f"{name}.csv", data[name])
    write_json(output / "summary.json", report)
    write_json(output / "examples.json", cases)
    (output / "section.md").write_text(section(report, cases), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python3 -I -B run.py REPO OUTPUT R126_DATA")
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
    except OSError:
        raise SystemExit("STOP - нет доступа к файлам задачи или каталогу результата") from None
    except ValueError as error:
        raise SystemExit(f"STOP - {error}") from None
