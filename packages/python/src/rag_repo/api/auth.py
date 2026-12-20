"""Local bearer-token verification and restricted credential-file helpers."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import hmac
import json
import os
import re
import stat
import subprocess
import tempfile
from functools import lru_cache
from hashlib import pbkdf2_hmac
from pathlib import Path
from secrets import token_bytes, token_urlsafe

_VERIFIER_ITERATIONS = 600_000
_VERIFIER_PATTERN = re.compile(r"pbkdf2_sha256\$600000\$[0-9a-f]{32}\$[0-9a-f]{64}")
_LEGACY_VERIFIER_PATTERN = re.compile(r"[0-9a-f]{64}")


def generate_token() -> str:
    return token_urlsafe(32)


def token_verifier(token: str) -> str:
    """Create a versioned, per-token salted PBKDF2-HMAC-SHA256 verifier."""
    salt = token_bytes(16)
    digest = pbkdf2_hmac("sha256", token.encode("utf-8"), salt, _VERIFIER_ITERATIONS).hex()
    return f"pbkdf2_sha256${_VERIFIER_ITERATIONS}${salt.hex()}${digest}"


def is_valid_verifier(verifier: str) -> bool:
    """Return whether a stored verifier uses the supported exact format."""
    return isinstance(verifier, str) and _VERIFIER_PATTERN.fullmatch(verifier) is not None


def verify_token(token: str, verifier: str) -> bool:
    """Verify a token using a constant-time comparison of derived digests."""
    if not isinstance(token, str) or not is_valid_verifier(verifier):
        return False
    _, _, salt_hex, expected_digest = verifier.split("$")
    actual_digest = pbkdf2_hmac(
        "sha256", token.encode("utf-8"), bytes.fromhex(salt_hex), _VERIFIER_ITERATIONS
    ).hex()
    return hmac.compare_digest(actual_digest, expected_digest)


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key.")
        result[key] = value
    return result


def strict_json_loads(text: str):
    def reject_constant(value: str):
        raise ValueError(f"Invalid JSON constant: {value}")

    def parse_finite_float(value: str) -> float:
        import math

        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("Non-finite JSON number.")
        return parsed

    try:
        return json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=reject_constant,
            parse_float=parse_finite_float,
        )
    except RecursionError as exc:
        raise ValueError("JSON nesting is too deep.") from exc


def _container_secret_mount(path: Path) -> bool:
    """Validate a runtime-provisioned Compose secret mount without trusting host files."""
    if os.environ.get("RAG_API_CONTAINER_SECRETS") != "1":
        return False
    path = Path(path)
    try:
        path.relative_to(Path("/run/secrets"))
    except ValueError:
        return False
    if reject_reparse_points is not None:
        try:
            reject_reparse_points(path)
        except PermissionError:
            return False
    if not path.is_file():
        return False
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o022:
        return False
    try:
        mountinfo = Path("/proc/self/mountinfo").read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError):
        return False
    for line in mountinfo.splitlines():
        fields = line.split()
        if len(fields) < 6:
            continue
        mountpoint = fields[4].replace("\\040", " ")
        if mountpoint == "/run/secrets":
            return True
    return False


def reject_reparse_points(path: Path) -> None:
    """Reject symlinks, Windows junctions, and other reparse points in a path."""
    path = Path(path).absolute()
    for candidate in reversed((path, *path.parents)):
        try:
            metadata = candidate.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise PermissionError("Could not verify credential path safety.") from exc
        if stat.S_ISLNK(metadata.st_mode):
            raise PermissionError("Credential paths must not contain symbolic links or junctions.")
        if os.name == "nt":
            reparse_attribute = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            is_junction = getattr(candidate, "is_junction", None)
            attributes = getattr(metadata, "st_file_attributes", 0)
            if attributes & reparse_attribute or (callable(is_junction) and is_junction()):
                raise PermissionError(
                    "Credential paths must not contain symbolic links or junctions."
                )


def _windows_identity() -> str:
    try:
        identity = subprocess.check_output(
            ["whoami"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise PermissionError("Could not identify the Windows credential owner.") from exc
    if not identity:
        raise PermissionError("Could not identify the Windows credential owner.")
    return identity


@lru_cache(maxsize=1)
def _windows_identity_sid() -> str:
    try:
        output = subprocess.check_output(
            ["whoami", "/user", "/fo", "csv", "/nh"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PermissionError("Could not identify the Windows credential owner.") from exc
    matches = re.findall(r"\bS-\d-\d+(?:-\d+)+\b", output)
    if len(matches) != 1:
        raise PermissionError("Could not identify the Windows credential owner.")
    return matches[0].upper()


def _windows_owner_sid(path: Path) -> str:
    try:
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        get_security = advapi.GetNamedSecurityInfoW
        get_security.argtypes = [
            ctypes.wintypes.LPWSTR,
            ctypes.wintypes.DWORD,
            ctypes.wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        get_security.restype = ctypes.wintypes.DWORD
        convert_sid = advapi.ConvertSidToStringSidW
        convert_sid.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.wintypes.LPWSTR)]
        convert_sid.restype = ctypes.wintypes.BOOL
        local_free = kernel.LocalFree
        local_free.argtypes = [ctypes.c_void_p]
        local_free.restype = ctypes.c_void_p
    except (AttributeError, OSError) as exc:
        raise PermissionError("Could not inspect the Windows credential owner.") from exc

    owner_sid = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    sid_text = ctypes.wintypes.LPWSTR()
    try:
        status = get_security(
            str(path),
            1,  # SE_FILE_OBJECT
            0x1,  # OWNER_SECURITY_INFORMATION
            ctypes.byref(owner_sid),
            None,
            None,
            None,
            ctypes.byref(descriptor),
        )
        if status != 0 or not owner_sid.value:
            raise PermissionError("Could not inspect the Windows credential owner.")
        if not convert_sid(owner_sid, ctypes.byref(sid_text)):
            raise PermissionError("Could not inspect the Windows credential owner.")
        return sid_text.value.upper()
    finally:
        if sid_text:
            local_free(ctypes.cast(sid_text, ctypes.c_void_p))
        if descriptor.value:
            local_free(descriptor)


def _verify_owner(path: Path) -> None:
    metadata = path.stat()
    if os.name == "posix":
        if metadata.st_uid != os.geteuid():
            raise PermissionError("Credential paths must be owned by the current user.")
    elif os.name == "nt":
        if _windows_owner_sid(path) != _windows_identity_sid():
            raise PermissionError("Windows credential paths must be owned by the current identity.")
    else:
        raise PermissionError("Credential ownership is unsupported on this platform.")


def _windows_acl_entries(path: Path) -> list[tuple[str, str]]:
    try:
        output = subprocess.check_output(
            ["icacls", str(path)],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PermissionError("Could not inspect the Windows credential ACL.") from exc

    entries = []
    path_text = str(path)
    for line in output.splitlines():
        prefix, separator, rights = line.strip().rpartition(":")
        if not separator or not rights.startswith("("):
            continue
        if prefix.casefold().startswith(path_text.casefold()):
            prefix = prefix[len(path_text) :].strip()
        principal = prefix.strip()
        if principal:
            entries.append((principal, rights))
    return entries


def _verify_windows_acl(path: Path, *, directory: bool) -> None:
    identity = _windows_identity()
    entries = _windows_acl_entries(path)
    if (
        len(entries) != 1
        or entries[0][0].casefold() != identity.casefold()
        or "(I)" in entries[0][1].upper()
        or "(DENY)" in entries[0][1].upper()
    ):
        raise PermissionError("Windows credential ACL must grant access only to the owner.")
    permissions = {
        item.strip().upper()
        for group in re.findall(r"\(([^)]*)\)", entries[0][1])
        for item in group.split(",")
    }
    required = {"OI", "CI", "F"} if directory else {"R", "W"}
    if not required.issubset(permissions):
        raise PermissionError("Windows credential ACL does not grant the required owner access.")


def _normalized_windows_path(path: str) -> str:
    path = path.replace("/", "\\")
    if path.startswith("\\\\?\\UNC\\"):
        path = "\\\\" + path[8:]
    elif path.startswith("\\\\?\\"):
        path = path[4:]
    return path.rstrip("\\").casefold()


def _verify_windows_file_handle(handle, path: Path) -> None:
    """Verify the opened file's owner, DACL, and resolved path through its handle."""
    from ctypes import wintypes

    try:
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        get_security = advapi.GetSecurityInfo
        get_security.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        get_security.restype = wintypes.DWORD
        get_dacl = advapi.GetSecurityDescriptorDacl
        get_dacl.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(wintypes.BOOL),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.BOOL),
        ]
        get_dacl.restype = wintypes.BOOL
        get_acl_info = advapi.GetAclInformation
        get_acl_info.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
        ]
        get_acl_info.restype = wintypes.BOOL
        get_ace = advapi.GetAce
        get_ace.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        get_ace.restype = wintypes.BOOL
        convert_sid = advapi.ConvertSidToStringSidW
        convert_sid.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
        convert_sid.restype = wintypes.BOOL
        local_free = kernel.LocalFree
        local_free.argtypes = [ctypes.c_void_p]
        local_free.restype = ctypes.c_void_p
        final_path_name = kernel.GetFinalPathNameByHandleW
        final_path_name.argtypes = [
            wintypes.HANDLE,
            wintypes.LPWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
        ]
        final_path_name.restype = wintypes.DWORD
    except (AttributeError, OSError) as exc:
        raise PermissionError("Could not inspect the opened Windows credential file.") from exc

    class AclSizeInformation(ctypes.Structure):
        _fields_ = [
            ("AceCount", wintypes.DWORD),
            ("AclBytesInUse", wintypes.DWORD),
            ("AclBytesFree", wintypes.DWORD),
        ]

    owner_sid = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    sid_text = wintypes.LPWSTR()
    try:
        status = get_security(
            handle,
            1,  # SE_FILE_OBJECT
            0x1 | 0x4,  # OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
            ctypes.byref(owner_sid),
            None,
            ctypes.byref(dacl),
            None,
            ctypes.byref(descriptor),
        )
        if status != 0 or not owner_sid.value or not dacl.value:
            raise PermissionError("Could not inspect the opened Windows credential security.")
        if not convert_sid(owner_sid, ctypes.byref(sid_text)):
            raise PermissionError("Could not inspect the opened Windows credential owner.")
        if sid_text.value.upper() != _windows_identity_sid():
            raise PermissionError("Windows credential paths must be owned by the current identity.")
        local_free(ctypes.cast(sid_text, ctypes.c_void_p))
        sid_text = wintypes.LPWSTR()

        dacl_present = wintypes.BOOL()
        dacl_defaulted = wintypes.BOOL()
        checked_dacl = ctypes.c_void_p()
        if not get_dacl(
            descriptor,
            ctypes.byref(dacl_present),
            ctypes.byref(checked_dacl),
            ctypes.byref(dacl_defaulted),
        ):
            raise PermissionError("Could not inspect the opened Windows credential ACL.")
        if not dacl_present.value or not checked_dacl.value:
            raise PermissionError("Windows credential ACL must grant access only to the owner.")
        acl_info = AclSizeInformation()
        if not get_acl_info(
            checked_dacl,
            ctypes.byref(acl_info),
            ctypes.sizeof(acl_info),
            2,  # AclSizeInformation
        ):
            raise PermissionError("Could not inspect the opened Windows credential ACL.")
        if acl_info.AceCount != 1:
            raise PermissionError("Windows credential ACL must grant access only to the owner.")

        ace_pointer = ctypes.c_void_p()
        if not get_ace(checked_dacl, 0, ctypes.byref(ace_pointer)) or not ace_pointer.value:
            raise PermissionError("Could not inspect the opened Windows credential ACL.")
        ace_bytes = ctypes.string_at(ace_pointer, 8)
        ace_type, ace_flags = ace_bytes[0], ace_bytes[1]
        access_mask = int.from_bytes(ace_bytes[4:8], "little")
        if ace_type != 0 or ace_flags & 0x18:  # ACCESS_ALLOWED_ACE; no inherited/inherit-only ACE
            raise PermissionError("Windows credential ACL must grant access only to the owner.")
        ace_sid = ctypes.c_void_p(ace_pointer.value + 8)
        if not convert_sid(ace_sid, ctypes.byref(sid_text)):
            raise PermissionError("Could not inspect the opened Windows credential ACL.")
        if sid_text.value.upper() != _windows_identity_sid():
            raise PermissionError("Windows credential ACL must grant access only to the owner.")
        required_access = 0x120089 | 0x120116  # FILE_GENERIC_READ | FILE_GENERIC_WRITE
        if access_mask & required_access != required_access:
            raise PermissionError("Windows credential ACL does not grant required owner access.")

        buffer = ctypes.create_unicode_buffer(32768)
        length = final_path_name(handle, buffer, len(buffer), 0)
        if length == 0 or length >= len(buffer):
            raise PermissionError("Could not verify the opened Windows credential path.")
        if _normalized_windows_path(buffer.value) != _normalized_windows_path(
            os.path.abspath(path)
        ):
            raise PermissionError(
                "Credential paths must not resolve through symbolic links or junctions."
            )
    except PermissionError:
        raise
    except (OSError, ValueError) as exc:
        raise PermissionError("Could not inspect the opened Windows credential security.") from exc
    finally:
        if sid_text:
            local_free(ctypes.cast(sid_text, ctypes.c_void_p))
        if descriptor.value:
            local_free(descriptor)


