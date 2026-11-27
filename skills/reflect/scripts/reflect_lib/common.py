"""Shared constants and helpers for reflect.py's subcommands. Stdlib only.

Nothing here talks to a network or a database. Every path is resolved through
pathlib and treated as relative to the TARGET workspace passed on the command
line, never to this skill's own folder.
"""
from __future__ import annotations

import datetime
from bisect import bisect_right
import math
import os
import re
import shutil
import stat as _stat
import subprocess
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Entry schema and canonical-store constants
# ---------------------------------------------------------------------------
CAP_PROSE_WORDS = 120
TYPES = {"trap", "risk", "environment", "decision", "measurement", "convention", "contact"}
CONF = {"measured", "sourced", "inferred"}
REQUIRED_FRONTMATTER = ["id", "title", "type", "ver", "conf"]
TYPE_ORDER = ["trap", "risk", "environment", "decision", "measurement", "convention", "contact"]

CANONICAL_STAMP = "canonical: reflect/1"
LEGACY_CANONICAL_STAMP = "canonical: exe-reflect/1"
CANONICAL_STAMPS = (CANONICAL_STAMP, LEGACY_CANONICAL_STAMP)

# A README is canonical infrastructure only when it carries an explicit skill marker. A plain
# prose use of "reflect" is not enough: it may be an ordinary sentence in a legacy README.
README_INFRA_MARKER_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:exe-reflect|reflect/1|/reflect|reflect\.py)(?![A-Za-z0-9_-])"
    r"|`reflect`"
)


def canonical_stamp_in(text: str) -> Optional[str]:
    """Return the recognized canonical stamp in ``text``, if present."""
    for stamp in CANONICAL_STAMPS:
        if stamp in text:
            return stamp
    return None

# Door-budget limits used by the generated index.
INDEX_TOKEN_MAX = 500
INDEX_TOKEN_FAIL_MIN = 100
# Soft target the budget-aware "newest" section in INDEX.md builds toward — comfortably under
# INDEX_TOKEN_MAX so a handful more entries can land before the next regeneration goes over
# budget (large-store test: a fixed count can cross the 500-token ceiling as entry count grows).
INDEX_TOKEN_SOFT_TARGET = 450

SHELF_NAMES = ["knowledge", "context"]

# D: the canonical shelf name is knowledge/ only. context/ is still DETECTED (find_all_shelf_dirs
# below still finds it), but a stamped context/ store reads canonical-pending (see detect.py) and
# scaffold only ever creates knowledge/ (see scaffold.py).
CANONICAL_SHELF_NAME = "knowledge"

HANDOFF_SIBLING_GLOBS = ["HANDOFF-*.md", "NEXT-SESSION.md", "STATUS_LOG.md", "SESSION-MEMORY.md"]

# C: a root file matching one of HANDOFF_SIBLING_GLOBS counts toward "other" (or toward migrate's
# handoff merge, or lint's two-handoff FAIL) only if its text carries a Markdown heading containing
# one of these substrings (case-insensitive). Anything else matching the glob shape is treated as an
# ordinary document, never a handoff file — e.g. a project's own HANDOFF-TO-DEVS.md.
HANDOFF_HEADING_KEYWORDS = [
    "current state", "next action", "open decision",
    "where work was left", "left off", "held in reserve",
]
HEADING_LINE_RE = re.compile(r"^#{1,6}\s+(.*)$", re.M)

# Known alternate handoff locations, beyond the workspace-root globs above — a finite, explicit
# list (never a recursive full-tree glob, which risks pulling in unrelated "handoff-ish" .md files
# from deep in a large repo). Paths are relative to the workspace root. An alternate handoff path
# can live under sessions/, which the root-only globs above would not find.
HANDOFF_ALTERNATE_PATHS = ["sessions/NEXT-SESSION.md"]

CREDENTIAL_SCAN_CAP_MIB = 64
CREDENTIAL_SCAN_CAP_BYTES = CREDENTIAL_SCAN_CAP_MIB * 1024 * 1024


def credential_scan_cap_message(display_name: str, size: int) -> str:
    """Return the fail-closed report for a file too large to scan safely."""
    size_mib = math.ceil(size / (1024 * 1024))
    return (
        f"FAIL: {display_name} is {size_mib} MiB, above the {CREDENTIAL_SCAN_CAP_MIB} MiB "
        "credential-scan cap — nothing committed; commit by hand after review"
    )

# Credential-shaped strings — lint FAILs on any of these appearing in an entry file. The first six
# are the original scan (kept for compatibility); the rest broaden the scan to the paths that can
# be committed by this skill. `scan_text_for_credentials` filters placeholder assignment values
# and de-duplicates overlapping legacy/new matches without ever printing the value itself.
# These patterns intentionally keep Unicode-aware `re.I`; the prefilter below uses `casefold()` so
# Unicode case variants recognized by the regex are not discarded before matching.
CREDENTIAL_PATTERNS = [
    (re.compile(r"\bpassword\s*=", re.I), "password="),
    (re.compile(r"\bpwd\s*=", re.I), "pwd="),
    (re.compile(r"\btoken\s*=", re.I), "token="),
    (re.compile(r"\bBearer\b", re.I), "Bearer "),
    (re.compile(r"\bAKIA[A-Z0-9]{16}"), "AKIA<...>"),
    (re.compile(r"-----BEGIN"), "-----BEGIN"),
    (
        re.compile(
            r"(?:password|passwd|pwd|secret|token|api[_-]?key)\s*:\s*[|>][-+]?\s*\n"
            r"\s+(?P<val>\S{4,})",
            re.I,
        ),
        "yaml block",
    ),
    (
        re.compile(
            r"environ\[\s*[\"'][^\"'\]]*(?:password|passwd|pwd|secret|token|"
            r"api[_-]?key|access[_-]?key)[^\"'\]]*[\"']\s*\]\s*=\s*"
            r"[\"'](?P<val>[^\"']{4,})[\"']",
            re.I,
        ),
        "environ[...]=",
    ),
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
        "JWT",
    ),
    (
        re.compile(r"SharedAccessKey=[A-Za-z0-9+/=]{20,}", re.I),
        "SharedAccessKey=<...>",
    ),
    (
        re.compile(
            r"(?<![A-Za-z0-9])(?P<prefix>[A-Za-z0-9_.-]*?)"
            r"(?P<name>password|passwd|pwd|secret|token|api[_-]?key|"
            r"access[_-]?key|client[_-]?secret)[\"']?[ \t]*"
            r"(?P<separator>:[ \t]*(?:(?:\r?\n[ \t]*)+(?:[ \t]+(?=\S)|(?=[\"'])))?|"
            r"=[ \t]*(?:\r?\n[ \t]+)?)"
            r"[\"']?(?P<val>[^\s\"',;]{4,})",
            re.I,
        ),
        "key/value",
    ),
    (
        re.compile(r"://[^/\s:@]+:(?P<val>[^@\s/]+)@"),
        "URL userinfo",
    ),
    (
        re.compile(r"Authorization:\s*Basic\s+[A-Za-z0-9+/=]{8,}", re.I),
        "Authorization: Basic",
    ),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}", re.I), "ghp_<...>"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}", re.I), "github_pat_<...>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}", re.I), "sk-<...>"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}", re.I), "xox<...>"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}", re.I), "AIza<...>"),
    (re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}", re.I), "glpat-<...>"),
    (re.compile(r"AccountKey=[A-Za-z0-9+/=]{20,}", re.I), "AccountKey=<...>"),
    (
        re.compile(r"SharedAccessSignature=\S{20,}", re.I),
        "SharedAccessSignature=<...>",
    ),
]

