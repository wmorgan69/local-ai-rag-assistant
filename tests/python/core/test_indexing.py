import json
import os
import subprocess
from pathlib import Path

import faiss
import numpy as np
import pytest
from rag_repo.core.chunking import Chunk
from rag_repo.core.cpu_tuning import SynchronizedEmbeddings
from rag_repo.core.indexing import (
    build_index,
    hybrid_search,
    hybrid_search_all,
    index_directory,
    keyword_search,
    keyword_search_all,
    load_index,
    search,
    search_all,
    semantic_rerank,
)
from rag_repo.core.repository import Repository
from rag_repo.core.retrieval import Source, iterative_search
from rag_repo.core.scanner import scan_repository


def test_persist_reload_retrieve_and_reject_wrong_model(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    scan = scan_repository(repository)
    metadata = build_index(scan, repository, destination, "test-model", fake_embeddings)
    index, chunks, loaded = load_index(destination, repository, "test-model")
    assert loaded["fingerprint"] == metadata["fingerprint"]
    assert search(index, chunks, fake_embeddings, "MQTT")[0].path == "README.md"
    with pytest.raises(ValueError, match="model changed"):
        load_index(destination, repository, "other")
    with pytest.raises(ValueError, match="different repository"):
        load_index(destination, tmp_path, "test-model")


@pytest.mark.parametrize(
    "metadata_text",
    ['{"version":1,"version":1}', '{"version":1,"number":NaN}'],
)
def test_load_index_rejects_non_strict_metadata(
    repository, tmp_path, fake_embeddings, metadata_text
):
    destination = tmp_path / "index"
    build_index(scan_repository(repository), repository, destination, "test-model", fake_embeddings)
    generation = (destination / "current").read_text(encoding="ascii")
    (destination / generation / "metadata.json").write_text(metadata_text, encoding="utf-8")

    with pytest.raises(
        ValueError,
        match="Duplicate JSON metadata key|Invalid JSON constant|Non-finite JSON number",
    ):
        load_index(destination, repository, "test-model")


def test_load_index_rejects_format_controls_in_source_paths(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    build_index(scan_repository(repository), repository, destination, "test-model", fake_embeddings)
    generation = (destination / "current").read_text(encoding="ascii")
    metadata_path = destination / generation / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["chunks"][0]["path"] = "README\u202e.md"
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

    with pytest.raises(ValueError, match="Invalid index chunk metadata"):
        load_index(destination, repository, "test-model")


@pytest.mark.skipif(os.name != "nt", reason="Windows junction test")
def test_load_index_rejects_junction_index_root(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    build_index(scan_repository(repository), repository, destination, "test-model", fake_embeddings)
    target = tmp_path / "index-target"
    destination.rename(target)
    result = subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(destination), str(target)],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        target.rename(destination)
        pytest.skip(f"Could not create a temporary junction: {result.stderr or result.stdout}")
    try:
        with pytest.raises(ValueError, match="reparse points"):
            load_index(destination, repository, "test-model")
    finally:
        destination.rmdir()
        target.rename(destination)


def test_index_rejects_a_different_repository_identity(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    identity = "a" * 64
    metadata = build_index(
        scan_repository(repository),
        repository,
        destination,
        "model",
        fake_embeddings,
        repository_identity=identity,
    )

    _, _, loaded = load_index(destination, repository, "model", repository_identity=identity)
    assert loaded["repository_identity"] == metadata["repository_identity"] == identity
    with pytest.raises(ValueError, match="Repository identity changed"):
        load_index(
            destination,
            repository,
            "model",
            repository_identity="b" * 64,
        )


def test_new_indexes_exclude_secrets_and_old_scan_policy_requires_rebuild(
    repository, tmp_path, fake_embeddings
):
    (repository / "config.py").write_text('api_key = "synthetic-value-1234"', encoding="utf-8")
    destination = tmp_path / "index"
    build_index(scan_repository(repository), repository, destination, "model", fake_embeddings)
    _, chunks, metadata = load_index(destination, repository, "model")
    assert all(chunk.path != "config.py" for chunk in chunks)
    assert "config.py: suspected secret" in metadata["skipped"]
    generation = (destination / "current").read_text()
    path = destination / generation / "metadata.json"
    del metadata["scan_policy_version"]
    path.write_text(json.dumps(metadata), encoding="utf-8")
    with pytest.raises(ValueError, match="scan policy changed; rebuild"):
        load_index(destination, repository, "model")
    metadata["scan_policy_version"] = 6
    path.write_text(json.dumps(metadata), encoding="utf-8")
    with pytest.raises(ValueError, match="scan policy changed; rebuild"):
        load_index(destination, repository, "model")


def test_technology_stack_search_finds_relevant_docs_manifest_and_ui_source():
    class TechnologyEmbeddings:
        def embed_documents(self, texts):
            vectors = []
            for text in texts:
                if "declared dependencies" in text:
                    vectors.append([0.0, 1.0, 0.0])
                elif "frontend interface component" in text:
                    vectors.append([0.0, 0.0, 1.0])
                elif "not a project dependency" in text:
                    vectors.append([-1.0, -1.0, -1.0])
                else:
                    vectors.append([1.0, 0.0, 0.0])
            return vectors

        def embed_query(self, text):
            if "declared project dependencies and package manifest" in text:
                return [0.0, 1.0, 0.0]
            if "user interface frontend source implementation" in text:
                return [0.0, 0.0, 1.0]
            return [1.0, 0.0, 0.0]

    chunks = [
        Chunk("docs/stack.md", 1, 1, "The UI is written in TypeScript and uses a framework."),
        Chunk("client/package.json", 1, 1, '{"declared dependencies": {"framework": "1.0"}}'),
        Chunk(
            "client/src/App.tsx",
            1,
            1,
            "frontend interface component imports and exports the UI implementation",
        ),
        Chunk("package.json", 1, 1, "not a project dependency; unrelated tooling"),
    ]
    vectors = np.asarray(TechnologyEmbeddings().embed_documents([chunk.text for chunk in chunks]))
    index = faiss.IndexFlatIP(3)
    index.add(vectors.astype("float32"))
    question = "What language and framework does the UI use?"

    semantic = search(index, chunks, TechnologyEmbeddings(), question, limit=3)
    keyword = keyword_search(index, chunks, TechnologyEmbeddings(), question, limit=3)
    hybrid = hybrid_search(index, chunks, TechnologyEmbeddings(), question, limit=3)
    repository = Repository("a" * 64, "repo", Path("repo"))
    all_semantic = search_all(
        [(repository, index, chunks)], TechnologyEmbeddings(), question, limit=3
    )
    all_keyword = keyword_search_all(
        [(repository, index, chunks)], TechnologyEmbeddings(), question, limit=3
    )
    all_hybrid = hybrid_search_all(
        [(repository, index, chunks)], TechnologyEmbeddings(), question, limit=3
    )

    expected = {"docs/stack.md", "client/package.json", "client/src/App.tsx"}
    assert {chunk.path for chunk in semantic} == expected
    assert {chunk.path for chunk in keyword} == expected
    assert {chunk.path for chunk in hybrid} == expected
    assert {source.chunk.path for source in all_semantic} == expected
    assert {source.chunk.path for source in all_keyword} == expected
    assert {source.chunk.path for source in all_hybrid} == expected


def test_non_stack_semantic_search_does_not_add_query_variants():
    class QuerySpy:
        queries = []

        def embed_query(self, query):
            self.queries.append(query)
            return [1.0, 0.0]

    chunks = [Chunk("src/button.py", 1, 1, "The button is rendered.")]
    index = faiss.IndexFlatIP(2)
    index.add(np.asarray([[1.0, 0.0]], dtype="float32"))
    embeddings = QuerySpy()
    search(index, chunks, embeddings, "Where is the button rendered?")
    assert embeddings.queries == ["Where is the button rendered?"]


def test_semantic_reranking_uses_manifest_and_ui_query_relevance():
    class RerankEmbeddings:
        def embed_query(self, text):
            if "declared project dependencies and package manifest" in text:
                return [0.0, 1.0, 0.0]
            if "user interface frontend source implementation" in text:
                return [0.0, 0.0, 1.0]
            return [1.0, 0.0, 0.0]

        def embed_documents(self, texts):
            return [
                [1.0, 0.0, 0.0]
                if "docs" in text
                else [0.0, 1.0, 0.0]
                if "dependencies" in text
                else [0.0, 0.0, 1.0]
                for text in texts
            ]

    candidates = [
        Chunk("docs/stack.md", 1, 1, "docs overview"),
        Chunk("package.json", 1, 1, "dependencies"),
        Chunk("src/App.tsx", 1, 1, "frontend component"),
    ]
    reranked = semantic_rerank(
        "What language and framework does the UI use?", candidates, RerankEmbeddings()
    )
    assert {chunk.path for chunk in reranked} == {chunk.path for chunk in candidates}
    assert len(reranked) == 3


def test_build_reports_embedding_batches_and_index_saving(
    repository, tmp_path, fake_embeddings, monkeypatch
):
    monkeypatch.setattr("rag_repo.core.indexing.EMBEDDING_BATCH_SIZE", 1)
    progress = []
    metadata = build_index(
        scan_repository(repository),
        repository,
        tmp_path / "index",
        "test-model",
        fake_embeddings,
        on_progress=lambda *update: progress.append(update),
    )

    embedding_updates = [update for update in progress if update[0] == "embedding"]
    assert embedding_updates[0][1] == 0
    assert embedding_updates[-1][1] == embedding_updates[-1][2]
    assert [update[1] for update in embedding_updates] == list(range(embedding_updates[-1][2] + 1))
    assert ("saving", 0, 1) in progress
    assert (tmp_path / "index" / "current").is_file()
    assert metadata["chunks"]


def test_failed_rebuild_preserves_published_index(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    scan = scan_repository(repository)
    build_index(scan, repository, destination, "model", fake_embeddings)
    (repository / "README.md").write_text("new content", encoding="utf-8")
    scan = scan_repository(repository)

    class Broken:
        def embed_documents(self, texts):
            raise RuntimeError("model failed")

    with pytest.raises(RuntimeError, match="model failed"):
        build_index(scan, repository, destination, "model", Broken())
    _, chunks, _ = load_index(destination, repository, "model")
    assert chunks


def test_changes_during_embedding_do_not_publish_stale_index(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    scan = scan_repository(repository)
    build_index(scan, repository, destination, "model", fake_embeddings)
    original = (destination / "current").read_text()
    (repository / "README.md").write_text("new content", encoding="utf-8")
    scan = scan_repository(repository)

    class Changing:
        def embed_documents(self, texts):
            (repository / "README.md").write_text("changed", encoding="utf-8")
            return fake_embeddings.embed_documents(texts)

    with pytest.raises(ValueError, match="changed while indexing"):
        build_index(scan, repository, destination, "model", Changing())
    assert (destination / "current").read_text() == original
    assert {path.name for path in destination.iterdir()} == {original, "current"}


def test_refresh_reuses_only_unchanged_chunks(repository, tmp_path, fake_embeddings):
    class CountingEmbeddings:
        def __init__(self):
            self.texts = []

        def embed_documents(self, texts):
            self.texts.extend(texts)
            return fake_embeddings.embed_documents(texts)

    destination = tmp_path / "index"
    embeddings = CountingEmbeddings()
    build_index(scan_repository(repository), repository, destination, "model", embeddings)
    embeddings.texts.clear()
    (repository / "README.md").write_text("new content", encoding="utf-8")
    progress = []
    build_index(
        scan_repository(repository),
        repository,
        destination,
        "model",
        embeddings,
        on_progress=lambda *update: progress.append(update),
    )
    index, chunks, _ = load_index(destination, repository, "model")
    assert embeddings.texts == ["new content"]
    assert [chunk.text.strip() for chunk in chunks] == [
        "new content",
        "Controller handles lighting.",
    ]
    assert np.allclose(index.reconstruct(0), [1, 0, 0])
    assert ("embedding", 1, 2) in progress

    embeddings.texts.clear()
    build_index(scan_repository(repository), repository, destination, "model", embeddings)
    assert embeddings.texts == []

    build_index(
        scan_repository(repository),
        repository,
        destination,
        "model",
        embeddings,
        reuse_embeddings=False,
    )
    assert len(embeddings.texts) == 2


def test_refresh_rechunks_changed_cached_metadata_only_once(
    repository, tmp_path, fake_embeddings, monkeypatch
):
    import rag_repo.core.indexing as indexing

    destination = tmp_path / "index"
    build_index(scan_repository(repository), repository, destination, "model", fake_embeddings)
    generation = (destination / "current").read_text()
    metadata_path = destination / generation / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    for chunk in metadata["chunks"]:
        if chunk["path"] == "README.md":
            chunk["text"] = "tampered cached chunk"
            break
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

    original_split_file = indexing.split_file
    split_paths = []

    def track_split_file(source):
        split_paths.append(source.path)
        return original_split_file(source)

    monkeypatch.setattr(indexing, "split_file", track_split_file)
    build_index(scan_repository(repository), repository, destination, "model", fake_embeddings)
    _, chunks, _ = load_index(destination, repository, "model")

    assert split_paths == ["README.md", "module.cs"]
    assert all(chunk.text != "tampered cached chunk" for chunk in chunks)


def test_refresh_publishes_file_manifest_and_counts(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    first = build_index(
        scan_repository(repository), repository, destination, "model", fake_embeddings
    )
    assert first["manifest"]["files"].keys() == {"README.md", "module.cs"}
    assert first["refresh_summary"]["mode"] == "full"
    assert first["refresh_summary"]["unchanged_files"] == 0

    (repository / "README.md").write_text("edited content", encoding="utf-8")
    (repository / "new.py").write_text("print('new')", encoding="utf-8")
    (repository / "module.cs").unlink()
    refreshed = build_index(
        scan_repository(repository), repository, destination, "model", fake_embeddings
    )

    assert refreshed["refresh_summary"] == {
        "mode": "incremental",
        "unchanged_files": 0,
        "new_or_modified_files": 2,
        "removed_or_ineligible_files": 1,
        "manifest_reason": None,
    }
    assert set(refreshed["manifest"]["files"]) == {"README.md", "new.py"}
    _, chunks, loaded = load_index(destination, repository, "model")
    assert {chunk.path for chunk in chunks} == {"README.md", "new.py"}
    assert loaded["manifest"]["files"]["README.md"]["content_hash"]


def test_malformed_manifest_disables_chunk_reuse(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    build_index(scan_repository(repository), repository, destination, "model", fake_embeddings)
    generation = (destination / "current").read_text()
    metadata_path = destination / generation / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["manifest"]["files"]["README.md"]["chunk_indexes"] = [999]
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    (destination / generation / "manifest.json").write_text(
        json.dumps(metadata["manifest"]), encoding="utf-8"
    )

    progress = []
    refreshed = build_index(
        scan_repository(repository),
        repository,
        destination,
        "model",
        fake_embeddings,
        on_progress=lambda *update: progress.append(update),
    )
    assert refreshed["refresh_summary"]["mode"] == "full"
    assert refreshed["refresh_summary"]["manifest_reason"] == (
        "manifest chunk association is out of bounds"
    )
    assert ("reuse_unavailable", 0, 0) in progress


def test_missing_standalone_manifest_disables_chunk_reuse(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    build_index(scan_repository(repository), repository, destination, "model", fake_embeddings)
    generation = (destination / "current").read_text()
    (destination / generation / "manifest.json").unlink()

    refreshed = build_index(
        scan_repository(repository),
        repository,
        destination,
        "model",
        fake_embeddings,
    )
    assert refreshed["refresh_summary"]["mode"] == "full"
    assert refreshed["refresh_summary"]["manifest_reason"] == "standalone manifest missing"


@pytest.mark.parametrize("bad_path", (r"C:\file.py", r"..\file.py", "../file.py"))
def test_manifest_rejects_windows_and_traversal_paths(
    repository, tmp_path, fake_embeddings, bad_path
):
    destination = tmp_path / "index"
    build_index(scan_repository(repository), repository, destination, "model", fake_embeddings)
    generation = (destination / "current").read_text()
    metadata_path = destination / generation / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["manifest"]["files"] = {bad_path: {"content_hash": "a" * 64, "chunk_indexes": []}}
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    (destination / generation / "manifest.json").write_text(
        json.dumps(metadata["manifest"]), encoding="utf-8"
    )
    refreshed = build_index(
        scan_repository(repository),
        repository,
        destination,
        "model",
        fake_embeddings,
    )
    assert refreshed["refresh_summary"]["mode"] == "full"


def test_refresh_does_not_reuse_embeddings_from_other_model(repository, tmp_path, fake_embeddings):
    class CountingEmbeddings:
        def __init__(self):
            self.texts = []

        def embed_documents(self, texts):
            self.texts.extend(texts)
            return fake_embeddings.embed_documents(texts)

    destination = tmp_path / "index"
    scan = scan_repository(repository)
    build_index(scan, repository, destination, "old-model", fake_embeddings)
    embeddings = CountingEmbeddings()
    build_index(scan, repository, destination, "new-model", embeddings)
    assert len(embeddings.texts) == 2
    load_index(destination, repository, "new-model")


def test_cpu_tuning_runs_only_when_chunks_need_embedding(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    scan = scan_repository(repository)
    samples = []
    build_index(
        scan, repository, destination, "model", fake_embeddings, tune_embeddings=samples.append
    )
    assert len(samples) == 1
    assert len(samples[0]) == 2
    build_index(
        scan, repository, destination, "model", fake_embeddings, tune_embeddings=samples.append
    )
    assert len(samples) == 1
    (repository / "README.md").write_text("new content", encoding="utf-8")
    progress = []
    build_index(
        scan_repository(repository),
        repository,
        destination,
        "model",
        fake_embeddings,
        tune_embeddings=samples.append,
        on_progress=lambda *update: progress.append(update),
    )
    assert samples[-1] == ["new content"]
    assert ("tuning", 1, 2) in progress


def test_refresh_reports_corrupt_previous_index(repository, tmp_path, fake_embeddings, caplog):
    destination = tmp_path / "index"
    scan = scan_repository(repository)
    build_index(scan, repository, destination, "model", fake_embeddings)
    generation = (destination / "current").read_text()
    (destination / generation / "metadata.json").write_text("{", encoding="utf-8")
    progress = []
    build_index(
        scan,
        repository,
        destination,
        "model",
        fake_embeddings,
        on_progress=lambda *p: progress.append(p),
    )
    assert "Existing index could not be reused" in caplog.text
    assert ("reuse_unavailable", 0, 0) in progress
    assert (destination / "current").read_text() != generation
    load_index(destination, repository, "model")


@pytest.mark.parametrize("value", [0.0, float("nan")])
def test_refresh_reembeds_corrupt_reused_vectors(
    repository, tmp_path, fake_embeddings, caplog, value
):
    destination = tmp_path / "index"
    scan = scan_repository(repository)
    build_index(scan, repository, destination, "model", fake_embeddings)
    generation = (destination / "current").read_text()
    broken = faiss.IndexFlatIP(3)
    broken.add(np.full((2, 3), value, dtype="float32"))
    faiss.write_index(broken, str(destination / generation / "index.faiss"))
    progress = []
    build_index(
        scan,
        repository,
        destination,
        "model",
        fake_embeddings,
        on_progress=lambda *p: progress.append(p),
    )
    assert "Existing index could not be reused" in caplog.text
    assert ("reuse_unavailable", 0, 0) in progress
    load_index(destination, repository, "model")


def test_refresh_reports_changed_embedding_dimensions(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    build_index(scan_repository(repository), repository, destination, "model", fake_embeddings)
    generation = (destination / "current").read_text()
    (repository / "README.md").write_text("new content", encoding="utf-8")

    class ChangedEmbeddings:
        def embed_documents(self, texts):
            return [[1.0, 0.0] for _ in texts]

    with pytest.raises(ValueError, match="disable EMBEDDING_REUSE"):
        build_index(
            scan_repository(repository), repository, destination, "model", ChangedEmbeddings()
        )
    assert (destination / "current").read_text() == generation


def test_invalid_or_incomplete_index_is_reported(repository, tmp_path):
    destination = tmp_path / "index"
    destination.mkdir()
    (destination / "current").write_text("../outside", encoding="ascii")
    with pytest.raises(ValueError, match="Invalid index generation"):
        load_index(destination, repository, "model")
    (destination / "current").write_text("a" * 32, encoding="ascii")
    with pytest.raises(ValueError, match="Cannot load index"):
        load_index(destination, repository, "model")


def test_missing_legacy_fingerprint_is_reported(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    build_index(scan_repository(repository), repository, destination, "model", fake_embeddings)
    generation = (destination / "current").read_text()
    path = destination / generation / "metadata.json"
    metadata = json.loads(path.read_text())
    del metadata["fingerprint"]
    metadata.pop("file_state")
    path.write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match="Cannot load index"):
        load_index(destination, repository, "model")


def test_edit_during_serialization_does_not_replace_current(
    repository, tmp_path, fake_embeddings, monkeypatch
):
    import rag_repo.core.indexing as indexing

    destination = tmp_path / "index"
    scan = scan_repository(repository)
    build_index(scan, repository, destination, "model", fake_embeddings)
    original = (destination / "current").read_text()
    write_index = indexing.faiss.write_index

    def changed_during_write(index, path):
        write_index(index, path)
        (repository / "README.md").write_text("changed after embedding", encoding="utf-8")

    monkeypatch.setattr(indexing.faiss, "write_index", changed_during_write)
    with pytest.raises(ValueError, match="changed while indexing"):
        build_index(scan, repository, destination, "model", fake_embeddings)
    assert (destination / "current").read_text() == original
    assert {path.name for path in destination.iterdir()} == {original, "current"}


def test_repository_freshness_check_does_not_hold_publish_lock(
    repository, tmp_path, fake_embeddings, monkeypatch
):
    import threading

    import rag_repo.core.indexing as indexing

    scan = scan_repository(repository)
    entered, release = threading.Event(), threading.Event()
    errors = []

    def blocked_repository_state(_repository):
        entered.set()
        assert release.wait(5)
        return scan.file_state

    monkeypatch.setattr(indexing, "repository_state", blocked_repository_state)

    def build():
        try:
            build_index(
                scan,
                repository,
                tmp_path / "index",
                "model",
                fake_embeddings,
            )
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=build)
    worker.start()
    try:
        assert entered.wait(5)
        acquired = indexing.INDEX_PUBLISH_LOCK.acquire(timeout=0.1)
        if acquired:
            indexing.INDEX_PUBLISH_LOCK.release()
        assert acquired
    finally:
        release.set()
        worker.join(timeout=5)
    assert not worker.is_alive()
    assert not errors


def test_multi_search_merges_similarity_not_per_repository_rank(tmp_path):
    class Embedding:
        def embed_query(self, text):
            return [1.0, 0.0]

    alpha = Repository("a" * 64, "alpha", tmp_path / "alpha")
    beta = Repository("b" * 64, "beta", tmp_path / "beta")
    first = faiss.IndexFlatIP(2)
    second = faiss.IndexFlatIP(2)
    first.add(np.array([[0.8, 0.6], [0.6, 0.8]], dtype="float32"))
    second.add(np.array([[1.0, 0.0], [0.0, 1.0]], dtype="float32"))
    chunks = [Chunk("README.md", 1, 1, "one"), Chunk("README.md", 2, 2, "two")]
    results = search_all([(alpha, first, chunks), (beta, second, chunks)], Embedding(), "?", 3)
    assert [(source.repository, source.chunk.start_line) for source in results] == [
        ("beta", 1),
        ("alpha", 1),
        ("alpha", 2),
    ]
    assert index_directory(tmp_path, alpha) != index_directory(tmp_path, beta)
    assert index_directory(tmp_path, alpha, legacy=True) == tmp_path


def test_multi_search_rejects_mismatched_embedding_dimensions(tmp_path):
    class Embedding:
        def embed_query(self, text):
            return [1.0, 0.0]

    repo = Repository("a" * 64, "alpha", tmp_path)
    index = faiss.IndexFlatIP(3)
    with pytest.raises(ValueError, match="dimensions"):
        search_all([(repo, index, [])], Embedding(), "?")


def test_semantic_rerank_uses_full_question_and_preserves_sources_and_ties():
    class Embedding:
        def embed_query(self, text):
            assert text == "Which component handles the full question?"
            return [3.0, 0.0]

        def embed_documents(self, texts):
            assert texts == ["first", "best", "tie", "opposite"]
            return [[1.0, 1.0], [1e300, 0.0], [1.0, 1.0], [-1.0, 0.0]]

    candidates = [
        Source("alpha", Chunk("a.py", 2, 3, "first")),
        Source("beta", Chunk("b.py", 5, 6, "best")),
        Chunk("c.py", 8, 9, "tie"),
        Chunk("d.py", 10, 11, "opposite"),
    ]
    result = semantic_rerank("Which component handles the full question?", candidates, Embedding())
    assert all(result[i] is candidates[j] for i, j in enumerate([1, 0, 2, 3]))


def test_semantic_rerank_bounds_and_empty_inputs(fake_embeddings):
    candidates = [Chunk("a.py", i, i, "text") for i in range(26)]
    with pytest.raises(ValueError, match="at most 25"):
        semantic_rerank("question", candidates, fake_embeddings)
    with pytest.raises(ValueError, match="Enter a question"):
        semantic_rerank("  ", [], fake_embeddings)
    assert semantic_rerank("question", [], fake_embeddings) == []
    assert len(semantic_rerank("question", candidates[:25], fake_embeddings)) == 25


@pytest.mark.parametrize(
    ("query", "documents"),
    [
        ([], [[1.0, 0.0]]),
        ([0.0, 0.0], [[1.0, 0.0]]),
        ([float("nan"), 1.0], [[1.0, 0.0]]),
        ([1.0, 0.0], [[float("inf"), 1.0]]),
        ([1.0, 0.0], [[0.0, 0.0]]),
        ([1.0, 0.0], []),
        ([1.0, 0.0], [[1.0, 0.0], [1.0, 0.0]]),
        ([1.0, 0.0], [["private text", 0.0]]),
        ([1.0, 0.0], [[1.0]]),
        ([1.0, 0.0], [[[1.0, 0.0]]]),
    ],
)
def test_semantic_rerank_rejects_invalid_vectors(query, documents):
    class Embedding:
        def embed_query(self, text):
            return query

        def embed_documents(self, texts):
            return documents

    with pytest.raises(ValueError) as error:
        semantic_rerank("question", [Chunk("a.py", 1, 1, "private text")], Embedding())
    assert "private text" not in str(error.value)


@pytest.mark.parametrize("expire_at", ["before", "query", "documents"])
def test_semantic_rerank_checks_deadline_around_embedding(expire_at):
    expired = [expire_at == "before"]
    calls = []

    class Embedding:
        def embed_query(self, text):
            calls.append("query")
            expired[0] = expire_at == "query"
            return [1.0, 0.0]

        def embed_documents(self, texts):
            calls.append("documents")
            expired[0] = expire_at == "documents"
            return [[1.0, 0.0]]

    def check():
        if expired[0]:
            raise TimeoutError("deadline")

    with pytest.raises(TimeoutError, match="deadline"):
        semantic_rerank("question", [Chunk("a.py", 1, 1, "text")], Embedding(), check=check)
    expected_calls = {
        "before": [],
        "query": ["query"],
        "documents": ["query", "documents"],
    }
    assert calls == expected_calls[expire_at]


def test_semantic_rerank_checks_deadline_after_query_lock(monkeypatch):
    expired = [False]

    class Lock:
        def __enter__(self):
            expired[0] = True

        def __exit__(self, *_args):
            pass

    class Backend:
        def embed_query(self, text):
            pytest.fail("Embedding must not start after the deadline")

    def check():
        if expired[0]:
            raise TimeoutError("deadline")

    monkeypatch.setattr("rag_repo.core.cpu_tuning._LOCK", Lock())
    with pytest.raises(TimeoutError, match="deadline"):
        semantic_rerank(
            "question",
            [Chunk("a.py", 1, 1, "text")],
            SynchronizedEmbeddings(Backend()),
            check=check,
        )


def test_all_repository_search_handles_no_keyword_matches(tmp_path, fake_embeddings):
    repo = Repository("a" * 64, "alpha", tmp_path)
    chunks = [Chunk("one.py", 1, 1, "unrelated text")]
    index = faiss.IndexFlatIP(3)
    index.add(np.asarray([[1.0, 0.0, 0.0]], dtype="float32"))
    indexes = [(repo, index, chunks)]
    assert keyword_search_all(indexes, fake_embeddings, "zebra") == []
    assert search_all(indexes, fake_embeddings, "zebra")
    assert hybrid_search_all(indexes, fake_embeddings, "zebra")
    assert keyword_search_all([(repo, index, [])], fake_embeddings, "zebra") == []


@pytest.mark.parametrize("all_repositories", [False, True])
def test_hybrid_bootstrap_checks_deadline_after_embedding(tmp_path, all_repositories):
    expired = [False]

    class SlowEmbedding:
        def embed_query(self, text):
            expired[0] = True
            return [1.0, 0.0, 0.0]

    class Index:
        d = 3

        def search(self, *_args):
            pytest.fail("FAISS must not start after the deadline")

    def check():
        if expired[0]:
            raise TimeoutError("deadline")

    chunks = [Chunk("one.py", 1, 1, "text")]
    repo = Repository("a" * 64, "alpha", tmp_path)
    with pytest.raises(TimeoutError, match="deadline"):
        if all_repositories:
            hybrid_search_all([(repo, Index(), chunks)], SlowEmbedding(), "written in", check=check)
        else:
            hybrid_search(Index(), chunks, SlowEmbedding(), "written in", check=check)


@pytest.mark.parametrize("all_repositories", [False, True])
def test_hybrid_bootstrap_checks_deadline_after_faiss(tmp_path, all_repositories):
    expired = [False]

    class Embedding:
        def embed_query(self, text):
            return [1.0, 0.0, 0.0]

    class SlowIndex:
        d = 3

        def search(self, *_args):
            expired[0] = True
            return np.asarray([[1.0]]), np.asarray([[0]])

    def check():
        if expired[0]:
            raise TimeoutError("deadline")

    chunks = [Chunk("one.py", 1, 1, "text")]
    repo = Repository("a" * 64, "alpha", tmp_path)
    with pytest.raises(TimeoutError, match="deadline"):
        if all_repositories:
            hybrid_search_all([(repo, SlowIndex(), chunks)], Embedding(), "written in", check=check)
        else:
            hybrid_search(SlowIndex(), chunks, Embedding(), "written in", check=check)


@pytest.mark.parametrize("all_repositories", [False, True])
def test_hybrid_bootstrap_checks_deadline_after_embedding_lock(
    tmp_path, monkeypatch, all_repositories
):
    expired = [False]

    class Lock:
        def __enter__(self):
            expired[0] = True

        def __exit__(self, *_args):
            pass

    class Backend:
        def embed_query(self, text):
            pytest.fail("Embedding must not start after the deadline")

    def check():
        if expired[0]:
            raise TimeoutError("deadline")

    monkeypatch.setattr("rag_repo.core.cpu_tuning._LOCK", Lock())
    chunks = [Chunk("one.py", 1, 1, "text")]
    repo = Repository("a" * 64, "alpha", tmp_path)
    embeddings = SynchronizedEmbeddings(Backend())
    with pytest.raises(TimeoutError, match="deadline"):
        if all_repositories:
            hybrid_search_all([(repo, None, chunks)], embeddings, "question", check=check)
        else:
            hybrid_search(None, chunks, embeddings, "question", check=check)


def test_keyword_and_hybrid_search_are_deterministic(fake_embeddings):
    chunks = [
        Chunk("exact.env", 3, 4, "OLLAMA_MODEL=mimo-v2.6:9b"),
        Chunk("concept.md", 8, 9, "A local language model configuration"),
    ]
    index = faiss.IndexFlatIP(3)
    index.add(np.asarray([[1.0, 0.0, 0.0], [0.9, 0.1, 0.0]], dtype="float32"))

    keyword = keyword_search(
        index,
        chunks,
        fake_embeddings,
        "Where is OLLAMA_MODEL configured?",
    )
    hybrid = hybrid_search(
        index,
        chunks,
        fake_embeddings,
        "Where is OLLAMA_MODEL configured?",
    )

    assert keyword[0].path == "exact.env"
    assert hybrid
    assert all(chunk.path in {"exact.env", "concept.md"} for chunk in hybrid)


def test_search_mode_evaluation_has_deterministic_expected_evidence(fake_embeddings):
    chunks = [
        Chunk("src/config.py", 1, 1, "OLLAMA_MODEL is read from the environment."),
        Chunk("docs/setup.md", 2, 2, "The answer model name is selected in settings."),
        Chunk("src/other.py", 3, 3, "This module handles unrelated telemetry."),
    ]
    index = faiss.IndexFlatIP(3)
    index.add(
        np.asarray(
            [[1.0, 0.0, 0.0], [0.8, 0.0, 0.0], [0.2, 0.0, 0.0]],
            dtype="float32",
        )
    )
    question = "Where is OLLAMA_MODEL configured?"
    hybrid = hybrid_search(index, chunks, fake_embeddings, question)
    responses = iter(
        [
            '{"objective":"Find the model setting","required_evidence":["setting location"],'
            '"distinctions":[],"evidence":[],"missing":["location"],'
            '"next_terms":["OLLAMA_MODEL"],"stop_reason":"continue"}',
            '{"objective":"Find the model setting","required_evidence":["setting location"],'
            '"distinctions":[],"evidence":[],"missing":["location"],'
            '"next_terms":[],"stop_reason":"no_progress"}',
        ]
    )
    modes = [
        search(index, chunks, fake_embeddings, question),
        keyword_search(index, chunks, fake_embeddings, question),
        hybrid,
        iterative_search(
            question,
            chunks,
            lambda _prompt: next(responses),
            bootstrap_sources=hybrid,
        ),
    ]

    assert [results[0].path for results in modes] == [
        "src/config.py",
        "src/config.py",
        "src/config.py",
        "src/config.py",
    ]


def test_load_rejects_incompatible_similarity_metric(repository, tmp_path, fake_embeddings):
    destination = tmp_path / "index"
    build_index(scan_repository(repository), repository, destination, "model", fake_embeddings)
    generation = (destination / "current").read_text()
    _, chunks, _ = load_index(destination, repository, "model")
    index = faiss.IndexFlatL2(3)
    index.add(np.ones((len(chunks), 3), dtype="float32"))
    faiss.write_index(index, str(destination / generation / "index.faiss"))
    with pytest.raises(ValueError, match="do not match"):
        load_index(destination, repository, "model")


@pytest.mark.parametrize(
    ("limit", "message"),
    [
        ("MAX_SCOPE_INDEX_BYTES", "storage size limit"),
        ("MAX_INDEX_GENERATIONS_BYTES", "generation storage limit"),
        ("MAX_CHUNKS", "chunks"),
    ],
)
def test_limits_do_not_publish_over_previous_index(
    repository, tmp_path, fake_embeddings, monkeypatch, limit, message
):
    destination = tmp_path / "index"
    scan = scan_repository(repository)
    build_index(scan, repository, destination, "model", fake_embeddings)
    original = (destination / "current").read_text()
    monkeypatch.setattr(f"rag_repo.core.indexing.{limit}", 1)
    with pytest.raises(ValueError, match=message):
        build_index(scan, repository, destination, "model", fake_embeddings)
    assert (destination / "current").read_text() == original
    assert {path.name for path in destination.iterdir()} == {original, "current"}


def test_size_and_load_can_pin_generation_across_rebuild(repository, tmp_path, fake_embeddings):
    from rag_repo.core.indexing import index_generation, index_storage_size

    destination = tmp_path / "index"
    original = build_index(
        scan_repository(repository), repository, destination, "model", fake_embeddings
    )
    generation = index_generation(destination)
    size = index_storage_size(destination, generation)
    build_index(scan_repository(repository), repository, destination, "model", fake_embeddings)
    assert index_generation(destination) != generation
    _, _, loaded = load_index(destination, repository, "model", generation=generation)
    assert loaded["created_at"] == original["created_at"]
    assert index_storage_size(destination, generation) == size
