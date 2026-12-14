"""One chat-completion callable for eval helpers (paraphraser, judge), outside the Agents SDK.

Scorers and builders take a `Complete` instead of a client, so tests can pass a fake model.
"""

from collections.abc import Awaitable, Callable

from concierge import config

Messages = list[dict[str, str]]
Complete = Callable[[Messages, float], Awaitable[str]]


def chat_completer(model_id: str) -> Complete:
    client = config.client(model_id)

    async def complete(messages: Messages, temperature: float) -> str:
        response = await client.chat.completions.create(model=model_id, messages=messages, temperature=temperature)
        return response.choices[0].message.content or ""

    return complete
