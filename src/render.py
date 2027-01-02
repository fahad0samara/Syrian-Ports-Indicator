#!/usr/bin/env python3
"""Ports report page, restructured-v4 layout (Fahad-approved
2026-12-24): eight sections, no tabs, no repetition, the three ports
shown together in columns; coloured report bands in the style of
World Bank statistical reports. Arabic RTL. Every number and date is
computed from the summary dict; prose figures are substituted, never
frozen. Honesty rules carried over: AIS-visible only, Banias tankers
shown against the official count, growth shown with the Jul-Nov
complete-months comparison beside the same-period headline plus an
adjacent coverage warning, no claim that AIS coverage has stabilised.
Not a World Bank publication; style reference only, stated on page.
"""
import calendar as _cal
import json
import math as _math
import re as _re

_MONTHS_AR = ["كانون الثاني", "شباط", "آذار", "نيسان", "أيار", "حزيران",
              "تموز", "آب", "أيلول", "تشرين الأول", "تشرين الثاني",
              "كانون الأول"]
_QUARTERS_AR = ["الأول", "الثاني", "الثالث", "الرابع"]


def _ar_date(iso):
    """'2026-12-18' -> '18 كانون الأول 2026' ('' if unparseable)."""
    try:
        y, m, d = (int(x) for x in str(iso)[:10].split("-"))
        return f"{d} {_MONTHS_AR[m - 1]} {y}"
    except (ValueError, IndexError):
        return ""


def _ar_quarter(q):
    """'2026-Q3' -> 'الربع الثالث من 2026'."""
    try:
        y, qq = str(q).split("-Q")
        return f"الربع {_QUARTERS_AR[int(qq) - 1]} من {y}"
    except (ValueError, IndexError):
        return str(q or "")


def _signed_pct(v):
    if v is None:
        return "—"
    return f"{v:+.1f}%".replace("-", "−")


def _banias_audit(s):
    for a in s.get("official_audit") or []:
        if a.get("id") == "two_years_baniyas" or \
                a.get("ais_visible_field") == "tanker":
            return a
    return {"official": 0, "ais_visible": 0, "ais_visible_all_types": 0}

PORTS = [("port26", "latakia", "اللاذقية"),
         ("port2228", "banias", "بانياس"),
         ("port2227", "tartus", "طرطوس")]
TYPE_AR = [("container", "حاويات"), ("general_cargo", "بضائع عامة"),
           ("dry_bulk", "سائب جاف"), ("tanker", "ناقلات"),
           ("roro", "دحرجة")]


def _fmt(n):
    return f"{int(round(n)):,}"


def _julnov(s, latest, prev, months=range(7, 12)):
    """Complete-months window comparison (default Jul-Nov); None
    unless every month is complete in both years (exact days, no
    duplicates, sane calls)."""
    totals = {}
    for year in (latest, prev):
        total = 0.0
        for mo in months:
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
                if not isinstance(calls, (int, float)) or calls < 0:
                    return None
                total += calls
        totals[year] = total
    if not totals[prev]:
        return None
    return {"latest": totals[latest], "prev": totals[prev],
            "growth_pct": 100 * (totals[latest] / totals[prev] - 1)}


def _story_year(s, years):
    """Year the narrative is anchored to: the most recent year with a
    complete Jul-Nov window. Early in a new year (first 2027 refresh,
    data to ~2027-01-01) the latest year has no complete months yet,
    so anchoring the lede/growth/port cards to it would publish a
    few January calls against the full ramp year and relabel the
    2025 AIS-coverage expansion as happening in 2026. The partial
    latest year still shows in charts/tables with its date."""
    for y in sorted(years, reverse=True):
        if _julnov(s, y, str(int(y) - 1)) is not None:
            return y
    return years[-1] if years else (s.get("date_max") or "2026")[:4]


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
    # A missing UNCTAD series must degrade to an empty line / the
    # no-numbers section, never KeyError the whole page (2027-01-02).
    u = (s.get("unctad") or {}).get("data") or {}
    plsci_all = u.get("plsci") or {}
    quarters = [r["quarter"] for r in u.get("lsci_syria") or []
                if r["quarter"] >= "2019-Q1"]

    def series(rows):
        m = {r["quarter"]: round(r["index"], 2) for r in rows or []}
        return [m.get(q) for q in quarters]

    unctad = {"quarters": quarters, "lsci": series(u.get("lsci_syria")),
              "latakia": series(plsci_all.get("SYLTK")),
              "tartus": series(plsci_all.get("SYTTS"))}
    latest_y = max(yearly["latakia"]) if yearly["latakia"] else (s.get("date_max") or "2026")[:4]
    story_y = _story_year(s, sorted(yearly["latakia"]))
    total_latest = sum(yearly[k].get(story_y, 0) for _, k, _ in PORTS) or 1
    # type counts for latest year from monthly derivatives
    type_counts = {key: {} for _, key, _ in PORTS}
    for row in s.get("monthly") or []:
        if row["month"].startswith(story_y):
            key = pid2key[row["portid"]]
            for t, _ in TYPE_AR:
                type_counts[key][t] = type_counts[key].get(t, 0) + int(
                    row.get(t) or 0)
    yoy = s.get("yoy_same_period") or {}
    detail = {}
    blurbs = {
        "latakia": "أكثر نداءات الحاويات المرئية على الساحل: {calls} نداء مرئي "
                   "في {y}، أكبر مكوّناته سفن الحاويات. جزء من الزيادة "
                   "عن السنوات الماضية قد يعود إلى تحسّن الالتقاط بـ "
                   "AIS، لا إلى عدد السفن وحده.",
        "banias": "{calls} نداءً مرئياً فقط في {y}. لذلك رُسمت دائرته "
                  "على الخريطة فارغة ومتقطعة: الرقم الصغير لا يعني "
                  "ميناءً صغيراً.",
        "tartus": "أكبر تغيّر مرئي على الساحل: {y2024} نداءً مرئياً في 2024، "
                  "ثم {calls} في {y}، وهو الآن الأعلى مرئياً بين الموانئ "
                  "الثلاثة. لا يمكن تحديد كم من القفزة سفن إضافية وكم "
                  "منها بدء رصد الميناء فعلياً في 2025.",
    }
    for pid, key, name in PORTS:
        calls = yearly[key].get(story_y, 0)
        if str(yoy.get("latest_year")) == story_y:
            prev_same = ((yoy.get("ports") or {}).get(pid) or {}).get(
                "prev_same_period")
        else:
            # story year already complete in the data; its same-period
            # comparison is the full previous year
            prev_same = yearly[key].get(str(int(story_y) - 1), 0)
        growth = (100 * (calls / prev_same - 1)) if prev_same else 0
        detail[key] = {
            "calls": calls,
            "share": f"{100 * calls / total_latest:.1f}",
            "growth": f"{growth:.1f}",
            "prev": int(prev_same or 0),
            "y2025": yearly[key].get("2025", 0),
            "y2024": yearly[key].get("2024", 0),
            "blurb": blurbs[key].format(
                calls=_fmt(calls), y=story_y,
                y2024=_fmt(yearly[key].get("2024", 0))),
            "types": sorted(([ar, type_counts[key].get(t, 0)]
                             for t, ar in TYPE_AR),
                            key=lambda x: -x[1]),
            "warn": (f"لم تظهر أي ناقلة من الناقلات الرسمية "
                     f"({_fmt(_banias_audit(s)['ais_visible'])} من "
                     f"{_fmt(_banias_audit(s)['official'])}). "
                     "تركيبة الأنواع وحصصها تصف ما ظهر في البيانات "
                     "فقط، لا الميناء نفسه. غياب الإشارة لا يعني غياب "
                     "الإمداد." if key == "banias" else ""),
        }
    audit = [{"label": a["label"],
              "shortLabel": a["label"].split(" (")[0].split(" حتى ")[0],
              "official": a["official"], "unit": a.get("unit", ""),
              "ais": int(a["ais_visible"]),
              "allTypes": int(a.get("ais_visible_all_types") or 0),
              "coverage": a["coverage_pct"],
              "coverageDisplay": a.get("coverage_display_ar") or "",
              "approx": bool(a.get("coverage_pct_is_approx")),
              "numUnit": a.get("numerator_unit_ar") or "",
              "denUnit": a.get("denominator_unit_ar") or "",
              "note": a["period_note"]}
             for a in s.get("official_audit") or []]
    derived = []
    for pid, key, name in PORTS:
        v = ((s.get("derived") or {}).get("ports") or {}).get(pid) or {"calls": yearly[key].get(story_y,0), "type_shares_pct": {t:0 for t,_ in TYPE_AR}, "est_tonnes_per_call": 0, "calls_13w":0, "calls_13w_prev_year":0, "calls_13w_yoy_pct": None, "tanker_last_visible_date": None, "tanker_call_days_12m":0}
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
                      f"كلها، مقابل {_fmt(_banias_audit(s)['official'])} "
                      "ناقلة رسمياً. غياب إشارة، لا غياب إمداد")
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
    ban = _banias_audit(s)
    return {"yearly": yearly, "monthly": monthly, "unctad": unctad,
            "detail": detail,
            "audit": audit, "derived": derived,
            "meta": {"latestYear": latest_y,
                     "storyYear": story_y,
                     "storyDateLabelAr": _ar_date(
                         s.get("date_max") if story_y == latest_y
                         else f"{story_y}-12-31"),
                     "dateMax": s.get("date_max") or "",
                     "dateLabelAr": _ar_date(s.get("date_max")),
                     "baniasOfficial": ban["official"],
                     "baniasAis": int(ban["ais_visible"])}}


def _coverage_year_rows(s):
    """Server-rendered Table 1 rows: visible index per year, and a
    coverage percentage ONLY where a same-scope, same-period official
    denominator exists. A missing denominator renders as an explicit
    'no official denominator', never as an estimated percentage."""
    block = s.get("ais_coverage_by_year") or {}
    rows = []
    for r in block.get("years") or []:
        year = r["year"] + (f" (جزئي حتى {s.get('date_max', '')})"
                            if r.get("partial") else "")
        if r.get("coverage_pct") is not None:
            coverage = (f"{r['coverage_pct']:.1f}% "
                        f"({_fmt(r['ais_visible_latakia_tartus'])} من "
                        f"{_fmt(r['official_latakia_tartus'])})")
            cov_cls = ""
        else:
            coverage = "— لا مقام رسمي"
            cov_cls = ' class="warn"'
        index = (f"{r['index_latakia_tartus_base100']:.1f}"
                 if r.get("index_latakia_tartus_base100") is not None
                 else "—")
        rows.append(
            f"<tr><td>{year}</td>"
            f"<td>{_fmt(r['ais_visible_latakia_tartus'])}</td>"
            f"<td>{index}</td>"
            f"<td>{_signed_pct(r.get('yoy_visible_latakia_tartus_pct'))}</td>"
            f"<td{cov_cls}>{coverage}</td></tr>")
    return "".join(rows)


