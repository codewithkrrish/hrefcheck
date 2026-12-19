import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from hrefcheck.checker import CheckConfig, check_target
from hrefcheck.models import LinkRef, Status
from stub_server import start_stub


class HttpCheckerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.base = start_stub()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def check(self, url, **overrides):
        settings = {"timeout": 2.0, "retries": 0, **overrides}
        config = CheckConfig(**settings)
        return check_target(LinkRef(url=url, source="doc.md", line=1), config)

    def test_ok(self):
        result = self.check(f"{self.base}/ok")
        self.assertIs(result.status, Status.OK)
        self.assertEqual(result.http_status, 200)

    def test_404_is_dead(self):
        result = self.check(f"{self.base}/missing")
        self.assertIs(result.status, Status.DEAD)
        self.assertEqual(result.reason, "HTTP 404")

    def test_redirect_chain_reported(self):
        result = self.check(f"{self.base}/redir1")
        self.assertIs(result.status, Status.REDIRECTED)
        self.assertEqual(result.final_url, f"{self.base}/ok")
        self.assertEqual(result.redirect_chain, [f"{self.base}/redir1", f"{self.base}/redir2"])

    def test_redirect_loop_is_dead(self):
        result = self.check(f"{self.base}/loop")
        self.assertIs(result.status, Status.DEAD)
        self.assertIn("loop", result.reason)

    def test_max_redirects(self):
        result = self.check(f"{self.base}/redir1", max_redirects=1)
        self.assertIs(result.status, Status.DEAD)
        self.assertIn("redirects", result.reason)

    def test_head_refused_falls_back_to_get(self):
        result = self.check(f"{self.base}/head-refused")
        self.assertIs(result.status, Status.OK)

    def test_timeout_is_dead_with_reason(self):
        result = self.check(f"{self.base}/slow", timeout=0.1)
        self.assertIs(result.status, Status.DEAD)
        self.assertIn("timed out", result.reason)

    def test_transient_503_retried(self):
        self.server.flaky_hits = 0
        result = self.check(f"{self.base}/flaky", retries=1)
        self.assertIs(result.status, Status.OK)

    def test_mailto_skipped(self):
        result = self.check("mailto:someone@example.com")
        self.assertIs(result.status, Status.SKIPPED)


class LocalCheckerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "guide.md").write_text("# Guide\n\n## Setup Steps\n", encoding="utf-8")
        (self.root / "index.md").write_text("# Home\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, url, source="index.md", **overrides):
        config = CheckConfig(retries=0, **overrides)
        return check_target(LinkRef(url=url, source=str(self.root / source), line=1), config)

    def test_existing_relative_file(self):
        self.assertIs(self.check("./guide.md").status, Status.OK)

    def test_missing_relative_file(self):
        result = self.check("./nope.md")
        self.assertIs(result.status, Status.DEAD)
        self.assertIn("file not found", result.reason)

    def test_anchor_in_other_file(self):
        self.assertIs(self.check("./guide.md#setup-steps").status, Status.OK)
        self.assertIs(self.check("./guide.md#no-such").status, Status.DEAD)

    def test_same_file_anchor(self):
        self.assertIs(self.check("#home").status, Status.OK)
        self.assertIs(self.check("#missing-heading").status, Status.DEAD)

    def test_root_relative_skipped_without_base(self):
        result = self.check("/about")
        self.assertIs(result.status, Status.SKIPPED)
        self.assertIn("--base-url", result.reason)


if __name__ == "__main__":
    unittest.main()