# Every regex above has at least one marker that every matching string contains.  Keep this
# mapping beside the patterns: the prefilter below must grow whenever a pattern is added, or the
# new pattern could be skipped before its regex runs.  The broad name-based patterns have one
# marker for each alternative name; the prefilter needs any one of those markers.
CREDENTIAL_PATTERN_MARKERS = {
    "password=": ("password",),
    "pwd=": ("pwd",),
    "token=": ("token",),
    "Bearer ": ("bearer",),
    "AKIA<...>": ("akia",),
    "-----BEGIN": ("-----begin",),
    "yaml block": ("password", "passwd", "pwd", "secret", "token", "key"),
    "environ[...]=": ("environ",),
    "JWT": ("eyj",),
    "SharedAccessKey=<...>": ("key",),
    "key/value": ("password", "passwd", "pwd", "secret", "token", "key"),
    "URL userinfo": ("://",),
    "Authorization: Basic": ("authorization",),
    "ghp_<...>": ("ghp_",),
    "github_pat_<...>": ("github_pat_",),
    "sk-<...>": ("sk-",),
    "xox<...>": ("xox",),
    "AIza<...>": ("aiza",),
    "glpat-<...>": ("glpat-",),
    "AccountKey=<...>": ("key",),
    "SharedAccessSignature=<...>": ("sharedaccesssignature",),
}

_CLI_PATTERN_MARKERS = {
    "sqlcmd -P": ("sqlcmd",),
    "mysql -p": ("mysql",),
    "--password": ("mysql",),
}

_PATTERN_LABELS = {label for _pattern, label in CREDENTIAL_PATTERNS}
if _PATTERN_LABELS != set(CREDENTIAL_PATTERN_MARKERS):
    raise RuntimeError("credential pattern marker mapping is out of date")

MARKERS = tuple(dict.fromkeys(
    marker.lower()
    for marker_group in (*CREDENTIAL_PATTERN_MARKERS.values(), *_CLI_PATTERN_MARKERS.values())
    for marker in marker_group
))

_CREDENTIAL_PLACEHOLDER_STARTS = ("$", "%", "<", "{", "[")
_CREDENTIAL_PLACEHOLDER_WORDS = {
    "xxx", "***", "redacted", "changeme", "<redacted>", "secret", "parameter",
}
_URL_USERINFO_PLACEHOLDER_WORDS = {
    "password", "pass", "pwd", "secret", "xxx", "redacted", "changeme", "example",
}

_CLI_COMMAND_SQLCMD_RE = re.compile(r"\bsqlcmd\b", re.I)
_CLI_COMMAND_MYSQL_RE = re.compile(r"\bmysql\b", re.I)
# These are deliberately line-local. The switch is the only anchored part of each pattern;
# scanning a whole line once avoids repeatedly searching the rest of a long command line.
_CLI_SQLCMD_PASSWORD_RE = re.compile(r"(?<!\S)-P[ \t]*(?P<val>[^\s-]\S{3,})")
_CLI_MYSQL_PASSWORD_RE = re.compile(
    r"(?<!\S)-p(?!assword(?=\s|$))[ \t]*(?P<val>[^\s-]\S{3,})"
)
_CLI_MYSQL_LONG_PASSWORD_RE = re.compile(
    r"(?<!\S)--password[ \t]+(?P<val>[^\s-]\S{3,})"
)

_HEADING_NAME_LINE_RE = re.compile(r"^[ \t]*#{1,6}[ \t]")
_LIST_NAME_ONLY_LINE_RE = re.compile(r"^[ \t]*[-*][ \t]+\w+:[ \t]*$")
_REPEATED_RUN_RE = re.compile(r"([^\r\n])\1{63,}")


def _assignment_value_after(match, text: str) -> str:
    """Return the first assignment value after a legacy `name=` match.

    The legacy patterns intentionally stop at `=`, so the scanner has to inspect the value
    separately to retain compatibility behavior for examples such as `password=<from secret manager>` and
    `token = ${TOKEN}`. This helper never returns more than the token needed for that decision.
    """
    tail = text[match.end():].lstrip(" \t")
    if tail[:1] in ("\r", "\n"):
        continuation = re.match(r"\r?\n[ \t]+([^\s\"',;]+)", tail)
        return continuation.group(1) if continuation else ""
    if tail[:1] in ("'", '"'):
        tail = tail[1:]
    return re.split(r"[ \t\r\n\"',;]", tail, maxsplit=1)[0]


def _is_placeholder_value(value: str) -> bool:
    value = str(value or "").strip()
    if len(value) >= 2 and value[0] in ("'", '"') and value[-1:] == value[0]:
        value = value[1:-1]
    if not value:
        return False
    if value.startswith(_CREDENTIAL_PLACEHOLDER_STARTS):
        return True
    if value.lower() in _CREDENTIAL_PLACEHOLDER_WORDS:
        return True
    if len(value) >= 3 and (
        set(value) == {"*"} or set(value.lower()) == {"x"} or set(value) == {"•"}
    ):
        return True
    return False


