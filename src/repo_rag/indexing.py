"""Create, persist and load a local FAISS index without pickle."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypeVar

import faiss
import numpy as np

from repo_rag.chunking import DEFAULT_CHUNK_OVERLAP, Chunk, split_file
from repo_rag.cpu_tuning import SynchronizedEmbeddings
from repo_rag.repository import Repository
from repo_rag.retrieval import (
    Source,
    keyword_rank,
    reciprocal_rank_fusion,
    technology_stack_queries,
)
from repo_rag.scanner import SCAN_POLICY_VERSION, ScanResult, repository_state

if TYPE_CHECKING:
    from langchain_huggingface import HuggingFaceEmbeddings

CHUNK_SIZE = 1000
CHUNK_OVERLAP = DEFAULT_CHUNK_OVERLAP
EMBEDDING_BATCH_SIZE = 128
MAX_SCOPE_INDEX_BYTES = 256_000_000
MAX_CHUNKS = 10_000
MAX_INDEX_GENERATIONS_BYTES = 1_000_000_000
MAX_RERANK_CANDIDATES = 25

ProgressCallback = Callable[[str, int, int], None]
Candidate = TypeVar("Candidate", bound=Chunk | Source)
INDEX_BUILD_LOCK = threading.Lock()
LOGGER = logging.getLogger(__name__)


class IncompatibleIndexError(ValueError):
    """An existing index cannot be reused under the current configuration."""


class Embeddings(Protocol):
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


def create_embeddings(model: str) -> HuggingFaceEmbeddings:
    from langchain_huggingface import HuggingFaceEmbeddings

    return HuggingFaceEmbeddings(
        model_name=model,
        model_kwargs={"device": "cpu"},
        encode_kwargs={"normalize_embeddings": True},
    )


def _vectors(values: list[list[float] | np.ndarray]) -> np.ndarray:
    vectors = np.asarray(values, dtype="float32")
    if vectors.ndim != 2 or not vectors.size or not np.isfinite(vectors).all():
        raise ValueError("Embedding model returned invalid vectors.")
    if np.any(np.linalg.norm(vectors, axis=1) == 0):
        raise ValueError("Embedding model returned a zero vector.")
    faiss.normalize_L2(vectors)
    return vectors


def build_index(
    scan: ScanResult,
    repository: Path,
    destination: Path,
    model: str,
    embeddings: Embeddings,
    on_progress: ProgressCallback | None = None,
    tune_embeddings: Callable[[list[str]], None] | None = None,
    reuse_embeddings: bool = True,
) -> dict:
    chunks = []
    for source in scan.files:
        chunks.extend(split_file(source))
        if len(chunks) > MAX_CHUNKS:
            raise ValueError(f"Repository exceeds {MAX_CHUNKS} chunks; reduce indexed data.")
    if not chunks:
        raise ValueError("No indexable text found in the repository.")
    previous_vectors: dict[str, np.ndarray] = {}
    if reuse_embeddings and (destination / "current").exists():
        try:
            previous_index, previous_chunks, _ = load_index(destination, repository, model)
            if previous_index.d * len(chunks) * 4 > MAX_SCOPE_INDEX_BYTES:
                raise ValueError("Reused vectors exceed the index memory limit.")
            needed_texts = {chunk.text for chunk in chunks}
            positions = {
                chunk.text: position
                for position, chunk in enumerate(previous_chunks)
                if chunk.text in needed_texts
            }
            for text, position in positions.items():
                vector = previous_index.reconstruct(position)
                norm = np.linalg.norm(vector)
                if not np.isfinite(vector).all() or not np.isfinite(norm) or norm == 0:
                    raise ValueError("Existing index contains invalid vectors.")
                previous_vectors[text] = vector
        except IncompatibleIndexError:
            pass
        except (RuntimeError, ValueError) as exc:
            previous_vectors.clear()
            LOGGER.warning("Existing index could not be reused; rebuilding all chunks: %s", exc)
            if on_progress:
                on_progress("reuse_unavailable", 0, 0)
    embedded_chunks: list[list[float] | np.ndarray | None] = [
        previous_vectors.get(chunk.text) for chunk in chunks
    ]
    if on_progress:
        on_progress("embedding", 0, len(chunks))
    pending = [position for position, vector in enumerate(embedded_chunks) if vector is None]
    completed = len(chunks) - len(pending)
    if on_progress and completed:
        on_progress("embedding", completed, len(chunks))
    if pending and tune_embeddings is not None:
        if on_progress:
            on_progress("tuning", completed, len(chunks))
        tune_embeddings([chunks[position].text for position in pending])
    for start in range(0, len(pending), EMBEDDING_BATCH_SIZE):
        positions = pending[start : start + EMBEDDING_BATCH_SIZE]
        batch_vectors = embeddings.embed_documents(
            [chunks[position].text for position in positions]
        )
        if len(batch_vectors) != len(positions):
            raise ValueError("Embedding count does not match chunk count.")
        if previous_vectors and any(
            len(vector) != len(next(iter(previous_vectors.values()))) for vector in batch_vectors
        ):
            raise ValueError(
                "Embedding dimensions changed; disable EMBEDDING_REUSE and rebuild the index."
            )
        for position, vector in zip(positions, batch_vectors, strict=True):
            embedded_chunks[position] = vector
        completed += len(positions)
        if on_progress:
            on_progress("embedding", completed, len(chunks))
    if any(vector is None for vector in embedded_chunks):
        raise ValueError("Embedding count does not match chunk count.")
    vectors = _vectors([vector for vector in embedded_chunks if vector is not None])
    if len(vectors) != len(chunks):
        raise ValueError("Embedding count does not match chunk count.")
    index = faiss.IndexFlatIP(vectors.shape[1])
    index.add(vectors)
    metadata = {
        "version": 1,
        "scan_policy_version": SCAN_POLICY_VERSION,
        "repository": str(repository.resolve()),
        "revision": scan.revision,
        "fingerprint": scan.fingerprint,
        "file_state": scan.file_state,
        "model": model,
        "chunk_size": CHUNK_SIZE,
        "chunk_overlap": CHUNK_OVERLAP,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "skipped": scan.skipped,
        "chunks": [chunk.to_dict() for chunk in chunks],
    }
    destination.mkdir(parents=True, exist_ok=True)
    generation = uuid.uuid4().hex
    generation_dir = destination / generation
    generation_dir.mkdir()
    pointer_path: Path | None = None
    published = False
    try:
        if on_progress:
            on_progress("saving", 0, 1)
        faiss.write_index(index, str(generation_dir / "index.faiss"))
        (generation_dir / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
        generation_size = sum(path.stat().st_size for path in generation_dir.iterdir())
        if generation_size > MAX_SCOPE_INDEX_BYTES:
            raise ValueError("Index exceeds the storage size limit; reduce indexed data.")
        stored = 0
        for directory in destination.iterdir():
            if (
                directory.is_dir()
                and not directory.is_symlink()
                and len(directory.name) == 32
                and all(character in "0123456789abcdef" for character in directory.name)
            ):
                for name in ("index.faiss", "metadata.json"):
                    path = directory / name
                    if path.is_file():
                        stored += path.stat().st_size
        if stored > MAX_INDEX_GENERATIONS_BYTES:
            raise ValueError("Index generation storage limit exceeded; inspect old generations.")
        # Publish only after both files are complete; an older index remains usable on failure.
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="ascii", dir=destination, delete=False
        ) as pointer:
            pointer_path = Path(pointer.name)
            pointer.write(generation)
        if scan.file_state is not None and repository_state(repository) != scan.file_state:
            raise ValueError("Repository changed while indexing; retry after file changes finish.")
        os.replace(pointer_path, destination / "current")
        published = True
    finally:
        if pointer_path is not None:
            pointer_path.unlink(missing_ok=True)
        if not published:
            (generation_dir / "index.faiss").unlink(missing_ok=True)
            (generation_dir / "metadata.json").unlink(missing_ok=True)
            generation_dir.rmdir()
    return metadata


def index_generation(destination: Path) -> str:
    generation = (destination / "current").read_text(encoding="ascii").strip()
    if len(generation) != 32 or any(ch not in "0123456789abcdef" for ch in generation):
        raise ValueError("Invalid index generation.")
    return generation


def index_storage_size(destination: Path, generation: str | None = None) -> int:
    if generation is None:
        generation = index_generation(destination)
    if len(generation) != 32 or any(ch not in "0123456789abcdef" for ch in generation):
        raise ValueError("Invalid index generation.")
    directory = destination / generation
    return (directory / "metadata.json").stat().st_size + (directory / "index.faiss").stat().st_size


def load_index(
    destination: Path, repository: Path, model: str, generation: str | None = None
) -> tuple:
    try:
        if generation is None:
            generation = index_generation(destination)
        if index_storage_size(destination, generation) > MAX_SCOPE_INDEX_BYTES:
            raise ValueError("Index exceeds the storage size limit; reduce indexed data.")
        directory = destination / generation
        metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        if metadata["version"] != 1:
            raise IncompatibleIndexError("Unsupported index format.")
        if metadata.get("scan_policy_version") != SCAN_POLICY_VERSION:
            raise IncompatibleIndexError("Index scan policy changed; rebuild the index.")
        fingerprint = metadata["fingerprint"]
        file_state = metadata.get("file_state")
        for value in (fingerprint, file_state):
            if value is not None and (
                not isinstance(value, str)
                or len(value) != 64
                or any(ch not in "0123456789abcdef" for ch in value)
            ):
                raise ValueError("Invalid index fingerprint; rebuild it.")
        if fingerprint is None:
            raise ValueError("Missing index fingerprint; rebuild it.")
        if metadata["repository"] != str(repository.resolve()):
            raise IncompatibleIndexError("Index belongs to a different repository; rebuild it.")
        if metadata["model"] != model:
            raise IncompatibleIndexError("Embedding model changed; rebuild the index.")
        if (metadata["chunk_size"], metadata["chunk_overlap"]) != (CHUNK_SIZE, CHUNK_OVERLAP):
            raise IncompatibleIndexError("Chunk settings changed; rebuild the index.")
        chunks = [Chunk(**item) for item in metadata["chunks"]]
        index = faiss.read_index(str(directory / "index.faiss"))
        if index.ntotal != len(chunks) or index.d <= 0 or not isinstance(index, faiss.IndexFlatIP):
            raise ValueError("Index and metadata do not match.")
        return index, chunks, metadata
    except (OSError, KeyError, TypeError, json.JSONDecodeError, RuntimeError) as exc:
        raise ValueError(f"Cannot load index: {exc}") from exc


def index_directory(base: Path, repository: Repository, legacy: bool = False) -> Path:
    """Keep the original single-root index and namespace multi-repository indexes."""
    if legacy:
        return base
    if len(repository.identity) != 64 or any(
        character not in "0123456789abcdef" for character in repository.identity
    ):
        raise ValueError("Invalid repository identity.")
    return base / "repositories" / repository.identity


def keyword_search(
    _index,
    chunks: list[Chunk],
    _embeddings: Embeddings,
    question: str,
    limit: int = 5,
    *,
    check: Callable[[], None] | None = None,
) -> list[Chunk]:
    """Search one index with bounded literal, case-insensitive matching."""
    ranked = keyword_rank(question, chunks, limit=limit, check=check)
    if not isinstance(ranked, list):
        raise RuntimeError("Unexpected keyword search result.")
    return ranked


def keyword_search_all(
    indexes,
    _embeddings: Embeddings,
    question: str,
    limit: int = 5,
    *,
    check: Callable[[], None] | None = None,
) -> list[Source]:
    """Search every index literally and rank candidates globally."""
    if not question.strip():
        raise ValueError("Enter a question.")
    candidates: list[Source] = []
    seen: set[tuple[str, str, int, int]] = set()
    for repository, _index, chunks in indexes:
        if check is not None:
            check()
        if not chunks:
            continue
        for chunk in keyword_rank(question, chunks, limit=len(chunks), check=check):
            if not isinstance(chunk, Chunk):
                continue
            key = (repository.identity, chunk.path, chunk.start_line, chunk.end_line)
            if key in seen:
                continue
            seen.add(key)
            candidates.append(
                Source(
                    repository.label,
                    chunk,
                    repository.identity,
                )
            )
    if check is not None:
        check()
    if not candidates:
        return []
    ranked = keyword_rank(question, candidates, limit=len(candidates), check=check)
    return [source for source in ranked if isinstance(source, Source)][:limit]


def hybrid_search(
    index,
    chunks: list[Chunk],
    embeddings: Embeddings,
    question: str,
    limit: int = 5,
    *,
    check: Callable[[], None] | None = None,
) -> list[Chunk]:
    """Combine semantic and keyword rankings with reciprocal rank fusion."""
    semantic = search(index, chunks, embeddings, question, limit=max(limit * 2, limit), check=check)
    if check is not None:
        check()
    keyword = keyword_search(
        index, chunks, embeddings, question, limit=max(limit * 2, limit), check=check
    )
    if check is not None:
        check()
    fused = reciprocal_rank_fusion([semantic, keyword], limit=limit)
    return [source for source in fused if isinstance(source, Chunk)]


def hybrid_search_all(
    indexes,
    embeddings: Embeddings,
    question: str,
    limit: int = 5,
    *,
    check: Callable[[], None] | None = None,
) -> list[Source]:
    """Fuse global semantic and keyword rankings for All repositories."""
    semantic = search_all(indexes, embeddings, question, limit=max(limit * 2, limit), check=check)
    if check is not None:
        check()
    keyword = keyword_search_all(
        indexes, embeddings, question, limit=max(limit * 2, limit), check=check
    )
    if check is not None:
        check()
    fused = reciprocal_rank_fusion([semantic, keyword], limit=limit)
    return [source for source in fused if isinstance(source, Source)]


def _embed_query(embeddings: Embeddings, question: str, check: Callable[[], None] | None):
    if check is not None and isinstance(embeddings, SynchronizedEmbeddings):
        return embeddings.embed_query_checked(question, check)
    return embeddings.embed_query(question)


def _rerank_vectors(values: object, count: int) -> np.ndarray:
    try:
        vectors = np.asarray(values)
        if vectors.ndim != 2 or vectors.shape[0] != count or vectors.shape[1] == 0:
            raise ValueError
        if vectors.dtype.kind not in "iuf":
            raise ValueError
        vectors = vectors.astype("float64")
        if not np.isfinite(vectors).all():
            raise ValueError
        scales = np.max(np.abs(vectors), axis=1, keepdims=True)
        if np.any(scales == 0):
            raise ValueError
        vectors = vectors / scales
        return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Embedding model returned invalid vectors.") from None


def semantic_rerank(
    question: str,
    candidates: list[Candidate],
    embeddings: Embeddings,
    *,
    check: Callable[[], None] | None = None,
) -> list[Candidate]:
    """Rank up to 25 original candidates by cosine similarity to the full question."""
    if not question.strip():
        raise ValueError("Enter a question.")
    if len(candidates) > MAX_RERANK_CANDIDATES:
        raise ValueError(f"Semantic reranking supports at most {MAX_RERANK_CANDIDATES} candidates.")
    if check is not None:
        check()
    if not candidates:
        return []
    queries = [question, *technology_stack_queries(question)]
    query_vectors = []
    for query in queries:
        query_vectors.append(_embed_query(embeddings, query, check))
        if check is not None:
            check()
    query_matrix = _rerank_vectors(query_vectors, len(queries))
    texts = [
        candidate.chunk.text if isinstance(candidate, Source) else candidate.text
        for candidate in candidates
    ]
    if check is not None:
        check()
    if check is not None and isinstance(embeddings, SynchronizedEmbeddings):
        documents = embeddings.embed_documents_checked(texts, check)
    else:
        documents = embeddings.embed_documents(texts)
    if check is not None:
        check()
    vectors = _rerank_vectors(documents, len(candidates))
    if vectors.shape[1] != query_matrix.shape[1]:
        raise ValueError("Embedding dimensions do not match.")
    scores = vectors @ query_matrix.T
    if len(queries) == 1:
        return [candidates[i] for i in sorted(range(len(candidates)), key=lambda i: -scores[i, 0])]
    fused_scores = [0.0] * len(candidates)
    for query_index in range(len(queries)):
        ranked = sorted(range(len(candidates)), key=lambda i: (-scores[i, query_index], i))
        for rank, candidate_index in enumerate(ranked, 1):
            fused_scores[candidate_index] += 1.0 / (60 + rank)
    return [
        candidates[i] for i in sorted(range(len(candidates)), key=lambda i: (-fused_scores[i], i))
    ]


def search_all(
    indexes,
    embeddings: Embeddings,
    question: str,
    limit: int = 5,
    *,
    check: Callable[[], None] | None = None,
) -> list[Source]:
    """Merge each index's candidates using cosine similarity to the same query."""
    if not question.strip():
        raise ValueError("Enter a question.")
    if limit <= 0:
        raise ValueError("Search limit must be positive.")
    extra_queries = technology_stack_queries(question)
    if extra_queries:
        ranked = [
            _search_all_query(indexes, embeddings, query, max(limit * 2, limit), check)
            for query in (question, *extra_queries)
        ]
        return [
            source
            for source in reciprocal_rank_fusion(ranked, limit=limit)
            if isinstance(source, Source)
        ]
    return _search_all_query(indexes, embeddings, question, limit, check)


