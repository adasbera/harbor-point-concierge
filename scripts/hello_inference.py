"""Smoke test: list the models at INFERENCE_BASE_URL and make one traced call with SPIKE_MODEL.

uv run python scripts/hello_inference.py
"""

from openai import OpenAI

from concierge import config


def main() -> None:
    # Weave autopatches the OpenAI client, so the call below becomes a trace.
    config.init_weave(config.eval_project())
    model_id = config.require_env("SPIKE_MODEL")
    client = OpenAI(
        base_url=config.base_url_for(model_id),
        api_key=config.require_env("WANDB_API_KEY"),
        project=config.eval_project(),  # the OpenAI-Project header: usage is billed to this project
    )
    print("Available models:")
    for listed in client.models.list().data:
        print(" ", listed.id)
    reply = client.chat.completions.create(
        model=model_id, messages=[{"role": "user", "content": "In one sentence, what does a hotel concierge do?"}]
    )
    print("\nReply:", reply.choices[0].message.content)


if __name__ == "__main__":
    main()
