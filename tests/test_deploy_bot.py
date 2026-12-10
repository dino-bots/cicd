import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from cicd import gitops
from cicd.deploy_bot import deploy_git, main
from cicd.manifest import Manifest, Process
from cicd.pm2 import Pm2
from tests.helpers import SECRET, FakePm2, commit, health_server, make_repo, proc

FAST = {"settle": 0, "attempts": 2, "interval": 0.01}


class DeployGitTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.origin, self.prod = make_repo(self.tmp)
        self.prev = gitops.head(self.prod)

    def pm2(self, state):
        self.fake = FakePm2(self.tmp, state)
        self.addCleanup(self.fake.restore)
        return Pm2(bin=self.fake.bin)

    def manifest(self, *processes, install=None, install_when=()):
        return Manifest(name="bot", path=self.prod, mode="git", python="3.11",
                        ci_os="ubuntu-latest", install=install, processes=tuple(processes),
                        install_when=install_when)

    def url(self, codes):
        url, stop = health_server(codes)
        self.addCleanup(stop)
        return url

    def new_commit(self, files=None):
        return commit(self.origin, files or {"app.py": "print('v2')\n"}, "next")

    def test_restarts_online_only(self):
        pm2 = self.pm2({**proc("a"), **proc("b", "stopped")})
        sha = self.new_commit()
        r = deploy_git(self.manifest(Process("a"), Process("b")), self.origin, sha, pm2, FAST)
        self.assertEqual(r.outcome, "deployed", r.detail)
        self.assertEqual(r.restarted, ["a"])
        self.assertEqual(r.started, [])
        self.assertEqual(gitops.head(self.prod), sha)
        self.assertEqual(self.fake.state()["b"]["status"], "stopped")
        self.assertEqual(self.fake.mutating_calls(), [["restart", "a"]])

    def test_noop_when_already_deployed(self):
        pm2 = self.pm2(proc("a"))
        sha = self.new_commit()
        m = self.manifest(Process("a"))
        self.assertEqual(deploy_git(m, self.origin, sha, pm2, FAST).outcome, "deployed")
        before = self.fake.mutating_calls()
        r = deploy_git(m, self.origin, sha, pm2, FAST)
        self.assertEqual(r.outcome, "noop")
        self.assertEqual(self.fake.mutating_calls(), before)

    def test_abort_on_hand_edit(self):
        pm2 = self.pm2(proc("a"))
        (self.prod / "app.py").write_text("print('hotfix')\n")
        sha = self.new_commit()
        r = deploy_git(self.manifest(Process("a")), self.origin, sha, pm2, FAST)
        self.assertEqual(r.outcome, "aborted")
        self.assertIn("app.py", r.detail)
        self.assertEqual(gitops.head(self.prod), self.prev)
        self.assertEqual(self.fake.mutating_calls(), [])

    def test_abort_on_untracked_collision(self):
        pm2 = self.pm2(proc("a"))
        (self.prod / "new.txt").write_text("prod data")
        sha = self.new_commit({"new.txt": "repo"})
        r = deploy_git(self.manifest(Process("a")), self.origin, sha, pm2, FAST)
        self.assertEqual(r.outcome, "aborted")
        self.assertEqual((self.prod / "new.txt").read_text(), "prod data")
        self.assertEqual(self.fake.mutating_calls(), [])

    def test_abort_when_not_a_repo(self):
        pm2 = self.pm2(proc("a"))
        m = Manifest(name="bot", path=self.tmp / "nope", mode="git", python="3.11",
                     ci_os="ubuntu-latest", install=None, processes=(Process("a"),))
        r = deploy_git(m, self.origin, self.new_commit(), pm2, FAST)
        self.assertEqual(r.outcome, "aborted")

    def test_install_only_when_requirements_change(self):
        pm2 = self.pm2({})
        m = self.manifest(install="touch installed.marker")
        deploy_git(m, self.origin, self.new_commit(), pm2, FAST)
        self.assertFalse((self.prod / "installed.marker").exists())
        r = deploy_git(m, self.origin, self.new_commit({"requirements.txt": "a==2\n"}), pm2, FAST)
        self.assertEqual(r.outcome, "deployed", r.detail)
        self.assertTrue((self.prod / "installed.marker").exists())

    def test_install_when_patterns_replace_default(self):
        pm2 = self.pm2({})
        m = self.manifest(install="touch installed.marker", install_when=("web/*", "bridge/requirements.txt"))
        deploy_git(m, self.origin, self.new_commit({"requirements.txt": "a==2\n"}), pm2, FAST)
        self.assertFalse((self.prod / "installed.marker").exists())
        r = deploy_git(m, self.origin, self.new_commit({"web/src/app.js": "v2\n"}), pm2, FAST)
        self.assertEqual(r.outcome, "deployed", r.detail)
        self.assertTrue((self.prod / "installed.marker").exists())
        (self.prod / "installed.marker").unlink()
        deploy_git(m, self.origin, self.new_commit({"bridge/requirements.txt": "b==1\n"}), pm2, FAST)
        self.assertTrue((self.prod / "installed.marker").exists())

    def test_install_when_failure_rolls_back_and_reinstalls_old(self):
        pm2 = self.pm2(proc("a"))
        commit(self.origin, {"web/v.txt": "1\n"}, "web v1")
        deploy_git(self.manifest(Process("a")), self.origin, gitops.head(self.origin), pm2, FAST)
        prev = gitops.head(self.prod)
        # bản mới build lỗi; khi quay về, lệnh cài chạy lại với bản cũ (ghi lại nội dung đã build)
        m = self.manifest(Process("a"), install="grep -q 1 web/v.txt && cat web/v.txt >> built.log",
                          install_when=("web/*",))
        r = deploy_git(m, self.origin, self.new_commit({"web/v.txt": "2\n"}), pm2, FAST)
        self.assertEqual(r.outcome, "rolled_back", r.detail)
        self.assertEqual(gitops.head(self.prod), prev)
        self.assertEqual((self.prod / "built.log").read_text(), "1\n")

    def test_install_failure_rolls_back(self):
        pm2 = self.pm2(proc("a"))
        # requirements mới cài lỗi, requirements cũ (a==1) cài lại được khi quay về
        r = deploy_git(self.manifest(Process("a"), install="grep -q 'a==1' requirements.txt"), self.origin,
                       self.new_commit({"requirements.txt": "a==2\n"}), pm2, FAST)
        self.assertEqual(r.outcome, "rolled_back", r.detail)
        self.assertEqual(gitops.head(self.prod), self.prev)
        self.assertEqual(self.fake.mutating_calls(), [])

    def test_rollback_failure_is_reported(self):
        pm2 = self.pm2(proc("a"))
        r = deploy_git(self.manifest(Process("a"), install="exit 3"), self.origin,
                       self.new_commit({"requirements.txt": "a==2\n"}), pm2, FAST)
        self.assertEqual(r.outcome, "rollback_failed")

    def test_rollback_on_health_fail(self):
        pm2 = self.pm2(proc("a"))
        r = deploy_git(self.manifest(Process("a", health=self.url([500]))), self.origin,
                       self.new_commit(), pm2, FAST)
        self.assertEqual(r.outcome, "rolled_back")
        self.assertEqual(gitops.head(self.prod), self.prev)
        self.assertEqual(self.fake.mutating_calls().count(["restart", "a"]), 2)
        self.assertNotIn(["save"], self.fake.mutating_calls())

    def test_enable_start_then_rollback_stops(self):
        pm2 = self.pm2(proc("c", "stopped"))
        r = deploy_git(self.manifest(Process("c", enable=True, health=self.url([500]))),
                       self.origin, self.new_commit(), pm2, FAST)
        self.assertEqual(r.outcome, "rolled_back")
        self.assertEqual(self.fake.state()["c"]["status"], "stopped")
        self.assertNotIn(["save"], self.fake.mutating_calls())

    def test_enable_start_saves(self):
        pm2 = self.pm2(proc("c", "stopped"))
        r = deploy_git(self.manifest(Process("c", enable=True)), self.origin, self.new_commit(), pm2, FAST)
        self.assertEqual(r.outcome, "deployed", r.detail)
        self.assertEqual(r.started, ["c"])
        self.assertEqual(self.fake.mutating_calls().count(["save"]), 1)
        self.assertEqual(self.fake.state()["c"]["status"], "online")


