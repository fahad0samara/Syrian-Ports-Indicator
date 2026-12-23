#!/usr/bin/env python3
"""Syrian ports AIS-visible indicator from IMF PortWatch (aggregated only).

Conditions (audit 2026-12-23): aggregated derived indicator, IMF attribution,
non-commercial, no scraping/raw vessel data, honest "AIS-visible" naming,
Baniyas dark-activity warning, official-gap publication, separate licensing.
"""
import hashlib, json, sqlite3, urllib.parse, urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORTS = {"port26": "اللاذقية", "port2227": "طرطوس", "port2228": "بانياس"}
BASE = ("https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/"
        "Daily_Ports_Data/FeatureServer/0/query")
FIELDS = ("portid,portname,date,portcalls,portcalls_container,portcalls_dry_bulk,"
          "portcalls_general_cargo,portcalls_roro,portcalls_tanker,portcalls_cargo,"
          "import,export,import_container,export_container,import_dry_bulk,"
          "export_dry_bulk,import_general_cargo,export_general_cargo,"
          "import_roro,export_roro,import_tanker,export_tanker,import_cargo,export_cargo")

def fetch():
    rows = []
    for pid in PORTS:
        offset = 0
        while True:
            q = urllib.parse.urlencode({"where": f"portid='{pid}'", "outFields": FIELDS, "f": "json",
                "orderByFields": "date ASC", "resultRecordCount": 1000, "resultOffset": offset})
            with urllib.request.urlopen(BASE + "?" + q, timeout=60) as r:
                d = json.loads(r.read())
            feats = [f["attributes"] for f in d.get("features", [])]
            rows += feats
            if len(feats) < 1000:
                break
            offset += len(feats)
    return rows

