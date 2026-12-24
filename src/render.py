#!/usr/bin/env python3
"""PAMS-style ports console: dark teal, central coast map flanked by port
panels, KPI strip, monthly chart, tables. Arabic RTL, honest AIS naming."""
import html
import math
from collections import defaultdict
from datetime import date, timedelta

# pid, Arabic, Latin, colour, lat, lon (real port coordinates)
PORT_META = [
    ("port26", "اللاذقية", "LATAKIA", "#2dd4bf", 35.524, 35.765),
    ("port2228", "بانياس", "BANIYAS", "#f0b35e", 35.205, 35.920),
    ("port2227", "طرطوس", "TARTUS", "#38bdf8", 34.913, 35.860),
]
TYPE_AR = {"container": "حاويات", "general_cargo": "بضائع عامة",
           "dry_bulk": "سائب جاف", "tanker": "ناقلات", "roro": "دحرجة"}


def _fmt(n):
    return f"{int(round(n)):,}"


def _days_word(n):
    """Arabic day-count wording: 0 لا أيام, 1 يوم واحد, 2 يومان,
    3-10 أيام, 11+ يوماً (تمييز). Fixes «7 يوم رصد»-style plurals."""
    if n is None:
        return "—"
    if float(n) != int(n):
        return f"{'%g' % n} يوم"
    n = int(n)
    if n == 0:
        return "لا أيام"
    if n == 1:
        return "يوم واحد"
    if n == 2:
        return "يومان"
    if 3 <= n <= 10:
        return f"{n} أيام"
    return f"{n} يوماً"


def _esc(s):
    return html.escape(str(s), quote=True)


def _fmt_k(n):
    """Tonnes/call at honest precision: ~5.3k, never a fake-exact 5,318
    (monthly values swing 2x; Baniyas is a 1,144t quantum). Exact
    values stay in summary.json for machines."""
    if n is None:
        return "—"
    return f"≈{n/1000:.1f} ألف"


def _q_num(q):
    y, qq = q.split("-Q")
    return int(y) * 4 + int(qq)


def _pct(new, old):
    return (100 * (new / old - 1)) if old else None


def _stabilized_growth(s, latest, prev):
    """Jul-Nov complete-months coast comparison, computed from the
    published monthly derivatives (never hard-coded).

    Why this window: the same-period headline compares against a
    base year whose AIS coverage ramped up inside the year (coast
    monthly visible calls rose from 12 in 2025-01 to 122 in
    2025-07, then held ~84-100), so the headline mixes real visible
    growth with coverage exposure in unknown proportions. Jul-Nov
    is the post-stabilization window of complete months in both
    years. Returns None unless every port has every Jul-Nov month
    in both years at full calendar length, so a partial November
    can never silently enter the comparison."""
    import calendar as _cal
    totals = {}
    per_port = {pid: {} for pid, *_ in PORT_META}
    for year in (prev, latest):
        total = 0.0
        for mo in range(7, 12):
            month = f"{year}-{mo:02d}"
            month_rows = [m for m in s.get("monthly", [])
                          if m["month"] == month]
            rows = {m["portid"]: m for m in month_rows}
            if len(rows) != len(month_rows):
                return None  # duplicate port row: refuse, never last-wins
            if set(rows) != {pid for pid, *_ in PORT_META}:
                return None
            for pid in rows:
                days = rows[pid].get("days")
                calls = rows[pid].get("portcalls")
                if days != _cal.monthrange(int(year), mo)[1]:
                    return None
                if (isinstance(calls, bool)
                        or not isinstance(calls, (int, float))
                        or not math.isfinite(calls) or calls < 0):
                    return None
                total += calls
                per_port[pid][year] = per_port[pid].get(year, 0.0) + calls
        totals[year] = total
    if not totals[prev]:
        return None
    return {"latest": totals[latest], "prev": totals[prev],
            "growth_pct": _pct(totals[latest], totals[prev]),
            "ports": {pid: {"latest": v[latest], "prev": v[prev],
                            "growth_pct": _pct(v[latest], v[prev])}
                      for pid, v in per_port.items()}}


def _concordance_rows(s):
    """UNCTAD vs AIS container concordance for the latest shared
    quarter, computed from published derivatives only (monthly
    container sums + UNCTAD levels). Returns (quarter, rows) where
    each row: label, index, idx_qoq, idx_yoy, ais, ais_prev_q,
    ais_prev_y, ais_qoq, ais_yoy. Methodology audit 2026-12-23:
    annual mostly confirms, quarterly mostly contradicts -- the site
    must say so with counts, not imply blanket confirmation."""
    u = s.get("unctad") or {}
    data = u.get("data") or {}
    lsci = data.get("lsci_syria") or []
    plsci = data.get("plsci") or {}
    if not lsci:
        return None, []
    quarter = lsci[-1]["quarter"]
    qn = _q_num(quarter)

    def months_of(qnum):
        y, qq = divmod(qnum - 1, 4)
        return [f"{y}-{m:02d}" for m in range(qq * 3 + 1, qq * 3 + 4)]

    def ais(pids, qnum):
        ms = set(months_of(qnum))
        return sum(m.get("container") or 0 for m in s["monthly"]
                   if m["portid"] in pids and m["month"] in ms)

    def idx_at(series, qnum):
        for q in series:
            if _q_num(q["quarter"]) == qnum:
                return q["index"]
        return None

    specs = [("سوريا LSCI مقابل حاويات AIS على الساحل", lsci,
              ["port26", "port2227", "port2228"]),
             ("اللاذقية PLSCI مقابل حاويات AIS", plsci.get("SYLTK", []),
              ["port26"]),
             ("طرطوس PLSCI مقابل حاويات AIS", plsci.get("SYTTS", []),
              ["port2227"])]
    rows = []
    for label, series, pids in specs:
        cur = idx_at(series, qn)
        if cur is None:
            continue
        a, ap, ay = ais(pids, qn), ais(pids, qn - 1), ais(pids, qn - 4)
        rows.append({"label": label, "index": cur,
                     "idx_qoq": _pct(cur, idx_at(series, qn - 1)),
                     "idx_yoy": _pct(cur, idx_at(series, qn - 4)),
                     "ais": a, "ais_prev_q": ap, "ais_prev_y": ay,
                     "ais_qoq": _pct(a, ap), "ais_yoy": _pct(a, ay)})
    return quarter, rows


def _spark(values, colour, w=150, h=42):
    mx = max(values) or 1
    pts = []
    for i, v in enumerate(values):
        x = 4 + i * (w - 8) / max(len(values) - 1, 1)
        y = h - 4 - (h - 10) * v / mx
        pts.append((x, y))
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = f"4,{h-2} " + line + f" {w-4},{h-2}"
    dots = "".join(
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.2" fill="{colour}">'
        f'<title>{2019+i}: {_fmt(v)}</title></circle>'
        for i, ((x, y), v) in enumerate(zip(pts, values)))
    return (f'<svg class="spark" viewBox="0 0 {w} {h}" role="img" aria-label="اتجاه سنوي">'
            f'<polygon points="{area}" fill="{colour}" opacity="0.13"/>'
            f'<polyline points="{line}" fill="none" stroke="{colour}" stroke-width="2"/>'
            f'{dots}</svg>')