def _first_value_after(text: str, position: int) -> str:
    """Return the first non-space token after a label match, without consuming it in the regex."""
    tail = text[position:].lstrip(" \t")
    if tail[:1] in ("\r", "\n"):
        return ""
    if tail[:1] in ("'", '"'):
        tail = tail[1:]
    return re.split(r"[ \t\r\n\"',;]", tail, maxsplit=1)[0]


def _key_value_match_allowed(match, source: str) -> bool:
    """Reject prose headings/list labels masquerading as colon credentials."""
    separator = match.groupdict().get("separator") or ""
    if not separator.startswith(":"):
        return True
    line_start = source.rfind("\n", 0, match.start()) + 1
    line_end = source.find("\n", match.start())
    if line_end < 0:
        line_end = len(source)
    name_line = source[line_start:line_end].rstrip("\r")
    # A heading with a value on the same line is a real key/value candidate.  Only the
    # multi-line continuation form is prose-heading-shaped; list labels remain excluded.
    if "\n" in separator and _HEADING_NAME_LINE_RE.match(name_line):
        return False
    return not _LIST_NAME_ONLY_LINE_RE.match(name_line)


def _joined_cli_lines(source: str):
    """Yield CLI lines after removing shell continuation markers.

    Each item is `(text, original-character-offsets, first-line-number)`. The offsets let the
    caller merge CLI hits with the ordinary whole-text scan while the explicit line number keeps a
    continued command reported on its first physical line.
    """
    raw_lines = source.splitlines(keepends=True)
    raw_index = 0
    raw_offset = 0
    while raw_index < len(raw_lines):
        first_line = raw_index + 1
        parts = []
        offsets = []
        while raw_index < len(raw_lines):
            raw_line = raw_lines[raw_index]
            content_end = len(raw_line)
            while content_end and raw_line[content_end - 1] in "\r\n":
                content_end -= 1
            content = raw_line[:content_end]
            continued = content.endswith(("\\", "^"))
            if continued:
                content = content[:-1]
            parts.append(content)
            offsets.extend(raw_offset + index for index in range(len(content)))
            raw_offset += len(raw_line)
            raw_index += 1
            if not continued:
                break
        yield "".join(parts), offsets, first_line


def _credential_markers_present(source: str):
    """Return the credential markers present after one case-insensitive case-folding pass."""
    folded = source.casefold()
    return {marker for marker in MARKERS if marker in folded}


def _credential_marker_prefilter(source: str) -> bool:
    """Return whether one of the credential markers occurs, case-insensitively."""
    return bool(_credential_markers_present(source))


def _collapse_repeated_runs(source: str):
    """Bound pathological regex work while retaining enough offsets to report original lines."""
    parts = []
    runs = []
    original_cursor = 0
    collapsed_cursor = 0
    removed = 0
    for match in _REPEATED_RUN_RE.finditer(source):
        start, end = match.span()
        prefix = source[original_cursor:start]
        parts.append(prefix)
        collapsed_cursor += len(prefix)

        parts.append(match.group(1) * 64)
        kept_end = collapsed_cursor + 64
        runs.append((collapsed_cursor, kept_end, start, end, removed))
        collapsed_cursor = kept_end
        removed += (end - start) - 64
        original_cursor = end

    if not runs:
        return source, (), ()

    parts.append(source[original_cursor:])
    return "".join(parts), tuple(runs), tuple(run[0] for run in runs)


def _map_collapsed_offset(offset: int, runs, run_starts) -> int:
    """Map an offset in collapsed text to the corresponding original-text offset."""
    if not runs:
        return offset
    run_index = bisect_right(run_starts, offset) - 1
    if run_index < 0:
        return offset
    collapsed_start, collapsed_end, original_start, _original_end, removed_before = runs[run_index]
    if offset < collapsed_end:
        return original_start + (offset - collapsed_start)
    return offset + removed_before + (runs[run_index][3] - runs[run_index][2] - 64)


def scan_text_for_credentials(text: str) -> list[tuple[int, str]]:
    """Return `(line number, label)` for credential-shaped strings in `text`.

    Matching runs over the whole text so values on the next line are visible; reports derive their
    line number from each match's start position. Placeholder assignment values are ignored,
    including shell/environment references and secret manager markers. Overlapping legacy and broadened
    matches represent one hit and are reported once, retaining the legacy label where one exists.
    """
    source = str(text or "")
    if not source:
        return []
    present_markers = _credential_markers_present(source)
    if not present_markers:
        return []

    scan_source, collapsed_runs, collapsed_run_starts = _collapse_repeated_runs(source)

    def original_offset(offset: int) -> int:
        return _map_collapsed_offset(offset, collapsed_runs, collapsed_run_starts)

    candidates = []
    # Reuse these offsets for every report. Calling source.count("\n", 0, start) for each hit
    # makes adversarial long lines quadratic.
    line_starts = [match.start() for match in re.finditer("\n", source)]

    for pattern_index, (pattern, label) in enumerate(CREDENTIAL_PATTERNS):
        if not any(marker in present_markers for marker in CREDENTIAL_PATTERN_MARKERS[label]):
            continue
        for match in pattern.finditer(scan_source):
            groups = match.groupdict()
            if label in {"password=", "pwd=", "token="}:
                value = _assignment_value_after(match, scan_source)
                if len(value) < 4 or _is_placeholder_value(value):
                    continue
            elif label == "Bearer ":
                value = _first_value_after(scan_source, match.end())
                if len(value) < 8 or _is_placeholder_value(value):
                    continue
            elif label == "URL userinfo":
                value = groups.get("val") or ""
                if (_is_placeholder_value(value)
                        or value.lower() in _URL_USERINFO_PLACEHOLDER_WORDS):
                    continue
            elif label != "JWT":
                value = groups.get("val")
                if value is not None and _is_placeholder_value(value):
                    continue
            if label == "key/value" and not _key_value_match_allowed(match, scan_source):
                continue

            start, end = match.span()
            start = original_offset(start)
            end = original_offset(end)
            candidates.append((start, end, label, pattern_index, len(candidates), None))

    # CLI password switches are line-local by definition. Do not put the command word and an
    # arbitrary-length "rest of line" into one regex: on a long line that makes every failed
    # switch search rescan the remaining line. Continuation markers are removed before matching,
    # and the first physical line number is retained for the report.
    cli_priority = len(CREDENTIAL_PATTERNS)
    if "sqlcmd" in present_markers or "mysql" in present_markers:
        for line, offsets, first_line in _joined_cli_lines(scan_source):
            if "sqlcmd" in present_markers and _CLI_COMMAND_SQLCMD_RE.search(line):
                for match in _CLI_SQLCMD_PASSWORD_RE.finditer(line):
                    value = match.group("val")
                    if not _is_placeholder_value(value):
                        start, end = match.span()
                        if start < len(offsets) and end > start:
                            candidates.append((
                                original_offset(offsets[start]), original_offset(offsets[end - 1] + 1),
                                "sqlcmd -P",
                                cli_priority, len(candidates), first_line,
                            ))
            if "mysql" in present_markers and _CLI_COMMAND_MYSQL_RE.search(line):
                for match in _CLI_MYSQL_PASSWORD_RE.finditer(line):
                    value = match.group("val")
                    if not _is_placeholder_value(value):
                        start, end = match.span()
                        if start < len(offsets) and end > start:
                            candidates.append((
                                original_offset(offsets[start]), original_offset(offsets[end - 1] + 1),
                                "mysql -p",
                                cli_priority + 1, len(candidates), first_line,
                            ))
                for match in _CLI_MYSQL_LONG_PASSWORD_RE.finditer(line):
                    value = match.group("val")
                    if not _is_placeholder_value(value):
                        start, end = match.span()
                        if start < len(offsets) and end > start:
                            candidates.append((
                                original_offset(offsets[start]), original_offset(offsets[end - 1] + 1),
                                "--password",
                                cli_priority + 2, len(candidates), first_line,
                            ))

    # Matches from each regex arrive in increasing order. Collecting them and merging once keeps
    # the overlap check linear after the one sort; inserting every match into a shared list made
    # a line containing 100,000 repeated switches quadratic.
    accepted = []
    for start, end, label, _priority, _sequence, report_line in sorted(
        candidates, key=lambda item: (item[0], item[3], item[4])
    ):
        if accepted and start < accepted[-1][1]:
            continue
        accepted.append((start, end, label, report_line))

    return [
        (
            report_line if report_line is not None else bisect_right(line_starts, start) + 1,
            label,
        )
        for start, _end, label, report_line in accepted
    ]


