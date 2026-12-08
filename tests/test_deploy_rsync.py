"""Chế độ rsync: chạy deploy/deploy_dinomini.sh của bot."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cicd.deploy_bot import deploy_rsync
from cicd.manifest import Manifest


def _manifest(path: Path) -> Manifest:
    return Manifest(name="wc", path=path, mode="rsync", python="3.12", ci_os="ubuntu-latest",
                    install=None, processes=())


class DeployRsyncTest(unittest.TestCase):
    def _workspace(self, tmp: Path, body: str) -> Path:
        script = tmp / "deploy" / "deploy_dinomini.sh"
        script.parent.mkdir(parents=True)
        script.write_text("#!/bin/sh\n" + body)
        script.chmod(0o755)
        return tmp

    def test_script_does_not_see_runner_env(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            out = tmp / "env.txt"
            ws = self._workspace(tmp, f'env > "{out}"\n')
            env = {"GITHUB_TOKEN": "x", "ACTIONS_RUNTIME_TOKEN": "y", "RUNNER_NAME": "r",
                   "INFRA_READ_TOKEN": "z", "CI": "true", "KEEP_ME": "1"}
            with mock.patch.dict(os.environ, env):
                r = deploy_rsync(_manifest(tmp / "target"), ws)
            self.assertEqual(r.outcome, "deployed")
            # Chỉ so tên biến: không đưa giá trị môi trường vào thông báo lỗi.
            names = {line.split("=", 1)[0] for line in out.read_text().splitlines()}
            leaked = sorted(names & {"GITHUB_TOKEN", "ACTIONS_RUNTIME_TOKEN", "RUNNER_NAME",
                                     "INFRA_READ_TOKEN", "CI"})
            self.assertEqual(leaked, [])
            self.assertIn("KEEP_ME", names)

    def test_script_failure_is_failed(self):
        with tempfile.TemporaryDirectory() as d:
            ws = self._workspace(Path(d), "exit 3\n")
            r = deploy_rsync(_manifest(Path(d) / "target"), ws)
            self.assertEqual(r.outcome, "failed")
            self.assertIn("3", r.detail)


if __name__ == "__main__":
    unittest.main()
