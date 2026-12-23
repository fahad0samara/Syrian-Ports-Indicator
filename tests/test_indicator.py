import gzip
import hashlib
import json
import pathlib
import sqlite3
import sys

R = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R / "src"))
import build  # noqa: E402


def summary():
    return json.loads((R / "data/summary.json").read_text())


def test_db():
    c = sqlite3.connect(R / "data/ports.db")
    assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
    assert c.execute("select count(distinct portid) from daily").fetchone()[0] == 3
    assert c.execute("select count(*) from daily").fetchone()[0] >= 8000
    assert c.execute(
        "select count(*) from daily where portcalls < 0").fetchone()[0] == 0
    # type breakdown sums to total portcalls
    total, types = c.execute(
        "select sum(portcalls), sum(portcalls_container+portcalls_dry_bulk"
        "+portcalls_general_cargo+portcalls_roro+portcalls_tanker) "
        "from daily").fetchone()
    assert abs(total - types) < 0.5


def test_2025_total():
    s = summary()
    assert sum(v.get("2025", 0) for v in s["yearly_portcalls"].values()) == 815


def test_monthly_matches_yearly_and_total():
    s = summary()
    assert abs(sum(r["portcalls"] for r in s["monthly"])
               - s["total_portcalls"]) < 0.5
    for port, years in s["yearly_portcalls"].items():
        pid = [k for k, v in build.PORTS.items() if v == port][0]
        for year, val in years.items():
            m = sum(r["portcalls"] for r in s["monthly"]
                    if r["portid"] == pid and r["month"].startswith(year))
            assert abs(m - val) < 0.5, (port, year)


def test_date_contiguity_per_port():
    s = summary()
    months = sorted({r["month"] for r in s["monthly"]})
    assert months[0] == "2019-01"
    for pid in build.PORTS:
        days = [r for r in s["monthly"] if r["portid"] == pid]
        assert len(days) == len(months)


def test_manifest_and_check():
    assert build.check() == []
    man = json.loads((R / "data/manifest.json").read_text())
    s = summary()
    assert man["rows"] == s["rows"] and man["date_max"] == s["date_max"]
    for f in man["files"]:
        p = R / f["path"]
        assert hashlib.sha256(p.read_bytes()).hexdigest() == f["sha256"]
        assert p.stat().st_size == f["size"]


def test_raw_snapshot_fingerprint_and_ledger():
    man = json.loads((R / "data/manifest.json").read_text())
    raw = R / man["raw_file"]
    payload = gzip.decompress(raw.read_bytes())
    assert hashlib.sha256(payload).hexdigest() == man["raw_sha256"]
    doc = json.loads(payload)
    assert len(doc["rows"]) == man["rows"]
    ledger = [json.loads(x) for x in
              (R / "data/raw/ledger.jsonl").read_text().splitlines() if x]
    assert ledger and ledger[-1]["raw_sha256"] == man["raw_sha256"]


def test_official_audit_gap_math():
    audit = {a["id"]: a for a in summary()["official_audit"]}
    h1 = audit["h1_2026_lat_tart"]
    assert h1["official"] == 945 and h1["ais_visible"] == 590
    assert h1["coverage_pct"] == 62.4 and h1["gap"] == 355
    ban = audit["two_years_baniyas"]
    assert ban["official"] == 381 and ban["coverage_pct"] < 20  # dark activity
    for a in audit.values():
        assert abs(a["ais_visible"] + a["gap"] - a["official"]) < 0.5


def test_shrink_guard():
    old = {"rows": 8727, "date_max": "2026-12-18", "total_portcalls": 3415}
    assert build.shrink_problems(dict(old), old) == []
    shrunk = {"rows": 8000, "date_max": "2026-12-01", "total_portcalls": 3000}
    assert len(build.shrink_problems(shrunk, old)) == 3
    grown = {"rows": 8750, "date_max": "2026-12-25", "total_portcalls": 3430}
    assert build.shrink_problems(grown, old) == []


def test_validate_rows_rejects_bad():
    good = [{"portid": pid, "date": "2026-01-01", "portcalls": 1,
             "portcalls_container": 1, "portcalls_dry_bulk": 0,
             "portcalls_general_cargo": 0, "portcalls_roro": 0,
             "portcalls_tanker": 0} for pid in build.PORTS]
    assert build.validate_rows(good) == []
    assert build.validate_rows([])
    bad = [dict(r) for r in good]
    bad[0]["portcalls"] = 5  # type sum mismatch
    assert build.validate_rows(bad)
    dup = good + [dict(good[0])]
    assert build.validate_rows(dup)


def test_honest_site():
    h = (R / "site/index.html").read_text()
    assert "مرئية بـAIS" in h and "بانياس" in h and "IMF, PortWatch" in h
    assert "تدقيق الفجوة" in h and "62.4%" in h
    assert "18 كانون الأول" not in h  # no hardcoded stale date
    assert (R / "index.html").read_text() == h


def test_workflow_documented_no_secrets():
    wf = (R / "docs/workflows/weekly-refresh.yml").read_text()
    assert "cron:" in wf and "workflow_dispatch" in wf
    assert "secrets." not in wf
    assert "src/build.py --check" in wf


def test_unctad_second_witness():
    s = summary()
    u = s["unctad"]
    assert "CC BY 3.0 IGO" in u["attribution"] and not u["stale"]
    lsci = u["data"]["lsci_syria"]
    assert len(lsci) >= 83 and lsci[0]["quarter"] == "2006-Q1"
    assert lsci[-1]["quarter"] == "2026-Q3"
    assert abs(lsci[-1]["index"] - 40.1) < 0.2 and lsci[-1]["rank"] == 97
    assert abs(lsci[-2]["yoy_pct"] - 84.7) < 0.2  # 2026-Q2 headline
    plsci = u["data"]["plsci"]
    assert abs(plsci["SYLTK"][-1]["index"] - 91.5) < 0.2
    assert abs(plsci["SYTTS"][-1]["index"] - 37.7) < 0.2
    raw = R / u["raw_file"]
    payload = gzip.decompress(raw.read_bytes())
    assert hashlib.sha256(payload).hexdigest() == u["raw_sha256"]
    c = sqlite3.connect(R / "data/ports.db")
    assert c.execute("select count(*) from unctad_lsci_syria").fetchone()[0] == len(lsci)
    assert c.execute("select count(*) from unctad_plsci").fetchone()[0] == \
        sum(len(v) for v in plsci.values())


def test_derived_indicators():
    d = summary()["derived"]
    assert d["as_of"] == summary()["date_max"]
    for v in d["ports"].values():
        assert abs(sum(v["type_shares_pct"].values()) - 100) < 0.6
        assert v["est_tonnes_per_call"] > 0
    lat = d["ports"]["port26"]
    assert lat["type_shares_pct"]["container"] > 40  # container port
    assert d["coast_13w"]["calls"] == sum(
        v["calls_13w"] for v in d["ports"].values())
    assert d["coast_13w"]["yoy_pct"] > 0
    # Baniyas tankers are AIS-dark: zero visible tanker days is the honest
    # published value, not an error.
    assert d["ports"]["port2228"]["tanker_call_days_12m"] == 0


def test_site_unctad_and_derived_sections():
    h = (R / "site/index.html").read_text()
    assert "شاهد ثانٍ مستقل" in h and "CC BY 3.0 IGO" in h
    assert "مشتقات من نفس البيانات" in h and "تقديرية بنموذج IMF" in h
    assert "40.1" in h and "91.5" in h