def ensure_private_directory(path: Path) -> None:
    """Create or restrict a credential directory and verify its local ACL/mode."""
    path = Path(path)
    reject_reparse_points(path)
    try:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise PermissionError("Could not create the credential directory.") from exc
    reject_reparse_points(path)
    if os.name == "posix":
        path.chmod(0o700)
        if stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise PermissionError("Credential directories must be restricted to the owner.")
        _verify_owner(path)
    elif os.name == "nt":
        identity = _windows_identity()
        try:
            subprocess.run(
                ["icacls", str(path), "/reset"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            subprocess.run(
                [
                    "icacls",
                    str(path),
                    "/inheritance:r",
                    "/grant:r",
                    f"{identity}:(OI)(CI)(F)",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise PermissionError(
                "Could not set a restrictive Windows credential directory ACL."
            ) from exc
        _verify_windows_acl(path, directory=True)
        _verify_owner(path)
    else:
        raise PermissionError("Credential permissions are unsupported on this platform.")
    reject_reparse_points(path)


def secure_private_file(path: Path) -> None:
    """Restrict an existing credential file and verify its local ACL/mode."""
    path = Path(path)
    reject_reparse_points(path)
    if not path.is_file():
        raise PermissionError("Credential files must be regular files.")
    if os.name == "posix":
        path.chmod(0o600)
        if stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise PermissionError("Credential files must be restricted to the owner.")
        _verify_owner(path)
    elif os.name == "nt":
        identity = _windows_identity()
        try:
            subprocess.run(
                ["icacls", str(path), "/reset"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            subprocess.run(
                [
                    "icacls",
                    str(path),
                    "/inheritance:r",
                    "/grant:r",
                    f"{identity}:(R,W)",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise PermissionError("Could not set a restrictive Windows credential ACL.") from exc
        _verify_windows_acl(path, directory=False)
        _verify_owner(path)
    else:
        raise PermissionError("Credential permissions are unsupported on this platform.")
    reject_reparse_points(path)


def validate_private_file(path: Path) -> None:
    """Fail closed unless a credential file has a restrictive local ACL/mode."""
    path = Path(path)
    if _container_secret_mount(path):
        return
    reject_reparse_points(path)
    if not path.is_file():
        raise PermissionError("Credential file is missing or unsafe.")
    if os.name == "posix":
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            raise PermissionError("Credential files must be restricted to the owner.")
        _verify_owner(path)
    elif os.name == "nt":
        _verify_windows_acl(path, directory=False)
        _verify_owner(path)
    else:
        raise PermissionError("Credential permissions are unsupported on this platform.")


def _open_private_descriptor(path: Path) -> int:
    if os.name == "posix":
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            return os.open(path, flags)
        except OSError as exc:
            raise PermissionError("Could not safely open the credential file.") from exc
    if os.name != "nt":
        raise PermissionError("Credential permissions are unsupported on this platform.")

    import msvcrt

    try:
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel.CreateFileW
        create_file.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        create_file.restype = wintypes.HANDLE
        get_file_info = kernel.GetFileInformationByHandleEx
        get_file_info.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        get_file_info.restype = wintypes.BOOL
        close_handle = kernel.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL
    except (AttributeError, OSError) as exc:
        raise PermissionError("Could not safely open the Windows credential file.") from exc

    class FileAttributeTagInfo(ctypes.Structure):
        _fields_ = [
            ("FileAttributes", wintypes.DWORD),
            ("ReparseTag", wintypes.DWORD),
        ]

    handle = create_file(
        str(path.absolute()),
        0x80000000 | 0x20000,  # GENERIC_READ | READ_CONTROL
        0x1,  # FILE_SHARE_READ
        None,
        3,  # OPEN_EXISTING
        0x00200000,  # FILE_FLAG_OPEN_REPARSE_POINT
        None,
    )
    invalid_handle = ctypes.c_void_p(-1).value
    if handle == invalid_handle:
        raise PermissionError("Could not safely open the Windows credential file.")
    try:
        attributes = FileAttributeTagInfo()
        if not get_file_info(handle, 9, ctypes.byref(attributes), ctypes.sizeof(attributes)):
            raise PermissionError("Could not verify the Windows credential file handle.")
        if attributes.FileAttributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            raise PermissionError("Credential paths must not contain symbolic links or junctions.")
        _verify_windows_file_handle(handle, path)
        return msvcrt.open_osfhandle(
            int(handle),
            os.O_RDONLY | getattr(os, "O_BINARY", 0),
        )
    except Exception:
        close_handle(handle)
        raise


def read_private_text(path: Path, *, encoding: str = "ascii") -> str:
    """Read a validated credential through one file descriptor and recheck its path."""
    path = Path(path)
    validate_private_file(path)
    try:
        descriptor = _open_private_descriptor(path)
    except PermissionError:
        raise

    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise PermissionError("Credential files must be regular files.")
        container_mount = _container_secret_mount(path)
        if os.name == "posix" and not container_mount:
            if stat.S_IMODE(opened.st_mode) & 0o077:
                raise PermissionError("Credential files must be restricted to the owner.")
            if opened.st_uid != os.geteuid():
                raise PermissionError("Credential paths must be owned by the current user.")
        with os.fdopen(descriptor, "r", encoding=encoding) as source:
            descriptor = -1
            text = source.read()
        validate_private_file(path)
        current = path.stat()
        if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
            raise PermissionError("Credential file changed while being read.")
        return text
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def write_restricted_token_file(path: Path, token: str) -> None:
    path = Path(path)
    reject_reparse_points(path)
    if path.exists() and not path.is_file():
        raise PermissionError("Credential files must be regular files.")
    ensure_private_directory(path.parent)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="ascii",
            dir=path.parent,
            prefix=f".{path.name}.",
            delete=False,
        ) as temporary:
            temporary_name = temporary.name
            temporary.write(token + "\n")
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


def load_restricted_token_file(path: Path) -> str:
    path = Path(path)
    token = read_private_text(path, encoding="ascii").strip()
    if not token:
        raise PermissionError("Credential file is empty.")
    return token


def write_verifier_file(path: Path, tokens: list[str]) -> None:
    path = Path(path)
    reject_reparse_points(path)
    if path.exists() and not path.is_file():
        raise PermissionError("Credential configuration must be a regular file.")
    ensure_private_directory(path.parent)
    document = {"verifiers": [token_verifier(token) for token in tokens]}
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="ascii",
            dir=path.parent,
            prefix=f".{path.name}.",
            delete=False,
        ) as temporary:
            temporary_name = temporary.name
            temporary.write(json.dumps(document, sort_keys=True))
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


def load_client_verifiers(path: str | None, direct: str | None = None) -> set[str]:
    verifiers: set[str] = set()
    if direct:
        direct_tokens = set()
        for token in (item.strip() for item in direct.split(",")):
            if token:
                # The final Base64 character has two zero padding bits for 32-byte tokens.
                if re.fullmatch(r"[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]", token) is None:
                    raise PermissionError("API credential configuration is invalid.")
                direct_tokens.add(token)
        verifiers.update(token_verifier(token) for token in direct_tokens)
    if path:
        config_path = Path(path)
        validate_private_file(config_path)
        try:
            text = read_private_text(config_path, encoding="ascii")
            document = strict_json_loads(text)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise PermissionError("API credential configuration is invalid.") from exc
        if not isinstance(document, dict) or not isinstance(document.get("verifiers"), list):
            raise PermissionError("API credential configuration is invalid.")
        values = document["verifiers"]
        for value in values:
            if not is_valid_verifier(value):
                if isinstance(value, str) and _LEGACY_VERIFIER_PATTERN.fullmatch(value):
                    raise PermissionError(
                        "Legacy SHA-256 API credentials are unsupported; back up the existing "
                        "credential file and explicitly reprovision credentials in fresh storage "
                        "before restarting the API."
                    )
                raise PermissionError("API credential configuration is invalid.")
            verifiers.add(value)
    return verifiers
