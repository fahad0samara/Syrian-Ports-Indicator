#!/usr/bin/env python3
"""Syrian ports AIS-visible indicator from IMF PortWatch (derivatives only).

Licensing conditions (audits 2026-12-23): only aggregated derivatives
(monthly/yearly/derived indicators) are published, with the full
PortWatch attribution "Sources: Kpler; UN Global Platform; IMF
PortWatch (portwatch.imf.org)" and a transformation statement. The raw
daily PortWatch rows are a local working copy only -- gitignored and
no longer committed, pushed, or redistributed (a 2026-12-23 snapshot
remains in pre-f0fde83 git history pending a rewrite/purge; see
README) -- because IMF terms do not
clearly permit systematic republication of the raw daily series.
Reuse is under IMF terms; commercial redistribution needs permission
(copyright@imf.org). Honest "AIS-visible" naming, Baniyas
dark-activity warning, official-gap publication, separate licensing.

Accumulation protection (aviation-project standard):
- shrink guard: a fetch with fewer rows, an earlier date_max, or a lower
  total portcalls than the published summary is refused (exit 2) unless
  --force; the previous raw snapshot and site stay untouched.
- the raw PortWatch snapshot is plain-text JSON kept locally only
  (gitignored, never published), SHA-256 fingerprinted, and every fetch
  is appended to data/raw/ledger.jsonl (permanent fetch metadata:
  stamp, fingerprint, row count -- no raw rows). Legacy gzip snapshots
  (.json.gz) are still readable everywhere a snapshot is loaded.
  Only the UNCTAD raw snapshot is published (CC BY 3.0 IGO permits it).
- data/manifest.json lists every published data file with sha256+size;
  `--check` verifies manifest, raw fingerprint, and DB integrity offline.
- `--offline` rebuilds DB/summary/site from the latest local raw
  snapshot when present, otherwise from the published derivatives in
  data/summary.json (the CI/checkout case, where no raw exists), no
  network either way. An offline rebuild is
  NOT a fetch: it never appends to the ledger, and repeating it leaves the
  tree byte-identical (ledger appends are also deduplicated by raw_sha256,
  so re-publishing the same payload cannot double-record a fetch).
- freshness guard (live fetches only): if PortWatch has not advanced past
  the published data, nothing is written (explicit no-op, exit 0) instead
  of re-stamping stale data as fresh. If it still has not advanced and
  date_max is older than --max-stale-days (default STALE_MAX_AGE_DAYS),
  the run is refused with exit 3 and nothing is written, so the weekly
  workflow fails loudly and opens its alert issue. Data that advanced but
  is still older than the threshold is published with a loud warning
  (refusing it would keep even older data on the site); --force overrides
  the refusal. Offline rebuilds are exempt: rebuilding an old snapshot on
  purpose is disaster recovery, not stagnation.
- quota discipline (2026-12-29): PortWatch is an ArcGIS Online
  organisation whose 6,000-request-units/minute quota is org-wide --
  every consumer of every IMF layer draws from it, and the weekly
  run died on 429 three times with the org total at 8,160-13,013
  units/minute. Esri weights a query at 1 unit (attribute-only), 2
  (geometry+attribute) or 3 (statistics), regardless of fields or
  rows returned, so our whole 18-page full-history fetch cost ~18
  units: the saturation was never ours, and shrinking fields/pages
  (the first two fixes) could not move it. What we control is how
  many requests we expose to a saturated org and whether they are
  cacheable: the live fetch is now incremental (an 800-day window,
  one 5,000-row attribute-only request per port = 3
  requests, ~3 units total, paced 15s apart, retry backoff
  respecting the server's 60-second hint), merged over the
  published monthly derivatives. `--full` re-fetches all history
  (still one request per port) for an audit. Even this cannot
  guarantee success while other consumers saturate the org; it
  minimises our exposure and the failure stays loud, data untouched.
"""
import argparse
import csv
import gzip
import io
import hashlib
import json
import math
import re
import sqlite3
import sys
import time
import urllib.error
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
# Only the fields the indicator actually reads. Until 2026-12-29 this
# also asked for portname, portcalls_cargo and the twelve per-type
# import/export breakdowns -- nothing downstream ever read them.
# Dropping 14 of 24 fields cuts payload without touching any
# published number (it does NOT cut ArcGIS request units, which are
# per query, not per field -- see the quota note at fetch()).
# Monthly/yearly aggregates, validation of the fields that feed
# them, and the shrink/freshness guards are unchanged. (The dropped
# breakdowns are also no longer validated -- they never fed a
# published figure, so a corrupt breakdown could not have moved
# one.)
FIELDS = ("portid,date,portcalls,portcalls_container,portcalls_dry_bulk,"
          "portcalls_general_cargo,portcalls_roro,portcalls_tanker,"
          "import,export")
TYPE_FIELDS = ["portcalls_container", "portcalls_dry_bulk",
               "portcalls_general_cargo", "portcalls_roro", "portcalls_tanker"]
TYPE_KEYS = {"portcalls_container": "container", "portcalls_dry_bulk": "dry_bulk",
             "portcalls_general_cargo": "general_cargo", "portcalls_roro": "roro",
             "portcalls_tanker": "tanker"}
# Every numeric field PortWatch is asked for; all must be present, finite
# and non-negative in every row (see validate_rows).
NUMERIC_FIELDS = [f for f in FIELDS.split(",")
                  if f not in ("portid", "date")]
# Freshness threshold: a live fetch whose date_max is older than this AND
# which has not advanced past the published data is refused (exit 3).
# PortWatch normally lags ~5 days, so 14 leaves a missed weekly cycle of
# slack. Fahad's call to tune (--max-stale-days overrides per run).
STALE_MAX_AGE_DAYS = 14
# UNCTADstat, a different-scope source (not an independent witness to
# the AIS totals): LSCI (Syria, M49 760) + PLSCI (SYLTK/SYTTS),
# quarterly container-only connectivity from MDS Transmodal schedules,
# vs daily AIS-visible calls of all vessel types. It can neither
# confirm nor refute the AIS totals; at most the container direction
# is comparable, cautiously (see the concordance table). CC BY 3.0
# IGO, keyless OData CSV (needs a UA header, plain clients get
# Cloudflare 403 - verified 2026-12-23).
UNCTAD_BASE = "https://unctadstat-api.unctad.org/datamart-api"
UNCTAD_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
             "Chrome/120 Safari/537.36")
UNCTAD_ATTRIBUTION = ("Source: United Nations Trade and Development Data Hub "
                      "(UNCTADstat US.LSCI / US.PLSCI, based on MDS "
                      "Transmodal data). CC BY 3.0 IGO. Values shown are "
                      "derived/transformed from the source series.")
UNCTAD_LICENSE_URL = "https://creativecommons.org/licenses/by/3.0/igo/"
# Machine-checked scope (2027-01-02 hardening): the panel is a
# quarterly, container-only, scheduled-connectivity index. It is
# stamped into summary["unctad"]["scope"] and verified by check(), so
# the scope is data, not only prose. Forbidden keys would turn the
# index into a volume/tanker/AIS claim or smuggle raw rows in; exact
# key names only, so the published raw_file/raw_sha256 provenance
# fields (CC BY 3.0 IGO snapshot, policy unchanged) stay legal.
UNCTAD_SCOPE = {"frequency": "quarterly",
                "vessel_scope": "container_only",
                "measure": "scheduled_connectivity_index"}
UNCTAD_PORTS = ("SYLTK", "SYTTS")  # Latakia, Tartous; no Banias row
UNCTAD_FORBIDDEN_KEYS = {
    "portcalls", "tanker", "tankers", "tonnes", "tons", "volume",
    "teu", "cargo", "ais", "rows", "raw", "daily", "vessel_count",
    "calls",
}
_QUARTER_RE = re.compile(r"^\d{4}-Q[1-4]$")
# Full PortWatch attribution as recommended by IMF PortWatch FAQs:
# raw AIS comes from the UN Global Platform (provider Kpler), the
# estimates from the IMF PortWatch team. Every published derivative
# carries this string plus the transformation/license note below.
PORTWATCH_ATTRIBUTION = ("Sources: Kpler; UN Global Platform; "
                         "IMF PortWatch (portwatch.imf.org)")
PORTWATCH_SOURCE_URL = "https://portwatch.imf.org"
IMF_TERMS_URL = "https://www.imf.org/en/about/copyright-and-terms"
PORTWATCH_LICENSE_NOTE = (
    "Derived aggregates transformed from IMF PortWatch daily data "
    "(monthly/yearly aggregation and derived indicators). The current "
    "tree of this repository publishes derivatives only; however, an "
    "earlier raw daily snapshot (2026-12-23) remains in the git "
    "history prior to commit f0fde83 and has not yet been purged by "
    "a history rewrite. Reuse is subject to IMF terms ("
    + IMF_TERMS_URL + "); commercial redistribution requires prior "
    "permission via copyright@imf.org. No CC BY licence is claimed "
    "over IMF data.")

# Official aggregates published by the General Authority for Ports and
# Customs via SANA (periodic totals, no API). Reference check only.
# Source study: agent-team syrian-ports/ais-sources.md (2026-12-23).
# Every item's AIS numerator window is frozen to the official total's
# own period. An open-ended window ("2025-01 onwards") would keep
# growing the numerator against a fixed denominator after 2026, so a
# 2027 refresh would publish coverage for a period the official total
# never covered. "exact" is separate from having a window: the
# two-year totals have a frozen comparison window but no exact
# official bounds, so their coverage stays radically rounded.
_TWO_YEARS_MONTHS = [f"{y}-{m:02d}" for y in (2025, 2026)
                     for m in range(1, 13)]
