"""Сопоставление месячного эффекта, годового оборота и просадки"""
from csv import DictReader
from decimal import Decimal
from html import escape
from pathlib import Path
import sys


def number(raw):
    return format(Decimal(raw),"+.2f").replace("-", "−").replace(".",",")


def panel(path):
    with path.open(newline="", encoding="utf-8") as f:
        rows = [r for r in DictReader(f) if r["calendar"]=="execution_11"]
    if [r["pair"] for r in rows] != ["B-M","B-H","H-M"]:
        raise ValueError("pairs")
    ink,muted,teal,red,rule = "#142f41","#4b6372","#00675f","#a13b20","#cbd8de"
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="570" viewBox="0 0 1160 570" role="img" aria-labelledby="title description">',
           '<title id="title">Парный результат и ограничения при комиссии 3 базисных пункта</title>',
           '<desc id="description">Все интервалы содержат ноль. Оборот бустинга превышает допустимую разницу с Марковицем. В таблице приведены оценки и интервалы.</desc>',
           '<rect width="1160" height="570" fill="#ffffff"/>',
           '<g font-family="Arial, Helvetica, sans-serif">']
    def label(x,y,txt,size=18,color=ink,weight=400,anchor="start"):
        out.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-weight="{weight}" font-size="{size}" fill="{color}">{escape(txt)}</text>')
    def line(x,y,x1,y1,color=rule,width=1):
        out.append(f'<line x1="{x}" x2="{x1}" y1="{y}" y2="{y1}" stroke="{color}" stroke-width="{width}"/>')
    def axis(raw):
        x = float(raw)
        if not -80<=x<=120:
            raise ValueError(raw)
        return round(140+(x+80)*2.1,3)
    label(32,44,"Разность роста и ограничения портфеля",29,ink,700)
    label(32,78,"США, 31.12.2019-30.12.2020. Условные счета, комиссия 3 б.п. на сторону",19,muted)
    line(32,98,1128,98)
    label(32,132,"Пара",17,muted,700)
    label(140,132,"Средний логарифмический рост, б.п.",18,ink,700)
    label(600,132,"Оценка и интервал",17,ink,700)
    label(903,132,"Оборот",18,ink,700,"middle")
    label(1060,132,"Просадка",18,ink,700,"middle")
    label(903,160,"до +25 п.п.",16,muted,400,"middle")
    label(1060,160,"до +5 п.п.",16,muted,400,"middle")
    for x in (-80,-40,0,40,80,120):
        label(axis(x),163,str(x).replace("-","−"),16,muted,400,"middle")
        line(axis(x),176,axis(x),419,ink if not x else rule,1.6 if not x else 1)
    for n,r in enumerate(rows):
        y = 216+n*81
        line(32,y-40,1128,y-40)
        left,right,mean = [axis(r[k]) for k in ("low_bp","high_bp","mean_bp")]
        label(32,y+7,r["pair"].replace("-"," − "),22,ink,700)
        line(left,y,right,y,teal,4)
        for x in (left,right):
            line(x,y-9,x,y+9,teal,2.4)
        out.append(f'<circle cx="{mean}" cy="{y}" r="6" fill="{ink}"/>')
        label(600,y-2,number(r["mean_bp"]),22,ink,700)
        label(600,y+21,f'от {number(r["low_bp"])} до {number(r["high_bp"])}',16,muted)
        for x,key in ((903,"turnover"),(1060,"drawdown")):
            good = r[key]=="PASS"
            label(x,y,number(r[key+"_gap_pp"]),22,teal if good else red,700,"middle")
            label(x,y+21,"в пределах" if good else "выше допуска",15,teal if good else red,400,"middle")
    line(32,419,1128,419)
    label(32,455,"B - Келли с бустингом, H - Келли с историческим прогнозом, M - Марковиц",18,ink,700)
    label(32,490,"Из первого показателя вычтен второй. Эффект относится к 11 полным интервалам между исполнениями.",17,muted)
    label(32,516,"Точка - среднее, отрезок - 95%-й интервал кругового бутстрэпа с блоком 6 месяцев. Порог эффекта +4,16 б.п.",17,muted)
    label(32,542,"Оборот и максимальная просадка оценены за весь год. Основное сравнение B − M, остальные пары поясняют его.",17,muted)
    return "\n".join(out+["</g>","</svg>",""])


if __name__=="__main__":
    print(panel(Path(sys.argv[1])),end="")
