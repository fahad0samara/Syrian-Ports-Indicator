#!/usr/bin/env python3
"""Syrian ports AIS-visible indicator from IMF PortWatch (aggregated only).

Conditions (audit 2026-12-23): aggregated derived indicator, IMF attribution,
non-commercial, no scraping/raw vessel data, honest "AIS-visible" naming,
Baniyas dark-activity warning, official-gap publication, separate licensing.

Accumulation protection (aviation-project standard):
- shrink guard: a fetch with fewer rows, an earlier date_max, or a lower
  total portcalls than the published summary is refused (exit 2) unless
  --force; the previous raw snapshot and site stay untouched.
- raw snapshots are gzip-compressed, SHA-256 fingerprinted, and every fetch
  is appended to data/raw/ledger.jsonl (permanent fetch history).
- data/manifest.json lists every published data file with sha256+size;
  `--check` verifies manifest, raw fingerprint, and DB integrity offline.
- `--offline` rebuilds DB/summary/site from the latest raw snapshot,
  no network (used by tests and disaster recovery).
"""
import argparse
import csv
import gzip
import io
import hashlib
import json
import sqlite3
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render import render_site

ROOT = Path(__file__).resolve().parents[1]
PORTS = {"port26": "اللاذقية", "port2227": "طرطوس", "port2228": "بانياس"}
BASE = ("https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/"
        "Daily_Ports_Data/FeatureServer/0/query")
FIELDS = ("portid,portname,date,portcalls,portcalls_container,portcalls_dry_bulk,"
          "portcalls_general_cargo,portcalls_roro,portcalls_tanker,portcalls_cargo,"
          "import,export,import_container,export_container,import_dry_bulk,"
          "export_dry_bulk,import_general_cargo,export_general_cargo,"
          "import_roro,export_roro,import_tanker,export_tanker,import_cargo,export_cargo")
TYPE_FIELDS = ["portcalls_container", "portcalls_dry_bulk",
               "portcalls_general_cargo", "portcalls_roro", "portcalls_tanker"]
TYPE_KEYS = {"portcalls_container": "container", "portcalls_dry_bulk": "dry_bulk",
             "portcalls_general_cargo": "general_cargo", "portcalls_roro": "roro",
             "portcalls_tanker": "tanker"}
# UNCTADstat second witness: LSCI (Syria, M49 760) + PLSCI (SYLTK/SYTTS),
# quarterly container connectivity from MDS Transmodal schedules - fully
# independent of AIS. CC BY 3.0 IGO, keyless OData CSV (needs a UA header,
# plain clients get Cloudflare 403 - verified 2026-12-23).
UNCTAD_BASE = "https://unctadstat-api.unctad.org/datamart-api"
UNCTAD_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
             "Chrome/120 Safari/537.36")
UNCTAD_ATTRIBUTION = ("Source: UN Trade and Development (UNCTAD), UNCTADstat "
                      "Data Centre, US.LSCI / US.PLSCI, based on MDS "
                      "Transmodal data. CC BY 3.0 IGO.")

# Official aggregates published by the General Authority for Ports and
# Customs via SANA (periodic totals, no API). Reference check only.
# Source study: agent-team syrian-ports/ais-sources.md (2026-12-23).
OFFICIAL = [
    {"id": "h1_2026_lat_tart", "label": "اللاذقية وطرطوس — النصف الأول 2026",
     "ports": ["port26", "port2227"],
     "months": [f"2026-{m:02d}" for m in range(1, 7)],
     "official": 945, "unit": "سفينة", "period_note": "فترة مطابقة تماماً"},
    {"id": "two_years_lat_tart",
     "label": "اللاذقية وطرطوس — سنتان حتى كانون الأول 2026",
     "ports": ["port26", "port2227"], "months": None,
     "official": 2918, "unit": "سفينة",
     "period_note": "الرسمي «سنتان» بلا حدود دقيقة؛ المقارنة 2025-01 حتى آخر شهر متاح، تقريبية"},
    {"id": "two_years_baniyas",
     "label": "بانياس — ناقلات سنتان (310 استيراد + 71 تصدير)",
     "ports": ["port2228"], "months": None,
     "official": 381, "unit": "ناقلة",
     "period_note": "نفس فترة السنتين التقريبية؛ بانياس أشد نقصاً (AIS مطفأ)"},
]