OFFICIAL = [
    {"id": "h1_2026_lat_tart", "label": "اللاذقية وطرطوس — النصف الأول 2026",
     "ports": ["port26", "port2227"],
     "months": [f"2026-{m:02d}" for m in range(1, 7)], "exact": True,
     "official": 945, "unit": "سفينة", "period_note": "فترة مطابقة تماماً"},
    {"id": "two_years_lat_tart",
     "label": "اللاذقية وطرطوس — سنتان حتى كانون الأول 2026",
     "ports": ["port26", "port2227"], "months": _TWO_YEARS_MONTHS,
     "exact": False,
     "official": 2918, "unit": "سفينة",
     "period_note": "الرسمي «سنتان» بلا حدود دقيقة؛ المقارنة 2025-01 حتى 2026-12، تقريبية"},
    {"id": "two_years_baniyas",
     "label": "بانياس — ناقلات سنتان (310 استيراد + 71 تصدير)",
     "ports": ["port2228"], "months": _TWO_YEARS_MONTHS, "exact": False,
     "official": 381, "unit": "ناقلة",
     # Like-for-like: the official unit is tankers, so the AIS numerator
     # must be tanker calls only (monthly key "tanker"), never all types.
     "visible_field": "tanker",
     "period_note": "نفس فترة السنتين التقريبية؛ بانياس أشد نقصاً (AIS مطفأ)"},
]


def norm_date(v):
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000, timezone.utc).date().isoformat()
    return str(v)[:10]


# PortWatch is an ArcGIS Online FeatureServer. Its
# 6,000-request-units/minute quota applies to the whole IMF
# organisation, not to this layer or to us: Esri weights a query at
# 1 request unit (attribute-only), 2 (geometry+attribute) or 3
# (aggregation/statistics) -- fields and rows returned do not enter
# the weight. Three weekly runs died on 429 (2026-12-28, then
# 2026-12-29 after the retry fix #20 at 8,160 org units/minute, then
# after the lean-fields/small-pages fix #21 at 13,013): our entire
# fetch was 18 attribute-only pages ~= 18 units, three orders of
# magnitude under the org total, and the same request reported
# wildly different unit counts per attempt (6,326-13,013) because
# the number is the org's last minute, mostly other consumers.
# Shrinking fields or pages therefore cannot fix this; only fewer
# requests reduce our exposure to a saturated org:
# - incremental window: only the last INCREMENTAL_WINDOW_DAYS days
#   before the published date_max are fetched and merged over the
#   published monthly derivatives (merge_summary); older history is
#   carried from the published aggregates, so a PortWatch revision
#   older than the window is picked up only by a `--full` audit;
# - one request per port: maxRecordCountFactor=5 lifts the page cap
#   to 5,000 rows (PortWatch FAQ), covering the ~830-row window --
#   and even the full ~2,900-row history -- in a single page;
# - returnGeometry=false: attribute-only, 1 unit (geometry would
#   make it 2). cacheHint was considered and rejected: it needs the
#   layer to declare supportsQueryWithCacheHint (unverified here)
#   and a cache entry only exists after a first success, which the
#   weekly post-update fetch by definition does not have;
# - requests paced REQUEST_INTERVAL apart; transient failures
#   (429 quota, 5xx, network) retried with a sparse backoff
#   respecting the server's 60-second hint, capped at 600s:
#   10 attempts, delays 65/65/130/260/520/600/600/600/600
#   (~57 min worst case for one request). The org total swung
#   6,326-13,013 units/minute between attempts, i.e. the load
#   fluctuates and headroom windows open; a 10-minute ladder
#   (the pre-2026-12-29 cap) gave up inside one saturation
#   episode, so the single weekly run now waits sparsely --
#   each probe is 1 unit, negligible against the org quota --
#   inside the workflow's 120-minute timeout. Timing is the
#   other lever: the schedule moved Monday 04:23 UTC (before
#   PortWatch's Tuesday 09:00 ET update, so stale by design)
#   to Wednesday 04:23 UTC, ~14h after the update, US night /
#   pre-dawn Europe, avoiding the post-update consumer rush.
#   No dispatch is fired blind on update day and force is never
#   used for quota. If the org stays saturated through the
#   whole window the failure stays loud (alert issue, nothing
#   published); no client-side change can guarantee success
#   against other consumers' saturation -- this minimises the
#   requests that must each find headroom (18 -> 3) and gives
#   them an off-peak hour to find it in.
# Server-side aggregation (monthly statistics queries) was rejected:
# at 3 units/query it costs MORE quota than attribute rows, and it
# would blind the daily validation (gaps, duplicates, negative
# days, type-sum per day) for no change in published aggregates.
# The window is 800 days so every daily-grain derivative stays
# exact from the window alone even if date_max advances weeks:
# yoy_same_period needs prev-year Jan 1 (up to ~731 days before a
# late-December date_max), derived 13-week prev needs end-454, and
# tanker regularity needs 365. merge_summary refuses loudly if the
# window somehow does not cover those.
FETCH_ATTEMPTS = 10
PAGE_SIZE = 5000
REQUEST_INTERVAL = 15
INCREMENTAL_WINDOW_DAYS = 800
_TRANSIENT_CODES = {429, 500, 502, 503, 504}


def _retry_delay(err, attempt):
    """Seconds to wait before the next attempt (attempt is 1-based)."""
    hint = None
    if isinstance(err, dict):
        m = re.search(r"[Rr]etry after (\d+)",
                      " ".join(str(x) for x in err.get("details", [])))
        if m:
            hint = int(m.group(1))
    base = max(65, hint + 5) if hint else 65
    return min(600, base * (2 ** max(0, attempt - 2)))


def _portwatch_query(params, sleep=time.sleep):
    url = BASE + "?" + urllib.parse.urlencode(params)
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        err = None
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                d = json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code not in _TRANSIENT_CODES:
                raise
            err = {"code": e.code, "message": str(e)}
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            err = {"code": None, "message": f"network error: {e}"}
        else:
            if "error" not in d:
                return d
            err = d["error"]
            if err.get("code") not in _TRANSIENT_CODES:
                raise RuntimeError(f"PortWatch error: {err}")
        if attempt == FETCH_ATTEMPTS:
            raise RuntimeError(
                f"PortWatch unavailable after {FETCH_ATTEMPTS} attempts "
                f"(transient error persisted): {err}")
        delay = _retry_delay(err, attempt)
        print(f"PortWatch transient error (attempt {attempt}/"
              f"{FETCH_ATTEMPTS}): {err}; retrying in {delay}s",
              file=sys.stderr)
        sleep(delay)


def incremental_since(date_max):
    """First day of the incremental window for a published date_max:
    INCREMENTAL_WINDOW_DAYS before it, snapped to the month start so
    every month in the window is fetched whole and can replace the
    published monthly aggregate for that month."""
    from datetime import timedelta
    start = date.fromisoformat(date_max) - timedelta(
        days=INCREMENTAL_WINDOW_DAYS)
    return start.replace(day=1).isoformat()


def fetch(sleep=time.sleep, since=None):
    """Daily rows per port, one request per port in the normal case.

    since=None fetches full history; since='YYYY-MM-DD' fetches only
    date >= since (the incremental window). Either way a port's rows
    fit one 5,000-row page (window ~830, full history ~2,900), so
    the whole fetch is 3 attribute-only requests ~= 3 request units
    against the org-wide 6,000/minute quota. Pagination remains as
    the exceededTransferLimit safety net, never the normal path.
    """
    rows = []
    first = True
    for pid in PORTS:
        offset = 0
        while True:
            if not first:
                # Pace successive requests (see the quota note
                # above). Retries inside _portwatch_query already
                # wait >=65s; this gap is between distinct
                # pages/ports.
                sleep(REQUEST_INTERVAL)
            first = False
            where = f"portid='{pid}'"
            if since:
                where += f" AND date >= TIMESTAMP '{since} 00:00:00'"
            # returnGeometry=false: geometry is never used, and the
            # default (true) repeats each port's point on every
            # daily row and doubles the query weight (2 units).
            # maxRecordCountFactor=5 is the PortWatch-documented way
            # to lift the 1,000-row page cap to 5,000.
            d = _portwatch_query(
                {"where": where, "outFields": FIELDS,
                 "f": "json", "returnGeometry": "false",
                 "maxRecordCountFactor": 5,
                 "orderByFields": "date ASC",
                 "resultRecordCount": PAGE_SIZE,
                 "resultOffset": offset}, sleep=sleep)
            feats = [f["attributes"] for f in d.get("features", [])]
            rows += feats
            # exceededTransferLimit is authoritative when present: a
            # server-side page cap below PAGE_SIZE must not truncate
            # the series (validation would catch the gaps, but only
            # by failing the whole refresh).
            if not feats or (len(feats) < PAGE_SIZE
                             and not d.get("exceededTransferLimit")):
                break
            offset += len(feats)
    return rows


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate_rows(rows, today=None):
    """Return list of problems; empty means the fetch is publishable.

    Strict on purpose (audit 2026-12-23): every numeric field must be
    present, a real finite number and non-negative -- a missing field used
    to read as 0, import/export were never checked, and NaN slipped past
    every comparison (NaN < 0 and |NaN| > 0.5 are both False). All ports
    must span the identical date range, so one lagging port cannot hide
    behind the others' progress, and no date may lie in the future.
    """
    problems = []
    if not rows:
        return ["no rows returned"]
    if today is None:
        today = datetime.now(timezone.utc).date()
    seen = set()
    per_port = defaultdict(list)
    for r in rows:
        pid = r.get("portid")
        if pid not in PORTS:
            problems.append(f"unknown portid {pid!r}")
            continue
        try:
            d = date.fromisoformat(norm_date(r.get("date"))).isoformat()
        except (TypeError, ValueError):
            problems.append(f"bad date {r.get('date')!r} for {pid}")
            continue
        if (pid, d) in seen:
            problems.append(f"duplicate {pid} {d}")
        seen.add((pid, d))
        per_port[pid].append(d)
        for f in NUMERIC_FIELDS:
            if f not in r or r[f] is None:
                problems.append(f"missing {f} at {pid} {d}")
            elif not _is_number(r[f]):
                problems.append(f"non-numeric {f}={r[f]!r} at {pid} {d}")
            elif not math.isfinite(r[f]):
                problems.append(f"non-finite {f}={r[f]!r} at {pid} {d}")
            elif r[f] < 0:
                problems.append(f"negative {f}={r[f]} at {pid} {d}")
        pc, types = r.get("portcalls"), [r.get(f) for f in TYPE_FIELDS]
        if _is_number(pc) and math.isfinite(pc) and \
                all(_is_number(t) and math.isfinite(t) for t in types):
            type_sum = sum(types)
            if abs(type_sum - pc) > 0.5:
                problems.append(
                    f"type sum {type_sum} != portcalls {pc} at {pid} {d}")
    ranges = {}
    for pid in PORTS:
        days = sorted(per_port.get(pid, []))
        if not days:
            problems.append(f"no rows for {pid}")
            continue
        ranges[pid] = (days[0], days[-1])
        cur, end = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
        if len(days) != (end - cur).days + 1:
            problems.append(f"date gaps for {pid}: {len(days)} rows "
                            f"{days[0]}..{days[-1]}")
    if len(set(ranges.values())) > 1:
        problems.append(f"port date ranges differ (lagging port?): {ranges}")
    if ranges:
        date_max = max(end for _, end in ranges.values())
        if date.fromisoformat(date_max) > today:
            problems.append(f"date_max {date_max} is in the future "
                            f"(today {today.isoformat()})")
    return problems


