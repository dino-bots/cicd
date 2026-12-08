"""Kiểm tiến trình sau restart: vẫn online, không tự restart thêm, URL health trả 200."""
from __future__ import annotations

import time
import urllib.error
import urllib.request

from cicd.manifest import Process
from cicd.pm2 import Pm2


def _url_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def check(pm2: Pm2, processes: list[Process], baseline: dict[str, int],
          settle: float = 20, attempts: int = 5, interval: float = 3) -> list[str]:
    if not processes:
        return []
    time.sleep(settle)
    errors: list[str] = []
    for p in processes:
        if p.health:
            for i in range(attempts):
                if _url_ok(p.health):
                    break
                if i < attempts - 1:
                    time.sleep(interval)
            else:
                errors.append(f"{p.name}: {p.health} không trả 200 sau {attempts} lần")
    statuses = pm2.statuses()
    for p in processes:
        s = statuses.get(p.name)
        if s is None or s["status"] != "online":
            errors.append(f"{p.name}: không online ({s['status'] if s else 'không có trong pm2'})")
        elif s["restarts"] > baseline.get(p.name, s["restarts"]):
            errors.append(f"{p.name}: tự restart thêm {s['restarts'] - baseline[p.name]} lần (crash)")
    return errors
