"""Payment terms, grouped by how complete they are.

Only Nawy publishes installment years — Property Finder publishes them for zero
projects — so 303 of 453 developers can never have them. Ranking those against
developers with a full plan compares a fragment to a whole and calls the
fragment better.
"""

import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_session
from api.main import app
from api.routes.insights import DOWN_PAYMENT_ONLY, FULL_TERMS
from api.security import require_api_key


class Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows

    def one(self):
        return (22.5, 7.0)


class FakeSession:
    """Returns developer rows shaped like the endpoint's SELECT:
    (name, projects, avg_dp, avg_years, with_years)."""

    def __init__(self, rows):
        self._rows = rows

    def scalar(self, stmt):
        if "max(availability.snapshot_at)" in str(stmt):
            return None
        return 100

    def execute(self, stmt):
        # The market-average query selects two aggregates and is read with .one()
        return Result(self._rows)

    def scalars(self, stmt):
        return Result([])


def _client(rows):
    app.dependency_overrides[require_api_key] = lambda: None
    app.dependency_overrides[get_session] = lambda: FakeSession(rows)
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clear():
    yield
    app.dependency_overrides.clear()


def _get(rows, query=""):
    return _client(rows).get(f"/insights/payment-terms{query}").json()


FULL = ("Nawy Dev", 10, 15.0, 8.0, 10)
PARTIAL = ("PF Dev", 12, 5.0, None, 0)


def test_a_developer_publishing_years_is_marked_as_full_terms():
    row = _get([FULL])["results"][0]

    assert row["terms_completeness"] == FULL_TERMS
    assert row["avg_installment_years"] == 8.0


def test_a_developer_without_years_is_marked_down_payment_only():
    row = _get([PARTIAL])["results"][0]

    assert row["terms_completeness"] == DOWN_PAYMENT_ONLY
    assert row["avg_installment_years"] is None


def test_missing_installment_years_stay_null_rather_than_zero():
    """0 would read as 'pays in full on day one', the opposite of unknown."""
    value = _get([PARTIAL])["results"][0]["avg_installment_years"]

    assert value is None
    assert value != 0


def test_full_terms_are_never_outranked_by_a_fragment():
    """PF Dev has the lower down payment and would top a naive easiest-first
    list, despite publishing half a plan."""
    results = _get([PARTIAL, FULL])["results"]

    assert [r["terms_completeness"] for r in results] == [FULL_TERMS, DOWN_PAYMENT_ONLY]


def test_every_average_carries_its_sample_size():
    """An average without its n is not a benchmark."""
    for row in _get([FULL, PARTIAL])["results"]:
        assert row["projects"] >= 1


def test_the_segments_are_counted_before_the_limit_truncates():
    """So a caller can see how much of the market each group represents even
    when the list is short."""
    rows = [FULL, PARTIAL, ("Other PF", 5, 9.0, None, 0)]

    body = _get(rows, "?limit=1")

    assert body["segments"] == {FULL_TERMS: 1, DOWN_PAYMENT_ONLY: 2}
    assert len(body["results"]) == 1


def test_the_note_warns_against_ranking_across_groups():
    assert "Do not rank across the two groups." in _get([FULL])["note"]


def test_no_developers_yields_no_rows_and_empty_segments():
    body = _get([])

    assert body["results"] == []
    assert body["segments"] == {FULL_TERMS: 0, DOWN_PAYMENT_ONLY: 0}


def test_a_group_can_be_requested_on_its_own():
    """The groups are unbalanced — 107 full-terms developers against a limit of
    100 — so without this the smaller group is reported in `segments` and
    unreachable in `results`."""
    body = _get([FULL, PARTIAL], f"?completeness={DOWN_PAYMENT_ONLY}")

    assert [r["developer"] for r in body["results"]] == ["PF Dev"]
    assert body["segments"] == {FULL_TERMS: 1, DOWN_PAYMENT_ONLY: 1}


def test_requesting_full_terms_excludes_the_fragments():
    body = _get([FULL, PARTIAL], f"?completeness={FULL_TERMS}")

    assert [r["developer"] for r in body["results"]] == ["Nawy Dev"]


def test_an_unknown_completeness_value_is_rejected():
    """Silently ignoring it would return both groups under a filtered heading."""
    response = _client([FULL]).get("/insights/payment-terms?completeness=nonsense")

    assert response.status_code == 422


def test_the_figures_are_read_from_columns_not_from_the_raw_payload():
    """These two figures used to be dug out of `projects.raw` with one JSON path
    per source, inside the SQL. A portal renaming either key emptied the
    endpoint silently; the collector owns those paths now."""
    from api.routes.insights import _down_payment, _installment_years
    from db.tables import Project

    assert _down_payment() is Project.down_payment_pct
    assert _installment_years() is Project.installment_years
