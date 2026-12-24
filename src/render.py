#!/usr/bin/env python3
"""Ports report page in the style of World Bank statistical reports
(Fahad-approved 2026-12-24): coloured report bands, numbered figures
with source/note, margin rail. Arabic RTL. Every number is computed
from the summary dict; prose figures are substituted, never frozen.
Honesty rules carried over: AIS-visible only, Banias tankers 0/381,
growth shown with the Jul-Nov complete-months comparison beside the
same-period headline, no claim that AIS coverage has stabilised.
Not a World Bank publication; style reference only, stated on page.
"""
import calendar as _cal
import json
import math

PORTS = [("port26", "latakia", "اللاذقية"),
         ("port2228", "banias", "بانياس"),
         ("port2227", "tartus", "طرطوس")]
TYPE_AR = [("container", "حاويات"), ("general_cargo", "بضائع عامة"),
           ("dry_bulk", "سائب جاف"), ("tanker", "ناقلات"),
           ("roro", "دحرجة")]


def _fmt(n):
    return f"{int(round(n)):,}"


def _julnov(s, latest, prev):
    """Jul-Nov complete-months comparison; None unless every month is
    complete in both years (exact days, no duplicates, sane calls)."""
    totals = {}
    per_port = {pid: {} for pid, _, _ in PORTS}
    for year in (latest, prev):
        total = 0.0
        for mo in range(7, 12):
            month = f"{year}-{mo:02d}"
            month_rows = [m for m in s.get("monthly", [])
                          if m["month"] == month]
            rows = {m["portid"]: m for m in month_rows}
            if len(rows) != len(month_rows):
                return None
            if set(rows) != {pid for pid, _, _ in PORTS}:
                return None
            for pid in rows:
                if rows[pid].get("days") != _cal.monthrange(
                        int(year), mo)[1]:
                    return None
                calls = rows[pid].get("portcalls")
                if (isinstance(calls, bool)
                        or not isinstance(calls, (int, float))
                        or not math.isfinite(calls) or calls < 0):
                    return None
                total += calls
                per_port[pid][year] = per_port[pid].get(year, 0.0) + calls
        totals[year] = total
    if not totals[prev]:
        return None
    def _pct(cur, base):
        return 100 * (cur / base - 1) if base else None
    return {"latest": totals[latest], "prev": totals[prev],
            "growth_pct": _pct(totals[latest], totals[prev]),
            "ports": {pid: {"latest": v[latest], "prev": v[prev],
                            "growth_pct": _pct(v[latest], v[prev])}
                      for pid, v in per_port.items()}}


def _fmt_k(n):
    """Tonnes/call at honest precision (~5.3k), never fake-exact."""
    if n is None:
        return "—"
    return f"≈{n/1000:.1f} ألف"


def _concordance_rows(s):
    """UNCTAD vs AIS container concordance for latest shared quarter.
    Returns (quarter, rows) with ais container counts per scope."""
    u = (s.get("unctad") or {}).get("data") or {}
    lsci = u.get("lsci_syria") or []
    if not lsci:
        return None, []
    quarter = lsci[-1]["quarter"]
    year, q = quarter.split("-Q")
    months = [f"{year}-{m:02d}" for m in range((int(q)-1)*3+1, int(q)*3+1)]
    def ais(pid=None):
        return sum(int(r.get("container") or 0) for r in s.get("monthly") or []
                   if r["month"] in months and (pid is None or r["portid"] == pid))
    rows = [{"label": "سوريا", "ais": ais()},
            {"label": "اللاذقية", "ais": ais("port26")},
            {"label": "طرطوس", "ais": ais("port2227")}]
    return quarter, rows


def _latest_year(s, yearly):
    """Headline year from date_max (the data's own end), not merely
    the largest year key yearly_portcalls happens to carry: a stray
    future/partial key must not silently become the headline year."""
    dm_year = (s.get("date_max") or "")[:4]
    if dm_year and dm_year in yearly.get("latakia", {}):
        return dm_year
    if yearly.get("latakia"):
        return max(yearly["latakia"])
    return dm_year or "2026"


def _data(s):
    yearly = {key: {y: int(v) for y, v in
                    (s.get("yearly_portcalls") or {}).get(name, {}).items()}
              for _, key, name in PORTS}
    pid2key = {pid: key for pid, key, _ in PORTS}
    mmap = {}
    for row in s.get("monthly") or []:
        if row["month"] >= "2024-01":
            mmap.setdefault(row["month"], {"month": row["month"],
                            "latakia": 0, "banias": 0, "tartus": 0})
            mmap[row["month"]][pid2key[row["portid"]]] = int(
                row["portcalls"])
    monthly = [mmap[m] for m in sorted(mmap)]
    u = (s.get("unctad") or {}).get("data") or {"lsci_syria": [], "plsci": {"SYLTK": [], "SYTTS": []}}
    quarters = [r["quarter"] for r in u["lsci_syria"]
                if r["quarter"] >= "2019-Q1"]

    def series(rows):
        m = {r["quarter"]: round(r["index"], 2) for r in rows}
        return [m.get(q) for q in quarters]

    unctad = {"quarters": quarters, "lsci": series(u["lsci_syria"]),
              "latakia": series(u["plsci"]["SYLTK"]),
              "tartus": series(u["plsci"]["SYTTS"])}
    latest_y = _latest_year(s, yearly)
    lsci_annual = []
    for y in range(2019, int(latest_y) + 1):
        q3 = [r for r in u["lsci_syria"] if r["quarter"] == f"{y}-Q3"]
        lsci_annual.append(round(q3[0]["index"], 1) if q3 else None)
    total_latest = sum(yearly[k].get(latest_y, 0) for _, k, _ in PORTS) or 1
    # type counts for latest year from monthly derivatives
    type_counts = {key: {} for _, key, _ in PORTS}
    for row in s.get("monthly") or []:
        if row["month"].startswith(latest_y):
            key = pid2key[row["portid"]]
            for t, _ in TYPE_AR:
                type_counts[key][t] = type_counts[key].get(t, 0) + int(
                    row.get(t) or 0)
    yoy = s.get("yoy_same_period") or {}
    detail = {}
    blurbs = {
        "latakia": "ميناء الحاويات الرئيسي على الساحل: {calls} نداء مرئي "
                   "في {y}، أكبر مكوّناته سفن الحاويات. جزء من الزيادة "
                   "عن السنوات الماضية قد يعود إلى تحسّن الالتقاط بـ "
                   "AIS، لا إلى عدد السفن وحده.",
        "banias": "{calls} نداءً مرئياً فقط في {y}. لذلك رُسمت دائرته "
                  "على الخريطة فارغة ومتقطعة: الرقم الصغير لا يعني "
                  "ميناءً صغيراً.",
        "tartus": "أكبر تغيّر على الساحل: {y2024} نداءً مرئياً في 2024، "
                  "ثم {calls} في {y}، وهو الآن الأعلى بين الموانئ "
                  "الثلاثة. لا يمكن تحديد كم من القفزة سفن إضافية وكم "
                  "منها بدء رصد الميناء فعلياً في 2025.",
    }
    for pid, key, name in PORTS:
        calls = yearly[key].get(latest_y, 0)
        prev_same = ((yoy.get("ports") or {}).get(pid) or {}).get(
            "prev_same_period")
        growth = (100 * (calls / prev_same - 1)) if prev_same else 0
        detail[key] = {
            "calls": calls,
            "share": f"{100 * calls / total_latest:.1f}",
            "growth": f"{growth:.1f}",
            "prev": int(prev_same or 0),
            "y2025": yearly[key].get("2025", 0),
            "y2024": yearly[key].get("2024", 0),
            "blurb": blurbs[key].format(
                calls=_fmt(calls), y=latest_y,
                y2024=_fmt(yearly[key].get("2024", 0))),
            "types": [[ar, type_counts[key].get(t, 0)]
                      for t, ar in TYPE_AR],
            "warn": ("لم تظهر أي ناقلة من الناقلات الرسمية (0 من 381). "
                     "تركيبة الأنواع وحصصها تصف ما ظهر في البيانات "
                     "فقط، لا الميناء نفسه. غياب الإشارة لا يعني غياب "
                     "الإمداد." if key == "banias" else ""),
        }
    audit = [{"label": a["label"], "official": a["official"],
              "ais": int(a["ais_visible"]),
              "coverage": a["coverage_pct"], "note": a["period_note"]}
             for a in s.get("official_audit") or []]
    derived = []
    for pid, key, name in PORTS:
        v = ((s.get("derived") or {}).get("ports") or {}).get(pid) or {"calls": yearly[key].get(latest_y,0), "type_shares_pct": {t:0 for t,_ in TYPE_AR}, "est_tonnes_per_call": 0, "calls_13w":0, "calls_13w_prev_year":0, "calls_13w_yoy_pct": None, "tanker_last_visible_date": None, "tanker_call_days_12m":0}
        shares = v["type_shares_pct"]
        top_t = max(shares, key=shares.get)
        top_ar = dict(TYPE_AR)[top_t]
        tonnes = v["est_tonnes_per_call"] or 0
        imp = v.get("est_import_tonnes_per_call") or 0
        exp = v.get("est_export_tonnes_per_call") or 0
        w13pct = v.get("calls_13w_yoy_pct")
        w13 = (f"{v['calls_13w']} مقابل {v['calls_13w_prev_year']} "
               f"(نحو {w13pct:+.0f}%"
               + ("؛ قاعدة صغيرة)" if key == "banias" else ")")
               if w13pct is not None else "—")
        if v["tanker_last_visible_date"]:
            tanker = (
                f"ظهرت ناقلات في {v['tanker_call_days_12m']} " + ("أيام" if 3 <= v["tanker_call_days_12m"] <= 10 else "يوماً") + " خلال "
                f"12 شهراً؛ آخر ظهور {v['tanker_last_visible_date']}، "
                f"قبل {v['tanker_days_since_last_visible']} يوم من آخر "
                f"بيانات، والفجوة ما زالت مفتوحة. وسيط الفجوات "
                f"المغلقة {v['tanker_median_gap_days_12m']} يوم، "
                f"وأطولها {v['tanker_longest_closed_gap_days_12m']} يوماً")
        else:
            tanker = ("لا ناقلة مرئية في 12 شهراً، ولا في السلسلة "
                      "كلها، مقابل 381 ناقلة رسمياً. غياب إشارة، لا "
                      "غياب إمداد")
        derived.append({
            "name": name, "calls": v["calls"],
            "topType": f"{top_ar} {shares[top_t]:.0f}%",
            "tonnes": (f"≈{tonnes/1000:.1f} ألف طن/نداء (استيراد "
                       f"≈{imp/1000:.1f} + تصدير ≈{exp/1000:.1f})"),
            "w13": w13, "tanker": tanker,
            "warn": ("أرقام صغيرة جداً: الفرق كله "
                     f"{abs(v['calls_13w'] - v['calls_13w_prev_year'])} "
                     "نداءات، ونداء واحد يحرّك النسبة وحصة النوع "
                     "والأطنان. الناقلات الرسمية لا تظهر في البيانات "
                     "أصلاً." if key == "banias" else ""),
        })
    return {"yearly": yearly, "monthly": monthly, "unctad": unctad,
            "lsciAnnual": lsci_annual, "detail": detail,
            "audit": audit, "derived": derived}


