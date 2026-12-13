"""Explicit, constrained synchronization of a public GitHub repository."""

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

_URL = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?\Z")
MAX_REPOSITORIES = 32
_CONFIG = {
    "core.repositoryformatversion": "0",
    "core.filemode": None,
    "core.ignorecase": None,
    "core.symlinks": None,
    "core.bare": "false",
    "core.logallrefupdates": "true",
    "remote.origin.url": None,
    "remote.origin.fetch": "+refs/heads/*:refs/remotes/origin/*",
}


@dataclass(frozen=True)
class Repository:
    """A selectable repository; a managed clone may not yet be available."""

    identity: str
    label: str
    path: Path
    url: str | None = None
    available: bool = True


def _validate_url(url: str) -> str:
    if (
        len(url) > 2048
        or not _URL.fullmatch(url)
        or any(part in (".", "..") for part in url.removeprefix("https://github.com/").split("/"))
    ):
        raise ValueError("Repository URL must be a public GitHub HTTPS repository URL.")
    owner, name = url.removeprefix("https://github.com/").split("/")
    name = name.removesuffix(".git")
    if not name or name in (".", ".."):
        raise ValueError("Repository URL must be a public GitHub HTTPS repository URL.")
    return f"{owner}/{name}".lower()


def _identity(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _safe_directory(path: Path) -> Path:
    path = Path(os.path.abspath(path))
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError("Repository path must not contain a symbolic link.")
    if not path.is_dir():
        raise ValueError("Repository directory must be an existing directory.")
    return path


def configured_urls(single_url: str = "", urls: str = "") -> tuple[str, ...]:
    """Validate mutually exclusive managed configuration, preserving URL spelling."""
    if single_url and urls:
        raise ValueError("Set either REPOSITORY_URL or REPOSITORY_URLS, not both.")
    if not single_url and not urls:
        return ()
    values = (single_url,) if single_url else tuple(part.strip() for part in urls.split(","))
    if len(values) > MAX_REPOSITORIES:
        raise ValueError(f"Configure at most {MAX_REPOSITORIES} repositories.")
    identities = [_validate_url(value) for value in values]
    if len(set(identities)) != len(identities):
        raise ValueError("Repository URLs must be unique.")
    return values


def discover_repositories(
    root: Path, *, single_url: str = "", urls: str = ""
) -> tuple[Repository, ...]:
    """Discover one local root or its immediate Git children, or configured managed clones.

    Managed list mode always uses child directories, even for one URL. Discovery is
    read-only and reports unsynced clones with ``available=False``.
    """
    root = _safe_directory(root)
    configured = configured_urls(single_url, urls)
    if configured:
        result = []
        for url in configured:
            canonical = _validate_url(url)
            path = root if single_url else root / _identity(canonical)
            if path.is_symlink():
                raise ValueError("Repository path must not contain a symbolic link.")
            if path.exists() and not path.is_dir():
                raise ValueError("Managed repository path is not a directory.")
            result.append(
                Repository(
                    identity=_identity(canonical),
                    label=canonical,
                    path=path,
                    url=url,
                    available=(path / ".git").is_dir() and not (path / ".git").is_symlink(),
                )
            )
        return tuple(result)
    if (root / ".git").exists() and not (root / ".git").is_symlink():
        paths = [root]
    else:
        paths = []
        for path in root.iterdir():
            if (
                not path.is_symlink()
                and path.is_dir()
                and (path / ".git").exists()
                and not (path / ".git").is_symlink()
            ):
                paths.append(path)
                if len(paths) > MAX_REPOSITORIES:
                    raise ValueError(f"Discover at most {MAX_REPOSITORIES} repositories.")
        paths.sort(key=lambda item: item.name)
    return tuple(
        Repository(identity=_identity(os.path.normcase(str(path))), label=path.name, path=path)
        for path in paths
    )


def sync_configured_repository(
    root: Path, *, single_url: str = "", urls: str = "", selected_url: str = ""
) -> None:
    """Explicitly sync one configured URL; multi-URL mode requires an exact selection."""
    if not configured_urls(single_url, urls):
        raise ValueError("Configure REPOSITORY_URL or REPOSITORY_URLS before syncing.")
    repositories = discover_repositories(root, single_url=single_url, urls=urls)
    if urls and not selected_url:
        raise ValueError("Select one configured URL with REPOSITORY_SYNC_URL.")
    if selected_url:
        matches = [repo for repo in repositories if repo.url == selected_url]
        if not matches:
            raise ValueError("Selected URL is not configured.")
        selected = matches[0]
    else:
        selected = repositories[0]
    if urls and not selected.path.exists():
        selected.path.mkdir()
    sync_repository(selected.path, selected.url or "")


def _git(directory: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_SYSTEM=os.devnull,
        GIT_ATTR_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_ASKPASS="/bin/false",
        SSH_ASKPASS="/bin/false",
        GIT_ALLOW_PROTOCOL="https",
        GIT_LFS_SKIP_SMUDGE="1",
    )
    command = [
        "git",
        "-c",
        f"core.hooksPath={os.devnull}",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "protocol.file.allow=never",
        "-c",
        "http.followRedirects=false",
        "-c",
        "credential.helper=",
        "-c",
        f"init.templateDir={os.devnull}",
        "-c",
        "submodule.recurse=false",
        *args,
    ]
    result = subprocess.run(command, cwd=directory, env=env, capture_output=True, check=False)
    if check and result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Git {args[0]} failed: {message or 'unknown error'}")
    return result


def _reject_symlinks(root: Path) -> None:
    if root.is_symlink():
        raise ValueError("Repository directory must not be a symbolic link.")
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            if (Path(directory) / name).is_symlink():
                raise ValueError("Repository contains a symbolic link.")


def _validate_config(root: Path, url: str) -> None:
    result = _git(root, "config", "--local", "--no-includes", "--null", "--list")
    seen = set()
    for entry in result.stdout.split(b"\0"):
        if not entry:
            continue
        key, separator, value = entry.decode("utf-8").partition("\n")
        if not separator or key in seen:
            raise ValueError("Repository has unsupported Git configuration.")
        seen.add(key)
        if key.startswith("branch.") and (key.endswith(".remote") or key.endswith(".merge")):
            continue
        if key not in _CONFIG or (_CONFIG[key] is not None and value != _CONFIG[key]):
            raise ValueError("Repository has unsupported Git configuration.")
        if key == "remote.origin.url" and value != url:
            raise ValueError("Repository origin does not match REPOSITORY_URL.")
    if "remote.origin.url" not in seen:
        raise ValueError("Repository has no origin URL.")


def _validate_tree(root: Path, revision: str) -> None:
    result = _git(root, "ls-tree", "-r", "-z", revision)
    for item in result.stdout.split(b"\0"):
        if item and item.split(b" ", 1)[0] in (b"120000", b"160000"):
            raise ValueError("Repository tree contains a symbolic link or submodule.")


def sync_repository(root: Path, url: str) -> None:
    """Clone once or fast-forward a clean managed clone; never discard local changes."""
    _validate_url(url)
    root = _safe_directory(root)
    _reject_symlinks(root)
    if not any(root.iterdir()):
        _git(root.parent, "clone", "--no-checkout", "--no-recurse-submodules", "--", url, str(root))
        _reject_symlinks(root)
        _validate_config(root, url)
        _validate_tree(root, "HEAD")
        _git(root, "checkout", "--detach", "HEAD")
        _reject_symlinks(root)
        return
    if not (root / ".git").is_dir():
        raise ValueError("Repository volume is not an empty directory or managed Git clone.")
    _validate_config(root, url)
    if _git(root, "status", "--porcelain", "--untracked-files=all", "--ignored").stdout:
        raise ValueError("Repository has local changes or untracked files; refusing to update.")
    _validate_tree(root, "HEAD")
    _git(root, "fetch", "--no-tags", "--no-recurse-submodules", "origin", "HEAD")
    _validate_tree(root, "FETCH_HEAD")
    ancestor = _git(root, "merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD", check=False)
    if ancestor.returncode == 1:
        raise ValueError("Repository update is not a fast-forward.")
    if ancestor.returncode:
        raise RuntimeError("Git could not check whether the update is a fast-forward.")
    _git(root, "merge", "--ff-only", "--no-overwrite-ignore", "FETCH_HEAD")
    _reject_symlinks(root)


def main() -> int:
    try:
        if len(sys.argv) != 2:
            raise ValueError("Usage: python -m repo_rag.repository REPOSITORY_DIRECTORY")
        sync_configured_repository(
            Path(sys.argv[1]),
            single_url=os.environ.get("REPOSITORY_URL", ""),
            urls=os.environ.get("REPOSITORY_URLS", ""),
            selected_url=os.environ.get("REPOSITORY_SYNC_URL", ""),
        )
    except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
        print(f"Repository sync failed: {exc}", file=sys.stderr)
        return 1
    print("Repository sync complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
