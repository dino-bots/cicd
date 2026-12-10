"""Đọc và kiểm tệp khai báo deploy/dinomini.toml của một bot."""
from __future__ import annotations

import argparse
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

MODES = ("git", "rsync")
TOP_KEYS = {"name", "path", "mode", "python", "ci_os", "install", "install_when", "process"}
PROCESS_KEYS = {"name", "enable", "health", "cmd"}
PROCESS_NAME = re.compile(r"[A-Za-z][A-Za-z0-9._-]*")
# Chỉ máy GitHub-hosted: nhãn tự host (self-hosted, dinomini, macOS…) sẽ chạy code PR trên production.
CI_OS = re.compile(r"(ubuntu|macos)-(latest|\d+(\.\d+)?)")
HEALTH_PREFIXES = ("http://127.0.0.1:", "http://127.0.0.1/", "http://localhost:", "http://localhost/")


class ManifestError(Exception):
    pass


@dataclass(frozen=True)
class Process:
    name: str
    enable: bool = False
    health: Optional[str] = None
    cmd: Optional[str] = None


@dataclass(frozen=True)
class Manifest:
    name: str
    path: Path
    mode: str
    python: str
    ci_os: str
    install: Optional[str]
    processes: tuple[Process, ...]
    # Mẫu fnmatch so với đường dẫn trong repo ("web/*" khớp mọi tệp dưới web/). Rỗng = mặc định requirements*.txt.
    install_when: tuple[str, ...] = ()


def _str(data: dict, key: str, where: str, required: bool = False) -> Optional[str]:
    value = data.get(key)
    if value is None:
        if required:
            raise ManifestError(f"{where}: thiếu '{key}'")
        return None
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"{where}: '{key}' phải là chuỗi không rỗng")
    return value


def _process(raw: object, index: int) -> Process:
    where = f"process[{index}]"
    if not isinstance(raw, dict):
        raise ManifestError(f"{where}: phải là bảng")
    unknown = set(raw) - PROCESS_KEYS
    if unknown:
        raise ManifestError(f"{where}: khóa lạ {sorted(unknown)}")
    name = _str(raw, "name", where, required=True)
    if name == "all" or not PROCESS_NAME.fullmatch(name):
        raise ManifestError(f"{where}: tên pm2 '{name}' không hợp lệ (chữ cái đầu, rồi chữ/số/._-; không 'all')")
    enable = raw.get("enable", False)
    if not isinstance(enable, bool):
        raise ManifestError(f"{where}: 'enable' phải là true/false")
    health = _str(raw, "health", where)
    if health is not None and not health.startswith(HEALTH_PREFIXES):
        raise ManifestError(f"{where}: 'health' chỉ được trỏ tới 127.0.0.1 hoặc localhost")
    return Process(name=name, enable=enable, health=health, cmd=_str(raw, "cmd", where))


def load_manifest(file: Path, home: Optional[Path] = None) -> Manifest:
    home = Path.home() if home is None else Path(home)
    try:
        data = tomllib.loads(Path(file).read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ManifestError(f"không đọc được {file}: {e}") from e
    unknown = set(data) - TOP_KEYS
    if unknown:
        raise ManifestError(f"khóa lạ {sorted(unknown)}")
    name = _str(data, "name", "gốc", required=True)
    raw_path = _str(data, "path", "gốc", required=True)
    if raw_path.startswith("~/"):
        path = home / raw_path[2:]
    else:
        path = Path(raw_path)
    path = path.resolve()
    bots = (home / "bots").resolve()
    if bots not in path.parents:
        raise ManifestError(f"'path' phải nằm trong {bots}")
    mode = data.get("mode", "git")
    if mode not in MODES:
        raise ManifestError(f"'mode' phải là một trong {MODES}")
    raw_procs = data.get("process", [])
    if not isinstance(raw_procs, list):
        raise ManifestError("'process' phải là danh sách [[process]]")
    processes = tuple(_process(p, i) for i, p in enumerate(raw_procs))
    names = [p.name for p in processes]
    if len(set(names)) != len(names):
        raise ManifestError("tên process bị trùng")
    ci_os = _str(data, "ci_os", "gốc") or "ubuntu-latest"
    if not CI_OS.fullmatch(ci_os):
        raise ManifestError(f"'ci_os' = '{ci_os}' không phải máy GitHub-hosted (vd ubuntu-latest, macos-15)")
    install = _str(data, "install", "gốc")
    install_when = data.get("install_when")
    if install_when is not None:
        if install is None:
            raise ManifestError("'install_when' cần có 'install'")
        if (not isinstance(install_when, list) or not install_when
                or not all(isinstance(x, str) and x.strip() for x in install_when)):
            raise ManifestError("'install_when' phải là danh sách mẫu đường dẫn không rỗng")
        for pat in install_when:
            if pat != pat.strip() or pat.startswith(("/", "./")) or pat.endswith("/"):
                raise ManifestError(f"'install_when': mẫu '{pat}' không bao giờ khớp — dùng đường dẫn trong repo, "
                                    "vd 'web/*' (không '/' hay './' đầu, không '/' cuối, không khoảng trắng thừa)")
    return Manifest(
        name=name,
        path=path,
        mode=mode,
        python=_str(data, "python", "gốc") or "3.11",
        ci_os=ci_os,
        install=install,
        processes=processes,
        install_when=tuple(install_when or ()),
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m cicd.manifest")
    parser.add_argument("file")
    parser.add_argument("--github-output")
    args = parser.parse_args(argv)
    try:
        m = load_manifest(Path(args.file))
    except ManifestError as e:
        print(f"Tệp khai báo lỗi: {e}", file=sys.stderr)
        return 1
    lines = f"python={m.python}\nci_os={m.ci_os}\n"
    if args.github_output:
        with open(args.github_output, "a") as fh:
            fh.write(lines)
    else:
        sys.stdout.write(lines)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
