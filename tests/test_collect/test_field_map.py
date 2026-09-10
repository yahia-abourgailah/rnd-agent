"""Payment terms are read through each source's declared paths.

The paths these tests exercise are the live ones: Nawy states its instalment
figures at the top level of a record, Property Finder its down payment share.
"""

from collect.field_map import PaymentTermsMap, read_terms, walk
from collect.property_finder import PAYMENT_TERMS as PROPERTY_FINDER_TERMS
from collect.scraper_db import NAWY_PAYMENT_TERMS as NAWY_TERMS


def test_walk_returns_none_for_a_path_the_record_does_not_have():
    assert walk({"developerPlan": {}}, "developerPlan.downPaymentPercentage") is None
    assert walk({"developerPlan": None}, "developerPlan.downPaymentPercentage") is None


def test_nawy_terms_come_from_the_top_level_of_the_record():
    """`min_installments` is the monthly payment, despite the plural."""
    record = {"max_installment_years": 9, "min_installments": 229583}

    terms, problems = read_terms(record, NAWY_TERMS)

    assert (terms.installment_years, terms.monthly_installment) == (9.0, 229583.0)
    assert problems == []


def test_nawy_declares_no_down_payment_path():
    """Nawy publishes an amount rather than a share, so the share is computed
    from the price instead of read (collect.scraper_db._down_payment_pct)."""
    assert NAWY_TERMS.down_payment_pct is None


def test_property_finder_terms_come_from_the_top_level():
    terms, problems = read_terms({"downPaymentPercentage": 5}, PROPERTY_FINDER_TERMS)

    assert terms.down_payment_pct == 5.0
    assert problems == []


def test_a_field_the_source_does_not_publish_is_none_not_zero():
    """An unpublished monthly instalment is missing data, not a free plan."""
    terms, problems = read_terms({"downPaymentPercentage": 5}, PROPERTY_FINDER_TERMS)

    assert terms.monthly_installment is None
    assert terms.installment_years is None
    assert problems == []


def test_an_unreadable_figure_is_reported_and_left_null():
    record = {"max_installment_years": "on request"}

    terms, problems = read_terms(record, NAWY_TERMS)

    assert terms.installment_years is None
    assert [p.field for p in problems] == ["installment_years"]
    assert "on request" in problems[0].reason


def test_a_down_payment_outside_nought_to_a_hundred_is_not_a_percentage():
    """A price landing in the percentage field would put a 6,000,000% down
    payment on the financing benchmark."""
    record = {"downPaymentPercentage": 6_000_000}

    terms, problems = read_terms(record, PaymentTermsMap(down_payment_pct="downPaymentPercentage"))

    assert terms.down_payment_pct is None
    assert problems[0].field == "down_payment_pct"
