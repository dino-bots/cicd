import tempfile
import unittest
from pathlib import Path

from cicd.check_private_files import find_private, main
from tests.helpers import commit, init_repo


class CheckPrivateFilesTest(unittest.TestCase):
    def test_find_private(self):
        paths = [".env", "server/.env", ".env.example", ".local/a", ".secrets/k", "a.session",
                 "data/x.db", "x.sqlite3", "b.tar.gz", "venv/bin/python", ".venv/x",
                 "src/token_page.jsx", "migrations/0004_hybrid_tokens.sql", "README.md",
                 ".env.production", "server/.env.local"]
        self.assertEqual(find_private(paths), [
            ".env", "server/.env", ".local/a", ".secrets/k", "a.session", "data/x.db",
            "x.sqlite3", "b.tar.gz", "venv/bin/python", ".venv/x", ".env.production", "server/.env.local"])

    def test_main_on_repo(self):
        with tempfile.TemporaryDirectory() as d:
            repo = init_repo(Path(d) / "r")
            commit(repo, {"ok.py": "x = 1\n"})
            self.assertEqual(main([str(repo)]), 0)
            commit(repo, {".env": "A=1\n"})
            self.assertEqual(main([str(repo)]), 1)


if __name__ == "__main__":
    unittest.main()
