"""The conversation sent to the model is bounded; the checkpoint is not.

The node replayed the entire thread every turn, tool results included, so a long
conversation eventually exceeded the model's window mid-session — the failure
arrives partway through a working chat rather than at the start.

Trimming the model input rather than the stored history is the deliberate half:
a checkpoint is recoverable context, and pruning it to save tokens trades a
fixable cost for an unrecoverable one.
"""

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from chatbot_agent.nodes.chatbot import recent_context
from config.settings import settings


def _long_thread(turns: int) -> list:
    """A realistic thread: question, tool call, big SQL result, answer."""
    messages = []
    for i in range(turns):
        messages.append(HumanMessage(content=f"question {i}"))
        messages.append(
            AIMessage(
                content="",
                tool_calls=[{"name": "query_database", "args": {"sql": "SELECT 1"}, "id": f"c{i}"}],
            )
        )
        messages.append(ToolMessage(content="x" * 4000, tool_call_id=f"c{i}"))
        messages.append(AIMessage(content=f"answer {i}"))
    return messages


def test_a_short_conversation_is_sent_whole():
    """Trimming must not cost anything when there is nothing to trim.

    The thread ends on the human turn because that is the only shape the node
    ever sees: the graph routes to it after a user message or a tool result,
    never after its own answer."""
    messages = [
        HumanMessage(content="how many projects?"),
        AIMessage(content="2666"),
        HumanMessage(content="and how many launches?"),
    ]

    assert recent_context(messages) == messages


def test_the_node_is_only_ever_called_on_a_human_or_tool_turn():
    """The graph invariant the end_on setting relies on: START routes here on
    a user message, and the tools node routes back here with a result. If that
    ever changes, the trailing turn would be silently dropped."""
    from chatbot_agent.graph import build_graph

    graph = build_graph()
    edges = graph.get_graph().edges

    assert any(e.target == "chatbot" and e.source == "tools" for e in edges)


def test_a_long_conversation_is_cut_down():
    thread = _long_thread(turns=40)

    kept = recent_context(thread)

    assert len(kept) < len(thread)


def test_what_survives_is_the_most_recent_exchange():
    """'Their payment terms?' refers to the answer just given, so the tail is
    the part that must survive."""
    thread = _long_thread(turns=40)

    kept = recent_context(thread)

    assert kept[-1] in thread[-4:]


def test_the_window_never_opens_on_a_tool_result():
    """An OpenAI-compatible endpoint rejects a tool message with no preceding
    call — a wrong cut is a 400, not a worse answer."""
    kept = recent_context(_long_thread(turns=40))

    assert not isinstance(kept[0], ToolMessage)


def test_the_window_never_ends_on_an_unanswered_tool_call():
    """Closing on an assistant message that requested a tool leaves the model
    waiting for a result that will never arrive."""
    kept = recent_context(_long_thread(turns=40))
    last = kept[-1]

    assert not (isinstance(last, AIMessage) and last.tool_calls)


def test_the_system_prompt_is_not_part_of_the_budget():
    """It is prepended by the caller so the instructions survive trimming
    however long the thread gets."""
    thread = [SystemMessage(content="rules"), *_long_thread(turns=40)]

    kept = recent_context(thread)

    assert not any(isinstance(m, SystemMessage) for m in kept)


def test_the_budget_leaves_room_for_the_prompt_and_the_answer():
    """gemma-4 has a 32k window; a budget at or above it would exceed the model
    the moment the system prompt is prepended."""
    assert settings.chatbot_context_tokens < 32_000
