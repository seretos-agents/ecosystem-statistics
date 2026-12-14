"""Additional edge-case coverage (plan #14) for `ecosystem_statistics.throughput`'s pure
`daily_samples`/`summarize` pair, built directly from `escalations.IssueHistory` (no
GitHub I/O, no `collect` CLI -- mirroring `test_rounds.py`'s (#12) and
`test_regression_chains.py`'s (#13) structure).

Importing `ecosystem_statistics.throughput` is the deliberate RED for this file (mirroring
plan #12's `test_rounds.py`: "Importing ecosystem_statistics.rounds is the deliberate RED
for this file") -- `throughput.py` is pure, brand-new, and not created until the implement
phase. Its import comes first, so `ModuleNotFoundError: ecosystem_statistics.throughput`
is what actually surfaces, even though this file also relies on `IssueHistory` gaining
`created_at`/`state_reason`/`title` fields that don't exist on today's `escalations.py`
either -- neither change lands before the implement phase.

Each test below isolates exactly one of plan #14's worked edge cases (round 3, "Test /
verification strategy", "Additional edge-case coverage"), not guessed.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from conftest import adev_event_block, escaped, fenced

import ecosystem_statistics.throughput as throughput
from ecosystem_statistics.escalations import IssueHistory

D = date(2024, 3, 5)
D1 = date(2024, 3, 4)
D2 = date(2024, 3, 5)


def _ts(day: date, hour: int, minute: int) -> str:
    return f"{day.isoformat()}T{hour:02d}:{minute:02d}:00Z"


def _released(package_line: str) -> str:
    return f"## Released (gatekeeper)\n\nPackage: {package_line}\nChecked: n/a.\n"


def _summarize_days(issues: list[IssueHistory], days: list[date], merged_prs: dict) -> dict:
    per_day = throughput.daily_samples(issues, days, merged_prs)
    return throughput.summarize([per_day[day] for day in days])


# ---------------------------------------------------------------------------
# Pipeline classification: "pipeline" means "ever had a ci-green", independent of
# ordering against closed_at and independent of the close reason.
# ---------------------------------------------------------------------------


def test_ci_green_after_closed_at_still_counts_as_pipeline() -> None:
    issue = IssueHistory(
        number=10,
        created_at=_ts(D, 0, 0),
        closed_at=_ts(D, 10, 0),
        state_reason="completed",
        comments=((_ts(D, 14, 0), adev_event_block("ci-green")),),
    )

    result = _summarize_days([issue], [D], {})

    assert result["closed"]["completed"] == 1
    assert result["closed"]["pipeline"] == 1
    assert result["closed"]["manual"] == 0


def test_not_planned_close_with_ci_green_counts_as_pipeline() -> None:
    """The ticket's "geschlossen ohne je ein ci-green" definition sets no restriction on
    the close reason -- a not_planned close with a ci-green is still pipeline, not
    manual (plan #14 round 3's widened pipeline/manual split)."""
    issue = IssueHistory(
        number=11,
        created_at=_ts(D, 0, 0),
        closed_at=_ts(D, 10, 0),
        state_reason="not_planned",
        comments=((_ts(D, 5, 0), adev_event_block("ci-green")),),
    )

    result = _summarize_days([issue], [D], {})

    assert result["closed"]["not_planned"] == 1
    assert result["closed"]["pipeline"] == 1
    assert result["closed"]["manual"] == 0


def test_close_with_unrecognized_state_reason_counts_as_other() -> None:
    """Distinguishes the `other` bucket from a hardcoded 0 (test-critic round 1, note
    2): every close in the driving-test fixture is `completed`/`not_planned`, so a
    hardcoded `other: 0` would pass there too -- this ticket's `state_reason` is
    neither."""
    issue = IssueHistory(
        number=25,
        created_at=_ts(D, 0, 0),
        closed_at=_ts(D, 5, 0),
        state_reason="duplicate",
        comments=(),
    )

    result = _summarize_days([issue], [D], {})

    assert result["closed"] == {
        "completed": 0,
        "not_planned": 0,
        "other": 1,
        "pipeline": 0,
        "manual": 1,
    }


# ---------------------------------------------------------------------------
# ci_green_to_done fallback: merged PR, else closed_at, else no sample.
# ---------------------------------------------------------------------------


def test_ci_green_to_done_falls_back_to_closed_at_when_pr_not_in_merged_prs() -> None:
    issue = IssueHistory(
        number=12,
        created_at=_ts(D, 0, 0),
        closed_at=_ts(D, 12, 0),
        state_reason="completed",
        comments=((_ts(D, 8, 0), adev_event_block("ci-green", pr="99")),),
    )

    result = _summarize_days([issue], [D], {})

    assert result["stages"]["ci_green_to_done"] == {"n": 1, "median": 4.0, "p90": 4.0}


def test_ci_green_to_done_has_no_sample_while_ticket_is_still_open() -> None:
    issue = IssueHistory(
        number=13,
        created_at=_ts(D, 0, 0),
        closed_at=None,
        state_reason=None,
        comments=((_ts(D, 8, 0), adev_event_block("ci-green", pr="99")),),
    )

    result = _summarize_days([issue], [D], {})

    assert result["stages"]["ci_green_to_done"]["n"] == 0


def test_ci_green_to_done_uses_merged_at_when_pr_is_in_merged_prs() -> None:
    """Distinguishes the `merged_prs` branch from the `closed_at` fallback (test-critic
    round 1, note 1): the driving-test fixture's only merged-PR case (#1) has
    `merged_at` and `closed_at` coincide, so a naive implementation that ignores
    `merged_prs`/`pr:` entirely and always ends at `closed_at` would also pass it. Here
    `merged_at` (D 10:00) and `closed_at` (D 20:00) differ, so only a real `merged_prs`
    lookup gives the expected 2h sample instead of 12h."""
    issue = IssueHistory(
        number=24,
        created_at=_ts(D, 0, 0),
        closed_at=_ts(D, 20, 0),
        state_reason="completed",
        comments=((_ts(D, 8, 0), adev_event_block("ci-green", pr="42")),),
    )
    merged_prs = {42: datetime(D.year, D.month, D.day, 10, 0, tzinfo=timezone.utc)}

    result = _summarize_days([issue], [D], merged_prs)

    assert result["stages"]["ci_green_to_done"] == {"n": 1, "median": 2.0, "p90": 2.0}


def test_ci_green_to_done_falls_back_to_closed_at_when_pr_is_empty() -> None:
    issue = IssueHistory(
        number=14,
        created_at=_ts(D, 0, 0),
        closed_at=_ts(D, 9, 30),
        state_reason="completed",
        comments=((_ts(D, 8, 0), adev_event_block("ci-green")),),
    )

    result = _summarize_days([issue], [D], {})

    assert result["stages"]["ci_green_to_done"] == {"n": 1, "median": 1.5, "p90": 1.5}


# ---------------------------------------------------------------------------
# Parsing edge cases.
# ---------------------------------------------------------------------------


def test_plain_released_without_gatekeeper_suffix_is_not_counted() -> None:
    issue = IssueHistory(
        number=15,
        created_at=_ts(D, 0, 0),
        closed_at=None,
        state_reason=None,
        comments=((_ts(D, 5, 0), "## Released\n\nShipped, no gatekeeper heading here.\n"),),
    )

    result = _summarize_days([issue], [D], {})

    assert result["events"]["released"] == 0
    assert result["stages"]["created_to_released"]["n"] == 0
    assert result["packages"]["total"] == 0


def test_started_without_earlier_released_still_counts_as_event_but_gives_no_sample() -> None:
    issue = IssueHistory(
        number=16,
        created_at=_ts(D, 0, 0),
        closed_at=None,
        state_reason=None,
        comments=((_ts(D, 3, 0), adev_event_block("started")),),
    )

    result = _summarize_days([issue], [D], {})

    assert result["events"]["started"] == 1
    assert result["stages"]["released_to_started"]["n"] == 0


def test_fenced_and_escaped_pr_opened_are_both_recognised() -> None:
    fenced_issue = IssueHistory(
        number=17,
        created_at=_ts(D, 0, 0),
        closed_at=None,
        state_reason=None,
        comments=(
            (_ts(D, 1, 0), adev_event_block("started")),
            (_ts(D, 2, 0), fenced(adev_event_block("pr-opened"))),
        ),
    )
    escaped_issue = IssueHistory(
        number=18,
        created_at=_ts(D, 0, 0),
        closed_at=None,
        state_reason=None,
        comments=(
            (_ts(D, 1, 0), adev_event_block("started")),
            (_ts(D, 2, 0), escaped(adev_event_block("pr-opened"))),
        ),
    )

    result = _summarize_days([fenced_issue, escaped_issue], [D], {})

    assert result["stages"]["started_to_pr_opened"] == {"n": 2, "median": 1.0, "p90": 1.0}


def test_package_line_parses_with_en_dash_and_with_hyphen() -> None:
    en_dash_issue = IssueHistory(
        number=19,
        created_at=_ts(D, 0, 0),
        closed_at=None,
        state_reason=None,
        comments=((_ts(D, 0, 0), _released("single #19 – single")),),
    )
    hyphen_issue = IssueHistory(
        number=20,
        created_at=_ts(D, 0, 0),
        closed_at=None,
        state_reason=None,
        comments=((_ts(D, 0, 0), _released("single #20 - single")),),
    )

    result = _summarize_days([en_dash_issue, hyphen_issue], [D], {})

    assert result["packages"]["total"] == 2
    assert result["packages"]["by_reason"] == {"single": 2}


# ---------------------------------------------------------------------------
# summarize: pooling across days, not just within one day.
# ---------------------------------------------------------------------------


def test_summarize_pools_samples_across_days_for_median() -> None:
    """Ticket #21's cycle gives a 1h sample on D1; #22 and #23 give 3h and 5h samples on
    D2 -- summarize([day1, day2]) must pool all three into one median (3.0), not compute
    a median per day and merge those (plan #14: "summarize of ([1h], [3h, 5h]) gives
    median 3.0")."""
    one_hour = IssueHistory(
        number=21,
        created_at=_ts(D1, 0, 0),
        closed_at=None,
        state_reason=None,
        comments=((_ts(D1, 1, 0), _released("single #21 — single")),),
    )
    three_hours = IssueHistory(
        number=22,
        created_at=_ts(D2, 0, 0),
        closed_at=None,
        state_reason=None,
        comments=((_ts(D2, 3, 0), _released("single #22 — single")),),
    )
    five_hours = IssueHistory(
        number=23,
        created_at=_ts(D2, 0, 0),
        closed_at=None,
        state_reason=None,
        comments=((_ts(D2, 5, 0), _released("single #23 — single")),),
    )

    per_day = throughput.daily_samples([one_hour, three_hours, five_hours], [D1, D2], {})
    result = throughput.summarize([per_day[D1], per_day[D2]])

    assert result["stages"]["created_to_released"]["n"] == 3
    assert result["stages"]["created_to_released"]["median"] == 3.0


# ---------------------------------------------------------------------------
# #42: a `completed` close inherits the ci-green of the package id ticket named by a
# Released `Package:` line.
# ---------------------------------------------------------------------------


def _package_ticket(number: int, *comments: tuple[str, str]) -> IssueHistory:
    return IssueHistory(
        number=number, created_at=_ts(D1, 0, 0), closed_at=None, comments=comments
    )


def _child(
    *comments: tuple[str, str], state_reason: str | None = "completed"
) -> IssueHistory:
    return IssueHistory(
        number=11,
        created_at=_ts(D1, 0, 0),
        closed_at=_ts(D, 10, 0),
        state_reason=state_reason,
        comments=comments,
    )


def _green(hour: int, minute: int = 0) -> tuple[str, str]:
    return (_ts(D, hour, minute), adev_event_block("ci-green"))


def _link(hour: int, package_line: str, minute: int = 0) -> tuple[str, str]:
    return (_ts(D, hour, minute), _released(package_line))


_EPIC = "epic #10 (children #11) — collision"


def _closed_counts(issues: list[IssueHistory], **kwargs) -> tuple[int, int]:
    closed = throughput.daily_samples(issues, [D], {}, **kwargs)[D].closed
    return closed["pipeline"], closed["manual"]


def test_child_inherits_through_its_own_released_comment() -> None:
    child = _child(_link(8, "epic #10 — collision"))

    assert _closed_counts([child, _package_ticket(10, _green(9))]) == (1, 0)


def test_bundle_member_inherits() -> None:
    package = _package_ticket(5, _link(8, "bundle #5 — collision"), _green(9))
    child = _child(_link(8, "bundle #5 — collision"))

    assert _closed_counts([child, package]) == (1, 0)


def test_link_and_ci_green_at_the_moment_of_the_close_still_inherit() -> None:
    package = _package_ticket(10, _link(10, _EPIC), _green(10))

    assert _closed_counts([_child(), package]) == (1, 0)


@pytest.mark.parametrize(
    ("link", "green"),
    [(_link(10, _EPIC, minute=1), _green(9)), (_link(8, _EPIC), _green(10, 1))],
    ids=["released-after-close", "ci-green-after-close"],
)
def test_nothing_after_the_close_is_inherited(
    link: tuple[str, str], green: tuple[str, str]
) -> None:
    assert _closed_counts([_child(), _package_ticket(10, link, green)]) == (0, 1)


@pytest.mark.parametrize("state_reason", ["not_planned", "duplicate", None])
def test_only_completed_closes_inherit(state_reason: str | None) -> None:
    package = _package_ticket(10, _link(8, _EPIC), _green(9))

    assert _closed_counts([_child(state_reason=state_reason), package]) == (0, 1)


def test_package_histories_are_looked_up_but_never_counted() -> None:
    epic = IssueHistory(
        number=10,
        title="chore(deps): epic",
        created_at=_ts(D, 0, 0),
        closed_at=_ts(D, 11, 0),
        state_reason="completed",
        comments=(_link(8, _EPIC), _green(9)),
    )

    with_lookup = throughput.daily_samples([_child()], [D], {}, package_histories=[epic])[D]
    without = throughput.daily_samples([_child()], [D], {})[D]

    assert with_lookup.closed == {
        "completed": 1, "not_planned": 0, "other": 0, "pipeline": 1, "manual": 0,
    }
    assert with_lookup.events == without.events
    assert with_lookup.packages == ()
    assert with_lookup.dependency_bumps == without.dependency_bumps
    assert with_lookup.samples == without.samples


def test_uninherited_closes_lists_only_in_window_manual_completed_closes() -> None:
    package = _package_ticket(10, _link(8, _EPIC), _green(9))
    manual = IssueHistory(
        number=12, closed_at=_ts(D, 10, 0), state_reason="completed", comments=()
    )
    outside = IssueHistory(
        number=13, closed_at=_ts(D1, 10, 0), state_reason="completed", comments=()
    )
    dropped = IssueHistory(
        number=14, closed_at=_ts(D, 10, 0), state_reason="not_planned", comments=()
    )

    result = throughput.uninherited_closes([package, _child(), manual, outside, dropped], [D])

    assert [issue.number for issue in result] == [12]
