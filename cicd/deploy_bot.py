"""Điều phối deploy một bot trên dinomini (chạy trong job self-hosted, sau khi CI xanh)."""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import Optional

from cicd import gitops, health
from cicd.gitops import GitError
from cicd.manifest import Manifest, ManifestError, load_manifest
from cicd.pm2 import Pm2, Pm2Error, _clean_env, plan_actions

OK_OUTCOMES = ("deployed", "noop")


@dataclass
class DeployResult:
    bot: str
    old: Optional[str]
    new: Optional[str]
    outcome: str  # deployed | noop | aborted | rolled_back | rollback_failed | failed
    restarted: list[str] = field(default_factory=list)
    started: list[str] = field(default_factory=list)
    detail: str = ""


class StepError(Exception):
    pass


class Interrupted(Exception):
    """Job bị hủy/hết giờ (SIGTERM): vẫn quay về trạng thái cũ nếu kịp."""


def install_signal_handlers() -> None:
    def handler(signum, frame):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # đang quay về thì không ngắt lần nữa
        raise Interrupted(f"nhận tín hiệu {signal.Signals(signum).name}")
    signal.signal(signal.SIGTERM, handler)


def _marker(path: Path) -> Path:
    """Đánh dấu 'đang deploy dở', chứa commit chạy ổn trước đó. Còn tồn tại = lần trước bị ngắt giữa chừng."""
    return path / ".git" / "dinomini-deploy-pending"


def _install_needed(m: Manifest, files: list[str]) -> bool:
    if not m.install:
        return False
    if m.install_when:
        return any(fnmatch(f, pat) for f in files for pat in m.install_when)
    return any(fnmatch(PurePosixPath(f).name, "requirements*.txt") for f in files)


def _install(m: Manifest) -> None:
    print(f"[{m.name}] cài thư viện: {m.install}", flush=True)
    r = subprocess.run(["bash", "-c", m.install], cwd=m.path)
    if r.returncode != 0:
        raise StepError(f"lệnh cài thư viện thất bại (mã {r.returncode})")


def deploy_git(m: Manifest, workspace: Path, sha: str, pm2: Pm2,
               health_opts: Optional[dict] = None) -> DeployResult:
    opts = health_opts or {}
    if not gitops.is_repo(m.path):
        return DeployResult(m.name, None, sha, "aborted", detail=f"{m.path} không phải repo git")
    marker = _marker(m.path)
    current: Optional[str] = None
    try:
        current = gitops.head(m.path)
        changes = gitops.tracked_changes(m.path)
        if changes:
            return DeployResult(m.name, current, sha, "aborted",
                                detail="có sửa tay trên production, không ghi đè: " + ", ".join(changes))
        pending = marker.exists()
        prev = marker.read_text().strip() if pending else current
        if not pending and current == sha:
            return DeployResult(m.name, prev, sha, "noop", detail="commit này đã được deploy")
        gitops.fetch(m.path, workspace, sha)
        if current != sha and gitops.is_ancestor(m.path, sha, current):
            if pending:
                return DeployResult(m.name, prev, sha, "aborted",
                                    detail=f"đang dở deploy {current[:7]}, {sha[:7]} cũ hơn: cần xử lý tay")
            return DeployResult(m.name, prev, sha, "noop",
                                detail=f"production đã ở commit mới hơn ({current[:7]})")
        before = pm2.statuses()
        plan = plan_actions(m.processes, before)
    except (Pm2Error, GitError, ValueError) as e:
        return DeployResult(m.name, current, sha, "aborted", detail=str(e))

    # Tệp commit mới xóa khỏi git nhưng vẫn cần ở máy (bị .gitignore sau merge): sao lưu để giữ lại.
    try:
        kept = {f: (m.path / f).read_bytes() for f in gitops.deleted_files(m.path, current, sha)
                if (m.path / f).is_file()}
    except (GitError, OSError) as e:
        return DeployResult(m.name, prev, sha, "aborted", detail=str(e))
    if not pending:
        marker.write_text(prev)
    try:
        gitops.fast_forward(m.path, workspace, sha)
        if gitops.head(m.path) != sha:
            raise GitError(f"sau khi cập nhật, HEAD khác {sha[:7]}")
    except GitError as e:
        if not pending:
            marker.unlink(missing_ok=True)
        return DeployResult(m.name, prev, sha, "aborted", detail=str(e))
    for f, data in kept.items():
        if gitops.is_ignored(m.path, f) and not (m.path / f).exists():
            (m.path / f).parent.mkdir(parents=True, exist_ok=True)
            (m.path / f).write_bytes(data)
    print(f"[{m.name}] code {prev[:7]} → {sha[:7]}; restart={plan['restart']} start={plan['start']} "
          f"bỏ qua={plan['skip']}", flush=True)

    result = DeployResult(m.name, prev, sha, "deployed")
    by_name = {p.name: p for p in m.processes}
    try:
        if _install_needed(m, gitops.changed_files(m.path, prev, sha)):
            _install(m)
        for name in plan["restart"]:
            # đọc lại ngay trước khi restart: tiến trình bị tắt tay trong lúc deploy thì để yên
            if pm2.statuses().get(name, {}).get("status") != "online":
                print(f"[{m.name}] {name} không còn online, bỏ qua", flush=True)
                continue
            pm2.restart(name)
            result.restarted.append(name)
        for name in plan["start"]:
            if name in before:
                pm2.start_existing(name)
            else:
                pm2.start_cmd(name, by_name[name].cmd, m.path)
            result.started.append(name)
        touched = [by_name[n] for n in result.restarted + result.started]
        now = pm2.statuses()
        baseline = {p.name: now[p.name]["restarts"] for p in touched if p.name in now}
        errors = health.check(pm2, touched, baseline, **opts)
        if errors:
            raise StepError("; ".join(errors))
        if result.started:
            pm2.save()
        marker.unlink(missing_ok=True)
        return result
    except (StepError, Pm2Error, GitError, OSError, Interrupted, KeyboardInterrupt) as e:
        return _rollback(m, pm2, prev, result, marker,
                         f"lỗi sau khi cập nhật code: {e}")


