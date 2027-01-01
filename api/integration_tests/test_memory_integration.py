import support

from fastapi.testclient import TestClient
from unittest.mock import patch
from runtime import runtime_manager

from app import app
from models import get_db, ConversationMemory


def main():
    if not support.require_llama_server():
        return

    from llama_client import set_runtime_base_url

    set_runtime_base_url(support.LLAMA_BASE_URL)

    messages = [
        {
            "role": "user",
            "content": "My favourite language is Java. My secret code is MEMORY123."
        },
        {
            "role": "assistant",
            "content": "I will remember these details."
        }
    ]

    for _ in range(10):
        messages.append({
            "role": "user",
            "content": "Explain programming concepts."
        })

        messages.append({
            "role": "assistant",
            "content": "Programming involves writing instructions for computers. " * 80
        })

    messages.append({
        "role": "user",
        "content": "What is my secret code?"
    })

    with TestClient(app) as client, patch.object(
        runtime_manager,
        "snapshot",
        return_value={"model_context": 4096},
    ):
        response = client.post(
            "/api/chat",
            json={
                "messages": messages,
                "max_tokens": 512
            }
        )

    print("Status:", response.status_code)

    result = response.json()

    print("Response:", result)

    if response.status_code != 200:
        return

    conversation_id = result["conversation_id"]

    db = get_db()

    try:
        memory = db.get(
            ConversationMemory,
            conversation_id
        )

        if memory:
            print("MEMORY GENERATED")
            print("Summary:", memory.summary)
            print("Summarized messages:", memory.summarized_messages)
        else:
            print("NO MEMORY GENERATED")

    finally:
        db.close()


if __name__ == "__main__":
    main()
