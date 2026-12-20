"""Turnkey embedding provider adapters for OpenAI, Ollama, and HuggingFace."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable, List, Optional, Sequence, Union


class OpenAIEmbedder:
    """Embedding provider backed by the OpenAI Embeddings API."""

    def __init__(
        self,
        model: str = "text-embedding-3-small",
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        batch_size: int = 64,
    ) -> None:
        """Initialize OpenAIEmbedder.

        Args:
            model: OpenAI embedding model name.
            api_key: API key (defaults to ``OPENAI_API_KEY`` env var).
            base_url: Optional OpenAI-compatible base URL.
            batch_size: Number of texts per API request.
        """
        self.model = model
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY")
        self.base_url = base_url
        self.batch_size = max(1, int(batch_size))
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                from openai import OpenAI
            except ImportError:
                raise ImportError(
                    "openai is required to use OpenAIEmbedder. Install with: pip install openai"
                )
            kwargs: dict[str, Any] = {}
            if self.api_key:
                kwargs["api_key"] = self.api_key
            if self.base_url:
                kwargs["base_url"] = self.base_url
            self._client = OpenAI(**kwargs)
        return self._client

    def encode(self, texts: Sequence[str]) -> List[List[float]]:
        """Generate float embeddings for a sequence of texts."""
        if not texts:
            return []
        client = self._get_client()
        vectors: List[List[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = list(texts[i : i + self.batch_size])
            resp = client.embeddings.create(model=self.model, input=batch)
            vectors.extend([list(item.embedding) for item in resp.data])
        return vectors

    def __call__(self, texts: Sequence[str]) -> List[List[float]]:
        return self.encode(texts)


class OllamaEmbedder:
    """Zero-dependency embedding provider for local Ollama servers."""

    def __init__(
        self,
        model: str = "nomic-embed-text",
        base_url: str = "http://localhost:11434",
        timeout: float = 30.0,
    ) -> None:
        """Initialize OllamaEmbedder.

        Args:
            model: Ollama embedding model name (e.g. ``nomic-embed-text``).
            base_url: Ollama server URL.
            timeout: Request timeout in seconds.
        """
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _post_json(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            url=f"{self.base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def encode(self, texts: Sequence[str]) -> List[List[float]]:
        """Generate float embeddings using Ollama's ``/api/embed`` endpoint."""
        if not texts:
            return []
        try:
            data = self._post_json(
                "/api/embed",
                {"model": self.model, "input": list(texts)},
            )
            if "embeddings" in data:
                return [list(vec) for vec in data["embeddings"]]
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise

        # Legacy Ollama fallback (/api/embeddings handles one prompt at a time)
        vectors: List[List[float]] = []
        for text in texts:
            data = self._post_json(
                "/api/embeddings",
                {"model": self.model, "prompt": text},
            )
            vectors.append(list(data["embedding"]))
        return vectors

    def __call__(self, texts: Sequence[str]) -> List[List[float]]:
        return self.encode(texts)


class HuggingFaceEmbedder:
    """Local HuggingFace embedding provider backed by ``sentence-transformers``."""

    def __init__(
        self,
        model_name: str = "BAAI/bge-small-en-v1.5",
        device: Optional[str] = None,
        normalize_embeddings: bool = True,
    ) -> None:
        """Initialize HuggingFaceEmbedder.

        Args:
            model_name: HuggingFace model repo ID or local path.
            device: Optional PyTorch device (e.g. ``"cpu"``, ``"cuda"``).
            normalize_embeddings: Whether to L2-normalize output vectors.
        """
        self.model_name = model_name
        self.device = device
        self.normalize_embeddings = normalize_embeddings
        self._model: Any = None

    def _get_model(self) -> Any:
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError:
                raise ImportError(
                    "sentence-transformers is required to use HuggingFaceEmbedder. "
                    "Install with: pip install sentence-transformers"
                )
            kwargs: dict[str, Any] = {}
            if self.device:
                kwargs["device"] = self.device
            self._model = SentenceTransformer(self.model_name, **kwargs)
        return self._model

    def encode(self, texts: Sequence[str]) -> List[List[float]]:
        """Generate float embeddings using SentenceTransformer."""
        if not texts:
            return []
        model = self._get_model()
        arr = model.encode(list(texts), normalize_embeddings=self.normalize_embeddings)
        return [list(map(float, row)) for row in arr]

    def __call__(self, texts: Sequence[str]) -> List[List[float]]:
        return self.encode(texts)


def resolve_embedder(
    embedder: Optional[Union[str, Callable[[Sequence[str]], Any], Any]],
) -> Optional[Any]:
    """Resolve a provider shorthand string or embedder object into an embedder instance.

    Supported shorthand strings:
      - ``"openai"`` or ``"openai:<model>"``
      - ``"ollama"`` or ``"ollama:<model>"``
      - ``"huggingface"`` / ``"hf"`` or ``"huggingface:<model>"`` / ``"hf:<model>"``
    """
    if embedder is None:
        return None
    if not isinstance(embedder, str):
        return embedder

    raw = embedder.strip()
    provider, _, model_name = raw.partition(":")
    provider_key = provider.lower()
    model_name = model_name.strip()

    if provider_key == "openai":
        return OpenAIEmbedder(model=model_name) if model_name else OpenAIEmbedder()
    if provider_key == "ollama":
        return OllamaEmbedder(model=model_name) if model_name else OllamaEmbedder()
    if provider_key in ("huggingface", "hf"):
        return HuggingFaceEmbedder(model_name=model_name) if model_name else HuggingFaceEmbedder()

    raise ValueError(
        f"Unknown embedder shorthand {embedder!r}. "
        "Expected 'openai[:model]', 'ollama[:model]', 'huggingface[:model]', 'hf[:model]', "
        "a callable, or an object with an .encode() method."
    )
