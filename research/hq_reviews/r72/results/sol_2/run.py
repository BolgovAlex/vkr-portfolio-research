"""Статическая сверка дневных ценовых цепей R72"""

import csv
import io
import json
import sys
from collections import ChainMap, Counter, defaultdict
from datetime import date
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
from adapter import Refusal, iso_day, require


BASE = "c2162facf06821a7fe9de02d1195776b2c275dd9"
HQ = "research/hq_reviews"
R72 = f"{HQ}/r72"
INVENTORY = f"{R72}/role.sha256"
PIN = "64423c2571e08a415c9a814073ff3cb19a0d92117d181085342043f241ade909"
FILES = {
    **{name: f"{HQ}/r71/layout/{name}.csv" for name in ("windows", "sessions", "universe")},
    "prices": f"{R72}/prices/prices.csv",
    "manifest": f"{R72}/prices/manifest.json",
}
MODES = {"source": "source_cents", "0": "m0_cents", "1": "m1_cents", "2": "m2_cents"}
START, END = "2019-12-31", "2020-12-30"
THRESHOLD = Fraction(1, 20)
KEYS = ("phase", "signal", "date", "security_id")


class Window(NamedTuple):
    signal: str
    closes: tuple
    active: tuple


def read_blob(root, relative):
    try:
        return (root / relative).read_bytes()
    except FileNotFoundError as error:
        raise Refusal("UNKNOWN", relative, "Нет закрепленного файла") from error


def read_csv(blob, key):
    reader = csv.DictReader(io.StringIO(blob.decode(), newline=""))
    require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), key, "Некорректный заголовок")
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows), key, "Строка не соответствует заголовку")
    return rows


def load_inputs(root):
    inventory = read_blob(root, INVENTORY)
    require(sha256(inventory).hexdigest() == PIN, INVENTORY, "Изменился SHA-256 описи")
    pins = {path: digest for digest, path in (line.split(maxsplit=1) for line in inventory.decode().splitlines())}
    contents, hashes = {}, {INVENTORY: PIN}
    for name, path in FILES.items():
        blob = read_blob(root, path)
        digest = sha256(blob).hexdigest()
        require(pins.get(path) == digest, path, "Изменился SHA-256 входа")
        hashes[path], contents[name] = digest, blob
    meta = json.loads(contents.pop("manifest"))
    require(meta["sha256"]["prices.csv"] == hashes[FILES["prices"]], "prices/manifest", "Хеш таблицы цен расходится с описью")
    return {name: read_csv(blob, name) for name, blob in contents.items()}, hashes, meta


def integer(raw, key):
    require(isinstance(raw, str) and raw.isascii() and raw.isdigit(), key, "Ожидается целое число в CSV")
    return int(raw)


def expect_count(size, expected, key):
    require(size >= expected, key, "Не хватает записей", "UNKNOWN")
    require(size == expected, key, "Есть лишние записи")


def build_windows(windows, sessions, universe):
    expect_count(len(windows), 12, "windows")
    expect_count(len(sessions), 252, "sessions")
    signals = {iso_day(r["signal"], "windows/signal") for r in windows}
    require(len(signals) == len(windows), "windows", "Повтор сигнала")

    owned_days = defaultdict(list)
    previous = START
    for row in sessions:
        signal, day = row["signal"], iso_day(row["date"], "sessions/date")
        require(day > previous and signal in signals, f"sessions/{day}", "Повтор, нарушение порядка или неизвестный сигнал")
        owned_days[signal].append(day)
        previous = day
    require(previous == END, "sessions/end", "Неверная конечная дата")

    known, active = defaultdict(set), defaultdict(dict)
    for row in universe:
        signal, sid = row["signal"], row["security_id"]
        key = f"universe/{signal}/{sid}"
        require(signal in signals and sid and sid not in known[signal], key, "Неизвестный сигнал, пустой выпуск или дубликат")
        require(row["active"] in ("0", "1"), key, "Некорректный флаг активности")
        known[signal].add(sid)
        if row["active"] == "1":
            rank = integer(row["ordinal"], key)
            require(rank not in active[signal], key, "Повтор ранга в активном списке")
            active[signal][rank] = sid

    result = []
    previous = START
    for row in windows:
        signal = row["signal"]
        days = owned_days[signal]
        key = f"windows/{signal}"
        require(signal == previous, key, "Сигнал не совпадает с концом предыдущего окна")
        expect_count(len(days), integer(row["sessions"], key), key)
        require(days and signal < days[0] and (days[0], days[-1]) == (row["execution"], row["end"]),
                key, "Границы окна расходятся")
        expect_count(len(known[signal]), integer(row["known"], key), key)
        expect_count(len(active[signal]), 16, key)
        require(set(active[signal]) == set(range(1, 17)) and row["active"] == "16", key, "Неверные ранги активного списка")
        result.append(Window(signal, tuple(days), tuple(active[signal][rank] for rank in sorted(active[signal]))))
        previous = days[-1]
    require(previous == END, "windows/end", "Неверная конечная дата")
    return result, known


