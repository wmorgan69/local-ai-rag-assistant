"""Generate and provision local API bearer credentials."""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

from rag_repo.api.auth import (
    ensure_private_directory,
    generate_token,
    is_valid_verifier,
    read_private_text,
    reject_reparse_points,
    secure_private_file,
    strict_json_loads,
    token_verifier,
    write_restricted_token_file,
)


def read_verifier_document(path: Path) -> list[str]:
    reject_reparse_points(path)
    if not path.exists():
        return []
    try:
        document = strict_json_loads(read_private_text(path, encoding="ascii"))
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise PermissionError("API credential configuration is invalid.") from exc
    if not isinstance(document, dict) or not isinstance(document.get("verifiers"), list):
        raise PermissionError("API credential configuration is invalid.")
    verifiers = document["verifiers"]
    for verifier in verifiers:
        if not is_valid_verifier(verifier):
            if isinstance(verifier, str) and re.fullmatch(r"[0-9a-f]{64}", verifier):
                raise PermissionError(
                    "Legacy SHA-256 API credentials are unsupported; back up existing files and "
                    "use --replace with a new empty --output-dir to reprovision without "
                    "overwriting them."
                )
            raise PermissionError("API credential configuration is invalid.")
    return list(dict.fromkeys(verifiers))


def write_private_text(path: Path, text: str, *, prefix: str) -> None:
    reject_reparse_points(path)
    ensure_private_directory(path.parent)
    temporary_name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="ascii",
            dir=path.parent,
            prefix=prefix,
            delete=False,
        ) as temporary:
            temporary_name = temporary.name
            temporary.write(text)
        temporary_path = Path(temporary_name)
        secure_private_file(temporary_path)
        reject_reparse_points(path)
        os.replace(temporary_path, path)
    finally:
        if temporary_name:
            temporary_path = Path(temporary_name)
            if temporary_path.exists():
                temporary_path.unlink()
    secure_private_file(path)


def write_registry(path: Path, registry: dict) -> None:
    write_private_text(
        path,
        json.dumps({"clients": registry}, sort_keys=True),
        prefix=".client_registry.",
    )


@contextmanager
def credential_provisioning_lock(root: Path):
    """Serialize credential updates so concurrent CLI actions cannot resurrect tokens."""
    lock_path = root / ".credential-provision.lock"
    reject_reparse_points(lock_path)
    descriptor = os.open(
        lock_path,
        os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0),
        0o600,
    )
    locked = False
    try:
        with os.fdopen(descriptor, "r+b") as lock_file:
            descriptor = -1
            secure_private_file(lock_path)
            reject_reparse_points(lock_path)
            if os.name == "posix":
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                locked = True
            elif os.name == "nt":
                import msvcrt

                lock_file.seek(0, os.SEEK_END)
                if lock_file.tell() == 0:
                    lock_file.write(b"\0")
                    lock_file.flush()
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
                locked = True
            else:
                raise PermissionError("Credential provisioning locks are unsupported.")
            try:
                yield
            finally:
                if locked and os.name == "posix":
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                elif locked and os.name == "nt":
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def main() -> int:
    parser = argparse.ArgumentParser()
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--replace", action="store_true", help="Replace the Streamlit credential pair."
    )
    actions.add_argument(
        "--add-client",
        metavar="NAME",
        help="Add a named independent API client.",
    )
    actions.add_argument(
        "--revoke-client",
        metavar="NAME",
        help="Revoke a named API client.",
    )
    actions.add_argument(
        "--list", action="store_true", dest="list_clients", help="List registered clients."
    )
    parser.add_argument("--output-dir", default=".secrets")
    args = parser.parse_args()

    root = Path(args.output_dir)
    reject_reparse_points(root)
    ensure_private_directory(root)
    with credential_provisioning_lock(root):
        return _provision(args, root)


