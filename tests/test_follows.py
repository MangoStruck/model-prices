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

    def git(self, *words, **settings):
        """Runs git without this Mac's settings, such as signing."""
        env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")} | {
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
        } | settings
        return subprocess.run(["git", *words], cwd=self.repo, env=env, check=True, capture_output=True,
                              text=True).stdout.strip()

    def model(self, model_id, revised, output="20"):
        (self.repo / f"prices/{model_id}.json").write_text(
            f'{{"revised": "{revised}", "prices": [{{"input": 4, "cacheWrite5m": 5, "cacheWrite1h": 8, '
            f'"cacheRead": 0.2, "output": {output}}}]}}')

    def save(self, day=None):
        """Commits everything, now or at noon UTC on `day`."""
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "test",
                 **({"GIT_COMMITTER_DATE": f"{day}T12:00:00+0000"} if day else {}))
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
        self.model("claude-b", "2026-12-25", output="200")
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

    def test_a_refused_file_does_not_hide_the_date_published_before_it(self):
        """Every Mac holds the file of 2026-12-24, so a correction dated before it would never arrive."""
        mistyped, unclosed = '{"revised": "2062-12-25", "prices": []}', '{"revised": "2026-12-25", "prices": []'
        for mistakes in ([mistyped], [unclosed], [mistyped, unclosed]):
            with self.subTest(mistakes=mistakes):
                for mistake in mistakes:
                    (self.repo / "prices/claude-b.json").write_text(mistake)
                    wrong = self.save()
                self.model("claude-b", "2026-12-02")
                self.save()
                self.refused(wrong, "prices/claude-b.json", "2026-12-24")
                self.model("claude-b", "2026-12-24")
                self.save()
                self.accepted(wrong)

    def test_a_date_that_went_back_is_refused_until_it_is_made_good(self):
        self.model("claude-b", "2026-12-02")
        merged_anyway = self.save()
        self.model("claude-b", "2026-12-03")
        self.save()
        self.refused(merged_anyway, "prices/claude-b.json", "2026-12-24")
        self.model("claude-b", "2026-12-24")
        self.save()
        self.accepted(merged_anyway)

    def test_a_deleted_model_is_refused_until_it_is_back(self):
        (self.repo / "prices/claude-b.json").unlink()
        merged_anyway = self.save()
        (self.repo / "README.md").write_text("unrelated")
        self.save()
        self.refused(merged_anyway, "prices/claude-b.json", "2026-12-24")
        self.model("claude-b", "2026-12-02")
        self.save()
        self.refused(merged_anyway, "prices/claude-b.json", "2026-12-24")
        self.model("claude-b", "2026-12-24")
        self.save()
        self.accepted(merged_anyway)

    def test_a_file_the_build_never_took_can_be_deleted(self):
        """The newest date is on it, and still asks for nothing: no Mac has ever seen it."""
        path = self.repo / "prices/claude-c.json"
        for unpublished in ("{", '{"revised": "2026-12-25"}', '{"revised": "2026-12-25", "prices": []}'):
            with self.subTest(unpublished=unpublished):
                path.write_text(unpublished)
                broken = self.save()
                path.unlink()
                deleted = self.save()
                self.accepted(broken)
                self.save()
                self.accepted(deleted)

    def test_a_file_the_build_took_once_cannot_be_deleted_even_after_it_broke(self):
        (self.repo / "prices/claude-b.json").write_text("{")
        broken = self.save()
        (self.repo / "prices/claude-b.json").unlink()
        self.save()
        self.refused(broken, "prices/claude-b.json", "2026-12-24")

    def test_a_date_counts_until_the_day_its_commit_was_replaced(self):
        """A date 3 days ahead is refused on the day of its commit. The same commit can be built again a day later."""
        day = datetime.now(timezone.utc).date() - timedelta(days=9)
        for replaced_after, counts in ((0, False), (1, True), (5, True)):
            with self.subTest(replaced_after=replaced_after):
                self.git("checkout", "-q", "--detach", self.first)
                (self.repo / "prices").mkdir()
                self.model("claude-b", day + timedelta(days=3))
                self.save(day)
                self.model("claude-b", day)
                dated_back = self.save(day + timedelta(days=replaced_after))
                self.save()
                if counts:
                    self.refused(dated_back, "prices/claude-b.json", str(day + timedelta(days=3)))
                else:
                    self.accepted(dated_back)

    def test_the_newest_commit_can_still_be_built_today(self):
        today = datetime.now(timezone.utc).date()
        early = today + timedelta(days=1)
        self.model("claude-b", early)
        newest = self.save(today - timedelta(days=10))
        self.model("claude-b", "2026-12-24")
        self.save()
        self.refused(newest, "prices/claude-b.json", str(early))

    def test_a_commit_from_a_slow_clock_does_not_hide_the_date_before_it(self):
        self.model("claude-b", "2026-12-02")
        dated_back = self.save("2020-01-01")
        self.save()
        self.refused(dated_back, "prices/claude-b.json", "2026-12-24")

    def test_a_commit_from_a_wrong_clock_holds_nothing_back(self):
        self.model("claude-b", "2062-12-25")
        wrong = self.save("2062-12-25")
        self.model("claude-b", "2026-12-24")
        self.save()
        self.accepted(wrong)

    def test_a_date_that_never_reached_main_holds_nothing_back(self):
        self.git("checkout", "-q", "-b", "work")
        self.model("claude-b", "2026-12-25")
        self.save()
        self.model("claude-b", "2026-12-24", output="30")
        self.save()
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "test", "work")
        merged = self.git("rev-parse", "HEAD")
        (self.repo / "README.md").write_text("unrelated")
        self.save()
        self.accepted(merged)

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
