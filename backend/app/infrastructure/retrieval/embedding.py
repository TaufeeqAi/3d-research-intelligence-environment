"""Embedding adapters.

``HashingEmbedder`` needs no model and no network: it hashes words, word pairs and character
trigrams into a fixed number of dimensions. It measures lexical overlap, with some tolerance for
spelling variants, and is not a semantic model. It exists so the system runs, and is tested,
without a provider, and it is the dense baseline that a real model has to beat.

``HttpEmbedder`` calls any service that implements the common ``POST /embeddings`` contract
(an OpenAI-compatible endpoint, a local inference server). It sends document text to that
service, so pointing it at a third party is a data-governance decision, not only a setting.
"""

import hashlib
import itertools
import json
import math
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Sequence
from functools import lru_cache
from typing import Any

from app.core.metrics import MODEL_RETRIES, recorder
from app.domain.common.errors import InvalidInputError, UnavailableError
from app.domain.retrieval.lexical import terms
from app.domain.retrieval.models import HASHING_MODEL, HASHING_PROVIDER, EmbedderIdentity
from app.infrastructure.llm.metering import EMBEDDING, EMBEDDING_SERVICE, measured_call

_PAIR_WEIGHT = 0.5
_TRIGRAM_WEIGHT = 0.3


@lru_cache(maxsize=262_144)
def _slot(feature: str, dimensions: int) -> tuple[int, float]:
    value = int.from_bytes(hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest(), "big")
    return value % dimensions, 1.0 if value >> 63 else -1.0


class HashingEmbedder:
    def __init__(self, dimensions: int = 384) -> None:
        if dimensions < 32:
            raise InvalidInputError("a hashing embedding needs at least 32 dimensions")
        self._dimensions = dimensions

    @property
    def identity(self) -> EmbedderIdentity:
        return EmbedderIdentity(HASHING_PROVIDER, HASHING_MODEL, "1", self._dimensions)

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> tuple[float, ...]:
        return self._embed(text)

    def _embed(self, text: str) -> tuple[float, ...]:
        words = terms(text)
        features: defaultdict[str, float] = defaultdict(float)
        for word, count in Counter(words).items():
            # Sub-linear, so a word repeated ten times does not drown the others.
            features[f"w:{word}"] += 1.0 + math.log(count)
            padded = f"<{word}>"
            for start in range(len(padded) - 2):
                features[f"c:{padded[start : start + 3]}"] += _TRIGRAM_WEIGHT
        for first, second in itertools.pairwise(words):
            features[f"p:{first} {second}"] += _PAIR_WEIGHT

        vector = [0.0] * self._dimensions
        for feature, weight in features.items():
            index, sign = _slot(feature, self._dimensions)
            vector[index] += sign * weight
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            # Text without a single index term: a fixed direction, equally far from everything.
            vector[0] = 1.0
            return tuple(vector)
        return tuple(round(value / norm, 6) for value in vector)


class HttpEmbedder:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        dimensions: int,
        api_key: str | None = None,
        model_version: str = "1",
        send_dimensions: bool = False,
        batch_size: int = 64,
        timeout_seconds: float = 60.0,
        attempts: int = 3,
    ) -> None:
        if not base_url.lower().startswith(("http://", "https://")):
            raise InvalidInputError("the embedding service URL must start with http:// or https://")
        self._url = base_url.rstrip("/") + "/embeddings"
        self._model = model
        self._dimensions = dimensions
        self._api_key = api_key
        self._model_version = model_version
        self._send_dimensions = send_dimensions
        self._batch_size = batch_size
        self._timeout = timeout_seconds
        self._attempts = attempts

    @property
    def identity(self) -> EmbedderIdentity:
        return EmbedderIdentity("http", self._model, self._model_version, self._dimensions)

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        vectors: list[tuple[float, ...]] = []
        for start in range(0, len(texts), self._batch_size):
            vectors.extend(self._request(list(texts[start : start + self._batch_size])))
        return vectors

    def embed_query(self, text: str) -> tuple[float, ...]:
        return self._request([text])[0]

    def _request(self, texts: list[str]) -> list[tuple[float, ...]]:
        body: dict[str, Any] = {"model": self._model, "input": texts}
        if self._send_dimensions:
            body["dimensions"] = self._dimensions
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        request = urllib.request.Request(  # noqa: S310 - the scheme is checked in __init__
            self._url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
        )
        with measured_call(EMBEDDING_SERVICE, self._model, EMBEDDING):
            payload = self._send(request)
        try:
            rows = sorted(payload["data"], key=lambda row: row["index"])
            vectors = [tuple(float(value) for value in row["embedding"]) for row in rows]
        except (KeyError, TypeError, ValueError) as error:
            raise UnavailableError("the embedding service returned an unexpected answer") from error
        if len(vectors) != len(texts) or any(len(v) != self._dimensions for v in vectors):
            raise UnavailableError(
                "the embedding service returned vectors of another size than configured "
                f"({self._dimensions} dimensions)"
            )
        return vectors

    def _send(self, request: urllib.request.Request) -> dict[str, Any]:
        failure: Exception | None = None
        for attempt in range(self._attempts):
            if attempt:
                recorder.add(MODEL_RETRIES, provider=EMBEDDING_SERVICE, task=EMBEDDING)
                time.sleep(min(2.0**attempt, 10.0))
            try:
                with urllib.request.urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                    answer = json.loads(response.read())
            except urllib.error.HTTPError as error:
                failure = error
                if error.code == 429 or error.code >= 500:
                    continue
                break
            except (urllib.error.URLError, TimeoutError, ValueError) as error:
                failure = error
                continue
            if isinstance(answer, dict):
                return answer
            failure = ValueError("not a JSON object")
            break
        raise UnavailableError("the embedding service could not be used") from failure
