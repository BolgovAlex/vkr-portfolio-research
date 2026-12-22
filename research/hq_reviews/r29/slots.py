"""Расписание для проверки связей без запуска поиска"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from transfer import R, F, BOOK, rows, index, emit, require


def plan():
    periods = rows(R/"inputs/windows.csv")
    forecasts = index(rows(F/"results/astra/output/intake.csv"), BOOK)
    require(len(periods) == 12 and len(forecasts) == 36 and sum(int(p["sessions"]) for p in periods) == 252,
            "calendar")
    out = []
    for path in ("nominal","zero"):
        last = {}
        for i,p in enumerate(periods):
            t = p["signal"]
            require((t == periods[i-1]["end"] if i else t == "2019-12-31") and
                    t < p["execution"] <= p["end"] <= "2020-12-30", t)
            for m in "HBM":
                r = forecasts[m,t]
                require(r["execution"] == p["execution"] and r["forecast_status"] == "PASS", t,m)
                slot = len(out) + 1
                out.append(dict(slot=slot,path=path,model=m,signal=t,execution=p["execution"],
                                end=p["end"],sessions=p["sessions"],method=r["method"],
                                previous_slot=last.get(m,""),forecast_sha256=r["forecast_sha256"],
                                representations=4,authorization="NOT_GRANTED"))
                last[m] = slot
    require(out[-1]["end"] == "2020-12-30" and len(out) == 72, "plan")
    return out


if __name__ == "__main__":
    emit(Path(sys.argv[1])/"slots.csv",plan())
    print("PLAN 72 slots, zero execution budget in R29")
