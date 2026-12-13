"""Opt-in CPU inference tuning scoped to a single indexing operation."""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any, Protocol

_LOCK = threading.RLock()
_CACHE_NAME = "cpu-tuning.json"
_CACHE_VERSION = 1
_MAX_CACHE_BYTES = 4096
_MAX_SAMPLE = 32
_MAX_TEXT_LENGTH = 2048
_BATCH_SIZES = (8, 16, 32)
_CGROUP_ROOT = Path("/sys/fs/cgroup")
_CGROUP_MEMBERSHIP = Path("/proc/self/cgroup")


class CpuEmbeddings(Protocol):
    model_name: str
    model_kwargs: dict[str, Any]
    encode_kwargs: dict[str, Any]
    multi_process: bool
    _client: Any

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


class SynchronizedEmbeddings:
    """Serialize shared model calls while process-global CPU tuning is active."""

    def __init__(self, backend: CpuEmbeddings):
        self.backend = backend

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        with _LOCK:
            return self.backend.embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        with _LOCK:
            return self.backend.embed_query(text)

    def embed_query_checked(self, text: str, check: Callable[[], None]) -> list[float]:
        """Check a cooperative deadline after waiting for the shared model lock."""
        with _LOCK:
            check()
            return self.backend.embed_query(text)

    def embed_documents_checked(
        self, texts: list[str], check: Callable[[], None]
    ) -> list[list[float]]:
        """Check a cooperative deadline after waiting for the shared model lock."""
        with _LOCK:
            check()
            return self.backend.embed_documents(texts)


@dataclass(frozen=True)
class CpuTuning:
    threads: int
    batch_size: int
    cached: bool


def _cgroup_limits() -> list[tuple[int, int]]:
    """Read visible cgroup v1/v2 CPU quotas, including ancestor quotas."""
    root = _CGROUP_ROOT
    membership = _CGROUP_MEMBERSHIP
    if not membership.is_file():
        return []
    limits: list[tuple[int, int]] = []
    for line in membership.read_text(encoding="utf-8").splitlines():
        _, controllers, relative = line.split(":", 2)
        if controllers and "cpu" not in controllers.split(","):
            continue
        base = root if not controllers else root / "cpu"
        if controllers and not base.exists() and (root / "cpu,cpuacct").exists():
            base = root / "cpu,cpuacct"
        # Ignore paths outside the visible cgroup mount (e.g. namespace-relative paths).
        parts = Path(relative.lstrip("/")).parts
        if ".." in parts:
            continue
        current = base.joinpath(*parts)
        while current == base or base in current.parents:
            v2 = current / "cpu.max"
            v1_quota = current / "cpu.cfs_quota_us"
            v1_period = current / "cpu.cfs_period_us"
            if v2.is_file():
                quota, period = v2.read_text(encoding="ascii").split()
                if quota != "max":
                    limits.append((int(quota), int(period)))
            elif v1_quota.is_file() and v1_period.is_file():
                quota = int(v1_quota.read_text(encoding="ascii"))
                period = int(v1_period.read_text(encoding="ascii"))
                if quota > 0:
                    limits.append((quota, period))
            if current == base:
                break
            current = current.parent
    return limits


def _cpu_resources() -> dict[str, Any]:
    quotas = _cgroup_limits()
    logical_cpus = os.cpu_count() or 1
    counts = [logical_cpus, *(max(1, math.ceil(quota / period)) for quota, period in quotas)]
    affinity = None
    if hasattr(os, "sched_getaffinity"):
        affinity = sorted(os.sched_getaffinity(0))
        counts.append(len(affinity))
    return {
        "available": max(1, min(counts)),
        "logical": logical_cpus,
        "affinity": affinity,
        "quotas": quotas,
    }


def _cpu_model() -> str:
    info = Path("/proc/cpuinfo")
    if info.is_file():
        for line in info.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition(":")
            if separator and key.strip() in {"model name", "Hardware"}:
                return value.strip()
    return platform.processor()


def _fingerprint(embeddings: CpuEmbeddings, resources: dict[str, Any], torch: Any) -> str:
    # Batch size is the tuning result, not part of the identity being tuned.
    options = {key: value for key, value in embeddings.encode_kwargs.items() if key != "batch_size"}
    identity = {
        "version": _CACHE_VERSION,
        "machine": platform.machine(),
        "processor": _cpu_model(),
        "platform": platform.platform(),
        "cpu_capability": torch.backends.cpu.get_cpu_capability(),
        "cpu_resources": resources,
        "model": embeddings.model_name,
        "model_kwargs": embeddings.model_kwargs,
        "encode_kwargs": options,
        "python": list(sys.version_info[:3]),
        "libraries": {
            name: version(name)
            for name in ("torch", "sentence-transformers", "transformers", "langchain-huggingface")
        },
    }
    data = json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _thread_counts(cpu_count: int) -> tuple[int, ...]:
    return tuple(sorted({1, min(2, cpu_count), min(4, cpu_count), min(8, cpu_count)}))


