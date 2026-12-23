import asyncio

from pathlib import Path

from core.qwen_worker import QwenWorker


async def main():
    config_path = Path("config.toml")

    worker = QwenWorker(config_path)

    try:
        response = await worker.respond(
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Introduce yourself briefly. "
                        "Say that you are connected to Brain."
                    ),
                }
            ],
            tools=[],
        )

        print("\nQWEN RESPONSE")
        print("====================")

        print(response)

    finally:
        await worker.close()


if __name__ == "__main__":
    asyncio.run(main())