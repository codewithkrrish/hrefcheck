import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from hrefcheck.cache import ResultCache
from hrefcheck.cli import main
from hrefcheck.models import CheckResult, Status
from stub_server import start_stub


class CacheTests(unittest.TestCase):
    def test_roundtrip_and_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            cache = ResultCache(path, ttl_seconds=60)
            cache.put(CheckResult(url="https://example.com", status=Status.OK,
                                  http_status=200, elapsed_ms=12.0), now=1000.0)
            cache.save()
            fresh = ResultCache(path, ttl_seconds=60)
            hit = fresh.get("https://example.com", now=1030.0)
            self.assertIsNotNone(hit)
            self.assertTrue(hit.from_cache)
            self.assertIsNone(fresh.get("https://example.com", now=2000.0))

    def test_corrupt_cache_is_empty_not_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.json"
            path.write_text("{not json", encoding="utf-8")
            cache = ResultCache(path)
            self.assertIsNone(cache.get("https://example.com"))


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.base = start_stub()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def write_doc(self, tmp, body):
        doc = Path(tmp) / "README.md"
        doc.write_text(body, encoding="utf-8")
        return str(doc)

    def test_clean_doc_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = self.write_doc(tmp, f"# Hi\n\n[ok]({self.base}/ok)\n")
            code, out, _ = self.run_cli([doc, "--no-cache", "--retries", "0"])
            self.assertEqual(code, 0)
            self.assertIn("No dead links", out)

    def test_dead_link_exits_one_and_shows_location(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = self.write_doc(tmp, f"# Hi\n\n[gone]({self.base}/missing)\n")
            code, out, _ = self.run_cli([doc, "--no-cache", "--retries", "0"])
            self.assertEqual(code, 1)
            self.assertIn("Dead (1)", out)
            self.assertIn("README.md:3", out)

    def test_json_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = self.write_doc(tmp, f"[old]({self.base}/redir1)\n")
            code, out, _ = self.run_cli([doc, "--no-cache", "--format", "json", "--retries", "0"])
            self.assertEqual(code, 0)  # redirects do not fail by default
            payload = json.loads(out)
            self.assertEqual(payload["summary"]["redirected"], 1)
            self.assertEqual(payload["results"][0]["final_url"], f"{self.base}/ok")

    def test_fail_on_redirected(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = self.write_doc(tmp, f"[old]({self.base}/redir1)\n")
            code, _, _ = self.run_cli(
                [doc, "--no-cache", "--retries", "0", "--fail-on", "dead,redirected"])
            self.assertEqual(code, 1)

    def test_ignore_pattern_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = self.write_doc(tmp, f"[gone]({self.base}/missing)\n")
            code, out, _ = self.run_cli(
                [doc, "--no-cache", "--retries", "0", "--ignore", "missing"])
            self.assertEqual(code, 0)
            self.assertIn("Skipped (1)", out)

    def test_sitemap_url_input(self):
        code, out, _ = self.run_cli([f"{self.base}/sitemap.xml", "--no-cache", "--retries", "0"])
        self.assertEqual(code, 1)
        self.assertIn("1 dead", out)

    def test_missing_input_exits_two(self):
        code, _, err = self.run_cli(["/definitely/not/here.md", "--no-cache"])
        self.assertEqual(code, 2)
        self.assertIn("no such file", err)

    def test_bad_ignore_regex_exits_two(self):
        code, _, err = self.run_cli([".", "--ignore", "["])
        self.assertEqual(code, 2)
        self.assertIn("bad --ignore", err)

    def test_output_refuses_overwrite_without_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = self.write_doc(tmp, f"[ok]({self.base}/ok)\n")
            report = Path(tmp) / "report.md"
            report.write_text("old", encoding="utf-8")
            code, _, err = self.run_cli(
                [doc, "--no-cache", "--retries", "0", "--format", "markdown",
                 "--output", str(report)])
            self.assertEqual(code, 2)
            self.assertIn("--force", err)
            code, _, _ = self.run_cli(
                [doc, "--no-cache", "--retries", "0", "--format", "markdown",
                 "--output", str(report), "--force"])
            self.assertEqual(code, 0)
            self.assertIn("Link check report", report.read_text(encoding="utf-8"))

    def test_second_run_uses_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = self.write_doc(tmp, f"[ok]({self.base}/ok)\n")
            cache_file = str(Path(tmp) / "cache.json")
            code, _, _ = self.run_cli([doc, "--retries", "0", "--cache-file", cache_file])
            self.assertEqual(code, 0)
            code, out, _ = self.run_cli(
                [doc, "--retries", "0", "--cache-file", cache_file, "--include-ok"])
            self.assertEqual(code, 0)
            self.assertIn("cached", out)

    def test_no_links_is_clean_with_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = self.write_doc(tmp, "# Nothing here\n")
            code, _, err = self.run_cli([doc, "--no-cache"])
            self.assertEqual(code, 0)
            self.assertIn("no links found", err)


if __name__ == "__main__":
    unittest.main()