def main():
    rows = fetch()
    assert rows, "no rows"
    stamp = datetime.now(timezone.utc).isoformat()
    raw_path = ROOT / "data/raw" / f"portwatch_syria_{stamp[:10]}.json"
    payload = json.dumps({"fetched_at": stamp, "source": "IMF PortWatch",
                          "attribution": "Source: IMF, PortWatch", "rows": rows},
                         ensure_ascii=False, sort_keys=True).encode()
    raw_path.write_bytes(payload)
    sha = hashlib.sha256(payload).hexdigest()
    (ROOT / "data/raw" / "SHA256SUMS.txt").write_text(f"{sha}  {raw_path.name}\n")

    db = ROOT / "data/ports.db"
    if db.exists(): db.unlink()
    con = sqlite3.connect(db)
    cols = FIELDS.split(",")
    con.execute(f"CREATE TABLE daily ({','.join(c+' TEXT' if c in ('portid','portname') else c+' REAL' for c in cols)}, PRIMARY KEY(portid,date))")
    for r in rows:
        r = dict(r)
        # date may be epoch ms
        if isinstance(r["date"], (int, float)):
            r["date"] = datetime.fromtimestamp(r["date"]/1000, timezone.utc).date().isoformat()
        con.execute(f"INSERT OR REPLACE INTO daily VALUES ({','.join('?'*len(cols))})",
                    [r.get(c) for c in cols])
    con.execute("""CREATE VIEW monthly AS SELECT portid, substr(date,1,7) month,
        COUNT(*) days, SUM(portcalls) portcalls, SUM(portcalls_tanker) tanker,
        SUM(portcalls_container) container, SUM(portcalls_dry_bulk) dry_bulk,
        SUM(portcalls_general_cargo) general_cargo, SUM(portcalls_roro) roro,
        SUM(import) import_est, SUM(export) export_est
        FROM daily GROUP BY portid, month""")
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    con.executemany("INSERT INTO meta VALUES (?,?)",
        [("fetched_at", stamp), ("raw_sha256", sha), ("source", "IMF PortWatch"),
         ("attribution", "Source: IMF, PortWatch"), ("license", "IMF terms, non-commercial")])
    con.commit()

    monthly = [dict(zip([d[0] for d in cur.description], row)) for cur in
               [con.execute("SELECT * FROM monthly ORDER BY month,portid")] for row in cur]
    yearly = defaultdict(lambda: defaultdict(float))
    for r in rows:
        d = r["date"]
        if isinstance(d, (int, float)):
            d = datetime.fromtimestamp(d/1000, timezone.utc).date().isoformat()
        yearly[r["portid"]][d[:4]] += r.get("portcalls") or 0
    dates = sorted({(datetime.fromtimestamp(r["date"]/1000, timezone.utc).date().isoformat()
                     if isinstance(r["date"], (int, float)) else r["date"]) for r in rows})
    summary = {"fetched_at": stamp, "raw_sha256": sha, "rows": len(rows),
               "date_min": dates[0], "date_max": dates[-1],
               "yearly_portcalls": {PORTS[k]: dict(v) for k, v in yearly.items()},
               "monthly": monthly}
    (ROOT / "data/summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    build_site(summary)
    print(json.dumps({k: summary[k] for k in ("rows","date_min","date_max","yearly_portcalls")},
                     ensure_ascii=False))

def build_site(s):
    recent = [m for m in s["monthly"] if m["month"] >= "2024-01"]
    trs = "".join(f"<tr><td>{m['month']}</td><td>{PORTS[m['portid']]}</td>"
                  f"<td>{int(m['portcalls'] or 0)}</td><td>{int(m['tanker'] or 0)}</td>"
                  f"<td>{int(m['container'] or 0)}</td><td>{int(m['dry_bulk'] or 0)}</td></tr>"
                  for m in reversed(recent))
    years = sorted({y for v in s["yearly_portcalls"].values() for y in v})
    ytrs = "".join(f"<tr><td>{y}</td>" + "".join(
        f"<td>{int(s['yearly_portcalls'].get(p,{}).get(y,0))}</td>" for p in PORTS.values()) + "</tr>"
        for y in years)
    html = f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<title>مؤشر الموانئ السورية — نداءات مرئية بـAIS</title>
<style>body{{font-family:system-ui;background:#0b1220;color:#e8eef7;margin:2rem}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #2a3a55;padding:.4rem;text-align:right}}
.warn{{background:#3a2a12;border:1px solid #a97b2f;padding:1rem;border-radius:8px}}</style></head><body>
<h1>مؤشر الموانئ السورية — نداءات مرئية بـAIS</h1>
<p>البيانات حتى {s['date_max']}، سُحبت {s['fetched_at'][:10]}. المصدر: IMF PortWatch.</p>
<div class="warn"><b>تحذير منهجي:</b> هذا مؤشر حركة مرئية بإشارات AIS، لا حركة الموانئ الفعلية ولا تجارة.
سفن تطفئ AIS، خصوصاً ناقلات بانياس، فأرقام بانياس ناقصة بشدة. الأرقام الرسمية أعلى بكثير
(2,918 سفينة باللاذقية وطرطوس بسنتين، وبانياس 381 ناقلة) مقابل ما يرصده AIS — الفجوة منشورة لا مخفية.
حجوم الاستيراد/التصدير تقدير نموذجي لا حمولة فعلية. الاستخدام غير تجاري.</div>
<h2>نداءات سنوية مرئية بـAIS</h2>
<table><tr><th>السنة</th><th>اللاذقية</th><th>طرطوس</th><th>بانياس</th></tr>{ytrs}</table>
<h2>شهري منذ 2024</h2>
<table><tr><th>الشهر</th><th>الميناء</th><th>نداءات</th><th>ناقلات</th><th>حاويات</th><th>سائب جاف</th></tr>{trs}</table>
<p>Source: IMF, PortWatch. بصمة الخام: {s['raw_sha256'][:16]}…</p></body></html>"""
    (ROOT / "site/index.html").write_text(html)

if __name__ == "__main__":
    main()