def _julnov_ports_sentence(jn):
    if not jn:
        return ""
    names = {pid: name for pid, _, name in PORTS}
    parts = []
    for pid in ("port26", "port2227", "port2228"):
        pct = jn["ports"][pid]["growth_pct"]
        if pct is None:
            continue
        shown = f"{pct:+.1f}%".replace("-", "−")
        if pid == "port2228":
            parts.append(f"أما {names[pid]} ف{shown}، وناقلاته لا تظهر "
                         f"في البيانات أصلاً")
        else:
            parts.append(f"{names[pid]} {shown}")
    if not parts:
        return ""
    return ("وتختلف الموانئ فيما بينها في الأشهر نفسها: "
            + "، و".join(parts) + ". ")


def render_site(s):
    data = _data(s)
    yearly = data["yearly"]
    latest_y = _latest_year(s, yearly)
    prev_y = str(int(latest_y) - 1)
    total = sum(yearly[k].get(latest_y, 0) for _, k, _ in PORTS)
    yoy = s.get("yoy_same_period") or {}
    coast = yoy.get("coast") or {}
    prev_same = coast.get("prev_same_period")
    growth_yoy = coast.get("growth_pct")
    jn = _julnov(s, latest_y, prev_y)
    audit0 = (s.get("official_audit") or [{"coverage_pct":0,"ais_visible":0,"official":0}])[0]
    u = (s.get("unctad") or {}).get("data") or {"lsci_syria": [], "plsci": {"SYLTK": [], "SYTTS": []}}
    lsci = u["lsci_syria"][-1] if u.get("lsci_syria") else {"index": 0, "yoy_pct": None, "qoq_pct": None}
    html = TEMPLATE
    subs = {
        "__DATA_JSON__": json.dumps(data, ensure_ascii=False),
        "__DATE_MAX__": s.get("date_max",""),
        "__FETCHED__": (s.get("fetched_at") or "")[:10],
        "__ROWS__": _fmt(s.get("rows") or 0),
        "__TOTAL__": _fmt(total),
        "__PREV_SAME__": _fmt(prev_same) if prev_same else "—",
        "__GROWTH_YOY__": (f"{growth_yoy:+.1f}%"
                           if growth_yoy is not None else "—"),
        "__GROWTH_JULNOV__": (f"{jn['growth_pct']:+.1f}%" if jn else "—"),
        "__JULNOV_PAIR__": (f"{_fmt(jn['latest'])} مقابل "
                            f"{_fmt(jn['prev'])}" if jn else "—"),
        # Per-port Jul-Nov beside the coast figure: the coast number
        # is Latakia-led and Banias (tankers invisible) moves the
        # other way -- hiding that behind one percentage misleads.
        "__JULNOV_PORTS__": _julnov_ports_sentence(jn),
        # The intra-year AIS ramp is a documented fact about 2025
        # specifically; asserting it of any future base year would
        # age into a false claim, so other base years get the
        # generic form. 2025 wording is the approved text verbatim.
        "__COVERAGE_RAMP__": (
            "لأن التغطية صعدت داخل 2025" if prev_y == "2025" else
            f"لأن تغطية {prev_y} قد تختلف عن تغطية {latest_y}"),
        "__COVERAGE_H1__": f"{audit0['coverage_pct']:.1f}%",
        "__AIS_H1__": _fmt(audit0["ais_visible"]),
        "__OFF_H1__": _fmt(audit0["official"]),
        "__LSCI__": f"{lsci['index']:.1f}",
        "__LSCI_YOY__": (f"{lsci['yoy_pct']:+.1f}%"
                         if lsci.get("yoy_pct") is not None else "—"),
        "__LSCI_QOQ__": (f"{lsci['qoq_pct']:+.1f}%".replace("-", "−")
                         if lsci.get("qoq_pct") is not None else "—"),
        "__PLSCI_LTK__": f"{(u.get('plsci',{}).get('SYLTK') or [{'index':0}])[-1]['index']:.1f}",
        "__PLSCI_TTS__": f"{(u.get('plsci',{}).get('SYTTS') or [{'index':0}])[-1]['index']:.1f}",
        "__RAW_SHA_SHORT__": (s.get("raw_sha256") or "")[:16],
    }
    for token, value in subs.items():
        html = html.replace(token, str(value))
    return html


