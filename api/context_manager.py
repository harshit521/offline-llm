import json
from collections import OrderedDict

import httpx
from llama_client import get_base_url, TIMEOUT

DEFAULT_SAFETY_MARGIN = 128
DEFAULT_MIN_INPUT_BUDGET = 256
TOKEN_CACHE_MAX = 512

# Token counts are deterministic for a given server/messages pair. Caching
# avoids repeated /apply-template + /tokenize round trips while trimming and
# while re-counting the final prompt.
_TOKEN_CACHE: "OrderedDict[tuple, int]" = OrderedDict()


def clear_token_cache() -> None:
    """Forget cached token counts (tests and runtime server changes)."""
    _TOKEN_CACHE.clear()


def _cache_get(key: tuple) -> int | None:
    value = _TOKEN_CACHE.get(key)
    if value is not None:
        _TOKEN_CACHE.move_to_end(key)
    return value


def _cache_set(key: tuple, value: int) -> None:
    _TOKEN_CACHE[key] = value
    _TOKEN_CACHE.move_to_end(key)
    while len(_TOKEN_CACHE) > TOKEN_CACHE_MAX:
        _TOKEN_CACHE.popitem(last=False)


def clamp_max_tokens(
    max_tokens: int,
    context_size: int | None,
    safety_margin: int = DEFAULT_SAFETY_MARGIN,
    min_input_budget: int = DEFAULT_MIN_INPUT_BUDGET,
) -> int:
    """Clamp a completion budget so the model context still fits a prompt.

    Leaves the safety margin and up to ``min_input_budget`` tokens for the
    prompt. Without a known context size (externally managed server), the
    requested value is returned unchanged.
    """
    if not context_size or context_size <= 0:
        return max_tokens
    if max_tokens <= 0:
        return max_tokens

    available = context_size - safety_margin
    if available <= 0:
        return 1

    reserve = min(min_input_budget, max(1, available // 2))
    ceiling = max(1, available - reserve)
    return min(max_tokens, ceiling)


# 1. Individual text token counting
async def count_tokens(text: str) -> int:
    if not text:
        return 0

    base_url = get_base_url()
    key = (base_url, "text", text)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.post(
            f"{base_url}/tokenize",
            json={"content": text}
        )
        response.raise_for_status()
        result = len(response.json()["tokens"])

    _cache_set(key, result)
    return result


# 2. Complete conversation token counting
async def count_message_tokens(messages: list[dict]) -> int:
    if not messages:
        return 0

    base_url = get_base_url()
    fingerprint = json.dumps(messages, sort_keys=True, ensure_ascii=False, default=str)
    key = (base_url, "messages", fingerprint)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.post(
            f"{base_url}/apply-template",
            json={"messages": messages}
        )
        response.raise_for_status()

        prompt = response.json()["prompt"]

        response = await client.post(
            f"{base_url}/tokenize",
            json={
                "content": prompt,
                "add_special": True,
                "parse_special": True
            }
        )
        response.raise_for_status()

        result = len(response.json()["tokens"])

    _cache_set(key, result)
    return result


# 3. Calculate available input budget
def calculate_input_budget(
    context_size: int,
    max_tokens: int,
    safety_margin: int = DEFAULT_SAFETY_MARGIN
) -> int:

    if context_size <= 0:
        raise ValueError("Invalid context size")

    if max_tokens <= 0:
        raise ValueError("Invalid max tokens")

    if safety_margin < 0:
        raise ValueError("Invalid safety margin")

    budget = context_size - max_tokens - safety_margin

    if budget <= 0:
        raise ValueError("Insufficient context budget")

    return budget


# 4. Remove oldest conversation turns
async def trim_messages(
    messages: list[dict],
    input_budget: int
) -> list[dict]:

    if input_budget <= 0:
        raise ValueError("Invalid input budget")

    trimmed = messages.copy()

    while await count_message_tokens(trimmed) > input_budget:

        user_indices = [
            i for i, msg in enumerate(trimmed)
            if msg["role"] == "user"
        ]

        if len(user_indices) <= 1:
            raise ValueError(
                "Latest conversation exceeds input budget"
            )

        start = user_indices[0]
        end = user_indices[1]

        trimmed[start:end] = [
            msg for msg in trimmed[start:end]
            if msg["role"] == "system"
        ]

    return trimmed


# 5. Prepare final messages for LLM
async def prepare_context(
    messages: list[dict],
    context_size: int,
    max_tokens: int,
    safety_margin: int = DEFAULT_SAFETY_MARGIN
) -> dict:

    budget = calculate_input_budget(
        context_size,
        max_tokens,
        safety_margin
    )

    original_tokens = await count_message_tokens(messages)

    if original_tokens > budget:
        prepared = await trim_messages(messages, budget)
        final_tokens = await count_message_tokens(prepared)
    else:
        prepared = messages.copy()
        final_tokens = original_tokens

    return {
        "messages": prepared,
        "input_budget": budget,
        "original_tokens": original_tokens,
        "final_tokens": final_tokens,
        "removed_messages": len(messages) - len(prepared),
        "was_trimmed": len(messages) != len(prepared)
    }
