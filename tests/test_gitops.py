import tempfile
import unittest
from pathlib import Path

from cicd import gitops
from cicd.gitops import GitError
from tests.helpers import commit, make_repo


class GitopsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.origin, self.prod = make_repo(Path(self._tmp.name))

    def test_is_repo(self):
        self.assertTrue(gitops.is_repo(self.prod))
        self.assertFalse(gitops.is_repo(Path(self._tmp.name)))

    def test_fast_forward_keeps_untracked(self):
        (self.prod / "data").mkdir()
        (self.prod / "data/run.db").write_text("runtime")
        (self.prod / ".env").write_text("SECRET=1")
        sha = commit(self.origin, {"app.py": "print('v2')\n"}, "v2")
        gitops.fast_forward(self.prod, self.origin, sha)
        self.assertEqual(gitops.head(self.prod), sha)
        self.assertEqual((self.prod / "app.py").read_text(), "print('v2')\n")
        self.assertEqual((self.prod / "data/run.db").read_text(), "runtime")
        self.assertEqual((self.prod / ".env").read_text(), "SECRET=1")

    def test_refuses_untracked_overwrite(self):
        before = gitops.head(self.prod)
        (self.prod / "new.txt").write_text("prod data")
        sha = commit(self.origin, {"new.txt": "from repo"}, "add new")
        with self.assertRaises(GitError):
            gitops.fast_forward(self.prod, self.origin, sha)
        self.assertEqual(gitops.head(self.prod), before)
        self.assertEqual((self.prod / "new.txt").read_text(), "prod data")

    def test_refuses_ignored_overwrite(self):
        before = gitops.head(self.prod)
        (self.prod / ".env").write_text("SECRET=prod")
        sha = commit(self.origin, {".env": "SECRET=repo"}, "force-add ignored")
        with self.assertRaises(GitError):
            gitops.fast_forward(self.prod, self.origin, sha)
        self.assertEqual(gitops.head(self.prod), before)
        self.assertEqual((self.prod / ".env").read_text(), "SECRET=prod")

    def test_is_ancestor(self):
        old = gitops.head(self.origin)
        new = commit(self.origin, {"app.py": "v2"}, "v2")
        self.assertTrue(gitops.is_ancestor(self.origin, old, new))
        self.assertFalse(gitops.is_ancestor(self.origin, new, old))
        self.assertFalse(gitops.is_ancestor(self.origin, "0" * 40, new))

    def test_refuses_diverged(self):
        commit(self.prod, {"hotfix.py": "x"}, "hotfix on prod")
        sha = commit(self.origin, {"app.py": "print('v2')\n"}, "v2")
        with self.assertRaises(GitError):
            gitops.fast_forward(self.prod, self.origin, sha)

    def test_tracked_changes(self):
        (self.prod / "untracked.txt").write_text("x")
        self.assertEqual(gitops.tracked_changes(self.prod), [])
        (self.prod / "app.py").write_text("print('hand edit')\n")
        self.assertEqual(gitops.tracked_changes(self.prod), ["app.py"])

    def test_changed_files_and_reset_keep(self):
        old = gitops.head(self.prod)
        (self.prod / "data.db").write_text("runtime")
        sha = commit(self.origin, {"requirements.txt": "a==2\n"}, "bump")
        gitops.fast_forward(self.prod, self.origin, sha)
        self.assertEqual(gitops.changed_files(self.prod, old, sha), ["requirements.txt"])
        gitops.reset_keep(self.prod, old)
        self.assertEqual(gitops.head(self.prod), old)
        self.assertEqual((self.prod / "requirements.txt").read_text(), "a==1\n")
        self.assertEqual((self.prod / "data.db").read_text(), "runtime")


if __name__ == "__main__":
    unittest.main()
