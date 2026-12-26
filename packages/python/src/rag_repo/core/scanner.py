"""Discover and read supported repository files without executing them."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, unquote_plus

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
MAX_SCANNED_BYTES = 50_000_000
MAX_GIT_LIST_BYTES = 16_000_000
MAX_GIT_LIST_PATHS = 100_000
MAX_SUSPECTED_SECRET_VALUES = 100
SCAN_POLICY_VERSION = 15

_SECRET_ASSIGNMENT_NAMES = (
    r"(?:password|passwd|api[_-]?token|auth[_-]?token|bearer[_-]?token|token"
    r"|api[_-]?key|secret(?:[_-]?(?:key|token))?"
    r"|aws[_-]?secret[_-]?access[_-]?key"
    r"|client[_-]?secret|access[_-]?token|refresh[_-]?token|id[_-]?token)\b"
)

_SECRET_PATTERNS = (
    re.compile(r"(?P<value>-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----)"),
    re.compile(r"\b(?P<value>(?:AKIA|ASIA)[A-Z0-9]{16})\b"),
    re.compile(r"\b(?P<value>(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,255})\b"),
    re.compile(r"\b(?P<value>github_pat_[A-Za-z0-9_]{20,255})\b"),
    re.compile(r"\b(?P<value>glpat-[A-Za-z0-9_-]{20,255})\b"),
    re.compile(r"\b(?P<value>hf_[A-Za-z0-9]{20,255})\b"),
    re.compile(r"\b(?P<value>sk-[A-Za-z0-9_-]{20,255})\b"),
    re.compile(
        rf"""(?i)\b{_SECRET_ASSIGNMENT_NAMES}"""
        r"""[ \t]*["']?[ \t]*[:=][ \t]*["'](?P<value>[A-Za-z0-9_+/=.-]{12,})["']"""
    ),
)
_UNQUOTED_SECRET_PATTERN = re.compile(
    rf"""(?i)\b{_SECRET_ASSIGNMENT_NAMES}"""
    r"""[ \t]*["']?[ \t]*[:=][ \t]*(?P<value>[A-Za-z0-9][A-Za-z0-9_+/=.-]{19,})"""
    r"""(?=[ \t]*(?:[,#}\r\n]|$))"""
)
_REQUIREMENTS_QUERY_PARAMETER_PATTERN = re.compile(
    r"""[?&](?P<name>[^=&#\s"'<>]+)=(?P<value>[^&#\s"'<>]+)"""
)
_REQUIREMENTS_USERINFO_PATTERN = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://(?P<userinfo>[^/@\s]+)@")
_REQUIREMENTS_SECRET_PARAMETER_NAMES = frozenset(
    {
        "access_token",
        "api_key",
        "apikey",
        "auth",
        "auth_token",
        "authorization",
        "client_secret",
        "credential",
        "credentials",
        "id_token",
        "key",
        "oauth_token",
        "password",
        "passwd",
        "private_key",
        "private_token",
        "refresh_token",
        "secret",
        "secret_key",
        "session_token",
        "sig",
        "signature",
        "token",
        "x_amz_credential",
        "x_amz_security_token",
        "x_amz_signature",
        "x_goog_signature",
    }
)
_REQUIREMENTS_SECRET_PATTERNS = (
    _REQUIREMENTS_USERINFO_PATTERN,
    _REQUIREMENTS_QUERY_PARAMETER_PATTERN,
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
                command,
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ).stdout
        with subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        ) as process:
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


def _windows_final_path(descriptor: int) -> str:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_final_path = kernel32.GetFinalPathNameByHandleW
    get_final_path.argtypes = (
        wintypes.HANDLE,
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
    )
    get_final_path.restype = wintypes.DWORD
    handle = wintypes.HANDLE(msvcrt.get_osfhandle(descriptor))
    buffer = ctypes.create_unicode_buffer(260)
    length = get_final_path(handle, buffer, len(buffer), 0)
    if not length:
        raise ctypes.WinError(ctypes.get_last_error())
    if length >= len(buffer):
        buffer = ctypes.create_unicode_buffer(length + 1)
        length = get_final_path(handle, buffer, len(buffer), 0)
        if not length:
            raise ctypes.WinError(ctypes.get_last_error())
    return buffer.value