def norm_date(v):
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000, timezone.utc).date().isoformat()
    return str(v)[:10]


def fetch():
    rows = []
    for pid in PORTS:
        offset = 0
        while True:
            q = urllib.parse.urlencode(
                {"where": f"portid='{pid}'", "outFields": FIELDS, "f": "json",
                 "orderByFields": "date ASC", "resultRecordCount": 1000,
                 "resultOffset": offset})
            with urllib.request.urlopen(BASE + "?" + q, timeout=60) as r:
                d = json.loads(r.read())
            if "error" in d:
                raise RuntimeError(f"PortWatch error for {pid}: {d['error']}")
            feats = [f["attributes"] for f in d.get("features", [])]
            rows += feats
            if len(feats) < 1000:
                break
            offset += len(feats)
    return rows


def validate_rows(rows):
    """Return list of problems; empty means the fetch is publishable."""
    problems = []
    if not rows:
        return ["no rows returned"]
    seen = set()
    per_port = defaultdict(list)
    for r in rows:
        pid, d = r.get("portid"), norm_date(r.get("date"))
        if pid not in PORTS:
            problems.append(f"unknown portid {pid!r}")
            continue
        if (pid, d) in seen:
            problems.append(f"duplicate {pid} {d}")
        seen.add((pid, d))
        per_port[pid].append(d)
        pc = r.get("portcalls") or 0
        if pc < 0:
            problems.append(f"negative portcalls {pid} {d}")
        type_sum = sum(r.get(f) or 0 for f in TYPE_FIELDS)
        if abs(type_sum - pc) > 0.5:
            problems.append(f"type sum {type_sum} != portcalls {pc} at {pid} {d}")
    for pid in PORTS:
        days = sorted(per_port.get(pid, []))
        if not days:
            problems.append(f"no rows for {pid}")
            continue
        cur, end = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
        if len(days) != (end - cur).days + 1:
            problems.append(f"date gaps for {pid}: {len(days)} rows "
                            f"{days[0]}..{days[-1]}")
    return problems


def summarize(rows, stamp, sha, unctad=None):
    monthly_map = {}
    yearly = defaultdict(lambda: defaultdict(float))
    for r in rows:
        d = norm_date(r["date"])
        key = (r["portid"], d[:7])
        m = monthly_map.setdefault(key, {
            "portid": r["portid"], "month": d[:7], "days": 0, "portcalls": 0.0,
            "tanker": 0.0, "container": 0.0, "dry_bulk": 0.0,
            "general_cargo": 0.0, "roro": 0.0,
            "import_est": 0.0, "export_est": 0.0})
        m["days"] += 1
        m["portcalls"] += r.get("portcalls") or 0
        m["tanker"] += r.get("portcalls_tanker") or 0
        m["container"] += r.get("portcalls_container") or 0
        m["dry_bulk"] += r.get("portcalls_dry_bulk") or 0
        m["general_cargo"] += r.get("portcalls_general_cargo") or 0
        m["roro"] += r.get("portcalls_roro") or 0
        m["import_est"] += r.get("import") or 0
        m["export_est"] += r.get("export") or 0
        yearly[r["portid"]][d[:4]] += r.get("portcalls") or 0
    monthly = [monthly_map[k] for k in
               sorted(monthly_map, key=lambda k: (k[1], k[0]))]
    dates = sorted({norm_date(r["date"]) for r in rows})
    summary = {"fetched_at": stamp, "raw_sha256": sha, "rows": len(rows),
               "date_min": dates[0], "date_max": dates[-1],
               "total_portcalls": sum(r.get("portcalls") or 0 for r in rows),
               "yearly_portcalls": {PORTS[k]: dict(sorted(v.items()))
                                    for k, v in yearly.items()},
               "monthly": monthly}
    summary["official_audit"] = official_audit(monthly)
    summary["derived"] = derived_indicators(rows)
    if unctad:
        summary["unctad"] = unctad
    return summary



