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


def _check_data_as_user(path: Path, uid: int, gid: int, model_cache: bool = False) -> None:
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
                if not model_cache or name in directories:
                    raise PermissionError("Volume contains a symbolic link.")
                try:
                    target = entry.resolve(strict=True)
                    target.relative_to(path.resolve(strict=True))
                except (OSError, RuntimeError, ValueError) as exc:
                    raise PermissionError(
                        "Model cache link does not resolve inside the volume."
                    ) from exc
                if not target.is_file() or not os.access(target, os.R_OK):
                    raise PermissionError("Model cache link target is not a readable regular file.")
                continue
            mode = os.R_OK if model_cache else os.R_OK | os.W_OK
            if name in files and (not entry.is_file() or not os.access(entry, mode)):
                raise PermissionError("Volume entry is not a readable/writable regular file.")


def _raise_walk_error(error: OSError) -> None:
    raise error


def _verify_data_access(path: Path, uid: int, gid: int, model_cache: bool = False) -> None:
    if os.name != "posix":
        raise PermissionError("Volume UID/GID access verification requires a Linux initializer.")
    try:
        subprocess.run(
            [
                sys.executable,
                "-m",
                "rag_repo.api.volume_init",
                "--check-model-cache" if model_cache else "--check-data",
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


def initialize_data_directory(
    path: Path, uid: int = 1000, gid: int = 1000, model_cache: bool = False
) -> bool:
    """Initialize only an empty directory; never recursively change existing content."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    try:
        next(path.iterdir())
    except StopIteration:
        _chown(path, uid, gid)
        _verify_data_access(path, uid, gid, model_cache)
        return True
    _verify_data_access(path, uid, gid, model_cache)
    return False


def initialize_mermaid_directory(path: Path) -> bool:
    """Provision only an empty dedicated socket volume; preserve existing sockets."""
    if sys.platform != "linux" or os.geteuid() != 0:
        raise PermissionError("Mermaid volume initialization requires a Linux root initializer.")
    path = Path(path)
    reject_reparse_points(path)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise PermissionError("Mermaid socket volume is not a directory.")
    entries = list(path.iterdir())
    initialized = not entries and (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (
        10001,
        1000,
        0o710,
    )
    if initialized:
        # Root may not own an empty volume copied from the nonroot image.
        # CHOWN lets us change its mode without giving the initializer FOWNER.
        os.chown(path, 0, 0)
        os.chmod(path, 0o710)
        os.chown(path, 10001, 1000)
    info = path.lstat()
    if (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (10001, 1000, 0o710):
        raise PermissionError("Existing Mermaid volume permissions are unsafe; recover explicitly.")
    if entries:
        if len(entries) != 1 or entries[0].name != "renderer.sock":
            raise PermissionError("Mermaid volume contains unexpected entries; recover explicitly.")
        endpoint = entries[0].lstat()
        if not stat.S_ISSOCK(endpoint.st_mode) or (
            endpoint.st_uid,
            endpoint.st_gid,
            stat.S_IMODE(endpoint.st_mode),
        ) != (10001, 1000, 0o660):
            raise PermissionError("Existing Mermaid endpoint is unsafe; recover explicitly.")
    return initialized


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


def initialize_credentials(
    api_dir: Path,
    app_dir: Path,
    uid: int = 1000,
    gid: int = 1000,
) -> bool:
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


def initialize_desktop_credentials(
    api_dir: Path,
    app_dir: Path,
    combined_dir: Path,
    desktop_dir: Path,
    uid: int = 1000,
    gid: int = 1000,
) -> bool:
    """Provision a separate combined verifier without changing existing credentials."""
    api_dir, app_dir, combined_dir, desktop_dir = map(
        Path, (api_dir, app_dir, combined_dir, desktop_dir)
    )
    for directory in (api_dir, app_dir, combined_dir, desktop_dir):
        reject_reparse_points(directory)
        if not directory.is_dir():
            raise PermissionError(f"Credential volume is missing: {directory}")
    original = api_dir / "api_tokens.json"
    streamlit = app_dir / "streamlit_api_token"
    for path in (original, streamlit):
        reject_reparse_points(path)
    if not original.exists() or not streamlit.exists():
        raise PermissionError("Streamlit credential pair is incomplete; recover explicitly.")
    initialize_credentials(api_dir, app_dir, uid, gid)
    existing = strict_json_loads(_read_volume_file(original, uid, gid))["verifiers"]
    streamlit_token = _read_volume_file(streamlit, uid, gid).strip()
    verifier_path = combined_dir / "api_tokens.json"
    token_path = desktop_dir / "avalonia_api_token"
    for path in (verifier_path, token_path):
        reject_reparse_points(path)
    present = verifier_path.exists(), token_path.exists()
    if present[0] != present[1]:
        raise PermissionError("Avalonia credential pair is incomplete; recover explicitly.")
    if not any(present):
        if any(combined_dir.iterdir()) or any(desktop_dir.iterdir()):
            raise PermissionError("Avalonia credential volumes are not empty; recover explicitly.")
        for directory in (combined_dir, desktop_dir):
            os.chmod(directory, 0o700)
            _chown(directory, uid, gid)
            _check_volume_security(directory, 0o700, uid, gid)
        token = generate_token()
        if token == streamlit_token or any(verify_token(token, value) for value in existing):
            raise PermissionError("Avalonia credentials must be independent of existing clients.")
        combined = {"verifiers": [*existing, token_verifier(token)]}
        _create_volume_file(verifier_path, json.dumps(combined) + "\n", uid, gid)
        _create_volume_file(token_path, token + "\n", uid, gid)
        return True

    for directory in (combined_dir, desktop_dir):
        _check_volume_security(directory, 0o700, uid, gid)
    try:
        combined = strict_json_loads(_read_volume_file(verifier_path, uid, gid))
    except (ValueError, RecursionError) as exc:
        raise PermissionError("Avalonia credential verifier is invalid.") from exc
    token = _read_volume_file(token_path, uid, gid).strip()
    values = combined.get("verifiers") if isinstance(combined, dict) else None
    if (
        not isinstance(combined, dict)
        or set(combined) != {"verifiers"}
        or not isinstance(values, list)
        or len(values) != len(existing) + 1
        or values[:-1] != existing
        or not is_valid_verifier(values[-1])
        or re.fullmatch(r"[A-Za-z0-9_-]{32,}", token) is None
        or token == streamlit_token
        or any(verify_token(token, value) for value in existing)
        or not verify_token(token, values[-1])
    ):
        raise PermissionError("Avalonia credential pair is inconsistent; recover explicitly.")
    return False


def initialize_volumes(
    *,
    data_dir: Path,
    models_dir: Path,
    api_secret_dir: Path,
    app_secret_dir: Path,
) -> dict[str, bool]:
    data_initialized = initialize_data_directory(data_dir)
    models_initialized = initialize_data_directory(models_dir, model_cache=True)
    credentials_initialized = initialize_credentials(api_secret_dir, app_secret_dir)
    return {
        "data_initialized": data_initialized,
        "models_initialized": models_initialized,
        "api_credentials_initialized": credentials_initialized,
        "app_credentials_initialized": credentials_initialized,
    }


def main() -> int:
    if sys.argv[1:] == ["--mermaid"]:
        initialize_mermaid_directory(Path("/run/mermaid"))
        return 0
    if len(sys.argv) == 5 and sys.argv[1] in {"--check-data", "--check-model-cache"}:
        _check_data_as_user(
            Path(sys.argv[2]),
            int(sys.argv[3]),
            int(sys.argv[4]),
            sys.argv[1] == "--check-model-cache",
        )
        return 0
    if sys.argv[1:] == ["--desktop"]:
        initialize_desktop_credentials(
            Path("/run/api-secrets"),
            Path("/run/streamlit-secrets"),
            Path("/run/combined-secrets"),
            Path("/run/desktop-secrets"),
        )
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
