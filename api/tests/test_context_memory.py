"""Mock-based CI tests for context trimming, memory caching, and fallbacks."""

from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import support  # noqa: F401  (sets up env before app imports)

import context_manager  # noqa: E402
import context_service  # noqa: E402
import memory_service  # noqa: E402
from conversations import create_conversation  # noqa: E402
from models import Conversation, ConversationMemory, get_db, init_db  # noqa: E402


class FakeResponse:
    def __init__(self, payload: dict):
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._payload


class FakeAsyncClient:
    calls: list[tuple[str, dict]] = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url: str, json: dict | None = None):
        type(self).calls.append((url, json or {}))
        if url.endswith("/tokenize"):
            content = str((json or {}).get("content", ""))
            return FakeResponse({"tokens": content.split()})
        if url.endswith("/apply-template"):
            messages = (json or {}).get("messages", [])
            prompt = "\n".join(
                f"{m.get('role')}: {m.get('content', '')}" for m in messages
            )
            return FakeResponse({"prompt": prompt})
        raise AssertionError(f"Unexpected URL {url}")


class TokenCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        context_manager.clear_token_cache()
        FakeAsyncClient.calls = []

    def tearDown(self) -> None:
        context_manager.clear_token_cache()

    def test_count_tokens_caches_repeated_text(self) -> None:
        async def run():
            with patch.object(
                context_manager.httpx, "AsyncClient", FakeAsyncClient
            ), patch.object(
                context_manager, "get_base_url", return_value="http://fake"
            ):
                first = await context_manager.count_tokens("hello world")
                second = await context_manager.count_tokens("hello world")
                third = await context_manager.count_tokens("different")
                return first, second, third

        first, second, third = asyncio.run(run())
        self.assertEqual((first, second, third), (2, 2, 1))
        # Only the two distinct texts triggered HTTP requests.
        self.assertEqual(len(FakeAsyncClient.calls), 2)

    def test_count_message_tokens_caches_repeated_messages(self) -> None:
        messages = [{"role": "user", "content": "hello world"}]

        async def run():
            with patch.object(
                context_manager.httpx, "AsyncClient", FakeAsyncClient
            ), patch.object(
                context_manager, "get_base_url", return_value="http://fake"
            ):
                first = await context_manager.count_message_tokens(messages)
                second = await context_manager.count_message_tokens(messages)
                return first, second

        first, second = asyncio.run(run())
        self.assertEqual(first, second)
        # One /apply-template + one /tokenize, not repeated for the second call.
        self.assertEqual(len(FakeAsyncClient.calls), 2)


class ClampMaxTokensTests(unittest.TestCase):
    def test_clamps_large_request_to_leave_prompt_budget(self) -> None:
        clamped = context_manager.clamp_max_tokens(8192, 4096)
        self.assertLess(clamped, 4096)
        self.assertGreater(
            context_manager.calculate_input_budget(4096, clamped), 0
        )

    def test_keeps_small_request_unchanged(self) -> None:
        self.assertEqual(context_manager.clamp_max_tokens(128, 4096), 128)

    def test_external_server_has_no_known_context(self) -> None:
        self.assertEqual(context_manager.clamp_max_tokens(8192, None), 8192)

    def test_clamped_value_always_leaves_a_valid_budget(self) -> None:
        for context_size in (256, 512, 1024, 2048, 4096):
            clamped = context_manager.clamp_max_tokens(8192, context_size)
            self.assertGreater(clamped, 0)
            self.assertGreater(
                context_manager.calculate_input_budget(context_size, clamped), 0
            )


def _fake_count(messages: list[dict]) -> int:
    if not messages:
        return 0
    return 4 + sum(
        max(1, len(str(message.get("content", ""))) // 4)
        for message in messages
    )


class ContextTrimmingTests(unittest.TestCase):
    def test_trims_oldest_turn_and_keeps_system_and_latest(self) -> None:
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "old " * 200},
            {"role": "assistant", "content": "reply " * 200},
            {"role": "user", "content": "latest"},
        ]

        async def fake_count(items):
            return _fake_count(items)

        async def run():
            with patch.object(
                context_manager, "count_message_tokens", fake_count
            ):
                return await context_manager.prepare_context(
                    messages,
                    context_size=300,
                    max_tokens=64,
                    safety_margin=32,
                )

        result = asyncio.run(run())
        self.assertTrue(result["was_trimmed"])
        self.assertEqual(len(result["messages"]), 2)
        self.assertEqual(result["messages"][0], messages[0])
        self.assertEqual(result["messages"][-1], messages[-1])
        self.assertLessEqual(result["final_tokens"], result["input_budget"])
        self.assertEqual(len(messages), 4)


class ContextServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        self.removed = [{"role": "user", "content": "old question"}]
        self.trimmed = [{"role": "user", "content": "new question"}]
        self.prepared = {
            "messages": self.trimmed,
            "input_budget": 896,
            "original_tokens": 1500,
            "final_tokens": 10,
            "removed_messages": 1,
            "was_trimmed": True,
        }

    def _run(self, **overrides):
        snapshot = overrides.get("snapshot", {"model_context": 2048})
        plan = overrides.get("plan", (None, []))
        count = overrides.get("count", AsyncMock(return_value=10))
        update = overrides.get("update", AsyncMock(return_value="SUMMARY"))
        prepare = overrides.get(
            "prepare", AsyncMock(return_value=self.prepared)
        )

        with (
            patch.object(
                context_service.runtime_manager,
                "snapshot",
                return_value=snapshot,
            ),
            patch.object(context_service, "prepare_context", prepare),
            patch.object(
                context_service, "memory_plan", return_value=plan
            ),
            patch.object(context_service, "count_message_tokens", count),
            patch.object(context_service, "update_memory", update),
        ):
            messages, max_tokens = asyncio.run(
                context_service.prepare_chat_context(
                    messages=self.removed + self.trimmed,
                    conversation_id="conv",
                    max_tokens=overrides.get("max_tokens", 512),
                )
            )
        return messages, max_tokens, prepare, count, update

    def test_summary_reuse_skips_summarization_and_injects_cached_summary(self) -> None:
        update = AsyncMock(return_value="NEW")
        messages, _, _, count, update = self._run(
            plan=("Cached summary", []), update=update
        )

        update.assert_not_awaited()
        self.assertEqual(count.await_count, 1)  # only the final candidate
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("Cached summary", messages[0]["content"])
        self.assertEqual(messages[-1], self.trimmed[-1])

    def test_summary_failure_falls_back_to_trimmed_history(self) -> None:
        update = AsyncMock(side_effect=RuntimeError("model unavailable"))
        messages, _, _, _, update = self._run(
            plan=("", list(self.removed)), update=update
        )

        update.assert_awaited_once()
        self.assertEqual(messages, self.trimmed)

    def test_large_removed_transcript_skips_summarization(self) -> None:
        update = AsyncMock(return_value="SUMMARY")
        count = AsyncMock(return_value=5000)  # > summary input budget
        messages, _, _, _, update = self._run(
            plan=("", list(self.removed)), count=count, update=update
        )

        update.assert_not_awaited()
        self.assertEqual(messages, self.trimmed)

    def test_large_transcript_keeps_previous_summary_when_available(self) -> None:
        update = AsyncMock(return_value="NEW")
        count = AsyncMock(side_effect=[5000, 10])
        messages, _, _, _, update = self._run(
            plan=("Earlier summary", list(self.removed)),
            count=count,
            update=update,
        )

        update.assert_not_awaited()
        self.assertIn("Earlier summary", messages[0]["content"])

    def test_external_server_fallback_passes_messages_through(self) -> None:
        prepare = AsyncMock()
        with (
            patch.object(
                context_service.runtime_manager,
                "snapshot",
                return_value={"status": "unloaded", "model_context": None},
            ),
            patch.object(context_service, "prepare_context", prepare),
            patch.object(context_service, "count_message_tokens") as count,
            patch.object(context_service, "update_memory") as update,
        ):
            messages, max_tokens = asyncio.run(
                context_service.prepare_chat_context(
                    messages=self.removed + self.trimmed,
                    conversation_id="conv",
                    max_tokens=8192,
                )
            )

        prepare.assert_not_awaited()
        count.assert_not_called()
        update.assert_not_called()
        self.assertEqual(messages, self.removed + self.trimmed)
        self.assertEqual(max_tokens, 8192)

    def test_max_tokens_is_clamped_to_model_context(self) -> None:
        messages, max_tokens, prepare, _, _ = self._run(
            snapshot={"model_context": 1024},
            plan=("", []),
            prepare=AsyncMock(
                return_value={**self.prepared, "was_trimmed": False, "messages": self.trimmed}
            ),
            max_tokens=8192,
        )
        expected = context_manager.clamp_max_tokens(8192, 1024)
        self.assertEqual(max_tokens, expected)
        self.assertEqual(prepare.await_args.kwargs["max_tokens"], expected)
        self.assertEqual(messages, self.trimmed)


class MemoryServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        db = get_db()
        try:
            conversation = create_conversation(db, title="Memory test")
            self.conversation_id = conversation.id
        finally:
            db.close()
        self.old_messages = [
            {"role": "user", "content": "I like Java."},
            {"role": "assistant", "content": "Noted."},
        ]

    def tearDown(self) -> None:
        db = get_db()
        try:
            memory = db.get(ConversationMemory, self.conversation_id)
            if memory is not None:
                db.delete(memory)
                db.flush()
            conversation = db.get(Conversation, self.conversation_id)
            if conversation is not None:
                db.delete(conversation)
            db.commit()
        finally:
            db.close()

    def test_same_removed_transcript_reuses_saved_summary(self) -> None:
        memory_service.save_memory(
            self.conversation_id,
            "cached summary",
            memory_service.get_source_hash(self.old_messages),
            len(self.old_messages),
        )
        chat = AsyncMock()
        with patch.object(memory_service, "chat", chat):
            summary = asyncio.run(
                memory_service.update_memory(
                    self.conversation_id, self.old_messages
                )
            )
        self.assertEqual(summary, "cached summary")
        chat.assert_not_awaited()

    def test_incremental_summary_sends_only_newly_removed_messages(self) -> None:
        memory_service.save_memory(
            self.conversation_id,
            "previous summary",
            memory_service.get_source_hash(self.old_messages),
            len(self.old_messages),
        )
        new_messages = self.old_messages + [
            {"role": "user", "content": "New question"},
            {"role": "assistant", "content": "New answer"},
        ]
        chat = AsyncMock(return_value={"content": "merged summary"})
        with patch.object(memory_service, "chat", chat):
            summary = asyncio.run(
                memory_service.update_memory(
                    self.conversation_id, new_messages
                )
            )

        self.assertEqual(summary, "merged summary")
        chat.assert_awaited_once()
        payload = json.loads(
            chat.await_args.kwargs["messages"][1]["content"]
        )
        self.assertEqual(payload["previous_summary"], "previous summary")
        self.assertEqual(payload["new_messages"], new_messages[len(self.old_messages):])

        stored = memory_service.get_memory(self.conversation_id)
        self.assertEqual(stored["summary"], "merged summary")
        self.assertEqual(stored["summarized_messages"], len(new_messages))
        self.assertEqual(
            stored["source_hash"],
            memory_service.get_source_hash(new_messages),
        )

    def test_summary_failure_does_not_overwrite_existing_memory(self) -> None:
        memory_service.save_memory(
            self.conversation_id,
            "previous summary",
            memory_service.get_source_hash(self.old_messages),
            len(self.old_messages),
        )
        new_messages = self.old_messages + [
            {"role": "user", "content": "New question"}
        ]
        with patch.object(
            memory_service, "chat", AsyncMock(side_effect=RuntimeError("down"))
        ):
            with self.assertRaises(RuntimeError):
                asyncio.run(
                    memory_service.update_memory(
                        self.conversation_id, new_messages
                    )
                )
        stored = memory_service.get_memory(self.conversation_id)
        self.assertEqual(stored["summary"], "previous summary")
        self.assertEqual(
            stored["source_hash"],
            memory_service.get_source_hash(self.old_messages),
        )


if __name__ == "__main__":
    unittest.main()
