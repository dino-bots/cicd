import tempfile
import unittest
from pathlib import Path

from cicd.manifest import ManifestError, load_manifest, main


class ManifestTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        (self.home / "bots").mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, text):
        f = self.tmp / "dinomini.toml"
        f.write_text(text)
        return f

    def test_minimal_defaults(self):
        m = load_manifest(self.write('name = "x"\npath = "~/bots/X"\n'), home=self.home)
        self.assertEqual(m.name, "x")
        self.assertEqual(m.mode, "git")
        self.assertEqual(m.python, "3.11")
        self.assertEqual(m.ci_os, "ubuntu-latest")
        self.assertIsNone(m.install)
        self.assertEqual(m.install_when, ())
        self.assertEqual(m.processes, ())
        self.assertEqual(m.path, (self.home / "bots/X").resolve())

    def test_processes_parsed(self):
        m = load_manifest(self.write(
            'name = "x"\npath = "~/bots/X"\n'
            '[[process]]\nname = "a"\nhealth = "http://127.0.0.1:8000/health"\n'
            '[[process]]\nname = "b"\nenable = true\ncmd = "venv/bin/python b.py"\n'
        ), home=self.home)
        self.assertEqual([p.name for p in m.processes], ["a", "b"])
        self.assertFalse(m.processes[0].enable)
        self.assertEqual(m.processes[0].health, "http://127.0.0.1:8000/health")
        self.assertIsNone(m.processes[0].cmd)
        self.assertTrue(m.processes[1].enable)
        self.assertEqual(m.processes[1].cmd, "venv/bin/python b.py")

    def test_install_when_parsed(self):
        m = load_manifest(self.write(
            'name = "x"\npath = "~/bots/X"\ninstall = "make"\n'
            'install_when = ["bridge/requirements.txt", "web/*"]\n'
        ), home=self.home)
        self.assertEqual(m.install_when, ("bridge/requirements.txt", "web/*"))

    def test_rejects(self):
        base = 'name = "x"\npath = "~/bots/X"\n'
        bad = {
            "missing name": 'path = "~/bots/X"\n',
            "missing path": 'name = "x"\n',
            "outside bots": 'name = "x"\npath = "~/other/X"\n',
            "escape bots": 'name = "x"\npath = "~/bots/../X"\n',
            "bad mode": base + 'mode = "ftp"\n',
            "dup process": base + '[[process]]\nname = "a"\n[[process]]\nname = "a"\n',
            "all": base + '[[process]]\nname = "all"\n',
            "empty name": base + '[[process]]\nname = ""\n',
            "remote health": base + '[[process]]\nname = "a"\nhealth = "http://example.com/x"\n',
            "unknown key": 'nme = "x"\nname = "x"\npath = "~/bots/X"\n',
            "unknown process key": base + '[[process]]\nname = "a"\nenabled = true\n',
            "ci_os macos": base + 'ci_os = "macos"\n',
            "install_when without install": base + 'install_when = ["web/*"]\n',
            "install_when not list": base + 'install = "make"\ninstall_when = "web/*"\n',
            "install_when empty list": base + 'install = "make"\ninstall_when = []\n',
            "install_when empty pattern": base + 'install = "make"\ninstall_when = [""]\n',
            "install_when dir slash": base + 'install = "make"\ninstall_when = ["web/"]\n',
            "install_when leading dot": base + 'install = "make"\ninstall_when = ["./web/*"]\n',
            "install_when absolute": base + 'install = "make"\ninstall_when = ["/web/*"]\n',
            "install_when spaces": base + 'install = "make"\ninstall_when = ["web/* "]\n',
            "ci_os self-hosted": base + 'ci_os = "self-hosted"\n',
            "ci_os dinomini": base + 'ci_os = "dinomini"\n',
            "ci_os ARM64": base + 'ci_os = "ARM64"\n',
            "regex name": base + '[[process]]\nname = "/.*/"\n',
            "numeric id": base + '[[process]]\nname = "12"\n',
            "space name": base + '[[process]]\nname = "a b"\n',
        }
        for label, text in bad.items():
            with self.subTest(label):
                with self.assertRaises(ManifestError):
                    load_manifest(self.write(text), home=self.home)

    def test_ci_os_accepts_github_hosted(self):
        for os_name in ("ubuntu-latest", "ubuntu-24.04", "macos-latest", "macos-15"):
            with self.subTest(os_name):
                m = load_manifest(self.write(f'name = "x"\npath = "~/bots/X"\nci_os = "{os_name}"\n'),
                                  home=self.home)
                self.assertEqual(m.ci_os, os_name)

    def test_cli_github_output(self):
        f = self.write('name = "x"\npath = "~/bots/X"\n')
        out = self.tmp / "out"
        self.assertEqual(main([str(f), "--github-output", str(out)]), 0)
        self.assertEqual(out.read_text().splitlines(), ["python=3.11", "ci_os=ubuntu-latest"])


if __name__ == "__main__":
    unittest.main()
