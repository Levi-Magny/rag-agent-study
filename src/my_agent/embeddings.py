"""Bedrock embeddings with per-invocation token usage logging."""

import logging
from typing import Any

from langchain_aws import BedrockEmbeddings

from my_agent.token_budget import estimate_json_tokens
from my_agent.pricing import current_tracker

logger = logging.getLogger(__name__)


class LoggedBedrockEmbeddings(BedrockEmbeddings):
    """Log synchronous embedding calls without logging their input text."""

    def _invoke_model(
        self, input_body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Invoke the embedding model and log available token counts."""
        body = {**(input_body or {}), **(self.model_kwargs or {})}
        estimate = estimate_json_tokens(body)
        try:
            response = super()._invoke_model(input_body=body)
        except Exception:
            tracker = current_tracker()
            if tracker:
                tracker.embedding(self.model_id, None)
            logger.warning(
                "bedrock_embedding_call_failed model=%s "
                "estimated_request_tokens=%s",
                self.model_id,
                estimate,
            )
            raise
        usage = response.get("usage")
        if not isinstance(usage, dict):
            usage = {}
        tracker = current_tracker()
        if tracker:
            tracker.embedding(
                self.model_id,
                response.get("inputTextTokenCount", usage.get("input_tokens")),
            )
        logger.info(
            "bedrock_embedding_call model=%s estimated_request_tokens=%s "
            "input_tokens=%s output_tokens=%s",
            self.model_id,
            estimate,
            response.get("inputTextTokenCount", usage.get("input_tokens")),
            usage.get("output_tokens"),
        )
        return response