def _sample(texts: Sequence[str]) -> list[str]:
    if not texts:
        raise ValueError("CPU tuning requires at least one chunk.")
    count = min(len(texts), _MAX_SAMPLE)
    # Spread the bounded sample across the input and cap each chunk's benchmark cost.
    indices = (
        [index * (len(texts) - 1) // (count - 1) for index in range(count)] if count > 1 else [0]
    )
    return [texts[index][:_MAX_TEXT_LENGTH] for index in indices]


def _read_cache(path: Path, fingerprint: str, counts: tuple[int, ...]) -> CpuTuning | None:
    if path.is_symlink():
        raise ValueError("CPU tuning cache must not be a symlink.")
    # Where supported, prevent symlink races and avoid blocking on FIFOs before fstat.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return None
    with os.fdopen(descriptor, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_CACHE_BYTES:
            raise ValueError("CPU tuning cache must be a small regular file.")
        contents = file.read(_MAX_CACHE_BYTES + 1)
    if len(contents) > _MAX_CACHE_BYTES:
        raise ValueError("CPU tuning cache must be a small regular file.")
    data = json.loads(contents)
    if not isinstance(data, dict) or not isinstance(data.get("fingerprint"), str):
        raise ValueError("Invalid CPU tuning cache.")
    if data["fingerprint"] != fingerprint:
        return None
    threads, batch = data.get("threads"), data.get("batch_size")
    if type(threads) is not int or threads not in counts or type(batch) is not int:
        raise ValueError("Invalid CPU tuning cache settings.")
    if batch not in _BATCH_SIZES:
        raise ValueError("Invalid CPU tuning cache settings.")
    return CpuTuning(threads, batch, True)


def _write_cache(path: Path, fingerprint: str, tuning: CpuTuning) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temporary = Path(file.name)
            json.dump(
                {
                    "fingerprint": fingerprint,
                    "threads": tuning.threads,
                    "batch_size": tuning.batch_size,
                },
                file,
            )
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _benchmark(
    embeddings: CpuEmbeddings, texts: Sequence[str], counts: tuple[int, ...], torch: Any
) -> CpuTuning:
    sample = _sample(texts)
    # One untimed warmup avoids charging model initialization to the first candidate.
    embeddings.embed_documents(sample[:1])
    best: tuple[int, int, int] | None = None
    for threads in counts:
        torch.set_num_threads(threads)
        for batch in _BATCH_SIZES:
            embeddings.encode_kwargs["batch_size"] = batch
            start = time.perf_counter_ns()
            embeddings.embed_documents(sample)
            elapsed = time.perf_counter_ns() - start
            candidate = (elapsed, threads, batch)
            if best is None or candidate < best:
                best = candidate
    assert best is not None
    return CpuTuning(best[1], best[2], False)


@contextmanager
def tuned_cpu_embeddings(
    embeddings: CpuEmbeddings,
    texts: Sequence[str],
    index_directory: Path,
    *,
    enabled: bool = False,
) -> Iterator[CpuTuning | None]:
    """Temporarily apply CPU tuning during a build; disabled means no changes or I/O.

    Torch's thread count is process-global. This lock serializes cooperating callers
    for the entire context, but cannot protect unrelated PyTorch work; callers must
    ensure no other thread uses or changes PyTorch settings during the context.
    The embedding object's encode_kwargs must likewise not be shared concurrently.
    All original settings are restored even when benchmarking or the build fails.
    """
    if not enabled:
        yield None
        return

    import torch

    with _LOCK:
        if embeddings.multi_process:
            raise ValueError("CPU tuning does not support multi-process embeddings.")
        if str(embeddings._client.device) != "cpu":
            raise ValueError("CPU tuning requires an embedding model on the CPU.")
        previous_threads = torch.get_num_threads()
        had_batch = "batch_size" in embeddings.encode_kwargs
        previous_batch = embeddings.encode_kwargs.get("batch_size")
        try:
            resources = _cpu_resources()
            counts = _thread_counts(resources["available"])
            fingerprint = _fingerprint(embeddings, resources, torch)
            path = index_directory / _CACHE_NAME
            tuning = _read_cache(path, fingerprint, counts)
            if tuning is None:
                tuning = _benchmark(embeddings, texts, counts, torch)
                _write_cache(path, fingerprint, tuning)
            torch.set_num_threads(tuning.threads)
            embeddings.encode_kwargs["batch_size"] = tuning.batch_size
            yield tuning
        finally:
            if had_batch:
                embeddings.encode_kwargs["batch_size"] = previous_batch
            else:
                embeddings.encode_kwargs.pop("batch_size", None)
            torch.set_num_threads(previous_threads)


class CpuTuningSession:
    """A single-use build callback whose settings last until its session exits."""

    def __init__(self, embeddings: CpuEmbeddings, index_directory: Path, stack: ExitStack):
        self._embeddings = embeddings
        self._index_directory = index_directory
        self._stack = stack
        self._called = False
        self.settings: CpuTuning | None = None

    def __call__(self, texts: list[str]) -> None:
        if self._called:
            raise RuntimeError("CPU tuning callback may only be called once.")
        self._called = True
        self.settings = self._stack.enter_context(
            tuned_cpu_embeddings(self._embeddings, texts, self._index_directory, enabled=True)
        )


@contextmanager
def cpu_tuning_session(
    embeddings: CpuEmbeddings, index_directory: Path, *, enabled: bool = False
) -> Iterator[CpuTuningSession | None]:
    """Yield an optional build callback; keep tuning in effect until session exit.

    When enabled, pass the yielded callable as ``tune_embeddings`` to the index
    builder. It must run in the same thread that exits this session. PyTorch's
    global thread count requires excluding unrelated concurrent PyTorch work.
    """
    if not enabled:
        yield None
        return
    with ExitStack() as stack:
        yield CpuTuningSession(embeddings, index_directory, stack)
