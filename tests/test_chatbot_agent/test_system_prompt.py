"""The assistant writes its own SQL, so every catalogue rule has to be stated.

Nothing in the code can apply a filter on its behalf. When retirement was added,
the API's shared scoping picked it up automatically and the assistant did not:
it answered "New Cairo: 538 projects" while the dashboard said 534, because the
four withdrawn ones were still being counted. These assert the prompt still
carries the two rules that keep the two answers the same.
"""

import pytest

from chatbot_agent.prompts import load_system_prompt


@pytest.fixture
def prompt() -> str:
    return load_system_prompt()


def test_the_prompt_states_the_deduplication_rule(prompt):
    assert "canonical_id IS NULL" in prompt


def test_the_prompt_states_the_retirement_rule(prompt):
    """A withdrawn project keeps its row; counting it disagrees with every chart."""
    assert "deleted_at IS NULL" in prompt


def test_the_two_rules_are_shown_applied_together(prompt):
    """Either one alone still produces a number the dashboard will not match."""
    assert "p.canonical_id IS NULL AND p.deleted_at IS NULL" in prompt


def test_the_prompt_says_areas_are_grouped_by_canonical_name(prompt):
    """One zone spelled two ways is two bars on a chart that should have one."""
    assert "COALESCE(ca.name, a.name)" in prompt
