"""Raw-data guard: the IMF PortWatch daily snapshot must never ship.

Why this exists (2026-12-24): the protection against committing the
local-only IMF raw rows rested on two things nobody was checking --
``.gitignore`` patterns covering the filenames ``src/build.py``
generates, and the weekly workflow not sweeping ``data/raw`` wholesale.
The active ``.github/workflows/weekly-refresh.yml`` still does
``git add ... data/raw ...`` while the corrected copy waits in
``docs/workflows/`` (the GitHub App cannot write workflow files, so
Fahad copies it by hand). ``git add data/raw`` respects ``.gitignore``
today, so nothing has leaked -- but if a pattern is ever renamed,
dropped, or negated, that same command would commit the raw daily
series the IMF terms do not clearly permit republishing. These tests
fail CI at that moment instead of after the push.

What is checked, all offline and snapshot-independent:

1. Every raw filename template the code actually generates (extracted
   from ``src/build.py`` by AST, not restated here) is classified
   local-only or published. A new, unclassified raw filename fails:
   classify it deliberately before it can ship.
2. Local-only samples (``portwatch_syria_<date>.json`` and the legacy
   ``.json.gz`` twin the reader still accepts) are ignored by the
   real ``.gitignore``; published samples (UNCTAD snapshot, ledger,
   SHA256SUMS) are not ignored, so the weekly commit can ship them.
3. The tracked tree under ``data/raw`` -- and any untracked,
   non-ignored file sitting there, which a bare ``git add data/raw``
   would sweep up -- matches an explicit allowlist only. A locally
   present, gitignored PortWatch snapshot is fine (the weekly runner
   creates one before running these tests); a tracked or
   about-to-be-added one is not.
4. ``docs/workflows/`` (the copy Fahad will activate) must never
   regress to a bare ``git add data/raw``. Drift between
   ``docs/workflows/`` and the active ``.github/workflows/`` is a
   *warning*, not a failure: the drift is known and pending a manual
   copy, and turning CI red for it would only train everyone to
   ignore red. The warning keeps it visible in every run until the
   copies match.

The guard's own logic is exercised on synthetic breakage (dropped
pattern, negation, tracked raw file, unknown new raw name) so a
refactor cannot quietly neuter it.
"""
import ast
import pathlib
import re
import subprocess
import warnings

import pytest

R = pathlib.Path(__file__).resolve().parents[1]

# Published raw files: the only names allowed to be tracked under
# data/raw or to sit there untracked-and-not-ignored. UNCTAD is
# CC BY 3.0 IGO; the ledger/SHA256SUMS are fetch metadata/fingerprints.
ALLOWLIST = re.compile(
    r"^data/raw/(ledger\.jsonl|SHA256SUMS\.txt"
    r"|unctad_lsci_plsci_\d{4}-\d{2}-\d{2}\.json)$")

LOCAL_ONLY_PREFIX = "portwatch_syria_"
PUBLISHED_NAMES = {"ledger.jsonl", "SHA256SUMS.txt"}
PUBLISHED_PREFIX = "unctad_lsci_plsci_"


# ---------------------------------------------------------------------
# .gitignore matching (the subset of gitignore semantics this repo
# could plausibly use: comments, negation, dir-only, anchored vs
# basename patterns, *, ?, **, [class]). Last matching pattern wins,
# exactly like git. Cross-checked against `git check-ignore` below
# whenever a real checkout is available.
# ---------------------------------------------------------------------

def _pattern_regex(pat):
    """Regex for one gitignore pattern body (no !, no trailing /)."""
    anchored = "/" in pat
    pat = pat.lstrip("/")
    out, i = [], 0
    while i < len(pat):
        c = pat[i]
        if c == "*":
            if pat[i:i + 2] == "**":
                out.append(".*")
                i += 2
                if i < len(pat) and pat[i] == "/":
                    i += 1
                    out.append("/?")
            else:
                out.append("[^/]*")
                i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            j = pat.index("]", i)
            stuff = pat[i + 1:j].replace("\\", "\\\\")
            if stuff.startswith("!"):
                stuff = "^" + stuff[1:]
            out.append(f"[{stuff}]")
            i = j + 1
        else:
            out.append(re.escape(c))
            i += 1
    body = "".join(out)
    if anchored:
        return re.compile(f"^{body}$")
    # No slash: matches the basename at any depth.
    return re.compile(f"(^|/){body}$")


def parse_gitignore(text):
    rules = []  # (negated, dir_only, regex)
    for line in text.splitlines():
        line = line.rstrip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        if negated:
            line = line[1:]
        dir_only = line.endswith("/")
        if dir_only:
            line = line[:-1]
        if line:
            rules.append((negated, dir_only, _pattern_regex(line)))
    return rules