def _provision(args: argparse.Namespace, root: Path) -> int:
    verifier_path = root / "api_tokens.json"
    streamlit_path = root / "streamlit_api_token"
    reject_reparse_points(verifier_path)
    reject_reparse_points(streamlit_path)
    registry_path = root / "client_registry.json"
    reject_reparse_points(registry_path)
    registry = {}
    if registry_path.exists():
        try:
            document = strict_json_loads(read_private_text(registry_path, encoding="ascii"))
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise PermissionError("API client registry is invalid.") from exc
        if not isinstance(document, dict) or not isinstance(document.get("clients"), dict):
            raise PermissionError("API client registry is invalid.")
        registry = document["clients"]
        for name, entry in registry.items():
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", name):
                raise PermissionError("API client registry name is invalid.")
            if name.casefold() == "streamlit" and name != "streamlit":
                raise PermissionError("API client registry uses a reserved client name.")
            if isinstance(entry, str):
                raise PermissionError(
                    "Legacy SHA-256 API client credentials are unsupported; back up existing "
                    "files and use --replace with a new empty --output-dir to reprovision "
                    "without overwriting them."
                )
            if not isinstance(entry, dict):
                raise PermissionError("API client registry entry is invalid.")
            token_relative = entry.get("token_file")
            verifier = entry.get("verifier")
            if (
                not isinstance(token_relative, str)
                or not isinstance(verifier, str)
                or not is_valid_verifier(verifier)
            ):
                if isinstance(verifier, str) and re.fullmatch(r"[0-9a-f]{64}", verifier):
                    raise PermissionError(
                        "Legacy SHA-256 API client credentials are unsupported; back up existing "
                        "files and use --replace with a new empty --output-dir to reprovision "
                        "without overwriting them."
                    )
                raise PermissionError("API client registry entry is invalid.")
            expected = "streamlit_api_token" if name == "streamlit" else f"clients/{name}.token"
            if token_relative != expected:
                raise PermissionError("API client registry entry is unsafe.")
        if len({name.casefold() for name in registry}) != len(registry):
            raise PermissionError("API client registry names must be unique regardless of case.")

    if args.list_clients:
        for name in sorted(registry):
            if name != "streamlit":
                print(name)
        return 0

    if args.add_client:
        name = args.add_client
        if name.casefold() == "streamlit":
            raise PermissionError("The reserved Streamlit credential is managed by --replace.")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", name):
            raise PermissionError("Client names must be 1-64 safe characters.")
        if any(existing.casefold() == name.casefold() for existing in registry):
            raise PermissionError(
                "That API client already exists regardless of case; revoke it before replacing."
            )
        verifiers = read_verifier_document(verifier_path)
        token = generate_token()
        new_verifier = token_verifier(token)
        client_dir = root / "clients"
        ensure_private_directory(client_dir)
        token_path = client_dir / f"{name}.token"
        reject_reparse_points(token_path)
        if token_path.exists():
            raise PermissionError(
                "Client token file already exists without a registry entry; recover explicitly."
            )
        write_restricted_token_file(token_path, token)
        new_verifiers = list(dict.fromkeys([*verifiers, new_verifier]))
        new_registry = dict(registry)
        new_registry[name] = {
            "token_file": str(token_path.relative_to(root)).replace("\\", "/"),
            "verifier": new_verifier,
        }
        try:
            # Register first: a crash before verifier replacement leaves no usable token.
            write_registry(registry_path, new_registry)
            write_private_text(
                verifier_path,
                json.dumps({"verifiers": new_verifiers}, sort_keys=True),
                prefix=".api_tokens.",
            )
        except Exception:
            try:
                write_private_text(
                    verifier_path,
                    json.dumps({"verifiers": verifiers}, sort_keys=True),
                    prefix=".api_tokens.",
                )
                write_registry(registry_path, registry)
            finally:
                if token_path.exists():
                    token_path.unlink()
            raise
        print(f"Generated API credential for {name}.")
        print(f"  token_file={token_path}")
        print("  one-time token generated; restart the API after provisioning.")
        return 0

    if args.revoke_client:
        name = args.revoke_client
        if name.casefold() == "streamlit":
            raise PermissionError("The reserved Streamlit credential is managed by --replace.")
        if name not in registry:
            raise PermissionError("The named API client is not registered.")
        entry = registry[name]
        if not isinstance(entry, dict):
            raise PermissionError("API client registry entry is invalid.")
        token_relative = entry.get("token_file")
        verifier = entry.get("verifier")
        if (
            not isinstance(token_relative, str)
            or token_relative != f"clients/{name}.token"
            or not isinstance(verifier, str)
            or not is_valid_verifier(verifier)
        ):
            raise PermissionError("API client registry entry is unsafe.")
        token_path = root / token_relative
        reject_reparse_points(token_path)
        try:
            token_path.relative_to(root / "clients")
        except ValueError as exc:
            raise PermissionError(
                "Client credential path must remain inside the secrets directory."
            ) from exc
        verifiers = read_verifier_document(verifier_path)
        verifiers = [item for item in verifiers if item != verifier]
        document = {"verifiers": list(dict.fromkeys(verifiers))}
        write_private_text(
            verifier_path,
            json.dumps(document, sort_keys=True),
            prefix=".api_tokens.",
        )
        if token_path.exists():
            token_path.unlink()
        registry.pop(name)
        write_registry(registry_path, registry)
        print(f"Revoked API credential for {name}.")
        print("Restart the API to apply the verifier removal.")
        return 0
    if not args.replace and (verifier_path.exists() or streamlit_path.exists()):
        raise PermissionError(
            "API credentials already exist; use --replace to generate a new pair."
        )

    read_verifier_document(verifier_path)
    streamlit_token = generate_token()
    streamlit_verifier = token_verifier(streamlit_token)
    write_restricted_token_file(streamlit_path, streamlit_token)
    named_registry = {name: entry for name, entry in registry.items() if name != "streamlit"}
    verifiers = []
    for entry in named_registry.values():
        if isinstance(entry, str):
            verifiers.append(entry)
        elif isinstance(entry, dict) and isinstance(entry.get("verifier"), str):
            verifiers.append(entry["verifier"])
    verifiers.append(streamlit_verifier)
    verifiers = list(dict.fromkeys(verifiers))
    write_private_text(
        verifier_path,
        json.dumps({"verifiers": verifiers}, sort_keys=True),
        prefix=".api_tokens.",
    )
    registry = dict(named_registry)
    registry["streamlit"] = {
        "token_file": "streamlit_api_token",
        "verifier": streamlit_verifier,
    }
    write_registry(registry_path, registry)
    print(
        "Generated restricted Streamlit API credentials:\n"
        f"  verifier={verifier_path}\n"
        f"  streamlit={streamlit_path}"
    )
    print(
        "Restart the API and Streamlit containers after rotating credentials "
        "so both load the same verifier and client token."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