def scan_views(data: bytes) -> list[tuple[str, str]]:
    """Return every byte interpretation used by the credential scanner.

    UTF-8 replacement decoding is unconditional. Any NUL enables both UTF-16 endian views and a
    UTF-8 replacement view with every NUL removed. No view is selected based on parity, density,
    alignment, or printability, and this function always returns at least the UTF-8 view.
    """
    data = bytes(data)
    views = [("utf-8", data.decode("utf-8", errors="replace"))]

    def strip_bom(encoding: str) -> bytes:
        if encoding == "utf-16-le":
            if data.startswith(b"\xff\xfe\x00\x00"):
                return data[4:]
            if data.startswith(b"\xff\xfe"):
                return data[2:]
        elif encoding == "utf-16-be":
            if data.startswith(b"\x00\x00\xfe\xff"):
                return data[4:]
            if data.startswith(b"\xfe\xff"):
                return data[2:]
        return data

    if b"\x00" in data:
        for encoding in ("utf-16-le", "utf-16-be"):
            views.append((encoding, strip_bom(encoding).decode(encoding, errors="replace")))
        views.append(("nul-stripped", data.replace(b"\x00", b"").decode("utf-8", errors="replace")))

    return views


def approx_tokens(text: str) -> int:
    """ceil(len(text)/4) — an APPROXIMATION of LLM token count, nothing more.

    Reimplementation of a common workspace token estimator. The algorithm is
    copied rather than imported so the skill remains self-contained.
    """
    n = len(str(text or ""))
    return math.ceil(n / 4)


def today_str() -> str:
    return datetime.date.today().isoformat()


def slugify(title: str) -> str:
    s = title.strip().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-")
    return s or "untitled"


FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n(.*)$", re.S)
FRONTMATTER_LINE_RE = re.compile(r"^([a-z_]+):\s*(.*)$", re.M)


def parse_frontmatter(text: str):
    """Return (meta_dict, body) or (None, text) if no frontmatter block.

    Same regex approach as the reference entry checker / index builder,
    ported (not imported).
    """
    m = FRONTMATTER_RE.match(text)
    if not m:
        return None, text
    fm, body = m.group(1), m.group(2)
    meta = {}
    for line in fm.split("\n"):
        km = re.match(r"^([a-z_]+):\s*(.*)$", line)
        if not km:
            continue
        k, v = km.group(1), km.group(2).strip()
        if v.startswith("[") and v.endswith("]"):
            v = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip()]
        elif v.lower() == "true":
            v = True
        elif v.lower() == "false":
            v = False
        meta[k] = v
    return meta, body


def prose_words(body: str) -> int:
    body = re.sub(r"```.*?```", "", body, flags=re.S)   # fenced code
    body = re.sub(r"^\s*\|.*$", "", body, flags=re.M)   # table rows
    return len(body.split())


def find_shelf_dir(target: Path) -> Optional[Path]:
    """Return the one shelf dir (knowledge/ or context/) that exists, or None.

    Caller is responsible for handling "both exist" as an error — this just
    reports what it finds, preferring knowledge/ if both somehow exist.
    """
    existing = [target / name for name in SHELF_NAMES if (target / name).is_dir()]
    if not existing:
        return None
    return existing[0]


def find_all_shelf_dirs(target: Path) -> list:
    return [target / name for name in SHELF_NAMES if (target / name).is_dir()]


def handoff_heading_present(text: str) -> bool:
    """C: does `text` carry a Markdown heading (1-6 #'s) whose text contains one of
    HANDOFF_HEADING_KEYWORDS, case-insensitive? Used to tell a real handoff-shaped file
    (HANDOFF-<date>.md, STATUS_LOG.md, ...) apart from an ordinary document that merely
    matches the filename shape (e.g. HANDOFF-TO-DEVS.md)."""
    for m in HEADING_LINE_RE.finditer(text or ""):
        heading = m.group(1).lower()
        if any(kw in heading for kw in HANDOFF_HEADING_KEYWORDS):
            return True
    return False


def root_handoff_glob_candidates(target: Path) -> list:
    """Root files matching HANDOFF_SIBLING_GLOBS's filename shapes — NOT yet filtered by the
    heading test. Shared by detect.py and lint.py so both scan the same candidate set."""
    found = []
    for pat in HANDOFF_SIBLING_GLOBS:
        found.extend(sorted(target.glob(pat)))
    return sorted(set(found))


