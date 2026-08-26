"""The model turn: system prompt, the conversation so far, and the tools.

The conversation is trimmed to a token budget before it is sent. Only the model
input is bounded — the checkpoint keeps the full thread, so history stays
auditable and a later turn can still be replayed. Pruning the checkpoint instead
would trade a fixable cost for an unrecoverable one.
"""

from langchain_core.messages import SystemMessage
from langchain_core.messages.utils import count_tokens_approximately, trim_messages

from chatbot_agent.llm_client import get_llm_with_tools
from chatbot_agent.prompts import load_system_prompt
from chatbot_agent.state import State
from config.settings import settings

SYSTEM_PROMPT = SystemMessage(content=load_system_prompt())


def recent_context(messages: list) -> list:
    """The tail of the conversation that fits the budget.

    `start_on="human"` and `end_on=("human", "tool")` keep the window valid for
    the model: a window opening on a tool result, or closing on an assistant
    message with unanswered tool calls, is rejected by the OpenAI-compatible API
    rather than merely being unhelpful.

    The system prompt is excluded here and prepended by the caller, so the
    instructions survive trimming no matter how long the thread gets.
    """
    return trim_messages(
        messages,
        max_tokens=settings.chatbot_context_tokens,
        token_counter=count_tokens_approximately,
        strategy="last",
        start_on="human",
        end_on=("human", "tool"),
        include_system=False,
        allow_partial=False,
    )


def chatbot(state: State) -> dict:
    context = recent_context(state["messages"])
    response = get_llm_with_tools().invoke([SYSTEM_PROMPT, *context])
    return {"messages": [response]}
