"""Structural tests: they must survive a legitimate data refresh.

Policy (audit 2026-12-23): no assertion may pin a value from today's
snapshot (latest quarter, index values, yearly totals, coverage %, YoY
sign, tanker days...), because the weekly refresh runs these tests before
committing and the first legitimate update would fail the gate and block
publishing. Assert relationships instead: sums reconcile, math recomputes,
series are sorted/unique, the site shows the summary's own numbers.
Synthetic fixtures (shrink guard, validation, freshness) use invented
values on purpose -- those are not snapshot pins.
"""
import contextlib
import gzip
import hashlib
import json
import math
import pathlib
import re
import sqlite3
import sys
import tempfile
from datetime import date, timedelta

R = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R / "src"))
import build  # noqa: E402


def summary():
    return json.loads((R / "data/summary.json").read_text())


def ensure_db():
    """Clean-checkout case: ports.db is gitignored, so a fresh clone
    (or the weekly runner after a no-op) has none -- or an empty file
    a stray sqlite3.connect created. Build it from the published
    derivatives instead of failing on missing tables."""
    db = R / "data/ports.db"
    ok = False
    if db.exists() and db.stat().st_size:
        try:
            c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            tables = {r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            c.close()
            ok = "monthly_derived" in tables and "meta" in tables
        except sqlite3.Error:
            ok = False
    if not ok:
        build.write_db_from_summary(summary())


def raw_payload(path):
    """Snapshot payload bytes, independently of build's reader: plain
    .json as-is, legacy .json.gz decompressed."""
    data = pathlib.Path(path).read_bytes()
    return gzip.decompress(data) if str(path).endswith(".gz") else data


def make_rows(start, days, portcalls=1):
    """Synthetic valid rows: every port, same contiguous range, all fields."""
    rows = []
    for pid, name in build.PORTS.items():
        for i in range(days):
            r = {f: 0 for f in build.NUMERIC_FIELDS}
            r.update({"portid": pid, "portname": name,
                      "date": (start + timedelta(days=i)).isoformat(),
                      "portcalls": portcalls,
                      "portcalls_container": portcalls,
                      "import": 10, "export": 5})
            rows.append(r)
    return rows


@contextlib.contextmanager
def tmp_root(old_summary=None):
    """Isolated publish tree with build.ROOT pointed at it."""
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        (root / "data/raw").mkdir(parents=True)
        (root / "site").mkdir()
        if old_summary is not None:
            (root / "data/summary.json").write_text(
                json.dumps(old_summary, ensure_ascii=False))
        orig = build.ROOT
        build.ROOT = root
        try:
            yield root
        finally:
            build.ROOT = orig


def tree_hashes(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


# --- published-data structure -------------------------------------------

def test_db():
    ensure_db()
    s = summary()
    c = sqlite3.connect(R / "data/ports.db")
    assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
    tables = {r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    # Published grain: monthly derivatives always reconcile, whether
    # the DB was built from local raw rows or from summary.json (CI).
    assert "monthly_derived" in tables
    assert c.execute(
        "select count(distinct portid) from monthly_derived").fetchone()[0] \
        == len(build.PORTS)
    total = c.execute(
        "select sum(portcalls) from monthly_derived").fetchone()[0]
    assert abs(total - s["total_portcalls"]) < 0.5
    types = c.execute(
        "select sum(container+dry_bulk+general_cargo+roro+tanker) "
        "from monthly_derived").fetchone()[0]
    assert abs(total - types) < 0.5
    meta = dict(c.execute("select key, value from meta"))
    assert meta["attribution"] == build.PORTWATCH_ATTRIBUTION
    assert meta["raw_redistributed_in_current_tree"] == "false"
    assert meta["raw_present_in_git_history"] == "true"
    if summary().get("rows_fingerprint"):
        assert meta.get("rows_fingerprint") == \
            summary()["rows_fingerprint"]
    if "daily" in tables:
        # Local working copy only (gitignored DB, never published).
        assert c.execute("select count(*) from daily").fetchone()[0] == s["rows"]
        assert c.execute(
            "select count(*) from daily where portcalls < 0 or import < 0 "
            "or export < 0").fetchone()[0] == 0


def test_yearly_totals_are_structurally_consistent():
    s = summary()
    assert abs(sum(sum(y.values()) for y in s["yearly_portcalls"].values())
               - s["total_portcalls"]) < 0.5
    years = sorted({y for v in s["yearly_portcalls"].values() for y in v})
    assert years[0] == s["date_min"][:4] and years[-1] == s["date_max"][:4]
    assert [int(y) for y in years] == list(
        range(int(years[0]), int(years[-1]) + 1))  # no missing year
    for y in years:
        coast = sum(v.get(y, 0) for v in s["yearly_portcalls"].values())
        assert coast >= 0
        if s["date_min"][:4] < y < s["date_max"][:4]:
            assert coast > 0  # a complete year with zero calls is breakage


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
    assert months[0] == s["date_min"][:7]
    assert months[-1] == s["date_max"][:7]
    assert s["rows"] % len(build.PORTS) == 0  # uniform range across ports
    for pid in build.PORTS:
        port_months = [r for r in s["monthly"] if r["portid"] == pid]
        assert [r["month"] for r in port_months] == months
        assert sum(r["days"] for r in port_months) == \
            s["rows"] // len(build.PORTS)


def test_manifest_and_check():
    assert build.check() == []
    man = json.loads((R / "data/manifest.json").read_text())
    s = summary()
    assert man["rows"] == s["rows"] and man["date_max"] == s["date_max"]
    for f in man["files"]:
        p = R / f["path"]
        assert hashlib.sha256(p.read_bytes()).hexdigest() == f["sha256"]
        assert p.stat().st_size == f["size"]


def test_imf_raw_not_redistributed():
    # Licensing audit 2026-12-23: IMF terms do not clearly permit
    # republishing the raw daily series, so only derivatives ship.
    man = json.loads((R / "data/manifest.json").read_text())
    s = summary()
    assert man["raw_redistributed_in_current_tree"] is False
    assert s["raw_redistributed_in_current_tree"] is False
    # honest scope: the 2026-12-23 snapshot is still in git history
    assert man["raw_present_in_git_history"] is True
    assert s["raw_present_in_git_history"] is True
    assert "raw_redistributed" not in man and "raw_redistributed" not in s
    assert "f0fde83" in s["license"] and "git" in s["license"]
    assert s["license"] == build.PORTWATCH_LICENSE_NOTE
    # rows_fingerprint: present copies must agree (absence is the
    # pre-fingerprint published state, never invented retroactively)
    fps = {x for x in (man.get("rows_fingerprint"),
                       s.get("rows_fingerprint")) if x}
    assert len(fps) <= 1
    assert man["attribution"] == build.PORTWATCH_ATTRIBUTION
    assert s["attribution"] == build.PORTWATCH_ATTRIBUTION
    assert "Kpler" in s["attribution"]
    assert "UN Global Platform" in s["attribution"]
    assert "portwatch.imf.org" in s["attribution"]
    assert "copyright@imf.org" in s["license"]
    # no IMF raw file is listed among published files
    assert not any("portwatch_syria_" in f["path"] for f in man["files"])
    assert "raw_file" not in man
    # .gitignore keeps the local working copy out of every commit
    gi = (R / ".gitignore").read_text()
    assert "data/raw/portwatch_syria_*.json" in gi
    # a local copy, when present, still fingerprints to the manifest
    local_raw = R / "data/raw" / man["raw_snapshot_local_only"]
    if local_raw.exists():
        assert hashlib.sha256(
            raw_payload(local_raw)).hexdigest() == man["raw_sha256"]
    # ledger: fetch metadata only, last entry is the published data,
    # and no payload is ever recorded twice
    ledger = [json.loads(x) for x in
              (R / "data/raw/ledger.jsonl").read_text().splitlines() if x]
    assert ledger and ledger[-1]["raw_sha256"] == man["raw_sha256"]
    shas = [e["raw_sha256"] for e in ledger]
    assert len(shas) == len(set(shas))
    assert all("rows_data" not in e and "portcalls_container" not in e
               for e in ledger)
    # SHA256SUMS covers only the redistributed UNCTAD raw
    listed = {}
    for line in (R / "data/raw/SHA256SUMS.txt").read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2 and not line.startswith("#"):
            listed[parts[1].lstrip("*")] = parts[0]
    assert not any(n.startswith("portwatch_syria_") for n in listed)
    unctad_raw = s["unctad"]["raw_file"]
    assert pathlib.Path(unctad_raw).name in listed
    for name, sha in listed.items():
        assert hashlib.sha256(
            (R / "data/raw" / name).read_bytes()).hexdigest() == sha


def test_official_audit_gap_math():
    audit = {a["id"]: a for a in summary()["official_audit"]}
    assert set(audit) == {o["id"] for o in build.OFFICIAL}
    for o in build.OFFICIAL:
        a = audit[o["id"]]
        assert a["official"] == o["official"]  # the published reference
        assert a["ais_visible"] >= 0
        assert abs(a["ais_visible"] + a["gap"] - a["official"]) < 0.5
        raw = 100 * a["ais_visible"] / a["official"]
        if a["period_exact"] or raw == 0:
            assert a["coverage_pct"] == round(raw, 1)
            assert a["coverage_pct_is_approx"] is False
        else:
            assert a["coverage_pct"] == float(round(raw / 10) * 10)
            assert a["coverage_pct_is_approx"] is True
            assert f"{raw:.1f}%" not in a["coverage_display_ar"]


def test_honest_site():
    h = (R / "site/index.html").read_text()
    assert "بانياس" in h and "0 من 381" in h
    # full recommended PortWatch attribution, with links
    assert "Sources: Kpler; UN Global Platform" in h
    assert "https://portwatch.imf.org" in h
    assert "copyright@imf.org" in h
    assert "البيانات اليومية الخام لا يُعاد نشرها" in h
    # editorial map only: simplified coastline declared, no satellite
    # tiles stored/embedded from Esri or anywhere
    assert "gradient" not in h and "arcgisonline" not in h
    assert "tiles.maps.eox.at" not in h and "data:image/jpeg" not in h
    assert "بلاطات Esri قديمة" in h  # history disclosure only
    # tanker rhythm is observation rhythm, never supply security
    assert "أمن إمداد" not in h and "انتظام الناقلات" not in h
    assert "غياب إشارة، لا غياب إمداد" in h
    assert "حصته من المرئي على الساحل" in h
    assert "حصته من الساحل" not in h
    assert "تحذير تغطية" in h and "انكشاف تغطية AIS" in h
    assert "بعد استقرار الرصد" not in h  # stabilisation unproven
    # the site shows the summary's own coverage, whatever it currently is
    for a in summary()["official_audit"]:
        assert a["coverage_display_ar"] in h
    assert "69.2%" not in h
    assert (R / "index.html").read_text() == h


def test_v4_structure_eight_sections_no_tabs():
    # restructured-v4 (Fahad-approved 2026-12-24): exactly eight
    # sections in order, no tabs/nav-rail/duplicate numbers or audit
    # tables, and all three ports rendered together in columns.
    h = (R / "site/index.html").read_text()
    assert re.findall(r'<section id="([^"]+)"', h) == [
        "summary", "map", "trend", "ports", "audit", "unctad",
        "method", "annex"]
    assert re.findall(r"<h2>(.*?)</h2>", h) == [
        "الخلاصة", "الخريطة والموانئ", "الحركة عبر الزمن",
        "الموانئ الثلاثة", "مقابل الأرقام الرسمية",
        "ربط الحاويات — UNCTAD", "المنهجية وحدود المؤشر",
        "ملحق: الجداول للتحقق"]
    for gone in ("portTabs", "portDetail", "tablist", "btnTable",
                 "auditTable", 'class="rail"', 'class="toc"',
                 'id="numbers"'):
        assert gone not in h, gone
    assert 'id="portColumns"' in h and "port-columns" in h
    assert "repeat(3,1fr)" in h  # three ports side by side
    for name in ("اللاذقية", "بانياس", "طرطوس"):
        assert name in h
    # headline numbers come from the summary, not frozen prose
    s = summary()
    latest = s["date_max"][:4]
    total = sum(v.get(latest, 0)
                for v in s["yearly_portcalls"].values())
    assert f"{int(round(total)):,}" in h
    assert s["date_max"] in h
    ban = {a["id"]: a for a in s["official_audit"]}["two_years_baniyas"]
    assert (f"{int(round(ban['ais_visible']))} من "
            f"{int(round(ban['official']))}") in h
    assert f"{s['official_audit'][0]['coverage_pct']:.1f}%" in h
    lsci = s["unctad"]["data"]["lsci_syria"][-1]
    assert f"{lsci['index']:.1f}" in h


def test_impeccable_a11y_polish():
    # 2026-12-27 impeccable pass: no kicker above the h1, no
    # letter-spacing breaking Arabic joins, AA text colours on the
    # report bands, 44px touch targets, legible mobile charts
    # (scrollable at a minimum width, never ~5px SVG text), and a
    # skip link. Numbers/copy/AIS warnings untouched by design.
    h = (R / "site/index.html").read_text()
    assert 'class="eyebrow"' not in h
    assert "letter-spacing" not in h
    for gone in ("#0071bc", "#c75109", "#00857c"):
        assert gone not in h, gone
    assert "min-height:44px" in h
    assert ".chart-scroll svg.chart{min-width:700px}" in h
    assert 'class="skip" href="#summary"' in h
    assert "prefers-reduced-motion" in h
    assert "font-variant-numeric:tabular-nums" in h
    # remaining impeccable defects (same day): no masthead/eyebrow
    # above the h1 -- series/source/update metadata is merged into
    # the byline under the title, identity and dates preserved
    assert 'class="masthead"' not in h
    assert h.index("<h1>") < h.index("مؤشرات عالية التردد — سوريا")
    assert h.index("<h1>") < h.index("تحديث أسبوعي · تجميعات فقط")
    assert "سُحبت البيانات في" in h
    # summary findings are parallel, not steps: no decorative 1-5
    assert '<ul class="findings">' in h
    assert "counter(f)" not in h and "counter-increment" not in h
    # map circles: transparent hit area r>=30 units (>=44px even at
    # the 700px mobile chart width), visual radius formula untouched
    assert "r:Math.max(r,30)" in h and "class:'map-hit'" in h
    assert "'fill-opacity':0" in h
    assert "Math.max(5,2.15*Math.sqrt(v))" in h
    # inline PortWatch source link: 44px+ target via transparent
    # padding cancelled by negative margins (no layout change)
    assert 'class="src-link" href="https://portwatch.imf.org"' in h
    assert "footer a.src-link{display:inline-block;" \
        "padding:12px 6px;margin:-12px -6px}" in h
    # map frame carries real padding, labels off the frame edge
    assert ".map-frame{border:1px solid #b9c9d4;" \
        "background:var(--sheet);padding:12px}" in h


def test_workflow_documented_no_secrets():
    wf = (R / "docs/workflows/weekly-refresh.yml").read_text()
    assert "cron:" in wf and "workflow_dispatch" in wf
    assert "secrets." not in wf
    assert "src/build.py --check" in wf
    # alert must fire on timeout/cancellation too, and must not claim
    # the shrink guard acted when e.g. the Tests step failed first
    # (run 52745914352, 2026-12-30)
    assert "failure() || cancelled()" in wf
    assert "left untouched by the shrink guard" not in wf
    # The active workflow is copied by hand in the web editor, so a
    # stale .github snapshot (Monday cron / 20-min timeout, caught
    # 2026-12-31) must never ride along in a push. Assert schedule
    # and timeout parity only: full equality would fail between the
    # docs merge and the manual copy of the alert fix.
    active = (R / ".github/workflows/weekly-refresh.yml").read_text()
    assert 'cron: "23 4 * * 3"' in active
    assert "timeout-minutes: 120" in active


def _assert_quarter_series(series):
    quarters = [q["quarter"] for q in series]
    assert quarters == sorted(set(quarters))  # sorted, no duplicates
    assert all(re.fullmatch(r"\d{4}-Q[1-4]", q) for q in quarters)
    assert quarters[-1] >= "2020-Q1"  # sanity floor, not a snapshot pin
    for q in series:
        assert math.isfinite(q["index"]) and q["index"] > 0


def test_unctad_different_scope():
    ensure_db()
    s = summary()
    u = s["unctad"]
    assert "CC BY 3.0 IGO" in u["attribution"]
    assert "United Nations Trade and Development Data Hub" \
        in u["attribution"]
    assert "derived/transformed" in u["attribution"]
    assert u["license_url"].endswith("/by/3.0/igo/")
    assert isinstance(u["stale"], bool)  # stale snapshot reuse is legitimate
    lsci = u["data"]["lsci_syria"]
    assert len(lsci) >= 80  # same floor fetch_unctad enforces
    _assert_quarter_series(lsci)
    for q in lsci:
        assert q["rank"] is None or q["rank"] >= 1
        for k in ("yoy_pct", "qoq_pct"):
            assert q[k] is None or math.isfinite(q[k])
    plsci = u["data"]["plsci"]
    assert set(plsci) == {"SYLTK", "SYTTS"}
    assert len(plsci["SYLTK"]) >= 80
    for series in plsci.values():
        assert series
        _assert_quarter_series(series)
    assert u["raw_file"].endswith(".json")  # plain text, not .gz
    raw = R / u["raw_file"]
    payload = raw_payload(raw)
    assert hashlib.sha256(payload).hexdigest() == u["raw_sha256"]
    assert hashlib.sha256(raw.read_bytes()).hexdigest() == u["raw_sha256"]
    c = sqlite3.connect(R / "data/ports.db")
    assert c.execute("select count(*) from unctad_lsci_syria").fetchone()[0] \
        == len(lsci)
    assert c.execute("select count(*) from unctad_plsci").fetchone()[0] == \
        sum(len(v) for v in plsci.values())


def test_derived_indicators():
    s = summary()
    d = s["derived"]
    assert d["as_of"] == s["date_max"]
    assert set(d["ports"]) == set(build.PORTS)
    for v in d["ports"].values():
        assert v["calls"] >= 0 and v["est_tonnes_total"] >= 0
        if v["calls"]:
            shares = v["type_shares_pct"].values()
            assert all(0 <= x <= 100 for x in shares)
            assert abs(sum(shares) - 100) < 0.6
            assert v["est_tonnes_per_call"] is not None
            assert v["est_tonnes_per_call"] >= 0
        assert isinstance(v["tanker_call_days_12m"], int)
        assert v["tanker_call_days_12m"] >= 0
        # a median gap exists exactly when there are 2+ tanker days
        assert (v["tanker_median_gap_days_12m"] is None) == \
            (v["tanker_call_days_12m"] < 2)
        assert v["tanker_gap_count_12m"] == \
            max(v["tanker_call_days_12m"] - 1, 0)
        if v["tanker_gap_count_12m"]:
            assert v["tanker_longest_closed_gap_days_12m"] >= \
                v["tanker_median_gap_days_12m"]
        else:
            assert v["tanker_longest_closed_gap_days_12m"] is None
        # open gap: days from last visible tanker to as_of, always
        # published next to any median (right-censoring honesty)
        if v["tanker_last_visible_date"]:
            from datetime import date as _date
            expect = (_date.fromisoformat(d["as_of"])
                      - _date.fromisoformat(
                          v["tanker_last_visible_date"])).days
            assert v["tanker_days_since_last_visible"] == expect
            assert v["tanker_open_gap_days"] == expect
            assert expect >= 0
        else:
            assert v["tanker_days_since_last_visible"] is None
            assert v["tanker_call_days_12m"] == 0
    assert d["coast_13w"]["calls"] == sum(
        v["calls_13w"] for v in d["ports"].values())
    assert d["coast_13w"]["prev_year"] == sum(
        v["calls_13w_prev_year"] for v in d["ports"].values())
    if d["coast_13w"]["prev_year"]:
        assert d["coast_13w"]["yoy_pct"] == round(
            100 * (d["coast_13w"]["calls"]
                   / d["coast_13w"]["prev_year"] - 1), 1)


def test_site_unctad_and_derived_sections():
    h = (R / "site/index.html").read_text()
    # UNCTAD is a different-scope source (quarterly, container-only),
    # never presented as an independent witness to the AIS totals
    assert "مصدر مختلف النطاق" in h and "CC BY 3.0 IGO" in h
    assert "شاهد ثانٍ مستقل:" not in h
    assert "ليس شاهداً ثانياً مستقلاً" in h
    readme = (R / "README.md").read_text()
    assert "مصدر مختلف النطاق" in readme
    assert "شاهد ثانٍ مستقل**" not in readme
    assert "أرقام مشتقة" in h and "تقدير" in h
    assert "أكبر مكوّناته" in h or "أكبر نوع" in h
    assert "ألف طن/نداء" in h
    for v in summary()["derived"]["ports"].values():
        if v["tanker_last_visible_date"]:
            assert v["tanker_last_visible_date"] in h
            assert re.search(rf"قبل {v['tanker_days_since_last_visible']} (يوماً|أيام|يوم)", h)
        else:
            assert "لا ناقلة مرئية" in h
    # Arabic-first explanations (design audit 2026-12-24): AIS/LSCI/
    # PLSCI expanded at first use, freshness line at top, correct
    # Arabic day plurals, machine file only in the footer
    assert "نظام التعريف الآلي للسفن" in h
    assert "مؤشر اتصال خطوط الشحن البحري للحاويات LSCI" in h
    assert "على مستوى الميناء PLSCI" in h
    assert "آخر تحديث" in h and summary()["fetched_at"][:10] in h
    assert not re.search(r"\d+ يوم رصد", h)
    assert h.count("summary.json") == 1
    assert h.index("summary.json") > h.index("<footer")
    u = summary()["unctad"]["data"]
    # the site shows the summary's own latest values, whatever they are
    assert f"{u['lsci_syria'][-1]['index']:.1f}" in h
    assert u["lsci_syria"][-1]["quarter"] in h
    assert f"{u['plsci']['SYLTK'][-1]['index']:.1f}" in h


# --- guards: synthetic fixtures ------------------------------------------

def test_shrink_guard():
    old = {"rows": 8727, "date_max": "2026-12-18", "total_portcalls": 3415}
    assert build.shrink_problems(dict(old), old) == []
    shrunk = {"rows": 8000, "date_max": "2026-12-01", "total_portcalls": 3000}
    assert len(build.shrink_problems(shrunk, old)) == 3
    grown = {"rows": 8750, "date_max": "2026-12-25", "total_portcalls": 3430}
    assert build.shrink_problems(grown, old) == []


def test_validate_rows_rejects_bad():
    today = date(2026, 1, 10)
    good = make_rows(date(2026, 1, 1), 3)
    assert build.validate_rows(good, today=today) == []
    assert build.validate_rows([], today=today)

    def mutated(fn):
        rows = [dict(r) for r in good]
        fn(rows)
        return build.validate_rows(rows, today=today)

    assert mutated(lambda r: r[0].update(portcalls=5))       # type sum
    assert build.validate_rows(good + [dict(good[0])], today=today)  # dup
    # audit holes: negative / NaN / Inf anywhere numeric, missing fields
    assert mutated(lambda r: r[0].update(**{"import": -999}))
    assert mutated(lambda r: r[0].update(export=float("nan")))
    assert mutated(lambda r: [x.update(portcalls=float("nan")) for x in r])
    assert mutated(lambda r: r[0].update(portcalls=float("inf")))
    assert mutated(lambda r: r[0].pop("import"))
    assert mutated(lambda r: r[0].update(**{"import": None}))
    assert mutated(lambda r: r[0].update(**{"import": "10"}))
    assert mutated(lambda r: r[0].update(**{"import": True}))
    # one port lagging a day behind (or starting a day late) is refused
    lagging = [r for r in good
               if not (r["portid"] == "port2228"
                       and r["date"] == "2026-01-03")]
    problems = build.validate_rows(lagging, today=today)
    assert any("ranges differ" in p for p in problems), problems
    late_start = [r for r in good
                  if not (r["portid"] == "port26"
                          and r["date"] == "2026-01-01")]
    assert build.validate_rows(late_start, today=today)
    # future dates are refused
    future = make_rows(date(2027, 1, 1), 3)
    problems = build.validate_rows(future, today=today)
    assert any("future" in p for p in problems), problems


def test_freshness_helpers():
    new = {"rows": 9, "date_min": "2026-01-01", "date_max": "2026-01-03",
           "total_portcalls": 9}
    assert build.data_age_days(new, date(2026, 1, 17)) == 14
    assert build.is_no_advance(new, dict(new))
    assert not build.is_no_advance(new, None)
    assert not build.is_no_advance(
        new, {**new, "date_max": "2026-01-02", "rows": 6})
    assert not build.is_no_advance(new, {**new, "total_portcalls": 8})


def test_publish_no_advance_is_noop_then_stale_refusal():
    rows = make_rows(date(2024, 12, 30), 370)  # to 2026-01-03; render needs 3 years
    old = build.summarize(rows, "2026-01-04T00:00:00+00:00", "x")
    with tmp_root(old) as root:
        before = tree_hashes(root)
        # fresh no-advance: explicit no-op, nothing written
        rc = build.publish(rows, "2026-01-06T00:00:00+00:00",
                           unctad_live=False)
        assert rc == 0 and tree_hashes(root) == before
        # same data, now stale: refused, still nothing written
        rc = build.publish(rows, "2026-02-01T00:00:00+00:00",
                           unctad_live=False)
        assert rc == 3 and tree_hashes(root) == before
        # threshold is tunable: age 10 refused when max is 7
        rc = build.publish(rows, "2026-01-13T00:00:00+00:00",
                           unctad_live=False, max_stale_days=7)
        assert rc == 3 and tree_hashes(root) == before
        # --force overrides the freshness refusal
        rc = build.publish(rows, "2026-02-01T00:00:00+00:00", force=True,
                           unctad_live=False)
        assert rc == 0
        assert (root / "data/raw/ledger.jsonl").exists()


def test_publish_advanced_but_stale_still_publishes():
    old_rows = make_rows(date(2024, 12, 30), 370)
    old = build.summarize(old_rows, "2026-01-04T00:00:00+00:00", "x")
    new_rows = make_rows(date(2024, 12, 30), 372)  # advanced to 2026-01-05
    with tmp_root(old) as root:
        rc = build.publish(new_rows, "2026-02-01T00:00:00+00:00",
                           unctad_live=False)
        assert rc == 0  # warned, not refused: newer than published
        s = json.loads((root / "data/summary.json").read_text())
        assert s["date_max"] == "2026-01-05"
        ledger = [json.loads(x) for x in
                  (root / "data/raw/ledger.jsonl").read_text().splitlines()]
        assert len(ledger) == 1
        assert ledger[0]["kind"] == "live-fetch"
        assert ledger[0]["date_max_age_days"] == 27


def test_offline_rebuild_idempotent_and_never_touches_ledger():
    rows = make_rows(date(2024, 12, 30), 370)
    stamp = "2026-01-04T00:00:00+00:00"
    with tmp_root() as root:
        assert build.publish(rows, stamp, unctad_live=False) == 0
        ledger = root / "data/raw/ledger.jsonl"
        assert len(ledger.read_text().splitlines()) == 1
        before = tree_hashes(root)
        for _ in range(2):  # offline rebuilds: byte-identical, no append
            assert build.publish(rows, stamp, unctad_live=False,
                                 offline=True) == 0
            assert tree_hashes(root) == before
        # re-running the same live fetch is a no-advance no-op...
        assert build.publish(rows, stamp, unctad_live=False) == 0
        assert tree_hashes(root) == before
        # ...and even --force cannot double-record the same payload
        assert build.publish(rows, stamp, force=True,
                             unctad_live=False) == 0
        assert len(ledger.read_text().splitlines()) == 1


def test_publish_keeps_imf_raw_local_only():
    rows = make_rows(date(2024, 12, 30), 370)
    stamp = "2026-01-04T00:00:00+00:00"
    with tmp_root() as root:
        assert build.publish(rows, stamp, unctad_live=False) == 0
        # local working copy exists for offline rebuilds/guards...
        assert (root / "data/raw/portwatch_syria_2026-01-04.json").exists()
        # ...but nothing published lists or contains the raw rows
        man = json.loads((root / "data/manifest.json").read_text())
        assert man["raw_redistributed_in_current_tree"] is False
        assert man["raw_present_in_git_history"] is True
        assert not any("portwatch_syria_" in f["path"]
                       for f in man["files"])
        sums = (root / "data/raw/SHA256SUMS.txt").read_text()
        assert "portwatch_syria_" not in sums
        s = json.loads((root / "data/summary.json").read_text())
        assert s["attribution"] == build.PORTWATCH_ATTRIBUTION
        assert "monthly" in s and "rows" in s  # derivatives only
        assert build.check() == []
        # checkout case: raw deleted -> rebuild from derivatives works
        (root / "data/raw/portwatch_syria_2026-01-04.json").unlink()
        assert build.rebuild_from_summary() == 0
        assert build.check() == []
        assert not list((root / "data/raw").glob("portwatch_syria_*"))


def test_append_ledger_deduplicates_by_sha():
    with tmp_root() as root:
        entry = {"fetched_at": "2026-01-04T00:00:00+00:00",
                 "raw_sha256": "abc", "rows": 9}
        assert build.append_ledger(entry) is True
        assert build.append_ledger(dict(entry)) is False
        assert build.append_ledger({**entry, "raw_sha256": "def"}) is True
        lines = (root / "data/raw/ledger.jsonl").read_text().splitlines()
        assert len(lines) == 2


def test_plain_text_raw_and_legacy_gz_still_readable():
    rows = make_rows(date(2024, 12, 30), 370)
    stamp = "2026-01-04T00:00:00+00:00"
    with tmp_root() as root:
        assert build.publish(rows, stamp, unctad_live=False) == 0
        raws = sorted(p.name for p in
                      (root / "data/raw").glob("portwatch_syria_*.json*"))
        assert raws == ["portwatch_syria_2026-01-04.json"]  # plain, no .gz
        assert build.check() == []
        plain = root / "data/raw" / raws[0]
        payload = plain.read_bytes()
        # legacy twin: same payload gzipped beside the plain file --
        # the plain .json must win selection, and both must read back
        legacy = plain.with_name(plain.name + ".gz")
        legacy.write_bytes(gzip.compress(payload, mtime=0))
        assert build.latest_raw() == plain
        assert build.read_raw_payload(legacy) == payload
        # legacy only (pre-migration tree): still selected and readable,
        # and an offline rebuild from it rewrites plain text
        plain.unlink()
        assert build.latest_raw() == legacy
        doc = json.loads(build.read_raw_payload(build.latest_raw()))
        assert build.publish(doc["rows"], doc["fetched_at"],
                             unctad_live=False, offline=True) == 0
        assert plain.exists() and not legacy.exists()
        # rows identical; the rewritten local snapshot carries the
        # current full attribution (payload bytes may differ)
        rewritten = json.loads(plain.read_bytes())
        assert rewritten["rows"] == doc["rows"]
        assert rewritten["attribution"] == build.PORTWATCH_ATTRIBUTION
        assert build.check() == []
        # legacy UNCTAD snapshot is readable too
        udoc = {"fetched_at": stamp, "source": "UNCTADstat",
                "attribution": build.UNCTAD_ATTRIBUTION,
                "data": {"lsci_syria": [], "plsci": {}}}
        (root / "data/raw/unctad_lsci_plsci_2026-01-04.json.gz").write_bytes(
            gzip.compress(json.dumps(udoc, sort_keys=True).encode(), mtime=0))
        loaded, name = build.load_unctad_snapshot()
        assert loaded == udoc and name.endswith(".json.gz")


# --- methodology (merged 2026-12-23): like-for-like audit, true median,
# same-period YoY, partial/small-base marks -------------------------------

def test_baniyas_audit_is_tanker_to_tanker():
    # Like-for-like: Baniyas official unit is tankers, so the AIS
    # numerator must equal visible tanker calls, not all vessel types.
    s = summary()
    ban = {a["id"]: a for a in s["official_audit"]}["two_years_baniyas"]
    tanker = sum(r["tanker"] for r in s["monthly"]
                 if r["portid"] == "port2228" and r["month"] >= "2025-01")
    all_types = sum(r["portcalls"] for r in s["monthly"]
                    if r["portid"] == "port2228" and r["month"] >= "2025-01")
    assert ban["ais_visible_field"] == "tanker"
    assert abs(ban["ais_visible"] - tanker) < 0.5
    assert abs(ban["ais_visible_all_types"] - all_types) < 0.5
    assert abs(ban["coverage_pct"]
               - round(100 * tanker / ban["official"], 1)) < 0.05

def test_median_gap_even_count_and_yoy_same_period():
    # Synthetic rows: tanker gaps [2,3,3,4,6,42] -> median 3.5, not 4.
    from datetime import date, timedelta
    base = date(2026, 1, 1)
    tanker_days = [0, 2, 5, 8, 12, 18, 60]
    rows = []
    for pid in build.PORTS:
        for i in range(61):
            rows.append({
                "portid": pid, "date": (base + timedelta(days=i)).isoformat(),
                "portcalls": 1 if pid == "port26" and i in tanker_days else 0,
                "portcalls_container": 0, "portcalls_dry_bulk": 0,
                "portcalls_general_cargo": 0, "portcalls_roro": 0,
                "portcalls_tanker": 1 if pid == "port26" and i in tanker_days else 0,
                "import": 0, "export": 0})
    d = build.derived_indicators(rows)
    assert d["ports"]["port26"]["tanker_median_gap_days_12m"] == 3.5
    lat = d["ports"]["port26"]
    assert lat["tanker_gap_count_12m"] == 6
    assert lat["tanker_longest_closed_gap_days_12m"] == 42
    assert lat["tanker_last_visible_date"] == \
        (base + timedelta(days=60)).isoformat()
    assert lat["tanker_days_since_last_visible"] == 0
    assert lat["tanker_open_gap_days"] == 0
    # a port with no tanker ever: explicit nulls, not a fake zero gap
    ban = d["ports"]["port2228"]
    assert ban["tanker_last_visible_date"] is None
    assert ban["tanker_days_since_last_visible"] is None
    # Same-period YoY on the real summary: recompute from monthly is not
    # possible at day granularity, so check internal consistency instead
    # of pinning snapshot numbers.
    y = summary()["yoy_same_period"]
    assert y["as_of"] == summary()["date_max"]
    assert y["prev_cutoff"].startswith(y["prev_year"] + "-")
    assert y["prev_cutoff"][5:] == y["as_of"][5:]
    coast = y["coast"]
    assert coast["latest"] == sum(p["latest"] for p in y["ports"].values())
    assert coast["prev_same_period"] == sum(
        p["prev_same_period"] for p in y["ports"].values())
    assert coast["prev_same_period"] <= coast["prev_full_year"]
    if coast["prev_same_period"]:
        assert abs(coast["growth_pct"] - round(
            100 * (coast["latest"] / coast["prev_same_period"] - 1), 1)) < 0.05

def test_partial_marks_and_small_base_warning_on_site():
    s = summary()
    h = (R / "site/index.html").read_text()
    if s["date_max"][5:] != "12-31":  # latest year partial
        assert f"جزئي حتى" in h and s["date_max"] in h
        # both tables carry the mark (year row + last month row)
        assert h.count("جزئي حتى") >= 2
    ban = s["derived"]["ports"]["port2228"]
    if ban["calls_13w_prev_year"] < 30:
        assert "قاعدة صغيرة" in h
    # growth card must declare the same-period comparison
    assert "نفس الفترة" in h

def test_headline_growth_carries_adjacent_coverage_caveat():
    # Same-period headline mixes visible growth with AIS coverage
    # exposure (coverage ramped inside the base year). The summary
    # must show the Jul-Nov complete-months comparison beside it and
    # the coverage warning adjacent, never claiming stabilisation.
    import calendar as _cal
    s = summary()
    h = (R / "site/index.html").read_text()
    latest, prev = s["date_max"][:4], str(int(s["date_max"][:4]) - 1)
    totals = {}
    for year in (prev, latest):
        total, complete = 0, True
        for mo in range(7, 12):
            rows = [m for m in s["monthly"]
                    if m["month"] == f"{year}-{mo:02d}"]
            if len(rows) != len(build.PORTS) or any(
                    (m.get("days") or 0) < _cal.monthrange(int(year), mo)[1]
                    for m in rows):
                complete = False
                break
            total += sum(m["portcalls"] or 0 for m in rows)
        totals[year] = total if complete else None
    growth = s["yoy_same_period"]["coast"]["growth_pct"]
    assert h.index("النمو الأقرب للمقارنة") < h.index(f"{growth:+.1f}%")
    start = h.index("النمو الأقرب للمقارنة")
    card = h[start:start + 2500]
    assert "تحذير تغطية" in h and "انكشاف تغطية AIS" in h
    assert "بعد استقرار الرصد" not in h
    if totals[prev] and totals[latest] is not None:
        pct = 100 * (totals[latest] / totals[prev] - 1)
        assert "تموز–تشرين الثاني" in card
        assert f"{pct:+.1f}%" in card
        assert f"{int(round(totals[latest])):,}" in card
        assert f"{int(round(totals[prev])):,}" in card


def test_coast_shares_one_decimal_and_coverage_range_consistent():
    # Whole-percent coast shares summed to 101% (40+3+58) unexplained;
    # one decimal plus a rounding note, recomputed from the summary so
    # a legitimate refresh cannot break this.
    s = summary()
    h = (R / "site/index.html").read_text()
    shown = [float(x) for x in re.findall(r'"share": "([0-9]+\.[0-9])"', h)]
    assert len(shown) == len(build.PORTS)
    latest = s["date_max"][:4]
    coast = sum(v.get(latest, 0) for v in s["yearly_portcalls"].values())
    if coast:
        expected = sorted(round(100 * v.get(latest, 0) / coast, 1)
                          for v in s["yearly_portcalls"].values())
        assert sorted(shown) == expected
        # three values rounded to 0.1: residue at most 0.15 from 100
        assert abs(sum(shown) - 100) <= 0.15
    assert "بسبب التقريب" in h
    # README must state the same Latakia/Tartus coverage range as
    # AUDIT, not collapse it to its low end (~62% vs ~62-69%).
    for doc in ("README.md", "docs/AUDIT.md"):
        text = (R / doc).read_text()
        assert "62.4%" in text and "نحو سبعة أعشار" in text
        assert "69.2" not in text


def test_licensing_boundaries():
    lic = (R / "LICENSE").read_text()
    # full standard MIT text for the code only...
    assert "MIT License" in lic
    assert "THE SOFTWARE IS PROVIDED \"AS IS\"" in lic
    assert "covers only the original code" in lic
    # ...with explicit third-party exclusions, no CC BY over IMF data
    assert "Kpler; UN Global Platform; IMF PortWatch" in lic
    assert "No CC BY licence is claimed over IMF data" in lic
    assert "United Nations Trade and Development Data Hub" in lic
    assert "CC BY 3.0 IGO" in lic and "CC BY 4.0" in lic
    assert "Sentinel-2 cloudless by EOX" in lic
    readme = (R / "README.md").read_text()
    assert "Kpler; UN Global Platform; IMF PortWatch" in readme
    assert "United Nations Trade and Development Data Hub" in readme
    assert "ليس منشوراً صادراً عن البنك الدولي" in readme
    assert "الخام اليومي لا يُعاد نشره" in readme
    # history decision disclosed, not claimed clean
    assert "تاريخ git: خام IMF وبلاطات Esri" in readme
    assert "لا يُدَّعى أن التاريخ نظيف" in readme
    runbook = (R / "docs/RUNBOOK.md").read_text()
    assert "git filter-repo" in runbook and "force" in runbook
    # no stored satellite tiles anywhere in the tree
    assert not (R / "assets/tiles").exists()
    for src in (R / "src").glob("*.py"):
        text = src.read_text()
        assert "arcgisonline" not in text
        assert "assets/tiles" not in text
        assert "data:image/jpeg" not in text


# --- automation + methodology (2026-12-24): fingerprint, concordance,
# tonne precision, 13-week window dates -------------------------------

def test_rows_fingerprint_stable_and_published():
    rows = make_rows(date(2024, 12, 30), 370)
    fp = build.rows_fingerprint(rows)
    assert build.rows_fingerprint(list(reversed(rows))) == fp
    changed = [dict(r) for r in rows]
    changed[0]["portcalls"] += 1
    assert build.rows_fingerprint(changed) != fp
    with tmp_root() as root:
        assert build.publish(rows, "2026-01-04T00:00:00+00:00",
                             unctad_live=False) == 0
        s = json.loads((root / "data/summary.json").read_text())
        man = json.loads((root / "data/manifest.json").read_text())
        ledger = [json.loads(x) for x in
                  (root / "data/raw/ledger.jsonl").read_text().splitlines()]
        assert s["rows_fingerprint"] == fp
        assert man["rows_fingerprint"] == fp
        assert ledger[-1]["rows_fingerprint"] == fp
        assert build.check() == []
        # same-total historical revision is NOT swallowed as a no-op,
        # even with the local raw gone (published fingerprint decides)
        (root / "data/raw/portwatch_syria_2026-01-04.json").unlink()
        revised = [dict(r) for r in rows]
        revised[0]["import"] += 1
        revised[1]["import"] -= 1  # totals/types unchanged
        assert build.publish(revised, "2026-01-06T00:00:00+00:00",
                             unctad_live=False) == 0
        s2 = json.loads((root / "data/summary.json").read_text())
        assert s2["rows_fingerprint"] != fp
        assert build.check() == []


def test_rebuild_adopts_published_manifest_fingerprint():
    # Regression (2026-12-24): main shipped a manifest carrying
    # rows_fingerprint + honest-history fields while summary.json
    # still predated them, so --check failed on hash/field mismatch.
    # An offline rebuild must migrate the summary and adopt the
    # already-published manifest fingerprint (never invent one, and
    # never drop it to null, which would disarm the no-op guard).
    rows = make_rows(date(2024, 12, 30), 370)
    s = build.summarize(rows, "2026-01-04T00:00:00+00:00", "x")
    fp = s.pop("rows_fingerprint")
    s.pop("raw_redistributed_in_current_tree")
    s.pop("raw_present_in_git_history")
    s["raw_redistributed"] = False
    s["license"] = "stale wording"
    with tmp_root(s) as root:
        (root / "data/manifest.json").write_text(
            json.dumps({"rows_fingerprint": fp}))
        assert build.rebuild_from_summary() == 0
        s2 = json.loads((root / "data/summary.json").read_text())
        man = json.loads((root / "data/manifest.json").read_text())
        assert s2["rows_fingerprint"] == fp
        assert man["rows_fingerprint"] == fp
        assert s2["raw_redistributed_in_current_tree"] is False
        assert s2["raw_present_in_git_history"] is True
        assert "raw_redistributed" not in s2
        assert s2["license"] == build.PORTWATCH_LICENSE_NOTE
        # second rebuild is byte-identical for summary+manifest
        before = tree_hashes(root)
        assert build.rebuild_from_summary() == 0
        after = tree_hashes(root)
        for rel in ("data/summary.json", "data/manifest.json",
                    "index.html", "site/index.html"):
            assert after[rel] == before[rel], rel


def test_concordance_tonnes_and_13w_window_on_site():
    import render as render_mod
    s = summary()
    h = (R / "site/index.html").read_text()
    quarter, rows = render_mod._concordance_rows(s)
    assert quarter and len(rows) == 3
    assert quarter in h and "مقارنة الاتجاهين" in h
    assert "على أساس سنوي" in h and "من ربع إلى ربع" in h
    for r in rows:  # AIS counts beside the percentages
        assert f"{int(round(r['ais'])):,}" in h
    # Year-ago base counts beside every YoY container percent, recomputed
    # from the published monthly derivatives alone (2027-01-02): the
    # percent must be recomputable from the page, never travel base-less.
    y, q = (int(x) for x in quarter.split("-Q"))
    def _cont(pid, yy, qq):
        months = [f"{yy}-{m:02d}" for m in range((qq - 1) * 3 + 1, qq * 3 + 1)]
        return sum(int(r.get("container") or 0) for r in s["monthly"]
                   if r["month"] in months
                   and (pid is None or r["portid"] == pid))
    for pid in (None, "port26", "port2227"):
        cur, base = _cont(pid, y, q), _cont(pid, y - 1, q)
        assert base > 0
        assert f"{cur:,} نداءً" in h and f"مقابل {base:,}" in h, pid
        pct = f"{100 * (cur / base - 1):+.1f}%".replace("-", "−")
        assert pct in h, (pid, pct)
    last = s["unctad"]["data"]["lsci_syria"][-1]
    assert f"{last['qoq_pct']:+.1f}%".replace("-", "−") in h  # QoQ shown
    assert "متوسط العالم" not in h  # unsourced =100 claim removed
    assert "2021" in h
    assert 'null' in h  # Tartous 2021 gap preserved as null, not zero
    assert "المصدر: مركز بيانات" in h  # Arabic UNCTAD attribution
    # tonnes at honest precision, exact integers not displayed
    for v in s["derived"]["ports"].values():
        if v["est_tonnes_per_call"]:
            assert f">{v['est_tonnes_per_call']:,}</td>" not in h
            assert f"{v['est_tonnes_per_call']:,}" not in h.split("</style>")[1] \
                or v['est_tonnes_per_call'] < 1000  # 894 hides in CSS hex
            assert render_mod._fmt_k(v["est_tonnes_per_call"]) in h
    # 13-week window dates recomputed from as_of, integer percents
    end = date.fromisoformat(s["derived"]["as_of"])
    assert (end - timedelta(days=90)).isoformat() in h
    assert (end - timedelta(days=90 + 364)).isoformat() in h
    assert "قبل 52 أسبوعاً" in h
    d = s["derived"]
    if "calls_13w_start" in d["ports"]["port26"]:
        for v in d["ports"].values():
            assert (date.fromisoformat(v["calls_13w_end"])
                    - date.fromisoformat(v["calls_13w_start"])).days == 90
            assert (date.fromisoformat(v["calls_13w_end"])
                    - date.fromisoformat(v["calls_13w_prev_end"])).days == 364
            if v["calls"]:
                assert v["est_import_tonnes_per_call"] is not None
                assert abs(v["est_import_tonnes_per_call"]
                           + v["est_export_tonnes_per_call"]
                           - v["est_tonnes_per_call"]) <= 2


def test_ais_coverage_by_year_index_without_fabricated_coverage():
    # Partner request 2026-12-24: coverage per calendar year. The
    # available official denominators are a half-year and imprecise
    # two-year totals -- no calendar-year denominator exists, so the
    # published block must carry the visible index per year and an
    # explicit null coverage, never a split/extrapolated percentage.
    s = summary()
    block = s["ais_coverage_by_year"]
    rows = {r["year"]: r for r in block["years"]}
    years = sorted({r["month"][:4] for r in s["monthly"]})
    assert sorted(rows) == years
    base = block["index_base_year"]
    assert base in rows
    base_lt = rows[base]["ais_visible_latakia_tartus"]
    prev_lt = None
    for year in years:
        r = rows[year]
        lt = sum(m["portcalls"] for m in s["monthly"]
                 if m["month"][:4] == year
                 and m["portid"] in ("port26", "port2227"))
        coast = sum(m["portcalls"] for m in s["monthly"]
                    if m["month"][:4] == year)
        assert abs(r["ais_visible_latakia_tartus"] - lt) < 0.5
        assert abs(r["ais_visible_coast"] - coast) < 0.5
        assert abs(r["ais_visible_banias"] - (coast - lt)) < 0.5
        assert r["index_latakia_tartus_base100"] == round(
            100 * lt / base_lt, 1)
        if prev_lt and not r["partial"]:
            assert r["yoy_visible_latakia_tartus_pct"] == round(
                100 * (lt / prev_lt - 1), 1)
        # Coverage only from an exact Jan-Dec official denominator.
        exact = [o for o in build.OFFICIAL
                 if o.get("months") == [f"{year}-{m:02d}"
                                         for m in range(1, 13)]
                 and set(o["ports"]) == {"port26", "port2227"}
                 and o.get("visible_field", "portcalls") == "portcalls"]
        if exact:
            assert r["official_latakia_tartus"] == exact[0]["official"]
            assert r["coverage_pct"] == round(
                100 * lt / exact[0]["official"], 1)
        else:
            assert r["official_latakia_tartus"] is None
            assert r["coverage_pct"] is None
            assert "لا مقام رسمي" in r["coverage_status_ar"]
        prev_lt = lt
    latest = rows[years[-1]]
    if s["date_max"][5:] != "12-31":
        assert latest["partial"] is True
        # partial year never gets a full-year YoY in this table
        assert latest["yoy_visible_latakia_tartus_pct"] is None
    # 2025 jump decomposition recomputes from the monthly derivatives
    if "2024" in rows and "2025" in rows:
        jump = block["jump_2024_2025"]
        assert jump["coast_from"] == rows["2024"]["ais_visible_coast"]
        assert jump["coast_to"] == rows["2025"]["ais_visible_coast"]
        assert abs(sum(jump["change_by_port"].values())
                   - jump["coast_change"]) < 0.5
        tartus = build.PORTS["port2227"]
        assert jump["tartus_share_of_coast_change_pct"] == round(
            100 * jump["change_by_port"][tartus]
            / jump["coast_change"], 1)
        for month, total in jump["monthly_coast_2025"].items():
            assert abs(total - sum(
                m["portcalls"] for m in s["monthly"]
                if m["month"] == month)) < 0.5
    # Site: Table 1 with every year's index, explicit missing
    # denominator, and the 2025 signal-return warning adjacent.
    h = (R / "site/index.html").read_text()
    assert 'id="coverageYearTable"' in h and "الجدول ١" in h
    assert "التغطية سنةً بسنة" in h
    assert "عادت تشغّل إشارة AIS" in h and "لا سفن جديدة كلها" in h
    assert h.count("لا مقام رسمي") >= len(
        [r for r in rows.values() if r["coverage_pct"] is None])
    for r in rows.values():
        assert f"{r['index_latakia_tartus_base100']:.1f}" in h
    # benchmark coverages shown are the summary's own, recomputed
    for a in s["official_audit"]:
        assert a["coverage_display_ar"] in h


def test_ais_coverage_by_year_exact_denominator_unlocks_coverage():
    # Synthetic: a half-year denominator must NOT produce a yearly
    # coverage; an exact Jan-Dec denominator must.
    monthly = []
    for year, per_month in (("2024", 10), ("2025", 20)):
        for mo in range(1, 13):
            for pid in build.PORTS:
                monthly.append({"portid": pid,
                                "month": f"{year}-{mo:02d}",
                                "portcalls": float(per_month)})
    half = [{"id": "h1", "ports": ["port26", "port2227"],
             "months": [f"2025-{m:02d}" for m in range(1, 7)],
             "official": 1000}]
    block = build.ais_coverage_by_year(monthly, "2025-12-31", half)
    assert all(r["coverage_pct"] is None for r in block["years"])
    full = [{"id": "y2025", "ports": ["port26", "port2227"],
             "months": [f"2025-{m:02d}" for m in range(1, 13)],
             "official": 960}]
    block = build.ais_coverage_by_year(monthly, "2025-12-31", full)
    rows = {r["year"]: r for r in block["years"]}
    # Latakia+Tartus 2025 visible = 2 ports * 12 * 20 = 480; 480/960
    assert rows["2025"]["coverage_pct"] == 50.0
    assert rows["2024"]["coverage_pct"] is None
    assert rows["2025"]["index_latakia_tartus_base100"] == 200.0


def test_pedant_final_ports_items():
    # Regression (2026-12-30 weekly run 52745914352): this test pinned
    # the snapshot's +22.7%/+60.5% and sensitivity percentages, so the
    # first legitimate refresh (data to 2026-12-25, same-period growth
    # +60.7%) failed the Tests gate and blocked publishing -- exactly
    # what the module policy above forbids. Recompute every percentage
    # from the summary's own monthly derivatives instead.
    import calendar as _cal
    h = (R / "site/index.html").read_text()
    audit_doc = (R / "docs/AUDIT.md").read_text()
    s = summary()
    latest, prev = s["date_max"][:4], str(int(s["date_max"][:4]) - 1)

    def window_pct(months):
        totals = {}
        for year in (prev, latest):
            total = 0
            for mo in months:
                rows = [m for m in s["monthly"]
                        if m["month"] == f"{year}-{mo:02d}"]
                if len(rows) != len(build.PORTS) or any(
                        (m.get("days") or 0)
                        < _cal.monthrange(int(year), mo)[1]
                        for m in rows):
                    return None
                total += sum(m["portcalls"] or 0 for m in rows)
            totals[year] = total
        if not totals[prev]:
            return None
        return 100 * (totals[latest] / totals[prev] - 1)

    windows = [(label, window_pct(months)) for label, months in
               (("حزيران–تشرين الثاني", range(6, 12)),
                ("آب–تشرين الثاني", range(8, 12)),
                ("أيلول–تشرين الثاني", range(9, 12)))]
    if any(pct is not None for _, pct in windows):
        # early in a new year no complete-month window exists yet and
        # the renderer omits the sensitivity line entirely
        assert "مدى حساسية النوافذ المجاورة" in h
        for label, pct in windows:
            if pct is not None:
                assert f"{label} {pct:+.1f}%" in h
    headline = window_pct(range(7, 12))  # Jul-Nov complete months
    growth = s["yoy_same_period"]["coast"]["growth_pct"]
    if headline is not None:
        # complete-months headline first, same-period context after it
        assert f"{headline:+.1f}%" in h and f"{growth:+.1f}%" in h
        if f"{headline:+.1f}%" != f"{growth:+.1f}%":
            assert h.index(f"{headline:+.1f}%") < h.index(f"{growth:+.1f}%")
    # The same-period denominator window is named explicitly on the
    # page (prev-year Jan 1..prev_cutoff, e.g. 2025-01-01..2025-12-18
    # for the 785 denominator), derived from the summary so a refresh
    # cannot break it; context, never actual growth or a headline.
    yoy = s["yoy_same_period"]
    assert f"{yoy['latest_year']}-01-01" in h and yoy["as_of"] in h
    assert f"{yoy['prev_year']}-01-01" in h
    assert yoy["prev_cutoff"] in h
    assert "سياقاً لا نمواً فعلياً ولا عنواناً" in h
    assert "PORTS[j].id==='banias'&&v===0" in h and "'—'" in h
    assert "v>0?el('circle'" in h and "لا نداء مرئياً" in h
    assert "partialHatch" in h and "جزئي" in h
    assert "مطبَّعة إلى 100" in h and "norm(DATA.unctad.lsci)" in h
    assert "أكثر نداءات الحاويات المرئية على الساحل" in h
    assert "ميناء الحاويات الرئيسي" not in h
    assert "أكبر تغيّر مرئي على الساحل" in h
    assert "أكبر تغيّر على الساحل" not in h
    # AUDIT.md is a dated snapshot; assert its arithmetic, not its date
    m = re.search(r"([\d,]+) أيام × 3 موانئ = ([\d,]+)", audit_doc)
    assert m and int(m.group(1).replace(",", "")) * 3 == \
        int(m.group(2).replace(",", ""))
    assert "590 نداء AIS مرئياً من 945 سفينة" in h
    assert "لا مقام رسمي لكل ميناء على حدة" in h
    assert "تعريف «السفينة» الرسمي غير موثّق" in h


def test_official_audit_windows_frozen_beyond_official_period():
    # Regression (2026-12-24 hourly audit): the two-year numerators
    # used an open-ended "2025-01 onwards" window against fixed
    # official denominators, so the first 2027 weekly refresh would
    # have published coverage for months the official totals never
    # covered. Synthetic 2027 rows must change nothing.
    monthly = summary()["monthly"]
    base = {a["id"]: a for a in build.official_audit(monthly)}
    future = monthly + [
        {"portid": pid, "month": f"2027-{m:02d}", "portcalls": 100,
         "tanker": 100}
        for pid in build.PORTS for m in range(1, 13)]
    after = {a["id"]: a for a in build.official_audit(future)}
    for item_id, a in base.items():
        b = after[item_id]
        assert b["ais_visible"] == a["ais_visible"], item_id
        assert b["ais_visible_all_types"] == a["ais_visible_all_types"]
        assert b["coverage_pct"] == a["coverage_pct"]
        assert b["period_exact"] == a["period_exact"]
    # frozen window, still not exact bounds: radical rounding stays
    assert base["two_years_lat_tart"]["period_exact"] is False
    assert base["h1_2026_lat_tart"]["period_exact"] is True


def test_h1_year_label_and_no_doubled_nahw():
    h = (R / "site/index.html").read_text()
    assert "نحو نحو" not in h
    # the half-year audit is H1 2026 whatever the latest data year is
    assert h.count("النصف الأول من 2026") >= 2


def test_new_year_refresh_keeps_narrative_on_last_complete_year():
    # Regression (2026-12-31 year-rollover audit): the first refresh
    # with date_max in a new year (2027-01-01) anchored the lede,
    # Jul-Nov headline and port cards to that partial year -- a few
    # January calls against the full ramp year, Jul-Nov rendered as
    # an em dash, and the 2025 AIS-coverage expansion relabelled as
    # happening in 2026. Narrative must stay on the most recent year
    # with a complete Jul-Nov window; the partial year still shows
    # in charts/tables with its own date.
    import copy
    import render as render_mod
    s = summary()
    y = s["date_max"][:4]
    if render_mod._julnov(s, y, str(int(y) - 1)) is None:
        return  # story year is already an earlier year; nothing to add
    ny = str(int(y) + 1)
    s2 = copy.deepcopy(s)
    s2["date_max"] = f"{ny}-01-01"
    for name in s2["yearly_portcalls"]:
        s2["yearly_portcalls"][name][ny] = 2
    pids = sorted({m["portid"] for m in s2["monthly"]})
    for pid in pids:
        s2["monthly"].append({"portid": pid, "month": f"{ny}-01",
                              "days": 1, "portcalls": 2,
                              "container": 1, "tanker": 0})
    s2["yoy_same_period"] = {
        "latest_year": ny, "prev_year": y, "as_of": f"{ny}-01-01",
        "prev_cutoff": f"{y}-01-01",
        "coast": {"latest": 6, "prev_same_period": 3,
                  "prev_full_year": 0, "growth_pct": 100.0},
        "ports": {pid: {"latest": 2, "prev_same_period": 1,
                        "prev_full_year": 0, "growth_pct": 100.0}
                  for pid in pids}}
    h = render_mod.render_site(s2)
    ramp = str(int(y) - 1)
    assert f"توسّعت خلال {ramp}" in h
    assert f"توسّعت خلال {y}" not in h
    assert f"من مجموع {y} المرئي" in h
    assert '"storyYear": "' + y + '"' in h
    # Jul-Nov headline is the story year's, never an em dash
    assert "تموز–تشرين الثاني (—" not in h


# --- PortWatch fetch resilience (2026-12-28 quota 429) ------------------
# The shared ArcGIS per-minute quota was exhausted by other consumers;
# the first request of the weekly run got code 429 and fetch() crashed
# with exit 1. Transient errors must be retried with backoff, a
# persistent one must still fail loudly, and geometry (never used)
# must not be requested.

class _FakeResp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._body


_QUOTA_429 = {"error": {"code": 429,
                        "message": "Unable to perform query. "
                                   "Too many requests.",
                        "details": ["API calls quota exceeded (11276 "
                                    "request units)! maximum allowed "
                                    "request units (6000) per Minute. "
                                    "Retry after 60 sec."]}}


def _fake_urlopen(responses, seen_urls):
    it = iter(responses)

    def fake(url, timeout=None):
        seen_urls.append(url)
        item = next(it)
        if isinstance(item, Exception):
            raise item
        return _FakeResp(item)

    return fake


def test_fetch_retries_quota_429_then_succeeds(monkeypatch):
    # one 429, then one short page per port
    responses = [_QUOTA_429] + [
        {"features": [{"attributes": {"portid": pid}}]}
        for pid in build.PORTS]
    urls, sleeps = [], []
    monkeypatch.setattr(build.urllib.request, "urlopen",
                        _fake_urlopen(responses, urls))
    rows = build.fetch(sleep=sleeps.append)
    assert [r["portid"] for r in rows] == list(build.PORTS)
    # server hint 60s + 5s margin, then pacing between ports
    assert sleeps == [65, build.REQUEST_INTERVAL, build.REQUEST_INTERVAL]
    assert all("returnGeometry=false" in u for u in urls)


def test_fetch_requests_are_lean_and_paced(monkeypatch):
    # Root-cause quota discipline (2026-12-29, third failure): the
    # 6,000-units/minute quota is org-wide and a query weighs 1 unit
    # (attribute-only) regardless of fields/rows, so the discipline
    # is FEWEST requests: one 5,000-row page per port (3 requests,
    # ~3 units), paced, lean fields. Small pages were the opposite
    # of a fix -- 18 requests exposed to other consumers' saturation.
    assert build.FIELDS.split(",") == [
        "portid", "date", "portcalls", "portcalls_container",
        "portcalls_dry_bulk", "portcalls_general_cargo",
        "portcalls_roro", "portcalls_tanker", "import", "export"]
    assert build.PAGE_SIZE == 5000
    responses = [{"features": [{"attributes": {"portid": pid}}]}
                 for pid in build.PORTS]
    urls, sleeps = [], []
    monkeypatch.setattr(build.urllib.request, "urlopen",
                        _fake_urlopen(responses, urls))
    rows = build.fetch(sleep=sleeps.append,
                       since=build.incremental_since("2026-12-18"))
    assert len(rows) == len(build.PORTS)
    assert len(urls) == len(build.PORTS)  # one request per port
    assert sleeps == [build.REQUEST_INTERVAL] * (len(urls) - 1)
    for u in urls:
        q = dict(p.split("=", 1) for p in u.split("?", 1)[1].split("&"))
        from urllib.parse import unquote_plus
        assert unquote_plus(q["outFields"]) == build.FIELDS
        assert q["resultRecordCount"] == "5000"
        assert q["maxRecordCountFactor"] == "5"
        assert q["returnGeometry"] == "false"
        assert "TIMESTAMP" in unquote_plus(q["where"])
        assert "portname" not in u and "import_container" not in u
    # window: 800 days before date_max, snapped to the month start,
    # whole months only, and it covers prev-year Jan 1 for yoy
    since = build.incremental_since("2026-12-18")
    assert since.endswith("-01") and since <= "2025-01-01"


def test_fetch_persistent_429_fails_loudly(monkeypatch):
    urls, sleeps = [], []
    monkeypatch.setattr(
        build.urllib.request, "urlopen",
        _fake_urlopen([_QUOTA_429] * build.FETCH_ATTEMPTS, urls))
    try:
        build.fetch(sleep=sleeps.append)
    except RuntimeError as e:
        assert "after" in str(e) and "429" in str(e)
    else:
        raise AssertionError("persistent 429 must raise, not publish")
    assert len(urls) == build.FETCH_ATTEMPTS
    # backoff respects the 60s hint and grows; no pacing sleep is
    # charged before the first request or between retries of it
    assert sleeps == [65, 65, 130, 260, 520, 600, 600, 600, 600]


def test_fetch_nontransient_error_not_retried(monkeypatch):
    urls, sleeps = [], []
    bad = {"error": {"code": 400, "message": "bad query"}}
    monkeypatch.setattr(build.urllib.request, "urlopen",
                        _fake_urlopen([bad], urls))
    try:
        build.fetch(sleep=sleeps.append)
    except RuntimeError:
        pass
    else:
        raise AssertionError("400 must raise immediately")
    assert len(urls) == 1 and sleeps == []


def test_fetch_paginates_on_exceeded_transfer_limit(monkeypatch):
    # Server caps pages below the requested 1000: a short page with
    # exceededTransferLimit must not truncate the series.
    responses = []
    for pid in build.PORTS:
        responses.append({"features": [{"attributes": {"portid": pid,
                                                       "n": 1}}],
                          "exceededTransferLimit": True})
        responses.append({"features": [{"attributes": {"portid": pid,
                                                       "n": 2}}]})
    urls, sleeps = [], []
    monkeypatch.setattr(build.urllib.request, "urlopen",
                        _fake_urlopen(responses, urls))
    rows = build.fetch(sleep=sleeps.append)
    assert [(r["portid"], r["n"]) for r in rows] == [
        (pid, n) for pid in build.PORTS for n in (1, 2)]
    assert "resultOffset=1" in urls[1]
    assert sleeps == [build.REQUEST_INTERVAL] * (len(urls) - 1)


# --- lean-field fingerprint transition (2026-12-29) ---------------------
# Dropping the 14 unused fields changes the rows fingerprint basis.
# The published 24-field fingerprint cannot match the first lean
# fetch even when the data stood still; that must republish exactly
# once with identical numbers (never silently, never as a freshness
# reset for stale data), and offline rebuilds must preserve the
# published fingerprint until the live transition happens.

def test_fingerprint_ignores_dropped_fields_and_date_format():
    rows = make_rows(date(2024, 12, 30), 370)
    fp = build.rows_fingerprint(rows)
    fat = [dict(r, portname="x", portcalls_cargo=9, import_tanker=3,
                export_roro=1) for r in rows]
    assert build.rows_fingerprint(fat) == fp
    epoch = [dict(r) for r in rows]
    from datetime import datetime, timezone
    epoch[0]["date"] = int(datetime.fromisoformat(
        epoch[0]["date"]).replace(tzinfo=timezone.utc).timestamp() * 1000)
    assert build.rows_fingerprint(epoch) == fp
    changed = [dict(r) for r in rows]
    changed[0]["export"] += 1
    assert build.rows_fingerprint(changed) != fp


def test_lean_transition_republishes_once_numbers_unchanged():
    rows = make_rows(date(2024, 12, 30), 370)  # to 2026-01-03
    old = build.summarize(rows, "2026-01-04T00:00:00+00:00", "x")
    old["rows_fingerprint"] = "0" * 64  # legacy 24-field basis
    with tmp_root(old) as root:
        rc = build.publish(rows, "2026-01-06T00:00:00+00:00",
                           unctad_live=False)
        assert rc == 0
        s = json.loads((root / "data/summary.json").read_text())
        # numbers identical, fingerprint now on the lean basis
        assert s["monthly"] == old["monthly"]
        assert s["yearly_portcalls"] == old["yearly_portcalls"]
        assert s["total_portcalls"] == old["total_portcalls"]
        assert s["date_max"] == old["date_max"]
        assert s["rows_fingerprint"] == build.rows_fingerprint(rows)
        assert build.check() == []
        # second identical fetch is a true no-op again
        before = tree_hashes(root)
        assert build.publish(rows, "2026-01-07T00:00:00+00:00",
                             unctad_live=False) == 0
        assert tree_hashes(root) == before


def test_lean_transition_never_restamps_stale_data():
    rows = make_rows(date(2024, 12, 30), 370)
    old = build.summarize(rows, "2026-01-04T00:00:00+00:00", "x")
    old["rows_fingerprint"] = "0" * 64
    with tmp_root(old) as root:
        before = tree_hashes(root)
        rc = build.publish(rows, "2026-02-01T00:00:00+00:00",
                           unctad_live=False)
        assert rc == 3 and tree_hashes(root) == before


def test_offline_rebuild_preserves_published_fingerprint():
    rows = make_rows(date(2024, 12, 30), 370)
    old = build.summarize(rows, "2026-01-04T00:00:00+00:00", "x")
    old["rows_fingerprint"] = "0" * 64
    with tmp_root(old) as root:
        rc = build.publish(rows, "2026-01-04T00:00:00+00:00",
                           unctad_live=False, offline=True)
        assert rc == 0
        s = json.loads((root / "data/summary.json").read_text())
        man = json.loads((root / "data/manifest.json").read_text())
        assert s["rows_fingerprint"] == "0" * 64
        assert man["rows_fingerprint"] == "0" * 64
        assert s["monthly"] == old["monthly"]


# --- incremental merge (2026-12-29 quota root cause) -------------------
# The window merge must reproduce the full-history summary exactly on
# every published aggregate, carry older history untouched, and refuse
# a truncated window loudly.

def test_incremental_merge_equals_full_summary():
    # ~3.3 years of synthetic history; old summary published at day
    # 1100, then a window fetch advancing 30 more days.
    rows = make_rows(date(2023, 6, 1), 1200)
    old_rows = [r for r in rows if r["date"] <= "2026-06-04"]
    old = build.summarize(old_rows, "2026-06-05T00:00:00+00:00", "x")
    since = build.incremental_since(old["date_max"])
    window = [r for r in rows if since <= r["date"] <= "2026-07-04"]
    merged = build.merge_summary(old, window,
                                 "2026-07-05T00:00:00+00:00", "y")
    full = build.summarize(
        [r for r in rows if r["date"] <= "2026-07-04"],
        "2026-07-05T00:00:00+00:00", "y")
    for key in ("rows", "date_min", "date_max", "total_portcalls",
                "yearly_portcalls", "monthly", "official_audit",
                "ais_coverage_by_year", "derived", "yoy_same_period"):
        assert merged[key] == full[key], key
    assert merged["fetch_window"]["since"] == since
    assert merged["fetch_window"]["requests"] == len(build.PORTS)


def test_incremental_merge_carries_old_tanker_date():
    rows = make_rows(date(2023, 6, 1), 1200)
    # one tanker day long before the window, none inside it
    for r in rows:
        if r["portid"] == "port26" and r["date"] == "2023-07-01":
            r["portcalls_tanker"] = 1
            r["portcalls_container"] = 0
    old_rows = [r for r in rows if r["date"] <= "2026-06-04"]
    old = build.summarize(old_rows, "2026-06-05T00:00:00+00:00", "x")
    assert old["derived"]["ports"]["port26"][
        "tanker_last_visible_date"] == "2023-07-01"
    since = build.incremental_since(old["date_max"])
    window = [r for r in rows if since <= r["date"] <= "2026-07-04"]
    merged = build.merge_summary(old, window,
                                 "2026-07-05T00:00:00+00:00", "y")
    block = merged["derived"]["ports"]["port26"]
    assert block["tanker_last_visible_date"] == "2023-07-01"
    assert block["tanker_days_since_last_visible"] == (
        date(2026, 7, 4) - date(2023, 7, 1)).days


def test_incremental_merge_refuses_truncated_window():
    rows = make_rows(date(2026, 1, 1), 200)
    old = build.summarize(rows, "2026-07-20T00:00:00+00:00", "x")
    try:
        build.merge_summary(old, rows, "2026-07-21T00:00:00+00:00", "y")
    except SystemExit as e:
        assert "--full" in str(e)
    else:
        raise AssertionError("truncated window must refuse loudly")


def test_incremental_publish_no_advance_then_advance():
    rows = make_rows(date(2023, 6, 1), 1200)
    old_rows = [r for r in rows if r["date"] <= "2026-06-04"]
    old = build.summarize(old_rows, "2026-06-05T00:00:00+00:00", "x")
    since = build.incremental_since(old["date_max"])
    same_window = [r for r in old_rows if r["date"] >= since]
    with tmp_root(old) as root:
        # first incremental fetch, data stood still: fingerprint
        # basis transition republishes once, numbers unchanged
        rc = build.publish(same_window, "2026-06-06T00:00:00+00:00",
                           unctad_live=False, base_summary=old)
        assert rc == 0
        s = json.loads((root / "data/summary.json").read_text())
        assert s["monthly"] == old["monthly"]
        assert s["rows"] == old["rows"]
        assert s["total_portcalls"] == old["total_portcalls"]
        assert build.check() == []
        # second identical incremental fetch: true no-op
        before = tree_hashes(root)
        base2 = json.loads((root / "data/summary.json").read_text())
        assert build.publish(same_window, "2026-06-07T00:00:00+00:00",
                             unctad_live=False,
                             base_summary=base2) == 0
        assert tree_hashes(root) == before


# --- UNCTAD hardening (2027-01-02) --------------------------------------
# Scope is machine-checked data; a missing/refused UNCTAD series must
# fail closed (snapshot or no-numbers section) and never block or
# crash the PortWatch publish. Values below are recomputed from the
# published summary, never pinned to today's snapshot.

def _unctad_section(html):
    m = re.search(r'<section id="unctad">.*?</section>', html, re.S)
    assert m, "unctad section missing"
    return m.group(0)


def test_unctad_scope_block_machine_checked():
    u = summary()["unctad"]
    assert u["scope"] == {"frequency": "quarterly",
                          "vessel_scope": "container_only",
                          "measure": "scheduled_connectivity_index"}
    assert build.unctad_block_problems(u) == []
    # forbidden volume/tanker/AIS/raw keys anywhere in the block
    for key in ("tanker", "tonnes", "teu", "portcalls", "ais",
                "volume", "raw", "daily"):
        bad = json.loads(json.dumps(u))
        bad["data"]["plsci"]["SYLTK"][0][key] = 1
        assert any("forbidden" in p
                   for p in build.unctad_block_problems(bad)), key
    bad = json.loads(json.dumps(u))
    bad["scope"]["frequency"] = "monthly"
    assert build.unctad_block_problems(bad)
    bad = json.loads(json.dumps(u))
    del bad["scope"]
    assert build.unctad_block_problems(bad)


def test_unctad_validate_rejects_missing_duplicate_nonfinite():
    data = summary()["unctad"]["data"]
    assert build.validate_unctad_data(data) == []
    # missing SYTTS: the old KeyError that killed the weekly publish
    bad = json.loads(json.dumps(data))
    del bad["plsci"]["SYTTS"]
    assert any("SYTTS" in p for p in build.validate_unctad_data(bad))
    bad = json.loads(json.dumps(data))
    bad["plsci"]["SYBAN"] = bad["plsci"].pop("SYTTS")  # no Banias row
    assert build.validate_unctad_data(bad)
    # duplicate quarter
    bad = json.loads(json.dumps(data))
    bad["lsci_syria"].append(dict(bad["lsci_syria"][-1]))
    assert any("duplicate" in p or "unique" in p
               for p in build.validate_unctad_data(bad))
    # non-finite / non-positive / bool / string index, bad quarter
    for idx in (float("nan"), float("inf"), 0, -1, True, "40.1"):
        bad = json.loads(json.dumps(data))
        bad["plsci"]["SYTTS"][-1]["index"] = idx
        assert build.validate_unctad_data(bad), idx
    bad = json.loads(json.dumps(data))
    bad["lsci_syria"][-1]["quarter"] = "2026-09"  # monthly label
    assert build.validate_unctad_data(bad)
    bad = json.loads(json.dumps(data))
    bad["lsci_syria"][-1]["yoy_pct"] = float("inf")
    assert build.validate_unctad_data(bad)


def test_unctad_fetch_refuses_missing_sytts(monkeypatch):
    data = summary()["unctad"]["data"]

    def fake_csv(table):
        if table == "US.LSCI":
            return [{"Economy_Code": "760",
                     "Quarter_Label": q["quarter"].replace("-", " "),
                     "M6047_Value": str(q["index"]),
                     "M4023_Value": "", "M4024_Value": "",
                     "M8004_Value": ""} for q in data["lsci_syria"]]
        return [{"Port_Code": "SYLTK",
                 "Quarter_Label": q["quarter"].replace("-", " "),
                 "M6047_Value": str(q["index"])}
                for q in data["plsci"]["SYLTK"]]  # SYTTS absent

    monkeypatch.setattr(build, "_unctad_csv", fake_csv)
    try:
        build.fetch_unctad()
    except RuntimeError as e:
        assert "SYTTS" in str(e)
    else:
        raise AssertionError("missing SYTTS must be refused at fetch")


def test_unctad_section_shows_level_base_qoq_ports_attribution():
    s = summary()
    sec = _unctad_section((R / "site/index.html").read_text())
    lsci = s["unctad"]["data"]["lsci_syria"]
    plsci = s["unctad"]["data"]["plsci"]
    # level + year-ago base + previous quarter beside the % rates:
    # the annual rate never travels alone
    assert f"{lsci[-1]['index']:.1f}" in sec
    assert f"{lsci[-5]['index']:.1f}" in sec
    assert f"{lsci[-2]['index']:.1f}" in sec
    for v in (lsci[-1]["yoy_pct"], lsci[-1]["qoq_pct"]):
        assert f"{v:+.1f}%".replace("-", "−") in sec
    # both ports separately, each with its own annual change
    for code in ("SYLTK", "SYTTS"):
        rows = plsci[code]
        assert f"{rows[-1]['index']:.1f}" in sec
        by_q = {r["quarter"]: r["index"] for r in rows}
        y, q = rows[-1]["quarter"].split("-Q")
        base = by_q[f"{int(y) - 1}-Q{q}"]
        yoy = 100 * (rows[-1]["index"] / base - 1)
        assert f"{yoy:+.1f}%".replace("-", "−") in sec
    # scope caveats, base definition, Banias, attribution, dating
    for phrase in ("مختلف النطاق", "حاويات فقط", "مجدولة",
                   "لا يقيس حجم الشحن", "لا يقيس الناقلات",
                   "لا تُقارن مستويات البلد والميناء",
                   "الربع الأول من 2023",
                   "بانياس غير موجود في هذا المؤشر",
                   "United Nations Trade and Development Data Hub",
                   "CC BY 3.0 IGO",
                   s["unctad"]["fetched_at"][:10]):
        assert phrase in sec, phrase
    # affirmative volume/tanker/second-witness claims stay out
    assert "ليس شاهداً ثانياً مستقلاً" in sec
    for phrase in ("يؤكد مجموع", "حركة الناقلات", "حجم الشحن الفعلي",
                   "لا خطوط حاويات منتظمة لبانياس"):
        assert phrase not in sec, phrase


def test_unctad_missing_series_renders_no_numbers_not_crash():
    s = summary()
    level = f"{s['unctad']['data']['lsci_syria'][-1]['index']:.1f}"
    for mutate in (
            lambda d: d["unctad"]["data"]["plsci"].pop("SYTTS"),
            lambda d: d["unctad"]["data"]["plsci"].pop("SYLTK"),
            lambda d: d["unctad"].pop("data"),
            lambda d: d.pop("unctad")):
        bad = json.loads(json.dumps(s))
        mutate(bad)
        html = build.render_site(bad)  # must not raise
        sec = _unctad_section(html)
        assert "لا تُعرض أي أرقام" in sec
        assert level not in sec
        assert "unctadChart" not in sec
        assert re.findall(r'<section id="([^"]+)"', html) == [
            "summary", "map", "trend", "ports", "audit", "unctad",
            "method", "annex"]


def test_unctad_failure_never_blocks_portwatch_publish(monkeypatch):
    rows = make_rows(date(2026, 1, 1), 60)
    stamp = "2026-03-05T00:00:00+00:00"

    def boom():
        raise RuntimeError("UNCTAD down")

    monkeypatch.setattr(build, "fetch_unctad", boom)
    with tmp_root() as root:
        # live UNCTAD fetch fails, no snapshot: PortWatch publishes
        assert build.publish(rows, stamp, unctad_live=True) == 0
        s = json.loads((root / "data/summary.json").read_text())
        assert "unctad" not in s
        assert s["total_portcalls"] > 0
        sec = _unctad_section((root / "index.html").read_text())
        assert "لا تُعرض أي أرقام" in sec
        assert build.check() == []
    with tmp_root() as root:
        # corrupt snapshot is refused the same way, loudly, no crash
        (root / "data/raw/unctad_lsci_plsci_2026-01-01.json"
         ).write_text("{not json")
        assert build.publish(rows, stamp, unctad_live=True) == 0
        s = json.loads((root / "data/summary.json").read_text())
        assert "unctad" not in s
