"""Discover and read supported repository files without executing them."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

EXTENSIONS = {
    ".cs",
    ".csproj",
    ".slnx",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".py",
    ".sh",
    ".sql",
    ".json",
    ".yaml",
    ".yml",
    ".md",
    ".html",
    ".tf",
}
EXCLUDED_DIRS = {
    ".git",
    ".worktrees",
    ".secrets",
    "secrets",
    "credentials",
    "node_modules",
    "dist",
    "build",
    "bin",
    "obj",
    "coverage",
    ".venv",
    "venv",
    "__pycache__",
    "data",
    "faiss_index",
}
EXCLUDED_FILES = {
    ".npmrc",
    ".pypirc",
    ".netrc",
    "credentials.json",
    "secrets.json",
    "id_rsa",
    "id_ed25519",
}
MAX_FILE_BYTES = 1_000_000
MAX_REPOSITORY_FILES = 20_000
MAX_REPOSITORY_BYTES = 50_000_000
MAX_GIT_LIST_BYTES = 16_000_000
MAX_GIT_LIST_PATHS = 100_000
MAX_REDACTION_VALUES = 100
SCAN_POLICY_VERSION = 3

_SECRET_PATTERNS = (
    re.compile(r"(?P<value>-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----)"),
    re.compile(r"\b(?P<value>(?:AKIA|ASIA)[A-Z0-9]{16})\b"),
    re.compile(r"\b(?P<value>(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,255})\b"),
    re.compile(r"\b(?P<value>github_pat_[A-Za-z0-9_]{20,255})\b"),
    re.compile(
        r"""(?i)\b(?:password|passwd|api[_-]?key|secret[_-]?key|access[_-]?token)"""
        r"""[ \t]*["']?[ \t]*[:=][ \t]*["'](?P<value>[A-Za-z0-9_+/=.-]{12,})["']"""
    ),
)
_REQUIREMENTS_SECRET_PATTERNS = (
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://(?:[^/@\s:]+:)?(?P<value>[^/@\s]+)@"),
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s?#]+\?(?P<value>[^&#\s]+)"),
    re.compile(r"[?&][^=&#\s]+=(?P<value>[^&#\s]+)"),
)


@dataclass(frozen=True)
class SourceFile:
    path: str
    text: str
    content_hash: str = ""


@dataclass(frozen=True)
class ScanResult:
    files: list[SourceFile]
    skipped: list[str]
    revision: str | None
    fingerprint: str
    file_state: str | None = None


def _git(root: Path, *args: str, max_output: int | None = None) -> bytes:
    try:
        command = [
            "git",
            "-c",
            f"safe.directory={root}",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.untrackedCache=false",
            "-C",
            str(root),
            *args,
        ]
        if max_output is None:
            return subprocess.run(
                command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            ).stdout
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            assert process.stdout is not None and process.stderr is not None
            errors = bytearray()

            def drain_errors() -> None:
                while True:
                    data = process.stderr.read(8192)
                    if not data:
                        break
                    errors.extend(data[: max(0, 8192 - len(errors))])

            reader = threading.Thread(target=drain_errors)
            reader.start()
            output = process.stdout.read(max_output + 1)
            too_large = len(output) > max_output
            if too_large:
                process.kill()
            code = process.wait()
            reader.join()
            if too_large:
                raise ValueError(f"Git file listing exceeds {max_output} bytes.")
            if code:
                raise subprocess.CalledProcessError(code, command, stderr=bytes(errors))
            return output
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = (
            exc.stderr.decode("utf-8", "replace").strip()
            if isinstance(exc, subprocess.CalledProcessError)
            else str(exc)
        )
        raise RuntimeError(f"Git repository access failed: {detail}") from exc


def _excluded(path: Path) -> bool:
    parts = [part.lower() for part in path.parts]
    name = parts[-1]
    return (
        any(part in EXCLUDED_DIRS for part in parts[:-1])
        or name in EXCLUDED_FILES
        or name == ".env"
        or name.startswith(".env.")
        or name.endswith((".pem", ".key", ".p12", ".pfx"))
    )


def _candidate_paths(repository: Path) -> tuple[Path, list[Path]]:
    root = repository.resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"Repository is not a directory: {root}")
    git_root = Path(os.fsdecode(_git(root, "rev-parse", "--show-toplevel")).strip()).resolve()
    if root != git_root:
        raise ValueError("Select the root of a Git repository, not a subdirectory.")
    raw = _git(
        root,
        "ls-files",
        "--cached",
        "--others",
        "--exclude-standard",
        "-z",
        max_output=MAX_GIT_LIST_BYTES,
    )
    if raw.count(b"\0") > MAX_GIT_LIST_PATHS:
        raise ValueError(f"Git file listing exceeds {MAX_GIT_LIST_PATHS} paths.")
    paths = []
    for name in sorted(set(os.fsdecode(item) for item in raw.split(b"\0") if item)):
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts or _excluded(relative):
            continue
        if relative.suffix.lower() in EXTENSIONS or relative.name.lower() in {
            "dockerfile",
            "requirements.txt",
        }:
            paths.append(relative)
            if len(paths) > MAX_REPOSITORY_FILES:
                raise ValueError(f"Repository exceeds {MAX_REPOSITORY_FILES} candidate files.")
    return root, paths


def _file_state(root: Path, paths: list[Path]) -> str:
    digest = hashlib.sha256()
    ancestors: dict[Path, str | None] = {}
    for relative in paths:
        digest.update(relative.as_posix().encode("utf-8", "surrogateescape") + b"\0")
        for parent in reversed(relative.parents):
            if parent == Path("."):
                continue
            if parent not in ancestors:
                try:
                    mode = (root / parent).lstat().st_mode
                    ancestors[parent] = None if stat.S_ISDIR(mode) else "not a directory"
                except FileNotFoundError:
                    ancestors[parent] = "missing directory"
            if ancestors[parent] is not None:
                digest.update(ancestors[parent].encode("ascii") + b"\0")
                break
        else:
            try:
                info = (root / relative).lstat()
            except FileNotFoundError:
                digest.update(b"missing\0")
                continue
            values = (
                info.st_mode,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
                info.st_dev,
                info.st_ino,
            )
            digest.update(repr(values).encode("ascii") + b"\0")
    return digest.hexdigest()


def repository_state(repository: Path) -> str:
    """Check Git's file selection and filesystem metadata without opening source files."""
    root, paths = _candidate_paths(repository)
    return _file_state(root, paths)


