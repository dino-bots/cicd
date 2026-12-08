"""CI: chặn tệp riêng tư/runtime bị commit vào repo bot."""
from __future__ import annotations

import subprocess
import sys
from pathlib import PurePosixPath

PRIVATE_DIRS = {".local", ".secrets", "venv", ".venv"}
PRIVATE_NAMES = {".env"}
PRIVATE_SUFFIXES = (".session", ".db", ".sqlite3", ".tar.gz")


def _is_private(path: str) -> bool:
    p = PurePosixPath(path)
    if any(part in PRIVATE_DIRS for part in p.parts[:-1]):
        return True
    if p.name.startswith(".env.") and p.name != ".env.example":
        return True
    return p.name in PRIVATE_NAMES or p.name.endswith(PRIVATE_SUFFIXES)


def find_private(paths: list[str]) -> list[str]:
    return [p for p in paths if _is_private(p)]


def main(argv: list[str]) -> int:
    repo = argv[0] if argv else "."
    files = subprocess.run(["git", "-C", repo, "ls-files"], check=True,
                           capture_output=True, text=True).stdout.splitlines()
    bad = find_private(files)
    for f in bad:
        print(f"Tệp riêng tư/runtime không được nằm trong repo: {f}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
