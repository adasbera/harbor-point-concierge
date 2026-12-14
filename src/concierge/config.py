"""Settings from .env, and OpenAI-compatible model clients for the Agents SDK."""

import os
from functools import cache
from pathlib import Path

import weave
from agents import OpenAIChatCompletionsModel
from dotenv import load_dotenv
from openai import AsyncOpenAI
from weave.trace.weave_client import WeaveClient

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

TRAINED_MODEL_PREFIX = "wandb-artifact:///"

# Pass to every weave.init. The defaults also redact PERSON and LOCATION, which would blank
# out guest and venue names in demo traces.
WEAVE_SETTINGS: dict[str, object] = {
    "redact_pii": True,
    "redact_pii_fields": ["CREDIT_CARD", "US_SSN", "PHONE_NUMBER", "EMAIL_ADDRESS"],
}


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set. Add it to .env (see .env.example).")
    return value


def eval_project() -> str:
    """W&B "entity/project" for evals and dev runs."""
    return f"{require_env('WANDB_ENTITY')}/{require_env('WANDB_EVAL_PROJECT')}"


def prod_project() -> str:
    """W&B "entity/project" for production-style traffic."""
    return f"{require_env('WANDB_ENTITY')}/{require_env('WANDB_PROD_PROJECT')}"


def init_weave(project: str) -> WeaveClient:
    """weave.init with the PII settings and the redaction workaround.

    Call once per process, before any agent runs, so Weave's trace processor sees every turn.
    """
    patch_weave_pii_redaction()
    return weave.init(project, settings=WEAVE_SETTINGS)


def sandbox_mode() -> str:
    """Return "local" (default: safe arithmetic only) or "remote" (CoreWeave Sandboxes)."""
    mode = os.environ.get("SANDBOX_MODE", "local").strip().lower() or "local"
    if mode not in ("local", "remote"):
        raise RuntimeError(f'SANDBOX_MODE must be "local" or "remote", got {mode!r}.')
    return mode


def base_url_for(model_id: str) -> str:
    # Fine-tuned checkpoints are served from a different endpoint than base models.
    if model_id.startswith(TRAINED_MODEL_PREFIX):
        return require_env("TRAINED_MODEL_BASE_URL")
    # Mixed setup: the agent on Serverless Inference ("org/model" ids) while the judge and simulated guests
    # stay on a local server (Ollama ids have no "/"). Unset, every base model uses INFERENCE_BASE_URL.
    local_base_url = os.environ.get("LOCAL_BASE_URL", "").strip()
    if local_base_url and "/" not in model_id:
        return local_base_url
    return require_env("INFERENCE_BASE_URL")


@cache
def _client(base_url: str) -> AsyncOpenAI:
    # One client per endpoint so specialists share a connection pool.
    # Usage is billed to the eval project even for --prod traces: one inference budget for the demo.
    # Retries happen per model call (429/5xx, with backoff), not per agent run: rerunning a run could
    # place an order twice.
    return AsyncOpenAI(base_url=base_url, api_key=require_env("WANDB_API_KEY"), project=eval_project(), max_retries=5)


def client(model_id: str) -> AsyncOpenAI:
    """The shared client for the endpoint that serves model_id, for direct calls outside an agent."""
    return _client(base_url_for(model_id))


def model(model_id: str) -> OpenAIChatCompletionsModel:
    # Chat Completions, not the SDK's default Responses API: that's what Serverless Inference
    # and Ollama serve.
    return OpenAIChatCompletionsModel(model=model_id, openai_client=client(model_id))


class _PlainTextEngine:
    """Passes text to a Presidio engine as a plain str. Everything else goes straight through."""

    def __init__(self, inner: object, method: str) -> None:
        self._inner = inner
        self._method = method

    def __getattr__(self, name: str) -> object:
        attribute = getattr(self._inner, name)
        if name != self._method:
            return attribute

        def call(*args: object, text: str = "", **kwargs: object) -> object:
            return attribute(*args, text=str(text), **kwargs)

        return call


def patch_weave_pii_redaction() -> None:
    """Workaround for Weave 0.54.1: redaction passes BoxedStr to Presidio, which accepts only exact str, so the
    call never uploads and exit waits 300 s. Pass plain str instead, and build the engines once.
    Remove when fixed upstream (docs/FEEDBACK.md).
    """
    from weave.utils import pii_redaction

    if getattr(pii_redaction, "_harbor_point_patched", False):
        return
    build_engines = pii_redaction._get_engines

    @cache
    def plain_text_engines() -> tuple[object, object]:
        analyzer, anonymizer = build_engines()
        return _PlainTextEngine(analyzer, "analyze"), _PlainTextEngine(anonymizer, "anonymize")

    pii_redaction._get_engines = plain_text_engines
    pii_redaction._harbor_point_patched = True