def _search_all_query(
    indexes,
    embeddings: Embeddings,
    question: str,
    limit: int,
    check: Callable[[], None] | None,
) -> list[Source]:
    """Return one globally ranked semantic candidate list."""
    if check is not None:
        check()
    vector = _vectors([_embed_query(embeddings, question, check)])
    candidates = []
    for repository, index, chunks in indexes:
        if check is not None:
            check()
        if vector.shape[1] != index.d:
            raise ValueError("Embedding dimensions changed; rebuild the index.")
        scores, indices = index.search(vector, min(limit, len(chunks)))
        for score, number in zip(scores[0], indices[0]):
            if number >= 0:
                if not np.isfinite(score):
                    raise ValueError("Index returned an invalid similarity score; rebuild it.")
                candidates.append(
                    (float(score), repository.identity, int(number), repository, chunks)
                )
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    return [
        Source(repo.label, chunks[number], repo.identity)
        for _, _, number, repo, chunks in candidates[:limit]
    ]


def search(
    index,
    chunks: list[Chunk],
    embeddings: Embeddings,
    question: str,
    limit: int = 5,
    *,
    check: Callable[[], None] | None = None,
):
    if not question.strip():
        raise ValueError("Enter a question.")
    queries = [question, *technology_stack_queries(question)]

    candidate_count = min(limit * (2 if len(queries) > 1 else 1), len(chunks))
    ranked_indices = []
    for query in queries:
        if check is not None:
            check()
        vector = _vectors([_embed_query(embeddings, query, check)])
        if check is not None:
            check()
        if vector.shape[1] != index.d:
            raise ValueError("Embedding dimensions changed; rebuild the index.")
        _, indices = index.search(vector, candidate_count)
        if check is not None:
            check()
        ranked_indices.append([int(i) for i in indices[0] if i >= 0])

    if len(ranked_indices) > 1:
        ranked = [[chunks[index] for index in indices] for indices in ranked_indices]
        fused = reciprocal_rank_fusion(ranked, limit=limit)
        return [source for source in fused if isinstance(source, Chunk)]

    results = []
    seen = set()
    for rank in range(candidate_count):
        for indices in ranked_indices:
            if rank < len(indices) and indices[rank] not in seen:
                seen.add(indices[rank])
                results.append(chunks[indices[rank]])
                if len(results) == limit:
                    return results
    return results