def index_prices(rows, windows, known):
    ranges = {window.signal: set(window.closes) for window in windows}
    result = {}
    for row in rows:
        phase = row["phase"]
        if phase in ("execution", "conditional_close"):
            continue
        signature = tuple(row[name] for name in KEYS)
        _, signal, stamp, sid = signature
        key = "/".join(signature)
        require(phase in ("signal", "close") and signal in ranges and sid in known[signal], key, "Неверное назначение или ключ выпуска")
        require((stamp == signal if phase == "signal" else stamp in ranges[signal]) and signature not in result,
                key, "Дата вне назначения или повтор цены")
        values = tuple(row[field] for field in MODES.values())
        if row["status"] == "UNKNOWN":
            require(all(value == "" for value in values), key, "UNKNOWN содержит значение цены")
            cents = (None,) * len(MODES)
        else:
            require(row["status"] == "OK", key, "Неверный статус обычной цены")
            cents = tuple(integer(value, key) for value in values)
            require(all(value > 0 for value in cents), key, "Цена должна быть строго положительной")
        result[signature] = cents
    return result


def price_keys(window, sid, through=None):
    return [("signal" if stamp == window.signal else "close", window.signal, stamp, sid)
            for stamp in (window.signal, *window.closes) if through is None or stamp <= through]


def points_for(keys, prices, mode):
    return [{"date": key[2], "cents": prices[key][mode] if key in prices else None} for key in keys]


def check_stitches(windows, prices):
    result = []
    for before, after in zip(windows, windows[1:]):
        boundary = after.signal
        shared = sorted(set(before.active) & set(after.active))
        available = 0
        for sid in shared:
            left = prices.get(("close", before.signal, boundary, sid))
            right = prices.get(("signal", boundary, boundary, sid))
            if left and right and left[0] is not None and right[0] is not None:
                require(left == right, f"stitch/{boundary}/{sid}", "Оценка и сигнальная цена различаются на стыке")
                available += 1
        result.append({"date": boundary, "previous_signal": before.signal, "new_signal": after.signal,
                       "shared_active_keys": len(shared), "same_known_prices": available,
                       "unknown_pairs": len(shared) - available, "incoming_transitions": 1})
    return result


def compute_chain(points):
    answer = adapter.process({"op": "windows", "points": points})
    if answer["status"] != "OK":
        return answer, {}
    x = [point["cents"] for point in points]
    daily = prod(Fraction(curr, prior) for prior, curr in zip(x, x[1:]))
    gross = Fraction(answer["gross"])
    first = Fraction(x[1], x[0])
    remainder = Fraction(x[-1], x[1])
    require(daily == gross == first * remainder, "chain", "Произведение переходов расходится с конечным отношением")
    minimum = min(range(1, len(x)), key=x.__getitem__)
    post_first = adapter.process({"op": "windows", "points": points[1:]})["drawdown"] if len(points) > 2 else "0"
    peak, trough = (next(point["cents"] for point in points if point["date"] == answer[field])
                    for field in ("peak", "trough"))
    recovery = answer["recovery"]
    followup_end = recovery or points[-1]["date"]
    return answer, {
        "signal_cents": x[0], "first_cents": x[1], "last_cents": x[-1], "daily_product": str(daily),
        "first_gross": str(first), "remaining_gross": str(remainder),
        "min_close_date": points[minimum]["date"], "min_close_cents": x[minimum],
        "min_close_from_signal": str(Fraction(x[minimum], x[0])),
        "min_close_from_first": str(Fraction(x[minimum], x[1])), "post_first_drawdown": post_first,
        "peak_cents": peak, "trough_cents": trough,
        "recovery_status": ("NO_DRAWDOWN" if answer["drawdown"] == "0" else "RECOVERED" if recovery else "RIGHT_CENSORED"),
        "recovery_followup_end": followup_end if answer["drawdown"] != "0" else "",
        "followup_days_after_trough": ((date.fromisoformat(followup_end) - date.fromisoformat(answer["trough"])).days
                                      if answer["drawdown"] != "0" else ""),
    }


