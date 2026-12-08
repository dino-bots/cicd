import subprocess
import tempfile
import unittest
from pathlib import Path

from cicd.manifest import load_manifest
from tests.helpers import init_repo

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "bot"
WORKFLOWS = ROOT / ".github" / "workflows"
PRIVATE = [".env", "server/.env", ".local/a", ".secrets/k", "a.session", "data/x.db",
           "x.sqlite3", "b.tar.gz", "venv/bin/python", ".venv/x"]


class TemplatesTest(unittest.TestCase):
    def test_template_manifest_valid(self):
        with tempfile.TemporaryDirectory() as d:
            m = load_manifest(TEMPLATE / "deploy" / "dinomini.toml", home=Path(d))
            self.assertEqual(m.path, (Path(d) / "bots" / "NEWBOT").resolve())

    def test_gitignore_covers_private_files(self):
        with tempfile.TemporaryDirectory() as d:
            repo = init_repo(Path(d) / "r")
            (repo / ".gitignore").write_text((TEMPLATE / ".gitignore").read_text())
            r = subprocess.run(["git", "-C", str(repo), "check-ignore", "--no-index", *PRIVATE],
                               capture_output=True, text=True)
            self.assertEqual(sorted(r.stdout.split()), sorted(PRIVATE))
            r = subprocess.run(["git", "-C", str(repo), "check-ignore", "--no-index", ".env.example"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, ".env.example phải được commit")

    def test_workflow_contracts(self):
        ci = (WORKFLOWS / "bot-ci.yml").read_text()
        deploy = (WORKFLOWS / "bot-deploy.yml").read_text()
        caller = (TEMPLATE / ".github" / "workflows" / "ci.yml").read_text()
        for wf in (ci, deploy, caller):
            self.assertNotIn("INFRA_READ_TOKEN", wf)  # repo cicd public: không cần token
            self.assertNotIn("secrets:", wf)
        for wf in (ci, deploy):
            self.assertIn("workflow_call", wf)
            self.assertIn("repository: dino-bots/cicd", wf)
            self.assertIn("path: bot", wf)
            self.assertIn("path: infra", wf)
        self.assertIn("cicd.check_private_files", ci)
        self.assertIn("cicd.manifest", ci)
        self.assertNotIn("self-hosted", ci)
        self.assertIn("dinomini]", deploy)
        self.assertIn("fetch-depth: 0", deploy)
        self.assertIn("cancel-in-progress: false", deploy)
        self.assertIn("cicd.deploy_bot", deploy)
        code = "\n".join(l for l in deploy.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("pm2 jlist", code)
        self.assertNotIn("pm2 describe", code)
        self.assertIn("if: github.event_name == 'push' && github.ref == 'refs/heads/main'", deploy)
        self.assertIn("timeout-minutes:", deploy)
        self.assertIn("startsWith(needs.manifest.outputs.ci_os, 'macos-')", ci)
        for wf in (ci, deploy, caller):
            self.assertNotIn("actions/checkout@v4", wf)
            self.assertNotIn("actions/setup-python@v5", wf)
        self.assertIn("uses: dino-bots/cicd/.github/workflows/bot-ci.yml@main", caller)
        self.assertIn("uses: dino-bots/cicd/.github/workflows/bot-deploy.yml@main", caller)
        self.assertIn("github.event_name == 'push' && github.ref == 'refs/heads/main'", caller)


if __name__ == "__main__":
    unittest.main()