def _unctad_csv(table):
    req = urllib.request.Request(
        f"{UNCTAD_BASE}/{table}/cur/Facts?$format=csv",
        headers={"User-Agent": UNCTAD_UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        text = r.read().decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def _qkey(label):
    q, y = label.split()
    return f"{y}-{q}"


def fetch_unctad():
    """Syria LSCI + Latakia/Tartous PLSCI quarterly series (real fetch)."""
    lsci = []
    for r in _unctad_csv("US.LSCI"):
        if r.get("Economy_Code") == "760" and r.get("M6047_Value"):
            lsci.append({"quarter": _qkey(r["Quarter_Label"]),
                         "index": float(r["M6047_Value"]),
                         "yoy_pct": float(r["M4023_Value"]) if r.get("M4023_Value") else None,
                         "qoq_pct": float(r["M4024_Value"]) if r.get("M4024_Value") else None,
                         "rank": int(float(r["M8004_Value"])) if r.get("M8004_Value") else None})
    plsci = {}
    for r in _unctad_csv("US.PLSCI"):
        if r.get("Port_Code") in ("SYLTK", "SYTTS") and r.get("M6047_Value"):
            plsci.setdefault(r["Port_Code"], []).append(
                {"quarter": _qkey(r["Quarter_Label"]),
                 "index": float(r["M6047_Value"])})
    for v in plsci.values():
        v.sort(key=lambda x: x["quarter"])
    lsci.sort(key=lambda x: x["quarter"])
    if len(lsci) < 80 or len(plsci.get("SYLTK", [])) < 80:
        raise RuntimeError(f"UNCTAD series too short: LSCI {len(lsci)}, "
                           f"PLSCI { {k: len(v) for k, v in plsci.items()} }")
    return {"lsci_syria": lsci, "plsci": plsci}


def latest_unctad_raw():
    raws = sorted((ROOT / "data/raw").glob("unctad_lsci_plsci_*.json*"))
    return raws[-1] if raws else None


def load_unctad_snapshot():
    raw = latest_unctad_raw()
    if not raw:
        return None, None
    data = gzip.decompress(raw.read_bytes()) if raw.suffix == ".gz" \
        else raw.read_bytes()
    return json.loads(data), raw.name


def derived_indicators(rows):
    """PortWatch derivatives: type shares, estimated tonnes/call,
    13-week YoY comparison, tanker-call regularity. Tonnes are IMF model
    estimates from draught change - always labelled estimated."""
    from datetime import timedelta
    by_port = defaultdict(list)
    for r in rows:
        by_port[r["portid"]].append(r)
    date_max = max(norm_date(r["date"]) for r in rows)
    end = date.fromisoformat(date_max)
    out = {"as_of": date_max, "ports": {}}
    for pid, prows in by_port.items():
        latest_year = date_max[:4]
        yr = [r for r in prows if norm_date(r["date"]).startswith(latest_year)]
        calls = sum(r.get("portcalls") or 0 for r in yr)
        shares = {TYPE_KEYS[f]: (round(100 * sum(r.get(f) or 0 for r in yr) / calls, 1)
                                 if calls else None) for f in TYPE_FIELDS}
        tonnes = sum((r.get("import") or 0) + (r.get("export") or 0) for r in yr)
        def window(a, b):
            return sum(r.get("portcalls") or 0 for r in prows
                       if a <= date.fromisoformat(norm_date(r["date"])) <= b)
        cur13 = window(end - timedelta(days=90), end)
        prev13 = window(end - timedelta(days=90 + 364), end - timedelta(days=364))
        tanker_days = sorted(date.fromisoformat(norm_date(r["date"]))
                             for r in prows if (r.get("portcalls_tanker") or 0) > 0)
        recent_tanker = [d for d in tanker_days if d > end - timedelta(days=365)]
        gaps = [(b - a).days for a, b in zip(recent_tanker, recent_tanker[1:])]
        gaps_sorted = sorted(gaps)
        median_gap = (gaps_sorted[len(gaps_sorted) // 2]
                      if gaps_sorted else None)
        out["ports"][pid] = {
            "name": PORTS[pid], "year": latest_year, "calls": calls,
            "type_shares_pct": shares,
            "est_tonnes_per_call": round(tonnes / calls) if calls else None,
            "est_tonnes_total": round(tonnes),
            "calls_13w": cur13, "calls_13w_prev_year": prev13,
            "calls_13w_yoy_pct": (round(100 * (cur13 / prev13 - 1), 1)
                                  if prev13 else None),
            "tanker_call_days_12m": len(recent_tanker),
            "tanker_median_gap_days_12m": median_gap}
    tot_cur = sum(v["calls_13w"] for v in out["ports"].values())
    tot_prev = sum(v["calls_13w_prev_year"] for v in out["ports"].values())
    out["coast_13w"] = {"calls": tot_cur, "prev_year": tot_prev,
                        "yoy_pct": round(100 * (tot_cur / tot_prev - 1), 1)
                        if tot_prev else None}
    return out


def official_audit(monthly):
    """Coverage of AIS-visible calls vs published official aggregates."""
    out = []
    for item in OFFICIAL:
        months = item["months"]
        visible = sum(
            r["portcalls"] for r in monthly
            if r["portid"] in item["ports"]
            and ((months is None and r["month"] >= "2025-01")
                 or (months is not None and r["month"] in months)))
        out.append({**{k: item[k] for k in
                       ("id", "label", "official", "unit", "period_note")},
                    "ais_visible": visible,
                    "coverage_pct": round(100 * visible / item["official"], 1)
                    if item["official"] else None,
                    "gap": item["official"] - visible})
    return out


def shrink_problems(new, old):
    """Refuse a fetch that would shrink the published series."""
    if not old:
        return []
    problems = []
    if new["rows"] < old.get("rows", 0):
        problems.append(f"rows {new['rows']} < published {old['rows']}")
    if new["date_max"] < old.get("date_max", ""):
        problems.append(
            f"date_max {new['date_max']} < published {old['date_max']}")
    if new["total_portcalls"] < old.get("total_portcalls", 0):
        problems.append(f"total_portcalls {new['total_portcalls']} < "
                        f"published {old['total_portcalls']}")
    return problems


def write_db(rows, stamp, sha, unctad=None):
    db = ROOT / "data/ports.db"
    tmp = ROOT / "data/ports.db.tmp"
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    cols = FIELDS.split(",")
    con.execute(
        f"CREATE TABLE daily ({','.join(c + ' TEXT' if c in ('portid', 'portname') else c + ' REAL' for c in cols)}, "
        "PRIMARY KEY(portid,date))")
    for r in rows:
        r = dict(r)
        r["date"] = norm_date(r["date"])
        con.execute(
            f"INSERT OR REPLACE INTO daily VALUES ({','.join('?' * len(cols))})",
            [r.get(c) for c in cols])
    con.execute("""CREATE VIEW monthly AS SELECT portid, substr(date,1,7) month,
        COUNT(*) days, SUM(portcalls) portcalls, SUM(portcalls_tanker) tanker,
        SUM(portcalls_container) container, SUM(portcalls_dry_bulk) dry_bulk,
        SUM(portcalls_general_cargo) general_cargo, SUM(portcalls_roro) roro,
        SUM(import) import_est, SUM(export) export_est
        FROM daily GROUP BY portid, month""")
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    con.executemany("INSERT INTO meta VALUES (?,?)",
                    [("fetched_at", stamp), ("raw_sha256", sha),
                     ("source", "IMF PortWatch"),
                     ("attribution", "Source: IMF, PortWatch"),
                     ("license", "IMF terms, non-commercial")])
    if unctad:
        con.execute("CREATE TABLE unctad_lsci_syria (quarter TEXT PRIMARY KEY,"
                    " idx REAL, yoy_pct REAL, qoq_pct REAL, rank INTEGER)")
        con.executemany("INSERT INTO unctad_lsci_syria VALUES (?,?,?,?,?)",
                        [(q["quarter"], q["index"], q["yoy_pct"], q["qoq_pct"],
                          q["rank"]) for q in unctad["data"]["lsci_syria"]])
        con.execute("CREATE TABLE unctad_plsci (port_code TEXT, quarter TEXT,"
                    " idx REAL, PRIMARY KEY(port_code,quarter))")
        con.executemany("INSERT INTO unctad_plsci VALUES (?,?,?)",
                        [(code, q["quarter"], q["index"])
                         for code, series in unctad["data"]["plsci"].items()
                         for q in series])
    con.commit()
    ok = con.execute("PRAGMA integrity_check").fetchone()[0]
    con.close()
    if ok != "ok":
        tmp.unlink()
        raise RuntimeError(f"DB integrity check failed: {ok}")
    tmp.replace(db)


def sha256_file(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_manifest(summary, raw_name, unctad_raw_name=None):
    files = []
    rels = [f"data/raw/{raw_name}", "data/raw/ledger.jsonl",
            "data/summary.json", "index.html", "site/index.html"]
    if unctad_raw_name:
        rels.append(f"data/raw/{unctad_raw_name}")
    for rel in rels:
        p = ROOT / rel
        if p.exists():
            files.append({"path": rel, "sha256": sha256_file(p),
                          "size": p.stat().st_size})
    manifest = {"schema_version": 1, "generated_at": summary["fetched_at"],
                "source": "IMF PortWatch",
                "attribution": "Source: IMF, PortWatch",
                "rows": summary["rows"], "date_min": summary["date_min"],
                "date_max": summary["date_max"],
                "total_portcalls": summary["total_portcalls"],
                "raw_file": f"data/raw/{raw_name}",
                "raw_sha256": summary["raw_sha256"], "files": files}
    (ROOT / "data/manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1))
    return manifest


def check():
    """Offline verification: manifest hashes, raw fingerprint, DB, summary."""
    problems = []
    manifest = json.loads((ROOT / "data/manifest.json").read_text())
    for f in manifest["files"]:
        p = ROOT / f["path"]
        if not p.exists():
            problems.append(f"missing {f['path']}")
        elif sha256_file(p) != f["sha256"]:
            problems.append(f"hash mismatch {f['path']}")
    raw = ROOT / manifest["raw_file"]
    if raw.exists():
        payload = gzip.decompress(raw.read_bytes()) \
            if raw.suffix == ".gz" else raw.read_bytes()
        if hashlib.sha256(payload).hexdigest() != manifest["raw_sha256"]:
            problems.append("raw payload fingerprint mismatch")
    if manifest.get("unctad", {}).get("raw_file"):
        uraw = ROOT / manifest["unctad"]["raw_file"]
        if not uraw.exists():
            problems.append("missing UNCTAD raw snapshot")
        else:
            upayload = gzip.decompress(uraw.read_bytes()) \
                if uraw.suffix == ".gz" else uraw.read_bytes()
            if hashlib.sha256(upayload).hexdigest() != \
                    manifest["unctad"]["raw_sha256"]:
                problems.append("UNCTAD raw fingerprint mismatch")
    summary = json.loads((ROOT / "data/summary.json").read_text())
    if summary["rows"] != manifest["rows"] or \
            summary["date_max"] != manifest["date_max"]:
        problems.append("summary/manifest counts disagree")
    db = ROOT / "data/ports.db"
    if db.exists():
        con = sqlite3.connect(db)
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            problems.append("DB integrity_check failed")
        n = con.execute("SELECT COUNT(*) FROM daily").fetchone()[0]
        if n != manifest["rows"]:
            problems.append(f"DB rows {n} != manifest {manifest['rows']}")
        con.close()
    return problems


def latest_raw():
    raws = sorted((ROOT / "data/raw").glob("portwatch_syria_*.json*"))
    return raws[-1] if raws else None


def publish(rows, stamp, force=False, unctad_live=True):
    problems = validate_rows(rows)
    if problems:
        raise SystemExit("validation failed:\n- " + "\n- ".join(problems[:20]))
    payload = json.dumps({"fetched_at": stamp, "source": "IMF PortWatch",
                          "attribution": "Source: IMF, PortWatch",
                          "rows": rows},
                         ensure_ascii=False, sort_keys=True).encode()
    sha = hashlib.sha256(payload).hexdigest()
    unctad_doc, unctad_stale = None, False
    if unctad_live:
        try:
            unctad_doc = {"fetched_at": stamp, "source": "UNCTADstat",
                          "attribution": UNCTAD_ATTRIBUTION,
                          "data": fetch_unctad()}
        except Exception as e:  # quarterly source: reuse snapshot, say so
            print(f"UNCTAD fetch failed ({e}); reusing snapshot",
                  file=sys.stderr)
            unctad_doc, _ = load_unctad_snapshot()
            unctad_stale = True
    else:
        unctad_doc, _ = load_unctad_snapshot()
    unctad = None
    if unctad_doc:
        upayload = json.dumps(unctad_doc, ensure_ascii=False,
                              sort_keys=True).encode()
        unctad = {**unctad_doc, "raw_sha256": hashlib.sha256(upayload).hexdigest(),
                  "stale": unctad_stale}
    summary = summarize(rows, stamp, sha, unctad=unctad)
    old = None
    old_path = ROOT / "data/summary.json"
    if old_path.exists():
        old = json.loads(old_path.read_text())
        if "total_portcalls" not in old:  # pre-guard summary
            old["total_portcalls"] = sum(
                sum(v.values()) for v in old["yearly_portcalls"].values())
    shrink = shrink_problems(summary, old)
    if shrink and not force:
        print("REFUSED (shrink guard), published data untouched:\n- "
              + "\n- ".join(shrink), file=sys.stderr)
        return 2
    raw_dir = ROOT / "data/raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_name = f"portwatch_syria_{stamp[:10]}.json.gz"
    (raw_dir / raw_name).write_bytes(gzip.compress(payload, mtime=0))
    # Retention: latest raw only in tree; git history + ledger keep the past.
    for p in raw_dir.glob("portwatch_syria_*.json*"):
        if p.name != raw_name:
            p.unlink()
    with open(raw_dir / "ledger.jsonl", "a") as fh:
        fh.write(json.dumps({"fetched_at": stamp, "raw_file": raw_name,
                             "raw_sha256": sha, "rows": summary["rows"],
                             "date_max": summary["date_max"],
                             "total_portcalls": summary["total_portcalls"]},
                            ensure_ascii=False) + "\n")
    (raw_dir / "SHA256SUMS.txt").write_text(
        f"{sha}  {raw_name} (sha256 of decompressed payload)\n")
    unctad_raw_name = None
    if unctad:
        unctad_raw_name = f"unctad_lsci_plsci_{unctad['fetched_at'][:10]}.json.gz"
        upayload = json.dumps(
            {k: unctad[k] for k in ("fetched_at", "source", "attribution", "data")},
            ensure_ascii=False, sort_keys=True).encode()
        (raw_dir / unctad_raw_name).write_bytes(gzip.compress(upayload, mtime=0))
        for pth in raw_dir.glob("unctad_lsci_plsci_*.json*"):
            if pth.name != unctad_raw_name:
                pth.unlink()
        summary["unctad"]["raw_file"] = f"data/raw/{unctad_raw_name}"
        (ROOT / "data/summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=1))
    write_db(rows, stamp, sha, unctad=unctad)
    (ROOT / "data/summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1))
    html = render_site(summary)
    (ROOT / "site/index.html").write_text(html)
    (ROOT / "index.html").write_text(html)
    write_manifest(summary, raw_name, unctad_raw_name)
    print(json.dumps({k: summary[k] for k in
                      ("rows", "date_min", "date_max", "total_portcalls")},
                     ensure_ascii=False))
    print(json.dumps(summary["official_audit"], ensure_ascii=False))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline", action="store_true",
                    help="rebuild from latest raw snapshot, no network")
    ap.add_argument("--check", action="store_true",
                    help="verify manifest/raw/DB offline and exit")
    ap.add_argument("--force", action="store_true",
                    help="publish even if the shrink guard trips")
    args = ap.parse_args(argv)
    if args.check:
        problems = check()
        if problems:
            print("CHECK FAILED:\n- " + "\n- ".join(problems), file=sys.stderr)
            return 1
        print("check ok: manifest, raw fingerprint, summary, DB agree")
        return 0
    if args.offline:
        raw = latest_raw()
        if not raw:
            print("no raw snapshot found", file=sys.stderr)
            return 1
        data = gzip.decompress(raw.read_bytes()) if raw.suffix == ".gz" \
            else raw.read_bytes()
        doc = json.loads(data)
        return publish(doc["rows"], doc["fetched_at"], force=args.force,
                       unctad_live=False)
    stamp = datetime.now(timezone.utc).isoformat()
    return publish(fetch(), stamp, force=args.force)


if __name__ == "__main__":
    sys.exit(main())