def _normalize_windows_path(path: str | Path) -> str:
    value = os.fspath(path)
    if value.startswith("\\\\?\\UNC\\"):
        value = "\\\\" + value[8:]
    elif value.startswith("\\\\?\\"):
        value = value[4:]
    return os.path.normcase(os.path.abspath(value))


def _open_source_file(root: Path, relative: Path) -> int:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    if os.name == "nt":
        descriptor = os.open(root / relative, flags)
        try:
            expected = _normalize_windows_path(root / relative)
            actual = _normalize_windows_path(_windows_final_path(descriptor))
            if actual != expected:
                raise OSError(
                    "Repository file changed while opening or resolved through a reparse point."
                )
            return descriptor
        except BaseException:
            os.close(descriptor)
            raise

    directory_flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    if (
        os.open not in os.supports_dir_fd
        or not getattr(os, "O_DIRECTORY", 0)
        or not getattr(os, "O_NOFOLLOW", 0)
    ):
        raise OSError("Safe no-follow repository traversal is not supported on this platform.")

    absolute_root = Path(os.path.abspath(root))
    descriptor = os.open(absolute_root.anchor, directory_flags)
    try:
        for component in absolute_root.parts[1:]:
            next_descriptor = os.open(component, directory_flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        for component in relative.parts[:-1]:
            next_descriptor = os.open(component, directory_flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        return os.open(relative.parts[-1], flags | os.O_NOFOLLOW, dir_fd=descriptor)
    finally:
        os.close(descriptor)


def _looks_like_unquoted_secret(value: str) -> bool:
    """Catch long mixed-character credentials while leaving short placeholders alone."""
    character_classes = (
        any(character.islower() for character in value),
        any(character.isupper() for character in value),
        any(character.isdigit() for character in value),
        any(not character.isalnum() for character in value),
    )
    class_count = sum(character_classes)
    return class_count >= 3 or (len(value) >= 32 and class_count >= 2)


def _secret_values(text: str, patterns: tuple[re.Pattern, ...]) -> set[str]:
    values = set()

    def add_value(value: str) -> None:
        if value:
            values.add(value)
        if len(values) > MAX_SUSPECTED_SECRET_VALUES:
            raise ValueError("Repository contains too many suspected secrets; refusing to index.")

    for pattern in patterns:
        for match in pattern.finditer(text):
            if pattern is _REQUIREMENTS_USERINFO_PATTERN:
                raw_components = match.group("userinfo").split(":", 1)
                decoded_components = [unquote(component) for component in raw_components]
                if any(len(component) < 12 for component in decoded_components):
                    raise ValueError(
                        "URL user-info value is too short for safe filtering; refusing to index."
                    )
                for raw_component, decoded_component in zip(raw_components, decoded_components):
                    if len(decoded_component) >= 12:
                        add_value(decoded_component)
                        add_value(raw_component)
                continue
            value = match.group("value")
            if pattern is _REQUIREMENTS_QUERY_PARAMETER_PATTERN:
                parameter = unquote_plus(match.group("name")).casefold().replace("-", "_")
                decoded_value = unquote_plus(value)
                if parameter not in _REQUIREMENTS_SECRET_PARAMETER_NAMES:
                    continue
                if len(decoded_value) < 12:
                    raise ValueError(
                        "URL credential value is too short for safe filtering; refusing to index."
                    )
                add_value(decoded_value)
                if decoded_value != value:
                    add_value(value)
                continue
            if pattern is _UNQUOTED_SECRET_PATTERN and not _looks_like_unquoted_secret(value):
                continue
            add_value(value)
    return values


def _candidate_paths(repository: Path) -> tuple[Path, list[Path]]:
    for parent in (repository, *repository.parents):
        if _is_reparse_point(parent):
            raise ValueError(
                "Repository path must not contain symbolic links, junctions, or reparse points."
            )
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
                    path = root / parent
                    metadata = path.lstat()
                    if _is_reparse_point(path):
                        ancestors[parent] = "symbolic link, junction, or reparse point"
                    else:
                        ancestors[parent] = (
                            None if stat.S_ISDIR(metadata.st_mode) else "not a directory"
                        )
                except FileNotFoundError:
                    ancestors[parent] = "missing directory"
            if ancestors[parent] is not None:
                digest.update(ancestors[parent].encode("ascii") + b"\0")
                break
        else:
            path = root / relative
            if _is_reparse_point(path):
                digest.update(b"symbolic link, junction, or reparse point\0")
                continue
            try:
                info = path.lstat()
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
    total_scanned_bytes = 0
    for relative in paths:
        name = relative.as_posix()
        if any(unicodedata.category(character).startswith("C") for character in name):
            skipped.append("[redacted]: invalid filename characters")
            continue
        path_values = _secret_values(
            relative.with_suffix("").as_posix(), (*_SECRET_PATTERNS, _UNQUOTED_SECRET_PATTERN)
        )
        if path_values:
            suspected_values.update(path_values)
            if len(suspected_values) > MAX_SUSPECTED_SECRET_VALUES:
                raise ValueError(
                    "Repository contains too many suspected secrets; refusing to index."
                )
            skipped.append(f"{name}: suspected secret")
            continue
        path = root / relative
        try:
            if any(
                _is_reparse_point(root.joinpath(*relative.parts[:i]))
                for i in range(1, len(relative.parts) + 1)
            ):
                skipped.append(f"{name}: symbolic link, junction, or reparse point")
                continue
            before = path.lstat()
            if not stat.S_ISREG(before.st_mode):
                skipped.append(f"{name}: missing or not a regular file")
                continue
            if before.st_nlink > 1:
                skipped.append(f"{name}: multiple hard links")
                continue
            if before.st_size > MAX_FILE_BYTES:
                skipped.append(f"{name}: exceeds {MAX_FILE_BYTES} bytes")
                continue
            remaining_scan_bytes = MAX_SCANNED_BYTES - total_scanned_bytes
            if before.st_size > remaining_scan_bytes:
                raise ValueError(f"Repository exceeds {MAX_SCANNED_BYTES} scanned bytes.")
            read_limit = min(MAX_FILE_BYTES, remaining_scan_bytes)
            descriptor = _open_source_file(root, relative)
            with os.fdopen(descriptor, "rb", buffering=0) as source:
                opened_before = os.fstat(source.fileno())
                if (
                    not stat.S_ISREG(opened_before.st_mode)
                    or (opened_before.st_dev, opened_before.st_ino)
                    != (before.st_dev, before.st_ino)
                    or opened_before.st_nlink > 1
                    or opened_before.st_size != before.st_size
                ):
                    skipped.append(f"{name}: file changed while opening")
                    continue
                data_buffer = bytearray()
                while len(data_buffer) < read_limit:
                    block = source.read(read_limit - len(data_buffer))
                    if not block:
                        break
                    total_scanned_bytes += len(block)
                    data_buffer.extend(block)
                data = bytes(data_buffer)
                opened_after = os.fstat(source.fileno())
            if (
                not stat.S_ISREG(opened_after.st_mode)
                or (opened_after.st_dev, opened_after.st_ino) != (before.st_dev, before.st_ino)
                or opened_after.st_nlink > 1
                or opened_after.st_size != before.st_size
                or len(data) != opened_after.st_size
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
        patterns = (*_SECRET_PATTERNS, _UNQUOTED_SECRET_PATTERN)
        if relative.name.lower() == "requirements.txt":
            patterns += _REQUIREMENTS_SECRET_PATTERNS
        secret_values = _secret_values(text, patterns)
        if secret_values:
            suspected_values.update(secret_values)
            if len(suspected_values) > MAX_SUSPECTED_SECRET_VALUES:
                raise ValueError(
                    "Repository contains too many suspected secrets; refusing to index."
                )
            skipped.append(f"{name}: suspected secret")
            continue
        files.append(SourceFile(name, text, hashlib.sha256(data).hexdigest()))
    if suspected_values:
        safe_files = []
        for source in files:
            if any(value in source.path or value in source.text for value in suspected_values):
                skipped.append(f"{source.path}: contains suspected secret value")
            else:
                safe_files.append(source)
        files = safe_files
    digest = hashlib.sha256()
    for source in files:
        digest.update(source.path.encode("utf-8", "surrogateescape") + b"\0")
        digest.update(bytes.fromhex(source.content_hash))
    if repository_state(root) != file_state:
        raise RuntimeError("Repository changed while scanning; retry after file changes finish.")
    for value in sorted(suspected_values, key=len, reverse=True):
        skipped = [item.replace(value, "[redacted]") for item in skipped]
    return ScanResult(files, skipped, revision, digest.hexdigest(), file_state)