def render_site(s):
    data = _data(s)
    yearly = data["yearly"]
    years = sorted(yearly["latakia"]) or [(s.get("date_max") or "2026")[:4]]
    latest_y, first_y = years[-1], years[0]
    story_y = _story_year(s, years)
    prev_y = str(int(story_y) - 1)  # AIS-coverage ramp year (2025)
    base_y = str(int(story_y) - 2)  # pre-ramp year in the narrative
    total = sum(yearly[k].get(story_y, 0) for _, k, _ in PORTS)

    def coast(year):
        return sum(yearly[k].get(year, 0) for _, k, _ in PORTS)

    def port_calls(key, year=story_y):
        return yearly[key].get(year, 0)

    yoy = s.get("yoy_same_period") or {}
    coast_yoy = yoy.get("coast") or {}
    prev_same = coast_yoy.get("prev_same_period")
    growth_yoy = coast_yoy.get("growth_pct")
    jn = _julnov(s, story_y, prev_y)
    # Sensitivity: neighbouring complete-month windows beside the
    # Jul-Nov headline, so the window choice is not a hidden lever.
    _windows = [("حزيران–تشرين الثاني", range(6, 12)),
                ("آب–تشرين الثاني", range(8, 12)),
                ("أيلول–تشرين الثاني", range(9, 12))]
    _sens = [(label, _julnov(s, story_y, prev_y, months))
             for label, months in _windows]
    _sens = [(label, w) for label, w in _sens if w]
    if _sens:
        _lo = min(w["growth_pct"] for _, w in _sens)
        _hi = max(w["growth_pct"] for _, w in _sens)
        sensitivity = (
            "مدى حساسية النوافذ المجاورة من الأشهر الكاملة ("
            + "، ".join(f"{label} {_signed_pct(w['growth_pct'])} "
                        f"({_fmt(w['latest'])} مقابل {_fmt(w['prev'])})"
                        for label, w in _sens)
            + f") يقع بين {_signed_pct(_lo)} و{_signed_pct(_hi)}؛ "
              "اختيار النافذة يحرّك الرقم، فلا يُقرأ أيٌّ منها وحده "
              "نمواً فعلياً مؤكداً.")
    else:
        sensitivity = ""
    audit = s.get("official_audit") or []
    audit0 = audit[0] if audit else {"coverage_pct": 0, "ais_visible": 0,
                                     "official": 0}
    # The half-year audit is a fixed official period (H1 2026); its
    # year comes from the audit item itself, never from the latest
    # data year -- a 2027 refresh must not relabel it "H1 2027".
    _h1_year = "".join(c for c in str(audit0.get("label") or "")
                       if c.isdigit())[-4:] or story_y
    ban = _banias_audit(s)
    date_max = s.get("date_max") or ""
    # Latakia container share, latest year, from monthly derivatives
    lat_cont = sum(int(r.get("container") or 0)
                   for r in s.get("monthly") or []
                   if r["portid"] == "port26"
                   and r["month"].startswith(story_y))
    lat_calls = port_calls("latakia")
    # UNCTAD latest + concordance (signed %, counts beside them).
    # Any missing series -> explicit no-numbers section below; the
    # placeholders still compute safely so nothing here can raise.
    u = (s.get("unctad") or {}).get("data") or {}
    lsci_rows = u.get("lsci_syria") or []
    lsci = lsci_rows[-1] if lsci_rows else {
        "index": 0, "yoy_pct": None, "qoq_pct": None, "rank": None,
        "quarter": ""}
    plsci = u.get("plsci") or {}
    unctad_complete = bool(lsci_rows and plsci.get("SYLTK")
                           and plsci.get("SYTTS"))

    def _shift_quarter(qlabel, back):
        try:
            y, q = (int(x) for x in str(qlabel).split("-Q"))
        except (ValueError, AttributeError):
            return None
        idx = y * 4 + (q - 1) - back
        return f"{idx // 4}-Q{idx % 4 + 1}"

    def _at(rows, qlabel):
        for r in rows or []:
            if r.get("quarter") == qlabel:
                return r.get("index")
        return None

    def _series_change(rows, back):
        # Quarter-aligned, not row-count aligned: Tartous has missing
        # quarters (2021 H2), so rows[-5] is not always a year ago.
        if not rows:
            return None
        base = _at(rows, _shift_quarter(rows[-1].get("quarter"), back))
        if not base:
            return None
        return 100 * (rows[-1]["index"] / base - 1)

    def _series_yoy(rows):
        return _series_change(rows, 4)

    def _series_qoq(rows):
        return _series_change(rows, 1)

    # Level beside the growth rate, always: the year-ago base and
    # the previous quarter, so +79.7% never travels alone.
    lsci_base_q = _shift_quarter(lsci.get("quarter"), 4)
    lsci_base = _at(lsci_rows, lsci_base_q)
    lsci_prev = _at(lsci_rows, _shift_quarter(lsci.get("quarter"), 1))

    quarter, conc_rows = _concordance_rows(s)
    conc = {r["label"]: r["ais"] for r in conc_rows}

    def _ais_container(pid, qlabel):
        if not qlabel:
            return 0
        y, q = qlabel.split("-Q")
        months = [f"{y}-{m:02d}"
                  for m in range((int(q) - 1) * 3 + 1, int(q) * 3 + 1)]
        return sum(int(r.get("container") or 0)
                   for r in s.get("monthly") or []
                   if r["month"] in months
                   and (pid is None or r["portid"] == pid))

    def _prev_quarter(qlabel, back=4):
        if not qlabel:
            return None
        y, q = (int(x) for x in qlabel.split("-Q"))
        idx = y * 4 + (q - 1) - back
        return f"{idx // 4}-Q{idx % 4 + 1}"

    def _ais_yoy(pid):
        cur = _ais_container(pid, quarter)
        prev = _ais_container(pid, _prev_quarter(quarter))
        return (100 * (cur / prev - 1)) if prev else None

    def _ais_qoq(pid):
        cur = _ais_container(pid, quarter)
        prev = _ais_container(pid, _prev_quarter(quarter, back=1))
        return (100 * (cur / prev - 1)) if prev else None

    # QoQ sentence only when the data actually shows sign disagreement
    qoq_pairs = [(lsci.get("qoq_pct"), _ais_qoq(None)),
                 (_series_qoq(plsci.get("SYLTK") or []),
                  _ais_qoq("port26")),
                 (_series_qoq(plsci.get("SYTTS") or []),
                  _ais_qoq("port2227"))]
    qoq_sentence = (
        "أما التغير من ربع إلى ربع فيختلف بين المصدرين في الحالات "
        "الثلاث. " if all(a is not None and b is not None
                          and (a > 0) != (b > 0) for a, b in qoq_pairs)
        else "")
    # 13-week coast window from derived indicators
    derived = s.get("derived") or {}
    dports = derived.get("ports") or {}
    coast13 = derived.get("coast_13w") or {}
    any_port = next(iter(dports.values()), {})
    w13_calls = coast13.get("calls", sum(
        v.get("calls_13w", 0) for v in dports.values()))
    w13_prev = coast13.get("prev_year", sum(
        v.get("calls_13w_prev_year", 0) for v in dports.values()))
    w13_pct = coast13.get("yoy_pct")
    if w13_pct is None and w13_prev:
        w13_pct = 100 * (w13_calls / w13_prev - 1)
    # Banias monthly tonnes are multiples of one coarse unit (gcd)
    ban_unit = 0
    for r in s.get("monthly") or []:
        if r["portid"] == "port2228" and r.get("import_est"):
            ban_unit = _math.gcd(ban_unit, int(round(r["import_est"])))
    ban_tonnes_sentence = (
        f" أطنان بانياس الشهرية مضاعفات لرقم تقريبي واحد قدره "
        f"{_fmt(ban_unit)} طناً، فهي أخشن من أرقام الميناءين الآخرين."
        if ban_unit else "")
    map_years = years[-3:]
    while len(map_years) < 3:
        map_years.insert(0, map_years[0])
    cov_block = s.get("ais_coverage_by_year") or {}
    jump = cov_block.get("jump_2024_2025") or {}
    jump_monthly = jump.get("monthly_coast_2025") or {}
    two_year = next((a for a in audit
                     if a.get("id") == "two_years_lat_tart"), {})
    # Name both same-period windows explicitly on the page: the
    # denominator is prev-year Jan 1..prev_cutoff (e.g. 785 calls
    # 2025-01-01..2025-12-18), not the prev full year. Fall back to
    # the same month-day a year before as_of if an older summary
    # lacks prev_cutoff (Feb 29 -> Feb 28, as in build.py).
    _yoy_latest_y = str(yoy.get("latest_year") or latest_y)
    _yoy_prev_y = str(yoy.get("prev_year")
                      or int(_yoy_latest_y) - 1)
    _yoy_as_of = yoy.get("as_of") or date_max
    _yoy_prev_cutoff = yoy.get("prev_cutoff") or (
        f"{_yoy_prev_y}-02-28" if str(_yoy_as_of)[5:10] == "02-29"
        else f"{_yoy_prev_y}-{str(_yoy_as_of)[5:10]}")
    subs = {
        "__DATA_JSON__": json.dumps(data, ensure_ascii=False),
        "__DATE_MAX__": date_max,
        "__DATE_AR__": _ar_date(date_max if story_y == latest_y
                                else f"{story_y}-12-31"),
        "__DATE_MAX_AR__": _ar_date(date_max),
        "__STORY_YEAR__": story_y,
        "__TOTAL_YTD__": _fmt(coast(latest_y)),
        "__YOY_LATEST_START__": f"{_yoy_latest_y}-01-01",
        "__YOY_AS_OF__": _yoy_as_of,
        "__YOY_PREV_START__": f"{_yoy_prev_y}-01-01",
        "__YOY_PREV_CUTOFF__": _yoy_prev_cutoff,
        "__YOY_PREV_YEAR__": _yoy_prev_y,
        "__TOTAL_YOY_PREV_FULL__": _fmt(coast(_yoy_prev_y)),
        "__DATE_MD__": date_max[5:],
        "__FETCHED__": (s.get("fetched_at") or "")[:10],
        "__FIRST_YEAR__": first_y,
        "__LATEST_YEAR__": latest_y,
        "__PREV_YEAR__": prev_y,
        "__BASE_YEAR__": base_y,
        "__MAP_Y1__": map_years[0],
        "__MAP_Y2__": map_years[1],
        "__MAP_Y3__": map_years[2],
        "__TOTAL__": _fmt(total),
        "__TOTAL_PREV_FULL__": _fmt(coast(prev_y)),
        "__TOTAL_BASE__": _fmt(coast(base_y)),
        "__PREV_SAME__": _fmt(prev_same) if prev_same else "—",
        "__GROWTH_YOY__": _signed_pct(growth_yoy),
        "__GROWTH_JULNOV__": _signed_pct(
            jn["growth_pct"] if jn else None),
        "__JULNOV_PAIR__": (f"{_fmt(jn['latest'])} مقابل "
                            f"{_fmt(jn['prev'])}" if jn else "—"),
        "__SENSITIVITY__": sensitivity,
        "__TARTUS_CALLS__": _fmt(port_calls("tartus")),
        "__TARTUS_SHARE__": (f"{100 * port_calls('tartus') / total:.1f}"
                             if total else "—"),
        "__TARTUS_BASE__": _fmt(port_calls("tartus", base_y)),
        "__LATAKIA_CALLS__": _fmt(lat_calls),
        "__LATAKIA_CONTAINER__": _fmt(lat_cont),
        "__LATAKIA_CONTAINER_SHARE__": (
            f"{100 * lat_cont / lat_calls:.1f}" if lat_calls else "—"),
        "__BANIAS_CALLS__": _fmt(port_calls("banias")),
        "__BANIAS_AIS__": _fmt(ban["ais_visible"]),
        "__BANIAS_OFFICIAL__": _fmt(ban["official"]),
        "__BANIAS_ALL_TYPES__": _fmt(
            ban.get("ais_visible_all_types") or 0),
        "__H1_YEAR__": _h1_year,
        "__COVERAGE_H1__": f"{audit0['coverage_pct']:.1f}%",
        "__AIS_H1__": _fmt(audit0["ais_visible"]),
        "__OFF_H1__": _fmt(audit0["official"]),
        "__COVERAGE_2Y__": (two_year.get("coverage_display_ar")
                            or "—"),
        "__AIS_2Y__": _fmt(two_year.get("ais_visible") or 0),
        "__OFF_2Y__": _fmt(two_year.get("official") or 0),
        "__BANIAS_COVERAGE__": f"{ban.get('coverage_pct') or 0:.1f}%",
        "__COVERAGE_YEAR_ROWS__": _coverage_year_rows(s),
        "__COV_BASE_YEAR__": cov_block.get("index_base_year") or base_y,
        "__JUMP_LT_FROM__": _fmt(jump.get("latakia_tartus_from") or 0),
        "__JUMP_LT_TO__": _fmt(jump.get("latakia_tartus_to") or 0),
        "__JUMP_LT_PCT__": _signed_pct(
            jump.get("latakia_tartus_change_pct")),
        "__JUMP_COAST_FROM__": _fmt(jump.get("coast_from") or 0),
        "__JUMP_COAST_TO__": _fmt(jump.get("coast_to") or 0),
        "__JUMP_COAST_PCT__": _signed_pct(jump.get("coast_change_pct")),
        "__JUMP_TARTUS_SHARE__": (
            f"{jump['tartus_share_of_coast_change_pct']:.1f}%"
            if jump.get("tartus_share_of_coast_change_pct") is not None
            else "—"),
        "__RAMP_2025_JAN__": _fmt(jump_monthly.get("2025-01") or 0),
        "__RAMP_2025_JUL__": _fmt(jump_monthly.get("2025-07") or 0),
        "__LSCI__": f"{lsci['index']:.1f}",
        "__LSCI_YOY__": _signed_pct(lsci.get("yoy_pct")),
        "__LSCI_QOQ__": _signed_pct(lsci.get("qoq_pct")),
        "__LSCI_RANK__": lsci.get("rank") or "—",
        "__QUARTER_AR__": _ar_quarter(lsci.get("quarter")),
        "__PLSCI_LTK__": f"{(plsci.get('SYLTK') or [{'index': 0}])[-1]['index']:.1f}",
        "__PLSCI_TTS__": f"{(plsci.get('SYTTS') or [{'index': 0}])[-1]['index']:.1f}",
        "__PLSCI_LTK_YOY__": _signed_pct(
            _series_yoy(plsci.get("SYLTK") or [])),
        "__PLSCI_TTS_YOY__": _signed_pct(
            _series_yoy(plsci.get("SYTTS") or [])),
        "__LSCI_BASE__": (f"{lsci_base:.1f}" if lsci_base else "—"),
        "__LSCI_BASE_QUARTER_AR__": _ar_quarter(lsci_base_q),
        "__LSCI_PREV__": (f"{lsci_prev:.1f}" if lsci_prev else "—"),
        "__PLSCI_LTK_QUARTER_AR__": _ar_quarter(
            (plsci.get("SYLTK") or [{}])[-1].get("quarter")),
        "__PLSCI_TTS_QUARTER_AR__": _ar_quarter(
            (plsci.get("SYTTS") or [{}])[-1].get("quarter")),
        "__UNCTAD_FETCHED__": (
            ((s.get("unctad") or {}).get("fetched_at") or "")[:10]
            or "—"),
        # Source-update date verified from the UNCTAD Data Hub bulk
        # files on 2027-01-02 (latest quarter Q3 2026, no Q4 yet).
        # Shown only while that quarter is the latest, so a future
        # quarter can never inherit a stale update date.
        "__UNCTAD_SOURCE_UPDATED__": (
            "آخر تحديث للمصدر 28 أيلول 2026؛ "
            if lsci.get("quarter") == "2026-Q3" else ""),
        "__AIS_CONT_COAST__": _fmt(conc.get("سوريا", 0)),
        "__AIS_CONT_COAST_YOY__": _signed_pct(_ais_yoy(None)),
        # Year-ago base counts beside every YoY container percent, so
        # the percent is recomputable from the page alone (2027-01-02).
        "__AIS_CONT_COAST_BASE__": _fmt(
            _ais_container(None, _prev_quarter(quarter))),
        "__AIS_CONT_LAT__": _fmt(conc.get("اللاذقية", 0)),
        "__AIS_CONT_LAT_YOY__": _signed_pct(_ais_yoy("port26")),
        "__AIS_CONT_LAT_BASE__": _fmt(
            _ais_container("port26", _prev_quarter(quarter))),
        "__AIS_CONT_TART__": _fmt(conc.get("طرطوس", 0)),
        "__AIS_CONT_TART_YOY__": _signed_pct(_ais_yoy("port2227")),
        "__AIS_CONT_TART_BASE__": _fmt(
            _ais_container("port2227", _prev_quarter(quarter))),
        "__QOQ_SENTENCE__": qoq_sentence,
        "__W13_START__": coast13.get("start")
        or any_port.get("calls_13w_start", ""),
        "__W13_PREV_START__": coast13.get("prev_start")
        or any_port.get("calls_13w_prev_start", ""),
        "__W13_PREV_END__": coast13.get("prev_end")
        or any_port.get("calls_13w_prev_end", ""),
        "__W13_CALLS__": _fmt(w13_calls),
        "__W13_PREV__": _fmt(w13_prev),
        "__W13_PCT__": (f"نحو {w13_pct:+.0f}%".replace("-", "−")
                        if w13_pct is not None else "—"),
        "__BANIAS_TONNES_SENTENCE__": ban_tonnes_sentence,
        "__RAW_SHA_SHORT__": (s.get("raw_sha256") or "")[:16],
    }
    html = TEMPLATE
    for token, value in subs.items():
        html = html.replace(token, str(value))
    if not unctad_complete:
        # Fail closed, in place: same section, same heading, no
        # numbers, no chart. PortWatch sections are untouched, and
        # the JS guards below tolerate the missing chart elements.
        html = _re.sub(
            r'<section id="unctad">.*?</section>',
            '<section id="unctad">\n'
            '      <h2>ربط الحاويات — UNCTAD</h2>\n'
            '      <p>مصدر مختلف النطاق: مؤشر ربعي لاتصال خطوط '
            'حاويات مجدولة، حاويات فقط. لا يقيس حجم الشحن ولا '
            'يقيس الناقلات، ولا تُقارن مستويات البلد والميناء '
            'مباشرة. إحدى سلاسل UNCTAD (سوريا أو اللاذقية أو '
            'طرطوس) غير متاحة في هذا التحديث، فلا تُعرض أي أرقام '
            'هنا حتى تكتمل السلاسل الثلاث؛ أرقام PortWatch أعلاه '
            'لا تتأثر بهذا القسم ولا تُجمع معه. بانياس غير موجود '
            'في هذا المؤشر أصلاً.</p>\n'
            '      <p class="src"><b>المصدر: United Nations Trade '
            'and Development Data Hub</b>، UNCTADstat (US.LSCI '
            'وUS.PLSCI؛ بيانات MDS Transmodal)، بترخيص '
            'CC BY 3.0 IGO.</p>\n'
            '    </section>',
            html, count=1, flags=_re.S)
    return html

