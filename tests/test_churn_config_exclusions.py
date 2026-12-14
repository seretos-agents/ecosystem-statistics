"""R5 (#41) -- generated Unity files are excluded by the shipped `config/churn.yml`, from
both churn metrics. Loads the real config file, so these fail if a pattern is missing."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

from conftest import SyntheticRepo, numbered_lines

_CHURN_YML = Path(__file__).resolve().parents[1] / "config" / "churn.yml"

_MAT = "Assets/PartKit/Generated/Hull.mat"


def _exclude_paths() -> tuple[str, ...]:
    from ecosystem_statistics.config import load_churn_config

    return load_churn_config(_CHURN_YML).exclude_paths


def test_generated_unity_files_are_left_out_of_branch_churn(
    synthetic_repo: SyntheticRepo,
) -> None:
    repo = synthetic_repo
    repo.commit_file("README.md", "base\n", "initial commit on main")
    repo.branch("feature")
    repo.commit_file("src/code.py", numbered_lines("code", 4), "add code")
    repo.commit_file(_MAT, numbered_lines("mat", 50), "add generated material")
    repo.commit_file(_MAT, numbered_lines("regen", 50), "regenerate material")
    repo.commit_file("Assets/Code.cs.meta", numbered_lines("meta", 7), "add meta")
    # Under Generated/ but neither a material nor a meta file: still counted.
    repo.commit_file("Assets/PartKit/Generated/Notes.cs", numbered_lines("note", 2), "add notes")
    repo.checkout("main")
    merge_sha = repo.merge("feature", "Merge pull request #1 from feature")

    from ecosystem_statistics.churn import branch_churn

    result = branch_churn(repo.path, merge_sha, exclude_paths=_exclude_paths())

    assert result.gross_added == 6
    assert result.net_added == 6
    assert result.value == 0.0


def test_generated_unity_files_are_left_out_of_main_rework(
    synthetic_repo: SyntheticRepo,
) -> None:
    repo = synthetic_repo
    day0 = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    day10 = datetime(2024, 1, 11, 12, 0, 0, tzinfo=timezone.utc)
    repo.commit_file(_MAT, numbered_lines("mat", 30), "add material", when=day0)
    repo.commit_file("a.py", numbered_lines("a", 10), "add a.py", when=day0)
    repo.commit_file(_MAT, numbered_lines("mat", 15), "remove 15 mat lines", when=day10)
    repo.commit_file("a.py", numbered_lines("a", 9), "remove 1 line", when=day10)

    from ecosystem_statistics.churn import main_rework

    result = main_rework(
        repo.path, date(2024, 1, 11), window_days=21, exclude_paths=_exclude_paths()
    )

    assert result.young_removed == 1
    assert result.added_to_main == 10
    assert result.value == 0.1
