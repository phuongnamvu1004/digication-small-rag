"""The embedding model: loading it, embedding text, and splitting text to fit it.

    python -m rag.embedder check   # download (first time) and test the configured model

Used by ingest (only the tokenizer, to split long answers) and by embed/search (the model).
The model is set by EMBED_MODEL / EMBED_DIM in .env (see rag/config.py); per-model settings
such as query prefixes are in MODEL_PROFILES below.
"""

import argparse
import sys
from dataclasses import dataclass
from functools import cache

import numpy as np

from rag import config


@dataclass(frozen=True)
class ModelProfile:
    dim: int
    query_prefix: str = ""  # prepended to search queries
    document_prefix: str = ""  # prepended to stored chunks
    trust_remote_code: bool = False


# Known models. Each needs its own prefixes: using the wrong ones quietly hurts retrieval.
# To try another model, add it here, set EMBED_MODEL and EMBED_DIM in .env, then rebuild the DB.
MODEL_PROFILES = {
    "BAAI/bge-small-en-v1.5": ModelProfile(
        dim=384,
        query_prefix="Represent this sentence for searching relevant passages: ",
    ),
    "BAAI/bge-base-en-v1.5": ModelProfile(
        dim=768,
        query_prefix="Represent this sentence for searching relevant passages: ",
    ),
    "nomic-ai/nomic-embed-text-v1.5": ModelProfile(
        dim=768,
        query_prefix="search_query: ",
        document_prefix="search_document: ",
        trust_remote_code=True,
    ),
}


def profile(model_name: str = config.EMBED_MODEL) -> ModelProfile:
    if model_name not in MODEL_PROFILES:
        sys.exit(
            f"No profile for embedding model '{model_name}'. Add it to MODEL_PROFILES in "
            f"rag/embedder.py (vector size and query/document prefixes from its model card)."
        )
    p = MODEL_PROFILES[model_name]
    if p.dim != config.EMBED_DIM:
        sys.exit(f"EMBED_DIM is {config.EMBED_DIM}, but {model_name} makes {p.dim}-d vectors. Fix .env.")
    return p


def resolve_device(setting: str = config.EMBED_DEVICE) -> str:
    if setting != "auto":
        return setting
    import torch

    return "mps" if torch.backends.mps.is_available() else "cpu"


def _load_failed(model_name: str, e: Exception):
    # An expired Hugging Face token makes even public models fail, often with a misleading
    # "Unrecognized processing class" or "Repository Not Found".
    sys.exit(
        f"Couldn't load {model_name}: {str(e).splitlines()[0]}\n"
        f"If you have a Hugging Face token stored and it may have expired, either:\n"
        f"  hf auth logout   (the models used here are public), or\n"
        f"  hf auth login    (with a fresh token), or\n"
        f"  add HF_HUB_DISABLE_IMPLICIT_TOKEN=1 to .env\n"
        f"If the model is already downloaded, HF_HUB_OFFLINE=1 also works."
    )


# --- Tokenizer only (fast: no model weights) -------------------------------------------------


@cache
def tokenizer(model_name: str = config.EMBED_MODEL):
    from transformers import AutoTokenizer

    p = profile(model_name)
    try:
        return AutoTokenizer.from_pretrained(model_name, trust_remote_code=p.trust_remote_code)
    except (OSError, ValueError) as e:
        _load_failed(model_name, e)


# Re-tokenizing a cut piece can come out a token longer at its edges; this margin keeps the
# piece within the model's limit so nothing gets silently truncated.
_EDGE_MARGIN = 2


def chunk_limit(model_name: str = config.EMBED_MODEL) -> int:
    """Max tokens of text per chunk: the model's limit minus special tokens, the document prefix
    and a small margin."""
    if config.CHUNK_MAX_TOKENS:
        return config.CHUNK_MAX_TOKENS - _EDGE_MARGIN
    tok = tokenizer(model_name)
    model_max = min(tok.model_max_length, 8192)  # some tokenizers report a huge sentinel value
    prefix = len(tok(profile(model_name).document_prefix, add_special_tokens=False)["input_ids"])
    return model_max - tok.num_special_tokens_to_add() - prefix - _EDGE_MARGIN