def _rollback(m: Manifest, pm2: Pm2, prev: str, result: DeployResult,
              marker: Path, reason: str) -> DeployResult:
    print(f"[{m.name}] {reason} → quay về {prev[:7]}", file=sys.stderr, flush=True)
    try:
        changed = gitops.changed_files(m.path, prev, gitops.head(m.path))
        gitops.reset_keep(m.path, prev)
        if _install_needed(m, changed):
            _install(m)
        for name in result.restarted:  # chỉ tiến trình đã thật sự restart với code mới
            pm2.restart(name)
        for name in result.started:
            pm2.stop(name)
    except (StepError, Pm2Error, GitError, OSError, Interrupted, KeyboardInterrupt) as e:
        result.outcome = "rollback_failed"
        result.detail = f"{reason}; quay về cũng lỗi: {e}"
        return result
    marker.unlink(missing_ok=True)
    result.outcome = "rolled_back"
    result.detail = reason
    return result


def deploy_rsync(m: Manifest, workspace: Path) -> DeployResult:
    script = workspace / "deploy" / "deploy_dinomini.sh"
    # Bỏ biến của runner: script có thể gọi `pm2 restart --update-env`.
    r = subprocess.run([str(script)], cwd=workspace, env=_clean_env())
    outcome = "deployed" if r.returncode == 0 else "failed"
    return DeployResult(m.name, None, None, outcome, detail=f"{script.name} mã {r.returncode}")


def append_log(log: Path, r: DeployResult) -> None:
    entry = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **asdict(r)}
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m cicd.deploy_bot")
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--log", default=str(Path.home() / "bots" / ".deploy-log.jsonl"))
    ap.add_argument("--settle", type=float, default=20)
    ap.add_argument("--attempts", type=int, default=5)
    ap.add_argument("--interval", type=float, default=3)
    args = ap.parse_args(argv)
    try:
        m = load_manifest(Path(args.manifest))
    except ManifestError as e:
        print(f"Tệp khai báo lỗi: {e}", file=sys.stderr)
        return 1
    workspace = Path(args.workspace)
    install_signal_handlers()
    if not gitops.is_ancestor(workspace, args.sha, "refs/remotes/origin/main"):
        r = DeployResult(m.name, None, args.sha, "aborted",
                         detail="commit không nằm trên origin/main: chỉ deploy code đã merge")
    elif m.mode == "rsync":
        r = deploy_rsync(m, workspace)
    else:
        pm2 = Pm2(bin=os.environ.get("PM2_BIN", "pm2"))
        r = deploy_git(m, workspace, args.sha, pm2,
                       {"settle": args.settle, "attempts": args.attempts, "interval": args.interval})
    append_log(Path(args.log), r)
    stream = sys.stdout if r.outcome in OK_OUTCOMES else sys.stderr
    print(f"[{m.name}] {r.outcome}: {r.detail or 'ok'} (restart={r.restarted} start={r.started})",
          file=stream, flush=True)
    return 0 if r.outcome in OK_OUTCOMES else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
