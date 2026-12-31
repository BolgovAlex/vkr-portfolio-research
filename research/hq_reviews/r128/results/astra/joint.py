"""Сценарии восстановления одних и тех же пропусков на всем календаре"""

from collections import Counter

from r128.results.astra import measures as m


def joint_repair(tables):
    """Единственное назначение знака каждому пропуску во всех перекрывающихся окнах"""
    def focused(name):
        return [r for r in tables[name] if r["series"] == "consensus" and r["screen"] == "full_id"]

    months, windows, limits = map(focused, ("months", "windows", "recovery"))
    # Для окон, где возможно только направление вниз, весь их приоритетный
    # остаток считаем неположительным. Вне их объединения - положительным
    negative_intervals = set()
    for i, r in enumerate(limits):
        if r["status"] == "UNKNOWN" and r["priority_below_possible"] and not r["priority_above_possible"]:
            negative_intervals.update(range(i, i+60))
    nonpositive = [r["missing"] if i in negative_intervals and r["priority"] else 0
                   for i, r in enumerate(months)]
    rows = []
    for i, (w, r) in enumerate(zip(windows, limits, strict=True)):
        if w["asof"] != r["asof"] or w["start"] != months[i]["start"] or w["end"] != months[i+59]["end"]:
            raise ValueError("Разные окна при проверке свидетельства")
        down = sum(nonpositive[i:i+60])
        up = r["priority_available"] - down
        if not 0 <= up <= r["priority_available"] <= r["available"]:
            raise ValueError("Нарушена область восстановления")
        def result(pos, nonpos):
            return m.Sample(w["positive"]+pos, w["zero"], w["negative"]+nonpos,
                            w["missing"]-pos-nonpos, w["conflict"]).status
        rows.append(dict(asof=w["asof"], before=w["status"], priority_up=up, priority_down=down,
                         priority_bound=int(bool(r["priority_above_possible"] or r["priority_below_possible"])),
                         priority_witness=result(up, down),
                         all_missing_positive=result(w["missing"], 0),
                         all_missing_nonpositive=result(0, w["missing"])))
    stats = dict(priority_upper=sum(x["priority_bound"] for x in rows),
                 priority_strict=sum(x["priority_witness"] in ("ABOVE", "BELOW") for x in rows),
                 priority_nonpositive=sum(nonpositive),
                 priority_positive=sum(x["missing"] for x in months if x["priority"])-sum(nonpositive),
                 all_positive=dict(Counter(x["all_missing_positive"] for x in rows)),
                 all_nonpositive=dict(Counter(x["all_missing_nonpositive"] for x in rows)))
    return rows, stats