def split_text(text: str, model_name: str = config.EMBED_MODEL) -> list[str]:
    """Split text into pieces that fit the model, overlapping by CHUNK_OVERLAP_TOKENS.

    Most answers fit whole and come back as a single piece.
    """
    limit = chunk_limit(model_name)
    # verbose=False: long texts are expected here (they're the ones being split), so skip the
    # "longer than the maximum sequence length" warning.
    enc = tokenizer(model_name)(text, add_special_tokens=False, return_offsets_mapping=True, verbose=False)
    offsets = enc["offset_mapping"]
    if len(offsets) <= limit:
        return [text]
    step = max(1, limit - config.CHUNK_OVERLAP_TOKENS)
    pieces = []
    for start in range(0, len(offsets), step):
        window = offsets[start:start + limit]
        pieces.append(text[window[0][0]:window[-1][1]].strip())
        if start + limit >= len(offsets):
            break
    return pieces


# --- The model ---------------------------------------------------------------------------------


class Embedder:
    """Loads the model on first use. Vectors are float32 and L2-normalized (cosine-ready)."""

    def __init__(self, model_name: str = config.EMBED_MODEL, device: str | None = None):
        self.model_name = model_name
        self.profile = profile(model_name)
        self.device = device or resolve_device()
        self._model = None

    @property
    def model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            try:
                self._model = SentenceTransformer(
                    self.model_name, device=self.device, trust_remote_code=self.profile.trust_remote_code
                )
            except (OSError, ValueError) as e:
                _load_failed(self.model_name, e)
            get_dim = getattr(self._model, "get_embedding_dimension", None) or \
                self._model.get_sentence_embedding_dimension
            if get_dim() != self.profile.dim:
                sys.exit(f"{self.model_name} produced {get_dim()}-d vectors, expected {self.profile.dim}.")
        return self._model

    def _encode(self, texts: list[str], show_progress: bool) -> np.ndarray:
        return self.model.encode(
            texts,
            batch_size=config.EMBED_BATCH_SIZE,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=show_progress,
        ).astype(np.float32)

    def embed_documents(self, texts: list[str], show_progress: bool = False) -> np.ndarray:
        return self._encode([self.profile.document_prefix + t for t in texts], show_progress)

    def embed_query(self, text: str) -> np.ndarray:
        return self._encode([self.profile.query_prefix + text], False)[0]


def check() -> None:
    """Load the configured model (downloading it the first time) and run a small sanity test."""
    import os
    from huggingface_hub import constants

    emb = Embedder()
    print(f"model          {emb.model_name}")
    print(f"device         {emb.device}")
    print(f"cache          {os.environ.get('HF_HOME') or constants.HF_HUB_CACHE}")
    print(f"dimension      {emb.profile.dim} (EMBED_DIM {config.EMBED_DIM})")
    _ = emb.model
    print(f"max tokens     {emb.model.max_seq_length} model, {chunk_limit()} per chunk, "
          f"overlap {config.CHUNK_OVERLAP_TOKENS}")
    print(f"query prefix   {emb.profile.query_prefix!r}")
    print(f"doc prefix     {emb.profile.document_prefix!r}")

    # Made-up sentences: the related pair should score clearly higher than the unrelated one.
    docs = emb.embed_documents([
        "I want to get better at managing my time and keeping up with readings.",
        "I spend most weekends hiking and playing guitar with friends.",
    ])
    q = emb.embed_query("students who struggle with time management")
    related, unrelated = float(docs[0] @ q), float(docs[1] @ q)
    print(f"sanity test    related {related:.3f} vs unrelated {unrelated:.3f} -> "
          f"{'OK' if related > unrelated else 'UNEXPECTED'}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m rag.embedder", description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=["check"])
    parser.parse_args()
    check()


if __name__ == "__main__":
    main()