def _merc(lat, lon, z):
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n * 256
    r = math.radians(lat)
    y = (1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * n * 256
    return x, y


def _map(yearly, latest):
    # Satellite basemap: EOX Sentinel-2 cloudless 2016 mosaic
    # (s2cloudless_3857), licensed CC BY 4.0, served as remote WMTS
    # tiles. Tiles are never downloaded, stored, or embedded by this
    # project -- the browser loads them from EOX with the attribution
    # shown on the map. (Esri World Imagery was removed 2026-12-23:
    # its terms prohibit storing/redistributing its tiles.)
    z = 9
    lon0, lon1, lat_top, lat_bot = 35.18, 36.64, 35.88, 34.52
    x0, y0 = _merc(lat_top, lon0, z)
    x1, y1 = _merc(lat_bot, lon1, z)
    W, H = x1 - x0, y1 - y0
    tiles = []
    for tx in range(int(x0 // 256), int(x1 // 256) + 1):
        for ty in range(int(y0 // 256), int(y1 // 256) + 1):
            left = (tx * 256 - x0) / W * 100
            top = (ty * 256 - y0) / H * 100
            w = 256 / W * 100
            h = 256 / H * 100
            src = ("https://tiles.maps.eox.at/wmts/1.0.0/"
                   f"s2cloudless_3857/default/g/{z}/{ty}/{tx}.jpg")
            tiles.append(
                f'<img class="tile" alt="" loading="eager" src="{src}" '
                f'style="left:{left:.3f}%;top:{top:.3f}%;width:{w:.3f}%;height:{h:.3f}%">')
    markers = []
    vmax = max((yearly[ar].get(latest, 0) for _, ar, *_ in PORT_META),
               default=0) or 1
    for pid, ar, latin, colour, lat, lon in PORT_META:
        v = yearly[ar].get(latest, 0)
        mx, my = _merc(lat, lon, z)
        px, py = (mx - x0) / W * 100, (my - y0) / H * 100
        # Ring AREA roughly proportional to calls (diameter ~ sqrt),
        # with a visibility floor; the label number is the reference.
        d = max(20.0, 84.0 * math.sqrt(v / vmax))
        dash = " dashed" if pid == "port2228" else ""
        markers.append(f"""<div class="map-port" data-port="{pid}" style="left:{px:.2f}%;top:{py:.2f}%">
  <span class="ring{dash}" style="width:{d:.0f}px;height:{d:.0f}px;border-color:{colour};background:{colour}22"></span>
  <span class="pin" style="background:{colour}"></span></div>
<div class="map-label" data-port="{pid}" style="left:{px:.2f}%;top:{py:.2f}%">
  <b>{ar}</b><span style="color:{colour}">{_fmt(v)}</span><small>نداء مرئي {latest}</small></div>""")
    return f"""<div class="realmap" role="img"
      aria-label="خريطة قمرية Sentinel-2 للساحل السوري ومواقع موانئ اللاذقية وبانياس وطرطوس">
  {''.join(tiles)}
  <div class="map-fallback" hidden>تعذّر تحميل بلاطات الخريطة القمرية — النقاط في مواقعها الحقيقية على خلفية داكنة.</div>
  {''.join(markers)}
  <div class="map-attr"><a href="https://s2maps.eu" target="_blank" rel="noopener">Sentinel-2 cloudless</a> by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2016) — <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener">CC BY 4.0</a></div>

</div>"""


def _monthly_chart(monthly):
    months = sorted({m["month"] for m in monthly if m["month"] >= "2024-01"})
    pivot = defaultdict(dict)
    for m in monthly:
        pivot[m["month"]][m["portid"]] = m["portcalls"] or 0
    W, H, L, R, T, B = 1080, 340, 52, 14, 16, 44
    pw, ph = W - L - R, H - T - B
    ymax = 160
    slot = pw / len(months)
    bw = min(19.0, slot * 0.66)
    parts = []
    for gy in (0, 40, 80, 120, 160):
        y = T + ph - ph * gy / ymax
        parts.append(f'<line x1="{L}" y1="{y:.1f}" x2="{W-R}" y2="{y:.1f}" class="grid"/>'
                     f'<text x="{L-9}" y="{y+4:.1f}" text-anchor="end" class="axis">{gy}</text>')
    order = [p[0] for p in PORT_META]
    colours = {p[0]: p[3] for p in PORT_META}
    names = {p[0]: p[1] for p in PORT_META}
    for i, mo in enumerate(months):
        x = L + i * slot + (slot - bw) / 2
        acc = 0.0
        partial = mo == months[-1]
        for pid in order:
            v = pivot[mo].get(pid, 0)
            if v <= 0:
                continue
            h = ph * v / ymax
            y = T + ph - acc - h
            opacity = ' opacity="0.45"' if partial else ""
            parts.append(
                f'<rect class="seg seg-{pid}" x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" '
                f'height="{max(h-1,1):.1f}" rx="2" fill="{colours[pid]}"'
                f'{opacity}>'
                f'<title>{mo} — {names[pid]}: {_fmt(v)}</title></rect>')
            acc += h
        if mo.endswith("-01") or i == 0:
            parts.append(f'<text x="{x+bw/2:.1f}" y="{H-24}" text-anchor="middle" '
                         f'class="axis">{mo[:4]}</text>'
                         f'<line x1="{L+i*slot:.1f}" y1="{T}" x2="{L+i*slot:.1f}" '
                         f'y2="{T+ph}" class="yearline"/>')
    parts.append(f'<text x="{W-R}" y="{H-6}" text-anchor="end" class="axis-note">'
                 f'آخر شهر ({months[-1]}) غير مكتمل — شهر جزئي</text>')
    return (f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" '
            f'aria-label="نداءات شهرية مرئية بإشارات AIS منذ 2024">{"".join(parts)}</svg>')


def _lsci_chart(series, plsci):
    """Quarterly UNCTAD connectivity lines, 2006Q1 -> latest."""
    W,H,L,R,T,B=1080,320,52,14,16,40
    pw,ph=W-L-R,H-T-B
    allv=[q["index"] for q in series]+[q["index"] for v in plsci.values() for q in v]
    ymax=max(allv)*1.1
    n=len(series)
    def pts(data):
        idx={q["quarter"]:q["index"] for q in data}
        out=[]
        for i,q in enumerate(series):
            v=idx.get(q["quarter"])
            if v is None: continue
            out.append((L+i*pw/max(n-1,1), T+ph-ph*v/ymax, q["quarter"], v))
        return out
    parts=[]
    for gy in range(0,int(ymax)+1,25):
        y=T+ph-ph*gy/ymax
        parts.append(f'<line x1="{L}" y1="{y:.1f}" x2="{W-R}" y2="{y:.1f}" class="grid"/>'
                     f'<text x="{L-9}" y="{y+4:.1f}" text-anchor="end" class="axis">{gy}</text>')
    for i,q in enumerate(series):
        if q["quarter"].endswith("Q1") and int(q["quarter"][:4])%4==2:
            x=L+i*pw/max(n-1,1)
            parts.append(f'<text x="{x:.1f}" y="{H-16}" text-anchor="middle" class="axis">{q["quarter"][:4]}</text>')
    for data,colour,label in ((series,"#2dd4bf","سوريا LSCI"),
                              (plsci.get("SYLTK",[]),"#38bdf8","اللاذقية PLSCI"),
                              (plsci.get("SYTTS",[]),"#f0b35e","طرطوس PLSCI")):
        pp=pts(data)
        if not pp: continue
        # Break the line at missing quarters (Tartous PLSCI has no
        # 2021-Q3/Q4): joining across a gap claims an observation
        # that does not exist. One polyline per consecutive run.
        runs=[[pp[0]]]
        for prev,cur in zip(pp,pp[1:]):
            if _q_num(cur[2])==_q_num(prev[2])+1:
                runs[-1].append(cur)
            else:
                runs.append([cur])
        for run in runs:
            if len(run)==1:
                x,y,q,v=run[0]
                parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.4" fill="{colour}"><title>{label} {q}: {v:.1f}</title></circle>')
            else:
                line=" ".join(f"{x:.1f},{y:.1f}" for x,y,_,_ in run)
                parts.append(f'<polyline class="lsci-seg" points="{line}" fill="none" stroke="{colour}" stroke-width="2.4"/>')
        x,y,q,v=pp[-1]
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{colour}"><title>{label} {q}: {v:.1f}</title></circle>')
    return (f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" '
            f'aria-label="مؤشر الربط البحري للحاويات UNCTAD لسوريا واللاذقية وطرطوس منذ 2006">'
            f'{"".join(parts)}</svg>')


def _unctad_section(s):
    u=s.get("unctad")
    if not u: return ""
    lsci=u["data"]["lsci_syria"]; plsci=u["data"]["plsci"]
    last=lsci[-1]; prev_q=lsci[-2] if len(lsci)>1 else None
    base_y=next((q for q in lsci if _q_num(q["quarter"])==_q_num(last["quarter"])-4),None)
    lat=plsci["SYLTK"][-1]; tar=plsci["SYTTS"][-1]
    stale=' <b>تنبيه: آخر سحب حي فشل، تُعرض أحدث لقطة محفوظة.</b>' if u.get("stale") else ""
    # Missing quarters per series (line breaks), generated not assumed.
    gap_notes=[]
    for series,label in ((lsci,"سوريا LSCI"),(plsci.get("SYLTK",[]),"اللاذقية PLSCI"),(plsci.get("SYTTS",[]),"طرطوس PLSCI")):
        have={_q_num(q["quarter"]) for q in series}
        if have:
            missing=[f"{(n-1)//4}-Q{(n-1)%4+1}" for n in range(min(have),max(have)+1) if n not in have]
            if missing:
                gap_notes.append(f"{label}: لا بيانات {' و'.join(missing)} — الخط مكسور عند الفجوة")
    gap_note=(" · ".join(gap_notes)+". ") if gap_notes else ""
    # Concordance verdict, generated from the published numbers.
    quarter,crows=_concordance_rows(s)
    def _sign(x): return 0 if x is None or x==0 else (1 if x>0 else -1)
    def _verdict(key_idx,key_ais):
        agree=[r["label"].split(" مقابل")[0] for r in crows
               if _sign(r[key_idx]) and _sign(r[key_idx])==_sign(r[key_ais])]
        contra=[r["label"].split(" مقابل")[0] for r in crows
                if _sign(r[key_idx]) and _sign(r[key_ais]) and _sign(r[key_idx])!=_sign(r[key_ais])]
        bits=[]
        if agree: bits.append("يؤكد في "+" و".join(agree))
        if contra: bits.append("يناقض في "+" و".join(contra))
        return "، ".join(bits) if bits else "لا حكم"
    def _pc(x): return f"{x:+.1f}%" if x is not None else "—"
    conc_rows=""
    for r in crows:
        small=' <small class="warn-text">(قاعدة صغيرة)</small>' if min(r["ais_prev_q"],r["ais_prev_y"])<20 else ""
        conc_rows+=(f'<tr><td>{r["label"]}{small}</td>'
                    f'<td class="num">{r["index"]:.1f}</td>'
                    f'<td class="num"><span dir="ltr">{_pc(r["idx_qoq"])}</span></td>'
                    f'<td class="num"><span dir="ltr">{_pc(r["idx_yoy"])}</span></td>'
                    f'<td class="num">{_fmt(r["ais"])} (من {_fmt(r["ais_prev_q"])} ربعياً، {_fmt(r["ais_prev_y"])} سنوياً)</td>'
                    f'<td class="num"><span dir="ltr">{_pc(r["ais_qoq"])}</span></td>'
                    f'<td class="num"><span dir="ltr">{_pc(r["ais_yoy"])}</span></td></tr>')
    conc=(f"""<div class="panel tbl-scroll"><table><caption>حكم التوافق {quarter}: UNCTAD مقابل نداءات حاويات AIS (حاويات فقط، ميناء بميناء)</caption>
      <thead><tr><th>المقارنة</th><th class="num">المؤشر</th><th class="num">المؤشر ربعياً</th><th class="num">المؤشر سنوياً</th><th class="num">حاويات AIS</th><th class="num">AIS ربعياً</th><th class="num">AIS سنوياً</th></tr></thead>
      <tbody>{conc_rows}</tbody></table>
    <p class="tbl-note"><b>الحكم {quarter}: سنوياً {_verdict("idx_yoy","ais_yoy")}؛ ربعياً {_verdict("idx_qoq","ais_qoq")}.</b>
    مؤشرات UNCTAD جداول وسعة خطوط مجدولة وAIS نداءات محققة مرئية — لا أيٌّ منهما شحن فعلي،
    فالاختلاف الربعي ليس تناقضاً حتمياً لكنه يمنع ادعاء تأكيد شامل. آخر ربع UNCTAD هو {last['quarter']}،
    متأخر عن بيانات AIS حتى <span dir="ltr">{_esc(s.get('date_max',''))}</span>، فلا تُقارن الأرباع الجزئية الأحدث به.</p></div>""") if crows else ""
    rank_note=f"ترتيب عالمي {last['rank']}" + (f" (كان {prev_q['rank']} في {prev_q['quarter']})" if prev_q and prev_q.get('rank') else "")
    return f"""<section aria-labelledby="unctad-h">
    <h2 class="sec" id="unctad-h">مصدر مختلف النطاق: ربط الحاويات عند الأونكتاد (UNCTAD)</h2>
    <p class="sub2">مؤشر اتصال خطوط الشحن البحري للحاويات LSCI (سوريا، مستوى بلد)
    ونظيره على مستوى الميناء PLSCI، وهما مؤشران ربعيان من جداول خطوط شركة
    <span dir="ltr">MDS Transmodal</span> عبر مركز بيانات الأمم المتحدة للتجارة
    والتنمية (الأونكتاد) —
    ليس شاهداً ثانياً مستقلاً على أرقام AIS: نطاقه مختلف (حاويات فقط، ربعي،
    سعة خطوط مجدولة) عن نداءات AIS اليومية المرئية بكل الأنواع، فلا يؤكد
    مجاميع AIS ولا ينفيها؛ أقصى ما يقارَن بحذر هو اتجاه الحاويات، وحكمه
    الصريح ميناءً بميناء في الجدول أدناه.
    مستويات LSCI وPLSCI لا تُقارن مباشرة بين بلد وميناء.{stale}</p>
    <div class="kpis">
      <div class="kpi hot"><div class="n">{last['index']:.1f}</div>
        <div class="l">LSCI سوريا — {last['quarter']} · {rank_note}</div></div>
      <div class="kpi"><div class="n" dir="ltr">{last['yoy_pct']:+.1f}%</div>
        <div class="l">تغيّر سنوي في LSCI سوريا{f" (من {base_y['index']:.1f} في {base_y['quarter']})" if base_y else ""} · ربعياً <span dir="ltr">{last['qoq_pct']:+.1f}%</span>{f" (من {prev_q['index']:.1f})" if prev_q else ""}</div></div>
      <div class="kpi"><div class="n">{lat['index']:.1f}</div>
        <div class="l">PLSCI اللاذقية — {lat['quarter']}</div></div>
      <div class="kpi"><div class="n">{tar['index']:.1f}</div>
        <div class="l">PLSCI طرطوس — {tar['quarter']} · بانياس بلا خطوط حاويات منتظمة</div></div>
    </div>
    <div class="panel"><div class="legend">
      <span class="chip"><span class="dot" style="display:inline-block;width:10px;height:10px;border-radius:50%;background:#2dd4bf"></span> سوريا LSCI</span>
      <span class="chip"><span class="dot" style="display:inline-block;width:10px;height:10px;border-radius:50%;background:#38bdf8"></span> اللاذقية PLSCI</span>
      <span class="chip"><span class="dot" style="display:inline-block;width:10px;height:10px;border-radius:50%;background:#f0b35e"></span> طرطوس PLSCI</span>
    </div>{_lsci_chart(lsci,plsci)}
    <p class="tbl-note">{gap_note}المصدر: مركز بيانات الأمم المتحدة للتجارة والتنمية
    (الأونكتاد؛ سلسلتا <span dir="ltr">US.LSCI / US.PLSCI</span> بناءً على بيانات
    <span dir="ltr">MDS Transmodal</span>)،
    بترخيص <a href="https://creativecommons.org/licenses/by/3.0/igo/" target="_blank" rel="noopener">CC BY 3.0 IGO</a>؛
    القيم المعروضة مشتقة/محوّلة من السلسلة المصدر. · <a href="https://unctadstat.unctad.org/EN/About.html" target="_blank" rel="noopener">مركز بيانات الأونكتاد</a>
    · سُحبت <span dir="ltr">{_esc(u['fetched_at'][:10])}</span> (بصمة الخام في تذييل الصفحة).</p></div>
    {conc}
  </section>"""


def _tonnes_cell(s, pid, v):
    """≈k tonnes/call with import/export split. Split from derived
    fields when present, else recomputed from published monthly."""
    total = v.get("est_tonnes_per_call")
    if not total:
        return "—"
    imp, exp = v.get("est_import_tonnes_per_call"), v.get("est_export_tonnes_per_call")
    if imp is None or exp is None:
        year = v.get("year") or s["date_max"][:4]
        ms = [m for m in s["monthly"] if m["portid"] == pid
              and m["month"].startswith(year)]
        calls = sum(m["portcalls"] or 0 for m in ms)
        if calls:
            imp = sum(m.get("import_est") or 0 for m in ms) / calls
            exp = sum(m.get("export_est") or 0 for m in ms) / calls
    cell = f"{_fmt_k(total)} طن/نداء"
    if imp is not None and exp is not None:
        cell += (f'<br><small>استيراد {_fmt_k(imp)} + '
                 f'تصدير {_fmt_k(exp)}</small>')
    return cell


def _derived_section(s):
    d=s.get("derived")
    if not d: return ""
    rows=""
    for pid,ar,latin,colour,*_ in PORT_META:
        v=d["ports"][pid]; sh=v["type_shares_pct"]
        top=max(sh,key=lambda k:sh[k] or 0)
        # Small base (Baniyas: 10 vs 7): a tenth-of-a-percent figure is
        # false precision - one call swings it by ~14 points. Flag it
        # in the row itself and round the percentage.
        small = (v["calls_13w_prev_year"] or 0) < 30
        diff = int(round(v["calls_13w"] - v["calls_13w_prev_year"]))
        warn = (f'<br><small class="warn-text">⚠ قاعدة صغيرة — فرق '
                f'{diff} نداءات فقط؛ النسبة وحصة النوع والطن/نداء '
                f'حساسة لنداء واحد وتُقرأ بحذر</small>') if small else ""
        if pid == "port2228":
            # Type shares here describe the visible residue only:
            # official tankers are systematically invisible in AIS.
            warn += ('<br><small class="warn-text">⚠ الناقلات الرسمية '
                     'غير مرئية أصلاً في AIS؛ حصة النوع والطن/نداء '
                     'يصفان البقايا المرئية لا الميناء</small>')
        # Integer percent for all ports: one call is 0.7-1.0 points,
        # so a tenth of a point is false precision (counts stay shown).
        yoy = f'≈{v["calls_13w_yoy_pct"]:+.0f}%' 
        median = v.get("tanker_median_gap_days_12m")
        longest = v.get("tanker_longest_closed_gap_days_12m")
        last_tanker = v.get("tanker_last_visible_date")
        since = v.get("tanker_days_since_last_visible")
        # Observation rhythm, NOT supply security: the median of closed
        # gaps alone hid Latakia's 302-day open gap (methodology audit
        # 2026-12-23), so last-visible date + open gap lead the cell.
        tanker_cell = f'{_days_word(v["tanker_call_days_12m"])} رصد/12 شهراً'
        if last_tanker:
            tanker_cell += (f'<br>آخر ناقلة مرئية <span dir="ltr">'
                            f'{_esc(last_tanker)}</span> — قبل {_days_word(since)} '
                            f'من <span dir="ltr">{_esc(d["as_of"])}</span> '
                            f'(فجوة مفتوحة {_days_word(since)})')
        else:
            tanker_cell += '<br>لا ناقلة مرئية في كامل السلسلة'
            _ban = next((x for x in s.get("official_audit", [])
                         if x.get("ais_visible_field") == "tanker"), None)
            if pid == "port2228" and _ban:
                tanker_cell += (f'<br><small class="warn-text">مقابل '
                                f'{_fmt(_ban["official"])} ناقلة رسمية في '
                                f'فترة المقارنة — غياب إشارة، لا غياب إمداد</small>')
        if median:
            tanker_cell += (f'<br><small>وسيط فجوة مغلقة '
                            f'{_days_word(median)}'
                            + (f' · أطول فجوة مغلقة {_days_word(longest)}'
                               if longest else '') + '</small>')
        rows+=(f'<tr><td><span class="pr-dot" style="display:inline-block;background:{colour}"></span> {ar}{warn}</td>'
               f'<td class="num">{_fmt(v["calls"])}</td>'
               f'<td>{TYPE_AR[top]} {sh[top]:.0f}%</td>'
               f'<td class="num">{_tonnes_cell(s, pid, v)}</td>'
               f'<td class="num">{_fmt(v["calls_13w"])} مقابل {_fmt(v["calls_13w_prev_year"])}'
               f' (<span dir="ltr">{yoy}</span>){" قاعدة صغيرة" if small else ""}</td>'
               f'<td class="num">{tanker_cell}</td></tr>')
    c=d["coast_13w"]
    # 13-week window dates: from derived when published, else computed
    # from as_of (end-90..end vs shifted exactly 364 days = 52 weeks).
    _end=date.fromisoformat(d["as_of"])
    w_start=c.get("start") or (_end-timedelta(days=90)).isoformat()
    w_end=c.get("end") or d["as_of"]
    w_prev_start=c.get("prev_start") or (_end-timedelta(days=90+364)).isoformat()
    w_prev_end=c.get("prev_end") or (_end-timedelta(days=364)).isoformat()
    # Baniyas tonne quantum, verified from published monthly, not assumed.
    _ban_vals=[(m.get("import_est") or 0)+(m.get("export_est") or 0)
               for m in s["monthly"] if m["portid"]=="port2228"
               and m["month"]>="2025-01"]
    _ban_vals=[x for x in _ban_vals if x]
    quantum_note=(" قيم بانياس الشهرية مضاعفات تامة لكمّ تقريبي قدره 1,144 طناً، فدقّتها أخشن من غيرها."
                  if _ban_vals and all(abs(x/1144-round(x/1144))<1e-9 for x in _ban_vals) else "")
    return f"""<section aria-labelledby="derived-h">
    <h2 class="sec" id="derived-h">مشتقات من نفس البيانات</h2>
    <p class="sub2">حصة الأنواع من المرئي والطن لكل نداء لسنة {d['ports']['port26']['year']} حتى <span dir="ltr">{_esc(d['as_of'])}</span> (سنة جزئية)،
    ومقارنة آخر 13 أسبوعاً بالفترة نفسها قبل 52 أسبوعاً، وإيقاع رصد أيام نداء الناقلات آخر 12 شهراً.
    الأطنان <b>تقديرية بنموذج صندوق النقد الدولي (IMF) من تغيّر الغاطس</b> — لا حمولة فعلية ولا تجارة،
    وتختلف بتركيب أنواع السفن بين الموانئ.</p>
    <div class="panel tbl-scroll"><table><caption>مؤشرات مشتقة لكل ميناء — حتى <span dir="ltr">{_esc(d['as_of'])}</span></caption>
      <thead><tr><th>الميناء</th><th class="num">نداءات السنة</th><th>أكبر حصة من المرئي</th>
      <th class="num">طن تقديري (استيراد+تصدير)/نداء</th><th class="num">13 أسبوعاً مقابل قبل 52 أسبوعاً</th>
      <th class="num">إيقاع رصد الناقلات (مرئي بـAIS)</th></tr></thead><tbody>{rows}</tbody></table>
    <p class="tbl-note">نافذة 13 أسبوعاً: <span dir="ltr">{w_start}..{w_end}</span> مقابل
    <span dir="ltr">{w_prev_start}..{w_prev_end}</span> (91 يوماً لكلتيهما، إزاحة 52 أسبوعاً بالضبط لا سنة تقويمية).
    الساحل كله: {_fmt(c['calls'])} نداء مقابل {_fmt(c['prev_year'])}
    (<span dir="ltr">≈{c['yoy_pct']:+.0f}%</span>) — نمو المرئي قد يعكس تغيّر تغطية AIS لا الحركة وحدها.
    الطن/نداء مقرّب إلى عُشر ألف لأن القيم الشهرية تتأرجح ضعفاً؛ العدد الدقيق في ملف البيانات الآلي (تذييل الصفحة).{quantum_note}
    إيقاع رصد الناقلات ليس مقياساً للإمداد: وسيط الفجوات المغلقة وحده يخفي الفجوة المفتوحة
    منذ آخر ناقلة مرئية، لذلك تُعرض معاً دائماً؛ وبانياس ناقص بشدة كما في تدقيق الفجوة.</p></div>
  </section>"""


CSS = """
:root{--bg:#04141b;--panel:#07222c;--panel2:#092b37;--line:#123c49;--ink:#e6f2f2;
--muted:#93b8bd;--faint:#7fa8ad;--teal:#2dd4bf;--amber:#f0b35e}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;overflow-x:hidden;background:radial-gradient(1100px 520px at 50% -80px,#07303c,#04141b 62%);
color:var(--ink);font-family:"Segoe UI",system-ui,-apple-system,"Noto Kufi Arabic",Tahoma,sans-serif;
font-variant-numeric:tabular-nums;line-height:1.6}
.wrap{max-width:1280px;margin:0 auto;padding:0 20px}
.topbar{border-bottom:1px solid var(--line);background:rgba(4,20,27,.92);position:sticky;top:0;z-index:6;backdrop-filter:blur(8px)}
.topbar .wrap{display:flex;align-items:center;gap:12px;padding:11px 20px}
.brand{display:flex;align-items:center;gap:10px;font-weight:800;font-size:15.5px;white-space:nowrap}
.brand .live{width:8px;height:8px;border-radius:50%;background:var(--teal);box-shadow:0 0 0 4px rgba(45,212,191,.16)}
.spacer{flex:1}
.chip{border:1px solid var(--line);background:var(--panel);border-radius:999px;padding:3px 12px;font-size:12.5px;color:var(--muted);white-space:nowrap}
.chip b{color:var(--ink)}
.head{padding:34px 0 18px;display:flex;gap:24px;align-items:flex-end;flex-wrap:wrap}
.eyebrow{color:var(--teal);font-size:13px;font-weight:800;letter-spacing:.4px;margin:0 0 8px}
h1{font-size:clamp(28px,3.8vw,42px);line-height:1.25;margin:0;font-weight:800}
.lede{color:var(--muted);font-size:16px;margin:10px 0 0;max-width:44em}.lede b{color:var(--ink)}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:8px 0 16px}
.kpi{background:linear-gradient(180deg,var(--panel2),var(--panel));border:1px solid var(--line);
border-radius:14px;padding:15px 18px}
.kpi .n{font-size:34px;font-weight:800;line-height:1.1}
.kpi .l{color:var(--muted);font-size:13px;margin-top:3px}
.kpi.hot{border-color:#155e52}.kpi.hot .n{color:var(--teal)}
.kpi .l.stab{color:var(--ink);margin-top:8px}.kpi .l.stab b{color:var(--teal);font-size:17px}
.kpi .l.caveat{color:var(--amber)}
.console{display:grid;grid-template-columns:308px 1fr 308px;gap:14px;align-items:stretch}.console>*{min-width:0}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:18px}
.panel h2{font-size:15px;margin:0 0 4px;font-weight:800}
.panel .sub{color:var(--faint);font-size:12.5px;margin:0 0 14px}
.map-panel{padding:16px;overflow:hidden;display:flex;flex-direction:column;gap:12px}.detail[hidden]{display:none!important}.map-head{display:flex;justify-content:space-between;align-items:baseline;gap:12px}.map-head h2{font-size:15px;margin:0}.map-head span{color:var(--faint);font-size:12.5px}.map-foot{display:flex;justify-content:space-between;gap:12px;color:var(--faint);font-size:12.5px;border-top:1px solid var(--line);padding-top:11px}.detail{height:100%;display:flex;flex-direction:column}.detail .types{margin-top:auto;padding-top:14px}
.realmap{position:relative;width:100%;aspect-ratio:1/1.04;margin:auto 0;border-radius:10px;overflow:hidden;direction:ltr;background:linear-gradient(160deg,#06222e,#04141b)}
.realmap .tile{position:absolute;object-fit:cover;filter:saturate(.72) brightness(.68) contrast(1.08)}
.map-port{position:absolute;transform:translate(-50%,-50%);pointer-events:none;transition:opacity .15s}
.map-port .ring{display:block;border:2.6px solid;border-radius:50%;transform:translate(-50%,-50%);position:absolute;left:50%;top:50%;box-shadow:0 0 18px rgba(0,0,0,.45)}
.map-port .ring.dashed{border-style:dashed}
.map-port .pin{position:absolute;left:50%;top:50%;width:9px;height:9px;border-radius:50%;transform:translate(-50%,-50%);border:2px solid #04141b}
.map-label{position:absolute;transform:translate(calc(-100% - 20px),-50%);background:rgba(7,34,44,.94);border:1px solid #16414f;border-radius:9px;padding:5px 12px;display:flex;gap:8px;align-items:baseline;white-space:nowrap;transition:opacity .15s}
.map-label b{font-size:16px}.map-label span{font-size:17px;font-weight:800}.map-label small{color:#7fa8ad;font-size:11.5px}
.map-attr{position:absolute;right:8px;bottom:6px;font-size:10.5px;color:#7fa8ad;background:rgba(4,20,27,.75);padding:1px 7px;border-radius:6px}
.map-attr a{color:#9fc6cb}
.map-scale{position:absolute;left:10px;bottom:6px;font-size:11px;color:#9fc6cb;background:rgba(4,20,27,.75);padding:1px 8px;border-radius:6px;direction:rtl}
.map-fallback{position:absolute;inset:auto 12px 34px 12px;background:rgba(23,17,6,.94);border:1px solid #5c4718;color:#e3d3ac;border-radius:9px;padding:8px 12px;font-size:13px;direction:rtl;text-align:center}
.map-name{fill:#e6f2f2;font-size:17px;font-weight:800}
.map-num{font-size:18px;font-weight:800}.map-unit{fill:#7fa8ad;font-size:12px}
.map-sea{fill:#3d7d84;font-size:15px;font-weight:700}.map-note{fill:#527f85;font-size:11.5px}
.zone{fill:#527f85;font-size:11px}
.port-row{display:block;width:100%;text-align:right;background:var(--panel2);border:1px solid var(--line);
border-radius:13px;padding:14px 15px;margin-bottom:11px;color:var(--ink);font:inherit;cursor:pointer;transition:border-color .15s,background .15s}
.port-row:hover{border-color:#1d5a68}
.port-row[aria-pressed="true"]{border-color:var(--teal);background:#0a3440;box-shadow:inset 3px 0 0 var(--teal)}
.port-row:focus-visible{outline:2px solid var(--teal);outline-offset:2px}
.port-row>span{display:block}.pr-head{display:flex!important;align-items:center;gap:9px}
.pr-dot{width:10px;height:10px;border-radius:50%;flex:none}
.pr-name{font-size:18px;font-weight:800}.pr-latin{color:var(--faint);font-size:11px;letter-spacing:1.6px;direction:ltr}
.pr-status{margin-inline-start:auto;font-size:11.5px;color:var(--teal);border:1px solid #155e52;border-radius:999px;padding:1px 9px;white-space:nowrap}
.pr-status.warn{color:var(--amber);border-color:#5c4718}
.pr-num{font-size:40px;font-weight:800;line-height:1.1;margin-top:8px}
.pr-unit{color:var(--muted);font-size:12.5px}
.pr-delta{font-size:13.5px;font-weight:700;margin-top:5px}.pr-delta span{color:var(--muted);font-weight:400}
.pr-meta{border-top:1px solid var(--line);margin-top:11px;padding-top:10px;color:var(--muted);font-size:13px}
.pr-meta b{color:var(--ink)}
.spark{width:100%;height:auto;display:block;margin-top:10px}
.spark-years{display:flex!important;justify-content:space-between;direction:ltr;color:var(--faint);font-size:11px;margin-top:2px}
.tbl-note{color:var(--faint);font-size:12.5px;margin:10px 2px 0}
.warn-text{color:var(--amber);font-size:12px;line-height:1.5}
.partial{color:var(--amber);font-size:12px;white-space:nowrap}
.detail-row{display:flex;justify-content:space-between;gap:14px;padding:9px 2px;border-bottom:1px solid var(--line);font-size:14px}
.detail-row:last-child{border-bottom:none}
.detail-row .k{color:var(--muted)}.detail-row .v{font-weight:700;text-align:left}
.typebar{display:grid;grid-template-columns:78px 1fr 44px;gap:10px;align-items:center;font-size:13px;margin:9px 0}
.typebar .track{height:9px;background:#16414f;border-radius:99px;overflow:hidden}
.typebar .fill{height:100%;border-radius:99px}
.typebar .v{text-align:left;font-weight:700}
section{padding:30px 0 6px}
h2.sec{font-size:23px;margin:0 0 6px;font-weight:800}
.sub2{color:var(--muted);margin:0 0 18px;font-size:15px}
.legend{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.legend button{display:inline-flex;align-items:center;gap:8px;background:var(--panel2);border:1px solid var(--line);
color:var(--ink);border-radius:999px;padding:6px 14px;font:inherit;font-size:13.5px;cursor:pointer}
.legend button .dot{width:10px;height:10px;border-radius:50%}
.legend button[aria-pressed="false"]{opacity:.38}
.legend button:focus-visible{outline:2px solid var(--teal);outline-offset:2px}
.chart{width:100%;height:auto;display:block;direction:ltr}
.chart .grid{stroke:#123c49}.chart .yearline{stroke:#1a4b59;stroke-dasharray:3 5}
.chart .axis{fill:#93b8bd;font-size:15px}.chart .axis-note{fill:#7fa8ad;font-size:14px}
.tables{display:grid;grid-template-columns:1fr 1fr;gap:14px}.tbl-scroll{overflow-x:auto}.tbl-scroll table{min-width:760px}.tables>*{min-width:0}
table{width:100%;border-collapse:collapse;font-size:14.5px}
caption{text-align:right;font-weight:800;font-size:16px;padding-bottom:12px}
th{color:var(--muted);font-weight:600;font-size:13px;text-align:right;padding:8px 10px;border-bottom:1px solid #1d5a68}
td{padding:8px 10px;border-bottom:1px solid var(--line)}
tbody tr:nth-child(even){background:rgba(255,255,255,.022)}
tbody tr:hover{background:rgba(45,212,191,.06)}
td.num,th.num{text-align:left;direction:ltr}
.method{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.method h3{margin:0 0 10px;font-size:16.5px}
.method ul{margin:0;padding-inline-start:19px;color:var(--muted);font-size:14.5px}
.method li{margin-bottom:7px}.method b{color:var(--ink)}
.note{border-inline-start:3px solid var(--amber);background:#171106;border-radius:0 12px 12px 0;
padding:16px 20px;color:#e3d3ac;font-size:14.5px;margin:16px 0 30px}.note b{color:#f3d894}
footer{border-top:1px solid var(--line);padding:24px 0 38px;color:var(--faint);font-size:13px}
footer .wrap{display:flex;gap:18px;flex-wrap:wrap}
footer a{color:#9fc6cb}
@media (max-width:1020px){.console{grid-template-columns:1fr 1fr}.map-panel{grid-column:1/-1;order:-1}.coast{min-height:0}}
@media (max-width:680px){.realmap{min-height:420px}.brand{font-size:14px}.chip{font-size:11.5px;padding:2px 8px}.console,.tables,.method{grid-template-columns:1fr}.kpis{grid-template-columns:1fr 1fr}
.kpi .n{font-size:27px}.chip.hide-s{display:none}.wrap{padding:0 14px}.topbar .wrap{padding:11px 14px}
.map-label{transform:translate(calc(-100% - 10px),-50%);padding:4px 8px;gap:5px}.map-label b{font-size:13px}.map-label span{font-size:14px}.map-label small{display:none}table{font-size:13px}td,th{padding:7px 6px}.pr-num{font-size:34px}}
@media (prefers-reduced-motion:reduce){*{transition:none!important;scroll-behavior:auto}}
"""


def render_site(s):
    yearly = s["yearly_portcalls"]
    years = sorted({y for v in yearly.values() for y in v})
    # Anchor latest/prev to date_max (the data's own end), not merely
    # to whatever year keys yearly_portcalls happens to carry: a stray
    # future/partial key must not silently become the headline year.
    _dm_year = (s.get("date_max") or "")[:4]
    if _dm_year in years:
        latest = _dm_year
        _prev_cand = str(int(latest) - 1)
        prev = _prev_cand if _prev_cand in years else (
            years[-2] if len(years) > 1 else latest)
    else:
        latest = years[-1]
        prev = years[-2] if len(years) > 1 else latest
    totals = {y: sum(yearly[p].get(y, 0) for p in yearly) for y in years}
    types, dom = {}, {}
    for pid, ar, *_ in PORT_META:
        agg = defaultdict(float)
        for m in s["monthly"]:
            if m["portid"] == pid and m["month"].startswith(latest):
                for t in TYPE_AR:
                    agg[t] += m.get(t) or 0
        types[pid] = agg
        top = max(agg, key=agg.get) if agg else None
        dom[pid] = (TYPE_AR[top], agg[top]) if top else ("—", 0)
    last_month = sorted({m["month"] for m in s["monthly"]})[-1]
    # Partial-period flags: the latest year/month are incomplete when
    # date_max is not their last day; tables must carry the warning
    # themselves because they are what gets quoted.
    import calendar as _cal
    date_max = s.get("date_max", "")
    year_partial = bool(date_max) and date_max < f"{latest}-12-31"
    _ly, _lm = int(last_month[:4]), int(last_month[5:7])
    month_partial = bool(date_max) and int(date_max[8:10]) < _cal.monthrange(_ly, _lm)[1]
    month_days = next((m["days"] for m in s["monthly"]
                       if m["month"] == last_month), None)
    partial_year_mark = (f' <span class="partial">(جزئي حتى '
                         f'<span dir="ltr">{_esc(date_max)}</span>)</span>'
                         if year_partial else "")
    partial_month_mark = (f' <span class="partial">(جزئي حتى '
                          f'<span dir="ltr">{_esc(date_max)}</span>)</span>'
                          if month_partial else "")
    # Same-period YoY (build.yoy_same_period); fall back to full-year
    # comparison only for summaries built before that field existed.
    yoy = s.get("yoy_same_period") or {}
    pivot = defaultdict(dict)
    for m in s["monthly"]:
        pivot[m["month"]][m["portid"]] = m["portcalls"] or 0

    rows = []
    for i, (pid, ar, latin, colour, *_c) in enumerate(PORT_META):
        v, pv = yearly[ar].get(latest, 0), yearly[ar].get(prev, 0)
        _yp = (yoy.get("ports") or {}).get(pid)
        if _yp and _yp.get("growth_pct") is not None:
            delta = _yp["growth_pct"]
            delta_label = (f'مقابل نفس الفترة من {prev} حتى '
                           f"{yoy['prev_cutoff']} ({_fmt(_yp['prev_same_period'])})")
        else:
            delta = (v - pv) / pv * 100 if pv else 0
            delta_label = f'مقابل {prev} ({_fmt(pv)})'
        series = [yearly[ar].get(y, 0) for y in years]
        status = ('<span class="pr-status warn">ناقلات غير مرئية</span>' if pid == "port2228"
                  else '<span class="pr-status">مرصود</span>')
        rows.append(f"""<button type="button" class="port-row" data-select="{pid}"
  aria-pressed="{str(i == 0).lower()}">
  <span class="pr-head"><span class="pr-dot" style="background:{colour}"></span>
    <span class="pr-name">{ar}</span><span class="pr-latin">{latin}</span>{status}</span>
  <span class="pr-num">{_fmt(v)}</span>
  <span class="pr-unit">نداء مرئي في {latest} حتى الآن</span>
  <span class="pr-delta" style="color:{colour}"><span dir="ltr">{delta:+.0f}%</span> <span>{delta_label}</span></span>
  {_spark(series, colour)}<span class="spark-years"><span>{years[0]}</span><span>{latest}</span></span>
  <span class="pr-meta">{'⚠ من البقايا المرئية فقط (الناقلات الرسمية غير مرئية) — ' if pid == 'port2228' else ''}أكثر الأنواع رصداً: <b>{dom[pid][0]}</b> — {_fmt(dom[pid][1])} نداء مرئي</span>
</button>""")

    details = []
    for i, (pid, ar, latin, colour, *_c) in enumerate(PORT_META):
        agg = types[pid]
        mx = max(agg.values()) if agg else 1
        bars = "".join(
            f'<div class="typebar"><span>{TYPE_AR[t]}</span>'
            f'<span class="track"><span class="fill" style="display:block;width:{(agg[t]/mx*100 if mx else 0):.0f}%;background:{colour}"></span></span>'
            f'<span class="v">{_fmt(agg[t])}</span></div>'
            for t in sorted(TYPE_AR, key=lambda t: -agg[t]))
        share = yearly[ar].get(latest, 0) / totals[latest] * 100 if totals[latest] else 0
        # One decimal: whole-percent shares summed to 101% (40+3+58)
        # with no explanation; 39.8+2.5+57.7 reads true, and the note
        # below covers any future 99.9/100.1 rounding residue.
        details.append(f"""<div class="detail" data-detail="{pid}"{' hidden' if i else ''}>
  <h2>{ar} <span class="pr-latin">{latin}</span></h2>
  <p class="sub">تفصيل {latest} — اضغط ميناءً في القائمة للتبديل</p>
  <div class="detail-row"><span class="k">نداءات مرئية {latest}{partial_year_mark}</span><span class="v">{_fmt(yearly[ar].get(latest,0))}</span></div>
  <div class="detail-row"><span class="k">حصته من المرئي على الساحل</span><span class="v">{share:.1f}%</span></div>
  <div class="detail-row"><span class="k">آخر شهر ({last_month}){partial_month_mark}</span><span class="v">{_fmt(pivot[last_month].get(pid,0))} نداء</span></div>
  <div class="detail-row"><span class="k">نداءات مرئية {prev} (سنة كاملة)</span><span class="v">{_fmt(yearly[ar].get(prev,0))}</span></div>
  <p class="tbl-note">الحصة من مجموع المرئي بـAIS على الساحل، لا من الحركة الفعلية؛
  مقرّبة إلى عُشر نقطة مئوية وقد لا يجمع مجموعها 100% تماماً بسبب التقريب.
  {'⚠ بانياس: الناقلات الرسمية غير مرئية في AIS (0 من 381 في تدقيق الفجوة)، فالنوع والحصة يصفان البقايا المرئية لا الميناء.' if pid == 'port2228' else ''}</p>
  <div class="types"><p class="sub">حسب نوع السفينة المرئية — {latest}</p>{bars}</div>
</div>""")

    yrows = "".join(
        f"<tr><td>{y}{partial_year_mark if y == latest else ''}</td>" + "".join(
            f'<td class="num">{_fmt(yearly[ar].get(y,0))}</td>' for _, ar, *_ in PORT_META)
        + f'<td class="num"><b>{_fmt(totals[y])}</b></td></tr>' for y in years)
    months = sorted(pivot)[-12:]
    mrows = "".join(
        f"<tr><td>{mo}{partial_month_mark if mo == last_month else ''}</td>" + "".join(
            f'<td class="num">{_fmt(pivot[mo].get(pid,0))}</td>' for pid, *_ in PORT_META)
        + f'<td class="num"><b>{_fmt(sum(pivot[mo].values()))}</b></td></tr>'
        for mo in reversed(months))
    legend = "".join(
        f'<button type="button" data-toggle="{pid}" aria-pressed="true">'
        f'<span class="dot" style="background:{colour}"></span>{ar}</button>'
        for pid, ar, latin, colour, *_ in PORT_META)
    _yc = yoy.get("coast") or {}
    if _yc.get("growth_pct") is not None:
        growth = _yc["growth_pct"]
        growth_label = (f'مقابل نفس الفترة من {prev} حتى '
                        f'<span dir="ltr">{_esc(yoy["prev_cutoff"])}</span> '
                        f'({_fmt(_yc["prev_same_period"])} نداء) — مقارنة '
                        f'متماثلة الفترة؛ {prev} كاملة {_fmt(_yc["prev_full_year"])}')
    else:
        growth = (totals[latest] - totals[prev]) / totals[prev] * 100 if totals[prev] else 0
        growth_label = f'مقابل {prev} ({_fmt(totals[prev])} نداء)'
    # Coverage caveat must sit adjacent to the headline growth, not
    # buried lower on the page: the base year ramped up inside
    # itself, so the headline is not pure growth. The Jul-Nov
    # post-stabilization comparison (computed above from monthly)
    # is shown beside it in the same card.
    _stab = _stabilized_growth(s, latest, prev)
    if _stab:
        # Per-port breakdown beside the coast figure: the coast number
        # is Latakia-led and Banias (tankers invisible) moves the other
        # way -- hiding that behind one percentage misleads.
        _break = " · ".join(
            f'{ar} <b dir="ltr">{_stab["ports"][pid]["growth_pct"]:+.1f}%</b>'
            + (" (ناقلاته غير مرئية)" if pid == "port2228" else "")
            for pid, ar, *_ in PORT_META
            if _stab["ports"][pid]["growth_pct"] is not None)
        # The intra-year AIS ramp is a documented fact about 2025
        # specifically; asserting it of any future base year would age
        # into a false claim, so other base years get the generic form.
        _ramp = (f'بسنة أساس ({prev}) صعد فيها رصد AIS داخل السنة نفسها، '
                 f'فيخلط نمواً مرئياً بانكشاف تغطية AIS بنسب غير معروفة — '
                 f'لا يُقرأ نمواً فعلياً وحده؛ مقارنة الأشهر الكاملة أعلاه '
                 f'أقل تلوثاً بصعود التغطية وهي الأقرب للنمو المرئي.'
                 if prev == "2025" else
                 f'بسنة أساس ({prev}) قد تختلف فيها تغطية AIS، فيخلط '
                 f'نمواً مرئياً بانكشاف تغطية AIS بنسب غير معروفة — '
                 f'لا يُقرأ نمواً فعلياً وحده.')
        growth_caveat = (
            f'<div class="l stab">مقارنة تموز–تشرين الثاني (أشهر كاملة): '
            f'<b dir="ltr">{_stab["growth_pct"]:+.1f}%</b> '
            f'تموز–تشرين الثاني {latest} مقابل {prev} '
            f'({_fmt(_stab["latest"])} مقابل {_fmt(_stab["prev"])} نداء، '
            f'أشهر كاملة)<br>حسب الميناء: {_break}</div>'
            f'<div class="l caveat">⚠ تحذير تغطية: رقم العنوان أعلاه يقارن '
            f'{_ramp}</div>')
    else:
        growth_caveat = (
            f'<div class="l caveat">⚠ تحذير تغطية: قد يعكس نمو المرئي '
            f'تغيّر تغطية AIS لا الحركة وحدها.</div>')

    audit_rows = "".join(
        f'<tr><td>{_esc(a["label"])}</td><td class="num">{_fmt(a["official"])}</td>'
        f'<td class="num">{_fmt(a["ais_visible"])}</td>'
        f'<td class="num">{a["coverage_pct"]:.1f}%</td>'
        f'<td>{_esc(a["period_note"])}</td></tr>'
        for a in s.get("official_audit", []))
    audit_table = (
        '<div class="panel"><table><caption>تدقيق الفجوة: الرسمي مقابل المرئي بـAIS'
        ' (هيئة الموانئ عبر وكالة سانا SANA)</caption><thead><tr><th>الفترة</th>'
        '<th class="num">رسمي</th><th class="num">مرئي بـAIS</th>'
        '<th class="num">تغطية</th><th>ملاحظة الفترة</th></tr></thead>'
        f'<tbody>{audit_rows}</tbody></table></div>') if audit_rows else ""
    _ban = next((a for a in s.get("official_audit", [])
                 if a.get("ais_visible_field") == "tanker"), None)
    baniyas_note = (
        f' في بانياس تحديداً لم ترَ الإشارة إلا {_fmt(_ban["ais_visible"])} '
        f'ناقلة من {_fmt(_ban["official"])} رسمية في فترة المقارنة '
        f'(تغطية متماثلة ناقلات/ناقلات {_ban["coverage_pct"]:.1f}%) — '
        f'فغياب الناقلات عن AIS هو النتيجة، لا رقم صغير مطمئن.'
        if _ban else "")
    return f"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#04141b">
<title>مؤشر الموانئ السورية — نداءات مرئية بـAIS</title>
<meta name="description" content="حركة الموانئ السورية المرئية بإشارات AIS (نظام التعريف الآلي للسفن): اللاذقية وطرطوس وبانياس، من بيانات منصة PortWatch لصندوق النقد الدولي.">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='7' fill='%2304141b'/%3E%3Ccircle cx='16' cy='13' r='5' fill='none' stroke='%232dd4bf' stroke-width='2.5'/%3E%3Cpath d='M5 24c4-3 7 2 11 0s7 2 11 0' stroke='%2338bdf8' stroke-width='2.5' fill='none' stroke-linecap='round'/%3E%3C/svg%3E">
<style>{CSS}</style></head><body>
<header class="topbar"><div class="wrap">
  <div class="brand"><span class="live"></span>مؤشر الموانئ السورية</div>
  <div class="spacer"></div>
  <span class="chip hide-s">منصة <b>PortWatch</b> لصندوق النقد الدولي (IMF)</span>
  <span class="chip">البيانات حتى <b dir="ltr">{_esc(s['date_max'])}</b></span>
</div></header>

<main class="wrap">
  <div class="head"><div>
    <p class="eyebrow">نداءات مرئية بإشارات AIS · اللاذقية · بانياس · طرطوس</p>
    <h1>كم سفينة ترى الإشارة على الساحل السوري؟</h1>
    <p class="lede">وحدة رصد لحركة الموانئ الثلاثة من إشارات
    <b>AIS — نظام التعريف الآلي للسفن</b>: إشارات تبثّها السفينة بهويتها
    وموقعها وتلتقطها محطات وأقمار، فترى السفنَ المُرسِلة فقط.
    المؤشر يقيس <b>ما تراه الإشارة</b> — لا الحركة الفعلية ولا التجارة —
    والفجوة عن الأرقام الرسمية منشورة لا مخفية.</p>
    <p class="sub2">آخر تحديث: سُحبت البيانات في <span dir="ltr">{_esc(s['fetched_at'][:10])}</span>
    وأحدث يوم رصد فيها <span dir="ltr">{_esc(s['date_max'])}</span>؛ مصدر
    PortWatch يتأخر عادةً نحو خمسة أيام عن اليوم، والتحديث التالي أسبوعي
    كل اثنين — فالفارق تأخّر مصدر، لا تجمّد.</p>
  </div></div>

  <div class="kpis">
    <div class="kpi hot"><div class="n">{_fmt(totals[latest])}</div>
      <div class="l">نداء مرئي في {latest} حتى <span dir="ltr">{_esc(s['date_max'])}</span></div></div>
    <div class="kpi"><div class="n" dir="ltr">{growth:+.1f}%</div>
      <div class="l">{growth_label}</div>{growth_caveat}</div>
    <div class="kpi"><div class="n">{_fmt(totals[years[-3]])}</div>
      <div class="l">نداء مرئي في {years[-3]} (سنة كاملة)</div></div>
    <div class="kpi"><div class="n">{_fmt(s['rows'])}</div>
      <div class="l">صف يومي في المصدر منذ {years[0]} — يُنشر مجمّعاً فقط</div></div>
  </div>

  <div class="console">
    <aside class="panel" aria-label="قائمة الموانئ">
      <h2>الموانئ</h2><p class="sub">اختر ميناءً لتفصيله على الخريطة واللوحة</p>
      {''.join(rows)}
    </aside>
    <div class="panel map-panel"><div class="map-head"><h2>الساحل السوري</h2><span>رصد AIS فضائي</span></div>{_map(yearly, latest)}<div class="map-foot"><span>مساحة الحلقة تقارب نسبة النداءات المرئية {latest} (حد أدنى للرؤية)؛ الرقم في البطاقة هو المرجع</span><span>بانياس: حلقة متقطعة = ناقلات غير مرئية، تغطية شديدة النقص</span></div></div>
    <aside class="panel" aria-label="تفصيل الميناء المختار">{''.join(details)}</aside>
  </div>

  <section aria-labelledby="monthly-h">
    <h2 class="sec" id="monthly-h">الحركة الشهرية منذ 2024</h2>
    <p class="sub2">نداءات مرئية بـAIS كل شهر، مكدّسة حسب الميناء. اضغط اسم ميناء لإخفائه أو إظهاره.</p>
    <div class="panel"><div class="legend">{legend}</div>{_monthly_chart(s['monthly'])}</div>
  </section>

  <section aria-labelledby="tables-h">
    <h2 class="sec" id="tables-h">الأرقام</h2>
    <p class="sub2">نفس البيانات بلا رسم — للتحقق وإعادة الاستخدام.</p>
    <div class="tables">
      <div class="panel"><table><caption>نداءات سنوية مرئية بـAIS</caption>
        <thead><tr><th>السنة</th><th class="num">اللاذقية</th><th class="num">بانياس</th>
        <th class="num">طرطوس</th><th class="num">المجموع</th></tr></thead>
        <tbody>{yrows}</tbody></table><p class="tbl-note">الصفر يعني لا نداء مرئياً مسجلاً في AIS، لا غياب حركة فعلياً.{f' صف {latest} جزئي حتى <span dir="ltr">{_esc(date_max)}</span> فلا يُقارن بسنة كاملة.' if year_partial else ''}</p></div>
      <div class="panel"><table><caption>آخر 12 شهراً</caption>
        <thead><tr><th>الشهر</th><th class="num">اللاذقية</th><th class="num">بانياس</th>
        <th class="num">طرطوس</th><th class="num">المجموع</th></tr></thead>
        <tbody>{mrows}</tbody></table>{f'<p class="tbl-note">شهر {last_month} جزئي حتى <span dir="ltr">{_esc(date_max)}</span> ({_days_word(month_days)}) فلا يُقارن بشهر كامل.</p>' if month_partial else ''}</div>
    </div>
  </section>

  {_unctad_section(s)}
  {_derived_section(s)}

  <section aria-labelledby="method-h">
    <h2 class="sec" id="method-h">كيف تقرأ هذا المؤشر</h2>
    <p class="sub2">حدود القياس جزء من الرقم، لا هامش عليه.</p>
    <div class="method">
      <div class="panel"><h3>ما يقيسه</h3><ul>
        <li><b>نداءات مرئية بـAIS</b> لكل ميناء وكل نوع سفينة؛ المصدر يومي منذ {years[0]} ويُنشر هنا مجمّعاً شهرياً/سنوياً ومشتقات، لا صفوفاً يومية خاماً.</li>
        <li><b>اتجاه الحركة المرصودة</b> عبر الزمن، بسلسلة مستقلة لكل ميناء.</li>
        <li>حجوم استيراد/تصدير <b>تقديرية بنموذج صندوق النقد الدولي (IMF)</b> — لا حمولة فعلية.</li>
      </ul></div>
      <div class="panel"><h3>ما لا يقيسه</h3><ul>
        <li>قيمة البضائع أو وزنها الفعلي أو نوعها.</li>
        <li>سفناً تُطفئ إشارة AIS — وهي كثيرة، خصوصاً ناقلات بانياس.</li>
        <li>التجارة البرية أو الاستهلاك أو النشاط العسكري.</li>
      </ul></div>
    </div>
    {audit_table}
    <div class="note"><b>بانياس والفجوة الرسمية:</b> أرقام بانياس هنا ناقصة بشدة لأن
    ناقلاتها غالباً تُطفئ AIS. الأرقام الرسمية أعلى بكثير من المرصود
    (2,918 سفينة في اللاذقية وطرطوس خلال سنتين، و381 ناقلة في بانياس)
    مقابل ما تلتقطه الإشارة — لذلك يُقرأ المؤشر كاتجاه مرئي، لا كعدد رسمي.{baniyas_note}</div>
  </section>
</main>

<footer><div class="wrap">
  <span dir="ltr">Sources: Kpler; UN Global Platform; <a href="https://portwatch.imf.org" target="_blank" rel="noopener">IMF PortWatch (portwatch.imf.org)</a></span>
  <span>بيانات مجمّعة محوّلة إلى مؤشر مرئي بـAIS (تجميع شهري/سنوي ومشتقات)؛ الخام اليومي لا يُعاد نشره في الشجرة الحالية (مشتقات فقط)؛ التزامات ما قبل إزالته في 2026-12-23 ما زالت تحمله في تاريخ git مع بلاطات Esri مضمّنة قديمة، وبقاؤهما موثق في README ولا يُعاد استخدامهما. إعادة الاستخدام بشروط <a href="https://www.imf.org/en/about/copyright-and-terms" target="_blank" rel="noopener">IMF</a>، والتجاري بإذن مسبق عبر <span dir="ltr">copyright@imf.org</span>.</span>
  <span>مصدر مؤشري الربط: مركز بيانات الأمم المتحدة للتجارة والتنمية (الأونكتاد) — <span dir="ltr">United Nations Trade and Development Data Hub (UNCTAD LSCI/PLSCI)</span>، <a href="https://creativecommons.org/licenses/by/3.0/igo/" target="_blank" rel="noopener">CC BY 3.0 IGO</a>.</span>
  <span dir="ltr">Imagery: Sentinel-2 cloudless by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2016) — CC BY 4.0.</span>
  <span class="spacer"></span>
  <span>سُحبت البيانات <span dir="ltr">{_esc(s['fetched_at'][:10])}</span> · بصمة مصدر الخام <span dir="ltr">{_esc(s['raw_sha256'][:16])}…</span>{f' · بصمة خام الأونكتاد <span dir="ltr">{_esc(s["unctad"]["raw_sha256"][:16])}…</span>' if s.get('unctad') else ''} · للآلة: <span dir="ltr">data/summary.json</span> (الأعداد الدقيقة غير المقرّبة)</span>
</div></footer>

<script>
(function(){{var tiles=document.querySelectorAll('.realmap .tile'),bad=0;
function check(){{if(tiles.length&&bad>tiles.length/2){{var f=document.querySelector('.map-fallback');if(f)f.hidden=false;}}}}
tiles.forEach(function(t){{t.addEventListener('error',function(){{bad++;t.style.display='none';check();}});}});}})();
document.querySelectorAll('[data-select]').forEach(function(btn){{
  btn.addEventListener('click',function(){{
    var pid=btn.getAttribute('data-select');
    document.querySelectorAll('[data-select]').forEach(function(b){{
      b.setAttribute('aria-pressed',String(b===btn));}});
    document.querySelectorAll('[data-detail]').forEach(function(el){{
      el.hidden=el.getAttribute('data-detail')!==pid;}});
    document.querySelectorAll('.map-port,.map-label').forEach(function(el){{
      el.style.opacity=el.getAttribute('data-port')===pid?'':'0.3';}});
    if(window.innerWidth<680){{var d=document.querySelector('[data-detail="'+pid+'"]');if(d)d.scrollIntoView({{behavior:'smooth',block:'start'}});}}
  }});
}});
document.querySelectorAll('[data-toggle]').forEach(function(btn){{
  btn.addEventListener('click',function(){{
    var pid=btn.getAttribute('data-toggle');
    var on=btn.getAttribute('aria-pressed')!=='true';
    btn.setAttribute('aria-pressed',String(on));
    document.querySelectorAll('.seg-'+pid).forEach(function(el){{
      el.style.display=on?'':'none';}});
  }});
}});
</script>
</body></html>"""