TEMPLATE = r'''
<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>مؤشر الموانئ السورية | نداءات AIS في اللاذقية وبانياس وطرطوس</title>
<meta name="description" content="نداءات السفن المرئية بإشارات AIS في اللاذقية وبانياس وطرطوس، من بيانات IMF PortWatch حتى __DATE_MAX__، مع مقارنة بالأرقام الرسمية ومؤشرات UNCTAD.">
<link rel="canonical" href="https://fahad0samara.github.io/Syrian-Ports-Indicator/">
<meta property="og:type" content="website">
<meta property="og:title" content="مؤشر الموانئ السورية | نداءات AIS في اللاذقية وبانياس وطرطوس">
<meta property="og:description" content="نداءات السفن المرئية بإشارات AIS في اللاذقية وبانياس وطرطوس، من بيانات IMF PortWatch حتى __DATE_MAX__، مع مقارنة بالأرقام الرسمية ومؤشرات UNCTAD.">
<meta property="og:url" content="https://fahad0samara.github.io/Syrian-Ports-Indicator/">
<meta name="twitter:card" content="summary">
<meta name="twitter:title" content="مؤشر الموانئ السورية | نداءات AIS في اللاذقية وبانياس وطرطوس">
<meta name="twitter:description" content="نداءات السفن المرئية بإشارات AIS في اللاذقية وبانياس وطرطوس، من بيانات IMF PortWatch حتى __DATE_MAX__، مع مقارنة بالأرقام الرسمية ومؤشرات UNCTAD.">
<style>
:root{
  --navy:#002244; --blue:#00639f; --teal:#007068; --orange:#a84307;
  --ink:#1c1a16; --muted:#4c5d6b; --rule:#c9d4dd; --rule-dark:#002244;
  --paper:#f3efe4; --sheet:#fffdf7; --wash:#eef1f3; --sea:#dcebf3; --land:#f2e8d2;
  --band-blue:#e6eff5; --band-sand:#f7edd8; --band-green:#e9f0e6; --band-rust:#f9ecdf; --band-grey:#eceff1;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--paper);color:var(--ink);
  font-family:"Noto Naskh Arabic","Traditional Arabic",Georgia,serif;
  font-size:17px;line-height:1.75;font-variant-numeric:tabular-nums}
h1,h2,h3,.sans,nav,button,.fig-title,.tbl caption,.src,.note{font-family:"Noto Kufi Arabic","Noto Sans Arabic",Helvetica,Arial,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:0 28px;background:var(--sheet);border-inline:1px solid #ddd3bd}
a{color:var(--blue);text-underline-offset:3px}
::selection{background:var(--navy);color:#fff}
.skip{position:absolute;inset-inline-start:16px;top:-60px;z-index:10;background:var(--navy);color:#fff;padding:12px 18px;font-family:"Noto Kufi Arabic",sans-serif;font-size:14px}
.skip:focus-visible{top:12px;outline:3px solid var(--blue);outline-offset:2px}
.toprule{height:6px;background:var(--navy)}
/* title block: series/source/update metadata lives in the byline
   under the h1, never as an eyebrow/masthead above it */
h1{font-size:44px;line-height:1.35;color:var(--navy);margin:0 0 6px;font-weight:800;max-width:880px}
.subtitle{font-size:20px;color:#33475b;margin:0 0 18px;max-width:840px;line-height:1.7}
.byline{font-family:"Noto Kufi Arabic",sans-serif;font-size:13px;color:var(--muted);border-top:1px solid var(--rule);border-bottom:1px solid var(--rule);padding:8px 0;display:flex;gap:28px;flex-wrap:wrap}
.byline b{color:var(--navy)}
.disclaimer{font-size:13.5px;color:var(--muted);margin:12px 0 0;max-width:880px}
/* layout: report column + margin rail */
.grid{display:grid;grid-template-columns:minmax(0,980px);justify-content:center;margin-top:8px}
.grid>*{min-width:0}
img,svg{max-width:100%}
h2{font-size:30px;color:var(--navy);margin:0 0 4px;padding-top:18px;border-top:3px solid var(--navy);font-weight:800}
.lede{font-size:18.5px;line-height:1.85}
p{margin:10px 0}
/* findings are parallel results, not steps, and nothing refers to
   them by number, so they carry no decorative 1-5 numbering */
.findings{padding:0;margin:14px 0;list-style:none}
.findings li{padding:12px 0;border-bottom:1px solid var(--rule)}
.findings b{color:var(--navy)}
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
.chart-scroll{overflow-x:auto}
.scroll-hint{display:none;font-family:"Noto Kufi Arabic",sans-serif;font-size:12.5px;color:var(--muted);margin:6px 0 0}
svg.chart text{font-family:"Noto Kufi Arabic","Noto Sans Arabic",sans-serif}
.legend{display:flex;gap:20px;flex-wrap:wrap;font-family:"Noto Kufi Arabic",sans-serif;font-size:13px;margin:8px 0}
.legend button{background:none;border:0;padding:10px 4px;min-height:44px;cursor:pointer;font:inherit;color:var(--ink);display:flex;align-items:center;gap:7px}
.legend button[aria-pressed="false"]{color:var(--muted);text-decoration:line-through}
.legend button[aria-pressed="false"] .sw{opacity:.3}
.sw{width:14px;height:14px;display:inline-block;flex:none}
.sw.round{border-radius:50%}
.controls{display:flex;gap:0;margin:10px 0;font-family:"Noto Kufi Arabic",sans-serif}
.controls button{background:#fff;border:1px solid var(--navy);color:var(--navy);padding:10px 18px;min-height:44px;font:inherit;font-size:14px;cursor:pointer;margin-inline-start:-1px}
.controls button:first-child{margin-inline-start:0}
.controls button[aria-pressed="true"]{background:var(--navy);color:#fff;font-weight:700}
.controls button:focus-visible,.legend button:focus-visible,a:focus-visible,.tbl-wrap:focus-visible,.chart-scroll:focus-visible{outline:3px solid var(--blue);outline-offset:2px}
svg.chart [tabindex]:focus-visible{outline:3px solid var(--blue);outline-offset:2px}
.map-frame{border:1px solid var(--rule)}
.readout{font-family:"Noto Kufi Arabic",sans-serif;font-size:13.5px;color:var(--navy);min-height:24px;margin:6px 0 0}
/* tables */
.tbl-wrap{overflow-x:auto}
.tbl-wrap .scroll-hint{display:none}
table.tbl{width:100%;border-collapse:collapse;font-family:"Noto Kufi Arabic",sans-serif;font-size:14.5px;margin:10px 0 4px}
.tbl caption{text-align:right;font-weight:800;color:var(--navy);font-size:16px;padding:0 0 8px}
.tbl caption .fig-no{color:var(--blue)}
.tbl th{border-top:2px solid var(--navy);border-bottom:1px solid var(--navy);padding:8px 8px;text-align:left;font-size:13px;color:var(--navy)}
.tbl th:first-child{text-align:right}
.tbl td{border-bottom:1px solid var(--rule);padding:8px;text-align:left;font-variant-numeric:tabular-nums}
.tbl td:first-child{text-align:right}
.tbl tr.total td{border-top:1px solid var(--navy);border-bottom:2px solid var(--navy);font-weight:800;color:var(--navy)}
.tbl .warn{color:var(--orange);font-weight:700}
/* ports: three columns, all visible together, no tabs */
.port-columns{display:grid;grid-template-columns:repeat(3,1fr);gap:28px;margin-top:20px}
.port-col{border-top:3px solid var(--blue);padding-top:16px;min-width:0}
.port-col.banias{border-top:3px dashed var(--orange)}
.port-col h3{margin:0;color:var(--navy);font-size:20px}
.port-big{font-family:"Noto Kufi Arabic",sans-serif;font-size:52px;font-weight:800;line-height:1;margin:8px 0 4px}
.port-cap{color:var(--muted);font-size:14px}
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
footer .refs{font-family:"Noto Kufi Arabic",sans-serif;font-size:12.5px;line-height:2;word-break:break-all;direction:ltr;text-align:left}
footer b{color:var(--navy)}
/* coloured report bands */
.titleband{background:var(--band-sand);margin:0 -28px;padding:34px 28px 22px;border-bottom:1px solid #e2d3ae}
main section{margin:0 -28px;padding:40px 28px 36px}
#summary{background:var(--band-blue)}
#map{background:var(--band-sand)}
#ports{background:var(--band-green)}
#audit{background:var(--band-rust)}
#method{background:var(--band-green)}
#annex{background:var(--band-grey)}
#trend,#unctad{background:var(--sheet)}
.tbl th{background:var(--band-blue)}
.tbl tbody tr:nth-child(even) td{background:rgba(230,239,245,.55)}
.controls button{background:var(--sheet)}
/* padded mat so graticule/scale labels never sit on the frame edge */
.map-frame{border:1px solid #b9c9d4;background:var(--sheet);padding:12px}
footer{background:var(--navy);color:#cfdde7;margin:0 -28px;padding:24px 28px 44px;border-top:0}
footer b{color:#fff}
footer a{color:#ffd9a8}
/* 44px+ touch target for the inline source link: transparent padding
   cancelled by negative margins, so text position/layout is unchanged */
footer a.src-link{display:inline-block;padding:12px 6px;margin:-12px -6px}
@media (max-width:760px){
  .port-columns{grid-template-columns:1fr}
  .port-big{font-size:42px}
  /* SVG viewBox text would render at ~5px; keep charts at a legible
     width and scroll them inside their figure instead. */
  .chart-scroll svg.chart{min-width:700px}
  .scroll-hint{display:block}
  .tbl th:first-child,.tbl td:first-child{position:sticky;inset-inline-start:0;background:var(--band-grey);z-index:1}
  #audit .tbl th:first-child,#audit .tbl td:first-child{background:var(--band-rust)}
  .tbl tbody tr:nth-child(even) td:first-child{background:#e2e7eb}
  #audit .tbl tbody tr:nth-child(even) td:first-child{background:#f3e2d2}
  .tbl caption{position:sticky;inset-inline-start:0;max-width:calc(100vw - 72px)}
  .byline{gap:6px 20px}
}
@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
@media (max-width:900px){
  .grid{grid-template-columns:minmax(0,1fr);gap:8px}
  table.tbl{font-size:13px}
  h1{font-size:32px}.subtitle{font-size:17.5px}
  .cols2{grid-template-columns:1fr;gap:4px}
  .wrap{padding:0 18px}
  .titleband,main section,footer{margin-inline:-18px;padding-inline:18px}
  .typebar{grid-template-columns:84px 1fr 88px}
}
@media print{.chart-scroll,.tbl-wrap{overflow:visible}.chart-scroll svg.chart{min-width:0}.scroll-hint{display:none!important}table.tbl{font-size:11px}}
</style>
</head>
<body>
<noscript><p class="disclaimer"><b>بلا جافاسكربت:</b> الرسوم الخمسة وبطاقات الموانئ الثلاثة وجدولا الملحق (٢ و٣) تُبنى بجافاسكربت، فتبقى فارغة هنا — والفراغ مو صفر ولا غياب حركة. الخلاصة والجدول ١ مكتوبان بالصفحة نفسها وبيضلوا ظاهرين بأرقامهم وتحذيراتهم.</p></noscript>
<a class="skip" href="#summary">تخطَّ إلى الخلاصة</a>
<div class="toprule"></div>
<div class="wrap">
  <header class="titleband">
  <h1>النداءات المرئية في موانئ سوريا، __FIRST_YEAR__–__LATEST_YEAR__</h1>
  <p class="subtitle">حتى __DATE_AR__ بلغ مجموع النداءات المسجلة بإشارات AIS في اللاذقية وبانياس وطرطوس __TOTAL__ نداءً. الرقم أعلى بكثير من مستويات __PREV_YEAR__، غير أن تغطية AIS اتسعت خلال تلك السنة، فالمقارنة السنوية ليست نظيفة. وفي بانياس غابت الناقلات عن البيانات تماماً.</p>
  <div class="byline">
    <span><b>مؤشرات عالية التردد — سوريا</b></span>
    <span>المصدر الأساسي: <b>IMF PortWatch</b></span>
    <span>البيانات حتى <b><bdi>__DATE_MAX__</bdi></b></span>
    <span>آخر تحديث: سُحبت البيانات في <bdi>__FETCHED__</bdi> · تحديث أسبوعي · تجميعات فقط</span>
  </div>
  <p class="disclaimer">النداء المرئي ليس إحصاءً كاملاً لدخول السفن، ولا يقيس قيمة الشحن أو وزنه. تصميم الصفحة مستوحى من تقارير البنك الدولي؛ ليست منشوراً صادراً عنه ولا تحمل شعاره.</p>
  </header>

  <div class="grid">
  <main>
    <section id="summary">
      <h2>الخلاصة</h2>
      <p class="lede">سجّلت بيانات AIS <b>__TOTAL__ نداءً</b> في الموانئ الثلاثة حتى __DATE_AR__، مقابل __TOTAL_BASE__ نداءً في عام __BASE_YEAR__ بأكمله. لا يجوز عزو الفرق كله إلى نمو الحركة: تغطية AIS توسّعت خلال __PREV_YEAR__، فدخلت في العدّ سفن كانت تمرّ سابقاً من دون أن تظهر. لذلك تُعرض مقارنتان للنمو بدل رقم واحد، وتُقارن النتائج بالأرقام الرسمية في قسم المقارنة مع الأرقام الرسمية.</p>
      <ul class="findings">
        <li><b>النمو الأقرب للمقارنة: أشهر كاملة.</b> ‏__GROWTH_JULNOV__ في أشهر تموز–تشرين الثاني (__JULNOV_PAIR__ نداءً مرئياً)، وهي المقارنة المقدَّمة لأنها تستبعد أشهر __PREV_YEAR__ الأولى حين كانت التغطية أضعف بوضوح، لكنها لا تثبت أن التغطية ثبتت بعد ذلك. __SENSITIVITY__ أما مقارنة الفترة نفسها من السنتين فتعطي __GROWTH_YOY__ (نداءات AIS المرئية في الموانئ الثلاثة: __TOTAL_YTD__ من <bdi>__YOY_LATEST_START__</bdi> إلى <bdi>__YOY_AS_OF__</bdi> مقابل __PREV_SAME__ من <bdi>__YOY_PREV_START__</bdi> إلى <bdi>__YOY_PREV_CUTOFF__</bdi>؛ وبلغ مجموع __YOY_PREV_YEAR__ كاملة __TOTAL_YOY_PREV_FULL__)، وهي أشد تلوثاً بانكشاف التغطية فتُعرض سياقاً لا نمواً فعلياً ولا عنواناً.</li>
        <li><b>طرطوس: __TARTUS_CALLS__ نداءً.</b> يمثّل ذلك __TARTUS_SHARE__% من مجموع __STORY_YEAR__ المرئي، مقابل __TARTUS_BASE__ نداءً فقط في __BASE_YEAR__. بدأ رصد الميناء يتحسّن في __PREV_YEAR__، لذا لا يمكن فصل أثر التغطية عن تغيّر الحركة الفعلية في هذه القفزة.</li>
        <li><b>اللاذقية والحاويات.</b> بلغ المجموع __LATAKIA_CALLS__ نداء، منها __LATAKIA_CONTAINER__ لسفن حاويات، أي __LATAKIA_CONTAINER_SHARE__% من نداءات الميناء المرئية.</li>
        <li><b>بانياس: صفر ناقلات.</b> لم يتجاوز المجموع المرئي __BANIAS_CALLS__ نداءً، ولم تظهر أي ناقلة: <b>__BANIAS_AIS__ من __BANIAS_OFFICIAL__</b> في الأرقام الرسمية لفترة المقارنة. الغياب هنا غياب إشارة — الناقلات مطفأة أو غير ملتقطة — ولا يدل على توقف الإمداد.</li>
        <li><b>فجوة مقابل الرسمي.</b> في اللاذقية وطرطوس معاً، عادلت النداءات المرئية في النصف الأول من __H1_YEAR__ نسبة __COVERAGE_H1__ من الرقم الرسمي (__AIS_H1__ نداء AIS مرئياً من __OFF_H1__ سفينة في الرقم الرسمي؛ تعريف «السفينة» الرسمي غير موثّق في المصدر المنشور، فقد لا يطابق نداء AIS واحداً لواحد). لا مقام رسمي لكل ميناء على حدة، فلا نعرف توزيع الفجوة بين اللاذقية وطرطوس، ولا تُحسب تغطية لكل سنة منفردة (الجدول ١).</li>
      </ul><p class="note"><b>تحذير تغطية:</b> مقارنة النمو بنفس الفترة من السنة الماضية تخلط زيادة النداءات المرئية بانكشاف تغطية AIS، لأن التغطية صعدت داخل __PREV_YEAR__؛ لذلك قُدّمت مقارنة تموز–تشرين الثاني (أشهر كاملة) مع مدى حساسية نوافذها المجاورة، من دون ادعاء أن التغطية ثبتت.</p>
    </section>


    <section id="map">
      <h2>الخريطة والموانئ</h2>
      <figure>
        <p class="fig-title"><span class="fig-no">الشكل ١ •</span> النداءات المرئية بحسب الميناء، __MAP_Y1__–__MAP_Y3__</p>
        <p class="fig-sub">مساحة الدائرة تتناسب مع عدد النداءات المرئية؛ الرقم المكتوب هو المرجع. دائرة بانياس فارغة ومتقطعة لأن ناقلاته لا تظهر في البيانات.</p>
        <div class="controls" role="group" aria-label="اختيار سنة الخريطة">
          <button type="button" data-year="__MAP_Y1__" aria-pressed="false">__MAP_Y1__</button>
          <button type="button" data-year="__MAP_Y2__" aria-pressed="false">__MAP_Y2__</button>
          <button type="button" data-year="__MAP_Y3__" aria-pressed="true">__MAP_Y3__ (حتى __DATE_MD__)</button>
        </div>
        <div class="map-frame chart-scroll" tabindex="0" role="region" aria-label="خريطة قابلة للتمرير أفقياً على الشاشات الضيقة"><svg class="chart" id="mapSvg" viewBox="0 0 860 560" role="img" aria-label="خريطة الساحل السوري: اللاذقية وبانياس وطرطوس وعدد النداءات المرئية في كل ميناء"></svg></div><p class="scroll-hint">مرّر الخريطة أفقياً لقراءة التسميات.</p>
        <p class="readout" id="mapReadout" aria-live="polite"></p>
        <p class="src"><b>المصدر:</b> IMF PortWatch. <b>ملاحظة:</b> خط الساحل مبسّط لغرض العرض، وليس حداً رسمياً ولا صالحاً للملاحة. مواقع الموانئ تقريبية، وللدائرة حدّ أدنى للحجم حتى تبقى مقروءة؛ وصفر النداءات لا تُرسم له دائرة أصلاً.</p>
      </figure>
    </section>

    <section id="trend">
      <h2>الحركة عبر الزمن</h2>
      <p>لم يتجاوز مجموع __BASE_YEAR__ المرئي __TOTAL_BASE__ نداءً على الساحل كله، ثم بلغ __TOTAL_PREV_FULL__ في __PREV_YEAR__. لكن التغطية توسّعت خلال __PREV_YEAR__ نفسها، من رصد ضعيف في أشهرها الأولى إلى رصد أوسع لاحقاً، فأي مقارنة تعبر تلك السنة تخلط بين زيادة الحركة وزيادة الظهور في البيانات. اللوحة (ب) تعرض هذا التحوّل شهراً بشهر.</p>
      <figure>
        <p class="fig-title"><span class="fig-no">الشكل ٢ •</span> النداءات المرئية، __FIRST_YEAR__–__LATEST_YEAR__</p>
        <p class="panel-label">أ. المجموع السنوي بحسب الميناء</p>
        <p class="panel-sub">نداءات مرئية في السنة؛ __LATEST_YEAR__ حتى __DATE_MAX_AR__</p>
        <div class="chart-scroll" tabindex="0" role="region" aria-label="رسم قابل للتمرير أفقياً على الشاشات الضيقة"><svg class="chart" id="yearChart" viewBox="0 0 860 340" role="img" aria-label="أعمدة سنوية للنداءات المرئية حسب الميناء"></svg></div><p class="scroll-hint">مرّر الرسم أفقياً لقراءة التسميات.</p>
        <p class="panel-label">ب. المجموع الشهري منذ __BASE_YEAR__</p>
        <p class="panel-sub">أعمدة مكدّسة بحسب الميناء؛ عمود الشهر الأخير مخطَّط لأنه جزئي حتى __DATE_MAX__ ولا يُقارن بشهر كامل. النقر على اسم ميناء يخفيه أو يعيده.</p>
        <div class="legend" id="monthLegend"></div>
        <div class="chart-scroll" tabindex="0" role="region" aria-label="رسم قابل للتمرير أفقياً على الشاشات الضيقة"><svg class="chart" id="monthChart" viewBox="0 0 860 320" role="img" aria-label="أعمدة شهرية مكدسة للنداءات المرئية منذ __BASE_YEAR__"></svg></div><p class="scroll-hint">مرّر الرسم أفقياً لقراءة التسميات.</p>
        <p class="readout" id="monthReadout" aria-live="polite">مرّر المؤشر فوق عمود لعرض تفاصيل الشهر.</p>
        <p class="src"><b>المصدر:</b> IMF PortWatch؛ التجميع للمشروع. <b>ملاحظة:</b> حضور بانياس ضئيل في اللوحتين لأن ناقلاته مطفأة الإشارة في الغالب (انظر المقارنة مع الأرقام الرسمية). الميناء مُبقى في الرسم رغم ذلك.</p>
      </figure>
    </section>

    <section id="ports">
      <h2>الموانئ الثلاثة</h2>
      <p>الحصص محسوبة من مجموع النداءات المرئية على الساحل، لا من الحركة الفعلية الكاملة، وهي غير معروفة.</p>
      <div class="port-columns" id="portColumns"></div>
      <p class="src"><b>المصدر:</b> IMF PortWatch. <b>ملاحظة:</b> حصص الأنواع محسوبة من النداءات المرئية فقط ومقرّبة إلى عُشر نقطة مئوية؛ قد لا تجمع 100% تماماً. حصة كل ميناء هي حصته من المرئي على الساحل، لا من الحركة الفعلية؛ وقد لا تجمع الحصص 100% بسبب التقريب.</p>
    </section>

    <section id="audit">
      <h2>مقابل الأرقام الرسمية</h2>
      <p>أرقام هيئة الموانئ، كما تنشرها SANA، أعلى بكثير من النداءات الملتقطة بـ AIS. المؤشر إذاً مقياس لاتجاه الحركة المرئية، وليس بديلاً عن العدد الرسمي.</p>
      <figure>
        <p class="fig-title"><span class="fig-no">الشكل ٣ •</span> الرسمي والمرئي بـ AIS</p>
        <p class="fig-sub">البسط نداءات AIS مرئية والمقام سفن أو ناقلات في الرقم الرسمي (تعريف الوحدة الرسمية غير موثّق)؛ فترة «السنتين» بلا حدود دقيقة فتُعرض نسبتها تقريباً جذرياً بلا عُشر نقطة، ولا مقام رسمي لكل ميناء على حدة</p>
        <div class="chart-scroll" tabindex="0" role="region" aria-label="رسم قابل للتمرير أفقياً على الشاشات الضيقة"><svg class="chart" id="auditChart" viewBox="0 0 860 300" role="img" aria-label="الأرقام الرسمية مقابل النداءات المرئية بـ AIS في ثلاث فترات مقارنة"></svg></div><p class="scroll-hint">مرّر الرسم أفقياً لقراءة التسميات.</p>
        <p class="src"><b>المصدر:</b> هيئة الموانئ عبر SANA (الرسمي)، وIMF PortWatch (المرئي). <b>ملاحظة:</b> مقارنة بانياس ناقلة بناقلة، ونتيجتها صفر. ظهرت هناك __BANIAS_ALL_TYPES__ نداءً لأنواع أخرى في الفترة نفسها، وهي خارج هذه المقارنة.</p>
      </figure>
      <h3>التغطية سنةً بسنة: ما يمكن حسابه وما لا يمكن</h3>
      <p>التغطية هي المرئي بـ AIS مقسوماً على الرسمي، للنطاق والفترة نفسيهما تماماً. الأرقام الرسمية المتاحة لهذا المشروع ليست سنوية: نصف سنة مطابق تماماً (النصف الأول من __H1_YEAR__: __AIS_H1__ مرئياً من __OFF_H1__ رسمياً، أي __COVERAGE_H1__)، ومجموع «سنتين» بلا حدود دقيقة (__AIS_2Y__ من __OFF_2Y__، أي __COVERAGE_2Y__)، وناقلات بانياس في فترة السنتين (__BANIAS_AIS__ من __BANIAS_OFFICIAL__، أي __BANIAS_COVERAGE__). لا يوجد بينها مقام رسمي لأي سنة تقويمية وحدها، فلا تُحسب نسبة تغطية لأي سنة منفردة من البيانات المتاحة، ولا تُقدَّر بتقسيم مجموع السنتين أو بتعميم نسبة نصف السنة على سنوات أخرى — لأن التغطية نفسها هي ما تغيّر. ما يُعرض بدلاً من ذلك لكل سنة هو مؤشر النداءات المرئية، مع إعلان غياب المقام صراحة في الجدول.</p>
      <div class="tbl-wrap" tabindex="0" role="region" aria-label="جدول قابل للتمرير أفقياً على الشاشات الضيقة"><table class="tbl" id="coverageYearTable">
        <caption><span class="fig-no">الجدول ١ •</span> مؤشر النداءات المرئية وتغطية AIS، سنةً بسنة</caption>
        <thead><tr><th>السنة</th><th>مرئي AIS — اللاذقية وطرطوس</th><th>مؤشر المرئي (__COV_BASE_YEAR__ = 100)</th><th>تغيّر المرئي سنوياً</th><th>تغطية AIS (مرئي ÷ رسمي السنة)</th></tr></thead>
        <tbody>__COVERAGE_YEAR_ROWS__</tbody>
      </table></div>
      <p class="note"><b>تحذير — قفزة 2025:</b> صعد مرئي اللاذقية وطرطوس من __JUMP_LT_FROM__ نداءً في __COV_BASE_YEAR__ إلى __JUMP_LT_TO__ في 2025 (__JUMP_LT_PCT__)، والساحل كله من __JUMP_COAST_FROM__ إلى __JUMP_COAST_TO__ (__JUMP_COAST_PCT__)، وطرطوس وحدها __JUMP_TARTUS_SHARE__ من زيادة الساحل. جزء من هذه القفزة سفن عادت تشغّل إشارة AIS أو دخلت نطاق الالتقاط، لا سفن جديدة كلها؛ ونسبة كلٍّ منهما غير معروفة من البيانات المتاحة. داخل 2025 نفسها صعد المرئي الشهري على الساحل من __RAMP_2025_JAN__ نداءً في كانون الثاني إلى __RAMP_2025_JUL__ في تموز، وهو نمط انكشاف تغطية خلال السنة لا قفزة حركة في شهر واحد. لذلك المؤشر أعلاه مؤشر ظهور في الإشارة، لا مؤشر حركة فعلية، وصفّ السنة الأخيرة جزئي حتى __DATE_MAX__ فلا يُقارن تغيّره السنوي بسنة كاملة. بانياس خارج نطاق المؤشر لأن ناقلاته غير مرئية أصلاً؛ تغطيته في فترة السنتين __BANIAS_COVERAGE__ كما في الشكل أعلاه. يُحسب عمود التغطية تلقائياً متى توفّر رقم رسمي لسنة تقويمية كاملة بالنطاق نفسه.</p>
    </section>

    <section id="unctad">
      <h2>ربط الحاويات — UNCTAD</h2>
      <p>تنشر UNCTAD مؤشرين ربعيين لاتصال خطوط الحاويات المجدولة: LSCI لسوريا وPLSCI لكل ميناء، من جداول خطوط مجدولة معلنة (بيانات MDS Transmodal عبر UNCTAD)، وهي مصدر مختلف النطاق تماماً عن إشارات AIS. حاويات فقط: لا يقيس حجم الشحن ولا يقيس الناقلات ولا النداءات الفعلية، وخدمة مجدولة قد لا تصل. الأساس 100 هو متوسط الربع الأول من 2023، ولا تُقارن مستويات البلد والميناء مباشرة. آخر ربع متاح هو __QUARTER_AR__، أي أقدم قليلاً من بيانات AIS.</p>
      <figure>
        <p class="fig-title"><span class="fig-no">الشكل ٤ •</span> LSCI وPLSCI، __FIRST_YEAR__–__LATEST_YEAR__</p>
        <p class="fig-sub">كل سلسلة مطبَّعة إلى 100 في أول ربع لها، فالمحور واحد لكن المقاييس منفصلة ولا تُقارن المستويات بين البلد والميناء؛ القيم الأصلية في التسميات والقراءة. __QUARTER_AR__: سوريا __LSCI__ (المرتبة __LSCI_RANK__ عالمياً)، من قاعدة __LSCI_BASE__ في __LSCI_BASE_QUARTER_AR__، أي __LSCI_YOY__ سنوياً من قاعدة منخفضة، لكنه هبط ربعياً __LSCI_QOQ__ من __LSCI_PREV__ في الربع السابق؛ فالنسبة السنوية لا تُقرأ وحدها. الميناءان منفصلان: اللاذقية __PLSCI_LTK__ في __PLSCI_LTK_QUARTER_AR__ (__PLSCI_LTK_YOY__ سنوياً)، وطرطوس __PLSCI_TTS__ في __PLSCI_TTS_QUARTER_AR__ (__PLSCI_TTS_YOY__ سنوياً). بانياس غير موجود في هذا المؤشر أصلاً، فلا قيمة له هنا ولا يعني غيابه صفراً.</p>
        <div class="legend" id="unctadLegend"></div>
        <div class="chart-scroll" tabindex="0" role="region" aria-label="رسم قابل للتمرير أفقياً على الشاشات الضيقة"><svg class="chart" id="unctadChart" viewBox="0 0 860 340" role="img" aria-label="خطوط مؤشرات ربط الحاويات UNCTAD منذ 2019"></svg></div><p class="scroll-hint">مرّر الرسم أفقياً لقراءة التسميات.</p>
        <p class="readout" id="unctadReadout" aria-live="polite">مرّر المؤشر قرب خط لعرض قيمة الربع.</p>
        <p class="src"><b>المصدر: مركز بيانات الأمم المتحدة للتجارة والتنمية (United Nations Trade and Development Data Hub)</b>، UNCTADstat (US.LSCI وUS.PLSCI؛ بيانات MDS Transmodal)، بترخيص CC BY 3.0 IGO، والقيم مشتقة/محوّلة من السلسلة المصدر. __UNCTAD_SOURCE_UPDATED__أحدث ربع __QUARTER_AR__، وسُحبت البيانات في __UNCTAD_FETCHED__. <b>ملاحظة:</b> لا بيانات لطرطوس في النصف الثاني من 2021، وينقطع خطه عند تلك الفترة.</p>
      </figure>
      <p><b>مقارنة الاتجاهين.</b> UNCTAD مصدر مختلف النطاق: ربعي ويخص الحاويات فقط، وليس شاهداً ثانياً مستقلاً على مجموع نداءات AIS. على أساس سنوي يتقارب المصدران: تغيّر LSCI سوريا __LSCI_YOY__ وتغيّرت نداءات سفن الحاويات المرئية على الساحل __AIS_CONT_COAST_YOY__ (__AIS_CONT_COAST__ نداءً في الربع مقابل __AIS_CONT_COAST_BASE__ في الربع نفسه قبل عام)؛ وفي اللاذقية بلغت النسبتان __PLSCI_LTK_YOY__ و__AIS_CONT_LAT_YOY__ (__AIS_CONT_LAT__ نداءً مقابل __AIS_CONT_LAT_BASE__ قبل عام). طرطوس استثناء: تغيّر مؤشره __PLSCI_TTS_YOY__ بينما تغيّرت نداءات الحاويات المرئية __AIS_CONT_TART_YOY__ (__AIS_CONT_TART__ نداءً مقابل __AIS_CONT_TART_BASE__ قبل عام)، على قاعدة صغيرة. __QOQ_SENTENCE__جداول الخطوط المنتظمة شيء، والنداءات المحققة شيء آخر، ولا يقيس أيٌّ منهما الشحن ذاته. الاتجاه السنوي إذاً مدعوم من مصدرين، من دون أن يرقى ذلك إلى تأكيد كامل.</p>
    </section>

    <section id="method">
      <h2>المنهجية وحدود المؤشر</h2>
      <div class="cols2">
        <div><h3>نطاق القياس</h3><ul>
          <li>نداءات ملتقطة بـ AIS، بحسب الميناء ونوع السفينة. المصدر يومي منذ __FIRST_YEAR__؛ المنشور هنا تجميعات شهرية وسنوية وأرقام مشتقة، لا الصفوف اليومية.</li>
          <li>اتجاه الحركة المرئية عبر الزمن، بسلسلة مستقلة لكل ميناء.</li>
          <li>تقديرات لحجوم الاستيراد والتصدير من نموذج IMF القائم على تغيّر غاطس السفينة. تقديرات نموذجية، لا أوزان مقاسة على الرصيف.</li>
        </ul></div>
        <div><h3>خارج النطاق</h3><ul>
          <li>قيمة البضائع أو وزنها الفعلي أو تركيبها.</li>
          <li>السفن مطفأة الإشارة، وهي كثيرة؛ ناقلات بانياس أوضح حالة.</li>
          <li>نسبة تغطية AIS لكل سنة منفردة: لا مقام رسمي سنوي في البيانات المتاحة، فتُعرض فترات المقارنة المتوفرة ومؤشر المرئي السنوي فقط (الجدول ١).</li>
          <li>التجارة البرية والاستهلاك المحلي وأي نشاط عسكري.</li>
        </ul></div>
      </div>
      <p><b>تعريفات.</b> AIS (نظام التعريف الآلي للسفن): نظام تعريف تلقائي تبثّ فيه السفينة هويتها وموقعها، وتلتقطه الأقمار الصناعية. النداء المرئي: زيارة سفينة للميناء سجّلتها بيانات IMF PortWatch عبر AIS. LSCI: مؤشر اتصال خطوط الشحن البحري للحاويات LSCI على مستوى البلد. PLSCI: المؤشر نفسه على مستوى الميناء PLSCI.</p>
      <p>تُقرَّب الأطنان لكل نداء إلى عُشر ألف طن؛ الرقم الشهري متقلب ويتبع تركيبة أنواع السفن في ذلك الشهر، ودقة أعلى من ذلك مضللة. كذلك لا يصلح إيقاع ظهور الناقلات مقياساً للإمداد: عرض الفجوات المغلقة وحدها يُخفي الفجوة المفتوحة منذ آخر ظهور، لذلك يُعرضان معاً في جدول الملحق.</p>
    </section>

    <section id="annex">
      <h2>ملحق: الجداول للتحقق</h2>
      <p>البيانات المعروضة في الأشكال، بصيغة جدولية للتحقق وإعادة الاستخدام.</p>
      <div class="tbl-wrap" tabindex="0" role="region" aria-label="جدول قابل للتمرير أفقياً على الشاشات الضيقة"><table class="tbl" id="yearTable">
        <caption><span class="fig-no">الجدول ٢ •</span> النداءات المرئية سنوياً</caption>
        <thead><tr><th>السنة</th><th>اللاذقية</th><th>بانياس</th><th>طرطوس</th><th>المجموع</th></tr></thead>
        <tbody></tbody>
      </table></div>
      <p class="note">«—» لبانياس تعني صفر نداءات مرئية بـ AIS (غياب التقاط)، لا توقف الميناء، وتُكتب شرطة حتى لا يسافر الصفر عند النسخ كأنه حركة صفر. صف السنة الأخيرة جزئي حتى __DATE_MAX__ ولا يقارن بسنة كاملة.</p>
      <div class="tbl-wrap" tabindex="0" role="region" aria-label="جدول قابل للتمرير أفقياً على الشاشات الضيقة"><table class="tbl" id="derivedTable">
        <caption><span class="fig-no">الجدول ٣ •</span> مؤشرات مشتقة بحسب الميناء، حتى __DATE_MAX__</caption>
        <thead><tr><th>الميناء</th><th>نداءات __LATEST_YEAR__</th><th>النوع الأكبر</th><th>أطنان تقديرية لكل نداء</th><th>آخر 13 أسبوعاً مقابل الفترة نفسها قبل 52 أسبوعاً</th><th>ظهور الناقلات</th></tr></thead>
        <tbody></tbody>
      </table></div>
      <p class="note">نافذة الأسابيع الثلاثة عشر: __W13_START__ إلى __DATE_MAX__، مقابل الفترة نفسها قبل 52 أسبوعاً بالضبط (__W13_PREV_START__ إلى __W13_PREV_END__)؛ 91 يوماً في الحالتين. بلغ مجموع الساحل __W13_CALLS__ نداءً مقابل __W13_PREV__، أي __W13_PCT__، وقد يعكس جزء من الفرق تغيّر التغطية لا الحركة.__BANIAS_TONNES_SENTENCE__</p>
    </section>
  </main>

  </div>

  <footer>
    <p><b>المصادر والترخيص.</b> Sources: Kpler; UN Global Platform; IMF PortWatch (<a class="src-link" href="https://portwatch.imf.org">portwatch.imf.org</a>). المنشور تجميعات شهرية وسنوية وأرقام مشتقة، لا البيانات اليومية الخام. تنبيه موثّق في README: نسخ المشروع قبل 2026-12-23 ما زالت في تاريخ git وتحتوي البيانات الخام وبلاطات Esri قديمة؛ لا يُعاد استخدام أيٍّ منهما. Source: United Nations Trade and Development Data Hub (UNCTAD LSCI/PLSCI) — CC BY 3.0 IGO. بصمة مصدر الخام: __RAW_SHA_SHORT__…</p>
    <p><b>إعادة الاستخدام.</b> المنشور تجميعات شهرية وسنوية وأرقام مشتقة؛ البيانات اليومية الخام لا يُعاد نشرها. إعادة الاستخدام خاضعة لشروط IMF، والاستخدام التجاري يتطلب إذناً مسبقاً عبر copyright@imf.org. بيانات IMF ليست مرخّصة CC BY.</p>
    <p><b>مراجع تصميم</b> (للشكل فقط، ولا تعني اعتماداً أو شراكة):</p>
    <p class="refs">
      https://www.worldbank.org/ext/en/country/syria<br>
      https://data.worldbank.org/country/syrian-arab-republic<br>
      https://documents1.worldbank.org/curated/en/099515505222471242/txt/IDU-2e419274-42fc-4ff3-baf4-1ef0c0aef81c.txt<br>
      https://datatopics.worldbank.org/sdgatlas/archive/2018/introduction.html
    </p>
  <p>ملف الأرقام للمطالعة الآلية: <span dir="ltr">data/summary.json</span></p></footer>
</div>

<script>
const DATA = __DATA_JSON__;
const PORTS = [
 {id:'latakia', name:'اللاذقية', latin:'LATAKIA', color:'#00639f'},
 {id:'banias',  name:'بانياس',   latin:'BANIYAS', color:'#a84307'},
 {id:'tartus',  name:'طرطوس',    latin:'TARTUS',  color:'#007068'}
];
const fmt = n => n.toLocaleString('en-US');
const NS='http://www.w3.org/2000/svg';
function el(tag,attrs,parent,text){const e=document.createElementNS(NS,tag);
  for(const k in attrs)e.setAttribute(k,attrs[k]); if(text!=null)e.textContent=text;
  if(parent)parent.appendChild(e); return e;}
function grid(svg,x0,x1,y0,y1,max,step){
  for(let v=0;v<=max;v+=step){const y=y1-(v/max)*(y1-y0);
    el('line',{x1:x0,x2:x1,y1:y,y2:y,stroke:v===0?'#002244':'#dbe4ea','stroke-width':v===0?1.4:1},svg);
    el('text',{x:x0-8,y:y+4,'text-anchor':'end','font-size':12,fill:'#4c5d6b'},svg,fmt(v));}
}

/* ---- Map ---- */
const MAP={lon0:35.10,lon1:36.50,lat0:34.45,lat1:36.15,W:860,H:560};
const mx=lon=>(lon-MAP.lon0)/(MAP.lon1-MAP.lon0)*MAP.W;
const my=lat=>MAP.H-(lat-MAP.lat0)/(MAP.lat1-MAP.lat0)*MAP.H;
// simplified coastline (lon,lat) north->south, editorial
const COAST=[[35.66,36.15],[35.74,36.02],[35.80,35.93],[35.83,35.86],[35.81,35.74],[35.79,35.62],[35.79,35.53],[35.82,35.46],[35.88,35.40],[35.92,35.36],[35.94,35.28],[35.94,35.18],[35.92,35.08],[35.90,34.98],[35.89,34.90],[35.91,34.82],[35.96,34.72],[36.01,34.60],[36.05,34.45]];
const PORTXY={latakia:[35.79,35.53],banias:[35.94,35.18],tartus:[35.89,34.90]};
let mapYear=DATA.meta.latestYear;
function drawMap(){
  const svg=document.getElementById('mapSvg'); svg.innerHTML='';
  el('rect',{x:0,y:0,width:MAP.W,height:MAP.H,fill:'#dcebf3'},svg);
  // land polygon: coast + east edge
  let d=COAST.map((p,i)=>(i?'L':'M')+mx(p[0]).toFixed(1)+' '+my(p[1]).toFixed(1)).join(' ');
  d+=` L ${MAP.W} ${MAP.H} L ${MAP.W} 0 Z`;
  el('path',{d,fill:'#f2e8d2',stroke:'#8aa0b0','stroke-width':1.6},svg);
  // graticule
  [35.5,36.0,36.5].forEach(lon=>{el('line',{x1:mx(lon),x2:mx(lon),y1:0,y2:MAP.H,stroke:'#c9d4dd','stroke-dasharray':'2 5'},svg);
    el('text',{x:mx(lon)+4,y:18,'font-size':12,fill:'#4c5d6b'},svg,lon.toFixed(1)+'°E');});
  [35.0,35.5,36.0].forEach(lat=>{el('line',{x1:0,x2:MAP.W,y1:my(lat),y2:my(lat),stroke:'#c9d4dd','stroke-dasharray':'2 5'},svg);
    el('text',{x:8,y:my(lat)-6,'font-size':12,fill:'#4c5d6b'},svg,lat.toFixed(1)+'°N');});
  // place labels
  const places=[['رأس البسيط',35.82,35.86,'end'],['جبلة',35.92,35.36,'start'],['أرواد',35.86,34.86,'end']];
  el('ellipse',{cx:mx(35.86),cy:my(34.86),rx:7,ry:4.5,fill:'#f2e8d2',stroke:'#8aa0b0'},svg);
  places.forEach(([n,lon,lat,anch])=>el('text',{x:mx(lon)+(anch==='start'?10:-10),y:my(lat)+4,'text-anchor':anch,'font-size':13,fill:'#4c5d6b'},svg,n));
  el('text',{x:mx(35.42),y:my(35.05),'text-anchor':'middle','font-size':17,fill:'#4a6b80','font-weight':700},svg,'البحر المتوسط');
  el('text',{x:mx(36.22),y:my(35.55),'text-anchor':'middle','font-size':19,fill:'#6b5d3f','font-weight':700},svg,'سوريا');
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
    const r=v>0?Math.max(5,2.15*Math.sqrt(v)):0;
    const c=v>0?el('circle',{cx:mx(lon),cy:my(lat),r,
      fill:p.id==='banias'?'none':p.color,'fill-opacity':p.id==='banias'?0:0.55,
      stroke:p.color,'stroke-width':2.2,'stroke-dasharray':p.id==='banias'?'6 4':'none',
      'pointer-events':'none'},svg):null;
    const show=()=>{document.getElementById('mapReadout').textContent=
      `${p.name}: ${fmt(v)} نداءً مرئياً في ${mapYear}${mapYear===DATA.meta.latestYear?' حتى '+DATA.meta.dateLabelAr:''}`+
      (p.id==='banias'?` · دائرة فارغة: الناقلات الرسمية غير مرئية (${fmt(DATA.meta.baniasAis)} من ${fmt(DATA.meta.baniasOfficial)})`:'');};
    if(c){
      // Transparent hit area, visual circle unchanged: r>=30 units is
      // >=44px rendered even at the 700px mobile chart width
      // (60 * 700/860 = 48.8px); small ports (Banias) were 28/20px.
      const hit=el('circle',{cx:mx(lon),cy:my(lat),r:Math.max(r,30),
        class:'map-hit',tabindex:0,role:'button',
        'aria-label':`${p.name}: ${v} نداءً مرئياً في ${mapYear}`,
        fill:'#000','fill-opacity':0,style:'cursor:pointer'},svg);
      hit.addEventListener('click',show); hit.addEventListener('focus',show);
      hit.addEventListener('mouseenter',show);
      hit.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();show();}});}
    el('circle',{cx:mx(lon),cy:my(lat),r:2.6,fill:'#002244','pointer-events':'none'},svg);
    const lx=mx(lon)+r+12;
    el('text',{x:lx,y:my(lat)-2,'font-size':16,'font-weight':800,fill:'#002244','pointer-events':'none'},svg,p.name);
    el('text',{x:lx,y:my(lat)+19,'font-size':13.5,fill:'#33475b','pointer-events':'none'},svg,v>0?`${fmt(v)} نداءً · ${mapYear}`:`— لا نداء مرئياً · ${mapYear}`);
  });
  const total=PORTS.reduce((s,p)=>s+DATA.yearly[p.id][mapYear],0);
  document.getElementById('mapReadout').textContent=
    `المجموع المرئي على الساحل في ${mapYear}${mapYear===DATA.meta.latestYear?' حتى '+DATA.meta.dateLabelAr:''}: ${fmt(total)} نداءً. اختر دائرة ميناء لعرض رقمه.`;
}
document.querySelectorAll('[data-year]').forEach(b=>b.addEventListener('click',()=>{
  document.querySelectorAll('[data-year]').forEach(x=>x.setAttribute('aria-pressed','false'));
  b.setAttribute('aria-pressed','true'); mapYear=b.dataset.year; drawMap();
}));
drawMap();

/* ---- Yearly grouped bars ---- */
(function(){
  const svg=document.getElementById('yearChart'),years=Object.keys(DATA.yearly.latakia);
  const x0=56,x1=846,y0=26,y1=292;
  const max=Math.max(200,Math.ceil(Math.max(...PORTS.flatMap(p=>years.map(y=>DATA.yearly[p.id][y]||0)))/200)*200);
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
    el('text',{x:x0+i*slot+slot/2,y:y1+22,'text-anchor':'middle','font-size':13,fill:'#33475b','font-weight':y===DATA.meta.latestYear?800:400},svg,y+(y===DATA.meta.latestYear?'*':''));
  });
  el('text',{x:x1,y:y1+40,'text-anchor':'end','font-size':12,fill:'#4c5d6b'},svg,`* ${DATA.meta.latestYear} حتى ${DATA.meta.dateLabelAr}`);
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
  const x0=56,x1=846,y0=18,y1=272,months=DATA.monthly;
  const max=Math.max(40,Math.ceil(Math.max(...months.map(m=>PORTS.filter(p=>monthVisible[p.id]).reduce((s,p)=>s+m[p.id],0)))/40)*40);
  grid(svg,x0,x1,y0,y1,max,40);
  const slot=(x1-x0)/months.length,bw=Math.max(7,slot-4);
  // hatch pattern for the partial last month, inside the chart itself
  const defs=el('defs',{},svg);
  const pat=el('pattern',{id:'partialHatch',width:6,height:6,patternUnits:'userSpaceOnUse',patternTransform:'rotate(45)'},defs);
  el('rect',{x:0,y:0,width:6,height:6,fill:'rgba(255,255,255,0.25)'},pat);
  el('rect',{x:0,y:0,width:3,height:6,fill:'rgba(0,34,68,0.45)'},pat);
  months.forEach((m,i)=>{
    let acc=0;
    PORTS.forEach(p=>{
      if(!monthVisible[p.id])return;
      const v=m[p.id],h=(v/max)*(y1-y0);
      if(v>0){const r=el('rect',{x:x0+i*slot+(slot-bw)/2,y:y1-acc-h,width:bw,height:h,fill:p.color,style:'cursor:pointer'},svg);
        const t=el('title',{},r);t.textContent=`${m.month} — ${p.name}: ${fmt(v)}`;}
      acc+=h;
    });
    if(i===months.length-1 && DATA.meta.dateMax.slice(8)!=='31'){
      const tot=PORTS.filter(p=>monthVisible[p.id]).reduce((s,p)=>s+m[p.id],0);
      const hh=(tot/max)*(y1-y0);
      el('rect',{x:x0+i*slot+(slot-bw)/2,y:y1-hh,width:bw,height:hh,fill:'url(#partialHatch)',stroke:'#002244','stroke-dasharray':'3 2','pointer-events':'none'},svg);
      el('text',{x:x0+i*slot+slot/2,y:y1-hh-6,'text-anchor':'middle','font-size':11.5,'font-weight':700,fill:'#002244'},svg,'جزئي');
    }
    const hit=el('rect',{x:x0+i*slot,y:y0,width:slot,height:y1-y0,fill:'transparent',style:'cursor:pointer'},svg);
    const show=()=>{document.getElementById('monthReadout').textContent=
      `${m.month}: `+PORTS.filter(p=>monthVisible[p.id]).map(p=>`${p.name} ${fmt(m[p.id])}`).join(' · ')+
      ` · المجموع المعروض ${fmt(PORTS.filter(p=>monthVisible[p.id]).reduce((s,p)=>s+m[p.id],0))}`+
      (m.month===DATA.meta.dateMax.slice(0,7)?' (حتى '+DATA.meta.dateLabelAr+')':'');};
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

/* ---- Ports: three visible columns, no tabs ---- */
(function(){
  const box=document.getElementById('portColumns');
  box.innerHTML=PORTS.map(p=>{const d=DATA.detail[p.id];
    const types=d.types.map(t=>`<div class="typebar"><span>${t[0]}</span><span class="track"><span class="fill" style="width:${d.calls?(t[1]/d.calls*100).toFixed(1):0}%;background:${p.color}"></span></span><span class="n">${fmt(t[1])} · ${d.calls?(t[1]/d.calls*100).toFixed(1):'0.0'}%</span></div>`).join('');
    return `<article class="port-col${p.id==='banias'?' banias':''}"><h3>${p.name}</h3><p class="port-big" style="color:${p.color}">${fmt(d.calls)}</p><p class="port-cap">نداء مرئي في ${DATA.meta.storyYear} حتى ${DATA.meta.storyDateLabelAr} · ${d.share}% من المرئي على الساحل</p><p>${d.blurb}</p><div class="typebars">${types}</div>${d.warn?`<p class="note" style="color:#a84307"><b>تنبيه:</b> ${d.warn}</p>`:''}</article>`;}).join('');
})();

/* ---- Audit chart ---- */
(function(){
  const svg=document.getElementById('auditChart');
  const rows=DATA.audit;
  const x0=300,x1=690,rowH=86,yTop=34;
  const max=Math.max(1000,Math.ceil(Math.max(...rows.map(r=>r.official))/1000)*1000);
  for(let v=0;v<=max;v+=max/3){const x=x0+(v/max)*(x1-x0);
    el('line',{x1:x,x2:x,y1:14,y2:yTop+rowH*rows.length-30,stroke:v===0?'#002244':'#dbe4ea'},svg);
    el('text',{x,y:yTop+rowH*rows.length-8,'text-anchor':'middle','font-size':12,fill:'#4c5d6b'},svg,fmt(v));}
  rows.forEach((r,i)=>{
    const y=yTop+i*rowH, zero=r.coverage===0;
    el('text',{x:x0-14,y:y+16,'text-anchor':'end','font-size':14,'font-weight':700,fill:'#002244'},svg,r.shortLabel);
    el('rect',{x:x0,y:y+24,width:(r.official/max)*(x1-x0),height:15,fill:'#c9d4dd'},svg);
    el('text',{x:x0+(r.official/max)*(x1-x0)+8,y:y+37,'font-size':13,fill:'#33475b'},svg,`رسمي ${fmt(r.official)} ${r.unit}`);
    el('rect',{x:x0,y:y+43,width:Math.max((r.ais/max)*(x1-x0),r.ais>0?2:0),height:15,fill:zero?'#a84307':'#00639f'},svg);
    el('text',{x:x0+Math.max((r.ais/max)*(x1-x0),0)+8,y:y+56,'font-size':13,'font-weight':800,fill:zero?'#a84307':'#00639f'},svg,
      `مرئي ${fmt(r.ais)} ${r.numUnit} · ${r.coverageDisplay} من الرسمي ${fmt(r.official)} ${r.unit}`);
  });
})();

/* ---- UNCTAD lines ---- */
const uncVisible={lsci:true,latakia:true,tartus:true};
function drawUnctad(){
  const svg=document.getElementById('unctadChart');
  if(!svg)return; /* no-numbers section: nothing to draw */
  svg.innerHTML='';
  const x0=56,x1=846,y0=20,y1=292;
  // LSCI (country) and PLSCI (port) are different scales: each series
  // is indexed to 100 at its first available quarter before plotting,
  // so the shared axis compares shapes, never levels.
  const norm=a=>{const base=a.find(v=>v!=null);return a.map(v=>v==null||!base?null:100*v/base);};
  const nLsci=norm(DATA.unctad.lsci),nLat=norm(DATA.unctad.latakia),nTart=norm(DATA.unctad.tartus);
  const max=Math.max(50,Math.ceil(Math.max(...[...nLsci,...nLat,...nTart].filter(v=>v!=null))/50)*50);
  grid(svg,x0,x1,y0,y1,max,50);
  el('text',{x:x0,y:y0-6,'font-size':12,fill:'#4c5d6b'},svg,'مؤشر مطبَّع: أول ربع لكل سلسلة = 100');
  const series=[
    {id:'lsci',name:'سوريا LSCI',color:'#002244',data:nLsci,raw:DATA.unctad.lsci,width:2.8},
    {id:'latakia',name:'اللاذقية PLSCI',color:'#00639f',data:nLat,raw:DATA.unctad.latakia,width:2.2},
    {id:'tartus',name:'طرطوس PLSCI',color:'#007068',data:nTart,raw:DATA.unctad.tartus,width:2.2}
  ];
  const n=DATA.unctad.quarters.length;
  const X=i=>x0+(i/(n-1))*(x1-x0), Y=v=>y1-(v/max)*(y1-y0);
  DATA.unctad.quarters.forEach((q,i)=>{if(q.endsWith('Q1'))
    el('text',{x:X(i),y:y1+22,'text-anchor':'middle','font-size':12.5,fill:'#33475b'},svg,q.slice(0,4));});
  const endLabels=[];
  series.forEach(s=>{
    if(!uncVisible[s.id])return;
    let d='',pen=false;
    s.data.forEach((v,i)=>{if(v==null){pen=false;return;}
      d+=(pen?'L':'M')+X(i).toFixed(1)+' '+Y(v).toFixed(1)+' ';pen=true;});
    el('path',{d,fill:'none',stroke:s.color,'stroke-width':s.width},svg);
    /* last available point, not blindly the last quarter: a port
       series can lag the country quarter (missing row != zero) */
    let li=s.data.length-1;while(li>0&&s.data[li]==null)li--;
    if(s.data[li]!=null){
      el('circle',{cx:X(li),cy:Y(s.data[li]),r:4,fill:s.color},svg);
      endLabels.push({s,y:Y(s.data[li]),li});
    }
    s.data.forEach((v,i)=>{if(v==null)return;
      const c=el('circle',{cx:X(i),cy:Y(v),r:9,fill:'transparent',style:'cursor:pointer'},svg);
      const show=()=>{document.getElementById('unctadReadout').textContent=
        `${s.name} — ${DATA.unctad.quarters[i]}: القيمة الأصلية ${s.raw[i].toFixed(1)} · مطبَّعة ${v.toFixed(0)} (أول ربع = 100)`;};
      c.addEventListener('mouseenter',show);c.addEventListener('click',show);});
  });
  // End labels sorted by height with a minimum gap: Syria and Latakia
  // end within a few px of each other and used to overprint.
  endLabels.sort((a,b)=>a.y-b.y);
  for(let i=1;i<endLabels.length;i++)
    if(endLabels[i].y-endLabels[i-1].y<24)endLabels[i].y=endLabels[i-1].y+24;
  endLabels.forEach(({s,y,li})=>{
    el('text',{x:X(li)-8,y:y-8,'text-anchor':'end','font-size':13,'font-weight':800,fill:s.color},svg,
      `${s.name} ${DATA.unctad.quarters[li]}: ${s.raw[li].toFixed(1)} (مطبَّع ${s.data[li].toFixed(0)})`);});
}
(function(){
  const lg=document.getElementById('unctadLegend');
  if(!lg)return; /* no-numbers section */
  [['lsci','سوريا LSCI','#002244'],['latakia','اللاذقية PLSCI','#00639f'],['tartus','طرطوس PLSCI','#007068']]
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
    const tr=document.createElement('tr'); if(y===DATA.meta.latestYear)tr.className='total';
    tr.innerHTML=`<td>${y}${y===DATA.meta.latestYear?' (حتى '+DATA.meta.dateMax+')':''}</td>`+
      vals.map((v,j)=>`<td>${(PORTS[j].id==='banias'&&v===0)?'—':fmt(v)}</td>`).join('')+`<td>${fmt(vals.reduce((a,b)=>a+b,0))}</td>`;
    tb.appendChild(tr);
  });
  const db=document.querySelector('#derivedTable tbody');
  DATA.derived.forEach(d=>{
    const tr=document.createElement('tr');
    tr.innerHTML=`<td><b>${d.name}</b>${d.warn?`<div style="font-size:12.5px;color:#a84307">${d.warn}</div>`:''}</td>
      <td>${fmt(d.calls)}</td><td>${d.topType}</td><td>${d.tonnes}</td><td>${d.w13}</td>
      <td style="text-align:right;font-size:13px">${d.tanker}</td>`;
    db.appendChild(tr);
  });
})();
</script>
</body>
</html>

'''
