"""The two churn metrics (plan #9).

`branch_churn(repo, merge_sha)` -- per merged PR, how much of the feature branch's own
commit-by-commit line growth (`gross_added`, over `rev-list --no-merges M^1..M^2`) didn't
survive to the merged result (`net_added`): `1 - net_added/gross_added`. High values mean
critique/fixups rewrote code before it ever reached main. `net_added` is the lines added by
`git diff M^1...M^2` (against the merge base, so main moving on doesn't matter) that
`git blame` attributes to those same commits, line by line.

`main_rework(repo, day, window_days)` -- for a UTC day D and its backward window `W(D)`
(the `window_days` days ending on D): of the lines removed from main anywhere in `W(D)`,
those that were at most `window_days` old when removed, divided by the lines added to main
in `W(D)`. High values mean code that just landed on main had to be reworked soon after.

Every diff/numstat call passes `-M50% -l32767` so rename detection is independent of the
invoking machine's git version/config (plan #9, F1) -- a pure rename must not look like a
100-line delete plus a 100-line add.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from fnmatch import fnmatch
from pathlib import Path
from posixpath import basename

from . import gitrepo

# Submodule pointers (gitlinks) are not lines of code, and `git blame` fails on them.
_DIFF_FLAGS = ("-M50%", "-l32767", "--ignore-submodules=all")


# ---------------------------------------------------------------------------
# numstat -z parsing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _NumstatEntry:
    added: int | None  # None means binary ("-" column)
    old_path: str
    new_path: str


def _unquote_path(raw: str) -> str:
    # `core.quotepath=off` (always set by gitrepo) already keeps git from C-quoting
    # non-ASCII paths; this is defensive for the rare literal-quote-character path.
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        return raw[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape")
    return raw


def _parse_numstat_z(raw: bytes) -> list[_NumstatEntry]:
    """Parse `git diff/show --numstat -z` output.

    A plain record is `added\\tdeleted\\tpath\\0`. A rename/copy record is
    `added\\tdeleted\\t\\0old\\0new\\0` -- the tab-separated head has an empty path field,
    and the actual old/new paths follow as their own NUL-terminated fields.
    """
    text = raw.decode("utf-8")
    if not text:
        return []
    fields = text.split("\x00")
    if fields and fields[-1] == "":
        fields.pop()

    entries: list[_NumstatEntry] = []
    i = 0
    while i < len(fields):
        record = fields[i]
        added_str, deleted_str, tail = record.split("\t", 2)
        added = None if added_str == "-" else int(added_str)
        if tail == "":
            old_path = _unquote_path(fields[i + 1])
            new_path = _unquote_path(fields[i + 2])
            i += 3
        else:
            old_path = new_path = _unquote_path(tail)
            i += 1
        entries.append(_NumstatEntry(added=added, old_path=old_path, new_path=new_path))
    return entries


def _is_excluded(path: str, exclude_paths: Sequence[str]) -> bool:
    name = basename(path)
    return any(fnmatch(path, pattern) or fnmatch(name, pattern) for pattern in exclude_paths)


def _counted_entries(
    entries: Iterable[_NumstatEntry], exclude_paths: Sequence[str]
) -> Iterator[_NumstatEntry]:
    """The entries that take part in line sums: text files on a non-excluded path."""
    for entry in entries:
        if entry.added is None:
            continue  # binary file, no line counts
        if _is_excluded(entry.old_path, exclude_paths) or _is_excluded(
            entry.new_path, exclude_paths
        ):
            continue
        yield entry


def _sum_added(entries: Iterable[_NumstatEntry], exclude_paths: Sequence[str]) -> int:
    return sum(entry.added for entry in _counted_entries(entries, exclude_paths))


def _round4(value: float) -> float:
    return round(value, 4)


# ---------------------------------------------------------------------------
# R1 -- branch_churn
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BranchChurnResult:
    gross_added: int
    net_added: int
    value: float | None


def branch_churn(
    repo_path: Path, merge_sha: str, exclude_paths: Sequence[str] = ()
) -> BranchChurnResult:
    parents = gitrepo.rev_parents(repo_path, merge_sha)
    if len(parents) != 2:
        raise ValueError(f"{merge_sha} is not a two-parent merge commit")
    first_parent, second_parent = parents

    commit_list = gitrepo.run(
        repo_path, "rev-list", "--no-merges", f"{first_parent}..{second_parent}"
    ).split()

    gross_added = 0
    counted: set[tuple[str, str]] = set()  # (commit, path) pairs that make up gross_added
    for commit in commit_list:
        raw = gitrepo.run_bytes(
            repo_path,
            "show",
            "--numstat",
            "-z",
            "--format=",
            *_DIFF_FLAGS,
            commit,
        )
        for entry in _counted_entries(_parse_numstat_z(raw), exclude_paths):
            gross_added += entry.added
            counted.add((commit, entry.new_path))

    merge_base_range = f"{first_parent}...{second_parent}"  # three dots: against the merge base
    raw_net = gitrepo.run_bytes(
        repo_path, "diff", "--numstat", "-z", *_DIFF_FLAGS, merge_base_range
    )
    added_ranges = _added_ranges(
        gitrepo.run_bytes(
            repo_path,
            "diff",
            "-U0",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            *_DIFF_FLAGS,
            merge_base_range,
        ).decode("utf-8", errors="replace")  # file content need not be UTF-8
    )
    net_added = 0
    for entry in _counted_entries(_parse_numstat_z(raw_net), exclude_paths):
        if not entry.added:
            continue
        # A line counts if the merge-base diff adds it AND one of the branch's own commits
        # wrote it -- a subset of what gross_added counted, so net can never exceed gross.
        # `origins[i]` is line i + 1 of the file at M^2.
        origins = _blame_origins(repo_path, second_parent, entry.new_path)
        for start, end in added_ranges.get(entry.new_path, ()):
            net_added += sum(
                (sha, filename) in counted for sha, _, filename in origins[start - 1 : end]
            )

    value = None if gross_added == 0 else _round4(1 - net_added / gross_added)
    return BranchChurnResult(gross_added=gross_added, net_added=net_added, value=value)


# ---------------------------------------------------------------------------
# R2/R6 -- main_rework
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MainReworkResult:
    young_removed: int
    added_to_main: int
    window_days: int
    value: float | None


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_OLD_PATH_RE = re.compile(r"^--- (?:a/(?P<path>.*?)\t?|/dev/null)$")
_BLAME_HEADER_RE = re.compile(r"^([0-9a-f]{40}) \d+ \d+")


def _window_bounds(day: date, window_days: int) -> tuple[datetime, datetime]:
    """W(D) = [end(D) - window_days, end(D)), where end(D) is midnight UTC starting the
    day after D."""
    end = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    start = end - timedelta(days=window_days)
    return start, end


def _in_window(ts: datetime, bounds: tuple[datetime, datetime]) -> bool:
    start, end = bounds
    return start <= ts < end


def _added_ranges(diff_text: str) -> dict[str, list[tuple[int, int]]]:
    """new_path -> (first_line, last_line) 1-based inclusive ranges of lines a `-U0` diff
    added on the new side. `+++` counts as a path only in a file block's header: inside a
    hunk it is an added line that starts with "++"."""
    ranges: dict[str, list[tuple[int, int]]] = {}
    new_path = ""
    in_header = False
    # Split on "\n" only: file content may hold other line-break characters.
    for line in diff_text.split("\n"):
        if line.startswith("diff --git "):
            in_header = True
        elif in_header and line.startswith("+++ "):
            # git appends a tab to paths containing spaces
            new_path = _unquote_path(line[4:].rstrip("\t")).removeprefix("b/")
        elif match := _HUNK_RE.match(line):
            in_header = False
            start = int(match.group(3))
            length = int(match.group(4)) if match.group(4) is not None else 1
            if length:  # 0: pure deletion hunk
                ranges.setdefault(new_path, []).append((start, start + length - 1))
    return ranges


def _sha_excluded(sha: str, exclude_commits: Sequence[str]) -> bool:
    return any(sha == pattern or sha.startswith(pattern) for pattern in exclude_commits)


def _first_parent_commits(repo_path: Path) -> list[tuple[str, datetime]]:
    """Every first-parent commit reachable from HEAD, oldest git-log order, as
    (sha, committer-time-UTC). Committer time from `%ct` is already an absolute UTC
    epoch second, so no timezone-offset arithmetic is needed to bucket it by UTC day."""
    if not gitrepo.has_commits(repo_path):
        return []
    out = gitrepo.run(repo_path, "log", "--first-parent", "--format=%H %ct").strip()
    commits: list[tuple[str, datetime]] = []
    for line in out.splitlines():
        sha, ct = line.split()
        commits.append((sha, datetime.fromtimestamp(int(ct), tz=timezone.utc)))
    return commits


def _diff_base(repo_path: Path, sha: str) -> str:
    """C^1 normally; the empty tree for a root commit, so root-vs-empty-tree diffs use
    the same code path as any other commit."""
    parents = gitrepo.rev_parents(repo_path, sha)
    return parents[0] if parents else gitrepo.EMPTY_TREE_SHA


def _added_lines(repo_path: Path, base: str, sha: str, exclude_paths: Sequence[str]) -> int:
    raw = gitrepo.run_bytes(
        repo_path, "diff", "--numstat", "-z", *_DIFF_FLAGS, base, sha
    )
    return _sum_added(_parse_numstat_z(raw), exclude_paths)


def _removed_ranges(diff_text: str) -> list[tuple[str, int, int]]:
    """(old_path, first_line, last_line) 1-based inclusive ranges of lines a `-U0` diff
    removed from their old-side path, keyed off each file block's `--- a/<old path>`."""
    ranges: list[tuple[str, int, int]] = []
    old_path: str | None = None
    for line in diff_text.splitlines():
        if line.startswith("--- "):
            match = _OLD_PATH_RE.match(line)
            raw_path = match.group("path") if match else None
            old_path = _unquote_path(raw_path) if raw_path else None
        elif line.startswith("@@ "):
            match = _HUNK_RE.match(line)
            if not match or old_path is None:
                continue
            start = int(match.group(1))
            length = int(match.group(2)) if match.group(2) is not None else 1
            if length == 0:
                continue  # pure insertion hunk -- nothing removed on the old side
            ranges.append((old_path, start, start + length - 1))
    return ranges


