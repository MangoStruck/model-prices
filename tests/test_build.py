"""The site build, run the way Cloudflare runs it, on a temporary copy of this repository."""

import json
import resource
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = {"404.html", "_headers"}


class Build(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name) / "repo"
        shutil.copytree(ROOT, self.repo, ignore=shutil.ignore_patterns(".git", "out", "tests", "__pycache__"))
        self.out = self.repo / "out"

    def build(self, out="out", before=None):
        """-B stops Python caching bytecode. Before 3.12.8 it keeps a cache file that a size limit cut short, and the
        next run dies reading it."""
        return subprocess.run([sys.executable, "-B", "build.py", "--out", out], cwd=self.repo, capture_output=True,
                              text=True, preexec_fn=before)

    def built(self):
        """What the build left in the output folder."""
        return {path.relative_to(self.out).as_posix() for path in self.out.rglob("*") if path.is_file()}

    def refused(self, name, **options):
        """Exit status 1, a message with that name, and no output, even after an earlier build that worked."""
        for earlier in ("no earlier build", "an earlier build"):
            with self.subTest(earlier):
                if earlier == "an earlier build":
                    self.out.joinpath("v1").mkdir(parents=True, exist_ok=True)
                    for old in ("v1/models.json", *SITE):
                        self.out.joinpath(old).write_text("old")
                done = self.build(**options)
                self.assertEqual(done.returncode, 1, done.stderr)
                self.assertIn(name, done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                self.assertEqual(self.built(), set())

    def test_the_site_holds_every_model(self):
        files = {path.stem: json.loads(path.read_text()) for path in (ROOT / "prices").iterdir()}
        for _ in range(2):  # The second build replaces the first.
            done = self.build()
            self.assertEqual((done.returncode, done.stderr), (0, ""))
            self.assertEqual(self.built(), {"v1/models.json"} | SITE)
            data = (self.out / "v1/models.json").read_bytes()
            self.assertLess(len(data), 32 * 1024)
            served = json.loads(data)
            self.assertEqual(set(served), {"schema", "revised", "checked", "models"})
            self.assertEqual(served["schema"], 1)
            self.assertEqual(served["revised"], max(file["revised"] for file in files.values()))
            self.assertEqual(served["checked"], json.loads((ROOT / "checked.json").read_text())["checked"])
            self.assertEqual(served["models"], {model_id: file["prices"] for model_id, file in files.items()})
            self.assertGreaterEqual(len(files), 23)  # The first file held 23, and none is ever removed.

    def test_the_answers_carry_the_security_headers(self):
        self.build()
        self.assertEqual((self.out / "_headers").read_text().splitlines(), [
            "/*",
            "  X-Content-Type-Options: nosniff",
            "  Content-Security-Policy: default-src 'none'; frame-ancestors 'none'",
            "  Strict-Transport-Security: max-age=31536000",
            "  Referrer-Policy: no-referrer",
            "  X-Robots-Tag: noindex",
        ])

    def test_a_broken_model_stops_the_build(self):
        path = self.repo / "prices/claude-opus-5-6.json"
        broken = json.loads(path.read_text())
        broken["prices"][0]["output"] = 5000
        path.write_text(json.dumps(broken))
        self.refused("prices/claude-opus-5-6.json")

    def test_a_file_that_is_not_a_model_stops_the_build(self):
        (self.repo / "prices/notes.txt").write_text("notes")
        self.refused("notes.txt")

    def test_a_linked_model_stops_the_build(self):
        (self.repo / "prices/claude-x.json").symlink_to(self.repo / "prices/claude-opus-5-6.json")
        self.refused("claude-x.json")

    def test_code_that_cloudflare_would_run_stops_the_build(self):
        for name in ("functions", "_worker.js", "site/_worker.js", "site/functions"):
            with self.subTest(name=name):
                path = self.repo / name
                path.mkdir()
                self.refused(name)
                path.rmdir()
                path.write_text("export default {}")
                self.refused(name)
                path.unlink()

    def test_only_the_known_site_files_are_published(self):
        (self.repo / "site/_redirects").write_text("/* https://example.com/ 302")
        self.refused("site/_redirects")
        (self.repo / "site/_redirects").unlink()
        (self.repo / "site/404.html").rename(self.repo / "elsewhere.html")
        self.refused("404.html")
        (self.repo / "site/404.html").symlink_to(self.repo / "elsewhere.html")
        self.refused("site/404.html")

    def test_a_failed_write_leaves_nothing(self):
        def small_files_only():
            resource.setrlimit(resource.RLIMIT_FSIZE, (1000, 1000))

        self.refused("File too large", before=small_files_only)

    def test_a_folder_that_holds_anything_else_is_left_alone(self):
        self.out.mkdir()
        for name in ("404.html", "_worker.js"):
            (self.out / name).write_text("mine")
        done = self.build()
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("_worker.js", done.stderr)
        self.assertEqual(self.built(), {"404.html", "_worker.js"})

    def test_the_sources_are_never_the_output(self):
        for out in (".", "site", "prices"):
            with self.subTest(out=out):
                self.assertEqual(self.build(out).returncode, 1)
        done = self.build()
        self.assertEqual((done.returncode, done.stderr), (0, ""))


if __name__ == "__main__":
    unittest.main()
