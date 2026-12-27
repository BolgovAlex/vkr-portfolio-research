"""Сборка 504 статических запросов и проверка их границ."""

from collections import defaultdict
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from adapter import LEGACY, LEGACY_SHA, SYNTHETIC_IDS
from feed import select
from prefix import CALENDARS


BASE = "research/hq_reviews/r83"
SOURCE = "3ef03c929f25bba6b6d9b71f33d5ae7b8db5fbd5"
MANIFEST = f"{BASE}/sol_2.sha256"
MANIFEST_SHA = "076129aec1715efe7dbe6b6415155df9eec30796f94dee782c45a33bfe11da98"
CALENDAR = "research/hq_reviews/r82/shared/calendar.csv"
SCHEDULE = "research/hq_reviews/r82/shared/schedule.csv"
YEARS = ("2019", "2021")


class Failed(ValueError):
    def __init__(self, status, key, reason, scope):
        super().__init__(f"{status} {key}: {reason}")
        self.issue = {"status": status, "key": key, "reason": reason, "scope": scope}


def check(condition, key, reason, scope="static feed"):
    if not condition:
        raise Failed("STOP", key, reason, scope)


def load(root, verified):
    def read(path):
        try:
            return (root / path).read_bytes()
        except FileNotFoundError as ex:
            raise Failed("UNKNOWN", path, "Закрепленный файл отсутствует", "input provenance") from ex

    raw = read(MANIFEST)
    check(sha256(raw).hexdigest() == MANIFEST_SHA, MANIFEST, "Несовпадение SHA-256", "input provenance")
    verified[MANIFEST] = MANIFEST_SHA
    pins = {}
    for line in raw.decode("utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        check(relative not in pins, relative, "Повтор в описи", "input provenance")
        pins[relative] = digest

    def pinned(path):
        data = read(path)
        digest = sha256(data).hexdigest()
        check(digest == pins.get(path), path, "Несовпадение SHA-256", "input provenance")
        verified[path] = digest
        return data

    def table(path):
        return list(csv.DictReader(StringIO(pinned(path).decode("utf-8"))))

    check(sha256(pinned(LEGACY)).hexdigest() == LEGACY_SHA, LEGACY, "Дневной адаптер не совпадает с R82",
          "input provenance")
    days = table(CALENDAR)
    calendars = {year: [row for row in days if row["year"] == year] for year in YEARS}
    schedule = table(SCHEDULE)
    projections = {year: table(f"{BASE}/shared/keys_{year}.csv") for year in YEARS}
    fixtures = {year: json.loads(pinned(f"research/hq_reviews/r82/shared/synthetic_{year}.json")) for year in YEARS}
    for year, fixture in fixtures.items():
        ids = {security for day in fixture["sessions"].values() for security in day["ids"]}
        ids.update(security for signal in fixture["signals"].values() for security in signal["active"])
        check(fixture["label"] == "SYNTHETIC" and ids == SYNTHETIC_IDS, year,
              "Пространство вымышленных ключей расходится с R82", "synthetic input")
    return calendars, schedule, projections


def digest(value):
    canonical = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return sha256(canonical.encode("utf-8")).hexdigest()


def roster(rows):
    return [r["security_id"] for r in sorted((r for r in rows if r["ordinal"]), key=lambda r: int(r["ordinal"]))]


def index_rows(rows):
    by_key = defaultdict(list)
    for row in rows:
        by_key[row["year"], row["signal"], row["date"]].append(row)
    return dict(by_key)


def request(window, day, by_key):
    year, signal = window["year"], window["signal"]
    first = window["next_session"]
    active = roster(by_key.get((year, signal, first), []))
    return {"year": year, "signal": signal, "date": day, "active": active, "schedule": window,
            "rows": by_key.get((year, signal, day), [])}


def require_response(query):
    response = select(query)
    if response["status"] != "OK":
        issue = response["issues"][0]
        raise Failed("STOP", issue["key"], issue["reason"], "static feed")
    return response


def physical_prefix(rows, cutoff):
    with TemporaryDirectory(prefix="r83-static-prefix.") as temp:
        path = Path(temp) / "key_prefix.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(row for row in rows if row["date"] <= cutoff)
        with path.open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))


