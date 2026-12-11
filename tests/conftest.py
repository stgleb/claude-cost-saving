"""Shared test doubles. Replies are real SDK `Message` objects, so the code under test
reads exactly the shapes the API returns."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from anthropic.types import Message

BOOK_TEXT = "".join(f"Paragraph {n}: Alice sat by her sister on the bank.\n" for n in range(1, 61))


def make_message(
    *texts: str,
    input_tokens: int = 400,
    cache_write_5m: int = 0,
    cache_write_1h: int = 0,
    cache_read: int = 0,
    output_tokens: int = 30,
    stop_reason: str = "end_turn",
    stop_details: dict[str, Any] | None = None,
    thinking: bool = True,
    request_id: str = "req_test",
) -> Message:
    """A reply with a thinking block (unless thinking=False) followed by one text block per text."""
    content: list[dict[str, Any]] = []
    if thinking:
        content.append({"type": "thinking", "thinking": "Summarize it.", "signature": "c2ln"})
    content += [{"type": "text", "text": text} for text in texts]
    message = Message.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": content,
            "stop_reason": stop_reason,
            "stop_details": stop_details,
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_creation_input_tokens": cache_write_5m + cache_write_1h,
                "cache_read_input_tokens": cache_read,
                "cache_creation": {
                    "ephemeral_5m_input_tokens": cache_write_5m,
                    "ephemeral_1h_input_tokens": cache_write_1h,
                },
            },
        }
    )
    message._request_id = request_id  # the SDK sets this from the request-id response header
    return message


class FakeMessages:
    def __init__(self, responses: tuple[Any, ...]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def create(self, **params: Any) -> Message:
        self.calls.append(copy.deepcopy(params))
        if not self._responses:
            return make_message("A one-sentence summary.", request_id=f"req_{len(self.calls)}")
        response = self._responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class FakeClient:
    """Stands in for anthropic.Anthropic. Answers with the given responses in order (raising
    any exception among them), then with a default one-sentence reply."""

    def __init__(self, *responses: Any) -> None:
        self.messages = FakeMessages(responses)


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "book.txt"
    path.write_bytes(BOOK_TEXT.encode("utf-8"))
    return path
