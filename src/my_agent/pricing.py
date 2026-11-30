"""Verified Bedrock prices and request-local usage accounting."""

from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from typing import Any, Iterator

REGION = "us-east-1"
CHECKED_AT = "2026-11-22"
CLAUDE_SOURCE = (
    "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/"
    "AmazonBedrockFoundationModels/current/us-east-1/index.json"
)
TITAN_SOURCE = (
    "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/"
    "AmazonBedrock/current/us-east-1/index.json"
)

# USD per million tokens, standard on-demand, US geographic inference profiles.
MODELS: dict[str, dict[str, Any]] = {
    "us.anthropic.claude-haiku-4-5-20251001-v1:0": {
        "name": "Claude Haiku 4.5",
        "input": "1.10", "output": "5.50", "cache_read": "0.11",
        "cache_write_5m": "1.375", "cache_write_1h": "2.20",
    },
    "us.anthropic.claude-sonnet-4-5-20250929-v1:0": {
        "name": "Claude Sonnet 4.5",
        "input": "3.30", "output": "16.50", "cache_read": "0.33",
        "cache_write_5m": "4.125", "cache_write_1h": "6.60",
    },
    "us.anthropic.claude-sonnet-4-6": {
        "name": "Claude Sonnet 4.6",
        "input": "3.30", "output": "16.50", "cache_read": "0.33",
        "cache_write_5m": "4.125", "cache_write_1h": "6.60",
        "checked_at": "2026-11-28",
    },
}
TITAN_MODEL = "amazon.titan-embed-text-v2:0"
TITAN_INPUT = "0.02"


def catalog() -> dict[str, Any]:
    """Return the public snapshot of verified prices."""
    return {
        "region": REGION, "currency": "USD", "unit": "1M tokens",
        "inference": "standard on-demand", "checked_at": CHECKED_AT,
        "claude_source": CLAUDE_SOURCE, "embedding_source": TITAN_SOURCE,
        "models": [
            {"id": model_id, **prices} for model_id, prices in MODELS.items()
        ],
        "embedding": {"id": TITAN_MODEL, "input": TITAN_INPUT},
    }


def _tokens(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _has_cache_control(value: Any) -> bool:
    if isinstance(value, dict):
        return "cache_control" in value or any(
            _has_cache_control(item) for item in value.values()
        )
    if isinstance(value, list):
        return any(_has_cache_control(item) for item in value)
    return False


class UsageTracker:
    """Collect provider counts for one synchronous query, without shared totals."""

    def __init__(self, model_id: str, region: str) -> None:
        self.model_id = model_id
        self.region = region
        self.calls: list[dict[str, Any]] = []

    def claude(
        self,
        model_id: str,
        operation: str,
        usage: dict[str, Any],
        request: dict[str, Any] | None = None,
    ) -> None:
        """Record one Messages API response, including cache counters."""
        # These catalog models do not support implicit prompt caching.
        no_cache = (
            model_id in MODELS
            and request is not None
            and not _has_cache_control(request)
        )
        cache_default = 0 if no_cache else None
        self.calls.append({
            "kind": "claude", "operation": operation, "model_id": model_id,
            "input_tokens": _tokens(usage.get("input_tokens")),
            "output_tokens": _tokens(usage.get("output_tokens")),
            "cache_read_input_tokens": _tokens(
                usage.get("cache_read_input_tokens", cache_default)
            ),
            "cache_creation_input_tokens": _tokens(
                usage.get("cache_creation_input_tokens", cache_default)
            ),
            "cache_creation": usage.get("cache_creation"),
        })

    def embedding(self, model_id: str, tokens: Any) -> None:
        """Record a single embedding invocation, including tool invocations."""
        self.calls.append({
            "kind": "embedding", "operation": "embedding",
            "model_id": model_id, "input_tokens": _tokens(tokens),
        })

    def report(self) -> dict[str, Any]:
        """Return a cost only if all required counters and prices are known."""
        reasons: list[str] = []
        total = Decimal(0)
        if self.region != REGION:
            reasons.append("unpriced_region")
        if not any(call["kind"] == "claude" for call in self.calls):
            reasons.append("claude_usage_not_observed")
        if not any(call["kind"] == "embedding" for call in self.calls):
            reasons.append("embedding_usage_not_observed")
        for call in self.calls:
            if call["kind"] == "embedding":
                if call["model_id"] != TITAN_MODEL:
                    reasons.append("unpriced_embedding_model")
                elif call["input_tokens"] is None:
                    reasons.append("embedding_tokens_unavailable")
                else:
                    total += Decimal(call["input_tokens"]) * Decimal(TITAN_INPUT)
                continue
            prices = MODELS.get(call["model_id"])
            if prices is None:
                reasons.append("unpriced_claude_model")
                continue
            fields = (
                ("input_tokens", "input"), ("output_tokens", "output"),
                ("cache_read_input_tokens", "cache_read"),
            )
            for field, price in fields:
                count = call[field]
                if count is None:
                    reasons.append(f"{field}_unavailable")
                else:
                    total += Decimal(count) * Decimal(prices[price])
            written = call["cache_creation_input_tokens"]
            if written is None:
                reasons.append("cache_creation_input_tokens_unavailable")
            elif written:
                breakdown = call["cache_creation"]
                if isinstance(breakdown, dict):
                    five = _tokens(breakdown.get("ephemeral_5m_input_tokens"))
                    hour = _tokens(breakdown.get("ephemeral_1h_input_tokens"))
                else:
                    five = hour = None
                if five is None or hour is None or five + hour != written:
                    reasons.append("cache_write_ttl_unavailable")
                else:
                    total += Decimal(five) * Decimal(prices["cache_write_5m"])
                    total += Decimal(hour) * Decimal(prices["cache_write_1h"])
        complete = not reasons
        return {
            "model_id": self.model_id, "region": self.region, "currency": "USD",
            "complete": complete,
            "estimated_cost_usd": str(total / Decimal(1_000_000)) if complete else None,
            "incomplete_reasons": list(dict.fromkeys(reasons)),
            "calls": self.calls, "price_checked_at": CHECKED_AT,
        }


_active: ContextVar[UsageTracker | None] = ContextVar("query_usage", default=None)


@contextmanager
def track_query(model_id: str, region: str) -> Iterator[UsageTracker]:
    """Isolate a query's model choice and usage, restoring any outer context."""
    tracker = UsageTracker(model_id, region)
    token = _active.set(tracker)
    try:
        yield tracker
    finally:
        _active.reset(token)


def current_tracker() -> UsageTracker | None:
    """Return the tracker for this execution context, if any."""
    return _active.get()