class DeployReviewFixesTest(DeployGitTest):
    def test_older_sha_is_noop(self):
        pm2 = self.pm2(proc("a"))
        sha_a = self.new_commit({"app.py": "A"})
        sha_b = self.new_commit({"app.py": "B"})
        m = self.manifest(Process("a"))
        self.assertEqual(deploy_git(m, self.origin, sha_b, pm2, FAST).outcome, "deployed")
        before = self.fake.mutating_calls()
        r = deploy_git(m, self.origin, sha_a, pm2, FAST)
        self.assertEqual(r.outcome, "noop")
        self.assertEqual(gitops.head(self.prod), sha_b)
        self.assertEqual(self.fake.mutating_calls(), before)

    def test_resumes_interrupted_deploy(self):
        pm2 = self.pm2(proc("a"))
        sha = self.new_commit()
        # giả lập lần deploy trước bị ngắt ngay sau khi cập nhật code
        (self.prod / ".git" / "dinomini-deploy-pending").write_text(self.prev)
        gitops.fast_forward(self.prod, self.origin, sha)
        r = deploy_git(self.manifest(Process("a")), self.origin, sha, pm2, FAST)
        self.assertEqual(r.outcome, "deployed", r.detail)
        self.assertEqual(r.old, self.prev)
        self.assertEqual(r.restarted, ["a"])
        self.assertFalse((self.prod / ".git" / "dinomini-deploy-pending").exists())

    def test_interrupted_deploy_rolls_back_to_marker(self):
        pm2 = self.pm2(proc("a"))
        sha = self.new_commit()
        (self.prod / ".git" / "dinomini-deploy-pending").write_text(self.prev)
        gitops.fast_forward(self.prod, self.origin, sha)
        r = deploy_git(self.manifest(Process("a", health=self.url([500]))), self.origin, sha, pm2, FAST)
        self.assertEqual(r.outcome, "rolled_back")
        self.assertEqual(gitops.head(self.prod), self.prev)
        self.assertFalse((self.prod / ".git" / "dinomini-deploy-pending").exists())

    def test_file_untracked_by_commit_is_kept(self):
        pm2 = self.pm2({})
        sha0 = commit(self.origin, {"config.json": "{}"}, "add config")
        deploy_git(self.manifest(), self.origin, sha0, pm2, FAST)
        from tests.helpers import git
        git(self.origin, "rm", "-q", "--cached", "config.json")
        (self.origin / ".gitignore").write_text(".env\nconfig.json\n")
        sha = commit(self.origin, {".gitignore": ".env\nconfig.json\n"}, "untrack config")
        r = deploy_git(self.manifest(), self.origin, sha, pm2, FAST)
        self.assertEqual(r.outcome, "deployed", r.detail)
        self.assertEqual((self.prod / "config.json").read_text(), "{}")

    def test_normal_deletion_applies(self):
        pm2 = self.pm2({})
        sha0 = commit(self.origin, {"old_module.py": "x"}, "add")
        deploy_git(self.manifest(), self.origin, sha0, pm2, FAST)
        from tests.helpers import git
        git(self.origin, "rm", "-q", "old_module.py")
        git(self.origin, "commit", "-q", "-m", "remove")
        sha = gitops.head(self.origin)
        self.assertEqual(deploy_git(self.manifest(), self.origin, sha, pm2, FAST).outcome, "deployed")
        self.assertFalse((self.prod / "old_module.py").exists())

    def test_process_stopped_during_install_not_restarted(self):
        pm2 = self.pm2(proc("a"))
        m = self.manifest(Process("a"), install=f"{self.fake.bin} stop a")
        r = deploy_git(m, self.origin, self.new_commit({"requirements.txt": "a==2\n"}), pm2, FAST)
        self.assertEqual(r.outcome, "deployed", r.detail)
        self.assertEqual(r.restarted, [])
        self.assertEqual(self.fake.state()["a"]["status"], "stopped")

    def test_sigterm_during_install_rolls_back(self):
        import signal
        from cicd.deploy_bot import install_signal_handlers
        old = signal.getsignal(signal.SIGTERM)
        self.addCleanup(signal.signal, signal.SIGTERM, old)
        install_signal_handlers()
        pm2 = self.pm2(proc("a"))
        m = self.manifest(Process("a"), install="kill -TERM $PPID; sleep 2")
        r = deploy_git(m, self.origin, self.new_commit({"requirements.txt": "a==2\n"}), pm2, FAST)
        self.assertEqual(r.outcome, "rolled_back", r.detail)
        self.assertEqual(gitops.head(self.prod), self.prev)


