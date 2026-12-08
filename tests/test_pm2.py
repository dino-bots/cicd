import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cicd.manifest import Process
from cicd.pm2 import Pm2, Pm2Error, plan_actions
from tests.helpers import SECRET, FakePm2, proc

ROOT = Path(__file__).resolve().parent.parent


class Pm2Test(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.fake = FakePm2(self.tmp, {**proc("a"), **proc("b", "stopped", 3)})
        self.addCleanup(self.fake.restore)
        self.addCleanup(self._tmp.cleanup)
        self.pm2 = Pm2(bin=self.fake.bin)

    def test_statuses_only_safe_fields(self):
        result = self.pm2.statuses()
        self.assertEqual(result, {"a": {"status": "online", "restarts": 0},
                                  "b": {"status": "stopped", "restarts": 3}})
        self.assertNotIn(SECRET, repr(result))

    def test_errors_never_leak(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with mock_env(FAKE_PM2_JLIST_GARBAGE="1"):
                with self.assertRaises(Pm2Error) as e1:
                    self.pm2.statuses()
            with mock_env(FAKE_PM2_FAIL="restart"):
                with self.assertRaises(Pm2Error) as e2:
                    self.pm2.restart("a")
        self.assertNotIn(SECRET, str(e1.exception))
        self.assertNotIn(SECRET, str(e2.exception))
        self.assertNotIn(SECRET, out.getvalue() + err.getvalue())
        for extra in ({}, {"FAKE_PM2_JLIST_GARBAGE": "1"}):
            env = {**os.environ, **extra, "PM2_BIN": self.fake.bin}
            r = subprocess.run([sys.executable, "-m", "cicd.pm2", "status", "a"], cwd=ROOT,
                               env=env, capture_output=True, text=True)
            self.assertNotIn(SECRET, r.stdout + r.stderr)
        r = subprocess.run([sys.executable, "-m", "cicd.pm2", "status", "a", "zz"], cwd=ROOT,
                           env={**os.environ, "PM2_BIN": self.fake.bin}, capture_output=True, text=True)
        self.assertEqual(r.stdout.splitlines(), ["a online 0", "zz missing -"])

    def test_ci_env_not_passed_to_pm2(self):
        with mock_env(GITHUB_TOKEN="ghs_x", RUNNER_NAME="dinomini", ACTIONS_RUNTIME_TOKEN="y",
                      INFRA_READ_TOKEN="z", KEEP_ME="1"):
            self.pm2.restart("a")
        env_names = self.fake.env_names()
        self.assertIn("KEEP_ME", env_names[-1])
        for name in ("GITHUB_TOKEN", "RUNNER_NAME", "ACTIONS_RUNTIME_TOKEN", "INFRA_READ_TOKEN"):
            self.assertNotIn(name, env_names[-1])

    def test_hung_pm2_times_out(self):
        with mock_env(FAKE_PM2_HANG="restart"):
            with self.assertRaises(Pm2Error):
                Pm2(bin=self.fake.bin, timeout=0.5).restart("a")

    def test_plan_actions(self):
        procs = (Process("a"), Process("b"), Process("c", enable=True), Process("d"),
                 Process("e", enable=True, cmd="x"))
        statuses = {"a": {"status": "online", "restarts": 0},
                    "b": {"status": "stopped", "restarts": 0},
                    "c": {"status": "stopped", "restarts": 0}}
        self.assertEqual(plan_actions(procs, statuses),
                         {"restart": ["a"], "start": ["c", "e"], "skip": ["b", "d"]})

    def test_plan_errored_counts_as_not_online(self):
        statuses = {"a": {"status": "errored", "restarts": 9}}
        self.assertEqual(plan_actions((Process("a"),), statuses),
                         {"restart": [], "start": [], "skip": ["a"]})

    def test_plan_rejects_enable_missing_without_cmd(self):
        with self.assertRaises(ValueError):
            plan_actions((Process("z", enable=True),), {})

    def test_commands_issued(self):
        self.pm2.restart("a")
        self.pm2.start_existing("b")
        self.pm2.start_cmd("e", "x", Path("/p"))
        self.pm2.stop("a")
        self.pm2.save()
        self.assertEqual(self.fake.mutating_calls(), [
            ["restart", "a"], ["start", "b"],
            ["start", "bash", "--name", "e", "--cwd", "/p", "--", "-c", "x"],
            ["stop", "a"], ["save"]])


@contextlib.contextmanager
def mock_env(**values):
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
