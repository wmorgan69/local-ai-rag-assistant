import json
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from langchain_huggingface import HuggingFaceEmbeddings
from rag_repo.core import cpu_tuning


class FakeTorch:
    def __init__(self):
        self.threads = 7
        self.backends = SimpleNamespace(cpu=SimpleNamespace(get_cpu_capability=lambda: "test"))

    def get_num_threads(self):
        return self.threads

    def set_num_threads(self, count):
        self.threads = count


class FakeEmbeddings:
    def __init__(self, torch):
        self.model_name = "test-model"
        self.model_kwargs = {"device": "cpu"}
        self.encode_kwargs = {"normalize_embeddings": True}
        self._client = SimpleNamespace(device="cpu")
        self.multi_process = False
        self.torch = torch
        self.calls = []
        self.fail = False

    def embed_documents(self, texts):
        self.calls.append((self.torch.threads, self.encode_kwargs.get("batch_size"), list(texts)))
        if self.fail:
            raise RuntimeError("embedding failed")
        return [[float(len(text))] for text in texts]

    def embed_query(self, text):
        return [float(len(text))]


@pytest.fixture
def setup_tuning(monkeypatch):
    torch = FakeTorch()
    embeddings = FakeEmbeddings(torch)
    monkeypatch.setitem(sys.modules, "torch", torch)
    resources = {"available": 4, "logical": 4, "affinity": [0, 1, 2, 3], "quotas": []}
    monkeypatch.setattr(cpu_tuning, "_cpu_resources", lambda: resources)
    monkeypatch.setattr(cpu_tuning, "_cpu_model", lambda: "test-cpu")
    monkeypatch.setattr(cpu_tuning, "version", lambda name: "test-version")
    clock = iter(range(1000))
    monkeypatch.setattr(cpu_tuning.time, "perf_counter_ns", lambda: next(clock))
    return torch, embeddings, resources


def test_disabled_is_inert(tmp_path):
    with cpu_tuning.tuned_cpu_embeddings(None, [], tmp_path / "index") as settings:
        assert settings is None
    with cpu_tuning.cpu_tuning_session(None, tmp_path / "index") as callback:
        assert callback is None
    assert not (tmp_path / "index").exists()


def test_build_callback_keeps_tuning_until_session_exit(tmp_path, setup_tuning):
    torch, embeddings, _ = setup_tuning
    with cpu_tuning.cpu_tuning_session(embeddings, tmp_path, enabled=True) as callback:
        assert callback.settings is None
        assert torch.threads == 7
        callback(["sample"])
        assert callback.settings == cpu_tuning.CpuTuning(1, 8, False)
        assert embeddings.embed_documents(["actual build"]) == [[12.0]]
        assert embeddings.calls[-1][:2] == (1, 8)
        with pytest.raises(RuntimeError, match="only be called once"):
            callback(["second call"])
    assert torch.threads == 7
    assert "batch_size" not in embeddings.encode_kwargs


def test_tuning_excludes_concurrent_embedding_queries(tmp_path, setup_tuning):
    _, backend, _ = setup_tuning
    embeddings = cpu_tuning.SynchronizedEmbeddings(backend)
    started = Event()

    def query():
        started.set()
        return embeddings.embed_query("query")

    with ThreadPoolExecutor(max_workers=1) as executor:
        with cpu_tuning.cpu_tuning_session(backend, tmp_path, enabled=True) as callback:
            callback(["sample"])
            future = executor.submit(query)
            assert started.wait(timeout=5)
            assert not future.done()
        assert future.result(timeout=5) == [5.0]


def test_huggingface_forwards_selected_batch_to_encode(tmp_path, setup_tuning, monkeypatch):
    class Client:
        device = "cpu"

        def __init__(self):
            self.batches = []

        def encode(self, texts, **kwargs):
            self.batches.append(kwargs.get("batch_size"))
            return np.ones((len(texts), 2))

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace())
    embeddings = HuggingFaceEmbeddings.model_construct(
        model_name="test-model",
        model_kwargs={"device": "cpu"},
        encode_kwargs={"normalize_embeddings": True},
    )
    embeddings._client = Client()
    with cpu_tuning.cpu_tuning_session(embeddings, tmp_path, enabled=True) as callback:
        callback(["sample"])
        embeddings.embed_documents(["actual build"])
        assert embeddings._client.batches[-1] == callback.settings.batch_size
    assert "batch_size" not in embeddings.encode_kwargs