def index_is_current(repository: Path, metadata: dict) -> bool:
    if metadata.get("file_state") is None:
        # Older indexes remain readable, but need a rebuild to enable metadata-only checks.
        return scan_repository(repository).fingerprint == metadata["fingerprint"]
    return repository_state(repository) == metadata["file_state"]


def scan_repository(repository: Path) -> ScanResult:
    root, paths = _candidate_paths(repository)
    file_state = _file_state(root, paths)
    try:
        revision = _git(root, "rev-parse", "--verify", "HEAD").decode("ascii").strip()
    except RuntimeError:
        # A newly initialized repository can legitimately have no commits.
        revision = None

    files: list[SourceFile] = []
    skipped: list[str] = []
    suspected_values: set[str] = set()
    digest = hashlib.sha256()
    total_bytes = 0
    for relative in paths:
        name = relative.as_posix()
        path = root / relative
        try:
            if any(
                (root.joinpath(*relative.parts[:i])).is_symlink()
                for i in range(1, len(relative.parts) + 1)
            ):
                skipped.append(f"{name}: symbolic link")
                continue
            before = path.lstat()
            if not stat.S_ISREG(before.st_mode):
                skipped.append(f"{name}: missing or not a regular file")
                continue
            if before.st_size > MAX_FILE_BYTES:
                skipped.append(f"{name}: exceeds {MAX_FILE_BYTES} bytes")
                continue
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(path, flags)
            with os.fdopen(descriptor, "rb") as source:
                data = source.read(MAX_FILE_BYTES + 1)
                opened = os.fstat(source.fileno())
            if (
                not stat.S_ISREG(opened.st_mode)
                or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino)
                or opened.st_size != before.st_size
            ):
                skipped.append(f"{name}: file changed while reading")
                continue
            if len(data) > MAX_FILE_BYTES:
                skipped.append(f"{name}: exceeds {MAX_FILE_BYTES} bytes")
                continue
            if b"\0" in data:
                skipped.append(f"{name}: binary content")
                continue
            text = data.decode("utf-8")
        except (OSError, UnicodeError) as exc:
            skipped.append(f"{name}: {exc}")
            continue
        matched = False
        patterns = _SECRET_PATTERNS
        if relative.name.lower() == "requirements.txt":
            patterns += _REQUIREMENTS_SECRET_PATTERNS
        for pattern in patterns:
            if len(suspected_values) > MAX_REDACTION_VALUES:
                matched = matched or pattern.search(text) is not None
            else:
                for match in pattern.finditer(text):
                    matched = True
                    suspected_values.add(match.group("value"))
                    if len(suspected_values) > MAX_REDACTION_VALUES:
                        break
            if matched and len(suspected_values) > MAX_REDACTION_VALUES:
                break
        if matched:
            skipped.append(f"{name}: suspected secret")
            continue
        total_bytes += len(data)
        if total_bytes > MAX_REPOSITORY_BYTES:
            raise ValueError(f"Repository exceeds {MAX_REPOSITORY_BYTES} indexed bytes.")
        normalized = relative.as_posix()
        digest.update(normalized.encode("utf-8", "surrogateescape") + b"\0")
        digest.update(hashlib.sha256(data).digest())
        files.append(SourceFile(normalized, text, hashlib.sha256(data).hexdigest()))
    if repository_state(root) != file_state:
        raise RuntimeError("Repository changed while scanning; retry after file changes finish.")
    if len(suspected_values) > MAX_REDACTION_VALUES:
        skipped = ["Skipped file details withheld: too many suspected secrets"] * len(skipped)
    else:
        for value in sorted(suspected_values, key=len, reverse=True):
            skipped = [item.replace(value, "[redacted]") for item in skipped]
    return ScanResult(files, skipped, revision, digest.hexdigest(), file_state)
