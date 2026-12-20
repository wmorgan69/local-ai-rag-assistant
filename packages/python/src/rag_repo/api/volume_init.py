"""Non-destructive initialization of fresh API data and credential volumes."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from rag_repo.api.auth import (
    generate_token,
    is_valid_verifier,
    reject_reparse_points,
    strict_json_loads,
    token_verifier,
    verify_token,
)


def _chown(path: Path, uid: int, gid: int) -> None:
    if hasattr(os, "chown"):
        os.chown(path, uid, gid)


def _check_data_as_user(path: Path, uid: int, gid: int) -> None:
    """Inspect permissions without creating, deleting or changing any volume entry."""
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    reject_reparse_points(path)
    for directory, directories, files in os.walk(path, onerror=_raise_walk_error):
        current = Path(directory)
        if not os.access(current, os.R_OK | os.W_OK | os.X_OK):
            raise PermissionError("Volume directory is not readable/writable/searchable.")
        for name in directories + files:
            entry = current / name
            if entry.is_symlink():
                raise PermissionError("Volume contains a symbolic link.")
            if name in files and (not entry.is_file() or not os.access(entry, os.R_OK | os.W_OK)):
                raise PermissionError("Volume entry is not a readable/writable regular file.")


def _raise_walk_error(error: OSError) -> None:
    raise error


def _verify_data_access(path: Path, uid: int, gid: int) -> None:
    if os.name != "posix":
        raise PermissionError("Volume UID/GID access verification requires a Linux initializer.")
    try:
        subprocess.run(
            [
                sys.executable,
                "-m",
                "rag_repo.api.volume_init",
                "--check-data",
                str(path),
                str(uid),
                str(gid),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PermissionError(
            f"UID/GID {uid}:{gid} cannot verify read/write access to {path}. "
            "Existing data was not migrated. Back up and explicitly migrate permissions "
            "or select a fresh volume; initialization is blocked."
        ) from exc


def _source_filesystem(path: Path) -> str:
    """Only native Linux permission-preserving mounts are supported credential sources."""
    best = ""
    filesystem = ""
    for line in Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines():
        fields = line.split()
        mount = fields[4].replace("\\040", " ").replace("\\134", "\\")
        if (str(path) == mount or str(path).startswith(mount.rstrip("/") + "/")) and len(
            mount
        ) > len(best):
            best = mount
            filesystem = fields[fields.index("-") + 1]
    return filesystem


def _read_source_credential(path: Path) -> bytes:
    if sys.platform != "linux":
        raise PermissionError("Source credential protection cannot be verified outside Linux.")
    if _source_filesystem(path.absolute()) not in {"ext4", "xfs", "btrfs", "tmpfs", "overlay"}:
        raise PermissionError(
            "Source credential protection cannot be verified on a translated/shared filesystem. "
            "Use owner-only credentials on a native Linux filesystem; Windows host binds "
            "are unsupported by this initializer."
        )
    parent = path.parent.stat()
    if parent.st_uid not in {0, 1000} or stat.S_IMODE(parent.st_mode) & 0o077:
        raise PermissionError(
            "Source credential directory must be owner-only (0700), owned by root or UID 1000."
        )
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(descriptor, "rb") as stream:
        opened = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_uid not in {0, 1000}
            or stat.S_IMODE(opened.st_mode) & 0o077
        ):
            raise PermissionError(
                "Source credential file must be owner-only (0600), owned by root or UID 1000."
            )
        data = stream.read(65537)
        if len(data) > 65536:
            raise PermissionError("Source credential exceeds 64 KiB.")
        return data


def initialize_data_directory(path: Path, uid: int = 1000, gid: int = 1000) -> bool:
    """Initialize only an empty directory; never recursively change existing content."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    try:
        next(path.iterdir())
    except StopIteration:
        _chown(path, uid, gid)
        _verify_data_access(path, uid, gid)
        return True
    _verify_data_access(path, uid, gid)
    return False


def copy_credential(source: Path, destination: Path, uid: int = 1000, gid: int = 1000) -> bool:
    """Atomically refresh one dedicated credential file without touching other volume content."""
    source = Path(source)
    destination = Path(destination)
    reject_reparse_points(source)
    if not source.is_file():
        raise PermissionError(f"Credential source is missing: {source}")
    data = _read_source_credential(source)
    if len(data) == 0:
        raise PermissionError("Credential source is empty.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    reject_reparse_points(destination.parent)
    _chown(destination.parent, uid, gid)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            delete=False,
        ) as temporary:
            temporary_name = temporary.name
            temporary.write(data)
        temporary_path = Path(temporary_name)
        _chown(temporary_path, uid, gid)
        os.replace(temporary_path, destination)
        _chown(destination, uid, gid)
        return True
    finally:
        if temporary_name:
            temporary_path = Path(temporary_name)
            if temporary_path.exists():
                temporary_path.unlink()