def is_ignored(rules, relpath):
    """True if git would ignore relpath (a file) under these rules.
    A pattern matching a parent directory ignores everything under it."""
    parts = relpath.split("/")
    prefixes = ["/".join(parts[:k]) for k in range(1, len(parts))]
    ignored = False
    for negated, dir_only, rx in rules:
        targets = prefixes if dir_only else prefixes + [relpath]
        if any(rx.search(t) for t in targets):
            ignored = not negated
    return ignored


# ---------------------------------------------------------------------
# Extract the raw filenames src/build.py actually generates.
# ---------------------------------------------------------------------

def _template(node):
    """Reconstruct a string/f-string as a template: literal text with
    {name} / {} placeholders for interpolated values. None otherwise."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out = []
        for v in node.values:
            if isinstance(v, ast.Constant):
                out.append(str(v.value))
            elif isinstance(v, ast.FormattedValue) and \
                    isinstance(v.value, ast.Name):
                out.append("{" + v.value.id + "}")
            else:
                out.append("{}")
        return "".join(out)
    return None


def extract_raw_templates(source):
    """All filename templates the code uses inside data/raw: write
    targets under raw_dir / "data/raw", glob patterns read from it,
    and literal data/raw/... paths. Variable references are resolved
    through simple assignments, so renaming a snapshot in build.py
    changes what this returns -- that is the point."""
    tree = ast.parse(source)
    assigned = {}   # var name -> {templates assigned anywhere}
    templates = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            t = _template(node.value)
            if t is not None:
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        assigned.setdefault(tgt.id, set()).add(t)
        t = _template(node) if isinstance(
            node, (ast.Constant, ast.JoinedStr)) else None
        if t is not None and "data/raw/" in t:
            # Filename-like remainder only: docstrings mention
            # data/raw/... in prose and must not become templates.
            rest = t.split("data/raw/", 1)[1]
            if re.fullmatch(r"[\w.\-{}*]+", rest):
                templates.add(rest)

    def resolve(node):
        t = _template(node)
        if t is not None:
            return {t}
        if isinstance(node, ast.Name):
            return set(assigned.get(node.id, set()))
        return set()

    for node in ast.walk(tree):
        # (raw_dir / X) and (ROOT / "data/raw" / X) style targets.
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            left = ast.unparse(node.left)
            if "raw_dir" in left or "data/raw" in left:
                templates |= resolve(node.right)
        # raw_dir.glob("...") and _latest_snapshot("...") patterns.
        if isinstance(node, ast.Call) and node.args:
            func = ast.unparse(node.func)
            if func.endswith(".glob") or func == "_latest_snapshot":
                templates |= resolve(node.args[0])

    # Resolve a bare {var} template (f"data/raw/{unctad_raw_name}")
    # through its assignments; drop the placeholder form itself.
    resolved = set()
    for t in templates:
        m = re.fullmatch(r"\{(\w+)\}", t)
        if m:
            resolved |= assigned.get(m.group(1), {t})
        else:
            resolved.add(t)
    return resolved


def classify(template):
    """'local-only' | 'published' | 'unknown' for a raw template."""
    if template.startswith(LOCAL_ONLY_PREFIX):
        return "local-only"
    if template.startswith(PUBLISHED_PREFIX) or \
            template in PUBLISHED_NAMES:
        return "published"
    return "unknown"


def samples(template):
    """Concrete filenames a template can produce. {} / {var} / *
    become a date; a trailing .json* glob expands to both the plain
    snapshot and its legacy .gz twin."""
    base = re.sub(r"\{[^}]*\}", "2026-12-28", template)
    if base.endswith(".json*"):
        return [base[:-1], base[:-1] + ".gz"]
    return [base.replace("*", "2026-12-28")]


def guard_violations(templates, gitignore_text):
    """Pure core of checks 1-2, so synthetic breakage can drive it."""
    rules = parse_gitignore(gitignore_text)
    problems = []
    for t in sorted(templates):
        kind = classify(t)
        if kind == "unknown":
            problems.append(
                f"unclassified raw filename template {t!r}: classify "
                "it in tests/test_raw_guard.py before it can ship")
            continue
        for name in samples(t):
            rel = f"data/raw/{name}"
            if kind == "local-only" and not is_ignored(rules, rel):
                problems.append(
                    f"{rel} is local-only but .gitignore does not "
                    "ignore it; a bare `git add data/raw` would "
                    "commit the IMF raw daily series")
            if kind == "published" and is_ignored(rules, rel):
                problems.append(
                    f"{rel} is published but .gitignore ignores it; "
                    "the weekly refresh could not commit it")
    return problems


def tree_violations(relpaths):
    """Pure core of check 3: shipped/about-to-ship data/raw paths
    must match the explicit allowlist."""
    return [f"{p} is under data/raw but not on the published "
            "allowlist (ledger.jsonl, SHA256SUMS.txt, "
            "unctad_lsci_plsci_<date>.json)"
            for p in relpaths if not ALLOWLIST.match(p)]


# ---------------------------------------------------------------------
# Workflow helpers (check 4)
# ---------------------------------------------------------------------

def bare_git_add_data_raw(text):
    """True if a workflow sweeps data/raw wholesale (or force-adds),
    instead of listing published files explicitly. Backslash line
    continuations are joined first."""
    joined = text.replace("\\\n", " ")
    for m in re.finditer(r"git\s+add\b([^\n]*)", joined):
        tokens = m.group(1).split()
        if any(t in ("data/raw", "data/raw/") or
               "portwatch_syria" in t for t in tokens):
            return True
        if any(t in ("-f", "--force") for t in tokens) and \
                any("data/raw" in t for t in tokens):
            return True
    return False


def workflow_drift(docs_dir, active_dir):
    """Names whose docs/workflows copy differs from (or is missing
    in) the active .github/workflows copy."""
    drift = []
    for doc in sorted(pathlib.Path(docs_dir).glob("*.yml")):
        active = pathlib.Path(active_dir) / doc.name
        if not active.exists() or \
                active.read_text() != doc.read_text():
            drift.append(doc.name)
    return drift


def warn_on_drift(drift):
    if drift:
        warnings.warn(
            "workflow drift: docs/workflows differs from active "
            f".github/workflows for {', '.join(drift)}; the docs "
            "copy is the corrected one and must be copied over by "
            "hand (GitHub App cannot write workflow files)",
            UserWarning, stacklevel=2)


def _git(*args):
    try:
        r = subprocess.run(["git", "-C", str(R), *args],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


# ---------------------------------------------------------------------
# Real-tree checks
# ---------------------------------------------------------------------

def test_code_generated_raw_names_are_extracted_and_classified():
    templates = extract_raw_templates(
        (R / "src/build.py").read_text())
    # Extraction must actually see each family; if a refactor hides
    # one from the AST walk, fail here rather than guarding nothing.
    kinds = {classify(t) for t in templates}
    assert "local-only" in kinds, templates
    assert "published" in kinds, templates
    assert any(t.startswith(LOCAL_ONLY_PREFIX) and t.endswith(".json")
               for t in templates), templates
    assert any(t.startswith(PUBLISHED_PREFIX) for t in templates), \
        templates
    assert PUBLISHED_NAMES <= templates, templates


def test_gitignore_covers_every_local_only_raw_name():
    templates = extract_raw_templates(
        (R / "src/build.py").read_text())
    problems = guard_violations(
        templates, (R / ".gitignore").read_text())
    assert problems == []


def test_gitignore_matcher_agrees_with_git():
    """Cross-check the pure matcher against real git, so the guard
    cannot pass on a pattern git reads differently."""
    templates = extract_raw_templates(
        (R / "src/build.py").read_text())
    rules = parse_gitignore((R / ".gitignore").read_text())
    probes = [f"data/raw/{name}" for t in templates
              for name in samples(t)]
    out = _git("check-ignore", "--no-index", *probes)
    if out is None:
        # No checkout (exported tree): check-ignore exits 1 when
        # nothing is ignored, which _git also reports as None --
        # distinguish by probing one path known to be ignored.
        probe = _git("check-ignore", "--no-index",
                     "data/raw/portwatch_syria_2026-12-28.json")
        if probe is None:
            pytest.skip("git checkout unavailable")
        out = probe
    git_ignored = set(out.split())
    for p in probes:
        assert is_ignored(rules, p) == (p in git_ignored), p


def test_tracked_raw_tree_is_allowlisted():
    out = _git("ls-files", "data/raw")
    if out is None:
        # Exported tree without .git: everything present that is not
        # gitignored is what would ship.
        rules = parse_gitignore((R / ".gitignore").read_text())
        shipped = [f"data/raw/{p.name}"
                   for p in (R / "data/raw").iterdir() if p.is_file()
                   and not is_ignored(rules, f"data/raw/{p.name}")]
    else:
        shipped = out.split()
    assert tree_violations(shipped) == []
    # The allowlist is not vacuous: the published metadata is there.
    assert "data/raw/ledger.jsonl" in shipped
    assert "data/raw/SHA256SUMS.txt" in shipped


def test_no_tracked_portwatch_anywhere():
    out = _git("ls-files")
    if out is None:
        pytest.skip("git checkout unavailable")
    leaked = [p for p in out.split()
              if re.search(r"portwatch_syria_.*\.json(\.gz)?$", p)]
    assert leaked == []


def test_untracked_nonignored_raw_is_allowlisted():
    """A new file in data/raw that git does not ignore is one bare
    `git add data/raw` away from shipping; it must be allowlisted.
    The gitignored local PortWatch snapshot never appears here."""
    out = _git("status", "--porcelain", "--untracked-files=all",
               "--", "data/raw")
    if out is None:
        pytest.skip("git checkout unavailable")
    untracked = [line[3:].strip().strip('"')
                 for line in out.splitlines()
                 if line.startswith("?? ")]
    assert tree_violations(untracked) == []


def test_docs_workflows_never_sweep_data_raw():
    """docs/workflows is what Fahad copies into .github/workflows;
    it must stay explicit-file-list only."""
    for doc in sorted((R / "docs/workflows").glob("*.yml")):
        assert not bare_git_add_data_raw(doc.read_text()), doc.name


def test_workflow_parity_is_a_warning_not_a_failure():
    """Known pending manual copy: surface drift loudly in the
    warnings summary, but do not turn CI red for it."""
    drift = workflow_drift(R / "docs/workflows",
                           R / ".github/workflows")
    warn_on_drift(drift)  # warns iff drift; never raises


# ---------------------------------------------------------------------
# Synthetic breakage: the guard must catch each of these.
# ---------------------------------------------------------------------

GOOD_GITIGNORE = (
    "data/raw/portwatch_syria_*.json\n"
    "data/raw/portwatch_syria_*.json.gz\n")
TEMPLATES = {
    "portwatch_syria_{}.json", "portwatch_syria_*.json*",
    "unctad_lsci_plsci_{}.json", "ledger.jsonl", "SHA256SUMS.txt",
}


def test_guard_passes_on_intact_protection():
    assert guard_violations(TEMPLATES, GOOD_GITIGNORE) == []


def test_guard_catches_dropped_gitignore_pattern():
    problems = guard_violations(
        TEMPLATES, "data/raw/portwatch_syria_*.json\n")
    assert any(".json.gz" in p for p in problems), problems
    assert guard_violations(TEMPLATES, "") != []


def test_guard_catches_negation_unignoring_raw():
    problems = guard_violations(
        TEMPLATES, GOOD_GITIGNORE + "!data/raw/portwatch_syria_*.json\n")
    assert any("does not ignore" in p for p in problems), problems


def test_guard_catches_renamed_snapshot_in_code():
    """If build.py renames the snapshot, extraction follows the code
    and the old .gitignore patterns no longer cover it."""
    source = '''
raw_name = f"portwatch_daily_{stamp[:10]}.json"
(raw_dir / raw_name).write_bytes(payload)
'''
    templates = extract_raw_templates(source)
    assert templates == {"portwatch_daily_{}.json"}
    problems = guard_violations(templates, GOOD_GITIGNORE)
    assert problems and "unclassified" in problems[0]


def test_guard_catches_unknown_new_raw_file():
    problems = guard_violations(
        TEMPLATES | {"ais_archive_{}.json"}, GOOD_GITIGNORE)
    assert any("ais_archive" in p for p in problems), problems


def test_guard_catches_published_file_being_ignored():
    problems = guard_violations(
        TEMPLATES, GOOD_GITIGNORE + "data/raw/unctad_*.json\n")
    assert any("published but" in p for p in problems), problems


def test_tree_guard_catches_tracked_raw_and_strays():
    assert tree_violations([
        "data/raw/ledger.jsonl", "data/raw/SHA256SUMS.txt",
        "data/raw/unctad_lsci_plsci_2026-12-28.json"]) == []
    for bad in ("data/raw/portwatch_syria_2026-12-28.json",
                "data/raw/portwatch_syria_2026-12-28.json.gz",
                "data/raw/unctad_lsci_plsci_2026-12-28.json.gz",
                "data/raw/notes.txt", "data/raw/.gitkeep"):
        assert tree_violations([bad]) != [], bad


def test_bare_git_add_detection():
    assert bare_git_add_data_raw(
        "git add data/manifest.json data/raw index.html\n")
    assert bare_git_add_data_raw("git add -f data/raw/x.json\n")
    assert not bare_git_add_data_raw(
        "git add data/manifest.json \\\n"
        "  data/raw/ledger.jsonl data/raw/SHA256SUMS.txt \\\n"
        "  'data/raw/unctad_*.json' index.html\n")


def test_workflow_drift_detection_and_warning(tmp_path):
    docs, active = tmp_path / "docs", tmp_path / "active"
    docs.mkdir(), active.mkdir()
    (docs / "weekly-refresh.yml").write_text("git add data/raw/ledger.jsonl\n")
    (active / "weekly-refresh.yml").write_text("git add data/raw\n")
    (docs / "ci.yml").write_text("same\n")
    (active / "ci.yml").write_text("same\n")
    drift = workflow_drift(docs, active)
    assert drift == ["weekly-refresh.yml"]
    with pytest.warns(UserWarning, match="workflow drift"):
        warn_on_drift(drift)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        warn_on_drift([])  # no drift, no warning, no error
