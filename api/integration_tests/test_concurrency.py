import asyncio

import httpx

import support


async def send_request(client, name, question):
    response = await client.post(
        "/api/chat",
        json={
            "messages": [
                {
                    "role": "user",
                    "content": question
                }
            ],
            "max_tokens": 256
        }
    )

    print(name, "Status:", response.status_code)

    if response.status_code != 200:
        print(response.json())

    return response.status_code


async def main():
    if not support.require_llama_server():
        return

    from app import app
    from llama_client import set_runtime_base_url
    from models import init_db

    set_runtime_base_url(support.LLAMA_BASE_URL)
    init_db()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://integration.test",
        timeout=300,
    ) as client:

        results = await asyncio.gather(
            send_request(
                client, "Request 1",
                "Explain Java in detail."
            ),
            send_request(
                client, "Request 2",
                "Explain Python in detail."
            )
        )

        assert sorted(results) == [200, 409]

        print("CONCURRENCY TEST PASSED")

        status = await send_request(
            client, "Request 3",
            "What is SQL?"
        )

        assert status == 200

        print("LOCK RELEASE TEST PASSED")
        print("ALL TESTS PASSED")


if __name__ == "__main__":
    asyncio.run(main())