def all_chains(windows, prices):
    chains, gaps = [], []
    for window in windows:
        for sid in sorted(window.active):
            keys = price_keys(window, sid)
            for i, regime in enumerate(MODES):
                points = points_for(keys, prices, i)
                answer, metrics = compute_chain(points)
                key = f"{window.signal}/{sid}/{regime}"
                require(answer["status"] in ("OK", "UNKNOWN"), key, answer.get("reason", "Ценовая цепь нарушена"))
                identity = {"signal": window.signal, "security_id": sid, "regime": regime,
                            "first_close": window.closes[0], "last_close": window.closes[-1],
                            "expected_marks": len(points), "status": answer["status"]}
                chains.append({**identity, **answer, **metrics})
                if answer["status"] == "UNKNOWN":
                    missing = [(key, "SOURCE_UNKNOWN" if key in prices else "MISSING_ROW")
                               for key, point in zip(keys, points, strict=True) if point["cents"] is None]
                    first, reason = missing[0]
                    gaps.append({**identity, "first_missing": first[2], "missing_phase": first[0],
                                 "gap_kind": reason, "last_prefix_date": answer["last_prefix_date"],
                                 "missing_marks": len(missing), "missing_dates": "|".join(key[2] for key, _ in missing)})
    return chains, gaps


def comparison_rows(windows, chains):
    by_key = defaultdict(dict)
    for row in chains:
        by_key[row["signal"], row["security_id"]][row["regime"]] = row
    complete = {key: modes for key, modes in by_key.items()
                if modes.keys() == MODES.keys() and all(row["status"] == "OK" for row in modes.values())}
    result, qualifying = [], []
    for window in windows:
        keys = [(window.signal, sid) for sid in sorted(window.active) if (window.signal, sid) in complete]
        for regime in MODES:
            samples = [complete[key][regime] for key in keys]
            positive = [row for row in samples if Fraction(row["gross"]) > 1]
            both = [row for row in positive if Fraction(row["drawdown"]) > THRESHOLD]
            qualifying.extend(both)
            result.append({
                "signal": window.signal, "last_close": window.closes[-1], "regime": regime,
                "active_keys": len(window.active), "common_complete_keys": len(samples),
                "positive_final": len(positive),
                "full_drawdown_gt_5pct": sum(Fraction(row["drawdown"]) > THRESHOLD for row in samples),
                "positive_final_and_drawdown_gt_5pct": len(both),
                "joint_share_in_common": str(Fraction(len(both), len(samples))) if samples else "UNKNOWN",
                "positive_final_and_first_loss_gt_5pct": sum(1 - Fraction(row["first_gross"]) > THRESHOLD for row in positive),
                "positive_final_and_post_first_drawdown_gt_5pct": sum(Fraction(row["post_first_drawdown"]) > THRESHOLD for row in positive),
                "positive_final_and_min_from_first_loss_gt_5pct": sum(1 - Fraction(row["min_close_from_first"]) > THRESHOLD for row in positive),
            })
    example = max(qualifying, key=lambda row: Fraction(row["drawdown"]), default=None)
    return result, example


