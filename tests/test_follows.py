"""The published date never goes back and no model is removed: the rule, and the command that checks two commits."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pricelib.rules import Problem, check_follows

ROOT = Path(__file__).resolve().parent.parent
BEFORE = {"claude-a": "2026-12-20", "claude-b": "2026-12-24"}


class CheckFollows(unittest.TestCase):
    def refused(self, before, after, *words):
        with self.assertRaises(Problem) as caught:
            check_follows(before, after)
        for word in words:
            self.assertIn(word, str(caught.exception))

    def test_a_newest_date_that_goes_back_is_refused(self):
        self.refused(BEFORE, BEFORE | {"claude-b": "2026-12-10"}, "prices/claude-b.json", "2026-12-24")

    def test_a_newer_or_equal_newest_date_is_accepted(self):
        check_follows(BEFORE, BEFORE)
        check_follows(BEFORE, BEFORE | {"claude-b": "2026-12-25"})
        check_follows(BEFORE, BEFORE | {"claude-c": "2026-12-25"})
        check_follows(BEFORE, {"claude-a": "2026-12-24", "claude-b": "2026-12-10"})

    def test_a_missing_model_is_refused(self):
        self.refused(BEFORE, {"claude-b": "2026-12-25"}, "prices/claude-a.json", "2026-12-24")
        self.refused(BEFORE, {}, "prices/claude-a.json")

    def test_the_first_prices_follow_nothing(self):
        check_follows({}, BEFORE)
        check_follows({}, {})

    def test_an_unreadable_date_holds_nothing_back_but_cannot_be_published(self):
        check_follows(BEFORE | {"claude-b": "2026-13-01"}, BEFORE)
        check_follows({"claude-a": ""}, {"claude-a": "2026-12-20"})
        self.refused({"claude-a": ""}, {}, "prices/claude-a.json", "today")
        for bad in ("2026-13-01", "", None):
            with self.subTest(bad=bad):
                self.refused(BEFORE, BEFORE | {"claude-b": bad}, "prices/claude-b.json")


class Follows(unittest.TestCase):
    """`follows.py` in a temporary git repository."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        shutil.copy(ROOT / "follows.py", self.repo)
        shutil.copytree(ROOT / "pricelib", self.repo / "pricelib", ignore=shutil.ignore_patterns("__pycache__"))
        self.git("init", "-q", "-b", "main")
        self.first = self.save()
        (self.repo / "prices").mkdir()
        for model_id, revised in BEFORE.items():
            self.model(model_id, revised)
        self.base = self.save()

    def git(self, *words):
        """Runs git without this Mac's settings, such as signing."""
        env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")} | {
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        return subprocess.run(["git", *words], cwd=self.repo, env=env, check=True, capture_output=True,
                              text=True).stdout.strip()

    def model(self, model_id, revised, output="20"):
        (self.repo / f"prices/{model_id}.json").write_text(
            f'{{"revised": "{revised}", "prices": [{{"input": 4, "output": {output}}}]}}')

    def save(self):
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "test")
        return self.git("rev-parse", "HEAD")

    def follows(self, base):
        return subprocess.run([sys.executable, "follows.py", f"--base={base}"], cwd=self.repo, capture_output=True,
                              text=True)

    def accepted(self, base):
        done = self.follows(base)
        self.assertEqual((done.returncode, done.stderr), (0, ""))

    def refused(self, base, *words):
        done = self.follows(base)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        for word in words:
            self.assertIn(word, done.stderr)

    def test_a_price_put_back_as_it_was_needs_a_new_date(self):
        self.model("claude-b", "2026-12-25", output="2000")
        wrong = self.save()
        self.model("claude-b", "2026-12-24")
        self.save()
        self.refused(wrong, "prices/claude-b.json", "2026-12-25")
        self.model("claude-b", "2026-12-25")
        self.save()
        self.accepted(wrong)

    def test_a_deleted_model_is_refused(self):
        (self.repo / "prices/claude-a.json").unlink()
        self.save()
        self.refused(self.base, "prices/claude-a.json")

    def test_a_change_to_the_checked_date_alone_is_accepted(self):
        (self.repo / "checked.json").write_text('{"checked": "2026-12-25"}')
        self.save()
        self.accepted(self.base)

    def test_a_base_without_prices_is_accepted(self):
        self.accepted(self.first)

    def test_prices_that_break_the_rules_do_not_get_in_the_way(self):
        self.model("claude-b", "2026-12-24", output="-1")
        broken = self.save()
        self.accepted(self.base)
        self.model("claude-b", "2026-12-25")
        self.save()
        self.accepted(broken)

    def test_a_date_that_was_never_published_holds_nothing_back(self):
        far = datetime.now(timezone.utc).date() + timedelta(days=400)
        for unpublished in ('{"revised": "%s"}' % far, '{"revised": "2026-13-01"}', '{"revised": 5}', "{}", "{"):
            with self.subTest(unpublished=unpublished):
                (self.repo / "prices/claude-b.json").write_text(unpublished)
                wrong = self.save()
                self.model("claude-b", "2026-12-24")
                self.save()
                self.accepted(wrong)

    def test_a_misnamed_file_can_be_removed(self):
        self.model("claude-Opus", "2026-12-25")
        wrong = self.save()
        (self.repo / "prices/claude-Opus.json").unlink()
        self.save()
        self.accepted(wrong)

    def test_an_unreadable_file_is_refused(self):
        for unreadable in ("{", "{}", '{"revised": "2026-13-01"}'):
            with self.subTest(unreadable=unreadable):
                (self.repo / "prices/claude-b.json").write_text(unreadable)
                self.save()
                self.refused(self.base, "claude-b.json")

    def test_it_compares_commits_and_changes_no_file(self):
        self.model("claude-b", "2026-12-10")
        self.accepted(self.base)
        self.assertEqual(self.git("status", "--porcelain", "prices"), "M prices/claude-b.json")

    def test_an_unknown_base_is_refused(self):
        for base in ("0" * 40, "no-such-branch", "", "--help", f"{self.base}:prices"):
            with self.subTest(base=base):
                self.refused(base, "base")


if __name__ == "__main__":
    unittest.main()