class MainTest(unittest.TestCase):
    def test_main_writes_log_and_exit_code(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            origin, prod = make_repo(tmp / "bots")
            fake = FakePm2(tmp, proc("a"))
            self.addCleanup(fake.restore)
            bad_url, stop = health_server([500])
            self.addCleanup(stop)
            ok = tmp / "ok.toml"
            ok.write_text('name = "bot"\npath = "~/bots/prod"\n[[process]]\nname = "a"\n')
            bad = tmp / "bad.toml"
            bad.write_text(f'name = "bot"\npath = "~/bots/prod"\n[[process]]\nname = "a"\nhealth = "{bad_url}"\n')
            log = tmp / "deploy.jsonl"
            env = {"HOME": str(tmp), "PM2_BIN": fake.bin}
            ws = tmp / "ws"
            common = ["--workspace", str(ws), "--log", str(log),
                      "--settle", "0", "--attempts", "1", "--interval", "0"]
            out, err = io.StringIO(), io.StringIO()
            with patch_env(env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                sha1 = commit(origin, {"app.py": "v2"}, "v2")
                checkout_ws(origin, ws, sha1)
                rc1 = main(["--manifest", str(ok), "--sha", sha1, *common])
                sha2 = commit(origin, {"app.py": "v3"}, "v3")
                checkout_ws(origin, ws, sha2)
                rc2 = main(["--manifest", str(bad), "--sha", sha2, *common])
            self.assertEqual((rc1, rc2), (0, 1))
            lines = [json.loads(x) for x in log.read_text().splitlines()]
            self.assertEqual([x["outcome"] for x in lines], ["deployed", "rolled_back"])
            for key in ("bot", "old", "new", "outcome", "at", "restarted", "started", "detail"):
                self.assertIn(key, lines[0])
            self.assertEqual(lines[0]["new"], sha1)
            self.assertNotIn(SECRET, out.getvalue() + err.getvalue() + log.read_text())


class MainGuardTest(unittest.TestCase):
    def test_main_rejects_sha_not_on_main(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            origin, prod = make_repo(tmp / "bots")
            fake = FakePm2(tmp, proc("a"))
            self.addCleanup(fake.restore)
            from tests.helpers import git
            git(origin, "switch", "-q", "-c", "feature")
            sha = commit(origin, {"app.py": "unmerged"}, "feature")
            git(origin, "switch", "-q", "main")
            ws = tmp / "ws"
            checkout_ws(origin, ws, sha)
            mf = tmp / "m.toml"
            mf.write_text('name = "bot"\npath = "~/bots/prod"\n[[process]]\nname = "a"\n')
            log = tmp / "log.jsonl"
            with patch_env({"HOME": str(tmp), "PM2_BIN": fake.bin}), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = main(["--manifest", str(mf), "--sha", sha, "--workspace", str(ws), "--log", str(log)])
            self.assertEqual(rc, 1)
            self.assertNotEqual(gitops.head(prod), sha)
            self.assertEqual(json.loads(log.read_text())["outcome"], "aborted")
            self.assertEqual(fake.mutating_calls(), [])


def checkout_ws(origin: Path, ws: Path, sha: str) -> None:
    """Giống actions/checkout (fetch-depth 0): clone mới, có refs/remotes/origin/main, HEAD tách ở sha."""
    import shutil
    import subprocess
    shutil.rmtree(ws, ignore_errors=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(ws)], check=True)
    subprocess.run(["git", "-C", str(ws), "checkout", "-q", "--detach", sha], check=True)


@contextlib.contextmanager
def patch_env(values):
    old = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