def _check_volume_security(path: Path, mode: int, uid: int, gid: int) -> None:
    reject_reparse_points(path)
    info = path.stat()
    expected_type = stat.S_ISDIR if mode == 0o700 else stat.S_ISREG
    if (
        not expected_type(info.st_mode)
        or stat.S_IMODE(info.st_mode) != mode
        or (info.st_uid, info.st_gid) != (uid, gid)
    ):
        raise PermissionError(f"Insecure credential volume permissions or ownership: {path}")


def _read_volume_file(path: Path, uid: int, gid: int) -> str:
    _check_volume_security(path, 0o600, uid, gid)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if os.name == "posix" and (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or (info.st_uid, info.st_gid) != (uid, gid)
        ):
            raise PermissionError("Insecure opened credential file.")
        data = stream.read(65537)
    if len(data) > 65536:
        raise PermissionError("Credential file exceeds 64 KiB.")
    try:
        return data.decode("ascii")
    except UnicodeDecodeError as exc:
        raise PermissionError("Credential file is invalid.") from exc


def _create_volume_file(path: Path, content: str, uid: int, gid: int) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags, 0o600), "w", encoding="ascii") as stream:
        os.fchmod(stream.fileno(), 0o600) if hasattr(os, "fchmod") else None
        _chown(path, uid, gid)
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


def initialize_credentials(api_dir: Path, app_dir: Path, uid: int = 1000, gid: int = 1000) -> bool:
    """Create one pair only on empty volumes; validate and preserve existing pairs."""
    api_dir, app_dir = Path(api_dir), Path(app_dir)
    for directory in (api_dir, app_dir):
        reject_reparse_points(directory)
        if not directory.is_dir():
            raise PermissionError(f"Credential volume is missing: {directory}")
    verifier_path = api_dir / "api_tokens.json"
    token_path = app_dir / "streamlit_api_token"
    for path in (verifier_path, token_path):
        reject_reparse_points(path)
    present = (verifier_path.exists(), token_path.exists())
    if present[0] != present[1]:
        raise PermissionError("Credential pair is incomplete; recover explicitly.")
    if not any(present):
        if any(api_dir.iterdir()) or any(app_dir.iterdir()):
            raise PermissionError("Credential volumes are not empty; recover explicitly.")
        for directory in (api_dir, app_dir):
            os.chmod(directory, 0o700)
            _chown(directory, uid, gid)
        for directory in (api_dir, app_dir):
            _check_volume_security(directory, 0o700, uid, gid)
        token = generate_token()
        _create_volume_file(
            verifier_path, json.dumps({"verifiers": [token_verifier(token)]}) + "\n", uid, gid
        )
        _create_volume_file(token_path, token + "\n", uid, gid)
        return True

    for directory in (api_dir, app_dir):
        _check_volume_security(directory, 0o700, uid, gid)
    verifier_text = _read_volume_file(verifier_path, uid, gid)
    token = _read_volume_file(token_path, uid, gid).strip()
    try:
        document = strict_json_loads(verifier_text)
    except (ValueError, RecursionError) as exc:
        raise PermissionError("Credential verifier document is invalid.") from exc
    if not isinstance(document, dict) or set(document) != {"verifiers"}:
        raise PermissionError("Credential pair is invalid or inconsistent; recover explicitly.")
    verifiers = document["verifiers"]
    if not isinstance(verifiers, list) or not verifiers:
        raise PermissionError("Credential pair is invalid or inconsistent; recover explicitly.")
    if any(not is_valid_verifier(value) for value in verifiers):
        if any(
            isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) for value in verifiers
        ):
            raise PermissionError(
                "Legacy SHA-256 credentials are unsupported; back up the existing credential "
                "files, explicitly reprovision into fresh volumes, and switch services after "
                "validation. Existing volumes are unchanged."
            )
        raise PermissionError("Credential pair is invalid or inconsistent; recover explicitly.")
    if re.fullmatch(r"[A-Za-z0-9_-]{32,}", token) is None or not any(
        verify_token(token, verifier) for verifier in verifiers
    ):
        raise PermissionError("Credential pair is invalid or inconsistent; recover explicitly.")
    return False


def initialize_volumes(
    *,
    data_dir: Path,
    models_dir: Path,
    api_secret_dir: Path,
    app_secret_dir: Path,
) -> dict[str, bool]:
    data_initialized = initialize_data_directory(data_dir)
    models_initialized = initialize_data_directory(models_dir)
    credentials_initialized = initialize_credentials(api_secret_dir, app_secret_dir)
    return {
        "data_initialized": data_initialized,
        "models_initialized": models_initialized,
        "api_credentials_initialized": credentials_initialized,
        "app_credentials_initialized": credentials_initialized,
    }


def main() -> int:
    if len(sys.argv) == 5 and sys.argv[1] == "--check-data":
        _check_data_as_user(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))
        return 0
    initialize_volumes(
        data_dir=Path("/data"),
        models_dir=Path("/models"),
        api_secret_dir=Path("/run/api-secrets"),
        app_secret_dir=Path("/run/streamlit-secrets"),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
