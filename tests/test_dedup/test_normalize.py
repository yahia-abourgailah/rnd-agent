"""Name normalisation for matching — the match key, not display text.

Sources spell the same place differently, and the normaliser is what makes those
one key. Each case here is a real pair from the catalogue.
"""

from dedup.normalize import normalize_area_name, normalize_name


def test_an_ordinal_and_its_bare_number_are_one_place():
    """"6th of October City" and "6 October City" are the same zone. They stayed
    apart at a token_sort_ratio of 78 — below the 90 threshold — because "of"
    was not noise and "6th" was not folded, splitting 296 projects across two
    canonical rows."""
    assert normalize_area_name("6th of October City") == normalize_area_name("6 October City")


def test_of_is_dropped_like_other_articles():
    """The noise list already dropped "the" and "and"; "of" was missing."""
    assert normalize_name("Bank of Alexandria") == "bank alexandria"


def test_ordinals_fold_for_developers_too():
    assert normalize_name("21st Development") == "21"


def test_a_different_number_is_a_different_place():
    """Folding the suffix must not fold the number: 1st and 5th Settlement are
    distinct districts of New Cairo."""
    assert normalize_area_name("1st Settlement") != normalize_area_name("5th Settlement")


def test_a_word_ending_in_a_number_suffix_is_untouched():
    """Only a bare digits-plus-suffix token folds — "north" and "myth" must
    survive intact."""
    assert normalize_area_name("Myth North") == "myth north"
