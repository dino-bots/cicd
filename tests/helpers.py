"""Tiện ích dùng chung cho test: repo git tạm."""
from __future__ import annotations

import subprocess
from pathlib import Path

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1", "HOME": "/nonexistent",
}


def git(repo: Path, *args: str) -> str:
    import os
    env = {**os.environ, **GIT_ENV}
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, env=env).stdout.strip()


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    return path


def commit(repo: Path, files: dict[str, str], msg: str = "c") -> str:
    for name, content in files.items():
        f = repo / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content)
        git(repo, "add", "-f", name)
    git(repo, "commit", "-q", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


FAKES = Path(__file__).parent / "fakes"
SECRET = "SECRET-TOKEN-XYZ"


class FakePm2:
    """Dựng pm2 giả: biến môi trường trỏ tới tệp trạng thái/nhật ký trong thư mục tạm."""

    def __init__(self, tmp: Path, state: dict):
        import json
        import os
        self.state_file = tmp / "pm2-state.json"
        self.calls_file = tmp / "pm2-calls.jsonl"
        self.state_file.write_text(json.dumps(state))
        self.calls_file.write_text("")
        self.bin = str(FAKES / "pm2")
        self._old = {k: os.environ.get(k) for k in ("FAKE_PM2_STATE", "FAKE_PM2_CALLS")}
        os.environ["FAKE_PM2_STATE"] = str(self.state_file)
        os.environ["FAKE_PM2_CALLS"] = str(self.calls_file)

    def restore(self):
        import os
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def state(self) -> dict:
        import json
        return json.loads(self.state_file.read_text())

    def set(self, name: str, **fields):
        import json
        s = self.state()
        s[name].update(fields)
        self.state_file.write_text(json.dumps(s))

    def calls(self) -> list[list[str]]:
        import json
        return [json.loads(line) for line in self.calls_file.read_text().splitlines()]

    def env_names(self) -> list[list[str]]:
        import json
        f = Path(str(self.calls_file) + ".env")
        return [json.loads(line) for line in f.read_text().splitlines()] if f.exists() else []

    def mutating_calls(self) -> list[list[str]]:
        return [c for c in self.calls() if c and c[0] != "jlist"]


def proc(name, status="online", restarts=0):
    return {name: {"status": status, "restarts": restarts, "cwd": "/"}}


def make_repo(tmp: Path) -> tuple[Path, Path]:
    """origin (giống workspace của runner) và prod (giống ~/bots/<bot>, là clone của origin)."""
    origin = init_repo(tmp / "origin")
    commit(origin, {"app.py": "print('v1')\n", ".gitignore": ".env\n", "requirements.txt": "a==1\n"}, "v1")
    prod = tmp / "prod"
    subprocess.run(["git", "clone", "-q", str(origin), str(prod)], check=True, capture_output=True)
    return origin, prod


def health_server(codes: list[int]):
    """Server HTTP ở 127.0.0.1:<cổng ngẫu nhiên>; mỗi request trả mã kế tiếp trong `codes` (mã cuối lặp lại)."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    remaining = list(codes)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            code = remaining.pop(0) if len(remaining) > 1 else remaining[0]
            self.send_response(code)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def stop():
        server.shutdown()
        server.server_close()

    return f"http://127.0.0.1:{server.server_address[1]}/health", stop