def boundary_changes(windows, requests):
    records = []
    for old, new in zip(windows, windows[1:]):
        if old["year"] != new["year"]:
            continue
        year, boundary = old["year"], old["end"]
        check(boundary == new["signal"], (year, boundary), "Смежные окна не сходятся на сигнале")
        earlier = requests[year, old["signal"], boundary]
        later = requests[year, new["signal"], new["next_session"]]
        before, after = earlier["active"], later["active"]
        old_keys, new_keys = set(before), set(after)
        earlier_ids = {row["security_id"] for row in earlier["rows"]}
        later_ids = {row["security_id"] for row in later["rows"]}
        check(earlier_ids <= later_ids, (year, boundary), "Накопленный список потерял прежние ключи")
        wrong = select(earlier | {"active": after})
        check(wrong["status"] == ("STOP" if before != after else "OK"),
              (year, boundary), "Подмена состава не выявлена")
        stale = select(later | {"signal": old["signal"], "schedule": old})
        check(stale["status"] == "STOP" and "payload" not in stale,
              (year, new["next_session"]), "Устаревший ключ прошел проверку")
        records.append({
            "year": year, "old_signal": old["signal"], "closing_date": boundary, "new_signal": new["signal"],
            "first_new_day": new["next_session"], "replaced": new["replaced"],
            "ordered_active_changed": before != after, "membership_changed": old_keys != new_keys,
            "removed_count": len(old_keys - new_keys), "added_count": len(new_keys - old_keys),
            "old_cumulative_keys": len(earlier_ids), "new_cumulative_keys": len(later_ids),
            "premature_cumulative_additions": len(later_ids - earlier_ids),
            "old_active_sha256": digest(before), "new_active_sha256": digest(after),
            "new_active_on_old_close": wrong["status"], "stale_window_on_new_day": stale["status"],
        })
    return records


def analyze(calendars, schedule, keys_by_year):
    slices, prefix_checks, windows, requests = [], [], [], {}
    total_rows = {}
    for year in YEARS:
        calendar = calendars[year]
        trading = tuple(row["date"] for row in calendar if row["trading"] == "1")
        signals = tuple(row["date"] for row in calendar if row["signal"] == "1")
        check(trading == CALENDARS[year] and len(trading) == 253, year, "Торговый календарь расходится")
        scopes = sorted((row for row in schedule if row["year"] == year), key=lambda row: int(row["slot"]))
        check(tuple(row["signal"] for row in scopes) == signals and len(scopes) == 12, year, "Не совпали 12 окон")
        keys = keys_by_year[year]
        full = index_rows(keys)
        cumulative, used = set(), set()
        for window in scopes:
            signal = window["signal"]
            days = [day for day in trading if signal < day <= window["end"]]
            check(days and days[0] == window["next_session"], (year, signal), "Не совпала первая сессия окна")
            first = request(window, days[0], full)
            cumulative.update(first["active"])
            for when in days:
                query = request(window, when, full)
                result = require_response(query)
                key = (year, signal, when)
                check(key not in requests and set(result["payload"]["ids"]) == cumulative,
                      key, "Дубль даты или перечень вне накопленного состава")
                requests[key] = query
                used.add(key)
                slices.append({
                    "year": year, "signal": signal, "date": when, "stream": "keys",
                    "active_sha256": digest(result["active"]), "payload_sha256": digest(result["payload"]),
                })

            for edge, when in (("first_session", days[0]), ("last_close", days[-1])):
                filtered = physical_prefix(keys, when)
                prefix = request(window, when, index_rows(filtered))
                baseline = require_response(requests[year, signal, when])
                isolated = require_response(prefix)
                check(baseline == isolated, (year, signal, when), "Будущие данные меняют выдачу")
                prefix_checks.append({
                    "year": year, "signal": signal, "date": when, "boundary": edge,
                    "future_rows_removed": len(keys) - len(filtered), "payload_sha256": digest(isolated["payload"]),
                    "status": "OK",
                })
        check(used == set(full) and len(used) == 252, year, "Проекция не соответствует сетке переходов")
        windows.extend(scopes)
        total_rows[year] = len(keys)
    changes = boundary_changes(windows, requests)
    reverse = {}
    for key, query in reversed(tuple(requests.items())):
        result = require_response(query)
        reverse[key] = digest(result["active"]), digest(result["payload"])
    original = {
        (row["year"], row["signal"], row["date"]): (row["active_sha256"], row["payload_sha256"])
        for row in slices
    }
    check(original == reverse, "request order", "Результат зависит от порядка вызовов")
    correction = next(row for row in changes if row["new_signal"] == "2021-08-31")
    result = {
        "slices": len(slices), "keys_by_year": total_rows, "reordered_matches": len(reverse),
        "physical_prefix_matches": len(prefix_checks), "boundaries": len(changes),
        "changed_membership": sum(row["membership_changed"] for row in changes),
        "changed_ordered_roster": sum(row["ordered_active_changed"] for row in changes),
        "changed_cumulative_ids": sum(row["premature_cumulative_additions"] > 0 for row in changes),
        "august_2021_boundary": correction,
    }
    return result, {"slices.csv": slices, "feed_prefix_checks.csv": prefix_checks, "feed_changes.csv": changes}
