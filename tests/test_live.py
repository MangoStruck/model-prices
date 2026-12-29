"""Whether the published address serves what `main` holds, and what the job says about it."""

import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import follows
import live
from pricelib.rules import Problem, dumps, joined

ROOT = Path(__file__).resolve().parent.parent
TODAY = datetime.now(timezone.utc).date()
EXPECTED = joined(ROOT, TODAY)
SERVED = dumps(EXPECTED).encode()
YOUNG, OLD = timedelta(minutes=29, seconds=59), timedelta(minutes=30)
HTML = b"<!doctype html><title>Welcome</title>"


class Verdict(unittest.TestCase):
    def test_equal_content_passes_whatever_the_age(self):
        for age in (timedelta(0), YOUNG, OLD, timedelta(days=400), timedelta(days=-400)):
            with self.subTest(age=age):
                self.assertIsNone(live.verdict(SERVED, EXPECTED, age))

    def test_the_way_it_is_written_does_not_matter(self):
        compact = SERVED.replace(b"\n", b"").replace(b"  ", b"").replace(b": 4,", b": 4.0,")
        self.assertNotEqual(compact, SERVED)
        self.assertIsNone(live.verdict(compact, EXPECTED, OLD))

    def test_anything_else_passes_for_30_minutes_and_then_fails(self):
        def published(**changes):
            return dumps(EXPECTED | changes).encode()

        fewer = dict(list(EXPECTED["models"].items())[1:])
        for served in (None, b"", HTML, SERVED[:-3], b"[]", b"\xff", published(checked="2020-01-01"),
                       published(revised="2020-01-01"), published(schema=2), published(models=fewer),
                       published(extra=1)):
            with self.subTest(served=served and served[:40]):
                self.assertIsNone(live.verdict(served, EXPECTED, YOUNG))
                self.assertIsNone(live.verdict(served, EXPECTED, timedelta(0)))
                self.assertIn("30 minutes", live.verdict(served, EXPECTED, OLD))
                self.assertIn(live.URL, live.verdict(served, EXPECTED, timedelta(days=9)))

    def test_a_failure_says_where_to_look(self):
        failure = live.verdict(None, EXPECTED, OLD)
        places = [failure.index(place) for place in ("Cloudflare's last build", "the domain", "bot settings")]
        self.assertEqual(places, sorted(places))

    def test_a_commit_from_a_wrong_clock_does_not_hide_a_failure(self):
        """A clock a few seconds off is normal. A commit dated years ahead would otherwise pass until then."""
        self.assertIsNone(live.verdict(None, EXPECTED, timedelta(seconds=-5)))
        self.assertIsNotNone(live.verdict(None, EXPECTED, timedelta(days=-9000)))


class Main(unittest.TestCase):
    """The command, with a stand-in for the download and a temporary repository for the age of `main`."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-q", "-b", "main")
        (self.repo / "prices").mkdir()
        for path in (ROOT / "prices").iterdir():
            (self.repo / "prices" / path.name).write_bytes(path.read_bytes())
        (self.repo / "checked.json").write_bytes((ROOT / "checked.json").read_bytes())
        for module in (live, follows):
            patch = mock.patch.object(module, "ROOT", self.repo)
            patch.start()
            self.addCleanup(patch.stop)

    def git(self, *words, **settings):
        env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")} | {
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
        } | settings
        subprocess.run(["git", *words], cwd=self.repo, env=env, check=True, capture_output=True)

    def commit(self, minutes_ago):
        when = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        self.git("commit", "-q", "--allow-empty", "-m", "test", GIT_COMMITTER_DATE=f"{when:%Y-%m-%dT%H:%M:%S+0000}",
                 GIT_AUTHOR_DATE="2020-01-01T00:00:00+0000")

    def run_main(self, served):
        """The exit status and all that was printed."""
        out = io.StringIO()
        with mock.patch.object(live, "served", side_effect=[served]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            status = live.main()
        for line in out.getvalue().splitlines():
            self.assertFalse(line.lstrip().startswith("::"), line)
        return status, out.getvalue()

    def test_the_output_says_which_of_the_three_it_was(self):
        self.commit(minutes_ago=60)
        status, same = self.run_main(SERVED)
        self.assertEqual(status, 0)
        self.assertIn("serves what main holds", same)
        status, late = self.run_main(HTML)
        self.assertEqual(status, 1)
        self.assertIn("does not serve", late)
        self.commit(minutes_ago=5)
        status, early = self.run_main(HTML)
        self.assertEqual(status, 0)
        self.assertIn("does not serve", early)
        self.assertIn("proves nothing", early)
        self.assertEqual(self.run_main(SERVED), (0, same))

    def test_an_answer_the_app_would_refuse_is_explained(self):
        self.commit(minutes_ago=60)
        status, output = self.run_main(Problem("https://x: answered 403\n::error::forged"))
        self.assertEqual(status, 1)
        self.assertIn("answered 403", output)
        self.assertIn("does not serve", output)

    def test_the_age_is_that_of_the_newest_commit_on_main_itself(self):
        self.commit(minutes_ago=600)
        self.git("checkout", "-q", "-b", "work")
        self.commit(minutes_ago=500)
        self.git("checkout", "-q", "main")
        when = datetime.now(timezone.utc) - timedelta(minutes=2)
        self.git("merge", "-q", "--no-ff", "-m", "test", "work", GIT_COMMITTER_DATE=f"{when:%Y-%m-%dT%H:%M:%S+0000}")
        self.assertEqual(self.run_main(None)[0], 0)

    def test_a_main_that_cannot_be_built_fails(self):
        self.commit(minutes_ago=5)
        (self.repo / "prices/claude-opus-5-6.json").write_text("{")
        status, output = self.run_main(SERVED)
        self.assertEqual(status, 1)
        self.assertIn("claude-opus-5-6.json", output)


if __name__ == "__main__":
    unittest.main()