def test_benchmark_selects_and_restores_then_reuses_cache(tmp_path, setup_tuning):
    torch, embeddings, _ = setup_tuning
    texts = [f"private source {i}" + "x" * 3000 for i in range(80)]
    with cpu_tuning.tuned_cpu_embeddings(embeddings, texts, tmp_path, enabled=True) as tuning:
        assert tuning == cpu_tuning.CpuTuning(1, 8, False)
        assert torch.threads == 1
        assert embeddings.encode_kwargs == {"normalize_embeddings": True, "batch_size": 8}
        assert len(embeddings.calls) == 10  # warmup plus three thread counts and three batches
        assert embeddings.calls[1][2][0] == texts[0][:2048]
        assert embeddings.calls[1][2][-1] == texts[-1][:2048]
        assert all(len(call[2]) <= 32 for call in embeddings.calls)
    assert torch.threads == 7
    assert embeddings.encode_kwargs == {"normalize_embeddings": True}
    cache = (tmp_path / "cpu-tuning.json").read_text()
    assert "private source" not in cache
    assert set(json.loads(cache)) == {"fingerprint", "threads", "batch_size"}
    embeddings.calls.clear()
    with cpu_tuning.tuned_cpu_embeddings(embeddings, [], tmp_path, enabled=True) as cached:
        assert cached == cpu_tuning.CpuTuning(1, 8, True)
        assert not embeddings.calls
    assert torch.threads == 7


def test_benchmark_selects_fastest_candidate(tmp_path, setup_tuning, monkeypatch):
    _, embeddings, _ = setup_tuning
    timestamps = iter(value for i in range(9) for value in (i * 20, i * 20 + (1 if i == 7 else 10)))
    monkeypatch.setattr(cpu_tuning.time, "perf_counter_ns", lambda: next(timestamps))
    with cpu_tuning.tuned_cpu_embeddings(embeddings, ["sample"], tmp_path, enabled=True) as tuning:
        assert tuning == cpu_tuning.CpuTuning(4, 16, False)


@pytest.mark.parametrize("change", ["model", "options", "cpu", "version"])
def test_cache_invalidates_for_relevant_changes(tmp_path, setup_tuning, monkeypatch, change):
    _, embeddings, resources = setup_tuning
    with cpu_tuning.tuned_cpu_embeddings(embeddings, ["sample"], tmp_path, enabled=True):
        pass
    if change == "model":
        embeddings.model_name = "different-model"
    elif change == "options":
        embeddings.encode_kwargs["normalize_embeddings"] = False
    elif change == "cpu":
        resources["quotas"] = [(150000, 100000)]
    else:
        monkeypatch.setattr(cpu_tuning, "version", lambda name: "new-version")
    with cpu_tuning.tuned_cpu_embeddings(embeddings, ["sample"], tmp_path, enabled=True) as result:
        assert not result.cached


def test_failure_restores_original_settings_and_preserves_cache(tmp_path, setup_tuning):
    torch, embeddings, _ = setup_tuning
    embeddings.encode_kwargs["batch_size"] = 64
    path = tmp_path / "cpu-tuning.json"
    path.write_text('{"fingerprint":"old"}', encoding="utf-8")
    embeddings.fail = True
    with pytest.raises(RuntimeError, match="embedding failed"):
        with cpu_tuning.tuned_cpu_embeddings(embeddings, ["sample"], tmp_path, enabled=True):
            pass
    assert embeddings.encode_kwargs["batch_size"] == 64
    assert torch.threads == 7
    assert path.read_text(encoding="utf-8") == '{"fingerprint":"old"}'


def test_build_failure_restores_original_settings(tmp_path, setup_tuning):
    torch, embeddings, _ = setup_tuning
    with pytest.raises(RuntimeError, match="build failed"):
        with cpu_tuning.tuned_cpu_embeddings(embeddings, ["sample"], tmp_path, enabled=True):
            raise RuntimeError("build failed")
    assert torch.threads == 7
    assert "batch_size" not in embeddings.encode_kwargs


def test_candidate_failure_restores_threads_and_existing_batch(tmp_path, setup_tuning):
    torch, embeddings, _ = setup_tuning
    embeddings.encode_kwargs["batch_size"] = 64
    original = embeddings.embed_documents

    def fail_candidate(texts):
        if embeddings.encode_kwargs["batch_size"] != 64:
            raise RuntimeError("candidate failed")
        return original(texts)

    embeddings.embed_documents = fail_candidate
    with pytest.raises(RuntimeError, match="candidate failed"):
        with cpu_tuning.tuned_cpu_embeddings(embeddings, ["sample"], tmp_path, enabled=True):
            pass
    assert torch.threads == 7
    assert embeddings.encode_kwargs["batch_size"] == 64
    assert not (tmp_path / "cpu-tuning.json").exists()