def monthly_aggregates(rows):
    """Monthly derivative aggregates (the finest grain published)."""
    monthly_map = {}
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
    return [monthly_map[k] for k in
            sorted(monthly_map, key=lambda k: (k[1], k[0]))]


def summarize(rows, stamp, sha, unctad=None):
    yearly = defaultdict(lambda: defaultdict(float))
    for r in rows:
        yearly[r["portid"]][norm_date(r["date"])[:4]] += r.get("portcalls") or 0
    monthly = monthly_aggregates(rows)
    dates = sorted({norm_date(r["date"]) for r in rows})
    summary = {"attribution": PORTWATCH_ATTRIBUTION,
               "license": PORTWATCH_LICENSE_NOTE,
               "source_url": PORTWATCH_SOURCE_URL,
               "terms_url": IMF_TERMS_URL,
               "raw_redistributed_in_current_tree": False,
               "raw_present_in_git_history": True,
               "rows_fingerprint": rows_fingerprint(rows),
               "fetched_at": stamp, "raw_sha256": sha, "rows": len(rows),
               "date_min": dates[0], "date_max": dates[-1],
               "total_portcalls": sum(r.get("portcalls") or 0 for r in rows),
               "yearly_portcalls": {PORTS[k]: dict(sorted(v.items()))
                                    for k, v in yearly.items()},
               "monthly": monthly}
    summary["official_audit"] = official_audit(monthly)
    summary["ais_coverage_by_year"] = ais_coverage_by_year(
        monthly, dates[-1])
    summary["derived"] = derived_indicators(rows)
    summary["yoy_same_period"] = yoy_same_period(rows)
    if unctad:
        summary["unctad"] = unctad
    return summary


