"""The half that reads the internet: the plan it hands over, and that no text from a page gets into its output."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import check
from pricelib.rules import Problem, dumps, one_line
from pricelib.sources import official
from publish import accept

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PAGE = (FIXTURES / "pricing.md").read_bytes()
LIST = (FIXTURES / "litellm.json").read_bytes()
OPUS = b"| Claude Opus 5.6 | $4 / MTok |"


class Check(unittest.TestCase):
    """The command in a temporary repository that holds the fixtures' prices, with a stand-in for the downloads."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo, self.output = Path(folder.name), Path(folder.name) / "output"
        self.output.write_text("before=1\n")
        self.today = datetime.now(timezone.utc).date()
        (self.repo / "prices").mkdir()
        for model_id, entry in official(PAGE.decode()).items():
            (self.repo / f"prices/{model_id}.json").write_text(dumps({"revised": "2026-12-25", "prices": [entry]}))
        self.checked(days_ago=0)

    def checked(self, days_ago):
        (self.repo / "checked.json").write_text(dumps({"checked": str(self.today - timedelta(days=days_ago))}))

    def run_check(self, *words, page=PAGE, listed=LIST):
        """The exit status and all that was printed."""
        def download(url, headers, limit):
            self.assertEqual((headers, limit), (check.HEADERS, {check.PAGE: check.PAGE_BYTES,
                                                                check.LIST: check.LIST_BYTES}[url]))
            body = {check.PAGE: page, check.LIST: listed}[url]
            if isinstance(body, Exception):
                raise body
            return body, "text/plain"

        out = io.StringIO()
        with mock.patch.object(check, "download", download), mock.patch.object(check, "ROOT", self.repo), \
                mock.patch.object(sys, "argv", ["check.py", *words]), \
                mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(self.output)}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            status = check.main()
        for line in out.getvalue().splitlines():
            self.assertFalse(line.lstrip().startswith("::") or "##[" in line, line)
        return status, out.getvalue()

    def plan(self, **sources):
        """The plan in the job's output, which must be the one line that was added there."""
        before = self.output.read_text()
        status, printed = self.run_check(**sources)
        self.assertEqual(status, 0, printed)
        added = self.output.read_text()[len(before):]
        self.assertRegex(added, r"\Aplan=\{[ -~]*\}\n\Z")
        return added[len("plan="):-1]

    def test_no_change(self):
        self.assertEqual(json.loads(self.plan()), {"changes": [], "checked": False})

    def test_what_it_finds_is_what_publish_accepts(self):
        (self.repo / "prices/claude-opus-5-6.json").unlink()
        plan = self.plan(page=PAGE.replace(b"$15 / MTok | $18.75", b"$14.5 / MTok | $18.75", 1))
        changes = accept(plan, self.repo, self.today)["changes"]
        self.assertEqual([(change["do"], change["why"]) for change in changes],
                         [("publish", "new"), ("propose", "price")])
        self.assertEqual(json.loads(plan)["changes"][0], {
            "do": "publish", "id": "claude-opus-5-6", "why": "new",
            "entry": {"input": 4, "cacheWrite5m": 5, "cacheWrite1h": 8, "cacheRead": 0.2, "output": 20, "fast": 2}})
        self.assertEqual(json.loads(plan)["changes"][1]["entry"]["from"], str(self.today))

    def test_the_checked_date_is_due_after_a_week_whatever_else_there_is(self):
        self.checked(days_ago=7)
        self.assertFalse(json.loads(self.plan())["checked"])
        self.checked(days_ago=8)
        self.assertTrue(json.loads(self.plan())["checked"])
        (self.repo / "prices/claude-opus-5-6.json").unlink()
        self.assertTrue(json.loads(self.plan())["checked"])

    def test_print_only_prints(self):
        status, printed = self.run_check("--print")
        self.assertEqual((status, json.loads(printed)), (0, {"changes": [], "checked": False}))
        self.assertEqual(self.output.read_text(), "before=1\n")

    def test_anything_wrong_fails_and_hands_nothing_over(self):
        forged = b"| ::set-output name=plan::x\n::error::x | $4 / MTok |"
        for sources in ({"page": Problem("no answer")}, {"listed": Problem("no answer")}, {"page": b"\xff"},
                        {"page": b""}, {"listed": b"<html>"}, {"page": PAGE.replace(OPUS, forged)},
                        {"page": PAGE.replace(OPUS, b"| ##[set-output name=plan]x | $4 / MTok |")}):
            with self.subTest(sources={name: str(body)[:60] for name, body in sources.items()}):
                status, printed = self.run_check(**sources)
                self.assertEqual(status, 1)
                self.assertEqual(len(printed.splitlines()), 1)
                self.assertEqual(self.output.read_text(), "before=1\n")

    def test_a_broken_file_in_the_repository_fails(self):
        (self.repo / "prices/claude-opus-5-6.json").write_text("{")
        status, printed = self.run_check()
        self.assertEqual(status, 1)
        self.assertIn("claude-opus-5-6.json", printed)


class OneLine(unittest.TestCase):
    def test_a_message_can_never_be_a_command(self):
        """GitHub runs a line that starts with "::", after any spaces, and one with "##[" anywhere in it."""
        for text in ("::error::x", " \t::error::x", ":::error::x", "a\n::error::x", "a\r::error::x",
                     "a\u2028::error::x", "a\x85::error::x", "x ##[error]y", "###[error]y"):
            with self.subTest(text=text):
                line = one_line(text)
                self.assertEqual(len(line.splitlines()), 1)
                self.assertFalse(line.startswith("::") or "##[" in line, line)

    def test_an_ordinary_message_is_left_alone(self):
        self.assertEqual(one_line(Problem("prices/claude-a.json: input is 5")), "prices/claude-a.json: input is 5")

    def test_a_long_message_is_cut(self):
        self.assertEqual(len(one_line("x" * 100_000)), 2000)


if __name__ == "__main__":
    unittest.main()
