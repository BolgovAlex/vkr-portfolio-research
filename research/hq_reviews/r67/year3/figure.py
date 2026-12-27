"""Динамика капитала и помесячная разность логарифмического роста из проверенного журнала"""
from pathlib import Path
from decimal import Decimal
import json
import sys


def figure(data):
    assert data["status"]=="OK" and data["last_common"]=="2020-12-30"
    books=data["accounts"]
    records={m:books[m]["daily"] for m in "HBM"}
    dates=[d["date"] for d in records["H"]]
    assert len(dates)==253 and all([d["date"] for d in rows]==dates for rows in records.values())
    vals={m:[row["nav_micro"]/1e9 for row in rows] for m,rows in records.items()}
    terms=data["pairs"]["B-M"]["windows"]
    assert len(terms)==12
    bars=[float(w["log_growth_gap_bp"]) for w in terms]
    total=Decimal(data["pairs"]["B-M"]["log_growth_gap_bp"])
    assert abs(sum(Decimal(w["log_growth_gap_bp"]) for w in terms)-total)<Decimal("1e-16")
    ink="#183044"
    gray="#455c6e"
    grid="#dbe4ea"
    colors={"H":"#4f5baf","B":"#006c59","M":"#b44b12"}
    out=['<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="826" viewBox="0 0 1200 826" role="img" aria-labelledby="t d">',
         '<title id="t">Три модельных счета США за 2020 год</title>',
         '<desc id="d">Капитал после расходов на закрытии каждой сессии, внизу разность месячного логарифмического роста бустинга и Марковица</desc>',
         '<rect width="1200" height="826" fill="#ffffff"/>',
         '<g font-family="Arial, Helvetica, sans-serif">']
    def text(x,y,s,size=19,color=ink,weight=400,anchor="start"):
        out.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" fill="{color}" font-weight="{weight}">{s}</text>')
    def line(x,y,x1,y1,color=grid,w=1):
        out.append(f'<path d="M{x:.1f} {y:.1f} L{x1:.1f} {y1:.1f}" fill="none" stroke="{color}" stroke-width="{w}"/>')
    text(32,44,"Три счета с одинаковым начальным капиталом",31,ink,700)
    text(32,78,"США, с 31 декабря 2019 до 30 декабря 2020 года. На закрытии после затрат, тыс. USD",21,gray)
    for m,x,name in (("H",87,"H   Келли, история"),("B",405,"B   Келли, бустинг"),("M",741,"M   Марковиц")):
        line(x,114,x+38,114,colors[m],4)
        text(x+50,121,name,20,colors[m],700)
    low=int(min(min(v) for v in vals.values())//5)*5
    high=int(max(max(v) for v in vals.values())//5+1)*5
    left,right=88,1030
    def y(v):
        return 446-294*(v-low)/(high-low)
    def x(i):
        return left+(right-left)*i/252
    for level in range(low,high+1,5):
        line(left,y(level),right,y(level),"#8093a2" if level==100 else grid,1.8 if level==100 else 1)
        text(left-14,y(level)+6,str(level),17,gray,400,"end")
    for date,label in ((dates[0],"Старт"),(terms[2]["end"],"31 мар"),(terms[5]["end"],"30 июн"),
                       (terms[8]["end"],"30 сен"),(dates[-1],"30 дек")):
        t=x(dates.index(date))
        line(t,152,t,446)
        text(t,474,label,17,gray,400,"middle")
    for m in "MHB":
        points=" ".join(f"{x(i):.1f},{y(v):.1f}" for i,v in enumerate(vals[m]))
        out.append(f'<polyline points="{points}" stroke="{colors[m]}" fill="none" stroke-width="2.6" stroke-linejoin="round"/>')
    last=122
    for m in sorted(vals,key=lambda k:-vals[k][-1]):
        t=vals[m][-1]
        here=max(last+29,y(t))
        line(right,y(t),right+20,here,colors[m],1.7)
        text(right+26,here+6,m+f"  {t:.2f}".replace(".",","),19,colors[m],700)
        last=here
    text(32,526,"Вклад каждого месяца в разность логарифмического роста B и M",25,ink,700)
    text(32,558,"Базисные пункты. Выше нуля рост B больше, ниже нуля рост M больше",19,gray)
    text(1164,558,("Итог  "+f"{total:+.2f}").replace(".",",").replace("-","−"),21,ink,700,"end")
    top,bottom=max(0,max(bars)),min(0,min(bars))
    def bar(v):
        return 735-132*(v-bottom)/(top-bottom)
    line(38,bar(0),1164,bar(0),"#698293",1.6)
    for i,(delta,month) in enumerate(zip(bars,"Янв Фев Мар Апр Май Июн Июл Авг Сен Окт Ноя Дек".split(),strict=True)):
        b=84+94*i
        color=colors["B" if delta>0 else "M"]
        line(b,bar(0),b,bar(delta),color,45)
        text(b,bar(delta)+(-9 if delta>=0 else 21),f"{delta:+.1f}".replace(".",",").replace("-","−"),17,color,700,"middle")
        text(b,780,month,17,ink,400,"middle")
    text(32,813,"Условная модель разработки PLAN_CLOSE_3. Комиссия 3 б.п. на сторону. Сумма за год рассчитана до округления",16,gray)
    return "\n".join(out+["</g>","</svg>",""])


if __name__=="__main__":
    print(figure(json.loads(Path(sys.argv[1]).read_bytes())),end="")