def _blame_origins(
    repo_path: Path,
    rev: str,
    path: str,
    line_range: tuple[int, int] | None = None,
    *,
    first_parent: bool = False,
) -> list[tuple[str, datetime, str]]:
    """(origin commit sha, origin committer-time UTC, path in the origin commit) of each
    line of `path` as of `rev`, optionally limited to the 1-based inclusive `line_range`.
    `git blame` follows renames on its own, so a line moved by an earlier `git mv` still
    reports the commit that actually introduced its content."""
    args = ["-c", "diff.renameLimit=32767", "blame", "--line-porcelain"]
    if first_parent:
        args.append("--first-parent")
    if line_range is not None:
        args += ["-L", f"{line_range[0]},{line_range[1]}"]
    raw = gitrepo.run_bytes(repo_path, *args, rev, "--", path)

    origins: list[tuple[str, datetime, str]] = []
    sha = filename = ""
    committed = 0
    # Split on "\n" only: file content may hold other line-break characters, and need not
    # be valid UTF-8.
    for line in raw.decode("utf-8", errors="replace").split("\n"):
        if line.startswith("\t"):  # the content line closes each record
            origins.append((sha, datetime.fromtimestamp(committed, tz=timezone.utc), filename))
        elif header := _BLAME_HEADER_RE.match(line):
            sha = header.group(1)
        elif line.startswith("committer-time "):
            committed = int(line.split(" ", 1)[1])
        elif line.startswith("filename "):
            filename = _unquote_path(line.split(" ", 1)[1])
    return origins


