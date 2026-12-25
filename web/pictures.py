"""Draws the pictures in web/guide.html: python3 web/pictures.py web/guide.html

Flat shapes with one ink line. Colors come from the page, so dark mode works; FIX is for pictures that are used elsewhere."""
import sys
C=dict(ink='var(--ink)',orange='var(--orange)',sheet='var(--sheet)',sea='var(--sea)',steel='var(--steel)',wood='var(--wood)',line='var(--line)',green='var(--ok)')
FIX=dict(ink='#15181b',orange='#f49519',sheet='#f3f4f5',sea='#7fa9c0',steel='#4f7a92',wood='#b98a55',line='#b9bfc4',green='#3c8f4f')
def art(c):
    k=f'stroke="{c["ink"]}" stroke-width="4" stroke-linejoin="round" stroke-linecap="round"'
    def rect(x,y,w,h,f,r=0,s=k): return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{f}" {s}/>'
    def path(d,f='none',s=k): return f'<path d="{d}" fill="{f}" {s}/>'
    def circ(x,y,r,f,s=k): return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{f}" {s}/>'
    def crate(x,y,z=44,f=None):
        f=f or c['orange']; b=z*.18
        return f'<g>{rect(x,y,z,z,f)}{path(f"M{x+b} {y+b}H{x+z-b}V{y+z-b}H{x+b}ZM{x+b} {y+z-b}L{x+z-b} {y+b}")}</g>'
    def pad(x,y,z=1,screen=None,tick=False):
        s=screen or c['steel']; g=rect(0,0,96,64,c['sheet'],12)+rect(24,10,48,36,s,3)
        g+=path('M8 24H18M13 19V29')+circ(83,22,4,c['orange'])+circ(83,38,4,c['orange'])
        if tick: g+=path('M36 28L45 37L61 18',s=f'stroke="{c["sheet"]}" stroke-width="7" stroke-linejoin="round" stroke-linecap="round"')
        return f'<g transform="translate({x} {y}) scale({z})">{g}</g>'
    def num(n,x,y): return f'<circle cx="{x}" cy="{y}" r="23" fill="{c["ink"]}"/><text x="{x}" y="{y+11}" text-anchor="middle" font-family="Barlow Semi Condensed, Barlow, sans-serif" font-weight="600" font-size="31" fill="{c["sheet"]}">{n}</text>'
    def wave(y,x0,x1,step=46):
        d=f'M{x0} {y}'; x=x0
        while x<x1: d+=f'q{step/4} -9 {step/2} 0t{step/2} 0'; x+=step
        return path(d,s=f'stroke="{c["sheet"]}" stroke-width="4" stroke-linecap="round" opacity=".75"')
    def gear(x,y,r,f):
        import math
        pts=[]
        for i in range(16):
            for a,rr in ((i*22.5-6,r if i%2 else r*.76),(i*22.5+6,r if i%2 else r*.76)): pts.append(f'{x+rr*math.cos(math.radians(a)):.1f} {y+rr*math.sin(math.radians(a)):.1f}')
        return path('M'+'L'.join(pts)+'Z',f)+circ(x,y,r*.3,c['sheet'])
    out={}
    # --- the harbor
    g=rect(0,322,1100,98,c['sea'],s='')+wave(352,240,1000)+wave(384,300,960)
    g+=path('M-6 300H214L236 424H-6Z',c['wood'])                                   # your ground
    g+=rect(34,176,144,124,c['sheet'])+path('M18 180L106 112L194 180Z',c['steel'])+rect(84,232,58,68,c['ink'])+rect(52,206,24,24,c['sea'])   # the workshop
    g+=crate(91,252,42)+path('M150 262V300M144 262H156',c['ink'])
    for x in (262,352,442,532,622,712): g+=rect(x,312,16,86,c['wood'])
    g+=rect(214,296,530,20,c['wood'])                                             # the pier
    g+=rect(270,214,92,82,c['sheet'])+path('M258 216H374L356 186H276Z',c['orange'])+rect(286,234,26,24,c['sea'])+rect(326,240,24,56,c['steel'])+path('M316 186V136')+path('M318 138L356 150L318 164Z',c['orange'])   # the office
    g+=crate(384,252,44)
    g+=path('M470 296V120M470 150L514 120M452 296H488')+path('M450 120H600',s=f'stroke="{c["ink"]}" stroke-width="9" stroke-linecap="round"')+path('M578 120V168M566 180q12 12 24 0V168H566Z',c['ink'])+rect(456,102,28,24,c['steel'])   # the crane
    g+=crate(556,184,44)
    g+=rect(620,150,116,146,c['sheet'])+path('M608 152L678 108L748 152Z',c['steel'])+path('M620 208H736M620 252H736')   # the warehouse
    g+=''.join(crate(x,y,30) for x,y in ((628,174),(664,174),(628,218),(700,218),(628,262),(664,262),(700,262)))
    g+=path('M762 330H924L900 378H790Z',c['steel'])+rect(876,268,30,62,c['sheet'])+rect(884,246,14,24,c['orange'])+crate(782,290,38)+crate(826,290,38)+crate(804,250,38)   # the ship
    g+=wave(384,740,930)
    g+=path('M968 424Q974 318 1036 306Q1080 300 1110 308V424Z',c['wood'])+pad(990,236,.98,tick=True)        # players
    for n,x,y in ((1,106,82),(2,316,108),(3,678,78),(4,842,214),(5,1037,206)): g+=num(n,x,y)
    out['harbor']=(1100,420,g)
    # --- small ones, 240 x 170
    ground=path('M10 150H230')
    out['repo']=(240,170,ground+rect(62,74,116,76,c['sheet'])+path('M46 78L120 24L194 78Z',c['steel'])+rect(102,102,36,48,c['ink'])+path('M120 24V4')+path('M120 5L148 12L120 20Z',c['orange']))
    out['fill']=(240,170,ground+rect(64,92,112,58,c['orange'])+path('M64 92L44 70M176 92L196 70')+path('M64 120H176')+f'<g transform="rotate(-9 92 56)">{rect(70,24,42,54,c["sheet"])}{path("M80 40H102M80 52H102M80 64H94")}</g><g transform="rotate(8 146 48)">{rect(124,18,44,44,c["sea"])}{path("M128 56L142 38L152 48L158 42L166 54")}</g>')
    out['zip']=(240,170,ground+crate(38,66,84)+path('M80 66V40H112',c['ink'].replace(c['ink'],'none'))+rect(100,24,62,34,c['sheet'],4)+f'<text x="131" y="49" text-anchor="middle" font-family="Barlow Semi Condensed, Barlow, sans-serif" font-weight="600" font-size="23" fill="{c["ink"]}">zip</text>'+pad(136,86,.98))
    out['send']=(240,170,ground+path('M196 150V20M178 150H214')+path('M212 22H76',s=f'stroke="{c["ink"]}" stroke-width="9" stroke-linecap="round"')+path('M96 24V60M84 72q12 12 24 0V60H84Z',c['ink'])+crate(70,76,54))
    lens=circ(150,72,36,c['sea'])+path('M176 98L204 128',s=f'stroke="{c["ink"]}" stroke-width="12" stroke-linecap="round"')+path('M136 62H164M136 74H164M136 86H152')
    out['read']=(240,170,ground+crate(36,72,78)+lens)
    out['build']=(240,170,ground+gear(74,68,40,c['steel'])+gear(132,106,30,c['line'])+crate(158,92,58))
    out['test']=(240,170,ground+pad(18,18,.92,tick=True)+pad(126,18,.92,tick=True)+pad(72,88,.92,tick=True))
    def stamp(x,y,r,rot): return f'<g transform="rotate({rot} {x} {y})">{circ(x,y,r,c["green"])}{path(f"M{x-r*.45} {y}L{x-r*.1} {y+r*.36}L{x+r*.5} {y-r*.36}",s=f"stroke=\'{c['sheet']}\' stroke-width=\'7\' stroke-linejoin=\'round\' stroke-linecap=\'round\'")}</g>'
    out['approve']=(240,170,ground+rect(66,18,108,132,c['sheet'],4)+path('M84 42H156M84 58H156M84 74H128')+stamp(100,112,27,-12)+stamp(152,104,27,10))
    out['ship']=(240,170,rect(0,122,240,48,c['sea'],s='')+path('M30 104H210L188 146H56Z',c['steel'])+rect(160,46,30,58,c['sheet'])+rect(168,24,14,24,c['orange'])+crate(58,62,42)+crate(106,62,42)+wave(150,6,226))
    out['pencil']=(240,170,ground+rect(44,30,104,120,c['sheet'],4)+path('M62 56H130M62 76H130M62 96H100')+f'<g transform="rotate(38 160 92)">{rect(148,30,24,88,c["orange"])}{path("M148 118L160 142L172 118Z",c["wood"])}{rect(148,18,24,14,c["steel"])}</g>')
    out['takeover']=(240,170,ground+crate(24,84,66)+crate(150,84,66)+path('M58 66Q120 6 180 62',s=f'stroke="{c["orange"]}" stroke-width="8" stroke-linecap="round"')+path('M162 58L184 68L186 44',s=f'stroke="{c["orange"]}" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"'))
    return out
def svg(name,c,alt=''):
    w,h,g=art(c)[name]; return f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{alt}" xmlns="http://www.w3.org/2000/svg">{g}</svg>'
def fill(page):
    """Puts the pictures between <!--picture NAME: what it shows--> and <!--end--> in a page"""
    import pathlib, re
    p = pathlib.Path(page)
    t = re.sub(r"(<!--picture (\w+): ([^>]*?)-->).*?(<!--end-->)", lambda m: m[1] + svg(m[2], C, m[3]) + m[4], p.read_text("utf-8"), flags=re.S)
    p.write_text(t, "utf-8")


if __name__ == "__main__":
    fill(sys.argv[1])
