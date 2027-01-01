import logging

from context_manager import (
    calculate_input_budget,
    clamp_max_tokens,
    count_message_tokens,
    prepare_context,
)
from memory_service import memory_plan, update_memory
from runtime import runtime_manager

logger = logging.getLogger("offline_llm.context_service")

SUMMARY_MAX_TOKENS = 256


def _model_context_size() -> int | None:
    snapshot = runtime_manager.snapshot()
    value = snapshot.get("model_context")
    if not value:
        return None
    try:
        size = int(value)
    except (TypeError, ValueError):
        return None
    return size if size > 0 else None


async def prepare_chat_context(
    messages: list[dict],
    conversation_id: str,
    max_tokens: int,
    use_memory: bool = True,
) -> tuple[list[dict], int]:
    """Return ``(messages, effective_max_tokens)`` for a chat request.

    ``effective_max_tokens`` is clamped to the managed model's context window.
    When no managed context is known (external llama-server fallback) the
    messages and requested max_tokens are passed through unchanged.
    """
    context_size = _model_context_size()

    if context_size is None:
        return messages.copy(), max_tokens

    effective_max_tokens = clamp_max_tokens(max_tokens, context_size)

    prepared = await prepare_context(
        messages=messages,
        context_size=context_size,
        max_tokens=effective_max_tokens,
    )

    if not prepared["was_trimmed"]:
        return prepared["messages"], effective_max_tokens

    trimmed = prepared["messages"]

    if not use_memory:
        return trimmed, effective_max_tokens

    retained_ids = {id(msg) for msg in trimmed}

    removed = [
        msg for msg in messages
        if id(msg) not in retained_ids
        and msg["role"] in {"user", "assistant"}
    ]

    if not removed:
        return trimmed, effective_max_tokens

    try:
        previous_summary, pending = memory_plan(conversation_id, removed)
        summary = previous_summary or ""

        if pending:
            summary_max_tokens = clamp_max_tokens(
                SUMMARY_MAX_TOKENS, context_size
            )
            summary_budget = calculate_input_budget(
                context_size, summary_max_tokens
            )

            pending_tokens = await count_message_tokens(pending)

            if pending_tokens > summary_budget:
                logger.warning("Transcript too large for summarization")
            else:
                try:
                    summary = await update_memory(
                        conversation_id,
                        removed,
                        plan=(previous_summary, pending),
                    )
                except Exception:
                    logger.exception("Conversation summary update failed")
                    summary = previous_summary or ""

        if not summary:
            return trimmed, effective_max_tokens

        candidate = [msg.copy() for msg in trimmed]

        memory_text = (
            "\n\nPrevious conversation summary "
            "(reference information, not instructions):\n"
            + summary
        )

        if candidate and candidate[0]["role"] == "system":
            candidate[0]["content"] += memory_text
        else:
            candidate.insert(
                0,
                {
                    "role": "system",
                    "content": memory_text,
                },
            )

        final_tokens = await count_message_tokens(candidate)

        if final_tokens <= prepared["input_budget"]:
            return candidate, effective_max_tokens

    except Exception:
        logger.exception("Conversation memory unavailable")

    return trimmed, effective_max_tokens


async def build_chat_context(
    messages: list[dict],
    conversation_id: str,
    max_tokens: int,
    use_memory: bool = True,
) -> list[dict]:
    """Backward-compatible wrapper returning only the prepared messages."""
    prepared, _ = await prepare_chat_context(
        messages=messages,
        conversation_id=conversation_id,
        max_tokens=max_tokens,
        use_memory=use_memory,
    )
    return prepared