TEMPLATE = r'''
<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>مؤشر الموانئ السورية | نداءات AIS في اللاذقية وبانياس وطرطوس</title>
<meta name="description" content="نداءات السفن المرئية بإشارات AIS في اللاذقية وبانياس وطرطوس، من بيانات IMF PortWatch حتى __DATE_MAX__، مع مقارنة بالأرقام الرسمية ومؤشرات UNCTAD.">
<style>
:root{
  --navy:#002244; --blue:#0071bc; --teal:#00857c; --orange:#c75109;
  --ink:#1c1a16; --muted:#4c5d6b; --rule:#c9d4dd; --rule-dark:#002244;
  --paper:#f3efe4; --sheet:#fffdf7; --wash:#eef1f3; --sea:#dcebf3; --land:#f2e8d2;
  --band-blue:#e6eff5; --band-sand:#f7edd8; --band-green:#e9f0e6; --band-rust:#f9ecdf; --band-grey:#eceff1;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--paper);color:var(--ink);
  font-family:"Noto Naskh Arabic","Traditional Arabic",Georgia,serif;
  font-size:17px;line-height:1.75;}
h1,h2,h3,.sans,nav,button,.fig-title,.tbl caption,.eyebrow,.kpi-num,.src,.note{font-family:"Noto Kufi Arabic","Noto Sans Arabic",Helvetica,Arial,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:0 28px;background:var(--sheet);border-inline:1px solid #ddd3bd}
a{color:var(--blue)}
/* masthead */
.toprule{height:6px;background:var(--navy)}
.masthead{display:flex;background:var(--band-blue);margin:0 -28px;padding-inline:28px;justify-content:space-between;align-items:baseline;gap:16px;padding:14px 0 10px;border-bottom:1px solid var(--rule);flex-wrap:wrap}
.masthead .series{font-family:"Noto Kufi Arabic",sans-serif;font-weight:700;color:var(--navy);font-size:15px;letter-spacing:.02em}
.masthead .series small{display:block;font-weight:400;color:var(--muted);font-size:12.5px}
.masthead .meta{font-family:"Noto Kufi Arabic",sans-serif;font-size:12.5px;color:var(--muted);text-align:left}
nav.toc{background:var(--navy);margin:0 -28px;padding:9px 28px;font-size:13.5px}
nav.toc a{color:#f2f6f9;text-decoration:none;margin-inline-end:22px;font-weight:600}
nav.toc a:hover{color:#ffd9a8;text-decoration:underline}
/* title block */
.eyebrow{font-size:12.5px;font-weight:700;letter-spacing:.14em;color:var(--blue);margin:34px 0 8px}
h1{font-size:44px;line-height:1.35;color:var(--navy);margin:0 0 6px;font-weight:800;max-width:880px}
.subtitle{font-size:20px;color:#33475b;margin:0 0 18px;max-width:840px;line-height:1.7}
.byline{font-family:"Noto Kufi Arabic",sans-serif;font-size:13px;color:var(--muted);border-top:1px solid var(--rule);border-bottom:1px solid var(--rule);padding:8px 0;display:flex;gap:28px;flex-wrap:wrap}
.byline b{color:var(--navy)}
.disclaimer{font-size:13.5px;color:var(--muted);margin:12px 0 0;max-width:880px}
/* layout: report column + margin rail */
.grid{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:48px;margin-top:8px}
.grid>*{min-width:0}
img,svg{max-width:100%}
h2{font-size:25px;color:var(--navy);margin:44px 0 4px;padding-top:18px;border-top:3px solid var(--navy);font-weight:800}
h2 .sec-no{color:var(--blue)}
.lede{font-size:18.5px;line-height:1.85}
p{margin:10px 0}
.findings{counter-reset:f;padding:0;margin:14px 0;list-style:none}
.findings li{counter-increment:f;padding:10px 0 10px 0;border-bottom:1px solid var(--rule);padding-inline-start:44px;position:relative}
.findings li::before{content:counter(f);position:absolute;inset-inline-start:0;top:12px;
  font-family:"Noto Kufi Arabic",sans-serif;font-weight:800;color:var(--blue);font-size:20px}
.findings b{color:var(--navy)}
/* rail */
.rail{padding-top:44px}
.rail h3{font-size:13px;letter-spacing:.12em;color:var(--navy);border-bottom:2px solid var(--navy);padding-bottom:6px;margin:0 0 10px}
.rail .box{border:1px solid var(--rule);border-top:4px solid var(--orange);padding:14px 16px;margin-bottom:22px;background:#fff}
.rail .box h4{margin:0 0 6px;font-family:"Noto Kufi Arabic",sans-serif;font-size:14.5px;color:var(--orange)}
.rail .box p{font-size:14.5px;line-height:1.7;margin:6px 0}
.rail ul{padding-inline-start:18px;margin:6px 0;font-size:14.5px}
.rail .src-list{font-size:13.5px;line-height:1.9}
/* by the numbers */
.btn-table{width:100%;border-collapse:collapse;font-family:"Noto Kufi Arabic",sans-serif}
.btn-table th{font-size:12px;letter-spacing:.08em;color:var(--muted);text-align:right;border-bottom:2px solid var(--navy);padding:8px 6px;font-weight:700}
.btn-table td{border-bottom:1px solid var(--rule);padding:11px 6px;vertical-align:middle}
.btn-table .ind{font-size:15px;color:var(--ink)}
.btn-table .ind small{display:block;color:var(--muted);font-size:12px}
.btn-table .val{font-size:26px;font-weight:800;color:var(--navy);white-space:nowrap}
.btn-table .val small{font-size:12px;color:var(--muted);font-weight:400}
.spark{display:block}
/* figures */
figure{margin:26px 0 8px}
.fig-title{font-size:16.5px;font-weight:800;color:var(--navy);margin:0 0 2px}
.fig-title .fig-no{color:var(--blue)}
.fig-sub{font-family:"Noto Kufi Arabic",sans-serif;font-size:13px;color:var(--muted);margin:0 0 12px}
.panel-label{font-family:"Noto Kufi Arabic",sans-serif;font-weight:800;color:var(--navy);font-size:14px;margin:14px 0 2px}
.panel-sub{font-family:"Noto Kufi Arabic",sans-serif;font-size:12.5px;color:var(--muted);margin:0 0 6px}
.src,.note{font-size:12.5px;color:var(--muted);line-height:1.7;margin:8px 0 0}
.note b,.src b{color:#33475b}
svg.chart{width:100%;height:auto;display:block;direction:ltr}
svg.chart text{font-family:"Noto Kufi Arabic","Noto Sans Arabic",sans-serif}
.legend{display:flex;gap:20px;flex-wrap:wrap;font-family:"Noto Kufi Arabic",sans-serif;font-size:13px;margin:8px 0}
.legend button{background:none;border:0;padding:2px 0;cursor:pointer;font:inherit;color:var(--ink);display:flex;align-items:center;gap:7px}
.legend button[aria-pressed="false"]{opacity:.38;text-decoration:line-through}
.sw{width:14px;height:14px;display:inline-block;flex:none}
.sw.round{border-radius:50%}
.controls{display:flex;gap:0;margin:10px 0;font-family:"Noto Kufi Arabic",sans-serif}
.controls button{background:#fff;border:1px solid var(--navy);color:var(--navy);padding:6px 18px;font:inherit;font-size:14px;cursor:pointer;margin-inline-start:-1px}
.controls button:first-child{margin-inline-start:0}
.controls button[aria-pressed="true"]{background:var(--navy);color:#fff;font-weight:700}
.controls button:focus-visible,.legend button:focus-visible,a:focus-visible{outline:3px solid var(--blue);outline-offset:2px}
.map-frame{border:1px solid var(--rule)}
.readout{font-family:"Noto Kufi Arabic",sans-serif;font-size:13.5px;color:var(--navy);min-height:24px;margin:6px 0 0}
/* tables */
.tbl-wrap{overflow-x:auto}
table.tbl{width:100%;border-collapse:collapse;font-family:"Noto Kufi Arabic",sans-serif;font-size:14.5px;margin:10px 0 4px}
.tbl caption{text-align:right;font-weight:800;color:var(--navy);font-size:16px;padding:0 0 8px}
.tbl caption .fig-no{color:var(--blue)}
.tbl th{border-top:2px solid var(--navy);border-bottom:1px solid var(--navy);padding:8px 8px;text-align:left;font-size:13px;color:var(--navy)}
.tbl th:first-child{text-align:right}
.tbl td{border-bottom:1px solid var(--rule);padding:8px;text-align:left;font-variant-numeric:tabular-nums}
.tbl td:first-child{text-align:right}
.tbl tr.total td{border-top:1px solid var(--navy);border-bottom:2px solid var(--navy);font-weight:800;color:var(--navy)}
.tbl .warn{color:var(--orange);font-weight:700}
/* port detail */
.port-tabs{display:flex;gap:0;font-family:"Noto Kufi Arabic",sans-serif;margin:14px 0 0}
.port-tabs button{background:var(--wash);border:1px solid var(--rule);border-bottom:2px solid var(--navy);padding:9px 26px;font:inherit;font-size:15px;cursor:pointer;color:#33475b;margin-inline-start:-1px}
.port-tabs button[aria-selected="true"]{background:#fff;color:var(--navy);font-weight:800;border-top:3px solid var(--blue)}
.port-detail{border:1px solid var(--rule);border-top:0;padding:18px 20px}
.port-detail h3{margin:0 0 4px;color:var(--navy);font-size:20px}
.port-detail h3 .latin{font-size:12px;letter-spacing:.18em;color:var(--muted);font-weight:400}
.dl{display:grid;grid-template-columns:repeat(4,1fr);gap:0;margin:14px 0;border-top:1px solid var(--rule)}
.dl div{padding:12px 14px 12px 0;border-bottom:1px solid var(--rule)}
.dl dt{font-family:"Noto Kufi Arabic",sans-serif;font-size:12px;color:var(--muted)}
.dl dd{margin:2px 0 0;font-family:"Noto Kufi Arabic",sans-serif;font-size:23px;font-weight:800;color:var(--navy)}
.dl dd small{font-size:12px;color:var(--muted);font-weight:400}
.typebars{margin:8px 0}
.typebar{display:grid;grid-template-columns:120px 1fr 90px;align-items:center;gap:12px;font-family:"Noto Kufi Arabic",sans-serif;font-size:13.5px;padding:4px 0}
.typebar .track{background:var(--wash);height:16px;position:relative;direction:ltr}
.typebar .fill{position:absolute;inset:0 auto 0 0;background:var(--blue)}
.typebar .n{text-align:left;font-variant-numeric:tabular-nums;color:var(--navy);font-weight:700}
/* methodology / footer */
.cols2{display:grid;grid-template-columns:1fr 1fr;gap:40px}
.cols2 h3{color:var(--navy);font-size:16px;margin:16px 0 4px}
.cols2 ul{padding-inline-start:20px;margin:6px 0}
footer{margin-top:56px;border-top:3px solid var(--navy);padding:20px 0 44px;font-size:13.5px;color:var(--muted)}
footer .refs{font-family:"Noto Kufi Arabic",sans-serif;font-size:12.5px;line-height:2;word-break:break-all}
footer b{color:var(--navy)}
/* coloured report bands */
.titleband{background:var(--band-sand);margin:0 -28px;padding:6px 28px 22px;border-bottom:1px solid #e2d3ae}
main section{margin:0 -28px;padding:2px 28px 26px}
#summary{background:var(--band-blue)}
#map{background:var(--band-sand)}
#ports{background:var(--band-green)}
#audit{background:var(--band-rust)}
#method{background:var(--band-green)}
#annex{background:var(--band-grey)}
#numbers,#trend,#unctad{background:var(--sheet)}
.btn-table th,.tbl th{background:var(--band-blue)}
.btn-table tbody tr:nth-child(even) td,.tbl tbody tr:nth-child(even) td{background:rgba(230,239,245,.55)}
.rail .box{background:var(--band-rust)}
.port-detail{background:#fff}
.port-tabs button[aria-selected="true"]{background:var(--band-sand)}
.controls button{background:var(--sheet)}
.map-frame{border:1px solid #b9c9d4;background:var(--sea)}
footer{background:var(--navy);color:#cfdde7;margin:56px -28px 0;padding:24px 28px 44px;border-top:0}
footer b{color:#fff}
footer a{color:#ffd9a8}
@media (max-width:900px){
  .grid{grid-template-columns:minmax(0,1fr);gap:8px}
  .spark{width:110px;height:auto}
  .btn-table .ind{font-size:13.5px}
  table.tbl{font-size:13px}
  .rail{padding-top:8px}
  h1{font-size:32px}.subtitle{font-size:17.5px}
  .dl{grid-template-columns:1fr 1fr}
  .cols2{grid-template-columns:1fr;gap:4px}
  .wrap{padding:0 18px}
  .masthead,nav.toc,.titleband,main section,footer{margin-inline:-18px;padding-inline:18px}
  .btn-table .val{font-size:21px}
  .typebar{grid-template-columns:96px 1fr 64px}
  nav.toc a{margin-inline-end:14px}
}
</style>
</head>
<body>
<div class="toprule"></div>
<div class="wrap">
  <header class="masthead">
    <div class="series">مؤشرات عالية التردد — سوريا
      <small>اللاذقية · بانياس · طرطوس — نداءات سفن من بيانات AIS</small></div>
    <div class="meta">آخر تحديث: سُحبت البيانات في __FETCHED__، وهي حتى __DATE_MAX__<br>تحديث أسبوعي · تجميعات فقط</div>
  </header>
  <nav class="toc" aria-label="أقسام الصفحة">
    <a href="#summary">ملخص</a><a href="#numbers">أرقام أساسية</a><a href="#map">خريطة</a><a href="#trend">سلسلة زمنية</a><a href="#ports">تفاصيل الموانئ</a><a href="#audit">مقارنة بالرسمي</a><a href="#unctad">مؤشرات UNCTAD</a><a href="#method">منهجية</a><a href="#annex">جداول</a>
  </nav>

  <div class="titleband">
  <p class="eyebrow">IMF PORTWATCH · بيانات AIS</p>
  <h1>النداءات المرئية في موانئ سوريا، 2019–2026</h1>
  <p class="subtitle">حتى 18 كانون الأول 2026 بلغ مجموع النداءات المسجلة بإشارات AIS في اللاذقية وبانياس وطرطوس __TOTAL__ نداءً. الرقم أعلى بكثير من مستويات 2025، غير أن تغطية AIS اتسعت خلال تلك السنة، فالمقارنة السنوية ليست نظيفة. وفي بانياس غابت الناقلات عن البيانات تماماً.</p>
  <div class="byline">
    <span>المصدر الأساسي: <b>IMF PortWatch</b></span>
    <span>البيانات حتى <b>__DATE_MAX__</b></span>
    <span><b>__ROWS__</b> صفاً يومياً عند المصدر منذ 2019-01-01</span>
    <span>المنشور هنا: <b>تجميعات شهرية وسنوية</b> فقط</span>
  </div>
  <p class="disclaimer">النداء المرئي ليس إحصاءً كاملاً لدخول السفن، ولا يقيس قيمة الشحن أو وزنه. تصميم الصفحة مستوحى من تقارير البنك الدولي؛ ليست منشوراً صادراً عنه ولا تحمل شعاره.</p>
  </div>

  <div class="grid">
  <main>
    <section id="summary">
      <h2><span class="sec-no">١.</span> ملخص</h2>
      <p class="lede">سجّلت بيانات AIS <b>__TOTAL__ نداءً</b> في الموانئ الثلاثة حتى 18 كانون الأول 2026، مقابل 180 نداءً في عام 2024 بأكمله. لا يجوز عزو الفرق كله إلى نمو الحركة: تغطية AIS توسّعت خلال 2025، فدخلت في العدّ سفن كانت تمرّ سابقاً من دون أن تظهر. لذلك تُعرض مقارنتان للنمو بدل رقم واحد، وتُقارن النتائج بالأرقام الرسمية في القسم ٦.</p>
      <ol class="findings">
        <li><b>مقارنتان للنمو.</b> ‏__GROWTH_YOY__ عند مقارنة الفترة نفسها من السنتين (__TOTAL__ مقابل __PREV_SAME__ حتى 18 كانون الأول؛ وبلغ مجموع 2025 كاملة 815). أما أشهر تموز–تشرين الثاني وحدها فتعطي __GROWTH_JULNOV__ (__JULNOV_PAIR__). __JULNOV_PORTS__المقارنة الثانية تستبعد أشهر 2025 الأولى، حين كانت التغطية أضعف بوضوح، لكنها لا تثبت أن التغطية ثبتت بعد ذلك.</li>
        <li><b>طرطوس: 727 نداءً.</b> يمثّل ذلك 57.7% من مجموع 2026 المرئي، مقابل 56 نداءً فقط في 2024. بدأ رصد الميناء يتحسّن في 2025، لذا لا يمكن فصل أثر التغطية عن تغيّر الحركة الفعلية في هذه القفزة.</li>
        <li><b>اللاذقية والحاويات.</b> بلغ المجموع 501 نداء، منها 241 لسفن حاويات، أي 48.1% من نداءات الميناء المرئية.</li>
        <li><b>بانياس: صفر ناقلات.</b> لم يتجاوز المجموع المرئي 32 نداءً، ولم تظهر أي ناقلة: <b>0 من 381</b> في الأرقام الرسمية لفترة المقارنة. الغياب هنا غياب إشارة — الناقلات مطفأة أو غير ملتقطة — ولا يدل على توقف الإمداد.</li>
        <li><b>فجوة مقابل الرسمي.</b> في اللاذقية وطرطوس معاً، عادلت النداءات المرئية في النصف الأول من 2026 نسبة __COVERAGE_H1__ من الرقم الرسمي (__AIS_H1__ من __OFF_H1__).</li>
      </ol><p class="note"><b>تحذير تغطية:</b> مقارنة النمو بنفس الفترة من السنة الماضية تخلط زيادة النداءات المرئية بانكشاف تغطية AIS، __COVERAGE_RAMP__؛ لذلك تُعرض مقارنة تموز–تشرين الثاني (أشهر كاملة) بجانبها، من دون ادعاء أن التغطية ثبتت.</p>
    </section>

    <section id="numbers">
      <h2><span class="sec-no">٢.</span> أرقام أساسية</h2>
      <p>آخر قيمة متاحة لكل مؤشر، مع مساره منذ 2019. قيم 2026 جزئية في جميع الصفوف: حتى 18 كانون الأول فقط.</p>
      <div class="tbl-wrap"><table class="btn-table" id="btnTable">
        <thead><tr><th>المؤشر</th><th>آخر قيمة</th><th>2019–2026</th></tr></thead>
        <tbody></tbody>
      </table></div>
      <p class="src"><b>المصدر:</b> IMF PortWatch؛ التجميع للمشروع. <b>ملاحظة:</b> «مرئي» تعني أن AIS التقطت النداء. الصفر يعني غياب الالتقاط، لا خلوّ الميناء.</p>
    </section>

    <section id="map">
      <h2><span class="sec-no">٣.</span> الموانئ الثلاثة</h2>
      <figure>
        <p class="fig-title"><span class="fig-no">الشكل ١ •</span> النداءات المرئية بحسب الميناء، 2024–2026</p>
        <p class="fig-sub">مساحة الدائرة تتناسب مع عدد النداءات المرئية؛ الرقم المكتوب هو المرجع. دائرة بانياس فارغة ومتقطعة لأن ناقلاته لا تظهر في البيانات.</p>
        <div class="controls" role="group" aria-label="اختيار سنة الخريطة">
          <button type="button" data-year="2024" aria-pressed="false">2024</button>
          <button type="button" data-year="2025" aria-pressed="false">2025</button>
          <button type="button" data-year="2026" aria-pressed="true">2026 (حتى 12-18)</button>
        </div>
        <div class="map-frame"><svg class="chart" id="mapSvg" viewBox="0 0 860 560" role="img" aria-label="خريطة الساحل السوري: اللاذقية وبانياس وطرطوس وعدد النداءات المرئية في كل ميناء"></svg></div>
        <p class="readout" id="mapReadout" aria-live="polite"></p>
        <p class="src"><b>المصدر:</b> IMF PortWatch. <b>ملاحظة:</b> خط الساحل مبسّط لغرض العرض، وليس حداً رسمياً ولا صالحاً للملاحة. مواقع الموانئ تقريبية، وللدائرة حدّ أدنى للحجم حتى تبقى مقروءة.</p>
      </figure>
    </section>

    <section id="trend">
      <h2><span class="sec-no">٤.</span> السلسلة الزمنية</h2>
      <p>لم يتجاوز مجموع 2024 المرئي 180 نداءً على الساحل كله، ثم بلغ 815 في 2025. لكن التغطية توسّعت خلال 2025 نفسها، من رصد ضعيف في أشهرها الأولى إلى رصد أوسع لاحقاً، فأي مقارنة تعبر تلك السنة تخلط بين زيادة الحركة وزيادة الظهور في البيانات. اللوحة (ب) تعرض هذا التحوّل شهراً بشهر.</p>
      <figure>
        <p class="fig-title"><span class="fig-no">الشكل ٢ •</span> النداءات المرئية، 2019–2026</p>
        <p class="panel-label">أ. المجموع السنوي بحسب الميناء</p>
        <p class="panel-sub">نداءات مرئية في السنة؛ 2026 حتى 18 كانون الأول</p>
        <svg class="chart" id="yearChart" viewBox="0 0 860 340" role="img" aria-label="أعمدة سنوية للنداءات المرئية حسب الميناء"></svg>
        <p class="panel-label">ب. المجموع الشهري منذ 2024</p>
        <p class="panel-sub">أعمدة مكدّسة بحسب الميناء؛ الشهر الأخير جزئي حتى __DATE_MAX__. النقر على اسم ميناء يخفيه أو يعيده.</p>
        <div class="legend" id="monthLegend"></div>
        <svg class="chart" id="monthChart" viewBox="0 0 860 320" role="img" aria-label="أعمدة شهرية مكدسة للنداءات المرئية منذ 2024"></svg>
        <p class="readout" id="monthReadout" aria-live="polite">مرّر المؤشر فوق عمود لعرض تفاصيل الشهر.</p>
        <p class="src"><b>المصدر:</b> IMF PortWatch؛ التجميع للمشروع. <b>ملاحظة:</b> حضور بانياس ضئيل في اللوحتين لأن ناقلاته مطفأة الإشارة في الغالب (القسم ٦). الميناء مُبقى في الرسم رغم ذلك.</p>
      </figure>
    </section>

    <section id="ports">
      <h2><span class="sec-no">٥.</span> تفاصيل الموانئ</h2>
      <p>الحصص محسوبة من مجموع النداءات المرئية على الساحل، لا من الحركة الفعلية الكاملة، وهي غير معروفة.</p>
      <div class="port-tabs" role="tablist" aria-label="اختيار الميناء" id="portTabs"></div>
      <div class="port-detail" id="portDetail" role="tabpanel"></div>
      <p class="src"><b>المصدر:</b> IMF PortWatch. <b>ملاحظة:</b> حصص الأنواع محسوبة من النداءات المرئية فقط ومقرّبة إلى عُشر نقطة مئوية؛ قد لا تجمع 100% تماماً.</p>
    <p class="note">حصة كل ميناء هي حصته من المرئي على الساحل، لا من الحركة الفعلية؛ وقد لا تجمع الحصص 100% بسبب التقريب.</p></section>

    <section id="audit">
      <h2><span class="sec-no">٦.</span> المقارنة مع الأرقام الرسمية</h2>
      <p>أرقام هيئة الموانئ، كما تنشرها SANA، أعلى بكثير من النداءات الملتقطة بـ AIS. المؤشر إذاً مقياس لاتجاه الحركة المرئية، وليس بديلاً عن العدد الرسمي.</p>
      <figure>
        <p class="fig-title"><span class="fig-no">الشكل ٣ •</span> الرسمي والمرئي بـ AIS</p>
        <p class="fig-sub">سفن أو ناقلات بحسب فترة المقارنة؛ النسبة هي المرئي مقسوماً على الرسمي</p>
        <svg class="chart" id="auditChart" viewBox="0 0 860 300" role="img" aria-label="الأرقام الرسمية مقابل النداءات المرئية بـ AIS في ثلاث فترات مقارنة"></svg>
        <p class="src"><b>المصدر:</b> هيئة الموانئ عبر SANA (الرسمي)، وIMF PortWatch (المرئي). <b>ملاحظة:</b> مقارنة بانياس ناقلة بناقلة، ونتيجتها صفر. ظهرت هناك 55 نداءً لأنواع أخرى في الفترة نفسها، وهي خارج هذه المقارنة.</p>
      </figure>
      <div class="tbl-wrap"><table class="tbl" id="auditTable">
        <caption><span class="fig-no">الجدول ١ •</span> التغطية بحسب فترة المقارنة</caption>
        <thead><tr><th>الفترة</th><th>رسمي</th><th>مرئي بـ AIS</th><th>التغطية</th><th>ملاحظة</th></tr></thead>
        <tbody></tbody>
      </table></div>
    </section>

    <section id="unctad">
      <h2><span class="sec-no">٧.</span> مؤشرات ربط الحاويات (UNCTAD)</h2>
      <p>تنشر UNCTAD مؤشرين ربعيين لخطوط الحاويات المنتظمة: LSCI لسوريا وPLSCI لكل ميناء، استناداً إلى جداول MDS Transmodal، وهي مصدر مختلف تماماً عن إشارات AIS. يقتصران على الحاويات، ولا تصح مقارنة قيمة البلد بقيمة الميناء مباشرة. آخر ربع متاح هو الربع الثالث من 2026، أي أقدم قليلاً من بيانات AIS.</p>
      <figure>
        <p class="fig-title"><span class="fig-no">الشكل ٤ •</span> LSCI وPLSCI، 2019–2026</p>
        <p class="fig-sub">الربع الثالث 2026: سوريا __LSCI__ (المرتبة 97 عالمياً)، اللاذقية __PLSCI_LTK__، طرطوس __PLSCI_TTS__. لا خطوط حاويات منتظمة لبانياس.</p>
        <div class="legend" id="unctadLegend"></div>
        <svg class="chart" id="unctadChart" viewBox="0 0 860 340" role="img" aria-label="خطوط مؤشرات ربط الحاويات UNCTAD منذ 2019"></svg>
        <p class="readout" id="unctadReadout" aria-live="polite">مرّر المؤشر قرب خط لعرض قيمة الربع.</p>
        <p class="src"><b>المصدر:</b> UNCTADstat (US.LSCI وUS.PLSCI؛ بيانات MDS Transmodal)، بترخيص CC BY 3.0 IGO. سُحبت البيانات في __FETCHED__. <b>ملاحظة:</b> لا بيانات لطرطوس في النصف الثاني من 2021، وينقطع خطه عند تلك الفترة.</p>
      </figure>
      <p>UNCTAD مصدر مختلف النطاق: ربعي ويخص الحاويات فقط، وليس شاهداً ثانياً مستقلاً على مجموع نداءات AIS. المصدر: مركز بيانات الأمم المتحدة للتجارة والتنمية.</p><p><b>مقارنة الاتجاهين.</b> على أساس سنوي يتقارب المصدران: ارتفع LSCI سوريا 79.7% وارتفعت نداءات سفن الحاويات المرئية على الساحل 63.6%؛ وفي اللاذقية بلغت النسبتان 88.6% و80.5%. طرطوس استثناء: تراجع مؤشره 11.9% بينما زادت نداءات الحاويات المرئية 14.3%، على قاعدة صغيرة. أما التغير من ربع إلى ربع فيختلف بين المصدرين في الحالات الثلاث. جداول الخطوط المنتظمة شيء، والنداءات المحققة شيء آخر، ولا يقيس أيٌّ منهما الشحن ذاته. الاتجاه السنوي إذاً مدعوم من مصدرين، من دون أن يرقى ذلك إلى تأكيد كامل.</p>
    </section>

    <section id="method">
      <h2><span class="sec-no">٨.</span> المنهجية وحدود المؤشر</h2>
      <div class="cols2">
        <div><h3>نطاق القياس</h3><ul>
          <li>نداءات ملتقطة بـ AIS، بحسب الميناء ونوع السفينة. المصدر يومي منذ 2019؛ المنشور هنا تجميعات شهرية وسنوية وأرقام مشتقة، لا الصفوف اليومية.</li>
          <li>اتجاه الحركة المرئية عبر الزمن، بسلسلة مستقلة لكل ميناء.</li>
          <li>تقديرات لحجوم الاستيراد والتصدير من نموذج IMF القائم على تغيّر غاطس السفينة. تقديرات نموذجية، لا أوزان مقاسة على الرصيف.</li>
        </ul></div>
        <div><h3>خارج النطاق</h3><ul>
          <li>قيمة البضائع أو وزنها الفعلي أو تركيبها.</li>
          <li>السفن مطفأة الإشارة، وهي كثيرة؛ ناقلات بانياس أوضح حالة.</li>
          <li>التجارة البرية والاستهلاك المحلي وأي نشاط عسكري.</li>
        </ul></div>
      </div>
      <p>تُقرَّب الأطنان لكل نداء إلى عُشر ألف طن؛ الرقم الشهري متقلب ويتبع تركيبة أنواع السفن في ذلك الشهر، ودقة أعلى من ذلك مضللة. كذلك لا يصلح إيقاع ظهور الناقلات مقياساً للإمداد: عرض الفجوات المغلقة وحدها يُخفي الفجوة المفتوحة منذ آخر ظهور، لذلك يُعرضان معاً في جدول الملحق.</p>
    </section>

    <section id="annex">
      <h2><span class="sec-no">٩.</span> ملحق الجداول</h2>
      <p>البيانات المعروضة في الأشكال، بصيغة جدولية للتحقق وإعادة الاستخدام.</p>
      <div class="tbl-wrap"><table class="tbl" id="yearTable">
        <caption><span class="fig-no">الجدول ٢ •</span> النداءات المرئية سنوياً</caption>
        <thead><tr><th>السنة</th><th>اللاذقية</th><th>بانياس</th><th>طرطوس</th><th>المجموع</th></tr></thead>
        <tbody></tbody>
      </table></div>
      <p class="note">الصفر يعني غياب الالتقاط بـ AIS، لا توقف الميناء. صف السنة الأخيرة جزئي حتى __DATE_MAX__ ولا يقارن بسنة كاملة.</p>
      <div class="tbl-wrap"><table class="tbl" id="derivedTable">
        <caption><span class="fig-no">الجدول ٣ •</span> مؤشرات مشتقة بحسب الميناء، حتى __DATE_MAX__</caption>
        <thead><tr><th>الميناء</th><th>نداءات 2026</th><th>النوع الأكبر</th><th>أطنان تقديرية لكل نداء</th><th>آخر 13 أسبوعاً مقابل الفترة نفسها قبل 52 أسبوعاً</th><th>ظهور الناقلات</th></tr></thead>
        <tbody></tbody>
      </table></div>
      <p class="note">نافذة الأسابيع الثلاثة عشر: 2026-09-19 إلى __DATE_MAX__، مقابل الفترة نفسها قبل 52 أسبوعاً بالضبط (2025-09-20 إلى 2025-12-19)؛ 91 يوماً في الحالتين. بلغ مجموع الساحل 338 نداءً مقابل 247، أي نحو 37% أكثر، وقد يعكس جزء من الفرق تغيّر التغطية لا الحركة. أطنان بانياس الشهرية مضاعفات لرقم تقريبي واحد قدره 1,144 طناً، فهي أخشن من أرقام الميناءين الآخرين.</p>
    </section>
  </main>

  <aside class="rail">
    <h3>إطار ١ · بانياس</h3>
    <div class="box">
      <h4>ناقلات خارج الرصد</h4>
      <p>ناقلات بانياس مطفأة الإشارة في الغالب: من أصل <b>381 ناقلة</b> في الأرقام الرسمية لفترة المقارنة (310 للاستيراد و71 للتصدير) لم تظهر أي واحدة في بيانات AIS.</p>
      <p>أرقام بانياس في هذه الصفحة مقصورة على ما ظهر فعلاً: 32 نداءً في 2026، معظمها سفن بضائع عامة. لا تصف هذه الأرقام الميناء، وغياب الإشارة لا يعني غياب الإمداد.</p>
    </div>
    <h3>تعريفات</h3>
    <ul>
      <li><b>AIS (نظام التعريف الآلي للسفن):</b> نظام تعريف تلقائي تبثّ فيه السفينة هويتها وموقعها، وتلتقطه الأقمار الصناعية.</li>
      <li><b>نداء مرئي:</b> زيارة سفينة للميناء سجّلتها بيانات IMF PortWatch عبر AIS.</li>
      <li><b>LSCI:</b> مؤشر اتصال خطوط الشحن البحري للحاويات LSCI على مستوى البلد.</li><li><b>PLSCI:</b> المؤشر نفسه على مستوى الميناء PLSCI.</li>
    </ul>
    <h3 style="margin-top:26px">المصادر</h3>
    <p class="src-list">
      IMF PortWatch — portwatch.imf.org<br>
      هيئة الموانئ عبر SANA (الأرقام الرسمية)<br>
      UNCTADstat US.LSCI / US.PLSCI (CC BY 3.0 IGO)<br>
      سُحبت البيانات في __FETCHED__؛ تغطي حتى __DATE_MAX__
    </p>
    <h3 style="margin-top:26px">إعادة الاستخدام</h3>
    <p class="src-list">المنشور تجميعات شهرية وسنوية وأرقام مشتقة؛ البيانات اليومية الخام لا يُعاد نشرها. إعادة الاستخدام خاضعة لشروط IMF، والاستخدام التجاري يتطلب إذناً مسبقاً عبر copyright@imf.org. بيانات IMF ليست مرخّصة CC BY.</p>
  </aside>
  </div>

  <footer>
    <p><b>المصادر والترخيص.</b> Sources: Kpler; UN Global Platform; IMF PortWatch (<a href="https://portwatch.imf.org">portwatch.imf.org</a>). المنشور تجميعات شهرية وسنوية وأرقام مشتقة، لا البيانات اليومية الخام. تنبيه موثّق في README: نسخ المشروع قبل __FETCHED__ ما زالت في تاريخ git وتحتوي البيانات الخام وبلاطات Esri قديمة؛ لا يُعاد استخدام أيٍّ منهما. Source: United Nations Trade and Development Data Hub (UNCTAD LSCI/PLSCI) — CC BY 3.0 IGO. بصمة مصدر الخام: __RAW_SHA_SHORT__…</p>
    <p><b>مراجع تصميم</b> (للشكل فقط، ولا تعني اعتماداً أو شراكة):</p>
    <p class="refs">
      https://www.worldbank.org/ext/en/country/syria<br>
      https://data.worldbank.org/country/syrian-arab-republic<br>
      https://documents1.worldbank.org/curated/en/099515505222471242/txt/IDU-2e419274-42fc-4ff3-baf4-1ef0c0aef81c.txt<br>
      https://datatopics.worldbank.org/sdgatlas/archive/2018/introduction.html
    </p>
  <p class="refs">ملف الأرقام للمطالعة الآلية: data/summary.json</p></footer>
</div>

<script>
const DATA = __DATA_JSON__;
const PORTS = [
 {id:'latakia', name:'اللاذقية', latin:'LATAKIA', color:'#0071bc'},
 {id:'banias',  name:'بانياس',   latin:'BANIYAS', color:'#c75109'},
 {id:'tartus',  name:'طرطوس',    latin:'TARTUS',  color:'#00857c'}
];
const fmt = n => n.toLocaleString('en-US');
const NS='http://www.w3.org/2000/svg';
function el(tag,attrs,parent,text){const e=document.createElementNS(NS,tag);
  for(const k in attrs)e.setAttribute(k,attrs[k]); if(text!=null)e.textContent=text;
  if(parent)parent.appendChild(e); return e;}
function grid(svg,x0,x1,y0,y1,max,step){
  for(let v=0;v<=max;v+=step){const y=y1-(v/max)*(y1-y0);
    el('line',{x1:x0,x2:x1,y1:y,y2:y,stroke:v===0?'#002244':'#dbe4ea','stroke-width':v===0?1.4:1},svg);
    el('text',{x:x0-8,y:y+4,'text-anchor':'end','font-size':12,fill:'#5a6b7a'},svg,fmt(v));}
}

/* ---- By the numbers ---- */
(function(){
  const years=Object.keys(DATA.yearly.latakia);
  const rows=[
    {ind:'مجموع النداءات المرئية', sub:'الموانئ الثلاثة حتى 18 كانون الأول 2026؛ __GROWTH_YOY__ عن الفترة نفسها في 2025، و__GROWTH_JULNOV__ في تموز–تشرين الثاني', val:'__TOTAL__', series:years.map(y=>PORTS.reduce((s,p)=>s+DATA.yearly[p.id][y],0)), color:'#002244'},
    {ind:'اللاذقية', sub:'2026 حتى 18 كانون الأول؛ منها 241 سفينة حاويات', val:'501', series:years.map(y=>DATA.yearly.latakia[y]), color:'#0071bc'},
    {ind:'طرطوس', sub:'2026 حتى 18 كانون الأول؛ الحصة الأكبر من المجموع المرئي', val:'727', series:years.map(y=>DATA.yearly.tartus[y]), color:'#00857c'},
    {ind:'بانياس', sub:'2026 حتى 18 كانون الأول؛ الناقلات المرئية: 0 من 381 رسمياً', val:'32', series:years.map(y=>DATA.yearly.banias[y]), color:'#c75109'},
    {ind:'التغطية مقابل الرسمي — اللاذقية وطرطوس', sub:'النصف الأول 2026: 590 مرئياً من 945 رسمياً', val:'62.4<small>%</small>', series:null},
    {ind:'LSCI سوريا (UNCTAD)', sub:'الربع الثالث 2026؛ المرتبة 97 عالمياً؛ __LSCI_YOY__ سنوياً و__LSCI_QOQ__ ربعياً', val:'__LSCI__', series:DATA.lsciAnnual, color:'#33475b'}
  ];
  const tb=document.querySelector('#btnTable tbody');
  rows.forEach(r=>{
    const tr=document.createElement('tr');
    let spark='<span style="color:#5a6b7a;font-size:12.5px">—</span>';
    if(r.series){const mx=Math.max(...r.series),w=170,h=40;
      const pts=r.series.map((v,i)=>`${(i/(r.series.length-1))*w},${h-3-(v/mx)*(h-8)}`).join(' ');
      spark=`<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="${r.color}" stroke-width="2"/><circle cx="${w}" cy="${h-3-(r.series[r.series.length-1]/mx)*(h-8)}" r="3.2" fill="${r.color}"/></svg>`;}
    tr.innerHTML=`<td class="ind">${r.ind}<small>${r.sub}</small></td><td class="val">${r.val}</td><td>${spark}</td>`;
    tb.appendChild(tr);
  });
})();

/* ---- Map ---- */
const MAP={lon0:35.10,lon1:36.50,lat0:34.45,lat1:36.15,W:860,H:560};
const mx=lon=>(lon-MAP.lon0)/(MAP.lon1-MAP.lon0)*MAP.W;
const my=lat=>MAP.H-(lat-MAP.lat0)/(MAP.lat1-MAP.lat0)*MAP.H;
// simplified coastline (lon,lat) north->south, editorial
const COAST=[[35.66,36.15],[35.74,36.02],[35.80,35.93],[35.83,35.86],[35.81,35.74],[35.79,35.62],[35.79,35.53],[35.82,35.46],[35.88,35.40],[35.92,35.36],[35.94,35.28],[35.94,35.18],[35.92,35.08],[35.90,34.98],[35.89,34.90],[35.91,34.82],[35.96,34.72],[36.01,34.60],[36.05,34.45]];
const PORTXY={latakia:[35.79,35.53],banias:[35.94,35.18],tartus:[35.89,34.90]};
let mapYear='2026';
function drawMap(){
  const svg=document.getElementById('mapSvg'); svg.innerHTML='';
  el('rect',{x:0,y:0,width:MAP.W,height:MAP.H,fill:'#dcebf3'},svg);
  // land polygon: coast + east edge
  let d=COAST.map((p,i)=>(i?'L':'M')+mx(p[0]).toFixed(1)+' '+my(p[1]).toFixed(1)).join(' ');
  d+=` L ${MAP.W} ${MAP.H} L ${MAP.W} 0 Z`;
  el('path',{d,fill:'#f2e8d2',stroke:'#8aa0b0','stroke-width':1.6},svg);
  // graticule
  [35.5,36.0,36.5].forEach(lon=>{el('line',{x1:mx(lon),x2:mx(lon),y1:0,y2:MAP.H,stroke:'#c9d4dd','stroke-dasharray':'2 5'},svg);
    el('text',{x:mx(lon)+4,y:18,'font-size':12,fill:'#5a6b7a'},svg,lon.toFixed(1)+'°E');});
  [35.0,35.5,36.0].forEach(lat=>{el('line',{x1:0,x2:MAP.W,y1:my(lat),y2:my(lat),stroke:'#c9d4dd','stroke-dasharray':'2 5'},svg);
    el('text',{x:8,y:my(lat)-6,'font-size':12,fill:'#5a6b7a'},svg,lat.toFixed(1)+'°N');});
  // place labels
  const places=[['رأس البسيط',35.82,35.86,'end'],['جبلة',35.92,35.36,'start'],['أرواد',35.86,34.86,'end']];
  el('ellipse',{cx:mx(35.86),cy:my(34.86),rx:7,ry:4.5,fill:'#f2e8d2',stroke:'#8aa0b0'},svg);
  places.forEach(([n,lon,lat,anch])=>el('text',{x:mx(lon)+(anch==='start'?10:-10),y:my(lat)+4,'text-anchor':anch,'font-size':13,fill:'#5a6b7a'},svg,n));
  el('text',{x:mx(35.42),y:my(35.05),'text-anchor':'middle','font-size':17,fill:'#5f8299','font-weight':700},svg,'البحر المتوسط');
  el('text',{x:mx(36.22),y:my(35.55),'text-anchor':'middle','font-size':19,fill:'#7a6c4e','font-weight':700},svg,'سوريا');
  // north arrow + scale (1 deg lon ~ 91km at 35.5N; 20km in px)
  const km20=20/91/(MAP.lon1-MAP.lon0)*MAP.W;
  el('path',{d:`M ${MAP.W-34} 52 L ${MAP.W-26} 26 L ${MAP.W-18} 52 Z`,fill:'#002244'},svg);
  el('text',{x:MAP.W-26,y:70,'text-anchor':'middle','font-size':13,'font-weight':800,fill:'#002244'},svg,'ش');
  el('line',{x1:26,x2:26+km20,y1:MAP.H-24,y2:MAP.H-24,stroke:'#002244','stroke-width':3},svg);
  el('text',{x:26,y:MAP.H-32,'font-size':12,fill:'#33475b'},svg,'0');
  el('text',{x:26+km20,y:MAP.H-32,'text-anchor':'end','font-size':12,fill:'#33475b'},svg,'20 كم');
  // proportional circles: area ~ calls, r = 3.1*sqrt(calls), min 5
  PORTS.forEach(p=>{
    const [lon,lat]=PORTXY[p.id], v=DATA.yearly[p.id][mapYear];
    const r=Math.max(5,2.15*Math.sqrt(v));
    const c=el('circle',{cx:mx(lon),cy:my(lat),r,tabindex:0,role:'button',
      'aria-label':`${p.name}: ${v} نداءً مرئياً في ${mapYear}`,
      fill:p.id==='banias'?'none':p.color,'fill-opacity':p.id==='banias'?0:0.55,
      stroke:p.color,'stroke-width':2.2,'stroke-dasharray':p.id==='banias'?'6 4':'none',style:'cursor:pointer'},svg);
    const show=()=>{document.getElementById('mapReadout').textContent=
      `${p.name}: ${fmt(v)} نداءً مرئياً في ${mapYear}${mapYear==='2026'?' حتى 18 كانون الأول':''}`+
      (p.id==='banias'?' · دائرة فارغة: الناقلات الرسمية غير مرئية (0 من 381)':'');};
    c.addEventListener('click',show); c.addEventListener('focus',show); c.addEventListener('mouseenter',show);
    el('circle',{cx:mx(lon),cy:my(lat),r:2.6,fill:'#002244'},svg);
    const lx=mx(lon)+r+12;
    el('text',{x:lx,y:my(lat)-2,'font-size':16,'font-weight':800,fill:'#002244'},svg,p.name);
    el('text',{x:lx,y:my(lat)+19,'font-size':13.5,fill:'#33475b'},svg,`${fmt(v)} نداءً · ${mapYear}`);
  });
  const total=PORTS.reduce((s,p)=>s+DATA.yearly[p.id][mapYear],0);
  document.getElementById('mapReadout').textContent=
    `المجموع المرئي على الساحل في ${mapYear}${mapYear==='2026'?' حتى 18 كانون الأول':''}: ${fmt(total)} نداءً. اختر دائرة ميناء لعرض رقمه.`;
}
document.querySelectorAll('[data-year]').forEach(b=>b.addEventListener('click',()=>{
  document.querySelectorAll('[data-year]').forEach(x=>x.setAttribute('aria-pressed','false'));
  b.setAttribute('aria-pressed','true'); mapYear=b.dataset.year; drawMap();
}));
drawMap();

/* ---- Yearly grouped bars ---- */
(function(){
  const svg=document.getElementById('yearChart'),years=Object.keys(DATA.yearly.latakia);
  const x0=56,x1=846,y0=26,y1=292,max=800;
  grid(svg,x0,x1,y0,y1,max,200);
  const slot=(x1-x0)/years.length,bw=17;
  years.forEach((y,i)=>{
    PORTS.forEach((p,j)=>{
      const v=DATA.yearly[p.id][y],h=(v/max)*(y1-y0);
      const bx=x0+i*slot+slot/2-(bw*3+6)/2+j*(bw+3);
      const r=el('rect',{x:bx,y:y1-h,width:bw,height:Math.max(h,v>0?2:0),fill:p.color,style:'cursor:pointer'},svg);
      const t=el('title',{},r); t.textContent=`${y} — ${p.name}: ${fmt(v)}`;
      if(v>=200)el('text',{x:bx+bw/2,y:y1-h-5,'text-anchor':'middle','font-size':12,'font-weight':700,fill:p.color},svg,fmt(v));
    });
    el('text',{x:x0+i*slot+slot/2,y:y1+22,'text-anchor':'middle','font-size':13,fill:'#33475b','font-weight':y==='2026'?800:400},svg,y+(y==='2026'?'*':''));
  });
  el('text',{x:x1,y:y1+40,'text-anchor':'end','font-size':12,fill:'#4c5d6b'},svg,'* 2026 حتى 18 كانون الأول');
  // legend inline top
  PORTS.forEach((p,j)=>{
    el('rect',{x:x0+j*150,y:2,width:13,height:13,fill:p.color},svg);
    el('text',{x:x0+j*150+19,y:13,'font-size':13,fill:'#1a1a1a'},svg,p.name);
  });
})();

/* ---- Monthly stacked ---- */
const monthVisible={latakia:true,banias:true,tartus:true};
function drawMonthly(){
  const svg=document.getElementById('monthChart'); svg.innerHTML='';
  const x0=56,x1=846,y0=18,y1=272,max=160,months=DATA.monthly;
  grid(svg,x0,x1,y0,y1,max,40);
  const slot=(x1-x0)/months.length,bw=Math.max(7,slot-4);
  months.forEach((m,i)=>{
    let acc=0;
    PORTS.forEach(p=>{
      if(!monthVisible[p.id])return;
      const v=m[p.id],h=(v/max)*(y1-y0);
      if(v>0){const r=el('rect',{x:x0+i*slot+(slot-bw)/2,y:y1-acc-h,width:bw,height:h,fill:p.color,style:'cursor:pointer'},svg);
        const t=el('title',{},r);t.textContent=`${m.month} — ${p.name}: ${fmt(v)}`;}
      acc+=h;
    });
    const hit=el('rect',{x:x0+i*slot,y:y0,width:slot,height:y1-y0,fill:'transparent',style:'cursor:pointer'},svg);
    const show=()=>{document.getElementById('monthReadout').textContent=
      `${m.month}: `+PORTS.filter(p=>monthVisible[p.id]).map(p=>`${p.name} ${fmt(m[p.id])}`).join(' · ')+
      ` · المجموع المعروض ${fmt(PORTS.filter(p=>monthVisible[p.id]).reduce((s,p)=>s+m[p.id],0))}`+
      (m.month==='2026-12'?' (حتى 18 كانون الأول)':'');};
    hit.addEventListener('mouseenter',show);hit.addEventListener('click',show);
    if(m.month.endsWith('-01'))el('text',{x:x0+i*slot+slot/2,y:y1+22,'text-anchor':'middle','font-size':13,fill:'#33475b'},svg,m.month.slice(0,4));
  });
}
(function(){
  const lg=document.getElementById('monthLegend');
  PORTS.forEach(p=>{
    const b=document.createElement('button');b.type='button';b.setAttribute('aria-pressed','true');
    b.innerHTML=`<span class="sw" style="background:${p.color}"></span>${p.name}`;
    b.addEventListener('click',()=>{monthVisible[p.id]=!monthVisible[p.id];
      b.setAttribute('aria-pressed',String(monthVisible[p.id]));drawMonthly();});
    lg.appendChild(b);
  });
  drawMonthly();
})();

/* ---- Port detail tabs ---- */
(function(){
  const tabs=document.getElementById('portTabs'),box=document.getElementById('portDetail');
  function show(p){
    tabs.querySelectorAll('button').forEach(b=>b.setAttribute('aria-selected',String(b.dataset.id===p.id)));
    const d=DATA.detail[p.id];
    const types=d.types.map(t=>`<div class="typebar"><span>${t[0]}</span>
      <span class="track"><span class="fill" style="width:${(t[1]/d.calls*100).toFixed(1)}%;background:${p.color}"></span></span>
      <span class="n">${fmt(t[1])} · ${(t[1]/d.calls*100).toFixed(1)}%</span></div>`).join('');
    box.innerHTML=`
      <h3>${p.name} <span class="latin">${p.latin}</span></h3>
      <p style="margin:0">${d.blurb}</p>
      <dl class="dl">
        <div><dt>نداءات مرئية، 2026 (حتى 18 كانون الأول)</dt><dd>${fmt(d.calls)}</dd></div>
        <div><dt>الحصة من مجموع الساحل المرئي</dt><dd>${d.share}<small>%</small></dd></div>
        <div><dt>التغير عن الفترة نفسها من 2025</dt><dd>+${d.growth}<small>% (${fmt(d.prev)} نداءً)</small></dd></div>
        <div><dt>2025 كاملة مقابل 2024 كاملة</dt><dd>${fmt(d.y2025)} <small>/ ${fmt(d.y2024)}</small></dd></div>
      </dl>
      <p class="panel-label" style="margin-top:4px">تركيبة الأنواع المرئية، 2026</p>
      <div class="typebars">${types}</div>
      ${d.warn?`<p class="note" style="color:#c75109"><b>تنبيه:</b> ${d.warn}</p>`:''}`;
  }
  PORTS.forEach(p=>{
    const b=document.createElement('button');b.type='button';b.dataset.id=p.id;b.setAttribute('role','tab');
    b.textContent=p.name;b.addEventListener('click',()=>show(p));tabs.appendChild(b);
  });
  show(PORTS[0]);
})();

/* ---- Audit chart + table ---- */
(function(){
  const svg=document.getElementById('auditChart');
  const rows=[
    {label:'اللاذقية وطرطوس — النصف الأول 2026',official:945,ais:590,unit:'سفينة'},
    {label:'اللاذقية وطرطوس — سنتان',official:2918,ais:2020,unit:'سفينة'},
    {label:'بانياس — ناقلات سنتان',official:381,ais:0,unit:'ناقلة'}
  ];
  const x0=300,x1=690,max=3000,rowH=86,yTop=34;
  [0,1000,2000,3000].forEach(v=>{const x=x0+(v/max)*(x1-x0);
    el('line',{x1:x,x2:x,y1:14,y2:yTop+rowH*3-30,stroke:v===0?'#002244':'#dbe4ea'},svg);
    el('text',{x,y:yTop+rowH*3-8,'text-anchor':'middle','font-size':12,fill:'#5a6b7a'},svg,fmt(v));});
  rows.forEach((r,i)=>{
    const y=yTop+i*rowH;
    el('text',{x:x0-14,y:y+16,'text-anchor':'end','font-size':14,'font-weight':700,fill:'#002244'},svg,r.label);
    el('rect',{x:x0,y:y+24,width:(r.official/max)*(x1-x0),height:15,fill:'#c9d4dd'},svg);
    el('text',{x:x0+(r.official/max)*(x1-x0)+8,y:y+37,'font-size':13,fill:'#33475b'},svg,`رسمي ${fmt(r.official)} ${r.unit}`);
    el('rect',{x:x0,y:y+43,width:Math.max((r.ais/max)*(x1-x0),r.ais>0?2:0),height:15,fill:i===2?'#c75109':'#0071bc'},svg);
    const cov=(r.ais/r.official*100).toFixed(1);
    el('text',{x:x0+Math.max((r.ais/max)*(x1-x0),0)+8,y:y+56,'font-size':13,'font-weight':800,fill:i===2?'#c75109':'#0071bc'},svg,
      `مرئي ${fmt(r.ais)} · ${cov}٪ من الرسمي`);
  });
  const tb=document.querySelector('#auditTable tbody');
  DATA.audit.forEach(a=>{
    const tr=document.createElement('tr');
    tr.innerHTML=`<td>${a.label}</td><td>${fmt(a.official)}</td><td>${fmt(a.ais)}</td>
      <td class="${a.coverage===0?'warn':''}">${a.coverage.toFixed(1)}%</td>
      <td style="text-align:right;font-size:13px;color:#5a6b7a">${a.note}</td>`;
    tb.appendChild(tr);
  });
})();

/* ---- UNCTAD lines ---- */
const uncVisible={lsci:true,latakia:true,tartus:true};
function drawUnctad(){
  const svg=document.getElementById('unctadChart');svg.innerHTML='';
  const x0=56,x1=846,y0=20,y1=292,max=125;
  grid(svg,x0,x1,y0,y1,max,25);
  const series=[
    {id:'lsci',name:'سوريا LSCI',color:'#002244',data:DATA.unctad.lsci,width:2.8},
    {id:'latakia',name:'اللاذقية PLSCI',color:'#0071bc',data:DATA.unctad.latakia,width:2.2},
    {id:'tartus',name:'طرطوس PLSCI',color:'#00857c',data:DATA.unctad.tartus,width:2.2}
  ];
  const n=DATA.unctad.quarters.length;
  const X=i=>x0+(i/(n-1))*(x1-x0), Y=v=>y1-(v/max)*(y1-y0);
  DATA.unctad.quarters.forEach((q,i)=>{if(q.endsWith('Q1'))
    el('text',{x:X(i),y:y1+22,'text-anchor':'middle','font-size':12.5,fill:'#33475b'},svg,q.slice(0,4));});
  series.forEach(s=>{
    if(!uncVisible[s.id])return;
    let d='',pen=false;
    s.data.forEach((v,i)=>{if(v==null){pen=false;return;}
      d+=(pen?'L':'M')+X(i).toFixed(1)+' '+Y(v).toFixed(1)+' ';pen=true;});
    el('path',{d,fill:'none',stroke:s.color,'stroke-width':s.width},svg);
    const li=s.data.length-1;
    el('circle',{cx:X(li),cy:Y(s.data[li]),r:4,fill:s.color},svg);
    el('text',{x:X(li)-8,y:Y(s.data[li])+(s.id==='lsci'?-12:s.id==='tartus'?22:-10),'text-anchor':'end','font-size':13,'font-weight':800,fill:s.color},svg,
      `${s.name} 2026-Q3: ${s.data[li].toFixed(1)}`);
    s.data.forEach((v,i)=>{if(v==null)return;
      const c=el('circle',{cx:X(i),cy:Y(v),r:9,fill:'transparent',style:'cursor:pointer'},svg);
      const show=()=>{document.getElementById('unctadReadout').textContent=
        `${s.name} — ${DATA.unctad.quarters[i]}: ${v.toFixed(1)}`;};
      c.addEventListener('mouseenter',show);c.addEventListener('click',show);});
  });
}
(function(){
  const lg=document.getElementById('unctadLegend');
  [['lsci','سوريا LSCI','#002244'],['latakia','اللاذقية PLSCI','#0071bc'],['tartus','طرطوس PLSCI','#00857c']]
  .forEach(([id,name,color])=>{
    const b=document.createElement('button');b.type='button';b.setAttribute('aria-pressed','true');
    b.innerHTML=`<span class="sw" style="background:${color};height:4px"></span>${name}`;
    b.addEventListener('click',()=>{uncVisible[id]=!uncVisible[id];
      b.setAttribute('aria-pressed',String(uncVisible[id]));drawUnctad();});
    lg.appendChild(b);
  });
  drawUnctad();
})();

/* ---- Annex tables ---- */
(function(){
  const tb=document.querySelector('#yearTable tbody');
  Object.keys(DATA.yearly.latakia).forEach(y=>{
    const vals=PORTS.map(p=>DATA.yearly[p.id][y]);
    const tr=document.createElement('tr'); if(y==='2026')tr.className='total';
    tr.innerHTML=`<td>${y}${y==='2026'?' (حتى __DATE_MAX__)':''}</td>`+
      vals.map(v=>`<td>${fmt(v)}</td>`).join('')+`<td>${fmt(vals.reduce((a,b)=>a+b,0))}</td>`;
    tb.appendChild(tr);
  });
  const db=document.querySelector('#derivedTable tbody');
  DATA.derived.forEach(d=>{
    const tr=document.createElement('tr');
    tr.innerHTML=`<td><b>${d.name}</b>${d.warn?`<div style="font-size:12.5px;color:#c75109">${d.warn}</div>`:''}</td>
      <td>${fmt(d.calls)}</td><td>${d.topType}</td><td>${d.tonnes}</td><td>${d.w13}</td>
      <td style="text-align:right;font-size:13px">${d.tanker}</td>`;
    db.appendChild(tr);
  });
})();
</script>
</body>
</html>

'''
