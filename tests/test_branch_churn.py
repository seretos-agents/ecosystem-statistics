"""R1 — branch_churn per merged PR (plan #9).

`branch_churn = 1 - net_added/gross_added`: gross_added sums the "added" numstat column
over every non-merge commit between the merge's two parents (`M^1..M^2`), net_added counts
the lines of the merge-base diff `M^1...M^2` that blame attributes to those commits. A PR with fixup commits (added, then rewritten) should
show more gross churn than net — critique that reshaped code before it ever reached main.
"""

from __future__ import annotations

import subprocess

import pytest

from conftest import SyntheticRepo, make_fixup_branch, numbered_lines


def test_fixup_commits_yield_expected_churn(synthetic_repo: SyntheticRepo) -> None:
    repo = synthetic_repo
    repo.commit_file("README.md", "base\n", "initial commit on main")
    repo.branch("feature")

    make_fixup_branch(repo)

    # A commit on main after the fork, later merged back into the feature branch before
    # the final PR merge — must not inflate gross (excluded by the M^1..M^2 range, since
    # it's already an ancestor of M^1) or net (identical content in both trees at the end).
    repo.checkout("main")
    repo.commit_file("OTHER.md", "unrelated main note\n", "unrelated main commit")
    repo.checkout("feature")
    repo.merge("main", "merge main into feature")

    repo.checkout("main")
    merge_sha = repo.merge("feature", "Merge pull request #1 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha, exclude_paths=["package-lock.json"])

    assert result.gross_added == 16
    assert result.net_added == 12
    assert result.value == 0.25


def test_differently_shaped_pr_yields_independently_computed_churn(
    synthetic_repo: SyntheticRepo,
) -> None:
    """A second PR with a different commit shape and different expected numbers than
    `test_fixup_commits_yield_expected_churn` above -- a hardcoded/stub branch_churn that
    ignores its inputs and always returns 16/12/0.25 would pass that test but fail this
    one (test-critic F1)."""
    repo = synthetic_repo
    repo.commit_file("README.md", "base\n", "initial commit on main")
    repo.branch("feature")

    eight_lines = "\n".join(f"g{i}" for i in range(8)) + "\n"
    repo.commit_file("gadget.py", eight_lines, "c1: add 8 lines")

    rewritten = "\n".join(
        [f"g{i}-rewritten" for i in range(3)] + [f"g{i}" for i in range(3, 8)]
    ) + "\n"
    repo.commit_file("gadget.py", rewritten, "c2: rewrite 3 lines")

    repo.checkout("main")
    merge_sha = repo.merge("feature", "Merge pull request #2 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha, exclude_paths=["package-lock.json"])

    # gross: c1 adds 8, c2 replaces 3 (3 added) = 11. net: gadget.py is new to main, so
    # its final 8 lines are all "added" in the M^1..M^2 diff. value = 1 - 8/11 = 0.2727.
    assert result.gross_added == 11
    assert result.net_added == 8
    assert result.value == 0.2727


def test_gross_zero_yields_null_value(synthetic_repo: SyntheticRepo) -> None:
    """A merge whose branch contributed no non-merge commits between its two parents
    (e.g. a fork that only ever merged main back in, never adding its own content) has
    gross_added == 0 -- `value` must be null, not a ZeroDivisionError or a bogus 0/0."""
    repo = synthetic_repo
    repo.commit_file("README.md", "base\n", "initial commit on main")
    repo.branch("feature")

    repo.checkout("main")
    repo.commit_file("OTHER.md", "main moves on\n", "main moves on")

    repo.checkout("feature")
    repo.merge("main", "merge main into feature")

    repo.checkout("main")
    merge_sha = repo.merge("feature", "Merge pull request #3 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha, exclude_paths=["package-lock.json"])

    assert result.gross_added == 0
    assert result.net_added == 0
    assert result.value is None


# ---------------------------------------------------------------------------
# #41 -- main moves on after the branch forked: net_added counts only branch lines
# ---------------------------------------------------------------------------

_SHARED = [f"shared{i}" for i in range(20)]


def _text(lines: list[str]) -> str:
    return "".join(f"{line}\n" for line in lines)


def _fork_with_shared(repo: SyntheticRepo) -> None:
    repo.commit_file("shared.py", _text(_SHARED), "initial: shared.py on main")
    repo.branch("feature")
    repo.commit_file("feature.py", numbered_lines("feat", 6), "c1: add 6 lines")


def _rewrite_two_feature_lines(repo: SyntheticRepo) -> None:
    lines = [f"feat{i}-rewritten" for i in range(2)] + [f"feat{i}" for i in range(2, 6)]
    repo.commit_file("feature.py", _text(lines), "c2: rewrite 2 lines")


def _change_three(lines: list[str]) -> list[str]:
    return [f"{line}-changed" for line in lines[:3]] + lines[3:]


def test_main_moves_on_after_fork_net_counts_only_branch_lines(
    synthetic_repo: SyntheticRepo,
) -> None:
    repo = synthetic_repo
    _fork_with_shared(repo)
    _rewrite_two_feature_lines(repo)

    repo.checkout("main")
    repo.commit_file("shared.py", _text(_change_three(_SHARED[:10])), "main: delete 10, change 3")
    repo.commit_file("main_only.py", numbered_lines("main", 4), "main: add main_only.py")
    merge_sha = repo.merge("feature", "Merge pull request #1 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha)

    assert result.gross_added == 8
    assert result.net_added == 6
    assert result.value == 0.25


def test_main_merged_into_branch_midway_net_counts_only_branch_lines(
    synthetic_repo: SyntheticRepo,
) -> None:
    repo = synthetic_repo
    _fork_with_shared(repo)

    repo.checkout("main")
    repo.commit_file("shared.py", _text(_SHARED[:10]), "main: delete 10 lines")
    repo.checkout("feature")
    repo.merge("main", "merge main into feature")
    _rewrite_two_feature_lines(repo)

    repo.checkout("main")
    repo.commit_file("shared.py", _text(_change_three(_SHARED[:10])), "main: change 3 lines")
    merge_sha = repo.merge("feature", "Merge pull request #2 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha)

    assert result.gross_added == 8
    assert result.net_added == 6
    assert result.value == 0.25


def _merge_main_with_conflict(repo: SyntheticRepo, resolved: list[str]) -> None:
    """Merge main into the checked-out branch, expecting a conflict in shared.py, and
    commit `resolved` as the hand resolution."""
    with pytest.raises(subprocess.CalledProcessError):
        repo.merge("main", "merge main into feature")
    repo.write("shared.py", _text(resolved))
    repo.commit("merge main into feature (resolved by hand)")


def test_conflict_taking_one_line_from_each_side_counts_only_branch_line(
    synthetic_repo: SyntheticRepo,
) -> None:
    repo = synthetic_repo
    _fork_with_shared(repo)
    repo.commit_file(
        "shared.py", _text(["branch0", "branch1", *_SHARED[2:]]), "c2: change lines 1 and 2"
    )
    repo.checkout("main")
    repo.commit_file("shared.py", _text(["main0", "main1", *_SHARED[2:]]), "main: same lines")
    repo.checkout("feature")
    _merge_main_with_conflict(repo, ["branch0", "main1", *_SHARED[2:]])

    repo.checkout("main")
    merge_sha = repo.merge("feature", "Merge pull request #3 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha)

    assert result.gross_added == 8
    assert result.net_added == 7
    assert result.value == 0.125


def test_hand_resolved_midway_merge_lines_count_in_neither(
    synthetic_repo: SyntheticRepo,
) -> None:
    repo = synthetic_repo
    _fork_with_shared(repo)
    repo.commit_file("shared.py", _text(["branch0", *_SHARED[1:]]), "c2: change line 1")
    repo.checkout("main")
    repo.commit_file("shared.py", _text(["main0", *_SHARED[1:]]), "main: change line 1")
    repo.checkout("feature")
    _merge_main_with_conflict(repo, ["resolved by hand", "extra by hand", *_SHARED[1:]])

    repo.checkout("main")
    merge_sha = repo.merge("feature", "Merge pull request #4 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha)

    assert result.gross_added == 7
    assert result.net_added == 6
    assert result.value == 0.1429


def test_lines_changed_and_later_restored_are_not_net_added(
    synthetic_repo: SyntheticRepo,
) -> None:
    """A rewrite that the branch reverts is gross growth only: the merge-base diff does not
    list the restored lines, although blame attributes them to the reverting commit."""
    repo = synthetic_repo
    repo.commit_file("shared.py", _text(_SHARED), "initial: shared.py on main")
    repo.branch("feature")
    changed = [f"{line}-changed" for line in _SHARED[:10]] + _SHARED[10:]
    repo.commit_file("shared.py", _text(changed), "c1: change 10 lines")
    repo.commit_file("shared.py", _text([*_SHARED, "new"]), "c2: restore them, add 1 line")
    repo.checkout("main")
    merge_sha = repo.merge("feature", "Merge pull request #5 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha)

    assert result.gross_added == 21
    assert result.net_added == 1
    assert result.value == 0.9524


def test_restored_lines_do_not_stand_in_for_hand_written_merge_lines(
    synthetic_repo: SyntheticRepo,
) -> None:
    """The merge-base diff adds only the two lines hand-written in the midway merge, which
    count in neither number; the restored lines blame to the branch but are not added."""
    repo = synthetic_repo
    repo.commit_file("shared.py", _text(_SHARED), "initial: shared.py on main")
    repo.branch("feature")
    changed = [f"{line}-changed" for line in _SHARED[:10]] + _SHARED[10:]
    repo.commit_file("shared.py", _text(changed), "c1: change 10 lines")
    repo.commit_file("shared.py", _text(_SHARED), "c2: restore them")
    repo.checkout("main")
    repo.commit_file("OTHER.md", "main moves on\n", "main moves on")
    repo.checkout("feature")
    subprocess.run(
        ["git", "-C", str(repo.path), "merge", "-q", "--no-ff", "--no-commit", "main"],
        check=True,
        capture_output=True,
    )
    repo.write("shared.py", _text([*_SHARED, "extra by hand 1", "extra by hand 2"]))
    repo.commit("merge main into feature (two lines written by hand)")
    repo.checkout("main")
    merge_sha = repo.merge("feature", "Merge pull request #8 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha)

    assert result.gross_added == 20
    assert result.net_added == 0
    assert result.value == 1.0


def test_added_lines_resembling_diff_headers_are_counted(
    synthetic_repo: SyntheticRepo,
) -> None:
    """An added line starting with "++ " renders as "+++ ..." in a diff; it is content,
    not a file header."""
    repo = synthetic_repo
    repo.commit_file("README.md", "base\n", "initial commit on main")
    repo.branch("feature")
    repo.commit_file("my notes.txt", "++ b/other\n@@ -1 +1 @@\nlast\n", "c1: add 3 lines")
    repo.checkout("main")
    merge_sha = repo.merge("feature", "Merge pull request #9 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha)

    assert result.gross_added == 3
    assert result.net_added == 3


def test_submodule_pointer_changes_are_ignored(synthetic_repo: SyntheticRepo) -> None:
    """A gitlink has no lines to blame."""
    repo = synthetic_repo
    repo.commit_file("README.md", "base\n", "initial commit on main")
    repo.branch("feature")
    for digit in "12":
        subprocess.run(
            ["git", "-C", str(repo.path), "update-index", "--add", "--cacheinfo",
             f"160000,{digit * 40},vendor/sub"],
            check=True,
        )
        # Not `repo.commit`, whose `git add -A` would drop the never-checked-out gitlink.
        subprocess.run(
            ["git", "-C", str(repo.path), "-c", "user.name=t", "-c", "user.email=t@t",
             "commit", "-q", "-m", f"point submodule at {digit}"],
            check=True,
        )
    repo.checkout("main")
    merge_sha = repo.merge("feature", "Merge pull request #6 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha)

    assert result.gross_added == 0
    assert result.net_added == 0
    assert result.value is None


def test_non_utf8_content_is_counted(synthetic_repo: SyntheticRepo) -> None:
    repo = synthetic_repo
    repo.commit_file("README.md", "base\n", "initial commit on main")
    repo.branch("feature")
    (repo.path / "latin1.txt").write_bytes(b"Gr\xfc\xdfe\nx\x0cy\n")
    repo.commit("add a latin-1 file")
    repo.checkout("main")
    merge_sha = repo.merge("feature", "Merge pull request #7 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha)

    assert result.gross_added == 2
    assert result.net_added == 2
