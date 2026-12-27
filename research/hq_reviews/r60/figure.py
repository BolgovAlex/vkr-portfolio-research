"""Рисунок для эмпирической главы, шкала времени по торговым сессиям"""
from decimal import Decimal as D
from xml.sax.saxutils import escape


def render(series):
    output = ['<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="720" viewBox="0 0 1080 720">',
              '<title>Портфели США, три решения в первом квартале 2020 года</title>',
              '<desc>Изменения стоимости трех счетов и парные разности накопленного логарифмического роста. '
              'Наименьшая потеря по итогам квартала у B, основная разница сформировалась в феврале</desc>',
              '<rect width="1080" height="720" fill="#ffffff"/>',
              '<g font-family="Arial, Helvetica, sans-serif">']
    add = output.append
    ink, gray = "#182B42", "#4C6174"
    color = {"H":"#235493","B":"#AB4315","M":"#087968","BH":"#783585","HM":"#006E8F"}
    dash = {"H":"", "M":"9 5", "B":"", "BH":"", "HM":"9 5"}
    ticks = {0:"31.12",10:"15.01",21:"31.01",30:"13.02",40:"28.02",50:"13.03",56:"23.03",62:"31.03"}
    data = {s[0]["model"]:[D(r["nav"]) for r in s] for s in series}
    def label(x,y,msg,size=17,anchor="start",fill=ink,weight=400):
        add(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
            f'fill="{fill}" font-weight="{weight}">{escape(str(msg))}</text>')
    def line(x,y,r,b,stroke,width=1,pattern=""):
        style = f' stroke-dasharray="{pattern}"' if pattern else ""
        add(f'<line x1="{x}" y1="{y}" x2="{r}" y2="{b}" stroke="{stroke}" stroke-width="{width}"{style}/>')
    def xpos(i):
        return round(86+936*i/62,2)
    def frame(lo,hi,levels,top,h):
        def ypos(val):
            return round(top+h*(hi-float(val))/(hi-lo),2)
        for n in levels:
            line(86,ypos(n),1022,ypos(n),"#75889B" if n==0 else "#DBE3EC",1.3 if n==0 else 1)
            label(71,ypos(n)+6,n,16,"end",gray)
        for i in (21,40,56):
            line(xpos(i),top,xpos(i),top+h,"#BCC9D7",1.3,"4 4")
        return ypos
    def plot(code,values,y,thick):
        d = " ".join(f"{xpos(i)},{y(v)}" for i,v in enumerate(values))
        attr = f' stroke-dasharray="{dash[code]}"' if dash[code] else ""
        add(f'<polyline points="{d}" stroke="{color[code]}" fill="none" stroke-width="{thick}" '
            f'stroke-linejoin="round" stroke-linecap="round"{attr}/>')
        for i in (21,40,56,62):
            add(f'<circle cx="{xpos(i)}" cy="{y(values[i])}" r="3.3" fill="{color[code]}"/>')
    def key(x,y,code,name):
        line(x,y-6,x+36,y-6,color[code],3.1,dash[code])
        label(x+46,y,name,17)
    label(26,35,"Изменение стоимости с 31 декабря 2019 года, %",23,weight=700)
    key(86,72,"H","H  Келли с историей")
    key(384,72,"B","B  Келли с бустингом")
    key(719,72,"M","M  Марковиц")
    y = frame(-9,5,range(-8,5,2),90,248)
    for code in ("H","M","B"):
        plot(code,[(v/data[code][0]-1)*100 for v in data[code]],y,2.7 if code=="B" else 2.3)
    for i,text in ticks.items():
        label(xpos(i),361,text,16,"middle",gray)
    label(26,407,"Разность накопленного логарифмического роста, б.п.",23,weight=700)
    key(86,443,"BH","B - H  При одном критерии Келли")
    key(590,443,"HM","H - M  При одном прогнозе")
    y = frame(-100,320,range(-100,301,100),464,172)
    for code in ("BH","HM"):
        a,b = code
        plot(code,[D(10000)*(v/w).ln() for v,w in zip(data[a],data[b])],y,2.8)
    for i,text in ticks.items():
        label(xpos(i),662,text,16,"middle",gray)
    label(86,702,"Сессии идут с равным шагом. Комиссия 3 б.п. за сторону. Оценка по закрытию без ликвидации",16,fill=gray)
    add("</g></svg>")
    return "\n".join(output)+"\n"