def test_empty_sample_is_rejected_without_cache(tmp_path, setup_tuning):
    torch, embeddings, _ = setup_tuning
    with pytest.raises(ValueError, match="at least one chunk"):
        with cpu_tuning.tuned_cpu_embeddings(embeddings, [], tmp_path, enabled=True):
            pass
    assert torch.threads == 7
    assert not (tmp_path / "cpu-tuning.json").exists()


def test_failed_atomic_replace_preserves_cache_and_removes_temporary_file(
    tmp_path, setup_tuning, monkeypatch
):
    torch, embeddings, _ = setup_tuning
    path = tmp_path / "cpu-tuning.json"
    path.write_text('{"fingerprint":"old"}', encoding="utf-8")

    def fail_replace(source, destination):
        raise OSError("replace failed")

    monkeypatch.setattr(cpu_tuning.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        with cpu_tuning.tuned_cpu_embeddings(embeddings, ["sample"], tmp_path, enabled=True):
            pass
    assert torch.threads == 7
    assert "batch_size" not in embeddings.encode_kwargs
    assert path.read_text(encoding="utf-8") == '{"fingerprint":"old"}'
    assert list(tmp_path.iterdir()) == [path]


def test_invalid_cache_and_non_cpu_model_raise(tmp_path, setup_tuning):
    torch, embeddings, _ = setup_tuning
    path = tmp_path / "cpu-tuning.json"
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(ValueError):
        with cpu_tuning.tuned_cpu_embeddings(embeddings, ["sample"], tmp_path, enabled=True):
            pass
    embeddings._client.device = "cuda:0"
    with pytest.raises(ValueError, match="CPU"):
        with cpu_tuning.tuned_cpu_embeddings(embeddings, ["sample"], tmp_path, enabled=True):
            pass
    assert torch.threads == 7
    assert "batch_size" not in embeddings.encode_kwargs


def test_oversized_cache_is_rejected(tmp_path, setup_tuning):
    _, embeddings, _ = setup_tuning
    (tmp_path / "cpu-tuning.json").write_bytes(b"x" * (cpu_tuning._MAX_CACHE_BYTES + 1))
    with pytest.raises(ValueError, match="small regular file"):
        with cpu_tuning.tuned_cpu_embeddings(embeddings, ["sample"], tmp_path, enabled=True):
            pass


def test_symlink_cache_is_rejected(tmp_path, setup_tuning):
    _, embeddings, _ = setup_tuning
    target = tmp_path / "target"
    target.write_text("{}", encoding="utf-8")
    try:
        (tmp_path / "cpu-tuning.json").symlink_to(target)
    except OSError:
        pytest.skip("Creating symlinks requires elevated privileges on this system.")
    with pytest.raises(ValueError, match="must not be a symlink"):
        with cpu_tuning.tuned_cpu_embeddings(embeddings, ["sample"], tmp_path, enabled=True):
            pass


def test_multi_process_embeddings_are_rejected(tmp_path, setup_tuning):
    torch, embeddings, _ = setup_tuning
    embeddings.multi_process = True
    with pytest.raises(ValueError, match="multi-process"):
        with cpu_tuning.tuned_cpu_embeddings(embeddings, ["sample"], tmp_path, enabled=True):
            pass
    assert torch.threads == 7
    assert not embeddings.calls


def test_cgroup_ancestor_quotas_bound_cpu_count(tmp_path, monkeypatch):
    root = tmp_path / "cgroup"
    leaf = root / "parent" / "leaf"
    leaf.mkdir(parents=True)
    (root / "cpu.max").write_text("max 100000", encoding="ascii")
    (root / "parent" / "cpu.max").write_text("150000 100000", encoding="ascii")
    (leaf / "cpu.max").write_text("300000 100000", encoding="ascii")
    membership = tmp_path / "membership"
    membership.write_text("0::/parent/leaf\n", encoding="utf-8")
    monkeypatch.setattr(cpu_tuning, "_CGROUP_ROOT", root)
    monkeypatch.setattr(cpu_tuning, "_CGROUP_MEMBERSHIP", membership)
    monkeypatch.setattr(cpu_tuning.os, "cpu_count", lambda: 16)
    monkeypatch.setattr(
        cpu_tuning.os, "sched_getaffinity", lambda pid: set(range(8)), raising=False
    )
    resources = cpu_tuning._cpu_resources()
    assert resources["available"] == 2
    assert resources["quotas"] == [(300000, 100000), (150000, 100000)]
