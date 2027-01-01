from __future__ import annotations

import asyncio
import json
import logging
from contextlib import aclosing
from typing import AsyncGenerator

import httpx

from conversations import save_assistant_message
from llama_client import stream_chat

logger = logging.getLogger("offline_llm.chat_service")


async def stream_and_persist(
    *,
    messages: list[dict],
    temperature: float,
    max_tokens: int,
    top_p: float,
    conversation_id: str,
    sampling_top_k: int = 40,
    replace_message_id: str | None = None,
    sources: list[dict] | None = None,
) -> AsyncGenerator[str, None]:

    chunks = []
    persisted = False

    def save_partial_on_error() -> None:
        """Persist already-streamed text after a failure, never overwriting a regeneration."""
        nonlocal persisted

        if persisted or replace_message_id is not None:
            return

        text = "".join(chunks).strip()
        if not text:
            return

        saved = save_assistant_message(
            conversation_id,
            text,
            sources=sources,
            replace_message_id=None,
        )
        if saved is None:
            logger.error("Could not save partial assistant response")
        else:
            persisted = True

    try:
        async with aclosing(stream_chat(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            top_p=top_p,
            sampling_top_k=sampling_top_k,
        )) as stream:

            async for chunk in stream:

                if chunk.get("error"):
                    raise RuntimeError(chunk["error"])

                if chunk.get("done"):

                    text = "".join(chunks)

                    if not text.strip():
                        raise RuntimeError(
                            "Model returned an empty response"
                        )

                    saved = save_assistant_message(
                        conversation_id,
                        text,
                        sources=sources,
                        replace_message_id=replace_message_id,
                    )

                    if saved is None:
                        raise RuntimeError(
                            "Could not save assistant response"
                        )

                    persisted = True
                    yield "data: [DONE]\n\n"
                    return

                content = chunk.get("content")

                if content is not None:
                    chunks.append(content)

                    yield f"data: {json.dumps({'content': content})}\n\n"

        raise RuntimeError("Stream ended unexpectedly")

    except (asyncio.CancelledError, GeneratorExit):
        logger.info(
            "Generation cancelled: %s",
            conversation_id,
        )

        if replace_message_id is None and not persisted:
            text = "".join(chunks).strip()

            saved = save_assistant_message(
                conversation_id,
                text or "Generation stopped",
                sources=sources,
            )

            if saved is None:
                logger.error(
                    "Could not save cancelled response"
                )

        raise

    except httpx.HTTPStatusError as exc:
        logger.exception("llama.cpp returned an HTTP error")
        save_partial_on_error()
        error = f"llama.cpp returned HTTP {exc.response.status_code}"
        yield f"data: {json.dumps({'error': error})}\n\n"

    except httpx.TimeoutException:
        logger.exception("Model request timed out")
        save_partial_on_error()
        yield f"data: {json.dumps({'error': 'The model request timed out.'})}\n\n"

    except httpx.HTTPError:
        logger.exception("Model connection failed")
        save_partial_on_error()
        yield f"data: {json.dumps({'error': 'Unable to connect to the model server.'})}\n\n"

    except RuntimeError as exc:
        logger.exception("Model streaming failed")
        save_partial_on_error()
        yield f"data: {json.dumps({'error': str(exc)})}\n\n"

    except Exception:
        logger.exception("Generation or persistence failed")
        save_partial_on_error()
        yield f"data: {json.dumps({'error': 'Unable to complete response'})}\n\n"
