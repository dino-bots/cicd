"""Thao tác git trên thư mục bot ở dinomini. Chỉ fast-forward: không bao giờ đụng tệp không theo dõi."""
from __future__ import annotations

import subprocess
from pathlib import Path


class GitError(Exception):
    pass


def _git(path: Path, *args: str, strip: bool = True) -> str:
    r = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise GitError(f"git {args[0]} thất bại: {r.stderr.strip()}")
    return r.stdout.strip() if strip else r.stdout


def is_repo(path: Path) -> bool:
    if not Path(path).is_dir():
        return False
    try:
        return Path(_git(path, "rev-parse", "--show-toplevel")).resolve() == Path(path).resolve()
    except GitError:
        return False


def head(path: Path) -> str:
    return _git(path, "rev-parse", "HEAD")


def tracked_changes(path: Path) -> list[str]:
    out = _git(path, "status", "--porcelain", "--untracked-files=no", strip=False)
    return [line[3:] for line in out.splitlines() if line.strip()]


def fetch(path: Path, source: Path, sha: str) -> None:
    _git(path, "fetch", "--quiet", str(source), sha)
    fetched = _git(path, "rev-parse", "FETCH_HEAD")
    if fetched != sha:
        raise GitError(f"FETCH_HEAD {fetched} khác commit cần deploy {sha}")


def fast_forward(path: Path, source: Path, sha: str) -> None:
    """--no-overwrite-ignore: không đè cả tệp bị .gitignore (.env, data/, session…) nếu commit mới có tệp trùng tên."""
    fetch(path, source, sha)
    _git(path, "merge", "--ff-only", "--no-overwrite-ignore", "--quiet", sha)


def is_ancestor(path: Path, older: str, newer: str) -> bool:
    r = subprocess.run(["git", "-C", str(path), "merge-base", "--is-ancestor", older, newer],
                       capture_output=True, text=True)
    return r.returncode == 0


def _diff_names(path: Path, old: str, new: str, *extra: str) -> list[str]:
    # -z: tên không bị git đặt trong ngoặc kép/escape (tiếng Việt, dấu "); --no-renames: đổi tên liệt kê cả đường cũ.
    out = _git(path, "diff", "--name-only", "-z", "--no-renames", *extra, old, new, strip=False)
    return [f for f in out.split("\0") if f]


def deleted_files(path: Path, old: str, new: str) -> list[str]:
    return _diff_names(path, old, new, "--diff-filter=D")


def is_ignored(path: Path, file: str) -> bool:
    r = subprocess.run(["git", "-C", str(path), "check-ignore", "-q", "--no-index", file],
                       capture_output=True, text=True)
    return r.returncode == 0


def changed_files(path: Path, old: str, new: str) -> list[str]:
    return _diff_names(path, old, new)


def reset_keep(path: Path, sha: str) -> None:
    _git(path, "reset", "--keep", "--quiet", sha)
