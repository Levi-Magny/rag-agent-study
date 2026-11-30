"""Conservative byte-based estimates for text budgets.

These are not model tokenizer counts. UTF-8 bytes are used as a simple,
language-independent proxy; provider accounting and message framing may differ.
"""

import json
from typing import Any, Literal, TypedDict


class ConversationMessage(TypedDict):
    """A client-supplied conversation message."""

    role: Literal["user", "assistant"]
    content: str


def estimate_text_tokens(text: str) -> int:
    """Estimate text size using one token per UTF-8 byte."""
    return len(text.encode("utf-8"))


def estimate_json_tokens(value: Any) -> int:
    """Estimate a serialized request or message, including roles and fields."""
    return estimate_text_tokens(
        json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    )


def truncate_text(text: str, budget: int) -> str:
    """Return a UTF-8-safe prefix within the estimated text budget."""
    return text.encode("utf-8")[:budget].decode("utf-8", errors="ignore")


def recent_history(
    history: list[ConversationMessage], budget: int
) -> list[ConversationMessage]:
    """Keep the newest complete user/assistant pairs within the budget.

    Args:
        history: Alternating complete user/assistant pairs, oldest first.
        budget: Maximum estimated size, including JSON roles and structure.

    Returns:
        A contiguous suffix of complete pairs in chronological order.
    """
    selected: list[ConversationMessage] = []
    for index in range(len(history) - 2, -1, -2):
        candidate = history[index:index + 2] + selected
        if estimate_json_tokens(candidate) > budget:
            break
        selected = candidate
    return selected
