"""Claude, through the Anthropic API: the writing model. The only file that names this vendor."""

from __future__ import annotations

import json
import logging
import time
from typing import TypeVar

import anthropic

from readily.core.model import ModelError
from readily.infra.codec import decode, schema

T = TypeVar("T")
log = logging.getLogger(__name__)


class ClaudeModel:
    """A `LanguageModel`.

    The reply is constrained to the answer's JSON Schema, so it always parses. Credentials
    come from the environment (ANTHROPIC_API_KEY). Which model and what effort come from
    `readily.config`, through the constructor.
    """

    def __init__(self, name: str, effort: str, max_tokens: int = 16000):
        self.name = name
        self._effort = effort
        self._max_tokens = max_tokens
        self._client = anthropic.Anthropic()

    def ask(self, prompt: str, answer: type[T]) -> T:
        """Every way this can fail leaves as a `ModelError` that says what to do. Nothing else gets out."""
        started = time.monotonic()
        try:
            response = self._client.beta.messages.create(
                model=self.name,
                max_tokens=self._max_tokens,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",  # if the model declines, the API retries on its fallback model
                output_config={"effort": self._effort, "format": {"type": "json_schema", "schema": schema(answer)}},
                messages=[{"role": "user", "content": prompt}],
            )
        except anthropic.AuthenticationError as error:
            raise ModelError("the API key was rejected; check ANTHROPIC_API_KEY in .env") from error
        except anthropic.RateLimitError as error:
            raise ModelError("rate limited after retries; wait and run again") from error
        except anthropic.APIStatusError as error:
            if "usage limit" in error.message.lower():  # the account's spending cap, not a fault in the request
                raise ModelError("the model key has reached its usage limit; raise the limit in the Anthropic Console, or wait for it to reset") from error
            raise ModelError(f"the API returned {error.status_code}: {error.message}") from error
        except anthropic.APIConnectionError as error:
            raise ModelError("could not reach the API; check the network") from error
        except anthropic.APIError as error:  # whatever else the client can raise
            raise ModelError(f"the API call failed: {error}") from error
        log.debug("%s answered in %.1fs (%s tokens in, %s out)", self.name, time.monotonic() - started, response.usage.input_tokens, response.usage.output_tokens)

        if response.stop_reason == "refusal":
            raise ModelError("the model declined this request")
        if response.stop_reason == "max_tokens":
            raise ModelError("the reply was cut off; raise max_tokens")
        try:
            text = next(block.text for block in response.content if block.type == "text")
            return decode(answer, json.loads(text))
        except (StopIteration, ValueError, KeyError, TypeError) as error:  # the schema should make this impossible; say so if it happens
            raise ModelError("the reply did not fit the answer that was asked for; run it again") from error
