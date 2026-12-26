"""Shared repository, index-snapshot, and retrieval services."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import Callable

from rag_repo.core import indexing as indexing_module
from rag_repo.core import repository as repository_module
from rag_repo.core import scanner as scanner_module
from rag_repo.core.chunking import Chunk
from rag_repo.core.indexing import MAX_SCOPE_INDEX_BYTES
from rag_repo.core.repository import Repository
from rag_repo.core.retrieval import MAX_EVIDENCE_SOURCES, Source, prefer_source_mix


@dataclass(frozen=True)
class IndexSnapshot:
    """A fully loaded immutable published generation and its metadata."""

    repository: Repository
    generation: str
    index: object
    chunks: list[Chunk]
    metadata: dict
    size_bytes: int


def index_is_current(repository: Path, metadata: dict) -> bool:
    """Use the shared scanner freshness policy."""
    return scanner_module.index_is_current(repository, metadata)


def repository_labels(
    repositories: tuple[Repository, ...],
    *,
    legacy: bool,
    managed: bool,
    configured_label: str,
) -> dict[str, str]:
    """Return user-facing labels without exposing local absolute paths."""
    labels: dict[str, str] = {}
    by_identity = {}
    for repository in repositories:
        label = repository.label
        if legacy and not managed:
            label = PureWindowsPath(configured_label).name.removesuffix(".git") or label
        if label == "All repositories" or label in labels:
            label = f"{label} ({repository.identity})"
        labels[label] = repository.identity
        by_identity[repository.identity] = label
    return by_identity


def repository_scope(
    root: Path,
    *,
    single_url: str = "",
    urls: str = "",
    local_root: Path | None = None,
    configured_label: str = "",
) -> tuple[tuple[Repository, ...], bool, dict[str, str]]:
    """Discover the configured scope and its safe display labels."""
    repositories = repository_module.discover_repositories(
        root, single_url=single_url, urls=urls, local_root=local_root
    )
    if local_root is not None:
        repositories = tuple(
            replace(
                repository,
                label=f"{'Local' if repository.url is None else 'Managed'} - {repository.label}",
            )
            for repository in repositories
        )
    legacy = (
        local_root is None
        and not urls
        and len(repositories) == 1
        and repositories[0].path == root.absolute()
    )
    labels = repository_labels(
        repositories,
        legacy=legacy,
        managed=bool(single_url or urls),
        configured_label=configured_label,
    )
    return repositories, legacy, labels


def load_repository_snapshot(
    repository: Repository,
    index_root: Path,
    model: str,
    *,
    legacy: bool = False,
    generation: str | None = None,
    remaining_scope_bytes: int = MAX_SCOPE_INDEX_BYTES,
) -> IndexSnapshot:
    """Pin and load one published generation within the shared scope byte limit.

    Index generations are immutable after publication and are retained by the
    application; reading a pinned generation therefore remains safe while a
    refresh atomically publishes a newer pointer.
    """
    directory = indexing_module.index_directory(index_root, repository, legacy=legacy)
    selected_generation = generation or indexing_module.index_generation(directory)
    size = indexing_module.index_storage_size(directory, selected_generation)
    if size > remaining_scope_bytes:
        raise ValueError(
            "The selected scope exceeds the index size limit. Select fewer repositories or "
            "reduce indexed data and rebuild."
        )
    index, chunks, metadata = indexing_module.load_index(
        directory,
        repository.path,
        model,
        generation=selected_generation,
        repository_identity=repository.identity if repository.url is not None else None,
    )
    return IndexSnapshot(repository, selected_generation, index, chunks, metadata, size)


def retrieve_sources(
    indexes: list[tuple[Repository, object, list[Chunk]]],
    embeddings,
    question: str,
    method: str,
    *,
    all_repositories: bool,
    limit: int = MAX_EVIDENCE_SOURCES + 1,
    check: Callable[[], None] | None = None,
    search_functions: dict[str, tuple[Callable, Callable]] | None = None,
    source_mixer: Callable[[list[Source]], list[Source]] = prefer_source_mix,
) -> list[Source]:
    """Run the existing bounded retrieval mode and source-mix policy."""
    normalized_method = method.casefold()
    if normalized_method not in {"semantic", "keyword", "hybrid"}:
        raise ValueError("Unsupported search method.")
    if not indexes:
        raise ValueError("No indexed repositories are available.")
    search_functions = search_functions or {
        "semantic": (indexing_module.search, indexing_module.search_all),
        "keyword": (indexing_module.keyword_search, indexing_module.keyword_search_all),
        "hybrid": (indexing_module.hybrid_search, indexing_module.hybrid_search_all),
    }
    search_single, search_multiple = search_functions[normalized_method]
    if all_repositories:
        sources = search_multiple(indexes, embeddings, question, limit=limit, check=check)
    else:
        if len(indexes) != 1:
            raise ValueError("A single-repository search requires exactly one index.")
        repository, index, chunks = indexes[0]
        sources = [
            Source(repository.label, chunk)
            for chunk in search_single(
                index, chunks, embeddings, question, limit=limit, check=check
            )
        ]
    return source_mixer(sources)
