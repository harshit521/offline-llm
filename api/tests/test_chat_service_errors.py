"""Tests for streaming error handling and partial-response persistence."""

import asyncio
import json
import unittest
from unittest.mock import patch

import httpx

import support  # noqa: F401  (configure isolated test environment first)

from chat_service import stream_and_persist


def run_stream(fake_stream, *, replace_message_id=None, sources=None):
    async def scenario():
        with (
            patch("chat_service.stream_chat", new=fake_stream),
            patch("chat_service.save_assistant_message") as save,
        ):
            events = [
                event
                async for event in stream_and_persist(
                    messages=[{"role": "user", "content": "Hello"}],
                    temperature=0.2,
                    max_tokens=64,
                    top_p=0.9,
                    conversation_id="test-conversation",
                    replace_message_id=replace_message_id,
                    sources=sources,
                )
            ]
        return events, save

    return asyncio.run(scenario())


class ChatServiceErrorTests(unittest.TestCase):
    def test_timeout_emits_error_and_persists_partial_text(self):
        async def fake_stream(**kwargs):
            yield {"content": "Partial answer"}
            raise httpx.ReadTimeout("timed out")

        events, save = run_stream(fake_stream)

        self.assertTrue(
            any(json.loads(e[6:]) == {"content": "Partial answer"} for e in events)
        )
        self.assertTrue(
            any(
                json.loads(e[6:]) == {"error": "The model request timed out."}
                for e in events
            )
        )
        save.assert_called_once_with(
            "test-conversation",
            "Partial answer",
            sources=None,
            replace_message_id=None,
        )

    def test_completed_stream_persists_sources(self):
        async def fake_stream(**kwargs):
            yield {"content": "Complete answer"}
            yield {"done": True}

        sources = [
            {
                "n": 1,
                "document_id": "doc-1",
                "document_name": "plants.txt",
                "page": None,
                "chunk_index": 0,
                "score": 0.9,
                "snippet": "Chlorophyll absorbs sunlight.",
            }
        ]
        events, save = run_stream(fake_stream, sources=sources)

        self.assertEqual(events[-1], "data: [DONE]\n\n")
        save.assert_called_once_with(
            "test-conversation",
            "Complete answer",
            sources=sources,
            replace_message_id=None,
        )

    def test_connection_error_emits_friendly_error(self):
        async def fake_stream(**kwargs):
            raise httpx.ConnectError("connection refused")
            yield  # Makes this an async generator.

        events, save = run_stream(fake_stream)

        self.assertTrue(
            any(
                json.loads(e[6:]) == {
                    "error": "Unable to connect to the model server."
                }
                for e in events
            )
        )
        save.assert_not_called()

    def test_http_status_error_emits_status_code(self):
        request = httpx.Request("POST", "http://localhost:8081/v1/chat/completions")
        response = httpx.Response(503, request=request)
        error = httpx.HTTPStatusError(
            "service unavailable", request=request, response=response
        )

        async def fake_stream(**kwargs):
            raise error
            yield

        events, save = run_stream(fake_stream)

        self.assertTrue(
            any(
                json.loads(e[6:]) == {"error": "llama.cpp returned HTTP 503"}
                for e in events
            )
        )
        save.assert_not_called()

    def test_runtime_error_emits_error_event_and_saves_partial_text(self):
        async def fake_stream(**kwargs):
            yield {"content": "Before failure"}
            raise RuntimeError("model generation failed")

        events, save = run_stream(fake_stream)

        self.assertTrue(
            any(
                json.loads(e[6:]) == {"error": "model generation failed"}
                for e in events
            )
        )
        save.assert_called_once_with(
            "test-conversation",
            "Before failure",
            sources=None,
            replace_message_id=None,
        )

    def test_regeneration_failure_preserves_the_existing_answer(self):
        async def fake_stream(**kwargs):
            yield {"content": "Partial rewrite"}
            raise RuntimeError("model generation failed")

        events, save = run_stream(fake_stream, replace_message_id="assistant-1")

        self.assertTrue(
            any(
                json.loads(e[6:]) == {"content": "Partial rewrite"}
                for e in events
            )
        )
        self.assertTrue(
            any(
                json.loads(e[6:]) == {"error": "model generation failed"}
                for e in events
            )
        )
        save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
