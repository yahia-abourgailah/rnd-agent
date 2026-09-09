"""Coercion refuses unreadable values instead of inventing them.

Every case here is a shape a portal has actually sent or plausibly can: a
formatted number, a percentage sign, an empty string, or prose where a figure
belongs.
"""

import datetime

import pytest

from collect.coerce import CoercionError, as_bool, as_date, as_int, as_number, as_text


@pytest.mark.parametrize("value", [None, "", "   "])
def test_absent_values_are_none_not_errors(value):
    assert as_text(value) is None
    assert as_number(value) is None
    assert as_int(value) is None
    assert as_date(value) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [(1.5, 1.5), (15, 15.0), ("1,250.5", 1250.5), ("30%", 30.0), (" 7 ", 7.0)],
)
def test_numbers_survive_the_formatting_portals_apply(value, expected):
    assert as_number(value) == expected


def test_prose_where_a_number_belongs_raises():
    """'call for price' coerced to 0 would read as free on every cheapest-first view."""
    with pytest.raises(CoercionError):
        as_number("call for price")


def test_a_boolean_is_not_a_number():
    with pytest.raises(CoercionError):
        as_number(True)


def test_a_fractional_value_is_not_a_whole_number():
    with pytest.raises(CoercionError):
        as_int(2.5)


@pytest.mark.parametrize(("value", "expected"), [("yes", True), ("0", False), (1, True)])
def test_booleans_read_the_spellings_portals_use(value, expected):
    assert as_bool(value) is expected


def test_an_unknown_boolean_spelling_raises():
    with pytest.raises(CoercionError):
        as_bool("maybe")


def test_dates_accept_the_utc_suffix():
    assert as_date("2029-12-30T00:00:00Z") == datetime.date(2029, 12, 30)


def test_an_unparseable_date_raises():
    with pytest.raises(CoercionError):
        as_date("Q4 2029")