def qualifying_handoff_files(paths) -> list:
    """Filter `paths` down to the ones that count as handoff-shaped.

    L2: the heading test (handoff_heading_present) applies ONLY to a HANDOFF-*.md-shaped
    file — that is the one filename shape a project's own ordinary document could also
    match (HANDOFF-TO-DEVS.md). STATUS_LOG.md, SESSION-MEMORY.md, and NEXT-SESSION.md are
    unambiguous handoff filenames on the current environment and ALWAYS count, heading or not."""
    out = []
    for p in paths:
        if not (p.name.startswith("HANDOFF-") and p.name.endswith(".md")):
            out.append(p)
            continue
        try:
            text = read_text(p)
        except OSError:
            text = ""
        if handoff_heading_present(text):
            out.append(p)
    return out


def entries_dir(shelf: Path) -> Path:
    return shelf / "entries"


def list_entry_files(shelf: Path) -> list:
    ed = entries_dir(shelf)
    if not ed.is_dir():
        return []
    return sorted(p for p in ed.glob("*.md"))


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def git_root_dirty(target: Path, subpath: Path) -> Optional[bool]:
    """True/False if `target` is inside a git repo and `subpath` has
    uncommitted changes; None if not inside a git repo (or git unavailable).
    """
    try:
        rc = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=str(target), capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if rc.returncode != 0:
        return None
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain", "--", str(subpath)],
            cwd=str(target), capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return bool(out.stdout.strip())


def resolve_target(raw: Optional[str]) -> Path:
    p = Path(raw) if raw else Path.cwd()
    return p.resolve()


def path_is_contained(path: Path, container: Path) -> bool:
    """C1: True iff `path`, fully resolved (following any symlink), is inside `container`,
    also fully resolved. Used to refuse a write whose real destination — via a symlinked
    shelf, a symlinked `_archive/`, or a symlinked ancestor anywhere in the path — would land
    outside the target workspace."""
    try:
        path.resolve().relative_to(container.resolve())
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# S1: ONE write-path guard, used by EVERY writer in this skill (migrate's moves, archive dir
# creation, CLAUDE.md edit, HANDOFF.md append, .gitignore edit, the context/ rename; indexer's
# INDEX.md/_index/*.md; scaffold; G's preservation copy; filing/stage-new's entries/ write).
# Batch-1's per-caller symlink/containment checks each plugged one reported INSTANCE — an
# in-target symlinked archive-date directory, a hardlinked CLAUDE.md/INDEX.md, a symlinked
# _index/ — because each caller re-implemented its own partial check. This is the one
# mechanism instead.
# ---------------------------------------------------------------------------

class UnsafeWriteError(Exception):
    """Raised by the guarded_* helpers below when a write would go through a symlink, escape
    the target, or corrupt a hard-linked file. Every caller in this skill either lets this
    propagate to its own top-level command handler (which reports it as a clean FAIL and
    returns non-zero — never a traceback) or, for a multi-step operation like migrate
    --archive, catches it itself to roll back what already happened (S2)."""


class StepFailed(Exception):
    """V1: raised by a multi-step writer helper (indexer.write's duplicate-id check, and any
    other business-logic failure that ISN'T a write-path guard refusal) so a caller running a
    transaction sees it the same way as an UnsafeWriteError — something to roll back — rather
    than a return value it could silently drop. The one place a return value legitimately means
    'not written, and that's fine' is F's CLAUDE.md pointer-add fallback ('pointer NOT added'),
    which stays a reported, non-fatal outcome on purpose (V1) — everything else that fails
    raises one of these two exceptions instead."""


def safe_write_target(target: Path, path: Path) -> Optional[str]:
    """None if `path` (which must be, syntactically, under `target`) is safe to write to or
    create; otherwise a human-readable reason it is refused. Three checks, in order:

    1. Every path component from `target` down to `path` (inclusive), walked WITHOUT
       resolving (os.lstat per component, never .resolve()) — refuse if any is a symlink.
       This is what catches a symlinked ancestor anywhere in the chain, INCLUDING one that
       resolves back inside the target (e.g. an in-target archive-date directory that is
       itself a symlink to another in-target directory) — a pure containment check on the
       resolved path alone would wrongly allow that.
    2. `path`, fully resolved, must still be inside `target`, fully resolved — catches a `..`
       escape or any symlink that resolves genuinely outside, as a second, independent check.
    3. If `path` already exists and is a regular (non-symlink) file with more than one hard
       link (`st_nlink > 1`), refuse — writing to it in place would silently rewrite whatever
       else shares that inode, possibly far outside the target.
    """
    target = Path(target)
    path = Path(path)
    try:
        rel_parts = path.relative_to(target).parts
    except ValueError:
        return f"{path} is not inside {target}"

    current = target
    try:
        st = current.lstat()
        if _stat.S_ISLNK(st.st_mode):
            return f"{current} is a symlink"
    except OSError:
        pass
    for part in rel_parts:
        current = current / part
        try:
            st = current.lstat()
        except FileNotFoundError:
            break  # nothing here yet — fine, this is often a path we're about to create
        except OSError as exc:
            return f"cannot stat {current}: {exc}"
        if _stat.S_ISLNK(st.st_mode):
            return f"{current} is a symlink"

    if not path_is_contained(path, target):
        return f"{path} resolves outside the target"

    if path.exists() and not path.is_symlink() and path.is_file():
        try:
            st = path.stat()
        except OSError:
            st = None
        if st is not None and st.st_nlink > 1:
            return (f"{path} is a hard-linked file (st_nlink={st.st_nlink}) — refusing to "
                    f"write through it")

    return None


def safe_move_source(target: Path, src: Path) -> Optional[str]:
    """Extra check for a MOVE source (on top of safe_write_target(target, src), which the
    caller must also call): when `src` is a directory, every file anywhere inside it — any
    depth (S3) — must not itself be a symlink or a hard link either. A directory move that
    silently carries a hard-linked file elsewhere is the same class of corruption risk as
    writing to one directly."""
    if src.is_symlink() or not src.is_dir():
        return None
    for p in src.rglob("*"):
        if p.is_symlink():
            return f"{p} is a symlink"
        if p.is_file():
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_nlink > 1:
                return (f"{p} is a hard-linked file (st_nlink={st.st_nlink}) inside a moved "
                        f"directory")
    return None


