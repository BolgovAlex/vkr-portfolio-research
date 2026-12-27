"""Запас до лимита покупки в окне события и при возможном раннем входе"""
from xml.sax.saxutils import escape


def render(events):
    ink, gray = "#182B42", "#4C6174"
    blue, rust = "#235493", "#AB4315"
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="570" viewBox="0 0 1080 570">',
           '<title>Насколько может вырасти цена покупки до отказа заявки</title>',
           '<desc>Для двух событий MRK более ранняя покупка допускает больший рост цены, '
           'чем заявка текущего месяца. Для T запас в обоих расчетах одинаков</desc>',
           '<rect width="1080" height="570" fill="#ffffff"/>',
           '<g font-family="Arial, Helvetica, sans-serif">']
    def label(x,y,msg,size=17,anchor="start",color=ink,bold=400):
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
                   f'fill="{color}" font-weight="{bold}">{escape(str(msg))}</text>')
    def line(x,y,r,b,stroke,width=1,style=""):
        svg.append(f'<line x1="{x}" y1="{y}" x2="{r}" y2="{b}" stroke="{stroke}" '
                   f'stroke-width="{width}" {style}/>')
    def day(s):
        return s[8:10]+"."+s[5:7]
    label(38,44,"Запас до лимита покупки на трех датах с неопределенной оценкой",27,bold=700)
    label(38,77,"США, 2020 год. Допустимое повышение цены исполнения на одну акцию, USD",19,color=gray)
    line(38,112,72,112,blue,10)
    label(85,118,"Покупка в месяце события")
    line(400,112,434,112,rust,10)
    label(447,118,"Наибольший запас с учетом возможного раннего входа")
    label(38,168,"Выпуск и дата ex",16,color=gray,bold=700)
    label(257,168,"Вход",16,"end",gray,700)
    label(946,168,"Закрытий",16,"middle",gray,700)
    label(946,188,"с правом",16,"middle",gray,700)
    x0 = 282
    for tick in range(8):
        x = x0+tick*74
        label(x,168,tick,16,"middle",gray)
        line(x,181,x,454,"#D8E0E6")
    for pos,row in enumerate(events):
        y = 218 + 100*pos
        if pos:
            line(36,y-58,1038,y-58,"#D8E0E6")
        label(38,y+3,row["symbol"],24,bold=700)
        label(38,y+27,day(row["ex"]),17,color=gray)
        for k,name,value,tone in [(0,"current_entry","current_margin_cents",blue),
                                   (1,"entry_with_max_margin","max_slippage_cents",rust)]:
            v = row[value]
            yy = y-12+29*k
            label(257,yy+6,day(row[name]),16,"end",tone)
            end = x0+v*74/100
            line(x0,yy,end,yy,tone,13)
            label(end+11,yy+6,f"{v//100},{v%100:02d}",17,color=tone,bold=700)
        label(946,y+11,row["pending_closes"],25,"middle",ink,700)
    line(36,473,1038,473,"#AEBECB")
    label(38,507,"Касание лимита допустимо. Запас относится к модельным ценам исполнения при неизменных продажах.",17)
    label(38,536,"Право учитывается условно до плановой выплаты или конца окна 30 декабря. Реальные сделки неизвестны.",17)
    svg.extend(["</g>","</svg>"])
    return "\n".join(svg)+"\n"