def main_rework(
    repo_path: Path,
    day: date,
    window_days: int,
    exclude_commits: Sequence[str] = (),
    exclude_paths: Sequence[str] = (),
) -> MainReworkResult:
    bounds = _window_bounds(day, window_days)
    commits = _first_parent_commits(repo_path)

    max_age = timedelta(days=window_days)

    young_removed = 0
    for sha, ts in commits:
        if not _in_window(ts, bounds) or _sha_excluded(sha, exclude_commits):
            continue
        base = _diff_base(repo_path, sha)
        diff_text = gitrepo.run_bytes(
            repo_path, "diff", "-U0", *_DIFF_FLAGS, base, sha
        ).decode("utf-8", errors="replace")  # file content need not be UTF-8
        for old_path, start, end in _removed_ranges(diff_text):
            if _is_excluded(old_path, exclude_paths):
                continue
            for origin_sha, origin_ts, _ in _blame_origins(
                repo_path, base, old_path, (start, end), first_parent=True
            ):
                if _sha_excluded(origin_sha, exclude_commits):
                    continue
                if ts - origin_ts <= max_age:  # age of the line when it was removed
                    young_removed += 1

    added_to_main = 0
    for sha, ts in commits:
        if not _in_window(ts, bounds) or _sha_excluded(sha, exclude_commits):
            continue
        base = _diff_base(repo_path, sha)
        added_to_main += _added_lines(repo_path, base, sha, exclude_paths)

    value = None if added_to_main == 0 else _round4(young_removed / added_to_main)
    return MainReworkResult(
        young_removed=young_removed,
        added_to_main=added_to_main,
        window_days=window_days,
        value=value,
    )
