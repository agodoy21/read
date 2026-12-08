"""The one place a language model is named.

Everything else depends on the `LanguageModel` interface, so tests use a fake and the
vendor can change without touching the rest.
"""

from __future__ import annotations

import json
from typing import Protocol, TypeVar

import anthropic

from readily.codec import decode, schema

T = TypeVar("T")


class LanguageModel(Protocol):
    name: str  # recorded on every finding it produces

    def ask(self, prompt: str, answer: type[T]) -> T:
        """Return the model's reply parsed into `answer`. Raises if it does not fit."""


class ModelError(Exception):
    """The model could not give a usable reply. The message says why and what to do."""


class ClaudeModel:
    """Claude through the Anthropic API.

    The reply is constrained to the answer's JSON Schema, so it always parses. Credentials
    come from the environment (ANTHROPIC_API_KEY); nothing is read from code.
    """

    def __init__(self, name: str = "claude-opus-5-5", effort: str = "high", max_tokens: int = 16000):
        self.name = name
        self._effort = effort
        self._max_tokens = max_tokens
        self._client = anthropic.Anthropic()

    def ask(self, prompt: str, answer: type[T]) -> T:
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
            raise ModelError(f"the API returned {error.status_code}: {error.message}") from error
        except anthropic.APIConnectionError as error:
            raise ModelError("could not reach the API; check the network") from error

        if response.stop_reason == "refusal":
            raise ModelError("the model declined this request")
        if response.stop_reason == "max_tokens":
            raise ModelError("the reply was cut off; raise max_tokens")
        text = next(block.text for block in response.content if block.type == "text")
        return decode(answer, json.loads(text))


def parse_reply(reply: str, answer: type[T]) -> T:
    """Parse a JSON reply that may be wrapped in prose. For clients without schema-constrained output."""
    start, end = reply.find("{"), reply.rfind("}")
    if start < 0 or end < start:
        raise ValueError("the reply contains no JSON object")
    return decode(answer, json.loads(reply[start : end + 1]))