def guarded_write_text(target: Path, path: Path, text: str) -> None:
    """The ONE way every writer in this skill writes a text file. Raises UnsafeWriteError
    instead of writing anything when safe_write_target refuses."""
    reason = safe_write_target(target, path)
    if reason:
        raise UnsafeWriteError(f"refusing to write {path}: {reason}")
    write_text(path, text)


def guarded_write_bytes(target: Path, path: Path, data: bytes) -> None:
    """Byte-exact counterpart to guarded_write_text — used where newline bytes must be
    preserved exactly (S5), never re-encoded through Python's text layer."""
    reason = safe_write_target(target, path)
    if reason:
        raise UnsafeWriteError(f"refusing to write {path}: {reason}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def guarded_mkdir(target: Path, path: Path) -> None:
    """The ONE way every writer in this skill creates a directory."""
    reason = safe_write_target(target, path)
    if reason:
        raise UnsafeWriteError(f"refusing to create {path}: {reason}")
    path.mkdir(parents=True, exist_ok=True)


def guarded_move(target: Path, src: Path, dest: Path) -> None:
    """The ONE way every writer in this skill moves a file or directory. Checks src (symlink
    ancestors, containment, and — for a directory — every file inside it, any depth) and dest
    (symlink ancestors, containment, hardlink-at-destination) before touching anything."""
    reason = safe_write_target(target, src)
    if reason:
        raise UnsafeWriteError(f"refusing to move {src}: {reason}")
    reason = safe_move_source(target, src)
    if reason:
        raise UnsafeWriteError(f"refusing to move {src}: {reason}")
    reason = safe_write_target(target, dest)
    if reason:
        raise UnsafeWriteError(f"refusing to move {src} to {dest}: {reason}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dest))


def safe_delete_target(target: Path, path: Path) -> Optional[str]:
    """U1: like safe_write_target, but for DELETING `path` itself (a file or a symlink
    entry) — checks that every ANCESTOR component (target down to path's parent) is free of
    symlinks and stays inside target. Unlike safe_write_target, this does NOT refuse because
    `path` itself is a symlink — deleting a symlink removes the link entry, it never follows
    it, so that is a different, safe operation from writing through one."""
    target = Path(target)
    path = Path(path)
    try:
        rel_parts = path.relative_to(target).parts
    except ValueError:
        return f"{path} is not inside {target}"
    if not rel_parts:
        return f"{path} is the target itself"

    current = target
    try:
        st = current.lstat()
        if _stat.S_ISLNK(st.st_mode):
            return f"{current} is a symlink"
    except OSError:
        pass
    for part in rel_parts[:-1]:  # ancestors only — the final component may be a symlink
        current = current / part
        try:
            st = current.lstat()
        except FileNotFoundError:
            break
        except OSError as exc:
            return f"cannot stat {current}: {exc}"
        if _stat.S_ISLNK(st.st_mode):
            return f"{current} is a symlink"

    if not path_is_contained(path.parent, target):
        return f"{path.parent} resolves outside the target"
    return None


def guarded_unlink(target: Path, path: Path) -> None:
    """U1/U4: the ONE way every caller in this skill deletes a single file or symlink entry
    (a rollback restoring 'absent', or filing's stage-new cleanup after a lint failure) — its
    ancestors must be symlink-free and stay inside the target. Does nothing if `path` is
    already gone."""
    reason = safe_delete_target(target, path)
    if reason:
        raise UnsafeWriteError(f"refusing to delete {path}: {reason}")
    if path.is_symlink() or path.is_file():
        path.unlink()


def guarded_rmdir_if_empty(target: Path, path: Path) -> None:
    """U1/U3: the ONE way this skill removes a directory IT created (e.g. an archive-date
    directory left empty after every item inside it was rolled back). Refuses outright if
    `path` is itself a symlink (never remove one), or if any ancestor is unsafe. Silently does
    nothing if `path` doesn't exist or is not empty — this is cleanup of a run's OWN empty
    directories, never a forced deletion of content."""
    if path.is_symlink():
        raise UnsafeWriteError(f"refusing to remove {path}: it is a symlink")
    reason = safe_delete_target(target, path)
    if reason:
        raise UnsafeWriteError(f"refusing to remove {path}: {reason}")
    if path.is_dir():
        try:
            path.rmdir()  # only succeeds when empty
        except OSError:
            pass


def _safe_readlink(path: Path):
    try:
        return os.readlink(path)
    except OSError:
        return None


def snapshot_paths(paths: list) -> list:
    """V2 (was migrate.py-private, moved here so scaffold.py can share it too): snapshot each
    of `paths` (a file, a directory, a SYMLINK, or something absent) so a whole multi-step
    writer (migrate --archive's post-move phase, migrate --yes, scaffold) can be undone as one
    unit if any step raises. A directory snapshot records every non-symlink file inside it at
    snapshot time, so a file the run goes on to CREATE is recognized as new and deleted on
    restore, while an existing file's bytes are restored exactly. A path that is ALREADY a
    symlink is recorded as its own kind, 'symlink', with its target string — restore must NEVER
    delete or write through a pre-existing symlink; a nested symlink found while walking a
    snapshotted directory is skipped entirely (never recorded as a file, never touched by
    restore either) — the same "never touch a symlink" rule, just for one found mid-walk
    rather than at the top of the snapshotted list."""
    journal = []
    for p in paths:
        if p.is_symlink():
            journal.append((p, "symlink", _safe_readlink(p)))
        elif p.is_dir():
            files = {}
            dirs = []
            for f in p.rglob("*"):
                if f.is_symlink():
                    continue
                if f.is_file():
                    files[str(f.relative_to(p))] = f.read_bytes()
                elif f.is_dir():
                    dirs.append(str(f.relative_to(p)))
            journal.append((p, "dir", {"files": files, "dirs": dirs}))
        elif p.is_file():
            journal.append((p, "file", p.read_bytes()))
        else:
            journal.append((p, "absent", None))
    return journal


def restore_snapshot(target: Path, journal: list) -> list:
    """Undo everything snapshot_paths saw change — ONLY through the guarded helpers
    (guarded_write_bytes / guarded_mkdir / guarded_unlink / guarded_rmdir_if_empty), never a
    raw write_bytes/mkdir/unlink. Returns a list of (path, error) for anything that could not
    be restored, INCLUDING a path that was a symlink before the run (never touched, reported
    if it changed) or one the run replaced with a symlink (never written or deleted through —
    reported instead, since restoring "through" it would write/delete on the far side of
    wherever it points)."""
    problems = []
    for p, kind, data in journal:
        try:
            if kind == "symlink":
                # NEVER delete or write through a path that was ALREADY a symlink before the
                # run. If it's gone, or points somewhere else now, that's itself a change this
                # run made — report it, don't touch it.
                still_same = p.is_symlink() and _safe_readlink(p) == data
                if not still_same:
                    problems.append((p, RuntimeError(
                        f"was a symlink to {data!r} before the run and is no longer — left "
                        f"untouched, check by hand")))
                continue
            if p.is_symlink():
                # The run replaced this path with a symlink after the snapshot (kind was
                # 'file'/'dir'/'absent', not 'symlink') — writing or deleting "through" it
                # would touch whatever it actually points at. Never do that; report instead.
                problems.append((p, RuntimeError(
                    "the run replaced this path with a symlink — left untouched, check by "
                    "hand")))
                continue
            if kind == "file":
                guarded_write_bytes(target, p, data)
            elif kind == "absent":
                if p.is_file():
                    guarded_unlink(target, p)
                elif p.is_dir():
                    for f in sorted(p.rglob("*"), key=lambda x: len(x.parts), reverse=True):
                        if f.is_symlink() or f.is_file():
                            guarded_unlink(target, f)
                        elif f.is_dir():
                            guarded_rmdir_if_empty(target, f)
                    guarded_rmdir_if_empty(target, p)
            elif kind == "dir":
                recorded_files = data["files"]
                recorded_dirs = set(data["dirs"])
                if p.is_dir():
                    # Remove files created during the run (not in the original listing).
                    for f in list(p.rglob("*")):
                        if f.is_symlink():
                            continue
                        if f.is_file():
                            rel = str(f.relative_to(p))
                            if rel not in recorded_files:
                                guarded_unlink(target, f)
                    # Restore every originally-present file's exact bytes.
                    for rel, content in recorded_files.items():
                        fp = p / rel
                        guarded_mkdir(target, fp.parent)
                        guarded_write_bytes(target, fp, content)
                    # Remove directories the run created that were NOT part of the original
                    # tree (e.g. a fresh archive-date directory) — deepest first, so a nested
                    # new directory is gone before its now-empty parent is checked. A
                    # directory that already existed at snapshot time, even if it happens to
                    # be empty now, is left alone (it was there before the run too).
                    current_dirs = sorted(
                        (str(d.relative_to(p)) for d in p.rglob("*")
                         if d.is_dir() and not d.is_symlink()),
                        key=lambda s: s.count("/"), reverse=True,
                    )
                    for rel in current_dirs:
                        if rel not in recorded_dirs:
                            guarded_rmdir_if_empty(target, p / rel)
                else:
                    guarded_mkdir(target, p)
                    for rel in sorted(recorded_dirs, key=lambda s: s.count("/")):
                        guarded_mkdir(target, p / rel)
                    for rel, content in recorded_files.items():
                        fp = p / rel
                        guarded_mkdir(target, fp.parent)
                        guarded_write_bytes(target, fp, content)
        except BaseException as exc:  # noqa: BLE001 — never let a restore step escape
            problems.append((p, exc))
    return problems


# ---------------------------------------------------------------------------
# PRE-CANONICAL content (spec term A/B/H) — defined ONCE, here, and used by
# detect.py (canonical-pending), lint.py (WARN, not FAIL), and migrate.py
# (--archive). Pre-canonical = anything inside the shelf other than: INDEX.md
# (generated), SCHEMA.md, TOKEN_ECONOMICS.md, _index/, entries/, _archive/,
# _staging/, flat cases/*.md files, cases/.gitkeep. Examples of pre-canonical:
# learnings/, policy/, entities/, runbooks/, decisions/, context/ (inside the
# shelf), sessions/, cases/<slug>/ subdirectories, README.md, index.json,
# 00-INDEX.md, MEMORY.md, any other file.
# ---------------------------------------------------------------------------
CANONICAL_INFRA_FILES = {"INDEX.md", "SCHEMA.md", "TOKEN_ECONOMICS.md"}
CANONICAL_INFRA_DIRS = {"_index", "entries", "_archive", "_staging"}


def is_pre_canonical_path(shelf: Path, path: Path) -> bool:
    """True if `path` (a FILE somewhere under `shelf`) counts as pre-canonical content."""
    rel = path.relative_to(shelf)
    parts = rel.parts
    if not parts:
        return False
    top = parts[0]
    if top in CANONICAL_INFRA_DIRS:
        return False
    if len(parts) == 1 and top in CANONICAL_INFRA_FILES:
        return False
    if len(parts) == 1 and top == "README.md":
        # L1: an explicit skill marker identifies the canonical scaffold README as infra.
        # Ordinary prose such as "reflect on the week" remains pre-canonical content.
        try:
            text = read_text(path)
        except OSError:
            text = ""
        return README_INFRA_MARKER_RE.search(text) is None
    if top == "cases":
        # flat cases/*.md files and cases/.gitkeep are exempt; cases/<slug>/ subdirectories
        # are pre-canonical (they are the shelf dialect's per-episode folders).
        if len(parts) == 2 and (parts[1].endswith(".md") or parts[1] == ".gitkeep"):
            return False
        return True
    return True


def scan_pre_canonical(shelf: Path) -> dict:
    """{top_level_key: [files...]} of pre-canonical content directly under `shelf`, grouped
    by the shelf-relative top-level path component (e.g. 'learnings', 'README.md',
    'cases/2026-09-08-outage'). Used for evidence counts and, by migrate --archive, as the
    move plan. Empty dict if the shelf doesn't exist or has no pre-canonical content.

    C12: a pre-canonical item that is ITSELF a symlink (a directory symlink like
    `knowledge/learnings -> ../elsewhere`, or a file symlink) is enumerated here TOO, rather
    than silently vanishing — `Path.rglob` does not follow a symlinked directory, so such an
    item would otherwise contribute zero files and never surface in any count. It is recorded
    as its own group, `[the symlink Path itself]` (a single-element list), and the rest of
    this function never follows or descends into it."""
    groups: dict = {}
    if not shelf.is_dir():
        return groups

    try:
        top_children = sorted(shelf.iterdir())
    except OSError:
        top_children = []
    symlinked_top_keys = set()
    for p in top_children:
        if not p.is_symlink():
            continue
        top = p.name
        if top in CANONICAL_INFRA_DIRS or top in CANONICAL_INFRA_FILES:
            continue
        groups.setdefault(top, []).append(p)
        symlinked_top_keys.add(top)

    for p in sorted(shelf.rglob("*")):
        if p.is_symlink():
            # S3: a symlink NESTED inside an otherwise-real pre-canonical directory (e.g.
            # knowledge/learnings/nested-link.md, or a symlinked sub-directory a few levels
            # down) is recorded HERE too — not just a top-level item that is itself a
            # symlink (C12's original check). rglob does not descend PAST a symlinked
            # directory, so the symlink entry itself is still yielded once, here, and never
            # followed further.
            rel = p.relative_to(shelf)
            if rel.parts[0] in symlinked_top_keys:
                continue  # the top-level parent is already recorded once, above
            if not is_pre_canonical_path(shelf, p):
                continue
            key = _pre_canonical_key(rel)
            groups.setdefault(key, []).append(p)
            continue
        if not p.is_file():
            continue
        if not is_pre_canonical_path(shelf, p):
            continue
        rel = p.relative_to(shelf)
        if rel.parts[0] in symlinked_top_keys:
            continue  # already recorded once, as its symlinked parent, above
        key = _pre_canonical_key(rel)
        groups.setdefault(key, []).append(p)
    return groups


def _pre_canonical_key(rel) -> str:
    if len(rel.parts) == 1:
        return rel.parts[0]
    if rel.parts[0] == "cases":
        return str(Path(*rel.parts[:2]))
    return rel.parts[0]


def pre_canonical_symlinks_in(pre: dict) -> list:
    """S3: every symlink Path found within scan_pre_canonical's groups, at any depth — both
    a top-level item that is itself a symlink and one nested inside an otherwise-real
    pre-canonical directory. Sorted, de-duplicated."""
    out = []
    for files in pre.values():
        for p in files:
            if p.is_symlink():
                out.append(p)
    return sorted(set(out))


def pre_canonical_symlink_evidence_lines(shelf: Path, pre: dict) -> list:
    """S3: one 'symlink: <relpath>' evidence line per symlink found anywhere under
    pre-canonical content, however deep."""
    lines = []
    for p in pre_canonical_symlinks_in(pre):
        rel = p.relative_to(shelf)
        lines.append(f"symlink: {shelf.name}/{rel.as_posix()}")
    return lines


def is_symlinked_pre_canonical_item(shelf: Path, key: str) -> bool:
    """C12: True if the pre-canonical item `key` (a scan_pre_canonical group key) is itself a
    symlink — used to refuse --archive on it rather than follow or move it."""
    return (shelf / key).is_symlink()


def find_last_line_ending(text: str) -> Optional[str]:
    """S5: the line-ending sequence the file ENDS with (CRLF, CR or LF), or None if it does
    not end with one at all."""
    if text.endswith("\r\n"):
        return "\r\n"
    if text.endswith("\n"):
        return "\n"
    if text.endswith("\r"):
        return "\r"
    return None


def find_first_line_ending(text: str) -> Optional[str]:
    """S5: the FIRST line-ending sequence found anywhere in the file, scanning from the
    start, or None if it has none at all."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\r":
            return "\r\n" if (i + 1 < n and text[i + 1] == "\n") else "\r"
        if c == "\n":
            return "\n"
        i += 1
    return None


def newline_style_for_append(text: str) -> str:
    """S5: the newline style to use for content being APPENDED to `text` — whichever the
    final line break in the file uses; if the file doesn't end with one, whichever the FIRST
    line break anywhere in it uses; if it has none at all, LF."""
    return find_last_line_ending(text) or find_first_line_ending(text) or "\n"


def append_block(existing_text: str, block_text: str) -> str:
    """S5: append `block_text` after `existing_text`, NEVER rewriting a single byte of
    `existing_text` itself (no whole-file newline normalization) — only new bytes are added,
    in `existing_text`'s OWN newline style (including converting any '\\n' inside
    `block_text`, which callers author using plain '\\n').

    If `existing_text` already ends with a line break, one more is added first (opening a
    blank-line separator before the block) and the block itself gets one trailing line
    ending. If `existing_text` does NOT end with a line break, exactly ONE line ending is
    added before the block (just enough to start a new line — no blank line), and the block
    gets NO trailing line ending of its own."""
    newline = newline_style_for_append(existing_text)
    block = block_text if newline == "\n" else block_text.replace("\n", newline)
    if existing_text.endswith(("\r\n", "\n", "\r")):
        return existing_text + newline + block + newline
    return existing_text + newline + block


def extract_heading_section(text: str, keyword: str) -> Optional[str]:
    """G: return the heading line through the line before the next heading of the same or
    higher level, for the first heading whose text contains `keyword` (case-insensitive).
    None if no such heading exists. Used to carry a hand-written INDEX.md's 'live state'
    section into HANDOFF.md before the generated INDEX.md replaces it."""
    lines = (text or "").splitlines()
    start = None
    level = None
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m and keyword.lower() in m.group(2).lower():
            start, level = i, len(m.group(1))
            break
    if start is None:
        return None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        m = re.match(r"^(#{1,6})\s+", lines[j])
        if m and len(m.group(1)) <= level:
            end = j
            break
    return "\n".join(lines[start:end]).rstrip("\n")


def pre_canonical_evidence_lines(shelf: Path, pre: dict) -> list:
    """Render scan_pre_canonical's output as evidence lines, e.g.
    'knowledge/learnings/: 7 file(s)' for a directory, 'knowledge/README.md: 1 file(s)' for
    a loose file. Sorted by key for stable output."""
    lines = []
    for key in sorted(pre):
        files = pre[key]
        item = shelf / key
        if item.is_symlink():
            lines.append(f"{shelf.name}/{key}: symlink (never followed or moved)")
            continue
        # S3: nested symlinks inside this item are reported separately (see
        # pre_canonical_symlink_evidence_lines) — this count is real (non-symlink) files only.
        n_real = sum(1 for f in files if not f.is_symlink())
        is_dir = item.is_dir()
        lines.append(f"{shelf.name}/{key}{'/' if is_dir else ''}: {n_real} file(s)")
    return lines
