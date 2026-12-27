"""Арифметическое разложение логарифмического роста сохраненных портфелей"""
from decimal import Decimal as D, localcontext
from pathlib import Path
import csv
import sys
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
MONTHS = ["Январь","Февраль","Март","Апрель"]
COLORS = dict(B="#00695c",H="#ab4b13",M="#324c82")


def fmt(v, n=2):
    return f"{v:,.{n}f}".replace(","," ").replace(".",",").replace("-","−")


def measurements(rows):
    dates = sorted({r["date"] for r in rows})
    nav = {m:[int(r["nav"]) for r in rows if r["model"]==m] for m in "HBM"}
    assert len(dates)==84 and all([r["date"] for r in rows if r["model"]==m]==dates
                                and nav[m][0]==100_000_000_000 for m in nav)
    end = [i for i,d in enumerate(dates) if i+1==len(dates) or d[:7]!=dates[i+1][:7]]
    assert end==[0,21,40,62,83]
    totals = []
    with localcontext() as ctx:
        ctx.prec = 48
        for start,stop in [*zip(end,end[1:]),(0,83)]:
            gains = {m:(D(series[stop])/series[start]).ln()*10_000 for m,series in nav.items()}
            interval = {"start":dates[start],"end":dates[stop],"transitions":stop-start,**gains}
            for a,b in ("BH","HM","BM"):
                interval[a+"-"+b] = gains[a]-gains[b]
            keys = ("price","earned","fee")
            gaps = {k:sum((1 if r["model"]=="B" else -1)*int(r[k]) for r in rows
                           if r["model"] in "BM" and dates[start]<r["date"]<=dates[stop]) for k in keys}
            gap = nav["B"][stop]-nav["M"][stop]-nav["B"][start]+nav["M"][start]
            assert gap==gaps["price"]+gaps["earned"]-gaps["fee"]
            totals.append(dict(interval,**{"BM_"+k+"_micro":v for k,v in gaps.items()},BM_net_micro=gap))
        for name in ("B","H","M","B-H","H-M","B-M"):
            assert abs(sum(r[name] for r in totals[:-1])-totals[-1][name])<D("1e-40")
    return nav,totals


def graph(nav,totals):
    root = ET.Element("svg",xmlns="http://www.w3.org/2000/svg",width="1100",height="630",
                      viewBox="0 0 1100 630",role="img")
    def put(tag,**attrs):
        return ET.SubElement(root,tag,{k.replace("_","-"):str(v) for k,v in attrs.items()})
    def label(x,y,msg,size=17,fill="#183145",anchor="start",weight=400):
        put("text",x=x,y=y,font_family="Arial, sans-serif",font_size=size,font_weight=weight,
            text_anchor=anchor,fill=fill).text=msg
    def line(x,y,x1,y1,color="#d7e1e4",w=1):
        put("line",x1=x,y1=y,x2=x1,y2=y1,stroke=color,stroke_width=w)
    put("title").text = "Разность роста B и M была положительной в феврале и апреле"
    put("desc").text = "Слева приведена стоимость трех портфелей на закрытиях, справа вклад каждого месяца в разность логарифмического роста B и M"
    put("rect",width=1100,height=630,fill="white")
    label(36,38,"США    /    31 декабря 2019 - 30 апреля 2020    /    83 торговые сессии",16,"#526578")
    label(36,86,"Два месяца определили разницу в росте",34,weight=700)
    label(36,141,"Стоимость портфеля, тыс. USD",21,weight=700)
    label(760,141,"Вклад в B минус M, б.п.",21,weight=700)
    x = lambda i:84+6.32*i
    y = lambda n:480-(n-90)*12.6
    for level in (90,95,100,105,110):
        line(84,y(level),x(83),y(level),"#a3b2bb" if level==100 else "#d7e1e4",1.5)
        label(68,y(level)+6,str(level),16,"#526578","end")
    for j,k in zip((0,21,40,62,83),("31 дек","31 янв","28 фев","31 мар","30 апр")):
        line(x(j),480,x(j),488,"#526578")
        label(x(j),512,k,16,"#526578","middle")
    for m in "MBH":
        points = " ".join(f"{x(i):.2f},{y(n/1e9):.2f}" for i,n in enumerate(nav[m]))
        put("polyline",points=points,stroke=COLORS[m],stroke_width=3.0 if m!="M" else 3.6,
            stroke_dasharray="6 4" if m=="H" else "none",stroke_linejoin="round",fill="none")
        last = nav[m][-1]/1e9
        yy = y(last)+{"H":17,"M":-16,"B":0}[m]
        line(x(83),y(last),x(83)+13,yy,COLORS[m],1.6)
        label(x(83)+17,yy+5,m+"  "+fmt(last),16,COLORS[m],weight=700)
    line(728,117,728,515)
    for i,rec in enumerate(totals[:-1]):
        d = float(rec["B-M"])
        yy = 200+i*68
        label(760,yy,MONTHS[i])
        label(1058,yy,("+" if d>0 else "")+fmt(d),18,anchor="end",weight=700)
        put("rect",x=min(805,805+d*.75),y=yy+12,width=abs(d)*.75,height=14,
            fill=COLORS["B" if d>0 else "H"])
        line(805,yy+7,805,yy+31,"#526578",1.5)
    line(760,453,1058,453)
    label(760,489,"Всего",20,weight=700)
    label(1058,489,"+"+fmt(totals[-1]["B-M"]),23,COLORS["B"],"end",700)
    line(36,536,1060,536)
    label(36,570,"H - Келли с историей",18,COLORS["H"],weight=700)
    label(332,570,"B - Келли с бустингом",18,COLORS["B"],weight=700)
    label(675,570,"M - Марковиц с историей",18,COLORS["M"],weight=700)
    label(36,604,"Условные сделки по цене закрытия, комиссия 3 б.п. Расчет прерван до пятого решения",16,"#526578")
    ET.indent(root)
    return ET.tostring(root,encoding="utf-8")+b"\n"


def write(out):
    with (HERE/"fixed/daily.csv").open(newline="",encoding="utf-8") as stream:
        nav,totals = measurements(list(csv.DictReader(stream)))
    out.mkdir()
    with (out/"months.csv").open("x",encoding="utf-8",newline="") as stream:
        table = csv.DictWriter(stream,fieldnames=totals[0].keys(),lineterminator="\n")
        table.writeheader()
        for row in totals:
            table.writerow({k:f"{v:.12f}" if isinstance(v,D) else v for k,v in row.items()})
    (out/"months.svg").write_bytes(graph(nav,totals))


if __name__=="__main__":
    write(Path(sys.argv[1]))
