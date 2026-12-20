"""Create, persist and load a local FAISS index without pickle."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import stat
import tempfile
import threading
import unicodedata
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypeVar

import faiss
import numpy as np

from rag_repo.core.chunking import DEFAULT_CHUNK_OVERLAP, Chunk, split_file
from rag_repo.core.cpu_tuning import SynchronizedEmbeddings
from rag_repo.core.repository import Repository
from rag_repo.core.retrieval import (
    Source,
    keyword_rank,
    reciprocal_rank_fusion,
    technology_stack_queries,
)
from rag_repo.core.scanner import SCAN_POLICY_VERSION, ScanResult, repository_state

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
INDEX_PUBLISH_LOCK = threading.RLock()
LOGGER = logging.getLogger(__name__)


class IncompatibleIndexError(ValueError):
    """An existing index cannot be reused under the current configuration."""


class IndexBuildInputError(ValueError):
    """The selected repository contents cannot produce a supported index."""

    def __init__(self, public_message: str) -> None:
        self.public_message = public_message
        super().__init__(public_message)


def _strict_json_loads(text: str):
    def reject_duplicate_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON metadata key.")
            result[key] = value
        return result

    def reject_constant(value: str):
        raise ValueError(f"Invalid JSON constant: {value}")

    def parse_finite_float(value: str) -> float:
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("Non-finite JSON number.")
        return parsed

    return json.loads(
        text,
        object_pairs_hook=reject_duplicate_keys,
        parse_constant=reject_constant,
        parse_float=parse_finite_float,
    )


class Embeddings(Protocol):
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


MANIFEST_VERSION = 1
MANIFEST_FILENAME = "manifest.json"


def _source_hash(source) -> str:
    if isinstance(source.content_hash, str) and len(source.content_hash) == 64:
        return source.content_hash
    return hashlib.sha256(source.text.encode("utf-8")).hexdigest()


def _valid_manifest_path(path: object) -> bool:
    if not isinstance(path, str) or not path or "\\" in path:
        return False
    if any(unicodedata.category(character).startswith("C") for character in path):
        return False
    if path.startswith("/") or ":" in path:
        return False
    parts = path.split("/")
    return all(part not in ("", ".", "..") for part in parts)


def _is_reparse_point(path: Path) -> bool:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(metadata.st_mode):
        return True
    if os.name == "nt":
        reparse_attribute = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if getattr(metadata, "st_file_attributes", 0) & reparse_attribute:
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
    return False


def _reject_reparse_components(path: Path) -> None:
    absolute = Path(os.path.abspath(path))
    for candidate in reversed((absolute, *absolute.parents)):
        if _is_reparse_point(candidate):
            raise ValueError("Index paths must not contain symlinks, junctions, or reparse points.")


def _read_previous_manifest(
    destination: Path, repository: Path, previous_chunks: list[Chunk] | None = None
) -> tuple[dict | None, str | None]:
    """Read a manifest for chunk reuse without making it authoritative for safety checks."""
    if not (destination / "current").is_file():
        return None, "missing"
    try:
        generation = index_generation(destination)
        directory = destination / generation
        metadata = _strict_json_loads((directory / "metadata.json").read_text(encoding="utf-8"))
        chunks = previous_chunks
        if chunks is None:
            chunks = [Chunk(**item) for item in metadata.get("chunks", [])]
        if metadata.get("repository") != str(repository.resolve()):
            return None, "repository mismatch"
        if metadata.get("scan_policy_version") != SCAN_POLICY_VERSION:
            return None, "scan policy mismatch"
        if (metadata.get("chunk_size"), metadata.get("chunk_overlap")) != (
            CHUNK_SIZE,
            CHUNK_OVERLAP,
        ):
            return None, "chunk settings mismatch"
        manifest = metadata.get("manifest")
        if manifest is None:
            manifest = metadata.get("file_manifest")
        if not isinstance(manifest, dict):
            return None, "missing"
        standalone_path = directory / MANIFEST_FILENAME
        if _is_reparse_point(standalone_path) or not standalone_path.is_file():
            return None, "standalone manifest missing"
        standalone = _strict_json_loads(standalone_path.read_text(encoding="utf-8"))
        if not isinstance(standalone, dict):
            return None, "invalid standalone manifest"
        if standalone != manifest:
            return None, "standalone manifest mismatch"
        if manifest.get("version") != MANIFEST_VERSION:
            return None, "unsupported manifest format"
        if manifest.get("repository") not in (None, str(repository.resolve())):
            return None, "manifest repository mismatch"
        if manifest.get("scan_policy_version") not in (None, SCAN_POLICY_VERSION):
            return None, "manifest scan policy mismatch"
        if manifest.get("chunk_size") not in (None, CHUNK_SIZE):
            return None, "manifest chunk size mismatch"
        if manifest.get("chunk_overlap") not in (None, CHUNK_OVERLAP):
            return None, "manifest chunk overlap mismatch"
        files = manifest.get("files")
        if not isinstance(files, dict):
            return None, "invalid manifest structure"
        used_indexes: set[int] = set()
        for path, entry in files.items():
            if not _valid_manifest_path(path):
                return None, "invalid manifest path"
            if not isinstance(entry, dict):
                return None, "invalid manifest entry"
            content_hash = entry.get("content_hash")
            indexes = entry.get("chunk_indexes")
            if (
                not isinstance(content_hash, str)
                or len(content_hash) != 64
                or any(character not in "0123456789abcdef" for character in content_hash)
                or not isinstance(indexes, list)
                or any(not isinstance(index, int) or isinstance(index, bool) for index in indexes)
            ):
                return None, "invalid manifest entry"
            for index in indexes:
                if index < 0 or index >= len(chunks):
                    return None, "manifest chunk association is out of bounds"
                if chunks[index].path != path:
                    return None, "manifest chunk association path mismatch"
                if index in used_indexes:
                    return None, "manifest has duplicate chunk associations"
                used_indexes.add(index)
            if indexes != sorted(indexes):
                return None, "manifest chunk associations are not ordered"
        expected_indexes = set(range(len(chunks)))
        if used_indexes != expected_indexes:
            return None, "manifest chunk associations do not cover the index"
        return manifest, None
    except (OSError, KeyError, TypeError, json.JSONDecodeError, ValueError, RuntimeError):
        return None, "missing or invalid manifest"


def create_embeddings(model: str, *, local_files_only: bool = False) -> HuggingFaceEmbeddings:
    from langchain_huggingface import HuggingFaceEmbeddings

    return HuggingFaceEmbeddings(
        model_name=model,
        model_kwargs={"device": "cpu", "local_files_only": local_files_only},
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
    repository_identity: str | None = None,
    check: Callable[[], None] | None = None,
) -> dict:
    if check is not None:
        check()
    previous_chunks: list[Chunk] | None = None
    previous_index = None
    if reuse_embeddings and (destination / "current").exists():
        try:
            previous_index, previous_chunks, _ = load_index(
                destination, repository, model, repository_identity=repository_identity
            )
        except IncompatibleIndexError:
            previous_index = None
            previous_chunks = None
        except (RuntimeError, ValueError) as exc:
            previous_index = None
            previous_chunks = None
            LOGGER.warning("Existing index could not be reused; rebuilding all chunks: %s", exc)
            if on_progress:
                on_progress("reuse_unavailable", 0, 0)

    if previous_chunks is None:
        try:
            manifest_metadata = _strict_json_loads(
                (destination / index_generation(destination) / "metadata.json").read_text(
                    encoding="utf-8"
                )
            )
            previous_chunks = [Chunk(**item) for item in manifest_metadata.get("chunks", [])]
        except (OSError, KeyError, TypeError, json.JSONDecodeError, ValueError, RuntimeError):
            previous_chunks = None

    manifest, manifest_reason = _read_previous_manifest(destination, repository, previous_chunks)
    chunks: list[Chunk] = []
    manifest_entries: dict[str, dict] = {}
    unchanged_files = 0
    modified_or_added_files = 0

    if manifest is not None:
        previous_files = manifest["files"]
        for source in scan.files:
            if check is not None:
                check()
            source_hash = _source_hash(source)
            entry = previous_files.get(source.path)
            reusable: list[Chunk] | None = None
            computed_chunks: list[Chunk] | None = None
            if entry is not None and entry["content_hash"] == source_hash:
                candidate_chunks = [previous_chunks[index] for index in entry["chunk_indexes"]]
                computed_chunks = split_file(source)
                if candidate_chunks == computed_chunks:
                    reusable = candidate_chunks
            if reusable is not None:
                start_indexes = list(range(len(chunks), len(chunks) + len(reusable)))
                chunks.extend(reusable)
                if len(chunks) > MAX_CHUNKS:
                    raise IndexBuildInputError(
                        f"Repository exceeds {MAX_CHUNKS} chunks; reduce indexed data."
                    )
                unchanged_files += 1
                if reusable:
                    manifest_entries[source.path] = {
                        "content_hash": source_hash,
                        "chunk_indexes": start_indexes,
                    }
            else:
                start_index = len(chunks)
                split_chunks = (
                    computed_chunks if computed_chunks is not None else split_file(source)
                )
                chunks.extend(split_chunks)
                if len(chunks) > MAX_CHUNKS:
                    raise IndexBuildInputError(
                        f"Repository exceeds {MAX_CHUNKS} chunks; reduce indexed data."
                    )
                modified_or_added_files += 1
                if split_chunks:
                    manifest_entries[source.path] = {
                        "content_hash": source_hash,
                        "chunk_indexes": list(range(start_index, start_index + len(split_chunks))),
                    }
    else:
        if (destination / "current").exists() and on_progress:
            on_progress("reuse_unavailable", 0, 0)
        for source in scan.files:
            if check is not None:
                check()
            start_index = len(chunks)
            split_chunks = split_file(source)
            chunks.extend(split_chunks)
            if len(chunks) > MAX_CHUNKS:
                raise IndexBuildInputError(
                    f"Repository exceeds {MAX_CHUNKS} chunks; reduce indexed data."
                )
            if split_chunks:
                manifest_entries[source.path] = {
                    "content_hash": _source_hash(source),
                    "chunk_indexes": list(range(start_index, start_index + len(split_chunks))),
                }
                modified_or_added_files += 1
    if len(chunks) > MAX_CHUNKS:
        raise IndexBuildInputError(f"Repository exceeds {MAX_CHUNKS} chunks; reduce indexed data.")
    if not chunks:
        raise IndexBuildInputError("No indexable text found in the repository.")
    removed_or_ineligible_files = 0
    if manifest is not None:
        current_paths = {source.path for source in scan.files}
        removed_or_ineligible_files = len(set(manifest["files"]) - current_paths)
    refresh_summary = {
        "mode": "incremental" if manifest is not None else "full",
        "unchanged_files": unchanged_files,
        "new_or_modified_files": (modified_or_added_files if manifest is not None else 0),
        "removed_or_ineligible_files": removed_or_ineligible_files,
        "manifest_reason": None if manifest is not None else manifest_reason,
    }
    manifest_document = {
        "version": MANIFEST_VERSION,
        "repository": str(repository.resolve()),
        "scan_policy_version": SCAN_POLICY_VERSION,
        "chunk_size": CHUNK_SIZE,
        "chunk_overlap": CHUNK_OVERLAP,
        "files": manifest_entries,
    }
    previous_vectors: dict[str, np.ndarray] = {}
    if reuse_embeddings and (destination / "current").exists():
        try:
            previous_index, previous_chunks, _ = load_index(
                destination, repository, model, repository_identity=repository_identity
            )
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
        if check is not None:
            check()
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
        "repository_identity": repository_identity,
        "revision": scan.revision,
        "fingerprint": scan.fingerprint,
        "file_state": scan.file_state,
        "model": model,
        "chunk_size": CHUNK_SIZE,
        "chunk_overlap": CHUNK_OVERLAP,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "skipped": scan.skipped,
        "chunks": [chunk.to_dict() for chunk in chunks],
        "manifest": manifest_document,
        "file_manifest": manifest_document,
        "refresh_summary": refresh_summary,
    }
    _reject_reparse_components(destination)
    destination.mkdir(parents=True, exist_ok=True)
    _validate_index_path(destination)
    generation = uuid.uuid4().hex
    generation_dir = destination / generation
    generation_dir.mkdir()
    pointer_path: Path | None = None
    published = False
    try:
        if check is not None:
            check()
        if on_progress:
            on_progress("saving", 0, 1)
        faiss.write_index(index, str(generation_dir / "index.faiss"))
        (generation_dir / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
        (generation_dir / MANIFEST_FILENAME).write_text(
            json.dumps(manifest_document), encoding="utf-8"
        )
        generation_size = sum(path.stat().st_size for path in generation_dir.iterdir())
        if generation_size > MAX_SCOPE_INDEX_BYTES:
            raise ValueError("Index exceeds the storage size limit; reduce indexed data.")
        stored = 0
        for directory in destination.iterdir():
            if (
                not _is_reparse_point(directory)
                and directory.is_dir()
                and len(directory.name) == 32
                and all(character in "0123456789abcdef" for character in directory.name)
            ):
                for name in ("index.faiss", "metadata.json", MANIFEST_FILENAME):
                    path = directory / name
                    if not _is_reparse_point(path) and path.is_file():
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
        with INDEX_PUBLISH_LOCK:
            if check is not None:
                check()
            os.replace(pointer_path, destination / "current")
            published = True
    finally:
        if pointer_path is not None:
            pointer_path.unlink(missing_ok=True)
        if not published:
            (generation_dir / "index.faiss").unlink(missing_ok=True)
            (generation_dir / "metadata.json").unlink(missing_ok=True)
            (generation_dir / MANIFEST_FILENAME).unlink(missing_ok=True)
            generation_dir.rmdir()
    return metadata


def index_generation(destination: Path) -> str:
    _validate_index_path(destination)
    pointer = destination / "current"
    if _is_reparse_point(pointer) or not pointer.is_file() or pointer.stat().st_size > 64:
        raise ValueError("Invalid index generation.")
    generation = pointer.read_text(encoding="ascii").strip()
    if len(generation) != 32 or any(ch not in "0123456789abcdef" for ch in generation):
        raise ValueError("Invalid index generation.")
    return generation


def index_storage_size(destination: Path, generation: str | None = None) -> int:
    _validate_index_path(destination)
    if generation is None:
        generation = index_generation(destination)
    if len(generation) != 32 or any(ch not in "0123456789abcdef" for ch in generation):
        raise ValueError("Invalid index generation.")
    directory = destination / generation
    if _is_reparse_point(directory) or not directory.is_dir():
        raise ValueError("Invalid index generation directory.")
    metadata_path = directory / "metadata.json"
    faiss_path = directory / "index.faiss"
    if (
        _is_reparse_point(metadata_path)
        or not metadata_path.is_file()
        or _is_reparse_point(faiss_path)
        or not faiss_path.is_file()
    ):
        raise ValueError("Invalid index files.")
    size = metadata_path.stat().st_size + faiss_path.stat().st_size
    manifest = directory / MANIFEST_FILENAME
    if _is_reparse_point(manifest):
        raise ValueError("Invalid index manifest.")
    if manifest.is_file():
        size += manifest.stat().st_size
    return size


def _validate_index_path(destination: Path) -> None:
    absolute = Path(os.path.abspath(destination))
    _reject_reparse_components(absolute)
    if not absolute.is_dir():
        raise ValueError("Invalid index directory.")


def load_index(
    destination: Path,
    repository: Path,
    model: str,
    generation: str | None = None,
    repository_identity: str | None = None,
) -> tuple:
    try:
        if generation is None:
            generation = index_generation(destination)
        if index_storage_size(destination, generation) > MAX_SCOPE_INDEX_BYTES:
            raise ValueError("Index exceeds the storage size limit; reduce indexed data.")
        directory = destination / generation
        metadata = _strict_json_loads((directory / "metadata.json").read_text(encoding="utf-8"))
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
        if (
            repository_identity is not None
            and metadata.get("repository_identity") != repository_identity
        ):
            raise IncompatibleIndexError("Repository identity changed; rebuild the index.")
        if metadata["model"] != model:
            raise IncompatibleIndexError("Embedding model changed; rebuild the index.")
        if (metadata["chunk_size"], metadata["chunk_overlap"]) != (CHUNK_SIZE, CHUNK_OVERLAP):
            raise IncompatibleIndexError("Chunk settings changed; rebuild the index.")
        chunk_items = metadata["chunks"]
        if not isinstance(chunk_items, list) or len(chunk_items) > MAX_CHUNKS:
            raise ValueError("Invalid index chunk metadata.")
        chunks = []
        for item in chunk_items:
            if (
                not isinstance(item, dict)
                or set(item) != {"path", "start_line", "end_line", "text"}
                or not _valid_manifest_path(item["path"])
                or not isinstance(item["text"], str)
                or not isinstance(item["start_line"], int)
                or isinstance(item["start_line"], bool)
                or not isinstance(item["end_line"], int)
                or isinstance(item["end_line"], bool)
                or item["start_line"] < 1
                or item["end_line"] < item["start_line"]
            ):
                raise ValueError("Invalid index chunk metadata.")
            chunks.append(Chunk(**item))
        index = faiss.read_index(str(directory / "index.faiss"))
        if index.ntotal != len(chunks) or index.d <= 0 or not isinstance(index, faiss.IndexFlatIP):
            raise ValueError("Index and metadata do not match.")
        return index, chunks, metadata
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError, RuntimeError) as exc:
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
