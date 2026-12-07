"""Text embeddings for Learning's answer-dedup hint and grading gate.

Whole answers only — the chunking helpers that used to serve the RAG vector
store went with it. Answers are short enough to embed in one call.

Served by the `embed` entry in `llama/presets.ini` — deliberately still
nomic-embed-text-v1.5, the same model Ollama served, so the float32 vectors
already stored on `learning_cards` stay comparable to newly generated ones. A
different embedding model would silently invalidate every stored vector. Without
that entry the request errors, `embed_answer` swallows it, and the dedup hint and
grading gate silently disable.
"""
from backend.ai import service
from backend.ai.provider import (
    EMBED_MODEL, get_llama_client, get_provider_config, is_ai_configured,
    request_timeout,
)

# One embedding of one short answer. Generous, since [embed] shares CPU threads
# with the chat model's experts; it had no timeout at all before, which with the
# SDK's default meant ten minutes per attempt against a server that was gone.
EMBED_TIMEOUT = 120.0


def generate_embedding(text: str) -> list[float]:
    c = get_provider_config()
    client = get_llama_client(c)
    # Held under a lane slot like every other model call, but deliberately not
    # cancellable: an embedding is not a generation, there is nothing to stream
    # and nothing to abandon partway. [embed] is CPU-resident, so this never
    # competes with the chat model for the card and the GPU pause leaves it
    # working — which is the point, since Learning's dedup gate runs while a
    # card is on screen.
    with service.slot(lane=service.lane_for(EMBED_MODEL), label='embedding'):
        result = client.embeddings.create(model=EMBED_MODEL, input=text,
                                          timeout=request_timeout(EMBED_TIMEOUT))
    return result.data[0].embedding


def is_embeddings_configured() -> bool:
    return is_ai_configured()