def merge_summary(old, rows, stamp, sha, unctad=None):
    """Summary from an incremental window merged over the published
    monthly derivatives. `rows` is the fetched window (whole months,
    from incremental_since(old date_max)); months inside the window
    replace the published aggregates, older months are carried
    unchanged -- so published history cannot move except by a
    PortWatch revision inside the window, and the shrink/freshness
    guards in publish() still compare the merged totals. Daily-grain
    derivatives (derived, yoy) are computed from the window rows,
    which the 800-day window covers exactly; if it somehow does not
    (date_max jumped implausibly), this refuses loudly instead of
    publishing a truncated derivative. The one figure a window
    cannot see is a last-visible-tanker date older than the window:
    it is carried from the published summary, never reset to None.
    """
    from datetime import timedelta
    dates = sorted({norm_date(r["date"]) for r in rows})
    date_max = dates[-1]
    window_start = dates[0]
    # Coverage proof for the daily-grain derivatives.
    prev_jan1 = f"{int(date_max[:4]) - 1}-01-01"
    if window_start > prev_jan1:
        raise SystemExit(
            f"incremental window starts {window_start}, after "
            f"{prev_jan1}: yoy_same_period would be truncated; "
            "run --full instead")
    if date.fromisoformat(window_start) > \
            date.fromisoformat(date_max) - timedelta(days=454):
        raise SystemExit(
            "incremental window too short for the 13-week YoY "
            "derivative; run --full instead")
    first_month = window_start[:7]
    if window_start[8:] != "01":
        raise SystemExit(
            f"incremental window must start on a month boundary, "
            f"got {window_start}")
    new_monthly = monthly_aggregates(rows)
    # A revision inside the window is legitimate PortWatch behaviour,
    # but never silent: name every already-published month whose
    # aggregate moves.
    old_by_key = {(m["portid"], m["month"]): m for m in old["monthly"]}
    for m in new_monthly:
        prev = old_by_key.get((m["portid"], m["month"]))
        if prev and m["month"] < old["date_max"][:7] and \
                any(m[k] != prev[k] for k in
                    ("days", "portcalls", "tanker", "container",
                     "dry_bulk", "general_cargo", "roro",
                     "import_est", "export_est")):
            print(f"REVISION {m['portid']} {m['month']}: portcalls "
                  f"{prev['portcalls']} -> {m['portcalls']}, days "
                  f"{prev['days']} -> {m['days']} (inside "
                  "incremental window)", file=sys.stderr)
    kept = [m for m in old["monthly"] if m["month"] < first_month]
    replaced_days = sum(m["days"] for m in old["monthly"]
                        if m["month"] >= first_month)
    monthly = sorted(kept + new_monthly,
                     key=lambda m: (m["month"], m["portid"]))
    yearly = defaultdict(lambda: defaultdict(float))
    for m in monthly:
        yearly[m["portid"]][m["month"][:4]] += m["portcalls"]
    derived = derived_indicators(rows)
    for pid, block in derived["ports"].items():
        old_block = (old.get("derived") or {}).get("ports", {}).get(pid)
        if old_block and old_block.get("tanker_last_visible_date") and (
                not block["tanker_last_visible_date"]
                or old_block["tanker_last_visible_date"]
                > block["tanker_last_visible_date"]):
            # Only reachable when the published last-visible date is
            # outside (before) the window: carry it, recompute the
            # open gap against the new date_max. A tanker day inside
            # the window always wins because it is later.
            if old_block["tanker_last_visible_date"] < window_start:
                last = old_block["tanker_last_visible_date"]
                gap = (date.fromisoformat(date_max)
                       - date.fromisoformat(last)).days
                block["tanker_last_visible_date"] = last
                block["tanker_days_since_last_visible"] = gap
                block["tanker_open_gap_days"] = gap
    # Fingerprint basis changes with the incremental fetch: the full
    # daily history is no longer re-fetched, so the fingerprint
    # covers the merged monthly derivatives plus the window rows.
    # publish() already treats a basis change with identical
    # aggregates as a one-time republish (never a freshness reset).
    fingerprint = hashlib.sha256(json.dumps(
        {"monthly": monthly,
         "window_rows_fingerprint": rows_fingerprint(rows)},
        ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    summary = {"attribution": PORTWATCH_ATTRIBUTION,
               "license": PORTWATCH_LICENSE_NOTE,
               "source_url": PORTWATCH_SOURCE_URL,
               "terms_url": IMF_TERMS_URL,
               "raw_redistributed_in_current_tree": False,
               "raw_present_in_git_history": True,
               "rows_fingerprint": fingerprint,
               "fetched_at": stamp, "raw_sha256": sha,
               "rows": old["rows"] - replaced_days + len(rows),
               "date_min": old["date_min"], "date_max": date_max,
               "total_portcalls": sum(m["portcalls"] for m in monthly),
               "yearly_portcalls": {PORTS[k]: dict(sorted(v.items()))
                                    for k, v in yearly.items()},
               "monthly": monthly,
               "fetch_window": {"since": window_start,
                                "rows_fetched": len(rows),
                                "requests": len(PORTS),
                                "basis": "incremental window merged "
                                         "over published monthly "
                                         "derivatives; older "
                                         "history carried, "
                                         "revisions older than the "
                                         "window need --full"}}
    summary["official_audit"] = official_audit(monthly)
    summary["ais_coverage_by_year"] = ais_coverage_by_year(
        monthly, date_max)
    summary["derived"] = derived
    summary["yoy_same_period"] = yoy_same_period(rows)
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


def _unctad_series_problems(name, series):
    problems = []
    if not isinstance(series, list) or not series:
        return [f"{name}: empty series"]
    quarters = []
    for row in series:
        if not isinstance(row, dict):
            problems.append(f"{name}: non-dict row")
            continue
        q = row.get("quarter")
        if not _QUARTER_RE.match(str(q or "")):
            problems.append(f"{name}: bad quarter {q!r}")
        quarters.append(q)
        idx = row.get("index")
        if isinstance(idx, bool) or not isinstance(idx, (int, float)) \
                or not math.isfinite(idx) or idx <= 0:
            problems.append(f"{name}: bad index {idx!r} at {q}")
        for k in ("yoy_pct", "qoq_pct"):
            v = row.get(k)
            if v is not None and (isinstance(v, bool)
                                  or not isinstance(v, (int, float))
                                  or not math.isfinite(v)):
                problems.append(f"{name}: bad {k} {v!r} at {q}")
        rank = row.get("rank")
        if rank is not None and (isinstance(rank, bool)
                                 or not isinstance(rank, int)
                                 or rank < 1):
            problems.append(f"{name}: bad rank {rank!r} at {q}")
    if quarters != sorted(set(quarters)):
        problems.append(f"{name}: quarters not sorted/unique "
                        "(duplicate or out-of-order quarter)")
    return problems


def validate_unctad_data(data):
    """Problems with a UNCTAD data block; empty means publishable.

    Fail-closed (2027-01-02): both port codes must be present --
    a missing SYTTS used to reach render and KeyError the whole
    weekly publish, PortWatch included. Duplicate quarters and
    non-finite/non-positive index values are refused here, at fetch
    or snapshot load, so publish() can fall back to the snapshot or
    to no UNCTAD section instead of crashing or printing nonsense.
    """
    if not isinstance(data, dict):
        return ["unctad data is not a dict"]
    problems = _unctad_series_problems("lsci_syria",
                                       data.get("lsci_syria"))
    plsci = data.get("plsci")
    if not isinstance(plsci, dict) or set(plsci) != set(UNCTAD_PORTS):
        got = sorted(plsci) if isinstance(plsci, dict) else plsci
        problems.append(f"plsci codes {got} != {sorted(UNCTAD_PORTS)} "
                        "(both SYLTK and SYTTS are required)")
        plsci = plsci if isinstance(plsci, dict) else {}
    for code in UNCTAD_PORTS:
        if code in plsci:
            problems += _unctad_series_problems(f"plsci[{code}]",
                                                plsci[code])
    lsci = data.get("lsci_syria") or []
    if isinstance(lsci, list) and 0 < len(lsci) < 80:
        problems.append(f"lsci_syria too short: {len(lsci)}")
    ltk = plsci.get("SYLTK") or []
    if isinstance(ltk, list) and 0 < len(ltk) < 80:
        problems.append(f"plsci[SYLTK] too short: {len(ltk)}")
    return problems


def _walk_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k).lower()
            yield from _walk_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_keys(v)


def unctad_block_problems(block):
    """Scope/licence/forbidden-key check on summary["unctad"]."""
    if not isinstance(block, dict):
        return ["unctad block is not a dict"]
    problems = []
    if block.get("scope") != UNCTAD_SCOPE:
        problems.append(f"unctad scope {block.get('scope')!r} != "
                        f"{UNCTAD_SCOPE!r}")
    if block.get("license_url") != UNCTAD_LICENSE_URL:
        problems.append("unctad license_url is not CC BY 3.0 IGO")
    for marker in ("United Nations Trade and Development Data Hub",
                   "CC BY 3.0 IGO", "derived/transformed"):
        if marker not in str(block.get("attribution") or ""):
            problems.append(f"unctad attribution missing {marker!r}")
    bad = UNCTAD_FORBIDDEN_KEYS & set(_walk_keys(block))
    if bad:
        problems.append("unctad forbidden (volume/tanker/raw/AIS) "
                        f"keys: {sorted(bad)}")
    problems += validate_unctad_data(block.get("data"))
    return problems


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
        if r.get("Port_Code") in UNCTAD_PORTS and r.get("M6047_Value"):
            plsci.setdefault(r["Port_Code"], []).append(
                {"quarter": _qkey(r["Quarter_Label"]),
                 "index": float(r["M6047_Value"])})
    for v in plsci.values():
        v.sort(key=lambda x: x["quarter"])
    lsci.sort(key=lambda x: x["quarter"])
    data = {"lsci_syria": lsci, "plsci": plsci}
    problems = validate_unctad_data(data)
    if problems:
        raise RuntimeError("UNCTAD series refused: "
                           + "; ".join(problems))
    return data


def read_raw_payload(path):
    """Payload bytes of a raw snapshot: plain .json as-is, legacy
    .json.gz decompressed. The payload (not the container) is what
    raw_sha256 fingerprints, so both forms fingerprint identically."""
    data = Path(path).read_bytes()
    return gzip.decompress(data) if str(path).endswith(".gz") else data


def _latest_snapshot(pattern):
    raws = list((ROOT / "data/raw").glob(pattern))
    if not raws:
        return None
    # Latest date wins; for the same date the plain .json beats a legacy
    # .json.gz twin (plain sort would pick the .gz, which sorts later).
    return max(raws, key=lambda p: (p.name.removesuffix(".gz"),
                                    p.name.endswith(".json")))


def latest_unctad_raw():
    return _latest_snapshot("unctad_lsci_plsci_*.json*")


def load_unctad_snapshot():
    raw = latest_unctad_raw()
    if not raw:
        return None, None
    return json.loads(read_raw_payload(raw)), raw.name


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
        imp_tonnes = sum(r.get("import") or 0 for r in yr)
        exp_tonnes = sum(r.get("export") or 0 for r in yr)
        def window(a, b):
            return sum(r.get("portcalls") or 0 for r in prows
                       if a <= date.fromisoformat(norm_date(r["date"])) <= b)
        cur13 = window(end - timedelta(days=90), end)
        prev13 = window(end - timedelta(days=90 + 364), end - timedelta(days=364))
        tanker_days = sorted(date.fromisoformat(norm_date(r["date"]))
                             for r in prows if (r.get("portcalls_tanker") or 0) > 0)
        recent_tanker = [d for d in tanker_days if d > end - timedelta(days=365)]
        gaps = [(b - a).days for a, b in zip(recent_tanker, recent_tanker[1:])]
        # Right-censoring honesty (methodology audit 2026-12-23): a
        # median of closed gaps alone hides a long open gap. Latakia
        # showed "7 days, median gap 3.5" while its last visible
        # tanker was 302 days before as_of. Always publish the last
        # visible tanker date and the open gap alongside any median.
        last_tanker = tanker_days[-1] if tanker_days else None
        days_since_tanker = (end - last_tanker).days if last_tanker else None
        # True median: average of the two middle gaps for an even count
        # (e.g. [2,3,3,4,6,42] -> 3.5, not the upper median 4).
        if gaps:
            gs = sorted(gaps)
            mid = len(gs) // 2
            median_gap = gs[mid] if len(gs) % 2 else (gs[mid - 1] + gs[mid]) / 2
        else:
            median_gap = None
        out["ports"][pid] = {
            "name": PORTS[pid], "year": latest_year, "calls": calls,
            "type_shares_pct": shares,
            "est_tonnes_per_call": round(tonnes / calls) if calls else None,
            "est_import_tonnes_per_call": (round(imp_tonnes / calls)
                                           if calls else None),
            "est_export_tonnes_per_call": (round(exp_tonnes / calls)
                                           if calls else None),
            "est_tonnes_total": round(tonnes),
            "calls_13w": cur13, "calls_13w_prev_year": prev13,
            "calls_13w_start": (end - timedelta(days=90)).isoformat(),
            "calls_13w_end": end.isoformat(),
            "calls_13w_prev_start": (end - timedelta(days=90 + 364)).isoformat(),
            "calls_13w_prev_end": (end - timedelta(days=364)).isoformat(),
            "calls_13w_yoy_pct": (round(100 * (cur13 / prev13 - 1), 1)
                                  if prev13 else None),
            "tanker_call_days_12m": len(recent_tanker),
            "tanker_median_gap_days_12m": median_gap,
            "tanker_gap_count_12m": len(gaps),
            "tanker_longest_closed_gap_days_12m": max(gaps) if gaps else None,
            "tanker_last_visible_date": (last_tanker.isoformat()
                                         if last_tanker else None),
            "tanker_days_since_last_visible": days_since_tanker,
            "tanker_open_gap_days": days_since_tanker}
    tot_cur = sum(v["calls_13w"] for v in out["ports"].values())
    tot_prev = sum(v["calls_13w_prev_year"] for v in out["ports"].values())
    out["coast_13w"] = {"calls": tot_cur, "prev_year": tot_prev,
                        "start": (end - timedelta(days=90)).isoformat(),
                        "end": end.isoformat(),
                        "prev_start": (end - timedelta(days=90 + 364)).isoformat(),
                        "prev_end": (end - timedelta(days=364)).isoformat(),
                        "yoy_pct": round(100 * (tot_cur / tot_prev - 1), 1)
                        if tot_prev else None}
    return out


def official_audit(monthly):
    """Coverage of AIS-visible calls vs published official aggregates.

    Like-for-like units: an item whose official unit is tankers
    (``visible_field == "tanker"``, Baniyas) counts only AIS-visible
    tanker calls in the numerator. Summing all vessel types there
    compared tankers to everything and overstated Baniyas coverage.
    """
    out = []
    for item in OFFICIAL:
        months = item["months"]
        field = item.get("visible_field", "portcalls")

        def _sum(f):
            # Frozen window only: months after the official period
            # (e.g. 2027 rows in a later refresh) never enter.
            return sum(
                r[f] for r in monthly
                if r["portid"] in item["ports"]
                and r["month"] in (months or []))

        visible = _sum(field)
        all_types = _sum("portcalls")
        note = item["period_note"]
        if field != "portcalls":
            note += (f" — مقارنة متماثلة {item['unit']}/{item['unit']}: "
                     f"البسط {item['unit']} مرئية بـAIS فقط؛ نداءات كل "
                     f"الأنواع المرئية ({int(round(all_types))}) لا تدخل "
                     f"البسط لأنها ليست {item['unit']}")
        exact = bool(item.get("exact", months is not None))
        raw_pct = (100 * visible / item["official"]
                   if item["official"] else None)
        # An official total whose period has no exact bounds ("two
        # years") cannot support a tenth-of-a-point coverage figure:
        # publish only a radical rounding (nearest ten points, "about
        # seven tenths"), never the precise-looking ratio. The
        # numerator and denominator themselves stay published.
        if raw_pct is None:
            coverage_pct, coverage_display = None, "—"
        elif exact or raw_pct == 0:
            coverage_pct = round(raw_pct, 1)
            coverage_display = f"{coverage_pct:.1f}%"
        else:
            coverage_pct = float(round(raw_pct / 10) * 10)
            _tenths = ["صفر", "عُشر", "عُشرين", "ثلاثة أعشار",
                       "أربعة أعشار", "النصف", "ستة أعشار",
                       "سبعة أعشار", "ثمانية أعشار", "تسعة أعشار",
                       "الكل"][int(coverage_pct // 10)]
            coverage_display = (f"نحو {_tenths} "
                                f"(≈{coverage_pct:.0f}% تقريباً؛ فترة "
                                "رسمية بلا حدود دقيقة)")
        out.append({**{k: item[k] for k in
                       ("id", "label", "official", "unit")},
                    "period_note": note,
                    "period_exact": exact,
                    "ais_visible": visible,
                    "ais_visible_field": field,
                    "ais_visible_all_types": all_types,
                    "coverage_pct": coverage_pct,
                    "coverage_pct_is_approx": bool(
                        raw_pct and not exact),
                    "coverage_display_ar": coverage_display,
                    "numerator_unit_ar": (
                        "ناقلة مرئية بـAIS" if field == "tanker"
                        else "نداء AIS مرئي"),
                    "denominator_unit_ar": (
                        f"{item['unit']} في الرقم الرسمي (تعريف الوحدة "
                        "الرسمية غير موثّق في المصدر المنشور؛ قد لا "
                        "تطابق نداء AIS واحداً لواحد)"),
                    "per_port_denominator_ar": (
                        "لا مقام رسمي لكل ميناء على حدة في البيانات "
                        "المتاحة، فلا نعرف توزيع الفجوة بين الميناءين"
                        if len(item["ports"]) > 1 else ""),
                    "gap": item["official"] - visible})
    return out


def ais_coverage_by_year(monthly, date_max=None, official_items=None):
    """Year-by-year AIS-visible index, and coverage only where honest.

    Coverage is AIS-visible / official for the SAME scope and period.
    The official aggregates available to this project are a half-year
    (H1 2026, exact), an imprecise two-year total, and a two-year
    Baniyas tanker total -- none is a calendar-year denominator for
    Latakia+Tartus, so no calendar-year coverage percentage can be
    computed from the available data, for any year. Inventing one by
    splitting the two-year total, or by applying the H1-2026 ratio to
    other years, would fabricate precision: coverage itself is what
    changed (the 2025 jump is partly ships switching AIS back on /
    entering capture, not only new ships, in unknown proportions).

    What IS published per year: the AIS-visible count (coast, and
    Latakia+Tartus -- the scope of the official denominator), an
    index of the visible count (2024 = 100, the last pre-jump year),
    and the visible year-on-year change. ``coverage_pct`` stays
    ``None`` with an explicit status until an official aggregate
    covering exactly Jan-Dec of a year for Latakia+Tartus is added to
    OFFICIAL, at which point it is computed here automatically.
    """
    if official_items is None:
        official_items = OFFICIAL
    years = sorted({r["month"][:4] for r in monthly})
    if not years:
        return {"years": []}
    latest = years[-1]
    partial_latest = bool(date_max) and date_max[5:] != "12-31"

    def _visible(year, ports):
        return sum(r["portcalls"] for r in monthly
                   if r["month"][:4] == year and r["portid"] in ports)

    # Exact calendar-year official denominators only: an item whose
    # months are precisely Jan..Dec of one year, Latakia+Tartus scope,
    # all vessel types. Half-year / multi-year / tanker-only items
    # deliberately do not qualify.
    official_by_year = {}
    for item in official_items:
        months = item.get("months")
        if not months or len(months) != 12:
            continue
        year = months[0][:4]
        if sorted(months) != [f"{year}-{m:02d}" for m in range(1, 13)]:
            continue
        if set(item.get("ports") or []) != {"port26", "port2227"}:
            continue
        if item.get("visible_field", "portcalls") != "portcalls":
            continue
        official_by_year[year] = item["official"]

    base_year = "2024" if "2024" in years else years[0]
    base_visible = _visible(base_year, ("port26", "port2227"))
    rows = []
    prev_visible = None
    for year in years:
        lt = _visible(year, ("port26", "port2227"))
        coast = _visible(year, tuple(PORTS))
        partial = year == latest and partial_latest
        official = official_by_year.get(year)
        if official:
            coverage = round(100 * lt / official, 1)
            status = "مقام رسمي لسنة كاملة مطابقة"
        elif year == latest:
            coverage = None
            status = ("لا مقام رسمي لهذه السنة كاملة — المتاح فترة "
                      "جزئية فقط (انظر فترات المقارنة)، فلا تُحسب "
                      "تغطية سنوية ولا تُقدَّر")
        else:
            coverage = None
            status = ("لا مقام رسمي لهذه السنة وحدها في البيانات "
                      "المتاحة — لا تُحسب تغطية سنوية ولا تُقدَّر")
        rows.append({
            "year": year,
            "partial": partial,
            "ais_visible_coast": coast,
            "ais_visible_latakia_tartus": lt,
            "ais_visible_banias": coast - lt,
            "index_latakia_tartus_base100": (
                round(100 * lt / base_visible, 1) if base_visible
                else None),
            # A partial latest year is never compared with a full
            # previous year here; the same-period comparison lives in
            # yoy_same_period.
            "yoy_visible_latakia_tartus_pct": (
                round(100 * (lt / prev_visible - 1), 1)
                if prev_visible and not partial else None),
            "official_latakia_tartus": official,
            "coverage_pct": coverage,
            "coverage_status_ar": status,
        })
        prev_visible = lt

    out = {
        "scope_ar": ("المؤشر للاذقية وطرطوس معاً (نطاق المقام الرسمي "
                     "المتاح)؛ بانياس منفصل لأن ناقلاته غير مرئية "
                     "أصلاً (تغطيته في فترة السنتين في official_audit)"),
        "index_base_year": base_year,
        "definition_ar": ("التغطية = المرئي بـAIS ÷ الرسمي، للنطاق "
                          "والفترة نفسيهما تماماً. المؤشر = مرئي "
                          "اللاذقية وطرطوس في السنة ÷ مرئيهما في "
                          f"{base_year} × 100؛ مؤشر ظهور في الإشارة، "
                          "لا مؤشر حركة فعلية."),
        "warning_ar": ("قفزة 2025 جزئياً سفن عادت تشغّل إشارة AIS أو "
                       "دخلت نطاق الالتقاط، لا سفن جديدة كلها؛ "
                       "ونسبة كلٍّ منهما غير معروفة من البيانات "
                       "المتاحة. لذلك لا تُقرأ القفزة نمواً فعلياً، "
                       "ولا تُحسب تغطية لكل سنة بلا مقام رسمي "
                       "لسنتها."),
        "years": rows,
    }
    # Decomposition of the 2024->2025 jump, while both years exist:
    # how much of the coast increase each port accounts for.
    by_year = {r["year"]: r for r in rows}
    if "2024" in by_year and "2025" in by_year:
        change = {}
        for pid, name in PORTS.items():
            change[name] = (_visible("2025", (pid,))
                            - _visible("2024", (pid,)))
        coast_change = (by_year["2025"]["ais_visible_coast"]
                        - by_year["2024"]["ais_visible_coast"])
        monthly_coast = {}
        for r in monthly:
            if r["month"].startswith("2025-"):
                monthly_coast[r["month"]] = (
                    monthly_coast.get(r["month"], 0) + r["portcalls"])
        out["jump_2024_2025"] = {
            "coast_from": by_year["2024"]["ais_visible_coast"],
            "coast_to": by_year["2025"]["ais_visible_coast"],
            "coast_change": coast_change,
            "coast_change_pct": round(
                100 * (by_year["2025"]["ais_visible_coast"]
                       / by_year["2024"]["ais_visible_coast"] - 1), 1),
            "latakia_tartus_from":
                by_year["2024"]["ais_visible_latakia_tartus"],
            "latakia_tartus_to":
                by_year["2025"]["ais_visible_latakia_tartus"],
            "latakia_tartus_change_pct": round(
                100 * (by_year["2025"]["ais_visible_latakia_tartus"]
                       / by_year["2024"]["ais_visible_latakia_tartus"]
                       - 1), 1),
            "change_by_port": change,
            "tartus_share_of_coast_change_pct": (
                round(100 * change[PORTS["port2227"]] / coast_change, 1)
                if coast_change else None),
            "monthly_coast_2025": dict(sorted(monthly_coast.items())),
        }
    return out


def yoy_same_period(rows):
    """Latest year to date vs the SAME calendar period last year.

    The latest year is usually partial (data to date_max), so comparing
    it with the full previous year is asymmetric. This compares
    Jan 1..date_max with Jan 1..same month-day of the previous year,
    per port and for the coast, keeping the full previous year for
    reference only.
    """
    from datetime import timedelta
    date_max = max(norm_date(r["date"]) for r in rows)
    latest_year = int(date_max[:4])
    prev_year = latest_year - 1
    try:
        prev_cutoff = date(prev_year, int(date_max[5:7]),
                           int(date_max[8:10])).isoformat()
    except ValueError:  # Feb 29 in a leap latest year
        prev_cutoff = f"{prev_year}-02-28"

    def _total(pid, lo, hi):
        return sum(r.get("portcalls") or 0 for r in rows
                   if (pid is None or r["portid"] == pid)
                   and lo <= norm_date(r["date"]) <= hi)

    def _block(pid):
        cur = _total(pid, f"{latest_year}-01-01", date_max)
        prev_same = _total(pid, f"{prev_year}-01-01", prev_cutoff)
        prev_full = _total(pid, f"{prev_year}-01-01", f"{prev_year}-12-31")
        # Decomposition so the headline denominator is re-checkable
        # from the published monthly derivatives: complete months
        # before the cutoff month (verifiable against monthly) plus
        # the cutoff month's partial sum to the cutoff day (the only
        # day-granularity piece). Without this, prev_same_period was
        # an unverifiable asserted number at publication granularity.
        _cm = int(prev_cutoff[5:7])
        if _cm > 1:
            _prev_month_end = date(prev_year, _cm, 1) - timedelta(days=1)
            prev_complete = _total(pid, f"{prev_year}-01-01",
                                   _prev_month_end.isoformat())
            prev_partial = _total(pid, f"{prev_year}-{_cm:02d}-01",
                                  prev_cutoff)
        else:
            prev_complete, prev_partial = 0, prev_same
        return {"latest": cur, "prev_same_period": prev_same,
                "prev_full_year": prev_full,
                "prev_complete_months": prev_complete,
                "prev_cutoff_month_partial": prev_partial,
                "growth_pct": (round(100 * (cur / prev_same - 1), 1)
                               if prev_same else None)}

    return {"latest_year": str(latest_year), "prev_year": str(prev_year),
            "as_of": date_max, "prev_cutoff": prev_cutoff,
            "coast": _block(None),
            "ports": {pid: _block(pid) for pid in PORTS}}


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


def data_age_days(summary, on):
    """How old the newest data day is, relative to date `on`."""
    return (on - date.fromisoformat(summary["date_max"])).days


def is_no_advance(new, old):
    """True when a fetch carries exactly the published PortWatch data:
    same row count, same date range, same total. (publish() additionally
    compares a fingerprint of the rows themselves when the previous raw
    snapshot is readable, and treats a changed UNCTAD payload as an
    advance, so a same-total historical revision is not swallowed.)"""
    if not old:
        return False
    return (new["rows"] == old.get("rows")
            and new["date_min"] == old.get("date_min")
            and new["date_max"] == old.get("date_max")
            and new["total_portcalls"] == old.get("total_portcalls"))


def rows_fingerprint(rows):
    """Order-insensitive fingerprint of the data rows alone (no stamp),
    so two fetches of identical data fingerprint identically.

    Rows are projected onto FIELDS (the fields the indicator reads)
    with dates normalised, so the fingerprint tracks the data, not
    the payload shape: a pre-2026-12-29 raw snapshot carrying the 14
    dropped fields fingerprints the same as a fresh lean fetch of
    the same days. The published fingerprint from before this change
    was computed over the full 24-field rows, so it cannot match the
    first lean fetch even when nothing moved -- publish() treats
    that one transition explicitly (identical aggregates republish
    once with the new fingerprint; stale identical aggregates are
    still refused, never re-stamped as fresh)."""
    fields = FIELDS.split(",")
    canon = sorted(
        ({f: (norm_date(r.get("date")) if f == "date" else r.get(f))
          for f in fields} for r in rows),
        key=lambda r: (str(r.get("portid")), r["date"]))
    return hashlib.sha256(json.dumps(
        canon, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def append_ledger(entry):
    """Append one fetch record to data/raw/ledger.jsonl, idempotently:
    an entry whose raw_sha256 is already recorded is not appended again.
    Returns True if a line was appended."""
    path = ROOT / "data/raw/ledger.jsonl"
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip() and \
                    json.loads(line).get("raw_sha256") == entry["raw_sha256"]:
                return False
    with open(path, "a") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return True


def _db_meta(con, stamp, sha, fingerprint=None):
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    meta = [("fetched_at", stamp), ("raw_sha256", sha),
            ("source", "IMF PortWatch"),
            ("attribution", PORTWATCH_ATTRIBUTION),
            ("license", PORTWATCH_LICENSE_NOTE),
            ("source_url", PORTWATCH_SOURCE_URL),
            ("terms_url", IMF_TERMS_URL),
            ("raw_redistributed_in_current_tree", "false"),
            ("raw_present_in_git_history", "true")]
    if fingerprint:
        meta.append(("rows_fingerprint", fingerprint))
    con.executemany("INSERT INTO meta VALUES (?,?)", meta)


def _db_monthly_and_unctad(con, monthly, unctad):
    """Published-grain tables: monthly derivatives + UNCTAD series.
    These are the only PortWatch-derived tables a checkout without the
    local raw snapshot can (and may) rebuild."""
    con.execute("""CREATE TABLE monthly_derived (
        portid TEXT, month TEXT, days INTEGER, portcalls REAL,
        tanker REAL, container REAL, dry_bulk REAL, general_cargo REAL,
        roro REAL, import_est REAL, export_est REAL,
        PRIMARY KEY(portid, month))""")
    con.executemany(
        "INSERT INTO monthly_derived VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [(m["portid"], m["month"], m["days"], m["portcalls"], m["tanker"],
          m["container"], m["dry_bulk"], m["general_cargo"], m["roro"],
          m["import_est"], m["export_est"]) for m in monthly])
    udata = (unctad or {}).get("data") or {}
    if udata.get("lsci_syria") or udata.get("plsci"):
        con.execute("CREATE TABLE unctad_lsci_syria (quarter TEXT PRIMARY KEY,"
                    " idx REAL, yoy_pct REAL, qoq_pct REAL, rank INTEGER)")
        con.executemany("INSERT INTO unctad_lsci_syria VALUES (?,?,?,?,?)",
                        [(q["quarter"], q["index"], q.get("yoy_pct"),
                          q.get("qoq_pct"), q.get("rank"))
                         for q in udata.get("lsci_syria") or []])
        con.execute("CREATE TABLE unctad_plsci (port_code TEXT, quarter TEXT,"
                    " idx REAL, PRIMARY KEY(port_code,quarter))")
        con.executemany("INSERT INTO unctad_plsci VALUES (?,?,?)",
                        [(code, q["quarter"], q["index"])
                         for code, series in
                         (udata.get("plsci") or {}).items()
                         for q in series or []])


def _finish_db(con, tmp):
    con.commit()
    ok = con.execute("PRAGMA integrity_check").fetchone()[0]
    con.close()
    if ok != "ok":
        tmp.unlink()
        raise RuntimeError(f"DB integrity check failed: {ok}")
    tmp.replace(ROOT / "data/ports.db")


def write_db(rows, stamp, sha, unctad=None, fingerprint=None):
    """Local DB from fetched rows. The daily table mirrors the local
    raw working copy; ports.db is gitignored and never published.
    monthly_derived is the published grain. `fingerprint` overrides
    the meta rows_fingerprint (offline rebuild preserving the
    published one across the 2026-12-29 field-set transition)."""
    tmp = ROOT / "data/ports.db.tmp"
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    cols = FIELDS.split(",")
    con.execute(
        f"CREATE TABLE daily ({','.join(c + ' TEXT' if c == 'portid' else c + ' REAL' for c in cols)}, "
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
    _db_meta(con, stamp, sha, fingerprint or rows_fingerprint(rows))
    _db_monthly_and_unctad(con, monthly_aggregates(rows), unctad)
    _finish_db(con, tmp)


def write_db_from_summary(summary):
    """DB from published derivatives only (no raw rows available)."""
    tmp = ROOT / "data/ports.db.tmp"
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    _db_meta(con, summary["fetched_at"], summary["raw_sha256"],
             summary.get("rows_fingerprint"))
    _db_monthly_and_unctad(con, summary["monthly"], summary.get("unctad"))
    _finish_db(con, tmp)


def sha256_file(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_manifest(summary, raw_name, unctad_raw_name=None):
    """Manifest of PUBLISHED files. The IMF raw daily snapshot is
    deliberately absent from the current tree: it is a local working
    copy (gitignored); a 2026-12-23 snapshot remains in pre-f0fde83
    git history pending a rewrite/purge. Fingerprints stay as
    provenance."""
    files = []
    rels = ["data/raw/ledger.jsonl", "data/raw/SHA256SUMS.txt",
            "data/summary.json", "index.html", "site/index.html"]
    if unctad_raw_name:
        rels.append(f"data/raw/{unctad_raw_name}")
    for rel in rels:
        p = ROOT / rel
        if p.exists():
            files.append({"path": rel, "sha256": sha256_file(p),
                          "size": p.stat().st_size})
    manifest = {"schema_version": 2, "generated_at": summary["fetched_at"],
                "source": "IMF PortWatch",
                "attribution": PORTWATCH_ATTRIBUTION,
                "license": PORTWATCH_LICENSE_NOTE,
                "source_url": PORTWATCH_SOURCE_URL,
                "terms_url": IMF_TERMS_URL,
                "raw_redistributed_in_current_tree": False,
                "raw_present_in_git_history": True,
                "rows_fingerprint": summary.get("rows_fingerprint"),
                "rows": summary["rows"], "date_min": summary["date_min"],
                "date_max": summary["date_max"],
                "total_portcalls": summary["total_portcalls"],
                "raw_snapshot_local_only": raw_name,
                "raw_sha256": summary["raw_sha256"], "files": files}
    (ROOT / "data/manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1))
    return manifest


def check():
    """Offline verification: manifest hashes, attribution, DB, summary.

    The IMF raw daily snapshot is NOT part of the published tree, so
    its absence is correct (checkout/CI); when a local working copy
    exists its fingerprint must still match the manifest provenance.
    """
    problems = []
    manifest = json.loads((ROOT / "data/manifest.json").read_text())
    for f in manifest["files"]:
        if "portwatch_syria_" in f["path"]:
            problems.append(f"IMF raw snapshot listed as published: "
                            f"{f['path']} (raw rows must not be "
                            f"redistributed)")
        p = ROOT / f["path"]
        if not p.exists():
            problems.append(f"missing {f['path']}")
        elif sha256_file(p) != f["sha256"]:
            problems.append(f"hash mismatch {f['path']}")
    if manifest.get("attribution") != PORTWATCH_ATTRIBUTION:
        problems.append("manifest attribution is not the full "
                        "Kpler/UN Global Platform/IMF PortWatch string")
    if manifest.get("raw_redistributed_in_current_tree") is not False:
        problems.append("manifest raw_redistributed_in_current_tree "
                        "is not false")
    if manifest.get("raw_present_in_git_history") is not True:
        problems.append("manifest must disclose raw_present_in_git_history")
    if manifest.get("license") != PORTWATCH_LICENSE_NOTE:
        problems.append("manifest license note is not the current "
                        "honest-history wording")
    raw_name = manifest.get("raw_snapshot_local_only")
    if raw_name:
        raw = ROOT / "data/raw" / raw_name
        if raw.exists() and hashlib.sha256(
                read_raw_payload(raw)).hexdigest() != manifest["raw_sha256"]:
            problems.append("local raw payload fingerprint mismatch")
    summary = json.loads((ROOT / "data/summary.json").read_text())
    if summary.get("attribution") != PORTWATCH_ATTRIBUTION:
        problems.append("summary attribution is not the full "
                        "Kpler/UN Global Platform/IMF PortWatch string")
    if summary.get("raw_redistributed_in_current_tree") is not False:
        problems.append("summary raw_redistributed_in_current_tree "
                        "is not false")
    if summary.get("raw_present_in_git_history") is not True:
        problems.append("summary must disclose raw_present_in_git_history")
    if summary.get("license") != PORTWATCH_LICENSE_NOTE:
        problems.append("summary license note is not the current "
                        "honest-history wording")
    if summary["rows"] != manifest["rows"] or \
            summary["date_max"] != manifest["date_max"]:
        problems.append("summary/manifest counts disagree")
    unctad = summary.get("unctad") or {}
    if unctad:
        # Scope is machine-checked data, not prose: quarterly,
        # container-only, scheduled connectivity; no volume/tanker/
        # AIS/raw key may enter the block, and both port series
        # must be present and sane. An absent block is legitimate
        # (UNCTAD failure never blocks PortWatch).
        problems += unctad_block_problems(unctad)
    if unctad.get("raw_file"):
        uraw = ROOT / unctad["raw_file"]
        if not uraw.exists():
            problems.append("missing UNCTAD raw snapshot")
        elif hashlib.sha256(read_raw_payload(uraw)).hexdigest() != \
                unctad["raw_sha256"]:
            problems.append("UNCTAD raw fingerprint mismatch")
    # SHA256SUMS.txt covers only redistributed raw snapshots: UNCTAD
    # (CC BY 3.0 IGO). Listing the IMF raw there would imply it ships.
    sums_path = ROOT / "data/raw/SHA256SUMS.txt"
    if not sums_path.exists():
        problems.append("missing data/raw/SHA256SUMS.txt")
    else:
        listed = {}
        for line in sums_path.read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2 and not line.startswith("#"):
                listed[parts[1].lstrip("*")] = parts[0]
        for name in listed:
            if name.startswith("portwatch_syria_"):
                problems.append(f"SHA256SUMS.txt lists IMF raw {name} "
                                f"(not redistributed)")
        if unctad.get("raw_file") and \
                Path(unctad["raw_file"]).name not in listed:
            problems.append("SHA256SUMS.txt does not list UNCTAD raw")
        for name, sha in listed.items():
            p = ROOT / "data/raw" / name
            if not p.exists():
                problems.append(f"SHA256SUMS.txt lists missing {name}")
            elif sha256_file(p) != sha:
                problems.append(f"SHA256SUMS.txt hash mismatch {name}")
    # Ledger: the newest fetch record must be the published snapshot.
    ledger_path = ROOT / "data/raw/ledger.jsonl"
    if not ledger_path.exists():
        problems.append("missing data/raw/ledger.jsonl")
    else:
        entries = [json.loads(x) for x in
                   ledger_path.read_text().splitlines() if x.strip()]
        if not entries:
            problems.append("ledger.jsonl is empty")
        elif entries[-1].get("raw_sha256") != manifest["raw_sha256"]:
            problems.append("ledger last entry != manifest raw_sha256")
        # rows_fingerprint: absent everywhere is the pre-2026-12-24
        # published state (cannot be invented retroactively without
        # the rows); wherever present, all copies must agree.
        fps = {x for x in (manifest.get("rows_fingerprint"),
                           summary.get("rows_fingerprint"),
                           entries[-1].get("rows_fingerprint")) if x}
        if len(fps) > 1:
            problems.append("rows_fingerprint disagrees across "
                            "manifest/summary/ledger")
    db = ROOT / "data/ports.db"
    if db.exists():
        con = sqlite3.connect(db)
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            problems.append("DB integrity_check failed")
        tables = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "daily" in tables:
            n = con.execute("SELECT COUNT(*) FROM daily").fetchone()[0]
            if n != manifest["rows"]:
                problems.append(f"DB daily rows {n} != manifest "
                                f"{manifest['rows']}")
        if "monthly_derived" in tables:
            total = con.execute(
                "SELECT SUM(portcalls) FROM monthly_derived").fetchone()[0]
            if total is None or abs(total - manifest["total_portcalls"]) > 0.5:
                problems.append("DB monthly_derived total disagrees "
                                "with manifest")
        con.close()
    return problems


def latest_raw():
    return _latest_snapshot("portwatch_syria_*.json*")


def publish(rows, stamp, force=False, unctad_live=True, offline=False,
            max_stale_days=STALE_MAX_AGE_DAYS, base_summary=None):
    """Publish rows fetched at `stamp` (ISO). Exit codes: 0 published or
    explicit no-advance no-op, 2 shrink-guard refusal, 3 stale-data
    refusal (live fetch, no advance, date_max too old). Refusals and
    no-ops write nothing. `offline=True` marks a rebuild from the raw
    snapshot: no ledger append, no freshness gate. With
    `base_summary`, `rows` is an incremental window merged over that
    published summary (merge_summary); guards compare merged totals."""
    stamp_date = date.fromisoformat(stamp[:10])
    problems = validate_rows(rows, today=stamp_date)
    if problems:
        raise SystemExit("validation failed:\n- " + "\n- ".join(problems[:20]))
    payload = json.dumps(
        {"fetched_at": stamp, "source": "IMF PortWatch",
         "attribution": PORTWATCH_ATTRIBUTION,
         "license": PORTWATCH_LICENSE_NOTE,
         "redistribution": "local working copy only; raw daily rows "
                           "must not be committed or redistributed",
         **({"fetch_window_since": min(norm_date(r["date"])
                                       for r in rows)}
            if base_summary else {}),
         "rows": rows},
        ensure_ascii=False, sort_keys=True).encode()
    # Reuse an identical local snapshot byte-for-byte (same stamp and
    # same rows): an offline rebuild then keeps the published
    # fingerprint/ledger stable even if only the attribution wording
    # in this code changed since that snapshot was fetched. The next
    # live fetch writes the current wording.
    existing = ROOT / "data/raw" / f"portwatch_syria_{stamp[:10]}.json"
    if existing.exists():
        try:
            prev_doc = json.loads(read_raw_payload(existing))
            if prev_doc.get("fetched_at") == stamp and \
                    rows_fingerprint(prev_doc["rows"]) == rows_fingerprint(rows):
                payload = read_raw_payload(existing)
        except Exception:
            pass  # unreadable local copy: rewrite it below
    sha = hashlib.sha256(payload).hexdigest()
    # UNCTAD failure must never block the PortWatch publish: a failed
    # or refused fetch falls back to the snapshot, and a missing or
    # invalid snapshot falls back to no UNCTAD section at all (the
    # render shows an explicit no-numbers state). Every fallback is
    # loud on stderr and stamped stale; nothing is silently invented.
    unctad_doc, unctad_stale = None, False
    if unctad_live:
        try:
            unctad_doc = {"fetched_at": stamp, "source": "UNCTADstat",
                          "attribution": UNCTAD_ATTRIBUTION,
                          "data": fetch_unctad()}
        except Exception as e:  # quarterly source: reuse snapshot, say so
            print(f"UNCTAD fetch failed ({e}); reusing snapshot",
                  file=sys.stderr)
            unctad_stale = True
    if unctad_doc is None:
        try:
            doc, _ = load_unctad_snapshot()
            problems = (validate_unctad_data(doc.get("data"))
                        if doc else ["no UNCTAD snapshot"])
            if problems:
                print("UNCTAD snapshot refused ("
                      + "; ".join(problems)
                      + "); publishing PortWatch without UNCTAD",
                      file=sys.stderr)
                unctad_stale = True
            else:
                unctad_doc = doc
        except Exception as e:
            print(f"UNCTAD snapshot unreadable ({e}); publishing "
                  "PortWatch without UNCTAD", file=sys.stderr)
            unctad_stale = True
    unctad = None
    if unctad_doc:
        # Always stamp the current exact attribution (Data Hub name,
        # derived-values note), even when reusing an older snapshot.
        unctad_doc = {**unctad_doc, "attribution": UNCTAD_ATTRIBUTION}
        upayload = json.dumps(unctad_doc, ensure_ascii=False,
                              sort_keys=True).encode()
        unctad = {**unctad_doc, "raw_sha256": hashlib.sha256(upayload).hexdigest(),
                  "license_url": UNCTAD_LICENSE_URL,
                  "scope": dict(UNCTAD_SCOPE),
                  "stale": unctad_stale}
    summary = (merge_summary(base_summary, rows, stamp, sha,
                             unctad=unctad)
               if base_summary else
               summarize(rows, stamp, sha, unctad=unctad))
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
    age = data_age_days(summary, stamp_date)
    # Aggregates identical to the published ones (rows, range, total,
    # monthly and yearly): nothing a reader sees would move. This is
    # deliberately separate from the row fingerprint below -- since
    # 2026-12-29 the fingerprint is computed over the lean field set,
    # so the first lean fetch cannot match the published 24-field
    # fingerprint even when the data stood still.
    aggregates_same = bool(old) and is_no_advance(summary, old) and \
        summary["monthly"] == old.get("monthly") and \
        summary["yearly_portcalls"] == old.get("yearly_portcalls")
    if offline and aggregates_same and old.get("rows_fingerprint"):
        # Offline rebuild of the published data (possibly from a
        # pre-lean raw snapshot): preserve the published fingerprint
        # so summary/manifest/ledger/DB stay in agreement and the
        # rebuild stays byte-identical. The next live fetch performs
        # the one-time fingerprint transition.
        summary["rows_fingerprint"] = old["rows_fingerprint"]
    if not offline:
        # A changed UNCTAD payload is an advance even if PortWatch stood
        # still (compare data only: fetched_at changes every fetch).
        unctad_changed = bool(unctad) and (
            not old or not old.get("unctad")
            or old["unctad"].get("data") != unctad["data"])
        fingerprint_same = None
        if aggregates_same and old.get("rows_fingerprint"):
            # Published fingerprint: works in a clean checkout with no
            # local raw, so a same-total historical revision still
            # publishes instead of being swallowed as a no-op.
            fingerprint_same = \
                old["rows_fingerprint"] == summary["rows_fingerprint"]
        elif aggregates_same:
            # Confirm with the rows themselves when the previous raw
            # snapshot is readable, so a same-total historical revision
            # still publishes.
            prev_raw = latest_raw()
            if prev_raw:
                try:
                    prev = json.loads(read_raw_payload(prev_raw))
                    fingerprint_same = rows_fingerprint(prev["rows"]) == \
                        summary["rows_fingerprint"]
                except Exception:
                    pass  # unreadable previous raw: trust aggregates
        no_advance = aggregates_same and not unctad_changed and \
            fingerprint_same is not False
        if aggregates_same and not unctad_changed and not force and \
                age > max_stale_days:
            # Stale and unmoved: refuse even if the fingerprint
            # differs (field-set transition or a within-month
            # revision that moves no published aggregate). Stale data
            # must never be re-stamped as a fresh fetch.
            print(f"REFUSED (freshness guard): PortWatch has not "
                  f"advanced past {summary['date_max']}, which is "
                  f"{age} days old (> {max_stale_days}); published "
                  f"data untouched. Source may have stalled.",
                  file=sys.stderr)
            return 3
        if no_advance and not force:
            print(f"no advance: PortWatch still at {summary['date_max']} "
                  f"({age} days old); nothing written")
            return 0
        if age > max_stale_days:
            print(f"WARNING: publishing data whose date_max "
                  f"{summary['date_max']} is {age} days old "
                  f"(> {max_stale_days})"
                  + (" under --force" if force else
                     "; it advanced, so it beats the published data"),
                  file=sys.stderr)
    raw_dir = ROOT / "data/raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    # Plain-text JSON snapshot (uncompressed), LOCAL ONLY: the file
    # bytes are the fingerprinted payload itself, and .gitignore keeps
    # it out of every commit. Retention below also removes any legacy
    # .json.gz twin of either snapshot.
    raw_name = f"portwatch_syria_{stamp[:10]}.json"
    (raw_dir / raw_name).write_bytes(payload)
    # Retention: latest raw only in tree; git history + ledger keep the past.
    for p in raw_dir.glob("portwatch_syria_*.json*"):
        if p.name != raw_name:
            p.unlink()
    unctad_raw_name = None
    # SHA256SUMS lists only redistributed raw snapshots (UNCTAD,
    # CC BY 3.0 IGO) -- never the local-only IMF raw.
    sums = []
    if unctad:
        unctad_raw_name = f"unctad_lsci_plsci_{unctad['fetched_at'][:10]}.json"
        upayload = json.dumps(
            {k: unctad[k] for k in ("fetched_at", "source", "attribution", "data")},
            ensure_ascii=False, sort_keys=True).encode()
        (raw_dir / unctad_raw_name).write_bytes(upayload)
        for pth in raw_dir.glob("unctad_lsci_plsci_*.json*"):
            if pth.name != unctad_raw_name:
                pth.unlink()
        sums.append(f"{hashlib.sha256(upayload).hexdigest()}  "
                    f"{unctad_raw_name}")
        summary["unctad"]["raw_file"] = f"data/raw/{unctad_raw_name}"
    (raw_dir / "SHA256SUMS.txt").write_text(
        ("\n".join(sums) + "\n") if sums else
        "# no redistributed raw snapshots (IMF raw is local-only)\n")
    if base_summary:
        # Incremental: the local DB carries the published monthly
        # grain only; a daily table of just the window would fail
        # check()'s daily-rows == manifest-rows invariant and
        # misrepresent itself as the full daily series.
        write_db_from_summary(summary)
    else:
        write_db(rows, stamp, sha, unctad=unctad,
                 fingerprint=summary["rows_fingerprint"])
    (ROOT / "data/summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1))
    html = render_site(summary)
    (ROOT / "site/index.html").write_text(html)
    (ROOT / "index.html").write_text(html)
    if not offline:
        # Record the fetch only once everything else succeeded, and only
        # once per payload (append_ledger deduplicates by raw_sha256).
        # Offline rebuilds are not fetches and never touch the ledger.
        append_ledger({"fetched_at": stamp, "kind": "live-fetch",
                       "force": bool(force), "raw_file": raw_name,
                       "raw_redistributed_in_current_tree": False,
                       "raw_present_in_git_history": True,
                       "rows_fingerprint": summary["rows_fingerprint"],
                       "raw_sha256": sha, "rows": summary["rows"],
                       "date_max": summary["date_max"],
                       "date_max_age_days": age,
                       "total_portcalls": summary["total_portcalls"]})
    write_manifest(summary, raw_name, unctad_raw_name)
    print(json.dumps({k: summary[k] for k in
                      ("rows", "date_min", "date_max", "total_portcalls")},
                     ensure_ascii=False))
    print(json.dumps(summary["official_audit"], ensure_ascii=False))
    return 0


def rebuild_from_summary():
    """Offline rebuild when no local raw snapshot exists (fresh
    checkout / CI): re-render site, DB and manifest from the
    published derivatives in data/summary.json. Nothing is fetched
    and no raw rows are needed or produced."""
    summary_path = ROOT / "data/summary.json"
    if not summary_path.exists():
        print("no raw snapshot and no data/summary.json", file=sys.stderr)
        return 1
    summary = json.loads(summary_path.read_text())
    # Derived audit blocks are pure derivatives of the published
    # monthly aggregates: recompute them here too, so a checkout
    # rebuild can never serve stale coverage figures.
    if summary.get("monthly"):
        summary["official_audit"] = official_audit(summary["monthly"])
    coverage_block = ais_coverage_by_year(
        summary.get("monthly") or [], summary.get("date_max"))
    if "ais_coverage_by_year" in summary:
        summary["ais_coverage_by_year"] = coverage_block
    else:  # first migration: keep the summarize() key order
        rebuilt = {}
        for key, value in summary.items():
            rebuilt[key] = value
            if key == "official_audit":
                rebuilt["ais_coverage_by_year"] = coverage_block
        summary = rebuilt
    # Migrate attribution fields in place (key order of an already
    # migrated summary is preserved, keeping rebuilds byte-identical).
    summary.pop("raw_redistributed", None)  # unscoped claim, retired
    for key, value in (("attribution", PORTWATCH_ATTRIBUTION),
                       ("license", PORTWATCH_LICENSE_NOTE),
                       ("source_url", PORTWATCH_SOURCE_URL),
                       ("terms_url", IMF_TERMS_URL),
                       ("raw_redistributed_in_current_tree", False),
                       ("raw_present_in_git_history", True)):
        if summary.get(key) != value:
            summary[key] = value
    # rows_fingerprint is preserved when present, never invented here:
    # computing it needs the raw rows this path exists to avoid. When
    # the summary predates the field but the published manifest
    # already carries it, adopt that published value (not a guess) so
    # summary/manifest agree and the no-op revision guard keeps
    # working in a checkout with no local raw snapshot.
    if not summary.get("rows_fingerprint"):
        manifest_path = ROOT / "data/manifest.json"
        if manifest_path.exists():
            try:
                published_fp = json.loads(
                    manifest_path.read_text()).get("rows_fingerprint")
            except Exception:
                published_fp = None
            if published_fp:
                summary["rows_fingerprint"] = published_fp
    unctad_raw_name = None
    unctad = summary.get("unctad")
    if unctad:
        unctad["attribution"] = UNCTAD_ATTRIBUTION
        unctad["license_url"] = UNCTAD_LICENSE_URL
        unctad["scope"] = dict(UNCTAD_SCOPE)
        if unctad.get("raw_file"):
            unctad_raw_name = Path(unctad["raw_file"]).name
            uraw = ROOT / unctad["raw_file"]
            if uraw.exists():
                doc = json.loads(read_raw_payload(uraw))
                doc["attribution"] = UNCTAD_ATTRIBUTION
                upayload = json.dumps(doc, ensure_ascii=False,
                                      sort_keys=True).encode()
                uraw.write_bytes(upayload)
                unctad["raw_sha256"] = hashlib.sha256(upayload).hexdigest()
                (ROOT / "data/raw/SHA256SUMS.txt").write_text(
                    f"{unctad['raw_sha256']}  {unctad_raw_name}\n")
    (ROOT / "data/summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1))
    write_db_from_summary(summary)
    html = render_site(summary)
    (ROOT / "site/index.html").write_text(html)
    (ROOT / "index.html").write_text(html)
    raw_name = f"portwatch_syria_{summary['fetched_at'][:10]}.json"
    ledger_path = ROOT / "data/raw/ledger.jsonl"
    if ledger_path.exists():
        entries = [json.loads(x) for x in
                   ledger_path.read_text().splitlines() if x.strip()]
        if entries and entries[-1].get("raw_file"):
            raw_name = entries[-1]["raw_file"]
    write_manifest(summary, raw_name, unctad_raw_name)
    print("rebuilt from published derivatives "
          f"(date_max {summary['date_max']}); no raw rows used")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline", action="store_true",
                    help="rebuild from latest raw snapshot, no network")
    ap.add_argument("--check", action="store_true",
                    help="verify manifest/raw/DB offline and exit")
    ap.add_argument("--force", action="store_true",
                    help="publish even if the shrink/freshness guard trips")
    ap.add_argument("--full", action="store_true",
                    help="fetch full history instead of the incremental "
                         "window (audit; picks up revisions older "
                         "than the window)")
    ap.add_argument("--max-stale-days", type=int,
                    default=STALE_MAX_AGE_DAYS,
                    help="refuse a live fetch that has not advanced and "
                         "whose date_max is older than this many days "
                         f"(default {STALE_MAX_AGE_DAYS})")
    args = ap.parse_args(argv)
    if args.max_stale_days < 0:
        ap.error("--max-stale-days must be >= 0")
    if args.check:
        problems = check()
        if problems:
            print("CHECK FAILED:\n- " + "\n- ".join(problems), file=sys.stderr)
            return 1
        print("check ok: manifest, attribution, summary, DB agree "
              "(IMF raw absent from current tree; pre-f0fde83 history "
              "disclosed)")
        return 0
    if args.offline:
        raw = latest_raw()
        if not raw:
            # Fresh checkout/CI: raw is local-only and absent by
            # design; rebuild from the published derivatives.
            return rebuild_from_summary()
        doc = json.loads(read_raw_payload(raw))
        if doc.get("fetch_window_since"):
            # Incremental snapshot: its rows are a window, not the
            # full history -- merge over the published summary or
            # the shrink guard would (correctly) refuse it as a
            # truncated series.
            base = json.loads(
                (ROOT / "data/summary.json").read_text())
            return publish(doc["rows"], doc["fetched_at"],
                           force=args.force, unctad_live=False,
                           offline=True, base_summary=base)
        return publish(doc["rows"], doc["fetched_at"], force=args.force,
                       unctad_live=False, offline=True)
    stamp = datetime.now(timezone.utc).isoformat()
    summary_path = ROOT / "data/summary.json"
    if not args.full and summary_path.exists():
        # Incremental: 3 requests total against the org-wide quota
        # (see the quota note at fetch()), merged over the published
        # monthly derivatives.
        base = json.loads(summary_path.read_text())
        since = incremental_since(base["date_max"])
        print(f"incremental fetch since {since} "
              f"(published date_max {base['date_max']})",
              file=sys.stderr)
        return publish(fetch(since=since), stamp, force=args.force,
                       max_stale_days=args.max_stale_days,
                       base_summary=base)
    return publish(fetch(), stamp, force=args.force,
                   max_stale_days=args.max_stale_days)


if __name__ == "__main__":
    sys.exit(main())
