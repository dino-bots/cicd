import tempfile
import unittest
from pathlib import Path

from cicd import health
from cicd.manifest import Process
from cicd.pm2 import Pm2
from tests.helpers import FakePm2, health_server, proc

FAST = {"settle": 0, "attempts": 3, "interval": 0.01}


class HealthTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fake = FakePm2(Path(self._tmp.name), {**proc("a", restarts=2), **proc("b", "stopped")})
        self.addCleanup(self.fake.restore)
        self.pm2 = Pm2(bin=self.fake.bin)

    def server(self, codes):
        url, stop = health_server(codes)
        self.addCleanup(stop)
        return url

    def test_ok(self):
        url = self.server([200])
        self.assertEqual(health.check(self.pm2, [Process("a", health=url)], {"a": 2}, **FAST), [])

    def test_ok_without_health_url(self):
        self.assertEqual(health.check(self.pm2, [Process("a")], {"a": 2}, **FAST), [])

    def test_not_online(self):
        errors = health.check(self.pm2, [Process("b")], {"b": 0}, **FAST)
        self.assertEqual(len(errors), 1)
        self.assertIn("b", errors[0])

    def test_restart_count_grew(self):
        self.fake.set("a", restarts=3)
        errors = health.check(self.pm2, [Process("a")], {"a": 2}, **FAST)
        self.assertEqual(len(errors), 1)
        self.assertIn("a", errors[0])

    def test_health_recovers(self):
        url = self.server([503, 200])
        self.assertEqual(health.check(self.pm2, [Process("a", health=url)], {"a": 2}, **FAST), [])

    def test_health_never_ok(self):
        url = self.server([500])
        errors = health.check(self.pm2, [Process("a", health=url)], {"a": 2}, **FAST)
        self.assertEqual(len(errors), 1)
        self.assertIn("a", errors[0])
        self.assertIn(url, errors[0])

    def test_health_connection_refused(self):
        url, stop = health_server([200])
        stop()
        errors = health.check(self.pm2, [Process("a", health=url)], {"a": 2}, **FAST)
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()