def write_csv(path, rows, fields=None):
    columns = fields or list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as file:
        if columns:
            writer = csv.DictWriter(file, columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def short_control(windows, prices):
    result = []
    with TemporaryDirectory() as temp:
        path = Path(temp) / "prefix.csv"
        for window in windows[:2]:
            for through in (window.signal, window.closes[0]):
                current = Window(window.signal, tuple(day for day in window.closes if day <= through), window.active)
                keys_by_issue = {sid: price_keys(current, sid, through) for sid in sorted(window.active)}
                projected = []
                for keys in keys_by_issue.values():
                    for key in keys:
                        if key in prices:
                            values = prices[key]
                            projected.append({**dict(zip(KEYS, key)), "status": "OK" if values[0] is not None else "UNKNOWN",
                                              **dict(zip(MODES.values(), values))})
                write_csv(path, projected, (*KEYS, "status", *MODES.values()))
                physical = index_prices(read_csv(path.read_bytes(), "prefix"), [current], {window.signal: set(window.active)})
                for sid, keys in keys_by_issue.items():
                    next_key = price_keys(window, sid)[len(keys)]
                    amended = ChainMap({next_key: (123_456_789,) * len(MODES)}, prices)
                    for i, regime in enumerate(MODES):
                        points = points_for(keys, physical, i)
                        tag = f"prefix/{window.signal}/{sid}/{through}/{regime}"
                        require(points == points_for(keys, prices, i) == points_for(keys, amended, i),
                                tag, "Изменение исключенной цены меняет префикс")
                        if len(points) == 1:
                            answer = {"status": "OK" if points[0]["cents"] is not None else "UNKNOWN"}
                        else:
                            answer = adapter.process({"op": "windows", "points": points})
                            require(answer["status"] in ("OK", "UNKNOWN"), tag, answer.get("reason", "Ошибка причинного среза"))
                        result.append({
                            "signal": window.signal, "security_id": sid, "regime": regime, "through": through,
                            "kind": "signal_only" if len(points) == 1 else "first_transition",
                            "marks": len(points), "status": answer["status"], "last_visible_cents": points[-1]["cents"],
                            "gross": answer.get("gross", ""), "same_under_next_price_change": 1,
                        })
    return result


def percent(ratio):
    value = Fraction(ratio) * 100
    return format(Decimal(value.numerator) / Decimal(value.denominator), ".2f").replace(".", ",")


def usd(cents):
    return format(Decimal(cents) / 100, ".2f").replace(".", ",")


def chapter(chains, gaps, rows, example, stitches, prefixes):
    counts = defaultdict(Counter)
    columns = ("common_complete_keys", "positive_final", "positive_final_and_drawdown_gt_5pct",
               "positive_final_and_first_loss_gt_5pct", "positive_final_and_post_first_drawdown_gt_5pct")
    for row in rows:
        for field in columns:
            counts[row["regime"]][field] += row[field]
    comparison = [
        "| Шкала | Полные ключи | Положительный итог | Положительный итог при просадке >5% | Положительный итог после потери >5% на первом переходе | Положительный итог при просадке >5% после первого закрытия |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in MODES:
        c = counts[name]
        n = c["common_complete_keys"]
        joint = c["positive_final_and_drawdown_gt_5pct"]
        share = percent(Fraction(joint, n)) + "%" if n else "UNKNOWN"
        comparison.append(f"| {'Исходная' if name == 'source' else name} | {n} | {c['positive_final']} | {joint} ({share}) "
                          f"| {c['positive_final_and_first_loss_gt_5pct']} "
                          f"| {c['positive_final_and_post_first_drawdown_gt_5pct']} |")
    table = "\n".join(comparison)
    complete_count = sum(row["status"] == "OK" for row in chains)
    censored = sum(row.get("recovery_status") == "RIGHT_CENSORED" for row in chains)
    distinct_gaps = {(row["signal"], row["security_id"]) for row in gaps}
    contiguous = sum(row["same_known_prices"] for row in stitches)
    paragraphs = ""
    if example is not None:
        r = example
        terminal = percent(Fraction(r["gross"]) - 1)
        first = percent(Fraction(r["first_gross"]) - 1)
        depth = percent(r["drawdown"])
        baseline = percent(Fraction(r["min_close_from_first"]) - 1)
        recovery = (f"Пик восстановлен {r['recovery']}" if r["recovery"] else
                    f"Восстановление к {r['last_close']} цензурировано")
        paragraphs = (
            f"Наибольшая просадка среди положительных итогов наблюдается у {r['security_id']} в режиме {r['regime']} "
            f"в окне с {r['signal']} по {r['last_close']}. Первый переход составил {first}% "
            f"с {usd(r['signal_cents'])} до {usd(r['first_cents'])} USD, минимум закрытий относительно первой цены составил "
            f"{baseline}%. Максимальное снижение составило {depth}% от пика {usd(r['peak_cents'])} USD {r['peak']} до "
            f"{usd(r['trough_cents'])} USD {r['trough']}. {recovery}. "
            f"Изменение цены к концу окна составило {terminal}%. Конечная цена скрывает снижение после внутримесячного пика"
        )
    return rf"""# Дневные ценовые цепи США и просадки внутри окна

Для каждого из 12 окон использованы 16 активных на сигнале выпусков. Цепь начинается с сигнальной отметки и включает все закрытия своего окна. В совокупности окна покрывают 252 перехода. На 11 стыках закрытие старого окна и сигнал нового имеют одну физическую дату. У {contiguous} общих активных ключей с известными ценами обе отметки совпали во всех шкалах. Переход учитывается только в окне, в котором он заканчивается [стыки](stitches.csv)

Для полной цепи цен $P_0,\dots,P_T$ проверено точное равенство $\prod_{{t=1}}^T P_t/P_{{t-1}}=(P_1/P_0)(P_T/P_1)=P_T/P_0$. Минимум закрытий измерен отдельно от первой цены $P_1$ и сигнальной цены $P_0$. Максимальная просадка равна $\max_t(1-P_t/\max_{{u\le t}}P_u)$. Восстановление - первое закрытие после выбранного дна с ценой не ниже его пика. За пределом окна восстановление неизвестно, в {censored} полных цепях оно цензурировано [цепи](windows.csv)

Сошлись {complete_count} из {len(chains)} цепей четырех шкал. У {len(distinct_gaps)} ключей выпуска и окна префикс остановился на исходном пропуске. Расчет использует фазы сигнала и закрытия, граница UNKNOWN сохранена во всех шкалах. На первых двух сигналах и ближайших закрытиях {len(prefixes)} проверок на физически обрезанных файлах подтвердили один ответ при подмене исключенной следующей цены [пропуски](incomplete.csv) [префиксы](prefixes.csv)

## Положительный итог и снижение по пути

Знаменатель доли - общие полные ключи выпуска и окна во всех четырех шкалах. В таблице приведены суммы по окнам. Положительный итог означает $P_T>P_0$, порог просадки строго больше 5% [разбивка по окнам](by_window.csv)

{table}

{paragraphs}

Это свойства отдельных ценовых рядов в условных шкалах. Доходность портфеля, фактическое исполнение и годовой риск счета остаются UNKNOWN. Применение цен к счету NOT_GRANTED
"""


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_hashes(path, hashes):
    path.write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(hashes.items())), encoding="utf-8")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = {"base": BASE, "scope": "US_2020_M04_PRICES_01", "account_use": "NOT_GRANTED",
              "yearly_portfolio_risk": "UNKNOWN", "market_execution": "UNKNOWN"}
    try:
        data, hashes, meta = load_inputs(root)
        write_hashes(out / "inputs.sha256", hashes)
        status.update(price_base=meta["base"], price_admission=meta["admission"], prices_sha256=meta["sha256"]["prices.csv"])
        windows, known = build_windows(data["windows"], data["sessions"], data["universe"])
        prices = index_prices(data["prices"], windows, known)
        stitches = check_stitches(windows, prices)
        chains, gaps = all_chains(windows, prices)
        comparisons, example = comparison_rows(windows, chains)
        prefixes = short_control(windows, prices)
        for name, rows in (("windows", chains), ("incomplete", gaps), ("stitches", stitches),
                           ("by_window", comparisons), ("prefixes", prefixes)):
            write_csv(out / f"{name}.csv", rows)
        demonstration = {"op": "windows", "points": [
            {"date": "2030-01-02", "cents": 10_000},
            {"date": "2030-01-03", "cents": 11_000},
            {"date": "2030-01-04", "cents": 9_500},
            {"date": "2030-01-07", "cents": 11_000},
            {"date": "2030-01-08", "cents": 11_100},
        ]}
        write_json(out / "example.json", {"request": demonstration, "response": adapter.process(demonstration)})
        (out / "section.md").write_text(chapter(chains, gaps, comparisons, example, stitches, prefixes), encoding="utf-8")
        status.update(
            status="OK", windows=len(windows), transitions=sum(len(window.closes) for window in windows),
            chain_statuses=Counter(row["status"] for row in chains),
            full_keys_used_in_comparison={mode: sum(r["common_complete_keys"] for r in comparisons if r["regime"] == mode)
                                          for mode in MODES},
            thesis_counts={mode: sum(r["positive_final_and_drawdown_gt_5pct"] for r in comparisons if r["regime"] == mode)
                           for mode in MODES},
            censored_chains=sum(row.get("recovery_status") == "RIGHT_CENSORED" for row in chains),
            causal_checks=len(prefixes),
        )
    except Refusal as error:
        status.update(error.response)
        (out / "section.md").write_text(f"# Дневные цепи R72\n\n{status['status']} {status['reason']}\n", encoding="utf-8")
    write_json(out / "status.json", status)
    write_hashes(out / "output.sha256", {path.name: sha256(path.read_bytes()).hexdigest() for path in out.iterdir()})
    return status


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    summary = run(Path(sys.argv[1]), Path(sys.argv[2]))
    print(summary["status"], "PRICE_CHAINS_ONLY", "ACCOUNT_USE_NOT_GRANTED")
    sys.exit(0 if summary["status"] == "OK" else 1)
