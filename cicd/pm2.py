"""Bọc pm2. Output của pm2 (jlist/describe) chứa secret: không bao giờ in, log hay đưa vào exception."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from cicd.manifest import Process


class Pm2Error(Exception):
    pass


CI_ENV_PREFIXES = ("GITHUB_", "RUNNER_", "ACTIONS_")
CI_ENV_NAMES = {"INFRA_READ_TOKEN", "CI"}


def _clean_env() -> dict[str, str]:
    """Môi trường cho pm2: bỏ biến của GitHub Actions để không lọt vào tiến trình bot."""
    return {k: v for k, v in os.environ.items()
            if not k.startswith(CI_ENV_PREFIXES) and k not in CI_ENV_NAMES}


class Pm2:
    def __init__(self, bin: str = "pm2", timeout: float = 120):
        self.bin = bin
        self.timeout = timeout

    def _run(self, *args: str) -> str:
        try:
            r = subprocess.run([self.bin, *args], capture_output=True, text=True,
                               env=_clean_env(), timeout=self.timeout)
        except subprocess.TimeoutExpired:
            raise Pm2Error(f"pm2 {args[0]} quá {self.timeout:g} giây") from None
        except OSError as e:
            raise Pm2Error(f"không chạy được pm2 {args[0]}: {e.strerror}") from None
        if r.returncode != 0:
            raise Pm2Error(f"pm2 {args[0]} thất bại (mã {r.returncode})")
        return r.stdout

    def statuses(self) -> dict[str, dict]:
        raw = self._run("jlist")
        try:
            items = json.loads(raw)
            return {
                str(p["name"]): {"status": str(p["pm2_env"]["status"]),
                                 "restarts": int(p["pm2_env"].get("restart_time", 0))}
                for p in items
            }
        except (ValueError, KeyError, TypeError):
            raise Pm2Error("pm2 jlist trả về dữ liệu không đọc được") from None

    def restart(self, name: str) -> None:
        # Không --update-env: giữ nguyên môi trường đã đăng ký của bot (bot cũ được khởi động tay).
        self._run("restart", name)

    def start_existing(self, name: str) -> None:
        self._run("start", name)

    def start_cmd(self, name: str, cmd: str, cwd: Path) -> None:
        self._run("start", "bash", "--name", name, "--cwd", str(cwd), "--", "-c", cmd)

    def stop(self, name: str) -> None:
        self._run("stop", name)

    def save(self) -> None:
        self._run("save")


def plan_actions(processes: tuple[Process, ...], statuses: dict[str, dict]) -> dict[str, list[str]]:
    """online → restart; không online + enable → start; còn lại → skip (không bao giờ tự bật)."""
    plan: dict[str, list[str]] = {"restart": [], "start": [], "skip": []}
    for p in processes:
        current = statuses.get(p.name)
        if current is not None and current["status"] == "online":
            plan["restart"].append(p.name)
        elif p.enable:
            if current is None and not p.cmd:
                raise ValueError(f"{p.name}: không có trong pm2 và thiếu 'cmd' để bật")
            plan["start"].append(p.name)
        else:
            plan["skip"].append(p.name)
    return plan


def main(argv: list[str]) -> int:
    if not argv or argv[0] != "status":
        print("dùng: python -m cicd.pm2 status <tên>...", file=sys.stderr)
        return 2
    try:
        statuses = Pm2(bin=os.environ.get("PM2_BIN", "pm2")).statuses()
    except Pm2Error as e:
        print(e, file=sys.stderr)
        return 1
    for name in argv[1:]:
        s = statuses.get(name)
        print(f"{name} {s['status']} {s['restarts']}" if s else f"{name} missing -")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
